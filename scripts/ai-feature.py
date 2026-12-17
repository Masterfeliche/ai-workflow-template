#!/usr/bin/env python3
"""Feature workflow state and evidence gates (v5.1).

Normal: 6 phases; human gates plan and verify (verify optional via config).
High-risk: 7 phases, 5 human gates.
Token-lean: shorter SSOT, no separate doc commits.

Uses only the Python standard library.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verification_gates import (
    register_session, record_human_correction, validate_verification,
    validate_learning, run_configured_commands, validate_v51_config,
    diff_hash, transcript_problem,
)

CONFIG_FILE = Path(".ai-workflow.yaml")
TICKET_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SUBTASK_PATTERN = re.compile(r"^SUB-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)+$")

# --- Minimal YAML parser (stdlib only) ---

def strip_comment(line):
    single = double = False
    for i, char in enumerate(line):
        if char == "'" and not double:
            single = not single
        elif char == '"' and not single:
            double = not double
        elif char == "#" and not single and not double:
            return line[:i]
    return line


def parse_scalar(raw):
    value = raw.strip()
    if value == "":
        return None
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    if value.lower() == "true":
        return True
    if value.lower() == "false":
        return False
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        return [] if not inner else [parse_scalar(part) for part in inner.split(",")]
    return value


def parse_yaml_block(lines, index, indent):
    result = None
    i = index
    while i < len(lines):
        current_indent, content = lines[i]
        if current_indent < indent:
            break
        if current_indent > indent:
            raise ValueError(f"Unexpected YAML indentation at line {i + 1}")
        if content.startswith("- "):
            if result is None:
                result = []
            if not isinstance(result, list):
                raise ValueError(f"Mixed YAML list and mapping at line {i + 1}")
            result.append(parse_scalar(content[2:]))
            i += 1
            continue
        if result is None:
            result = {}
        if not isinstance(result, dict) or ":" not in content:
            raise ValueError(f"Expected YAML mapping at line {i + 1}")
        key, _, rest = content.partition(":")
        key, rest = key.strip(), rest.strip()
        if not key:
            raise ValueError(f"Empty YAML key at line {i + 1}")
        if rest:
            result[key] = parse_scalar(rest)
            i += 1
        elif i + 1 < len(lines) and lines[i + 1][0] > indent:
            result[key], i = parse_yaml_block(lines, i + 1, lines[i + 1][0])
        else:
            result[key] = None
            i += 1
    return result, i


def load_config():
    if not CONFIG_FILE.exists():
        return {}
    lines = []
    for raw in CONFIG_FILE.read_text(encoding="utf-8").splitlines():
        content = strip_comment(raw).rstrip()
        if not content.strip():
            continue
        indent = len(content) - len(content.lstrip(" "))
        lines.append((indent, content.strip()))
    if not lines:
        return {}
    parsed, _ = parse_yaml_block(lines, 0, lines[0][0])
    return parsed or {}


def config_value(config, *keys, default=None):
    node = config
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def flag_enabled(*keys, default=True):
    return config_value(CONFIG, *keys, default=default) is not False


try:
    CONFIG = load_config()
except (OSError, ValueError) as exc:
    print(f"Configuration error: {exc}", file=sys.stderr)
    CONFIG = {}

# v5.1 verification gates apply only to v5.1 configs; 5.0 configs keep v5 behaviour.
IS_V51 = config_value(CONFIG, "version") == "5.1.0"
LEGACY_VERSIONS = ("5.0.0", "4.0.0", "3.2.0")

# --- Phase definitions ---

PHASES_NORMAL = config_value(CONFIG, "workflow", "phases", default=["analysis", "plan", "execute", "verify", "final"])
PHASES_HIGH = config_value(CONFIG, "workflow", "phases_high",
    default=["analysis", "design", "plan", "execute", "verify", "learn", "final"])
HUMAN_GATES_NORMAL = set(config_value(CONFIG, "workflow", "human_gates_normal", default=["plan", "verify"]))
HUMAN_GATES_HIGH = set(config_value(CONFIG, "workflow", "human_gates_high",
    default=["analysis", "design", "plan", "execute", "verify"]))

ACTIVE_FILE = Path(config_value(CONFIG, "state", "file", default=".ai-workflow-state.json"))
FEATURE_STATE_DIR = Path(config_value(CONFIG, "state", "feature_dir", default=".ai-workflow/state/features"))
TEMPLATE_PATH = Path(config_value(CONFIG, "templates", "feature_source", default="docs/features/template/README.md"))
LEAN_TEMPLATE_PATH = Path(config_value(CONFIG, "templates", "feature_source_lean", default="docs/features/template/LEAN.md"))
INTELLIGENCE_ARTIFACTS = config_value(CONFIG, "intelligence", "artifacts", default={})

FEATURE_ANALYSIS_SECTIONS = [
    " ".join(part.capitalize() for part in str(name).split("_"))
    for name in config_value(CONFIG, "feature_analysis", "required_sections", default=[])
]
LEAN_ANALYSIS_SECTIONS = [
    " ".join(part.capitalize() for part in str(name).split("_"))
    for name in config_value(CONFIG, "feature_analysis", "lean_required_sections",
        default=["goal", "execution_path", "affected_files", "risks", "test_impact"])
]

NOT_GENERATED_MARKER = "not yet generated"
LABEL_LINE = re.compile(r"^\*\*[^*]+:\*\*\s*$")
CLASSIFICATION_ALIASES = {
    "full": "full", "targeted": "targeted",
    "existing design": "existing_design", "existing design reuse": "existing_design",
    "not required": "not_required",
}
EVIDENCE_HEADINGS = {
    "analysis": "Analysis", "design": "Design",
    "plan": "Plan", "execute": "Log",
    "verify": "Verify", "learn": "Learning",
}
EVIDENCE_HEADINGS_V4 = {
    "analysis": "Feature Analysis", "design": "System Design Assessment",
    "plan": "Implementation Plan", "execute": "Execution Log",
    "verify": "Verification", "learn": "Learning & Knowledge Capture",
}
RISK_TIERS = ("normal", "high")

# --- Tier-aware helpers ---

def phases_for(tier):
    return PHASES_HIGH if tier == "high" else PHASES_NORMAL

def human_gates_for(tier):
    return HUMAN_GATES_HIGH if tier == "high" else HUMAN_GATES_NORMAL

def auto_close_gates(tier):
    phases = set(phases_for(tier)) - {"idle", "final"}
    return phases - human_gates_for(tier)

def transitions_for(tier):
    phases = phases_for(tier)
    return {phases[i]: phases[i + 1] for i in range(len(phases) - 1)}

def phase_order_for(tier):
    return [p for p in phases_for(tier) if p not in ("idle", "final")]

# --- Utilities ---

def utc_now():
    return datetime.now(timezone.utc).isoformat()

def validate_ticket(ticket):
    if not TICKET_PATTERN.fullmatch(ticket or "") or ticket in {".", ".."}:
        raise ValueError("Ticket ID must match [A-Za-z0-9][A-Za-z0-9._-]{0,63}")
    return ticket

def feature_readme(ticket):
    validate_ticket(ticket)
    return Path("docs/features") / ticket / "README.md"

def feature_state_path(ticket):
    validate_ticket(ticket)
    return FEATURE_STATE_DIR / f"{ticket}.json"

def default_state(ticket=None):
    return {
        "ticket_id": ticket,
        "phase": "analysis" if ticket else "idle",
        "intelligence_status": "unknown",
        "current_subtask": None,
        "completed_subtasks": [],
        "approvals": {},
        "repository_revision": None,
        "ticket_base_revision": None,
        "builder_session": None,
        "reviewer_sessions": [],
        "learner_session": None,
        "human_corrections": [],
        "verification_run": None,
        "updated_at": None,
    }

def atomic_json_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with handle:
            json.dump(value, handle, indent=2)
            handle.write("\n")
        os.replace(handle.name, path)
    finally:
        if os.path.exists(handle.name):
            os.unlink(handle.name)

def read_json(path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)

def load_state():
    if not ACTIVE_FILE.exists():
        return default_state()
    active = read_json(ACTIVE_FILE)
    ticket = active.get("active_ticket_id") or active.get("ticket_id")
    if not ticket:
        return default_state()
    validate_ticket(ticket)
    per_feature = feature_state_path(ticket)
    if per_feature.exists():
        state = default_state(ticket)
        state.update(read_json(per_feature))
        return state
    state = default_state(ticket)
    state.update(active)
    return state

def save_state(state):
    state["updated_at"] = utc_now()
    ticket = state.get("ticket_id")
    if ticket:
        validate_ticket(ticket)
        atomic_json_write(feature_state_path(ticket), state)
        atomic_json_write(ACTIVE_FILE, {
            "active_ticket_id": ticket,
            "updated_at": state["updated_at"],
            "state_version": 4,
        })
    else:
        atomic_json_write(ACTIVE_FILE, {"active_ticket_id": None, "updated_at": state["updated_at"], "state_version": 4})

def git_revision():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None

def git_head_full():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None

# --- Document parsing ---

def section_body(document, heading):
    lines = document.splitlines()
    start = None
    pattern = re.compile(r"^##\s+.*" + re.escape(heading) + r".*$", re.IGNORECASE)
    for index, line in enumerate(lines):
        if pattern.match(line):
            start = index + 1
            break
    if start is None:
        return None
    for end in range(start, len(lines)):
        if lines[end].startswith("## "):
            return "\n".join(lines[start:end]).strip()
    return "\n".join(lines[start:]).strip()


def section_body_phase(document, phase):
    body = section_body(document, EVIDENCE_HEADINGS[phase])
    if body is None and phase in EVIDENCE_HEADINGS_V4:
        body = section_body(document, EVIDENCE_HEADINGS_V4[phase])
    return body

def field_body(document, label):
    lines = document.splitlines()
    pattern = re.compile(r"^\*\*" + re.escape(label) + r":\*\*\s*(.*)$", re.IGNORECASE)
    for index, line in enumerate(lines):
        match = pattern.match(line.strip())
        if not match:
            continue
        values = [match.group(1).strip()] if match.group(1).strip() else []
        for following in lines[index + 1:]:
            stripped = following.strip()
            if not stripped:
                continue
            if stripped.startswith("## ") or stripped == "---" or LABEL_LINE.fullmatch(stripped):
                break
            values.append(stripped)
        return "\n".join(values).strip()
    return None

def is_placeholder(value):
    if value is None:
        return True
    text = value.strip()
    if not text or re.fullmatch(r"[-*\s]+", text):
        return True
    if "{{" in text and "}}" in text:
        return True
    if text.lower() in {"todo", "tbd", "none", "n/a"}:
        return True
    return False

def normalize_classification(raw):
    if not raw or not str(raw).strip():
        return None
    line = raw.splitlines()[0].strip()
    line = re.sub(r"^[-*]\s+", "", line).strip().lower().rstrip(".")
    line = re.sub(r"[\s_-]+", " ", line).strip()
    return CLASSIFICATION_ALIASES.get(line)

def read_feature(ticket):
    path = feature_readme(ticket)
    if not path.exists():
        return None, f"SSOT README does not exist: {path}"
    return path.read_text(encoding="utf-8"), None

def ticket_tier(document):
    body = field_body(document or "", "Risk Tier") or ""
    match = re.match(r"\s*[-*]?\s*(normal|high)\b", body, re.I)
    return match.group(1).lower() if match else "high"

def tier_of(ticket):
    document, _ = read_feature(ticket)
    return ticket_tier(document)

# --- Evidence checks ---

def planned_subtasks(document):
    body = section_body_phase(document, "plan") or ""
    result = []
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        if re.match(r"^\|\s*-+\s*\|", stripped) or re.match(r"^\|\s*Subtask Key\s*\|", stripped, re.I):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) >= 3 and SUBTASK_PATTERN.fullmatch(cells[0]):
            if not cells[1] or not cells[2]:
                continue
            result.append(cells[0])
    return result

def canonicalize_plan_body(body):
    lines = []
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            cells = stripped.strip("|").split("|")
            if len(cells) >= 5:
                first = cells[0].strip()
                if SUBTASK_PATTERN.fullmatch(first) or first.lower() in {"subtask key", ""} or re.fullmatch(r"\s*-+\s*", first):
                    lines.append("|" + "|".join(cells[:-1]) + "|")
                    continue
        lines.append(line)
    return "\n".join(lines)

def section_digest(document, phase):
    body = section_body_phase(document, phase) or ""
    if phase == "plan":
        body = canonicalize_plan_body(body)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()

def freshness_status(recorded, current, missing):
    if missing:
        return "refresh_required", list(missing)
    if not recorded:
        return "refresh_required", ["no intelligence review has been recorded for this feature"]
    if current and recorded != current:
        return "stale", [f"recorded {recorded}, HEAD is {current}"]
    return "ready", []

def check_intelligence_evidence():
    missing = []
    if not isinstance(INTELLIGENCE_ARTIFACTS, dict) or not INTELLIGENCE_ARTIFACTS:
        return ["intelligence.artifacts is missing or empty in .ai-workflow.yaml"]
    for path_value in INTELLIGENCE_ARTIFACTS.values():
        if not isinstance(path_value, str):
            missing.append("an intelligence artifact path is not a string")
            continue
        path = Path(path_value)
        if not path.exists():
            missing.append(f"{path_value} does not exist")
        elif NOT_GENERATED_MARKER in path.read_text(encoding="utf-8").lower():
            missing.append(f"{path_value} is still marked '{NOT_GENERATED_MARKER}'")
    return missing

def check_analysis_evidence(ticket):
    document, error = read_feature(ticket)
    if error:
        return [error]
    sections = LEAN_ANALYSIS_SECTIONS if ticket_tier(document) == "normal" else FEATURE_ANALYSIS_SECTIONS
    missing = []
    for heading in sections:
        if is_placeholder(field_body(document, heading)):
            missing.append(f"Analysis field '{heading}' is empty or unfilled")
    return missing

def check_design_evidence(ticket, require_human_approval=None):
    document, error = read_feature(ticket)
    if error:
        return [error]
    if require_human_approval is None:
        require_human_approval = flag_enabled("workflow", "human_approval_for_high_risk")
    missing = []
    normalized = normalize_classification(field_body(document, "Design Classification"))
    allowed = ["full", "targeted", "existing_design", "not_required"]
    if normalized not in allowed:
        missing.append("Design Classification must be one of: Full, Targeted, Existing Design Reuse, Not Required")
    if is_placeholder(field_body(document, "Rationale")):
        missing.append("Design field 'Rationale' is empty or unfilled")
    if normalized in {"full", "targeted"} and ticket_tier(document) == "normal":
        missing.append("A full or targeted design means this ticket is high risk; set Risk Tier to high")
    elif normalized in {"full", "targeted"}:
        for label in ["Design Artifacts (paths and revisions)", "Related EDD / ADRs", "Review Outcome",
                      "Reviewer and approval evidence"]:
            if is_placeholder(field_body(document, label)):
                missing.append(f"Design field '{label}' is empty or unfilled")
        outcome = field_body(document, "Review Outcome") or ""
        if normalized == "full" and require_human_approval:
            if not re.search(r"\b(accepted|approved)\b", outcome, re.I):
                missing.append("Full design requires a human review outcome of accepted or approved")
        elif not re.search(r"\b(accepted|approved|proposed|rejected)\b", outcome, re.I):
            missing.append("Full/targeted design must record a review outcome")
    return missing

def check_plan_evidence(ticket):
    document, error = read_feature(ticket)
    if error:
        return [error]
    tasks = planned_subtasks(document)
    missing = []
    if not tasks:
        missing.append("Implementation Plan needs at least one unique SUB-x.y row with summary and acceptance criteria")
    if len(tasks) != len(set(tasks)):
        missing.append("Implementation Plan contains duplicate subtask keys")
    return missing

SUBTASK_ENTRY = re.compile(
    r"^\s*-\s*\[x\]\s*(?P<key>SUB-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)+)\b(?P<body>.*?)(?=^\s*-\s*\[|\Z)",
    re.I | re.M | re.S,
)

COMMIT_SHA_LINE = re.compile(
    r"commit\s*sha\s*[:\-]\s*(?P<value>[0-9a-f]{7,40}|none(?:\s*\([^)]{3,}\))?|n\s*/\s*a(?:\s*\([^)]{3,}\))?)",
    re.I,
)
MUTATION_LINE = re.compile(
    r"mutation[-\s]*check[s]?\s*[:\-]|mutation[-\s]*checks\b|mutation[-\s]*check\s+(?:ran|verified|proved|passed|caught)",
    re.I,
)

def _subtask_entries(log):
    return {match.group("key"): match.group(0) for match in SUBTASK_ENTRY.finditer(log)}

def check_execution_evidence(ticket, state, require_tests=None, require_mutation=None):
    document, error = read_feature(ticket)
    if error:
        return [error]
    if require_tests is None:
        require_tests = flag_enabled("execution", "require_tests")
    if require_mutation is None:
        tiers = config_value(CONFIG, "execution", "mutation_check_tiers", default=["high"]) or []
        require_mutation = flag_enabled("execution", "require_mutation_notes") and ticket_tier(document) in tiers
    commits = state.get("subtask_commits") or {}
    tasks = planned_subtasks(document)
    completed = set(state.get("completed_subtasks") or [])
    log = section_body_phase(document, "execute") or ""
    entries = _subtask_entries(log)
    missing = []
    if state.get("current_subtask"):
        missing.append(f"Subtask {state['current_subtask']} is still marked as current")
    for task in tasks:
        if task not in completed:
            missing.append(f"Planned subtask {task} is not marked complete in workflow state")
        entry = entries.get(task)
        if not entry:
            missing.append(f"Execution Log lacks a checked evidence entry for {task}")
            continue
        if require_tests and not re.search(r"test", entry, re.I):
            missing.append(f"Execution Log entry for {task} must include the test command and result")
        if task not in commits and not COMMIT_SHA_LINE.search(entry):
            missing.append(
                f"Execution Log entry for {task} must record 'commit SHA: <hex>' or 'commit SHA: none (<reason>)'"
            )
        if require_mutation and not MUTATION_LINE.search(entry):
            missing.append(
                f"Execution Log entry for {task} must record a mutation check or 'Mutation check: N/A (<reason>)'"
            )
    return missing

RUNTIME_LABELS = {
    "normal": "Runtime Check",
    "high": "Runtime / UI Artifact (curl trace, console/network check, or screenshot path)",
}

def check_verification_evidence(ticket, state=None):
    document, error = read_feature(ticket)
    if error:
        return [error]
    missing = []
    tier = ticket_tier(document)
    if is_placeholder(field_body(document, "Test Commands and Results")):
        missing.append("Verification field 'Test Commands and Results' is empty or unfilled")
    if is_placeholder(field_body(document, RUNTIME_LABELS[tier])):
        missing.append(f"Verification field '{RUNTIME_LABELS[tier]}' is empty or unfilled")
    limitations = field_body(document, "Known Limitations / Unverified Items")
    # "None" is an honest answer for limitations, unlike for most fields.
    if is_placeholder(limitations) and (limitations or "").strip().lower().rstrip(".") not in {"none", "n/a"}:
        missing.append("Verification field 'Known Limitations / Unverified Items' is empty or unfilled")
    if tier == "high":
        for label in ["Regression Evidence (paths, CI run or report)", "Security Verification (or N/A with rationale)"]:
            if is_placeholder(field_body(document, label)):
                missing.append(f"Verification field '{label}' is empty or unfilled")
    if IS_V51 and state is not None:
        missing.extend(validate_verification(ticket, state, CONFIG, Path.cwd()))
    return missing

# --- Deterministic checks ---

CODE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
TS_SUFFIXES = (".ts", ".tsx")
EXCUSE_COMMENT = re.compile(r"(?:#|//|/\*)\s*(?:hack|quick\s*fix|fixme|todo|xxx|ignore\s*lint)\b", re.I)
TS_ANY = re.compile(r":\s*any\b|\bas\s+any\b|<any>")

def hygiene_issues(diff_text):
    block_comments = flag_enabled("diff_hygiene", "block_excuse_comments")
    block_any = flag_enabled("diff_hygiene", "block_ts_any")
    issues = []
    path = None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
            continue
        if not path or not line.startswith("+") or not path.endswith(CODE_SUFFIXES):
            continue
        added = line[1:].strip()
        if block_comments and EXCUSE_COMMENT.search(added):
            issues.append(f"{path}: excuse comment added; fix the root cause instead: `{added}`")
        if block_any and path.endswith(TS_SUFFIXES) and TS_ANY.search(added):
            issues.append(f"{path}: TypeScript `any` added; use a real type: `{added}`")
    return issues

def check_diff_hygiene(base_rev):
    if not flag_enabled("diff_hygiene", "enabled"):
        return []
    try:
        result = subprocess.run(["git", "diff", "-U0", f"{base_rev}..HEAD"],
            capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        return [f"Could not read the subtask diff for hygiene checks: {exc}"]
    return hygiene_issues(result.stdout)

def run_legacy_checks(command_key):
    """v5.0 behaviour: run commands from the repo root, no evidence logs, no E2E stage."""
    if not flag_enabled("checks", "enabled", default=False):
        return []
    root = subprocess.run(["git", "rev-parse", "--show-toplevel"],
        capture_output=True, text=True).stdout.strip() or None
    failures = []
    for command in config_value(CONFIG, "checks", command_key, default=[]) or []:
        print(f"Running: {command}", file=sys.stderr)
        result = subprocess.run(command, shell=True, cwd=root, capture_output=True, text=True)
        if result.returncode != 0:
            tail = "\n".join((result.stdout + "\n" + result.stderr).strip().splitlines()[-12:])
            failures.append(f"Check failed (exit {result.returncode}): {command}\n{tail}")
    return failures

def run_configured_checks(command_key):
    if not IS_V51:
        return run_legacy_checks(command_key)
    state = load_state()
    ticket = state.get("ticket_id")
    if not ticket:
        return ["No active ticket for configured checks"]
    failures, _ = run_configured_commands(command_key, CONFIG, ticket, Path.cwd())
    return failures

def check_learning_evidence(ticket, state=None, require_source_references=None):
    document, error = read_feature(ticket)
    if error:
        return [error]
    if require_source_references is None:
        require_source_references = flag_enabled("learning", "require_source_references")
    missing = []
    if IS_V51 and state is not None:
        if state.get("human_corrections"):
            missing += validate_learning(ticket, state, CONFIG, Path.cwd())
            if not missing:
                # The regression tests land after VERIFY; prove the suite still passes with them.
                missing += run_configured_checks("verify_commands")
        if ticket_tier(document) == "normal":
            return missing
    if ticket_tier(document) == "normal":
        body = section_body_phase(document, "learn") or ""
        if is_placeholder(body) or body.strip().lower() in ("", "-", "todo", "tbd"):
            missing.append("Learning section is empty or unfilled (write findings or 'Nothing novel.')")
        return missing
    walkthrough_label = "Implementation Walkthrough (request/data/event flow with real files and symbols)"
    for label in [
        "Concepts Learned (concept, explanation, why it matters here)",
        walkthrough_label,
        "Design Decisions Understood (rationale, alternatives, trade-offs)",
        "Failure Modes and Debugging Notes",
        "Exercises / Teach-back Questions",
        "Knowledge Delta (proposed record IDs or N/A with rationale)",
        "Engineer Review (reviewer, date, feedback or gaps)",
    ]:
        if is_placeholder(field_body(document, label)):
            missing.append(f"Learning field '{label}' is empty or unfilled")
    walkthrough = field_body(document, walkthrough_label) or ""
    if require_source_references and not is_placeholder(walkthrough):
        if not re.search(r"/|\\|\w[\w.-]*\.[A-Za-z0-9]{1,8}\b", walkthrough):
            missing.append("Implementation walkthrough must cite a file path or symbol")
    return missing

def check_final_evidence(ticket):
    document, error = read_feature(ticket)
    if error:
        return [error]
    body = section_body(document, "Done") or section_body(document, "Definition of Done")
    if body is None:
        return ["Done section is missing"]
    items = re.findall(r"^- \[([ xX])\] .+", body, flags=re.M)
    if not items:
        return ["Definition of Done has no checklist items"]
    unchecked = sum(1 for item in items if item.lower() != "x")
    return [f"{unchecked} unchecked Definition of Done item(s)"] if unchecked else []

# --- Evidence integrity ---

def earliest_stale_phase(state, document):
    approvals = state.get("approvals") or {}
    tier = ticket_tier(document)
    for phase in phase_order_for(tier):
        approval = approvals.get(phase)
        if not isinstance(approval, dict):
            continue
        recorded = approval.get("evidence_sha256")
        if phase in EVIDENCE_HEADINGS and recorded and recorded != section_digest(document, phase):
            return phase
    return None

def enforce_evidence_integrity(state):
    if not state.get("ticket_id"):
        return
    document, error = read_feature(state["ticket_id"])
    if error:
        raise ValueError(error)
    stale = earliest_stale_phase(state, document)
    if not stale:
        return
    tier = ticket_tier(document)
    order = phase_order_for(tier)
    approvals = state.setdefault("approvals", {})
    start = order.index(stale)
    for later in order[start:]:
        approvals.pop(later, None)
    state["phase"] = stale
    if start <= order.index("plan") if "plan" in order else 0:
        state["current_subtask"] = None
    save_state(state)
    raise ValueError(f"The {stale} evidence changed after approval. Review and approve {stale} again.")

# --- Commands ---

def require_ticket(state):
    if not state.get("ticket_id"):
        raise ValueError("No active feature. Run ai-feature.py start <TICKET-ID> first.")

def require_phase(state, phase):
    if state.get("phase") != phase:
        raise ValueError(f"Command requires phase '{phase}', current phase is '{state.get('phase')}'.")

def ticket_base_from_history(ticket):
    """For tickets started before v5.1: the parent of the commit that first added the SSOT."""
    path = feature_readme(ticket).as_posix()
    added = subprocess.run(["git", "log", "--diff-filter=A", "--format=%H", "--", path],
        capture_output=True, text=True)
    commits = added.stdout.split()
    if added.returncode or not commits:
        return None
    parent = subprocess.run(["git", "rev-parse", f"{commits[-1]}^"], capture_output=True, text=True)
    return parent.stdout.strip() if parent.returncode == 0 else None

def cmd_start(args, state):
    usage = "Usage: ai-feature.py start <TICKET-ID> --tier normal|high"
    if not args:
        raise ValueError(usage)
    ticket = validate_ticket(args[0])
    tier = None
    if len(args) >= 3 and args[1] == "--tier":
        tier = args[2]
    elif len(args) == 2 and args[1].startswith("--tier="):
        tier = args[1].split("=", 1)[1]
    elif len(args) > 1:
        raise ValueError(usage)
    path = feature_readme(ticket)
    if not path.exists():
        if tier not in RISK_TIERS:
            raise ValueError(usage + "\nHigh: money, auth, data migration, job state machine, external integrations. Normal: everything else.")
        source = LEAN_TEMPLATE_PATH if tier == "normal" else TEMPLATE_PATH
        if not source.exists():
            raise FileNotFoundError(f"Feature template not found: {source}")
        path.parent.mkdir(parents=True, exist_ok=True)
        template = source.read_text(encoding="utf-8").replace("{{ticket_id}}", ticket).replace("{{summary}}", "Summary required")
        path.write_text(template, encoding="utf-8")
        print(f"Initialized {path}")
    state_path = feature_state_path(ticket)
    if state_path.exists():
        next_state = read_json(state_path)
        # Migrate v3 state: if phase is "intelligence", move to "analysis"
        if next_state.get("phase") == "intelligence":
            next_state["phase"] = "analysis"
        print(f"Resuming feature {ticket} at phase {next_state.get('phase')}.")
    elif state.get("ticket_id") == ticket:
        next_state = state
        if next_state.get("phase") == "intelligence":
            next_state["phase"] = "analysis"
    else:
        next_state = default_state(ticket)
        print(f"Started feature {ticket}.")
    next_state["ticket_id"] = ticket
    if not next_state.get("ticket_base_revision"):
        next_state["ticket_base_revision"] = ticket_base_from_history(ticket) or git_head_full()
    if not next_state.get("ticket_base_revision"):
        raise ValueError("Start inside a Git repository with at least one commit.")
    save_state(next_state)
    # Auto-check intelligence (background, no gate)
    if isinstance(INTELLIGENCE_ARTIFACTS, dict) and INTELLIGENCE_ARTIFACTS:
        missing = check_intelligence_evidence()
        if missing:
            print("Intelligence note: some architecture docs need attention:")
            for item in missing:
                print(f"  - {item}")
        else:
            next_state["intelligence_status"] = "ready"
            next_state["repository_revision"] = git_revision()
            save_state(next_state)

def cmd_status(args, state):
    ticket = state.get("ticket_id")
    print(f"Active ticket:         {ticket}")
    print(f"Phase:                 {state.get('phase')}")
    if ticket:
        tier = tier_of(ticket)
        print(f"Risk tier:             {tier}")
        print(f"Human gates:           {', '.join(sorted(human_gates_for(tier)))}")
    print(f"Intelligence status:   {state.get('intelligence_status')}")
    print(f"Current subtask:       {state.get('current_subtask')}")
    print(f"Completed subtasks:    {', '.join(state.get('completed_subtasks') or []) or '(none)'}")
    print(f"Repository revision:   {state.get('repository_revision')}")
    print(f"Builder session:       {(state.get('builder_session') or {}).get('session_id') or '(unregistered)'}")
    print(f"Human corrections:     {len(state.get('human_corrections') or [])}")
    print(f"Verification run:      {(state.get('verification_run') or {}).get('revision') or '(not run)'}")

def cmd_intelligence(args, state):
    require_ticket(state)
    action = args[0] if args else "check"
    current = git_revision()
    if action == "check":
        status, details = freshness_status(state.get("repository_revision"), current, check_intelligence_evidence())
        state["intelligence_status"] = status
        save_state(state)
        if status == "refresh_required":
            print("Intelligence: REFRESH REQUIRED")
            for item in details:
                print(f"  - {item}")
        elif status == "stale":
            print(f"Intelligence: STALE ({details[0]})")
        else:
            print("Intelligence: READY")
    elif action in {"refresh", "targeted"}:
        missing = check_intelligence_evidence()
        if missing:
            raise ValueError("Cannot record review; artifacts incomplete:\n" + "\n".join(missing))
        state["intelligence_status"] = "ready"
        state["repository_revision"] = current
        save_state(state)
        print(f"{action.capitalize()} review recorded at revision {current}.")
    else:
        raise ValueError("Use intelligence check|refresh|targeted.")

def cmd_analyze(args, state):
    require_ticket(state)
    require_phase(state, "analysis")
    print("You are in analysis. Fill the Feature Analysis section in the SSOT, then `approve analysis` (high) or `approve plan` after filling the plan (normal).")

def cmd_approve(args, state):
    require_ticket(state)
    if not args:
        raise ValueError("Usage: ai-feature.py approve <phase>")
    enforce_evidence_integrity(state)
    phase = args[0]
    ticket = state["ticket_id"]
    tier = tier_of(ticket)
    trans = transitions_for(tier)

    require_phase(state, phase)
    if phase == "execute":
        document, error = read_feature(ticket)
        if error:
            raise ValueError(error)
        clear_orphaned_subtask(state, document)
    if phase not in trans:
        raise ValueError(f"Phase '{phase}' has no approval gate.")

    checkers = {
        "analysis": lambda: check_analysis_evidence(ticket),
        "design": lambda: check_design_evidence(ticket),
        "plan": lambda: check_plan_evidence(ticket),
        "execute": lambda: check_execution_evidence(ticket, state),
        # Normal tickets have no learn phase, so their ship gate also checks learning.
        "verify": lambda: check_verification_evidence(ticket, state)
        + (check_learning_evidence(ticket) if tier == "normal" and not IS_V51 else []),
        "learn": lambda: check_learning_evidence(ticket, state),
    }
    if phase in checkers:
        missing = checkers[phase]()
        if missing:
            raise ValueError(f"Cannot approve '{phase}'; evidence gate failed:\n" + "\n".join(f"- {item}" for item in missing))
    if phase == "verify" and not IS_V51:
        failures = run_configured_checks("verify_commands")
        if failures:
            raise ValueError("Cannot approve 'verify'; configured checks failed:\n" + "\n".join(f"- {item}" for item in failures))
    document, error = read_feature(ticket)
    if error:
        raise ValueError(error)
    approval = {"approved_at": utc_now(), "repository_revision": git_revision()}
    if phase in EVIDENCE_HEADINGS:
        approval["evidence_sha256"] = section_digest(document, phase)
    state.setdefault("approvals", {})[phase] = approval
    state["phase"] = trans[phase]
    save_state(state)
    print(f"{phase.capitalize()} approved. Current phase: {state['phase']}.")

def clear_orphaned_subtask(state, document):
    current = state.get("current_subtask")
    if current and current not in planned_subtasks(document):
        state["current_subtask"] = None
        save_state(state)
        print(f"Cleared {current} because it is no longer in the Implementation Plan.")

def cmd_next_subtask(args, state):
    require_ticket(state)
    enforce_evidence_integrity(state)
    require_phase(state, "execute")
    if not args:
        raise ValueError("Usage: ai-feature.py next-subtask <SUB-KEY>")
    key = args[0]
    document, error = read_feature(state["ticket_id"])
    if error:
        raise ValueError(error)
    clear_orphaned_subtask(state, document)
    tasks = planned_subtasks(document)
    if key not in tasks:
        raise ValueError(f"{key} is not in the Implementation Plan.")
    if key in set(state.get("completed_subtasks") or []):
        raise ValueError(f"{key} is already complete.")
    if state.get("current_subtask"):
        raise ValueError(f"Complete {state['current_subtask']} first.")
    state["current_subtask"] = key
    state["subtask_base"] = git_head_full()
    save_state(state)
    print(f"Current subtask: {key}.")

def cmd_complete_subtask(args, state):
    require_ticket(state)
    enforce_evidence_integrity(state)
    require_phase(state, "execute")
    if not args:
        raise ValueError("Usage: ai-feature.py complete-subtask <SUB-KEY>")
    key = args[0]
    document, error = read_feature(state["ticket_id"])
    if error:
        raise ValueError(error)
    tasks = planned_subtasks(document)
    if key not in tasks:
        raise ValueError(f"{key} is not in the Implementation Plan.")
    if state.get("current_subtask") != key:
        raise ValueError(f"{key} is not the current subtask.")
    head = git_head_full()
    commit_per = config_value(CONFIG, "execution", "commit_per_subtask", default=True)
    if commit_per and state.get("subtask_base"):
        if not head or head == state["subtask_base"]:
            raise ValueError(f"Commit {key} first; HEAD has not moved since the subtask started.")
        problems = check_diff_hygiene(state["subtask_base"]) + run_configured_checks("subtask_commands")
        if problems:
            raise ValueError(f"Cannot complete {key}:\n" + "\n".join(f"- {item}" for item in problems))
        state.setdefault("subtask_commits", {})[key] = head[:7]
    state.setdefault("completed_subtasks", []).append(key)
    state["current_subtask"] = None
    save_state(state)
    sha_note = f" at {head[:7]}" if key in (state.get("subtask_commits") or {}) else ""
    print(f"{key} complete{sha_note}.")

def cmd_verify(args, state):
    require_ticket(state)
    require_phase(state, "verify")
    if not IS_V51:
        print("Fill the Verification section, then `approve verify`.")
        return
    if working_tree_dirty():
        raise ValueError("Commit or discard all changes before /verify; its logs are bound to HEAD.")
    failures, log_paths = run_configured_commands("verify_commands", CONFIG, state["ticket_id"], Path.cwd())
    if failures:
        raise ValueError("VERIFY commands failed:\n" + "\n".join(f"- {item}" for item in failures))
    revision = git_head_full()
    if not revision:
        raise ValueError("Cannot record verification without a Git HEAD")
    state["verification_run"] = {"revision": revision, "log_paths": log_paths, "ran_at": utc_now()}
    save_state(state)
    print("Configured checks passed. Exercise Feature Map journeys, capture real evidence and obtain independent review.")

def working_tree_dirty():
    result = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"],
        capture_output=True, text=True)
    return result.returncode != 0 or bool(result.stdout.strip())

def cmd_review_info(args, state):
    require_ticket(state)
    base = state.get("ticket_base_revision")
    print(f"Ticket:          {state['ticket_id']}")
    print(f"Ticket base:     {base}")
    print(f"HEAD:            {git_head_full()}")
    print(f"Diff SHA-256:    {diff_hash('.', base)}")
    print("Copy HEAD, diff SHA-256 and your session ID into the review artifact.")

def cmd_advance(args, state):
    require_ticket(state)
    enforce_evidence_integrity(state)
    ticket = state["ticket_id"]
    tier = tier_of(ticket)
    auto_gates = auto_close_gates(tier)
    moved = False

    while True:
        phase = state.get("phase")
        if phase in auto_gates:
            checkers = {
                "analysis": lambda: check_analysis_evidence(ticket),
                "design": lambda: check_design_evidence(ticket),
                "plan": lambda: check_plan_evidence(ticket),
                "execute": lambda: check_execution_evidence(ticket, state),
                "verify": lambda: check_verification_evidence(ticket, state),
                "learn": lambda: check_learning_evidence(ticket, state),
            }
            if phase not in checkers:
                break
            missing = checkers[phase]()
            if missing:
                print(f"STOP: {phase} evidence incomplete:")
                for item in missing:
                    print(f"  - {item}")
                break
            cmd_approve([phase], state)
            state = load_state()
            moved = True
            continue
        if phase == "final":
            missing = check_final_evidence(ticket)
            if missing:
                print("STOP: Definition of Done incomplete:")
                for item in missing:
                    print(f"  - {item}")
                break
            cmd_finalize([], state)
            break
        print(f"STOP at '{phase}': needs human approval. Run `approve {phase}` when ready.")
        break
    if not moved:
        print("Nothing to advance.")

def cmd_finalize(args, state):
    require_ticket(state)
    enforce_evidence_integrity(state)
    require_phase(state, "final")
    missing = check_final_evidence(state["ticket_id"])
    if missing:
        raise ValueError("Cannot finalize; DoD incomplete:\n" + "\n".join(missing))
    commits = {}
    document, _ = read_feature(state["ticket_id"])
    if document:
        log = section_body_phase(document, "execute") or ""
        for key, entry in _subtask_entries(log).items():
            sha_match = re.search(r"[0-9a-f]{7,40}", entry)
            commits[key] = sha_match.group(0) if sha_match else "none"
    commits.update(state.get("subtask_commits") or {})
    state["finalized_at"] = utc_now()
    state["finalized_revision"] = git_revision()
    state["commit_summary"] = commits
    save_state(state)
    print("Feature finalized. Generate the PR description from the SSOT.")
    for key in sorted(commits):
        print(f"  {key}: {commits[key]}")

def cmd_reset(args, state):
    if ACTIVE_FILE.exists():
        ACTIVE_FILE.unlink()
    print("Active feature cleared. Per-feature state and SSOTs preserved.")

def validate_config():
    errors = []
    version = config_value(CONFIG, "version")
    if version == "5.1.0":
        errors.extend(validate_v51_config(CONFIG))
    elif version not in LEGACY_VERSIONS:
        errors.append(f"version should be 5.1.0 or 5.0.0 (found {version})")
    for section in ["workflow", "state", "templates"]:
        if not isinstance(CONFIG.get(section), dict):
            errors.append(f"missing top-level section: {section}")
    if errors:
        print("Configuration issues:")
        for e in errors:
            print(f"  - {e}")
        return False
    print(f"Configuration valid (v{version}).")
    return True

def cmd_session(args, state):
    require_ticket(state)
    if not args or args[0] != "register" or len(args) < 2:
        raise ValueError("Usage: session register <builder|reviewer|learner> [provider model external-session-id]")
    role = args[1]
    if len(args) == 2:
        session_id = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
        source = os.environ.get("CLAUDE_CODE_SESSION_SOURCE", "")
        model = os.environ.get("CLAUDE_CODE_MODEL_ID", "") or "unknown"
        transcript = os.environ.get("CLAUDE_CODE_TRANSCRIPT_PATH", "")
        if not session_id or not source:
            raise ValueError("Session identity missing. Enable SessionStart hook and start a new session.")
        problem = transcript_problem(session_id, transcript)
        if problem:
            raise ValueError(problem)
        provider, capture_method = "anthropic", "claude_session_start"
    elif len(args) == 5:
        provider, model, session_id = args[2:5]
        source, capture_method = "external", "external_attestation"
    else:
        raise ValueError("Usage: session register <role> OR session register reviewer <provider> <model> <external-session-id>")
    record = register_session(state, role, provider, model, session_id, capture_method, source,
                              transcript if capture_method == "claude_session_start" else None)
    save_state(state)
    print(f"Registered {role} session: {record['session_id']} ({record['provider']} / {record['model']}, source={record['source']})")


def cmd_correction(args, state):
    require_ticket(state)
    if len(args) < 2 or args[0] != "add":
        raise ValueError('Usage: correction add "human correction summary"')
    record = record_human_correction(state, " ".join(args[1:]), git_head_full())
    save_state(state)
    print(f"Recorded {record['id']} at pre-fix revision {record['base_revision']}. Implement only after recording.")


COMMANDS = {
    "session": cmd_session,
    "review-info": cmd_review_info,
    "correction": cmd_correction,
    "start": cmd_start,
    "status": cmd_status,
    "intelligence": cmd_intelligence,
    "analyze": cmd_analyze,
    "advance": cmd_advance,
    "approve": cmd_approve,
    "next-subtask": cmd_next_subtask,
    "complete-subtask": cmd_complete_subtask,
    "verify": cmd_verify,
    "finalize": cmd_finalize,
    "reset": cmd_reset,
}

def main():
    if len(sys.argv) < 2:
        print("Commands: " + ", ".join([*COMMANDS, "validate-config"]))
        return 2
    command, args = sys.argv[1], sys.argv[2:]
    try:
        if command == "validate-config":
            return 0 if validate_config() else 1
        if command not in COMMANDS:
            raise ValueError(f"Unknown command: {command}. Commands: {', '.join(COMMANDS)}")
        state = load_state()
        COMMANDS[command](args, state)
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
