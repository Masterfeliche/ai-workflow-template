import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


feature = load_module("ai_feature", "scripts/ai-feature.py")
knowledge = load_module("ai_knowledge", "scripts/ai-knowledge.py")
commit = load_module("commit_msg", "scripts/commit-msg.py")


class ConfigTests(unittest.TestCase):
    def test_v4_config_loads_expected_phases(self):
        config = feature.load_config()
        self.assertEqual(config["version"], "5.1.0")
        self.assertEqual(config["workflow"]["phases"], ["analysis", "design", "plan", "execute", "verify", "learn", "final"])
        self.assertEqual(config["workflow"]["human_gates_normal"], ["plan", "verify"])
        self.assertTrue(config["checks"]["enabled"])
        self.assertEqual(config["workflow"]["phases_high"], ["analysis", "design", "plan", "execute", "verify", "learn", "final"])

    def test_config_validation_passes(self):
        self.assertTrue(feature.validate_config())

    def test_parser_rejects_unexpected_indentation(self):
        with self.assertRaises(ValueError):
            feature.parse_yaml_block([(0, "root:"), (4, "child: value"), (2, "wrong: value")], 0, 0)


class IdentifierTests(unittest.TestCase):
    def test_valid_ticket(self):
        self.assertEqual(feature.validate_ticket("PAY-101"), "PAY-101")

    def test_reject_path_traversal(self):
        for value in ["../outside", "PAY/101", "..", "", "a" * 65]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                feature.validate_ticket(value)

    def test_sprint_identifier_validation(self):
        sprint = load_module("ai_sprint", "scripts/ai-sprint.py")
        self.assertEqual(sprint.safe_id("SPRINT-01"), "SPRINT-01")
        with self.assertRaises(ValueError):
            sprint.safe_id("../../oops")


class FeatureGateTests(unittest.TestCase):
    def test_planned_subtasks_are_parsed(self):
        doc = """## 3. Implementation Plan
| Subtask Key | Summary | Acceptance Criteria | Dependencies | Status |
|---|---|---|---|---|
| SUB-1.1 | Add API | Contract test passes | none | [ ] |
"""
        self.assertEqual(feature.planned_subtasks(doc), ["SUB-1.1"])

    def test_duplicate_keys_remain_visible_for_gate_and_invalid_keys_are_ignored(self):
        doc = """## 3. Implementation Plan
| Subtask Key | Summary | Acceptance Criteria |
|---|---|---|
| SUB-1.1 | First | Pass |
| SUB-1.1 | Duplicate | Pass |
| ../evil | Invalid | Pass |
"""
        self.assertEqual(feature.planned_subtasks(doc), ["SUB-1.1", "SUB-1.1"])

    def test_placeholder_detection(self):
        for value in [None, "", "-", "TODO", "{{summary}}"]:
            self.assertTrue(feature.is_placeholder(value))
        self.assertFalse(feature.is_placeholder("Verified by integration test."))

    def test_state_write_is_per_feature_and_atomic(self):
        with tempfile.TemporaryDirectory() as directory:
            original_active, original_dir = feature.ACTIVE_FILE, feature.FEATURE_STATE_DIR
            try:
                feature.ACTIVE_FILE = Path(directory) / "active.json"
                feature.FEATURE_STATE_DIR = Path(directory) / "features"
                state = feature.default_state("PAY-1")
                state["phase"] = "design"
                feature.save_state(state)
                self.assertTrue((Path(directory) / "features" / "PAY-1.json").exists())
                self.assertEqual(json.loads(feature.ACTIVE_FILE.read_text())["active_ticket_id"], "PAY-1")
            finally:
                feature.ACTIVE_FILE, feature.FEATURE_STATE_DIR = original_active, original_dir


class KnowledgeTests(unittest.TestCase):
    def valid_record(self):
        return {
            "id": "concept.idempotency",
            "type": "concept",
            "scope": "project",
            "project_id": "sample-project",
            "title": "Idempotency",
            "summary": "Safe duplicate request handling",
            "content": "A request with the same key produces one logical result.",
            "version": "1.0.0",
            "status": "draft",
            "provenance": {"source_type": "source_code", "captured_at": "2026-01-01T00:00:00Z"},
            "sources": [{"uri": "src/payments.py", "source_type": "source_code", "revision": "abc1234"}],
            "access": {"visibility": "project"}
        }

    def test_valid_draft_record(self):
        self.assertEqual(knowledge.validate_record(self.valid_record()), [])

    def test_approved_record_requires_human_review(self):
        record = self.valid_record()
        record["status"] = "approved"
        self.assertTrue(any("reviewer identity" in error for error in knowledge.validate_record(record)))

    def test_project_record_requires_project_id(self):
        record = self.valid_record()
        record.pop("project_id")
        self.assertTrue(any("requires project_id" in error for error in knowledge.validate_record(record)))


