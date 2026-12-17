#!/usr/bin/env python3
"""Feature workflow state and evidence gates (v5.1).

Normal: 7 phases, human gates plan and (optionally) verify; independent VERIFY and conditional LEARN.
High-risk: 7 phases, five human gates including VERIFY.
Token-lean: short SSOTs, stdlib-only state machine, evidence-first transitions.

Uses only the Python standard library.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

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

# --- Phase definitions ---

PHASES_NORMAL = config_value(CONFIG, "workflow", "phases", default=["analysis", "design", "plan", "execute", "verify", "learn", "final"])
PHASES_HIGH = config_value(CONFIG, "workflow", "phases_high",
    default=["analysis", "design", "plan", "execute", "verify", "learn", "final"])
HUMAN_GATES_NORMAL = set(config_value(CONFIG, "workflow", "human_gates_normal", default=["plan"]))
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

def is_v51():
    """v5.1 evidence rules apply only to v5.1 configs; older configs keep v5 behaviour."""
    return str(config_value(CONFIG, "version", default="")) == "5.1.0"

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
        "builder_session_nonce": uuid.uuid4().hex,
        "human_corrections": [],
        "learning_test": None,
        "learning_runs": {},
        "learning_status": "pending",
        "verification_review": None,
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
            "state_version": 5,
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


def project_root():
    result = subprocess.run(["git", "rev-parse", "--show-toplevel"],
        capture_output=True, text=True)
    return Path(result.stdout.strip()).resolve() if result.returncode == 0 and result.stdout.strip() else Path.cwd().resolve()


def project_path(path_value):
    root = project_root()
    candidate = Path(path_value)
    resolved = (root / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        raise ValueError(f"Path must stay inside the repository: {path_value}")
    return resolved


def ticket_evidence_dir(ticket):
    validate_ticket(ticket)
    base = config_value(CONFIG, "verification", "evidence_dir", default="artifacts/verification")
    return project_path(Path(str(base)) / ticket)


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def is_within(path, base):
    try:
        Path(path).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


def git_worktree_fingerprint():
    head = git_head_full() or "no-git-head"
    root = project_root()
    evidence_root = str(config_value(CONFIG, "verification", "evidence_dir",
        default="artifacts/verification")).replace("\\", "/").strip("/")
    diff = subprocess.run(
        ["git", "diff", "HEAD", "--binary", "--", ".", f":(exclude){evidence_root}/**"],
        capture_output=True, text=True)
    status = subprocess.run(
        ["git", "status", "--porcelain", "-z", "--untracked-files=all"],
        capture_output=True)
    status_entries = status.stdout.decode("utf-8", errors="replace").split("\0")
    material = [head, diff.stdout]
    for entry in status_entries:
        if len(entry) < 4:
            continue
        changed_path = entry[3:].replace("\\", "/")
        if changed_path.startswith(evidence_root + "/"):
            continue
        candidate = root / changed_path
        if candidate.is_file():
            material.append(changed_path + ":" + file_sha256(candidate))
        else:
            material.append(changed_path + ":<missing-or-non-file>")
    return hashlib.sha256("\n".join(material).encode("utf-8")).hexdigest()

# --- Claude session identity ---
#
# scripts/claude-session-start.py (a SessionStart hook) exports the session ID and
# transcript path. Normal-tier graders and regression-test authors must run in a
# Claude session that never ran builder commands for the ticket. The identity is
# self-reported: this stops accidental or casual self-review, not deliberate forgery.

BUILDER_COMMANDS = {"start", "next-subtask", "complete-subtask"}


def current_claude_session():
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    if not session_id:
        return None
    return {
        "session_id": session_id,
        "transcript_path": os.environ.get("CLAUDE_CODE_TRANSCRIPT_PATH", "").strip(),
    }


def transcript_problem(session_id, transcript_path):
    """Why the transcript does not belong to this Claude session, or None."""
    if not transcript_path:
        return "Session transcript path missing; enable the SessionStart hook and start a new session"
    path = Path(transcript_path).expanduser().resolve()
    projects = (Path.home() / ".claude" / "projects").resolve()
    if not is_within(path, projects):
        return f"Transcript is not under {projects}: {path}"
    if path.stem != session_id:
        return f"Transcript {path.name} does not belong to session {session_id}"
    if not path.is_file() or path.stat().st_size == 0:
        return f"Transcript for session {session_id} does not exist yet; send a message first"
    return None


def claude_session_required():
    return flag_enabled("verification", "require_claude_session", default=True)


def remember_builder_session():
    """Record the Claude session that ran a builder command for the active ticket."""
    session = current_claude_session()
    if session is None:
        return
    state = load_state()
    if not state.get("ticket_id"):
        return
    sessions = state.setdefault("builder_sessions", [])
    if session["session_id"] not in sessions:
        sessions.append(session["session_id"])
        save_state(state)


def independent_session_problem(state, session_id, transcript_path):
    """Why this session cannot grade or author tests for the ticket, or None."""
    if not session_id:
        return ("No Claude session identity recorded; enable the SessionStart hook "
                "(.claude/settings.json) and run this from a fresh Claude Code session")
    if session_id in (state.get("builder_sessions") or []):
        return "This Claude session ran builder commands for the ticket; use a fresh session"
    return transcript_problem(session_id, transcript_path)


def capture_independent_session(state, role):
    """Identity fields for a normal-tier grader or test author; raises if not independent."""
    if not claude_session_required():
        return {}
    session = current_claude_session() or {}
    problem = independent_session_problem(state, session.get("session_id"), session.get("transcript_path"))
    if problem:
        raise ValueError(f"Cannot record the {role}: {problem}")
    return {"claude_session_id": session["session_id"], "claude_transcript_path": session["transcript_path"]}


def recorded_session_problem(state, record, role):
    if not claude_session_required():
        return []
    problem = independent_session_problem(
        state, record.get("claude_session_id"), record.get("claude_transcript_path"))
    return [f"{role}: {problem}"] if problem else []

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

PLACEHOLDER_CELL = re.compile(r"^(\[[^\]]*\]|\{\{.*\}\}|todo|tbd)$", re.I)


def feature_map_section(feature_map):
    """Text of the '## User-facing Features' section, or None when it is missing."""
    match = re.search(r"^##\s+User-facing Features\s*$", feature_map, re.I | re.M)
    if not match:
        return None
    return re.split(r"(?m)^##\s", feature_map[match.end():], maxsplit=1)[0]


def feature_map_flow_names(feature_map):
    """First-column names of the User-facing Features table."""
    section = feature_map_section(feature_map) or ""
    table = [line.strip() for line in section.splitlines() if line.strip().startswith("|")]
    names = []
    for row in table[2:]:
        first = row.strip("|").split("|")[0].strip()
        if first:
            names.append(first)
    return names


def covered_flows(field_text):
    """Flow names listed in the SSOT 'Feature Map Flows Covered' field (lines or comma lists)."""
    names = []
    for line in (field_text or "").splitlines():
        line = line.strip().lstrip("-*").strip().strip("`").strip()
        if not line:
            continue
        names.extend(part.strip().strip("`").strip() for part in line.split(",") if part.strip())
    return names


def covered_flow_problems(document, feature_map, evidence_dir):
    """Covered flows must be real Feature Map rows and must appear in the written proof."""
    listed = covered_flows(field_body(document, "Feature Map Flows Covered"))
    if not listed:
        return []
    known = {name.lower(): name for name in feature_map_flow_names(feature_map)}
    proof_text = ""
    if evidence_dir.is_dir():
        for item in sorted(evidence_dir.rglob("*")):
            if item.is_file() and (item.suffix.lower() == ".md" or item.name == "verify-session.log"):
                proof_text += item.read_text(encoding="utf-8", errors="replace").lower() + "\n"
    problems = []
    for name in listed:
        if name.lower() not in known:
            problems.append(f"Feature Map Flows Covered lists '{name}', which is not a row in the Feature Map")
        elif name.lower() not in proof_text:
            problems.append(
                f"No proof mentions covered flow '{name}'; describe it in verify-session.md or the review report")
    return problems


def feature_map_problems(feature_map):
    """The User-facing Features section must list real rows, not template placeholders."""
    section = feature_map_section(feature_map)
    if section is None:
        return ["Feature Map must contain a '## User-facing Features' section"]
    table = [line.strip() for line in section.splitlines() if line.strip().startswith("|")]
    if not table:
        return ["Feature Map user-facing feature inventory is empty"] if is_placeholder(section) else []
    rows = table[2:]  # skip the header and separator lines
    if not rows:
        return ["Feature Map user-facing feature table has no rows"]
    problems = []
    for row in rows:
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        if any(not cell or PLACEHOLDER_CELL.match(cell) for cell in cells):
            problems.append(f"Feature Map row has empty or [placeholder] cells: {row}")
    return problems


def check_verification_config(ticket):
    missing = []
    if not flag_enabled("checks", "enabled", default=False):
        missing.append("checks.enabled must be true for v5.1 verification")
    verify_commands = config_value(CONFIG, "checks", "verify_commands", default=[])
    user_commands = config_value(CONFIG, "checks", "user_flow_commands", default=[])
    if not isinstance(verify_commands, list) or not verify_commands:
        missing.append("checks.verify_commands must contain at least one command")
    if not isinstance(user_commands, list):
        missing.append("checks.user_flow_commands must be a list (use [] when no automated user flow applies)")
    for key, commands in [("verify_commands", verify_commands), ("user_flow_commands", user_commands)]:
        if isinstance(commands, list) and any(not isinstance(item, str) or not item.strip() for item in commands):
            missing.append(f"checks.{key} contains an empty or non-string command")
    map_value = config_value(CONFIG, "verification", "feature_map", default="docs/FEATURE_MAP.md")
    try:
        map_path = project_path(map_value)
        if not map_path.is_file():
            missing.append(f"Feature Map does not exist: {map_value}")
        else:
            missing += feature_map_problems(map_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        missing.append(f"Invalid Feature Map path: {exc}")
    return missing


def check_legacy_verification_evidence(document):
    """v5.0 VERIFY: the SSOT fields only (no Feature Map, proof files or reviewer record)."""
    missing = []
    tier = ticket_tier(document)
    if is_placeholder(field_body(document, "Test Commands and Results")):
        missing.append("Verification field 'Test Commands and Results' is empty or unfilled")
    if is_placeholder(field_body(document, RUNTIME_LABELS[tier])):
        missing.append(f"Verification field '{RUNTIME_LABELS[tier]}' is empty or unfilled")
    limitations = field_body(document, "Known Limitations / Unverified Items")
    if is_placeholder(limitations) and (limitations or "").strip().lower().rstrip(".") not in {"none", "n/a"}:
        missing.append("Verification field 'Known Limitations / Unverified Items' is empty or unfilled")
    if tier == "high":
        for label in ["Regression Evidence (paths, CI run or report)", "Security Verification (or N/A with rationale)"]:
            if is_placeholder(field_body(document, label)):
                missing.append(f"Verification field '{label}' is empty or unfilled")
    return missing


def check_verification_proof(ticket, document):
    """SSOT verification fields, command logs, user-level proof and covered flows."""
    missing = []
    tier = ticket_tier(document)
    for label in ["Test Commands and Results", "Feature Map Flows Covered", "User-Level Evidence Artifacts"]:
        if is_placeholder(field_body(document, label)):
            missing.append(f"Verification field '{label}' is empty or unfilled")
    if is_placeholder(field_body(document, RUNTIME_LABELS[tier])):
        missing.append(f"Verification field '{RUNTIME_LABELS[tier]}' is empty or unfilled")
    limitations = field_body(document, "Known Limitations / Unverified Items")
    if is_placeholder(limitations) and (limitations or "").strip().lower().rstrip(".") not in {"none", "n/a"}:
        missing.append("Verification field 'Known Limitations / Unverified Items' is empty or unfilled")
    if tier == "high":
        for label in ["Regression Evidence (paths, CI run or report)", "Security Verification (or N/A with rationale)"]:
            if is_placeholder(field_body(document, label)):
                missing.append(f"Verification field '{label}' is empty or unfilled")

    evidence_dir = ticket_evidence_dir(ticket)
    verify_log = evidence_dir / "verify_commands.log"
    if not verify_log.is_file() or verify_log.stat().st_size == 0:
        missing.append(f"Verification command output is missing: {verify_log}")
    user_commands = config_value(CONFIG, "checks", "user_flow_commands", default=[]) or []
    if user_commands:
        user_log = evidence_dir / "user_flow_commands.log"
        if not user_log.is_file() or user_log.stat().st_size == 0:
            missing.append(f"User-flow command output is missing: {user_log}")

    media_suffixes = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm", ".zip"}
    candidates = []
    if evidence_dir.is_dir():
        for item in evidence_dir.rglob("*"):
            if not item.is_file() or item.stat().st_size == 0:
                continue
            if item.suffix.lower() in media_suffixes or item.name in {
                "user_flow_commands.log", "verify-session.md", "verify-session.log"
            }:
                candidates.append(item)
    if not candidates:
        missing.append(
            f"No user-level proof found under {evidence_dir}; add screenshots/video, "
            "user-flow command output, or verify-session.md"
        )
    artifact_field = field_body(document, "User-Level Evidence Artifacts") or ""
    artifact_refs = {
        str(item.relative_to(evidence_dir)).replace("\\", "/")
        for item in candidates
    }
    if candidates and not any(ref.lower() in artifact_field.lower() for ref in artifact_refs):
        missing.append("User-Level Evidence Artifacts must reference an actual file under the ticket evidence directory")
    try:
        map_path = project_path(config_value(CONFIG, "verification", "feature_map", default="docs/FEATURE_MAP.md"))
        if map_path.is_file():
            missing += covered_flow_problems(document, map_path.read_text(encoding="utf-8"), evidence_dir)
    except (OSError, ValueError):
        pass  # check_verification_config reports an unusable Feature Map path
    return missing


def check_verification_evidence(ticket, state=None):
    document, error = read_feature(ticket)
    if error:
        return [error]
    if not is_v51():
        missing = check_legacy_verification_evidence(document)
        # v5.0 normal tickets have no LEARN phase, so their ship gate also checks learning.
        if ticket_tier(document) == "normal":
            missing += check_learning_evidence(ticket, state)
        return missing
    missing = check_verification_config(ticket)
    missing += check_verification_proof(ticket, document)
    tier = ticket_tier(document)
    evidence_dir = ticket_evidence_dir(ticket)

    if not isinstance(state, dict):
        missing.append("No workflow state was supplied for independent reviewer verification")
        return missing
    review = state.get("verification_review")
    if not isinstance(review, dict):
        missing.append("Independent verification review is missing; run record-review from a fresh grader session")
        return missing
    reviewer_nonce = review.get("reviewer_session_nonce")
    if not reviewer_nonce or reviewer_nonce == state.get("builder_session_nonce"):
        missing.append("Reviewer session nonce must differ from the builder session nonce")
    if tier == "normal":
        missing += recorded_session_problem(state, review, "Independent review")
    if review.get("verdict") != "pass":
        missing.append("Independent review verdict must be 'pass' before VERIFY can pass")
    if review.get("reviewed_revision") != git_head_full():
        missing.append("Independent review is stale; it must cover the current Git revision")
    if review.get("reviewed_worktree_sha256") != git_worktree_fingerprint():
        missing.append("Independent review is stale; the working tree changed after grading")
    try:
        report_path = project_path(review.get("report_path", ""))
        if not report_path.is_file() or report_path.stat().st_size == 0:
            missing.append("Independent review report is missing or empty")
        elif file_sha256(report_path) != review.get("report_sha256"):
            missing.append("Independent review report changed after it was recorded")
        if not is_within(report_path, evidence_dir):
            missing.append("Independent review report must be inside the ticket verification evidence directory")
    except (OSError, ValueError):
        missing.append("Independent review report path is invalid")

    model = str(review.get("model", "")).lower()
    blocked = [str(item).lower() for item in config_value(CONFIG, "verification", "blocked_review_models", default=["haiku"])]
    allowed_key = "high_review_models" if tier == "high" else "normal_review_models"
    allowed = [str(item).lower() for item in config_value(CONFIG, "verification", allowed_key, default=[])]
    if any(item in model for item in blocked):
        missing.append(f"{model} is not allowed to perform final grading")
    elif model not in allowed:
        missing.append(f"Reviewer model '{model}' is not allowed for {tier}-risk verification")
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
    """v5.0 runner: optional checks from the repo root, no evidence logs."""
    if not flag_enabled("checks", "enabled", default=False):
        return []
    failures = []
    for command in config_value(CONFIG, "checks", command_key, default=[]) or []:
        print(f"Running: {command}", file=sys.stderr)
        result = subprocess.run(command, shell=True, cwd=project_root(), capture_output=True, text=True)
        if result.returncode != 0:
            tail = "\n".join((result.stdout + "\n" + result.stderr).strip().splitlines()[-12:])
            failures.append(f"Check failed (exit {result.returncode}): {command}\n{tail}")
    return failures


def run_configured_checks(command_key, ticket=None, evidence_dir=None):
    if not is_v51():
        if command_key == "user_flow_commands":
            return []
        return run_legacy_checks(command_key)
    if not flag_enabled("checks", "enabled", default=False):
        if command_key == "subtask_commands":
            return []
        return ["checks.enabled is false; verification commands cannot be treated as passed"]
    commands = config_value(CONFIG, "checks", command_key, default=[])
    if not isinstance(commands, list):
        return [f"checks.{command_key} must be a list"]
    if ticket is None:
        ticket = load_state().get("ticket_id") or "unassigned"
    root = project_root()
    evidence_dir = Path(evidence_dir) if evidence_dir else ticket_evidence_dir(ticket)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    log_path = evidence_dir / f"{command_key}.log"
    env = dict(os.environ)
    env["AI_WORKFLOW_TICKET_ID"] = str(ticket)
    env["AI_WORKFLOW_EVIDENCE_DIR"] = str(evidence_dir)
    failures = []
    log_lines = [f"ticket: {ticket}", f"command group: {command_key}", f"started: {utc_now()}"]
    for index, command in enumerate(commands, 1):
        if not isinstance(command, str) or not command.strip():
            failures.append(f"checks.{command_key}[{index - 1}] is empty or not a string")
            continue
        print(f"Running: {command}", file=sys.stderr)
        result = subprocess.run(command, shell=True, cwd=root, capture_output=True, text=True, env=env)
        output = (result.stdout or "") + (result.stderr or "")
        log_lines.extend(["", f"$ {command}", f"exit_code: {result.returncode}", output.rstrip()])
        if result.returncode != 0:
            tail = "\n".join(output.strip().splitlines()[-12:])
            failures.append(f"Check failed (exit {result.returncode}): {command}\n{tail}")
    if not commands:
        log_lines.append("No commands configured.")
    log_lines.append(f"finished: {utc_now()}")
    log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    return failures


def check_learning_evidence(ticket, state=None, require_source_references=None):
    document, error = read_feature(ticket)
    if error:
        return [error]
    if require_source_references is None:
        require_source_references = flag_enabled("learning", "require_source_references")
    missing = []
    tier = ticket_tier(document)
    if tier == "normal" and not is_v51():
        body = section_body_phase(document, "learn") or ""
        if is_placeholder(body):
            missing.append("Learning section is empty or unfilled (write findings or 'Nothing novel.')")
        return missing
    if tier == "normal":
        corrections = (state or {}).get("human_corrections") or []
        if not corrections:
            return []
        for label in ["Human Corrections", "Regression Test", "Red Run Artifact", "Green Run Artifact"]:
            if is_placeholder(field_body(document, label)):
                missing.append(f"Learning field '{label}' is empty or unfilled")
        test = (state or {}).get("learning_test")
        if not isinstance(test, dict):
            return missing + ["A fresh session must register the deterministic regression test"]
        if test.get("session_nonce") == (state or {}).get("builder_session_nonce"):
            missing.append("Regression test must be authored in a fresh session, not the builder session")
        missing += recorded_session_problem(state, test, "Regression test author")
        if "haiku" in str(test.get("model", "")).lower():
            missing.append("Haiku cannot author the correction regression test")
        try:
            test_path = project_path(test.get("path", ""))
            if not test_path.is_file():
                missing.append(f"Regression test does not exist: {test.get('path')}")
            elif file_sha256(test_path) != test.get("sha256"):
                missing.append("Regression test changed after it was registered; register it again")
        except (OSError, ValueError):
            missing.append("Regression test path is invalid")
        runs = (state or {}).get("learning_runs") or {}
        red, green = runs.get("red"), runs.get("green")
        if not isinstance(red, dict) or not isinstance(green, dict):
            missing.append("Correction learning requires both recorded red and green regression runs")
            return missing
        if red.get("exit_code", 0) == 0:
            missing.append("Red run must fail against the reproduced bug")
        if green.get("exit_code") != 0:
            missing.append("Green run must pass after the correction is restored")
        if red.get("worktree_sha256") == green.get("worktree_sha256"):
            missing.append("Red and green runs must cover different working-tree states")
        correction_field = field_body(document, "Human Corrections") or ""
        for correction in corrections:
            summary = str(correction.get("summary", "")).strip()
            if not summary or summary.lower() not in correction_field.lower():
                missing.append("Learning section must document every recorded human correction")
        test_field = field_body(document, "Regression Test") or ""
        if test.get("path", "").lower() not in test_field.lower():
            missing.append("Regression Test field must reference the registered deterministic test path")
        red_field = field_body(document, "Red Run Artifact") or ""
        green_field = field_body(document, "Green Run Artifact") or ""
        for label, field, run in [
            ("Red Run Artifact", red_field, red),
            ("Green Run Artifact", green_field, green)
        ]:
            log_ref = str(run.get("log_path", "")).lower()
            if not log_ref or log_ref not in field.lower():
                missing.append(f"{label} must reference its captured log file")
        for stage, run in [("red", red), ("green", green)]:
            if run.get("test_path") != (test or {}).get("path"):
                missing.append(f"{stage.capitalize()} run does not target the registered regression test")
            try:
                log_path = project_path(run.get("log_path", ""))
                if not log_path.is_file() or file_sha256(log_path) != run.get("log_sha256"):
                    missing.append(f"{stage.capitalize()} run log is missing or changed")
            except (OSError, ValueError):
                missing.append(f"{stage.capitalize()} run log path is invalid")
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

# --- Committed verification record and CI audit ---
#
# Local state is gitignored and editable, so VERIFY also writes a record into the
# ticket evidence directory. The evidence directory is committed with the PR, and
# `ci-audit` re-checks it on GitHub: proof files, report hash, review pinned to an
# ancestor commit with no code changes since, approvals and identity fields.

RECORD_NAME = "verification-record.json"


def evidence_root():
    return str(config_value(CONFIG, "verification", "evidence_dir",
        default="artifacts/verification")).replace("\\", "/").strip("/")


def repo_relative(path):
    return Path(path).resolve().relative_to(project_root()).as_posix()


def git_output(*args):
    result = subprocess.run(["git", *args], cwd=str(project_root()), capture_output=True, text=True)
    return result.returncode, result.stdout


def uncommitted_outside_evidence():
    """Changed or untracked paths outside the evidence directory, or None without Git."""
    result = subprocess.run(["git", "status", "--porcelain", "-z", "--untracked-files=all"],
        cwd=str(project_root()), capture_output=True)
    if result.returncode != 0:
        return None
    paths = []
    for entry in result.stdout.decode("utf-8", errors="replace").split("\0"):
        if len(entry) < 4:
            continue
        path = entry[3:].replace("\\", "/")
        if not path.startswith(evidence_root() + "/"):
            paths.append(path)
    return paths


def write_verification_record(state, approval=None):
    ticket = state["ticket_id"]
    path = ticket_evidence_dir(ticket) / RECORD_NAME
    record = read_json(path) if path.is_file() else {}
    review = state.get("verification_review") or {}
    record.update({
        "ticket_id": ticket,
        "tier": tier_of(ticket),
        "workflow_version": config_value(CONFIG, "version"),
        "reviewed_revision": review.get("reviewed_revision"),
        "review": {
            key: review.get(key) for key in (
                "model", "verdict", "report_path", "report_sha256",
                "reviewer_session_nonce", "claude_session_id", "recorded_at")
        },
        "builder_sessions": list(state.get("builder_sessions") or []),
    })
    if approval is None:
        record.pop("verify_approved_at", None)
    else:
        record["verify_approved_at"] = approval["approved_at"]
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json_write(path, record)


def audit_ticket(ticket):
    """Re-check a ticket's committed verification evidence (used by ci-audit)."""
    document, error = read_feature(ticket)
    if error:
        return [error]
    tier = ticket_tier(document)
    evidence_dir = ticket_evidence_dir(ticket)
    record_path = evidence_dir / RECORD_NAME
    if not record_path.is_file():
        return [f"No {repo_relative(evidence_dir)}/{RECORD_NAME} committed; record the review and commit the evidence directory"]
    record = read_json(record_path)
    review = record.get("review") or {}
    problems = check_verification_proof(ticket, document)

    if review.get("verdict") != "pass":
        problems.append("Recorded review verdict is not 'pass'")
    try:
        report = project_path(review.get("report_path") or "")
        if not report.is_file() or file_sha256(report) != review.get("report_sha256"):
            problems.append("Review report is missing or changed after it was recorded")
        elif not re.search(r"^Verdict:\s*PASS\s*$", report.read_text(encoding="utf-8"), re.I | re.M):
            problems.append("Review report does not say 'Verdict: PASS'")
        if not is_within(report, evidence_dir):
            problems.append("Review report is outside the ticket evidence directory")
    except (OSError, ValueError):
        problems.append("Review report path is invalid")

    model = str(review.get("model") or "").lower()
    allowed_key = "high_review_models" if tier == "high" else "normal_review_models"
    allowed = [str(item).lower() for item in config_value(CONFIG, "verification", allowed_key, default=[])]
    blocked = [str(item).lower() for item in config_value(CONFIG, "verification", "blocked_review_models", default=["haiku"])]
    if any(item in model for item in blocked) or model not in allowed:
        problems.append(f"Reviewer model '{model}' is not allowed for {tier}-risk work")
    if tier == "normal" and claude_session_required():
        session_id = review.get("claude_session_id")
        if not session_id:
            problems.append("Review has no Claude session identity")
        elif session_id in (record.get("builder_sessions") or []):
            problems.append("Review was recorded by a builder session")

    reviewed = record.get("reviewed_revision") or ""
    code, _ = git_output("merge-base", "--is-ancestor", reviewed, "HEAD") if reviewed else (1, "")
    if code != 0:
        problems.append(f"Reviewed revision {reviewed[:12] or '(none)'} is not in this branch's history")
    else:
        _, changed = git_output("diff", "--name-only", reviewed, "HEAD")
        allowed_prefix = repo_relative(evidence_dir) + "/"
        ssot = feature_readme(ticket).as_posix()
        late = [path for path in changed.splitlines()
                if path and path != ssot and not path.startswith(allowed_prefix)]
        if late:
            problems.append("Files changed after the review: " + ", ".join(late[:10]))
    if "verify" in human_gates_for(tier) and not record.get("verify_approved_at"):
        problems.append("Human 'approve verify' is not recorded")
    return problems


