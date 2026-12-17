"""User-facing CLI journey tests used by the v5.1 VERIFY gate."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CliJourneyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.project = Path(self.temp.name)
        (self.project / "scripts").mkdir()
        (self.project / "docs" / "features" / "template").mkdir(parents=True)

        shutil.copy2(ROOT / ".ai-workflow.yaml", self.project / ".ai-workflow.yaml")
        shutil.copy2(ROOT / "scripts" / "ai-feature.py", self.project / "scripts" / "ai-feature.py")
        shutil.copy2(
            ROOT / "docs" / "features" / "template" / "LEAN.md",
            self.project / "docs" / "features" / "template" / "LEAN.md"
        )
        shutil.copy2(
            ROOT / "docs" / "features" / "template" / "README.md",
            self.project / "docs" / "features" / "template" / "README.md"
        )
        (self.project / "docs" / "FEATURE_MAP.md").write_text(
            "# Feature Map\n\n## User-facing Features\n| Action | Outcome |\n|---|---|\n",
            encoding="utf-8"
        )

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        env = dict(os.environ, GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                   GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        result = subprocess.run(["git", *args], cwd=str(self.project), capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def init_git(self):
        (self.project / ".gitignore").write_text(
            "home/\n.ai-workflow/\n.ai-workflow-state.json\n__pycache__/\n", encoding="utf-8")
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore(test): initial project")
        self.git("checkout", "-q", "-b", "feature")

    def commit_all(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def run_cli(self, *args, session=None):
        env = dict(os.environ)
        for key in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_TRANSCRIPT_PATH"):
            env.pop(key, None)
        home = self.project / "home"
        env["HOME"] = str(home)  # transcripts are checked under $HOME/.claude/projects
        if session:
            transcript = home / ".claude" / "projects" / "-project" / f"{session}.jsonl"
            transcript.parent.mkdir(parents=True, exist_ok=True)
            transcript.write_text('{"type":"user"}\n', encoding="utf-8")
            env.update(HOME=str(home), CLAUDE_CODE_SESSION_ID=session, CLAUDE_CODE_TRANSCRIPT_PATH=str(transcript))
        return subprocess.run(
            [sys.executable, str(self.project / "scripts" / "ai-feature.py"), *args],
            cwd=str(self.project),
            capture_output=True,
            text=True,
            check=False,
            env=env
        )

    def test_start_and_status_journey(self):
        started = self.run_cli("start", "FLOW-001", "--tier", "normal")
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("Started feature FLOW-001", started.stdout)
        self.assertTrue((self.project / "docs" / "features" / "FLOW-001" / "README.md").is_file())

        status = self.run_cli("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("Active ticket:         FLOW-001", status.stdout)
        self.assertIn("Phase:                 analysis", status.stdout)
        self.assertIn("Risk tier:             normal", status.stdout)

    def test_v51_configuration_is_accepted_by_cli(self):
        result = self.run_cli("validate-config")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Configuration valid (v5.1.0)", result.stdout)


    def use_v50_config(self, verify_command):
        config = (ROOT / ".ai-workflow.yaml").read_text(encoding="utf-8")
        config = config.replace('version: "5.1.0"', 'version: "5.0.0"')
        config = re.sub(r"(?m)^  verify_commands: .*$", "  verify_commands: [" + json.dumps(verify_command) + "]", config)
        (self.project / ".ai-workflow.yaml").write_text(config, encoding="utf-8")
        (self.project / "docs" / "FEATURE_MAP.md").unlink()

    def move_to_verify(self, ticket):
        started = self.run_cli("start", ticket, "--tier", "normal")
        self.assertEqual(started.returncode, 0, started.stderr)
        state_path = self.project / ".ai-workflow" / "state" / "features" / f"{ticket}.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["phase"] = "verify"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        ssot = self.project / "docs" / "features" / ticket / "README.md"
        text = ssot.read_text(encoding="utf-8")
        text = text.replace("**Test Commands and Results:**", "**Test Commands and Results:**\npytest passed")
        text = text.replace("**Runtime Check:**", "**Runtime Check:**\nCustomer list loads")
        text = text.replace("**Known Limitations / Unverified Items:**", "**Known Limitations / Unverified Items:**\nNone.")
        ssot.write_text(text, encoding="utf-8")
        return state_path

    def test_v50_config_verifies_with_v5_rules(self):
        self.use_v50_config("python -m compileall -q scripts")
        state_path = self.move_to_verify("LEG-001")
        approved = self.run_cli("approve", "verify")
        self.assertEqual(approved.returncode, 0, approved.stdout + approved.stderr)
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["phase"], "learn")
        self.assertFalse((self.project / "artifacts").exists(), "v5.0 checks must not write v5.1 evidence logs")

    def test_v50_config_still_blocks_on_failing_checks(self):
        self.use_v50_config("python -m no_such_module_for_v50_test")
        self.move_to_verify("LEG-002")
        blocked = self.run_cli("approve", "verify")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("configured checks failed", blocked.stderr)
        self.assertNotIn("Feature Map", blocked.stderr)


    def test_builder_session_cannot_record_its_own_review(self):
        started = self.run_cli("start", "REV-001", "--tier", "normal", session="builder-1")
        self.assertEqual(started.returncode, 0, started.stderr)
        state_path = self.project / ".ai-workflow" / "state" / "features" / "REV-001.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(state["builder_sessions"], ["builder-1"])
        state["phase"] = "verify"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        self.init_git()
        report = self.project / "artifacts" / "verification" / "REV-001" / "review.md"
        report.parent.mkdir(parents=True)
        report.write_text("Verdict: PASS\nChecked the start journey.\n", encoding="utf-8")
        args = ("record-review", "reviewer-nonce-1", "sonnet", "pass", "artifacts/verification/REV-001/review.md")

        (self.project / "scripts" / "late.py").write_text("x = 1\n", encoding="utf-8")
        dirty = self.run_cli(*args, session="reviewer-1")
        self.assertNotEqual(dirty.returncode, 0)
        self.assertIn("Commit the work before recording the review", dirty.stderr)
        (self.project / "scripts" / "late.py").unlink()

        own = self.run_cli(*args, session="builder-1")
        self.assertNotEqual(own.returncode, 0)
        self.assertIn("ran builder commands", own.stderr)
        anonymous = self.run_cli(*args)
        self.assertNotEqual(anonymous.returncode, 0)
        self.assertIn("No Claude session identity", anonymous.stderr)
        fresh = self.run_cli(*args, session="reviewer-1")
        self.assertEqual(fresh.returncode, 0, fresh.stderr)
        review = json.loads(state_path.read_text(encoding="utf-8"))["verification_review"]
        self.assertEqual(review["claude_session_id"], "reviewer-1")
        record = json.loads((report.parent / "verification-record.json").read_text(encoding="utf-8"))
        self.assertEqual(record["review"]["claude_session_id"], "reviewer-1")
        self.assertEqual(record["builder_sessions"], ["builder-1"])

    def test_ci_audit_accepts_committed_evidence_and_rejects_later_code(self):
        config = (ROOT / ".ai-workflow.yaml").read_text(encoding="utf-8")
        config = re.sub(r"(?m)^  verify_commands: .*$", '  verify_commands: ["python -m compileall -q scripts"]', config)
        config = re.sub(r"(?m)^  user_flow_commands: .*$", '  user_flow_commands: ["python scripts/ai-feature.py validate-config"]', config)
        (self.project / ".ai-workflow.yaml").write_text(config, encoding="utf-8")
        (self.project / "docs" / "FEATURE_MAP.md").write_text(
            "# Feature Map\n\n## User-facing Features\n| Feature | Outcome |\n|---|---|\n"
            "| Start a feature | SSOT and state exist |\n", encoding="utf-8")
        self.init_git()
        started = self.run_cli("start", "AUD-001", "--tier", "normal", session="builder-3")
        self.assertEqual(started.returncode, 0, started.stderr)
        state_path = self.project / ".ai-workflow" / "state" / "features" / "AUD-001.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["phase"] = "verify"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        ssot = self.project / "docs" / "features" / "AUD-001" / "README.md"
        text = ssot.read_text(encoding="utf-8")
        for label, value in [
            ("Test Commands and Results", "compileall passed"),
            ("Feature Map Flows Covered", "- Start a feature"),
            ("Runtime Check", "start printed the ticket"),
            ("User-Level Evidence Artifacts", "artifacts/verification/AUD-001/verify-session.md"),
            ("Known Limitations / Unverified Items", "None."),
        ]:
            text = text.replace(f"**{label}:**", f"**{label}:**\n{value}", 1)
        ssot.write_text(text, encoding="utf-8")
        self.commit_all("feat(test): build the feature")

        verified = self.run_cli("verify", session="builder-3")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        evidence = self.project / "artifacts" / "verification" / "AUD-001"
        (evidence / "verify-session.md").write_text("Start a feature: ran start, SSOT created.\n", encoding="utf-8")
        (evidence / "review.md").write_text("Verdict: PASS\nStart a feature checked.\n", encoding="utf-8")
        reviewed = self.run_cli("record-review", "reviewer-nonce-3", "sonnet", "pass",
                                "artifacts/verification/AUD-001/review.md", session="reviewer-3")
        self.assertEqual(reviewed.returncode, 0, reviewed.stderr)
        approved = self.run_cli("approve", "verify")
        self.assertEqual(approved.returncode, 0, approved.stdout + approved.stderr)
        self.commit_all("docs(test): add verification evidence")

        audit = self.run_cli("ci-audit", "--base", "main")
        self.assertEqual(audit.returncode, 0, audit.stdout + audit.stderr)
        self.assertIn("Verification audit passed for: AUD-001", audit.stdout)

        (self.project / "scripts" / "late.py").write_text("x = 1\n", encoding="utf-8")
        self.commit_all("feat(test): sneak in code after review")
        late = self.run_cli("ci-audit", "--base", "main", "--skip-checks")
        self.assertNotEqual(late.returncode, 0)
        self.assertIn("Files changed after the review: scripts/late.py", late.stderr)

        self.git("reset", "-q", "--hard", "HEAD~1")
        record_path = evidence / "verification-record.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record.pop("verify_approved_at")
        record_path.write_text(json.dumps(record), encoding="utf-8")
        self.commit_all("docs(test): drop the approval")
        unapproved = self.run_cli("ci-audit", "--base", "main", "--skip-checks")
        self.assertNotEqual(unapproved.returncode, 0)
        self.assertIn("approve verify", unapproved.stderr)

    def test_builder_session_cannot_author_the_learning_test(self):
        started = self.run_cli("start", "LRN-001", "--tier", "normal", session="builder-2")
        self.assertEqual(started.returncode, 0, started.stderr)
        state_path = self.project / ".ai-workflow" / "state" / "features" / "LRN-001.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["phase"] = "learn"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        (self.project / "tests").mkdir()
        (self.project / "tests" / "test_regression.py").write_text("def test_it():\n    assert True\n", encoding="utf-8")
        args = ("record-learning-test", "author-nonce-1", "sonnet", "tests/test_regression.py")

        own = self.run_cli(*args, session="builder-2")
        self.assertNotEqual(own.returncode, 0)
        self.assertIn("ran builder commands", own.stderr)
        fresh = self.run_cli(*args, session="author-2")
        self.assertEqual(fresh.returncode, 0, fresh.stderr)
        test = json.loads(state_path.read_text(encoding="utf-8"))["learning_test"]
        self.assertEqual(test["claude_session_id"], "author-2")

    def test_session_start_hook_exports_identity(self):
        env_file = self.project / "claude.env"
        event = {"session_id": "abc-123", "source": "startup", "transcript_path": "/t/abc-123.jsonl"}
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "claude-session-start.py")],
            input=json.dumps(event), capture_output=True, text=True, check=False,
            env=dict(os.environ, CLAUDE_ENV_FILE=str(env_file))
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        exported = env_file.read_text(encoding="utf-8")
        self.assertIn("CLAUDE_CODE_SESSION_ID=abc-123", exported)
        self.assertIn("CLAUDE_CODE_TRANSCRIPT_PATH=/t/abc-123.jsonl", exported)
        self.assertIn("CLAUDE_CODE_MODEL_ID=unknown", exported)


if __name__ == "__main__":
    unittest.main()