class GateRegressionTests(unittest.TestCase):
    def design_doc(self, classification, outcome):
        return (
            f"**Design Classification:**\n{classification}\n"
            "**Rationale:**\nThe change adds a service boundary.\n"
            "**Design Artifacts (paths and revisions):**\ndocs/design/payments/EDD.md\n"
            "**Related EDD / ADRs:**\ndocs/design/payments/ADR-001.md\n"
            f"**Review Outcome:**\n{outcome}\n"
            "**Reviewer and approval evidence:**\nJane Smith, 2026-11-13\n"
        )

    def test_design_aliases_and_bullet_review_rule(self):
        original = feature.read_feature
        try:
            cases = {
                "- full": (self.design_doc("- full", "pending review"), True),
                "Not Required": (self.design_doc("Not Required", "not applicable for this copy change"), False),
                "Existing Design Reuse": (self.design_doc("Existing Design Reuse", "approved"), False),
                "full proposed without human gate": (self.design_doc("full", "proposed"), False),
                "full approved": (self.design_doc("full", "approved"), True),
            }
            feature.read_feature = lambda ticket, doc=cases["- full"][0]: (doc, None)
            bullet_errors = feature.check_design_evidence("PAY-1", require_human_approval=True)
            self.assertTrue(any("accepted or approved" in error for error in bullet_errors))

            feature.read_feature = lambda ticket, doc=cases["Not Required"][0]: (doc, None)
            self.assertEqual(feature.check_design_evidence("PAY-1", require_human_approval=True), [])

            feature.read_feature = lambda ticket, doc=cases["Existing Design Reuse"][0]: (doc, None)
            self.assertEqual(feature.check_design_evidence("PAY-1", require_human_approval=True), [])

            feature.read_feature = lambda ticket, doc=cases["full proposed without human gate"][0]: (doc, None)
            self.assertEqual(feature.check_design_evidence("PAY-1", require_human_approval=False), [])

            feature.read_feature = lambda ticket, doc=cases["full approved"][0]: (doc, None)
            self.assertEqual(feature.check_design_evidence("PAY-1", require_human_approval=True), [])
        finally:
            feature.read_feature = original

    def test_field_body_keeps_paragraphs_and_bold_lines(self):
        document = (
            "**Execution Path:**\n"
            "First paragraph names the entry point.\n"
            "\n"
            "**OrderService.create** receives the command.\n"
            "The rest of the path is src/orders.py.\n"
            "**Affected Files:**\n"
            "src/orders.py\n"
        )
        body = feature.field_body(document, "Execution Path")
        self.assertIn("src/orders.py", body)
        self.assertIn("**OrderService.create** receives the command.", body)
        self.assertNotIn("Affected Files", body)

    def test_freshness_requires_a_recorded_review(self):
        self.assertEqual(feature.freshness_status(None, "abc1234", [])[0], "refresh_required")
        self.assertEqual(feature.freshness_status("abc1234", "abc1234", [])[0], "ready")
        self.assertEqual(feature.freshness_status("old", "new", [])[0], "stale")
        self.assertEqual(feature.freshness_status("abc1234", "abc1234", ["missing file"])[0], "refresh_required")

    def test_changed_section_reopens_approval(self):
        document = "## 1. Feature Analysis\n\n**Execution Path:**\nalpha\n"
        digest = feature.section_digest(document, "analysis")
        current = {"approvals": {"analysis": {"evidence_sha256": digest}}}
        self.assertIsNone(feature.earliest_stale_phase(current, document))
        edited = document.replace("alpha", "beta")
        self.assertEqual(feature.earliest_stale_phase(current, edited), "analysis")

    def test_orphaned_current_subtask_is_cleared(self):
        with tempfile.TemporaryDirectory() as directory:
            original_active, original_dir = feature.ACTIVE_FILE, feature.FEATURE_STATE_DIR
            try:
                feature.ACTIVE_FILE = Path(directory) / "active.json"
                feature.FEATURE_STATE_DIR = Path(directory) / "features"
                state = feature.default_state("PAY-1")
                state["phase"] = "execute"
                state["current_subtask"] = "SUB-9.9"
                document = (
                    "## 3. Implementation Plan\n"
                    "| Subtask Key | Summary | Acceptance Criteria |\n"
                    "|---|---|---|\n"
                    "| SUB-1.1 | Add API | Contract test passes |\n"
                )
                feature.clear_orphaned_subtask(state, document)
                self.assertIsNone(state["current_subtask"])
            finally:
                feature.ACTIVE_FILE, feature.FEATURE_STATE_DIR = original_active, original_dir

    def test_execution_log_must_mention_tests_when_required(self):
        document = (
            "## 3. Implementation Plan\n"
            "| Subtask Key | Summary | Acceptance Criteria |\n"
            "|---|---|---|\n"
            "| SUB-1.1 | Add API | Contract test passes |\n"
            "| SUB-1.2 | Wire log | Log records the result |\n"
            "## 4. Execution Log\n"
            "- [x] SUB-1.1: abc123 pytest passed\n"
            "- [x] SUB-1.2: abc124 done\n"
        )
        state = {"completed_subtasks": ["SUB-1.1", "SUB-1.2"], "current_subtask": None}
        original = feature.read_feature
        try:
            feature.read_feature = lambda ticket, doc=document: (doc, None)
            missing = feature.check_execution_evidence("PAY-1", state, require_tests=True)
        finally:
            feature.read_feature = original
        self.assertTrue(any("SUB-1.2" in item and "test command" in item for item in missing))
        self.assertFalse(any("SUB-1.1" in item and "test command" in item for item in missing))

    def test_learning_requires_failure_notes_and_a_source_path(self):
        document = (
            "**Concepts Learned (concept, explanation, why it matters here):**\nIdempotency stops duplicate charges.\n"
            "**Implementation Walkthrough (request/data/event flow with real files and symbols):**\nThe handler creates an order.\n"
            "**Design Decisions Understood (rationale, alternatives, trade-offs):**\nOutbox was chosen.\n"
            "**Failure Modes and Debugging Notes:**\n-\n"
            "**Exercises / Teach-back Questions:**\nExplain the duplicate path.\n"
            "**Knowledge Delta (proposed record IDs or N/A with rationale):**\nNo new record because the concept already exists.\n"
            "**Engineer Review (reviewer, date, feedback or gaps):**\nJane Smith, 2026-11-13, no gaps.\n"
        )
        original = feature.read_feature
        try:
            feature.read_feature = lambda ticket, doc=document: (doc, None)
            missing = feature.check_learning_evidence("PAY-1", require_source_references=True)
        finally:
            feature.read_feature = original
        self.assertTrue(any("Failure Modes" in item for item in missing))
        self.assertTrue(any("file path or symbol" in item for item in missing))