def changed_tickets(paths):
    features = "docs/features/"
    evidence = evidence_root() + "/"
    tickets = set()
    for path in paths:
        if path.startswith(features) and path.endswith("/README.md"):
            name = path[len(features):-len("/README.md")]
            if "/" not in name and name != "template":
                tickets.add(name)
        elif path.startswith(evidence):
            name = path[len(evidence):].split("/", 1)[0]
            if TICKET_PATTERN.match(name) and "/" in path[len(evidence):]:
                tickets.add(name)
    return sorted(tickets)


# --- Commands ---

def require_ticket(state):
    if not state.get("ticket_id"):
        raise ValueError("No active feature. Run ai-feature.py start <TICKET-ID> first.")

def require_phase(state, phase):
    if state.get("phase") != phase:
        raise ValueError(f"Command requires phase '{phase}', current phase is '{state.get('phase')}'.")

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
            raise ValueError(usage + "\nHigh: money, auth, auth, migrations, destructive deletes, mass emails, publishing and external side effects. Normal: reversible, low-blast-radius changes.")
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
    next_state.setdefault("human_corrections", [])
    next_state.setdefault("learning_test", None)
    next_state.setdefault("learning_runs", {})
    next_state.setdefault("learning_status", "pending")
    next_state["builder_session_nonce"] = uuid.uuid4().hex
    next_state["verification_review"] = None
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
    if phase not in trans:
        raise ValueError(f"Phase '{phase}' has no approval gate.")

    if phase == "execute":
        document, error = read_feature(ticket)
        if error:
            raise ValueError(error)
        clear_orphaned_subtask(state, document)

    if phase == "verify":
        config_errors = check_verification_config(ticket) if is_v51() else []
        if config_errors:
            raise ValueError("Verification configuration is incomplete:\n" + "\n".join(f"- {item}" for item in config_errors))
        failures = run_configured_checks("verify_commands", ticket)
        failures += run_configured_checks("user_flow_commands", ticket)
        if failures:
            raise ValueError("Cannot approve 'verify'; configured checks failed:\n" + "\n".join(f"- {item}" for item in failures))

    if phase == "learn" and tier == "normal" and is_v51() and not (state.get("human_corrections") or []):
        state["learning_status"] = "skipped_no_human_corrections"
        state.setdefault("approvals", {})["learn"] = {
            "approved_at": utc_now(),
            "skipped": True,
            "reason": "No human corrections were recorded",
        }
        state["phase"] = trans[phase]
        save_state(state)
        print(f"Learn skipped (no human corrections). Current phase: {state['phase']}.")
        return

    checkers = {
        "analysis": lambda: check_analysis_evidence(ticket),
        "design": lambda: check_design_evidence(ticket),
        "plan": lambda: check_plan_evidence(ticket),
        "execute": lambda: check_execution_evidence(ticket, state),
        "verify": lambda: check_verification_evidence(ticket, state),
        "learn": lambda: check_learning_evidence(ticket, state),
    }
    if phase in checkers:
        missing = checkers[phase]()
        if missing:
            raise ValueError(f"Cannot approve '{phase}'; evidence gate failed:\n" + "\n".join(f"- {item}" for item in missing))

    document, error = read_feature(ticket)
    if error:
        raise ValueError(error)
    approval = {"approved_at": utc_now(), "repository_revision": git_revision()}
    if phase in EVIDENCE_HEADINGS:
        approval["evidence_sha256"] = section_digest(document, phase)
    state.setdefault("approvals", {})[phase] = approval
    if phase == "learn":
        state["learning_status"] = "verified"
    state["phase"] = trans[phase]
    save_state(state)
    if phase == "verify" and is_v51() and state.get("verification_review"):
        write_verification_record(state, approval)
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
    ticket = state["ticket_id"]
    if not is_v51():
        print("Fill the Verification section, then `approve verify`.")
        return
    config_errors = check_verification_config(ticket)
    if config_errors:
        raise ValueError("Verification configuration is incomplete:\n" + "\n".join(f"- {item}" for item in config_errors))
    failures = run_configured_checks("verify_commands", ticket)
    failures += run_configured_checks("user_flow_commands", ticket)
    if failures:
        raise ValueError("Verification commands failed:\n" + "\n".join(f"- {item}" for item in failures))
    map_path = project_path(config_value(CONFIG, "verification", "feature_map", default="docs/FEATURE_MAP.md"))
    print("VERIFY — user-facing feature map (loaded only at this phase):")
    print(map_path.read_text(encoding="utf-8"))
    print(f"Evidence directory: {ticket_evidence_dir(ticket)}")
    print("Next: inspect user flows, save screenshots or verify-session.md, then obtain an independent review.")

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
            if phase == "verify":
                cmd_approve([phase], state)
                state = load_state()
                moved = True
                continue
            if phase == "learn" and tier == "normal" and is_v51() and not (state.get("human_corrections") or []):
                cmd_approve([phase], state)
                state = load_state()
                moved = True
                continue
            checkers = {
                "analysis": lambda: check_analysis_evidence(ticket),
                "design": lambda: check_design_evidence(ticket),
                "plan": lambda: check_plan_evidence(ticket),
                "execute": lambda: check_execution_evidence(ticket, state),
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
        print(f"STOP at '{phase}': needs human approval. Run approve {phase} when ready.")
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

def cmd_record_review(args, state):
    require_ticket(state)
    require_phase(state, "verify")
    if len(args) != 4:
        raise ValueError("Usage: ai-feature.py record-review <reviewer-nonce> <model> <pass|changes_requested> <report-path>")
    nonce, model, verdict, report_value = args
    model, verdict = model.lower(), verdict.lower()
    if len(nonce) < 8 or nonce == state.get("builder_session_nonce"):
        raise ValueError("Reviewer nonce must be unique and differ from the builder session nonce")
    if verdict not in {"pass", "changes_requested"}:
        raise ValueError("Review verdict must be pass or changes_requested")
    tier = tier_of(state["ticket_id"])
    allowed_key = "high_review_models" if tier == "high" else "normal_review_models"
    allowed = [str(item).lower() for item in config_value(CONFIG, "verification", allowed_key, default=[])]
    blocked = [str(item).lower() for item in config_value(CONFIG, "verification", "blocked_review_models", default=["haiku"])]
    if any(item in model for item in blocked) or model not in allowed:
        raise ValueError(f"Model '{model}' is not allowed to grade {tier}-risk work")
    report = project_path(report_value)
    evidence_dir = ticket_evidence_dir(state["ticket_id"]).resolve()
    if not report.is_file() or report.stat().st_size == 0:
        raise ValueError("Reviewer report must exist and be non-empty")
    report_text = report.read_text(encoding="utf-8")
    expected_verdict = "PASS" if verdict == "pass" else "CHANGES_REQUESTED"
    if not re.search(r"^Verdict:\s*" + expected_verdict + r"\s*$", report_text, re.I | re.M):
        raise ValueError(f"Reviewer report must include 'Verdict: {expected_verdict}'")
    if not is_within(report, evidence_dir):
        raise ValueError("Reviewer report must be inside the ticket verification evidence directory")
    dirty = uncommitted_outside_evidence()
    if dirty is None:
        raise ValueError("record-review needs a Git repository so the review can be pinned to a commit")
    if dirty:
        raise ValueError("Commit the work before recording the review (only the evidence directory may be uncommitted): "
                         + ", ".join(dirty[:10]))
    identity = capture_independent_session(state, "review") if tier == "normal" else {}
    state["verification_review"] = {
        **identity,
        "reviewer_session_nonce": nonce,
        "model": model,
        "verdict": verdict,
        "report_path": report.relative_to(project_root()).as_posix(),
        "report_sha256": file_sha256(report),
        "reviewed_revision": git_head_full(),
        "reviewed_worktree_sha256": git_worktree_fingerprint(),
        "recorded_at": utc_now(),
    }
    save_state(state)
    write_verification_record(state)
    print(f"Independent review recorded: {verdict} ({model}).")
    print(f"Commit {repo_relative(evidence_dir)}/ with the PR so CI can audit it.")


def cmd_record_correction(args, state):
    require_ticket(state)
    if state.get("phase") in {"idle", "final"}:
        raise ValueError("Corrections must be recorded before the feature reaches FINAL")
    summary = " ".join(args).strip()
    if not summary or is_placeholder(summary):
        raise ValueError('Usage: ai-feature.py record-correction "<human correction>"')
    previous_phase = state.get("phase")
    state.setdefault("human_corrections", []).append({
        "summary": summary,
        "recorded_at": utc_now(),
        "revision": git_head_full(),
    })
    state["learning_test"] = None
    state["learning_runs"] = {}
    state["learning_status"] = "required"
    if previous_phase in {"verify", "learn"}:
        state["verification_review"] = None
        stale_record = ticket_evidence_dir(state["ticket_id"]) / RECORD_NAME
        if stale_record.is_file():
            stale_record.unlink()
        approvals = state.setdefault("approvals", {})
        approvals.pop("verify", None)
        approvals.pop("learn", None)
        if previous_phase == "learn":
            state["phase"] = "verify"
    save_state(state)
    print("Human correction recorded. A fresh session must author and prove a regression test at LEARN.")


def cmd_record_learning_test(args, state):
    require_ticket(state)
    require_phase(state, "learn")
    if len(args) != 3:
        raise ValueError("Usage: ai-feature.py record-learning-test <author-nonce> <model> <test-path>")
    nonce, model, path_value = args
    if len(nonce) < 8 or nonce == state.get("builder_session_nonce"):
        raise ValueError("Test author nonce must differ from the builder session nonce")
    if "haiku" in model.lower():
        raise ValueError("Haiku is read-only and cannot author regression tests")
    path = project_path(path_value)
    if not path.is_file():
        raise ValueError(f"Regression test does not exist: {path_value}")
    identity = capture_independent_session(state, "regression test author")
    state["learning_test"] = {
        **identity,
        "session_nonce": nonce,
        "model": model.lower(),
        "path": path.relative_to(project_root()).as_posix(),
        "sha256": file_sha256(path),
        "recorded_at": utc_now(),
    }
    state["learning_runs"] = {}
    save_state(state)
    print(f"Fresh-session regression test registered: {path_value}")


def cmd_run_learning_check(args, state):
    require_ticket(state)
    require_phase(state, "learn")
    if len(args) < 3 or args[0] not in {"red", "green"} or args[1] != "--":
        raise ValueError("Usage: ai-feature.py run-learning-check <red|green> -- <test command>")
    test = state.get("learning_test")
    if not isinstance(test, dict):
        raise ValueError("Register the fresh-session regression test first")
    command = " ".join(args[2:]).strip()
    if not command or test["path"] not in command:
        raise ValueError("The command must explicitly run the registered regression test path")
    stage = args[0]
    evidence_dir = ticket_evidence_dir(state["ticket_id"]) / "learning"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["AI_WORKFLOW_TICKET_ID"] = state["ticket_id"]
    env["AI_WORKFLOW_LEARNING_STAGE"] = stage
    env["AI_WORKFLOW_TEST_PATH"] = test["path"]
    result = subprocess.run(command, shell=True, cwd=project_root(), capture_output=True, text=True, env=env)
    output = (result.stdout or "") + (result.stderr or "")
    log_path = evidence_dir / f"{stage}.log"
    log_path.write_text(f"$ {command}\nexit_code: {result.returncode}\n{output}\n", encoding="utf-8")
    state.setdefault("learning_runs", {})[stage] = {
        "test_path": test["path"],
        "command": command,
        "exit_code": result.returncode,
        "log_path": log_path.relative_to(project_root()).as_posix(),
        "log_sha256": file_sha256(log_path),
        "worktree_sha256": git_worktree_fingerprint(),
        "recorded_at": utc_now(),
    }
    save_state(state)
    if stage == "red":
        accepted_patterns = config_value(CONFIG, "learning", "red_failure_patterns",
            default=[r"FAIL:", r"FAILED", r"\b[1-9][0-9]* failed\b"])
        rejected_patterns = config_value(CONFIG, "learning", "red_failure_reject_patterns",
            default=[r"ERROR collecting", r"ModuleNotFoundError", r"ImportError",
                     r"command not found", r"No tests found"])
        has_test_failure = any(re.search(pattern, output, re.I) for pattern in accepted_patterns)
        is_setup_failure = any(re.search(pattern, output, re.I) for pattern in rejected_patterns)
        expected = result.returncode != 0 and has_test_failure and not is_setup_failure
    else:
        expected = result.returncode == 0
    if not expected:
        expected_text = "an actual test assertion failure" if stage == "red" else "pass"
        raise ValueError(f"Expected regression test to {expected_text} during {stage.upper()} run; got exit {result.returncode}. See {log_path}.")
    print(f"{stage.upper()} run captured (exit {result.returncode}): {log_path}")


def cmd_ci_audit(args, state):
    usage = "Usage: ai-feature.py ci-audit [--base <git-ref>] [--skip-checks]"
    base = None
    skip_checks = False
    rest = list(args)
    while rest:
        item = rest.pop(0)
        if item == "--base" and rest:
            base = rest.pop(0)
        elif item == "--skip-checks":
            skip_checks = True
        else:
            raise ValueError(usage)
    if not is_v51():
        print("ci-audit applies to v5.1 configs; nothing to audit.")
        return
    if base is None:
        base = "origin/" + (os.environ.get("GITHUB_BASE_REF") or "main")
    code, output = git_output("diff", "--name-only", f"{base}...HEAD")
    if code != 0:
        raise ValueError(f"Cannot diff against {base}; fetch full history (actions/checkout fetch-depth: 0)")
    paths = [line for line in output.splitlines() if line]
    tickets = changed_tickets(paths)
    if not tickets:
        if flag_enabled("verification", "ci_require_ticket", default=False) and paths:
            raise ValueError("This change has no workflow ticket; ci_require_ticket is enabled")
        print("No workflow tickets changed; nothing to audit.")
        return
    problems = []
    for ticket in tickets:
        problems += [f"{ticket}: {item}" for item in audit_ticket(ticket)]
    if not skip_checks:
        # Fresh run on CI; logs go to a scratch directory so they never mix with committed evidence.
        scratch = tempfile.mkdtemp(prefix="ai-workflow-ci-")
        problems += run_configured_checks("verify_commands", "ci-audit", scratch)
        problems += run_configured_checks("user_flow_commands", "ci-audit", scratch)
        print(f"CI check logs: {scratch}")
    if problems:
        raise ValueError("Verification audit failed:\n" + "\n".join(f"- {item}" for item in problems))
    print("Verification audit passed for: " + ", ".join(tickets))


def cmd_reset(args, state):
    if ACTIVE_FILE.exists():
        ACTIVE_FILE.unlink()
    print("Active feature cleared. Per-feature state and SSOTs preserved.")

def validate_config():
    errors = []
    version = config_value(CONFIG, "version")
    if version not in ("5.1.0", "5.0.0", "4.0.0", "3.2.0"):
        errors.append(f"version should be 5.1.0 (found {version})")
    if version == "5.1.0":
        for section in ["checks", "verification", "learning"]:
            if not isinstance(CONFIG.get(section), dict):
                errors.append(f"missing top-level section: {section}")
        if not flag_enabled("checks", "enabled", default=False):
            errors.append("checks.enabled must be true in v5.1")
        commands = config_value(CONFIG, "checks", "verify_commands", default=[])
        if not isinstance(commands, list) or not commands:
            errors.append("checks.verify_commands must contain at least one command")
        if not isinstance(config_value(CONFIG, "checks", "user_flow_commands", default=None), list):
            errors.append("checks.user_flow_commands must be a list (use [] when not applicable)")
        normal_gates = config_value(CONFIG, "workflow", "human_gates_normal", default=["plan"])
        if not isinstance(normal_gates, list) or "plan" not in normal_gates or not set(normal_gates) <= {"plan", "verify"}:
            errors.append("workflow.human_gates_normal must be [plan] or [plan, verify]")
        for key in ["normal_review_models", "high_review_models", "blocked_review_models"]:
            values = config_value(CONFIG, "verification", key, default=None)
            if not isinstance(values, list) or not values:
                errors.append(f"verification.{key} must be a non-empty list")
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

COMMANDS = {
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
    "record-review": cmd_record_review,
    "record-correction": cmd_record_correction,
    "record-learning-test": cmd_record_learning_test,
    "run-learning-check": cmd_run_learning_check,
    "ci-audit": cmd_ci_audit,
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
        if command in BUILDER_COMMANDS:
            remember_builder_session()
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