class LeanModeTests(unittest.TestCase):
    LEAN = (
        "## 1. Feature Analysis\n\n**Risk Tier:** normal\n\n"
        "**Goal:**\nList customers.\n**Execution Path:**\nGET /customers.\n**Affected Files:**\napp/customers.py\n"
        "**Invariants:**\nCounts never go negative.\n"
        "**Risks:**\nN+1 queries.\n**Test Impact:**\nNew list tests.\n"
        "## 3. Implementation Plan\n"
        "| Subtask Key | Summary | Acceptance Criteria | Dependencies | Status |\n|---|---|---|---|---|\n"
        "| SUB-1.1 | Add list | Counts match | none | [ ] |\n"
        "## 4. Execution Log\n- [x] SUB-1.1: app/customers.py; pytest tests/test_customers.py passed\n"
        "## 6. Learning & Knowledge Capture\n**Key Concepts:**\nAggregate subqueries.\n**Teach-back Questions:**\nWhy no N+1?\n"
    )

    def with_document(self, document, check):
        original = feature.read_feature
        try:
            feature.read_feature = lambda ticket, doc=document: (doc, None)
            return check()
        finally:
            feature.read_feature = original

    def test_tier_is_read_from_the_ssot_and_defaults_to_high(self):
        self.assertEqual(feature.ticket_tier("**Risk Tier:** normal\n"), "normal")
        self.assertEqual(feature.ticket_tier("**Risk Tier:**\n- High\n"), "high")
        self.assertEqual(feature.ticket_tier("**Risk Tier:** maybe\n"), "high")
        self.assertEqual(feature.ticket_tier("no tier here"), "high")
        lean_template = (ROOT / "docs/features/template/LEAN.md").read_text(encoding="utf-8")
        full_template = (ROOT / "docs/features/template/README.md").read_text(encoding="utf-8")
        self.assertEqual(feature.ticket_tier(lean_template), "normal")
        self.assertEqual(feature.ticket_tier(full_template), "high")

    def test_high_risk_template_labels_match_verification_and_learning_gates(self):
        full_template = (ROOT / "docs/features/template/README.md").read_text(encoding="utf-8")
        labels = [
            feature.RUNTIME_LABELS["high"],
            "Regression Evidence (paths, CI run or report)",
            "Security Verification (or N/A with rationale)",
            "Concepts Learned (concept, explanation, why it matters here)",
            "Implementation Walkthrough (request/data/event flow with real files and symbols)",
            "Design Decisions Understood (rationale, alternatives, trade-offs)",
            "Failure Modes and Debugging Notes",
            "Exercises / Teach-back Questions",
            "Knowledge Delta (proposed record IDs or N/A with rationale)",
            "Engineer Review (reviewer, date, feedback or gaps)"
        ]
        for label in labels:
            with self.subTest(label=label):
                self.assertIsNotNone(feature.field_body(full_template, label), label)

    def test_normal_tickets_need_only_the_lean_fields(self):
        self.assertEqual(self.with_document(self.LEAN, lambda: feature.check_analysis_evidence("C-1")), [])
        high = self.LEAN.replace("**Risk Tier:** normal", "**Risk Tier:** high")
        missing = self.with_document(high, lambda: feature.check_analysis_evidence("C-1"))
        self.assertTrue(any("Blast Radius" in item for item in missing))
        self.assertEqual(self.with_document(self.LEAN, lambda: feature.check_learning_evidence("C-1")), [])
        self.assertEqual(self.with_document(self.LEAN, lambda: feature.check_learning_evidence("C-1", {})), [])
        corrected_state = {"human_corrections": [{"summary": "Keep invoice totals tenant-scoped"}]}
        missing_learning = self.with_document(
            self.LEAN,
            lambda: feature.check_learning_evidence("C-1", corrected_state)
        )
        self.assertTrue(any("fresh session" in item for item in missing_learning))

    def test_human_correction_reopens_verify_and_invalidates_old_proof(self):
        with tempfile.TemporaryDirectory() as directory:
            original = (feature.ACTIVE_FILE, feature.FEATURE_STATE_DIR)
            try:
                feature.ACTIVE_FILE = Path(directory) / "active.json"
                feature.FEATURE_STATE_DIR = Path(directory) / "features"
                state = feature.default_state("C-1")
                state.update(
                    phase="learn",
                    verification_review={"verdict": "pass"},
                    approvals={"verify": {"ok": True}, "learn": {"ok": True}},
                    learning_test={"path": "tests/test_old.py"},
                    learning_runs={"red": {"exit_code": 1}, "green": {"exit_code": 0}}
                )
                feature.cmd_record_correction(["Expected", "invoice", "ownership", "to", "be", "checked"], state)
                updated = feature.load_state()
                self.assertEqual(updated["phase"], "verify")
                self.assertIsNone(updated["verification_review"])
                self.assertNotIn("verify", updated["approvals"])
                self.assertNotIn("learn", updated["approvals"])
                self.assertIsNone(updated["learning_test"])
                self.assertEqual(updated["learning_runs"], {})
            finally:
                feature.ACTIVE_FILE, feature.FEATURE_STATE_DIR = original

    def test_a_full_design_cannot_be_normal_risk(self):
        document = self.LEAN + "**Design Classification:**\nfull\n**Rationale:**\nNew service.\n"
        missing = self.with_document(document, lambda: feature.check_design_evidence("C-1"))
        self.assertTrue(any("high risk" in item for item in missing))
        reuse = self.LEAN + "**Design Classification:**\nExisting Design Reuse\n**Rationale:**\nColumns exist.\n"
        self.assertEqual(self.with_document(reuse, lambda: feature.check_design_evidence("C-1")), [])

    def test_normal_tickets_keep_plan_and_verify_as_human_gates(self):
        def human(tier):
            return set(feature.phase_order_for(tier)) - feature.auto_close_gates(tier)

        self.assertEqual(human("normal"), {"plan", "verify"})
        self.assertIn("learn", feature.auto_close_gates("normal"))
        self.assertEqual(human("high"), {"analysis", "design", "plan", "execute", "verify"})

    def test_normal_verify_gate_can_be_dropped(self):
        saved = feature.HUMAN_GATES_NORMAL
        try:
            feature.HUMAN_GATES_NORMAL = {"plan"}
            self.assertEqual(
                feature.auto_close_gates("normal"),
                {"analysis", "design", "execute", "verify", "learn"}
            )
        finally:
            feature.HUMAN_GATES_NORMAL = saved

    def test_config_rejects_normal_gates_without_plan(self):
        saved = feature.CONFIG
        try:
            workflow = dict(saved["workflow"], human_gates_normal=["verify"])
            feature.CONFIG = dict(saved, workflow=workflow)
            self.assertFalse(feature.validate_config())
            workflow["human_gates_normal"] = ["plan"]
            self.assertTrue(feature.validate_config())
        finally:
            feature.CONFIG = saved

    def test_a_recorded_commit_satisfies_the_sha_rule_and_mutation_follows_the_tier(self):
        state = {"completed_subtasks": ["SUB-1.1"], "current_subtask": None, "subtask_commits": {"SUB-1.1": "abc1234"}}
        self.assertEqual(self.with_document(self.LEAN, lambda: feature.check_execution_evidence("C-1", state)), [])
        high = self.LEAN.replace("**Risk Tier:** normal", "**Risk Tier:** high")
        missing = self.with_document(high, lambda: feature.check_execution_evidence("C-1", state))
        self.assertTrue(any("mutation check" in item for item in missing))
        no_commit = {**state, "subtask_commits": {}}
        missing = self.with_document(self.LEAN, lambda: feature.check_execution_evidence("C-1", no_commit))
        self.assertTrue(any("commit SHA" in item for item in missing))

    def test_complete_subtask_requires_a_new_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            saved = (feature.ACTIVE_FILE, feature.FEATURE_STATE_DIR, feature.read_feature, feature.git_head_full, feature.CONFIG)
            try:
                feature.ACTIVE_FILE = Path(directory) / "active.json"
                feature.FEATURE_STATE_DIR = Path(directory) / "features"
                feature.read_feature = lambda ticket, doc=self.LEAN: (doc, None)
                feature.CONFIG = {**feature.CONFIG, "execution": {**feature.CONFIG.get("execution", {}), "commit_per_subtask": True},
                                  "checks": {"enabled": False}, "diff_hygiene": {"enabled": False}}
                head = ["a" * 40]
                feature.git_head_full = lambda: head[0]
                state = feature.default_state("C-1")
                state["phase"] = "execute"
                feature.cmd_next_subtask(["SUB-1.1"], state)
                with self.assertRaisesRegex(ValueError, "Commit SUB-1.1 first"):
                    feature.cmd_complete_subtask(["SUB-1.1"], feature.load_state())
                head[0] = "b" * 40
                feature.cmd_complete_subtask(["SUB-1.1"], feature.load_state())
                self.assertEqual(feature.load_state()["subtask_commits"], {"SUB-1.1": "bbbbbbb"})
            finally:
                feature.ACTIVE_FILE, feature.FEATURE_STATE_DIR, feature.read_feature, feature.git_head_full, feature.CONFIG = saved

    def test_complete_subtask_is_blocked_by_hygiene_issues(self):
        with tempfile.TemporaryDirectory() as directory:
            saved = (feature.ACTIVE_FILE, feature.FEATURE_STATE_DIR, feature.read_feature,
                     feature.git_head_full, feature.check_diff_hygiene, feature.CONFIG)
            try:
                feature.ACTIVE_FILE = Path(directory) / "active.json"
                feature.FEATURE_STATE_DIR = Path(directory) / "features"
                feature.read_feature = lambda ticket, doc=self.LEAN: (doc, None)
                feature.CONFIG = {**feature.CONFIG, "checks": {"enabled": False}}
                head = ["a" * 40]
                feature.git_head_full = lambda: head[0]
                feature.check_diff_hygiene = lambda base: ["app/x.py: excuse comment added"]
                state = feature.default_state("C-1")
                state["phase"] = "execute"
                feature.cmd_next_subtask(["SUB-1.1"], state)
                head[0] = "b" * 40
                with self.assertRaisesRegex(ValueError, "excuse comment"):
                    feature.cmd_complete_subtask(["SUB-1.1"], feature.load_state())
                self.assertEqual(feature.load_state()["current_subtask"], "SUB-1.1")
            finally:
                (feature.ACTIVE_FILE, feature.FEATURE_STATE_DIR, feature.read_feature,
                 feature.git_head_full, feature.check_diff_hygiene, feature.CONFIG) = saved

    def test_invariants_are_required_for_normal_analysis(self):
        document = self.LEAN.replace("Counts never go negative.", "-")
        missing = self.with_document(document, lambda: feature.check_analysis_evidence("C-1"))
        self.assertTrue(any("Invariants" in item for item in missing))

    def test_feature_map_rejects_empty_and_placeholder_rows(self):
        header = "# Feature Map\n\n## User-facing Features\n| Action | Outcome |\n|---|---|\n"
        self.assertEqual(feature.feature_map_problems(header + "| Log in | Dashboard loads |\n"), [])
        self.assertTrue(any("no rows" in item for item in feature.feature_map_problems(header)))
        for row in ["| [action] | Dashboard loads |", "| Log in | {{outcome}} |", "| Log in | |", "| Log in | TBD |"]:
            with self.subTest(row=row):
                problems = feature.feature_map_problems(header + row + "\n\n## Verification Rules\n- keep rows real\n")
                self.assertTrue(any("placeholder" in item for item in problems), problems)
        self.assertTrue(feature.feature_map_problems("# Feature Map\n\n## Other\n"))
        self.assertEqual(feature.feature_map_problems("## User-facing Features\n- Log in: dashboard loads\n"), [])
        shipped = (ROOT / "docs" / "FEATURE_MAP.md").read_text(encoding="utf-8")
        self.assertEqual(feature.feature_map_problems(shipped), [])

    def test_covered_flows_must_exist_and_appear_in_proof(self):
        feature_map = (
            "## User-facing Features\n| Feature | Outcome |\n|---|---|\n"
            "| Log in | Dashboard loads |\n| Export invoices | CSV downloads |\n"
        )
        self.assertEqual(feature.feature_map_flow_names(feature_map), ["Log in", "Export invoices"])
        self.assertEqual(feature.covered_flows("- Log in\n- `Export invoices`"), ["Log in", "Export invoices"])
        self.assertEqual(feature.covered_flows("Log in, Export invoices"), ["Log in", "Export invoices"])
        document = "**Feature Map Flows Covered:**\n- Log in\n- Export invoices\n**Runtime Check:**\nok\n"
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            (evidence / "verify-session.md").write_text("Log in: dashboard loaded.\n", encoding="utf-8")
            problems = feature.covered_flow_problems(document, feature_map, evidence)
            self.assertEqual(len(problems), 1)
            self.assertIn("Export invoices", problems[0])
            (evidence / "review.md").write_text("Verdict: PASS\nExport invoices: CSV opened.\n", encoding="utf-8")
            self.assertEqual(feature.covered_flow_problems(document, feature_map, evidence), [])
            renamed = document.replace("Export invoices", "Export bills")
            self.assertTrue(any("not a row" in item for item in feature.covered_flow_problems(renamed, feature_map, evidence)))

    def test_verification_requires_config_and_independent_user_proof(self):
        self.assertEqual(feature.check_verification_config("C-1"), [])

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs").mkdir(parents=True)
            (root / "docs" / "FEATURE_MAP.md").write_text(
                "# Feature Map\n\n## User-facing Features\n| Action | Outcome |\n|---|---|\n"
                "| Start a feature | SSOT is created |\n",
                encoding="utf-8"
            )
            evidence = root / "artifacts" / "verification" / "C-1"
            evidence.mkdir(parents=True)
            (evidence / "verify_commands.log").write_text("unit checks passed", encoding="utf-8")
            (evidence / "user_flow_commands.log").write_text("CLI journey passed", encoding="utf-8")
            home = root / "home"
            transcript = home / ".claude" / "projects" / "-repo" / "reviewer-session.jsonl"
            transcript.parent.mkdir(parents=True)
            transcript.write_text('{"type":"user"}\n', encoding="utf-8")
            saved_home = os.environ.get("HOME")
            os.environ["HOME"] = str(home)
            (evidence / "verify-session.md").write_text(
                "Start a feature: ran start, checked status, expected and actual output matched.",
                encoding="utf-8"
            )
            report = evidence / "review.md"
            report.write_text("Verdict: PASS\nReviewed flows and evidence.", encoding="utf-8")

            saved = (
                feature.CONFIG, feature.read_feature, feature.project_root,
                feature.ticket_evidence_dir, feature.git_head_full,
                feature.git_worktree_fingerprint
            )
            document = (
                "**Risk Tier:** normal\n"
                "## Verify\n"
                "**Test Commands and Results:**\nunit checks passed\n"
                "**Feature Map Flows Covered:**\n- Start a feature\n"
                "**Runtime Check:**\nCLI output matched expectations\n"
                "**User-Level Evidence Artifacts:**\nartifacts/verification/C-1/verify-session.md\n"
                "**Known Limitations / Unverified Items:**\nNone.\n"
            )
            try:
                feature.CONFIG = {
                    **saved[0],
                    "checks": {
                        "enabled": True,
                        "verify_commands": ["python -m unittest"],
                        "user_flow_commands": ["python -m unittest tests.test_cli_flows"]
                    },
                    "verification": {
                        "feature_map": "docs/FEATURE_MAP.md",
                        "evidence_dir": "artifacts/verification",
                        "normal_review_models": ["sonnet", "opus"],
                        "blocked_review_models": ["haiku"]
                    }
                }
                feature.read_feature = lambda ticket: (document, None)
                feature.project_root = lambda: root
                feature.ticket_evidence_dir = lambda ticket: evidence
                feature.git_head_full = lambda: "abc1234"
                feature.git_worktree_fingerprint = lambda: "worktree-1"
                state = {
                    "builder_session_nonce": "builder-session",
                    "verification_review": {
                        "reviewer_session_nonce": "fresh-reviewer",
                        "claude_session_id": "reviewer-session",
                        "claude_transcript_path": str(transcript),
                        "verdict": "pass",
                        "reviewed_revision": "abc1234",
                        "reviewed_worktree_sha256": "worktree-1",
                        "report_path": "artifacts/verification/C-1/review.md",
                        "report_sha256": feature.file_sha256(report),
                        "model": "sonnet"
                    }
                }
                self.assertEqual(feature.check_verification_evidence("C-1", state), [])

                feature.read_feature = lambda ticket: (document.replace("- Start a feature", "Log in"), None)
                unknown = feature.check_verification_evidence("C-1", state)
                self.assertTrue(any("not a row in the Feature Map" in item for item in unknown), unknown)
                feature.read_feature = lambda ticket: (document, None)

                state["builder_sessions"] = ["reviewer-session"]
                self_review = feature.check_verification_evidence("C-1", state)
                self.assertTrue(any("ran builder commands" in item for item in self_review))
                state["builder_sessions"] = ["builder-session"]
                anonymous = dict(state["verification_review"], claude_session_id=None)
                missing_identity = feature.check_verification_evidence("C-1", dict(state, verification_review=anonymous))
                self.assertTrue(any("No Claude session identity" in item for item in missing_identity))
                forged = dict(state["verification_review"], claude_session_id="other-session")
                forged_identity = feature.check_verification_evidence("C-1", dict(state, verification_review=forged))
                self.assertTrue(any("does not belong" in item for item in forged_identity))
                (evidence / "verify-session.md").unlink()
                (evidence / "user_flow_commands.log").unlink()
                missing_proof = feature.check_verification_evidence("C-1", state)
                self.assertTrue(any("user-flow command output" in item or "user-level proof" in item for item in missing_proof))
            finally:
                (
                    feature.CONFIG, feature.read_feature, feature.project_root,
                    feature.ticket_evidence_dir, feature.git_head_full,
                    feature.git_worktree_fingerprint
                ) = saved
                if saved_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = saved_home

class DeterministicCheckTests(unittest.TestCase):
    DIFF = (
        "+++ b/apps/web/src/a.tsx\n+const x: any = 1;\n+const y = z as any;\n+const ok: string = 'any';\n"
        "+++ b/apps/api/app/b.py\n+value = 1  # hack around it\n+count: any = 0\n+# temporary directory for uploads\n"
        "+++ b/docs/features/X/README.md\n+# TODO list\n+**Risks:** any change\n"
        "+++ /dev/null\n+// FIXME\n"
    )

    def test_hygiene_flags_code_only_and_any_only_in_typescript(self):
        issues = feature.hygiene_issues(self.DIFF)
        self.assertEqual(len(issues), 3)
        self.assertEqual(sum("TypeScript" in item for item in issues), 2)
        self.assertTrue(any("b.py" in item and "excuse" in item for item in issues))
        self.assertFalse(any("README.md" in item for item in issues))

    def test_hygiene_flags_can_be_turned_off(self):
        saved = feature.CONFIG
        try:
            feature.CONFIG = {**saved, "diff_hygiene": {"enabled": True, "block_excuse_comments": False, "block_ts_any": False}}
            self.assertEqual(feature.hygiene_issues(self.DIFF), [])
        finally:
            feature.CONFIG = saved

    def test_configured_checks_run_only_when_enabled(self):
        saved = (
            feature.CONFIG, feature.project_root, feature.ticket_evidence_dir
        )
        try:
            with tempfile.TemporaryDirectory() as directory:
                evidence = Path(directory) / "evidence"
                feature.project_root = lambda: Path(directory)
                feature.ticket_evidence_dir = lambda ticket: evidence
                feature.CONFIG = {**saved[0], "checks": {"enabled": False, "verify_commands": ["exit 3"]}}
                failures = feature.run_configured_checks("verify_commands", "TEST-1")
                self.assertTrue(any("checks.enabled is false" in item for item in failures))
                feature.CONFIG = {**saved[0], "checks": {"enabled": True, "verify_commands": ["true", "exit 3"]}}
                failures = feature.run_configured_checks("verify_commands", "TEST-1")
                self.assertEqual(len(failures), 1)
                self.assertIn("exit 3", failures[0])
                self.assertTrue((evidence / "verify_commands.log").is_file())
        finally:
            feature.CONFIG, feature.project_root, feature.ticket_evidence_dir = saved


class SprintGateTests(unittest.TestCase):
    def test_numbered_learning_heading_is_recognized(self):
        sprint = load_module("ai_sprint_gates", "scripts/ai-sprint.py")
        template = (ROOT / "docs/sprints/templates/LEARNING_PACK.md").read_text(encoding="utf-8")
        issue = sprint.section_issue(template, "Sprint learning overview")
        self.assertIn("placeholder", issue)
        filled = "## 1. Sprint learning overview\n\nIdempotency is enforced in src/payments.py.\n"
        self.assertIsNone(sprint.section_issue(filled, "Sprint learning overview"))

    def test_template_tables_and_checklists_do_not_count_as_done(self):
        sprint = load_module("ai_sprint_gates", "scripts/ai-sprint.py")
        plan = (ROOT / "docs/sprints/templates/SPRINT_PLAN.md").read_text(encoding="utf-8")
        self.assertIn("placeholder", sprint.section_issue(plan, "Success measures"))
        self.assertIn("unchecked", sprint.section_issue(plan, "Sprint acceptance criteria"))

    def test_feature_must_be_finalized_and_delta_items_must_be_approved(self):
        sprint = load_module("ai_sprint_gates", "scripts/ai-sprint.py")
        with tempfile.TemporaryDirectory() as directory:
            self.assertIn("missing", sprint.feature_finalized_error("PAY-1", directory))
            path = Path(directory) / "PAY-1.json"
            path.write_text(json.dumps({"phase": "analysis"}), encoding="utf-8")
            self.assertIn("analysis", sprint.feature_finalized_error("PAY-1", directory))
            path.write_text(json.dumps({"phase": "final", "finalized_at": "2026-11-13T00:00:00Z"}), encoding="utf-8")
            self.assertIsNone(sprint.feature_finalized_error("PAY-1", directory))
        draft = {
            "id": "concept.idempotency",
            "type": "concept",
            "scope": "project",
            "project_id": "sample",
            "title": "Idempotency",
            "summary": "Safe duplicate handling",
            "content": "One key produces one result.",
            "version": "1.0.0",
            "status": "draft",
            "provenance": {"source_type": "source_code", "captured_at": "2026-01-01T00:00:00Z"},
            "sources": [{"uri": "src/payments.py", "source_type": "source_code"}],
            "access": {"visibility": "project"},
        }
        errors = sprint.knowledge_delta_errors({"sprint_id": "S1", "items": [draft]}, "S1")
        self.assertTrue(any("approved, deprecated, or superseded" in error for error in errors))
        self.assertEqual(sprint.knowledge_delta_errors({"sprint_id": "S1", "items": []}, "S1"), [])


class CommitMessageTests(unittest.TestCase):
    def test_valid_commit(self):
        policy = {"types": ["feat", "fix"], "max_chars": 72, "forbidden_punctuation": [".", ";", ":"]}
        self.assertTrue(commit.validate_message("feat(api): add payment endpoint", policy)[0])

    def test_invalid_type_and_punctuation(self):
        policy = {"types": ["feat", "fix"], "max_chars": 72, "forbidden_punctuation": [".", ";", ":"], "imperative": True}
        self.assertFalse(commit.validate_message("unknown(api): add endpoint", policy)[0])
        valid, error = commit.validate_message("feat(api): add endpoint.", policy)
        self.assertFalse(valid)
        self.assertIn("forbidden punctuation", error)

    def test_punctuation_list_and_imperative_are_enforced(self):
        allowed = {"types": ["feat"], "max_chars": 72, "forbidden_punctuation": [], "imperative": False}
        self.assertTrue(commit.validate_message("feat(api): add endpoint.", allowed)[0])
        self.assertTrue(commit.validate_message("feat(api): added endpoint", allowed)[0])
        imperative = {"types": ["feat"], "max_chars": 72, "forbidden_punctuation": [], "imperative": True}
        self.assertFalse(commit.validate_message("feat(api): added endpoint", imperative)[0])


if __name__ == "__main__":
    unittest.main()
