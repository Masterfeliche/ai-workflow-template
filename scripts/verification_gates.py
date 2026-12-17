"""Verification-first gates for AI Engineering Workflow v5.1 (stdlib only).

Every validator returns a list of human-readable problems; an empty list
means the gate passes. Validators never modify workflow state.
"""
import hashlib
import json
import re
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROLES = {"builder", "reviewer", "learner"}
SESSION_START = "claude_session_start"
DEFAULT_EVIDENCE_KINDS = ["e2e", "playwright", "screenshot", "runtime_log", "api_trace"]
PASSING_RESULTS = {
    "e2e": {"passed"},
    "playwright": {"passed"},
    "screenshot": {"captured"},
    "runtime_log": {"passed", "observed"},
    "api_trace": {"passed", "observed"},
}
EXIT_ZERO = re.compile(r"(?m)^EXIT_CODE:\s*0\s*$")
FEATURE_MAP_HEADING = re.compile(r"^##\s+(FM-\d{3,})\b", re.M)
PLACEHOLDER_FIELD = re.compile(r"^- \*\*[^*]+:\*\*\s*\[[^\]]*\]\s*$", re.M)
NORMAL_TIER = re.compile(r"^\*\*Risk Tier:\*\*\s*normal\b", re.I | re.M)


# --- Small helpers ---

def cfg(config, *keys, default=None):
    node = config
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def render(value, ticket):
    return str(value).replace("{{ticket_id}}", ticket)


def now():
    return datetime.now(timezone.utc).isoformat()


def git(root, *args):
    return subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True)


def head(root="."):
    result = git(root, "rev-parse", "HEAD")
    return result.stdout.strip() if result.returncode == 0 else None


def diff_hash(root, base):
    """SHA-256 of the raw bytes of `git diff --binary base..HEAD` (matches sha256sum)."""
    if not base:
        return None
    result = subprocess.run(["git", "diff", "--binary", f"{base}..HEAD"], cwd=str(root), capture_output=True)
    if result.returncode != 0:
        return None
    return hashlib.sha256(result.stdout).hexdigest()


def transcript_problem(session_id, transcript_path):
    """Claude sessions must point at their own transcript under ~/.claude/projects.

    This makes casual impersonation fail; it is not tamper-proof (see README trust boundary).
    """
    if not transcript_path:
        return "Session transcript path missing. Update the SessionStart hook and start a new session."
    path = Path(transcript_path).expanduser().resolve()
    projects = (Path.home() / ".claude" / "projects").resolve()
    try:
        path.relative_to(projects)
    except ValueError:
        return f"Transcript is not under {projects}: {path}"
    if path.stem != session_id:
        return f"Transcript {path.name} does not belong to session {session_id}"
    if not path.is_file() or path.stat().st_size == 0:
        return f"Transcript for session {session_id} does not exist yet; send a message first"
    return None


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def safe_file(root, value):
    """Return the file at `value` if it exists inside `root`, else None."""
    if not isinstance(value, str) or not value.strip():
        return None
    base = Path(root).resolve()
    path = (base / value).resolve()
    try:
        path.relative_to(base)
    except ValueError:
        return None
    return path if path.is_file() else None


def non_empty_file(root, value):
    path = safe_file(root, value)
    return path if path is not None and path.stat().st_size > 0 else None


def read_json(root, value):
    path = safe_file(root, value)
    if path is None:
        return None, f"Missing or unsafe artifact: {value}"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"Cannot read {value}: {exc}"


def model_allowed(config, key, model):
    """An empty or missing allow-list means any model (Haiku is checked separately)."""
    allowed = cfg(config, "verification", key, default=[]) or []
    return not allowed or any(name.lower() in (model or "") for name in allowed)


# --- Sessions and corrections ---

def registered(state, role, session_id):
    if not session_id:
        return None
    if role in ("builder", "learner"):
        item = state.get(f"{role}_session") or {}
        return item if item.get("session_id") == session_id else None
    for item in state.get("reviewer_sessions", []):
        if isinstance(item, dict) and item.get("session_id") == session_id:
            return item
    return None


def register_session(state, role, provider, model, session_id=None,
                     capture_method="manual_attestation", source=None, transcript_path=None):
    if role not in ROLES:
        raise ValueError("Role must be builder, reviewer or learner")
    if not provider or not model:
        raise ValueError("Provider and model are required")
    if role in ("reviewer", "learner") and "haiku" in model.lower():
        raise ValueError("Haiku cannot grade or author correction tests")
    item = {
        "session_id": (session_id or uuid.uuid4().hex).strip(),
        "provider": provider.strip().lower(),
        "model": model.strip().lower(),
        "capture_method": capture_method,
        "source": source,
        "transcript_path": transcript_path,
        "registered_at": now(),
    }
    if not item["session_id"]:
        raise ValueError("Session ID cannot be empty")
    if role == "reviewer":
        rows = state.setdefault("reviewer_sessions", [])
        rows[:] = [row for row in rows if row.get("session_id") != item["session_id"]]
        rows.append(item)
    else:
        state[f"{role}_session"] = item
    return item


def record_correction(state, summary, base):
    summary = (summary or "").strip()
    if not summary:
        raise ValueError("Correction summary is required")
    if not base:
        raise ValueError("Commit the pre-fix state before recording a correction")
    rows = state.setdefault("human_corrections", [])
    item = {"id": f"C-{len(rows) + 1:03d}", "summary": summary,
            "base_revision": base, "recorded_at": now()}
    rows.append(item)
    return item


def record_human_correction(state, summary, base_revision):
    return record_correction(state, summary, base_revision)


# --- VERIFY ---

def ticket_tier(root, ticket, errors):
    ssot = Path(root) / "docs" / "features" / ticket / "README.md"
    try:
        document = ssot.read_text(encoding="utf-8")
    except OSError:
        errors.append(f"Feature SSOT missing: {ssot}")
        return "high"
    return "normal" if NORMAL_TIER.search(document) else "high"


def check_builder(state, tier, config):
    builder = state.get("builder_session") or {}
    if not registered(state, "builder", builder.get("session_id")):
        return ["Builder session not registered"], builder
    errors = []
    if builder.get("capture_method") != SESSION_START:
        errors.append("Builder must be captured by the Claude SessionStart hook")
    if not model_allowed(config, f"{tier}_builder_models", builder.get("model")):
        errors.append(f"Builder model '{builder.get('model')}' is not allowed for {tier} tier")
    return errors, builder


def check_reviewer(manifest, state, tier, builder, config):
    reviewer = manifest.get("reviewer") or {}
    reviewer_id = reviewer.get("session_id")
    record = registered(state, "reviewer", reviewer_id)
    errors = []
    if reviewer_id and reviewer_id == builder.get("session_id"):
        errors.append("Builder cannot grade its own work")
    if manifest.get("verdict") != "approved" or reviewer.get("verdict") != "approved":
        errors.append("Reviewer verdict must be approved")
    if not record:
        return errors + ["Reviewer must be independently registered"]
    if (reviewer.get("provider", "").lower() != record.get("provider", "")
            or reviewer.get("model", "").lower() != record.get("model", "")):
        errors.append("Reviewer identity does not match registered session")
    if "haiku" in record.get("model", ""):
        errors.append("Haiku cannot be final grader")
    if tier == "normal":
        if record.get("capture_method") != SESSION_START or record.get("source") != "startup":
            errors.append("Normal reviewer must be a fresh Claude startup session")
        elif transcript_problem(record.get("session_id"), record.get("transcript_path")):
            errors.append("Reviewer transcript: " + transcript_problem(record.get("session_id"), record.get("transcript_path")))
        elif record.get("transcript_path") == builder.get("transcript_path"):
            errors.append("Reviewer and builder share a transcript")
        if not model_allowed(config, "normal_reviewer_models", record.get("model")):
            errors.append(f"Reviewer model '{record.get('model')}' is not allowed for normal tier")
    elif record.get("provider") == builder.get("provider"):
        errors.append("High reviewer must use a different model provider")
    return errors


def check_command_logs(manifest, state, root, config):
    run = state.get("verification_run") or {}
    recorded = set(run.get("log_paths") or [])
    logs = manifest.get("command_logs")
    if not isinstance(logs, list) or not logs:
        return ["command_logs must reference verification and E2E logs"]
    errors, seen, stages = [], set(), set()
    for row in logs:
        if not isinstance(row, dict):
            errors.append("command_logs entries must be objects")
            continue
        value = row.get("path")
        seen.add(value)
        stages.add(row.get("stage"))
        file = non_empty_file(root, value)
        if file is None:
            errors.append(f"Command log missing/empty: {value}")
            continue
        if row.get("sha256") != sha256(file):
            errors.append(f"Command log hash mismatch: {value}")
        if not EXIT_ZERO.search(file.read_text(encoding="utf-8", errors="replace")):
            errors.append(f"Command log not successful: {value}")
    if seen != recorded:
        errors.append("Manifest command logs must exactly match latest /verify run")
    if "verify" not in stages:
        errors.append("Missing normal verification command log")
    if cfg(config, "verification", "require_e2e", default=True) and "e2e" not in stages:
        errors.append("Missing E2E command log")
    return errors


def check_feature_map(manifest, root, config):
    errors = []
    known = set()
    fmap = safe_file(root, cfg(config, "verification", "feature_map", default="docs/FEATURE_MAP.md"))
    sections = {}
    if fmap is None:
        errors.append("Feature Map missing")
    else:
        text = fmap.read_text(encoding="utf-8")
        parts = re.split(r"(?m)^(?=##\s)", text)
        for part in parts:
            match = FEATURE_MAP_HEADING.match(part)
            if match:
                sections[match.group(1)] = part
        if not sections:
            errors.append("Feature Map needs FM-NNN headings")
    ids = manifest.get("feature_map_ids")
    if not isinstance(ids, list) or not ids:
        return errors + ["feature_map_ids must identify affected user flows"], []
    for item in ids:
        if item not in sections:
            errors.append(f"Unknown Feature Map ID: {item}")
        elif PLACEHOLDER_FIELD.search(sections[item]):
            errors.append(f"Feature Map flow {item} still has [placeholder] fields")
    return errors, ids


def check_user_evidence(manifest, root, config, flow_ids):
    evidence = manifest.get("user_evidence")
    if not isinstance(evidence, list) or not evidence:
        evidence = []
    errors = [] if evidence else ["user_evidence must reference real artifacts"]
    allowed = set(cfg(config, "verification", "allowed_evidence_kinds", default=DEFAULT_EVIDENCE_KINDS))
    valid = set()
    for item in evidence:
        if not isinstance(item, dict):
            errors.append("Evidence item must be an object")
            continue
        kind, path = item.get("kind"), item.get("path")
        if kind not in allowed:
            errors.append(f"Unsupported evidence kind: {kind}")
            continue
        file = non_empty_file(root, path)
        if file is None:
            errors.append(f"Evidence missing/empty: {path}")
            continue
        if item.get("feature_map_id") not in flow_ids:
            errors.append(f"Evidence not linked to selected flow: {path}")
        if item.get("sha256") != sha256(file):
            errors.append(f"Evidence SHA-256 mismatch: {path}")
        if item.get("result") not in PASSING_RESULTS.get(kind, set()):
            errors.append(f"Evidence result is not passing: {path}")
        else:
            valid.add(kind)
    if cfg(config, "verification", "require_user_level_evidence", default=True) and not valid:
        errors.append("At least one valid user-level artifact is required")
    if cfg(config, "verification", "require_e2e", default=True) and not valid & {"e2e", "playwright"}:
        errors.append("A passing E2E/Playwright artifact is required")
    return errors


def validate_verification(ticket, state, config, root="."):
    root = Path(root)
    path = render(cfg(config, "verification", "manifest",
                      default="docs/features/{{ticket_id}}/verification.json"), ticket)
    manifest, error = read_json(root, path)
    if error:
        return [error]
    errors = []
    if manifest.get("schema_version") != 1 or manifest.get("ticket_id") != ticket:
        errors.append("Manifest schema_version/ticket_id invalid")

    tier = ticket_tier(root, ticket, errors)
    default_mode = "fresh_session" if tier == "normal" else "cross_model"
    mode = cfg(config, "verification", f"{tier}_review_mode", default=default_mode)
    if manifest.get("review_mode") != mode:
        errors.append(f"Review mode must be {mode} for {tier} tier")

    builder_errors, builder = check_builder(state, tier, config)
    errors += builder_errors
    errors += check_reviewer(manifest, state, tier, builder, config)

    current = head(root)
    if not current or manifest.get("reviewed_revision") != current:
        errors.append("Reviewer HEAD must equal current full Git HEAD")
    worktree = git(root, "status", "--porcelain", "--untracked-files=all")
    if worktree.returncode or worktree.stdout.strip():
        errors.append("Working tree must be clean before grading; commit code and ticket SSOT "
                      "changes first (verification artifacts and state are gitignored)")
    if not current or (state.get("verification_run") or {}).get("revision") != current:
        errors.append("Run /verify against current HEAD before approving")

    errors += check_command_logs(manifest, state, root, config)
    actual_diff = diff_hash(root, state.get("ticket_base_revision"))
    if not actual_diff or manifest.get("diff_sha256") != actual_diff:
        errors.append("Ticket diff SHA-256 is missing or stale")

    map_errors, flow_ids = check_feature_map(manifest, root, config)
    errors += map_errors
    errors += check_user_evidence(manifest, root, config, flow_ids)

    review = non_empty_file(root, manifest.get("review_artifact"))
    if review is None:
        errors.append("Independent review artifact missing/empty")
    else:
        body = review.read_text(encoding="utf-8", errors="replace")
        reviewer_id = (manifest.get("reviewer") or {}).get("session_id")
        if not all(value and value in body for value in (current, actual_diff, reviewer_id)):
            errors.append("Review artifact must include current HEAD, diff hash and reviewer session ID")
    return errors


# --- LEARN ---

def check_correction_test(row, correction, root):
    cid = row.get("correction_id")
    test = row.get("test_path")
    if non_empty_file(root, test) is None:
        return [f"{cid}: regression test missing"]
    errors = []
    changed = git(root, "diff", "--name-only", f"{correction.get('base_revision')}..HEAD")
    if changed.returncode or test not in changed.stdout.splitlines():
        errors.append(f"{cid}: test must be committed after pre-fix revision")
    if not str(row.get("mutation_note", "")).strip():
        errors.append(f"{cid}: mutation note is required")
    for stage, must_pass in (("red", False), ("green", True)):
        result = row.get(stage) or {}
        if str(test) not in str(result.get("command", "")):
            errors.append(f"{cid}: {stage} command must run regression test")
        log = non_empty_file(root, result.get("log_path"))
        if log is None:
            errors.append(f"{cid}: {stage} log missing")
        elif result.get("sha256") != sha256(log):
            errors.append(f"{cid}: {stage} log hash mismatch")
        code = result.get("exit_code")
        if not isinstance(code, int):
            errors.append(f"{cid}: {stage} exit_code missing")
        elif must_pass and code != 0:
            errors.append(f"{cid}: GREEN must pass")
        elif not must_pass and code == 0:
            errors.append(f"{cid}: RED must fail")
    return errors


def validate_learning(ticket, state, config, root="."):
    corrections = state.get("human_corrections") or []
    if not corrections:
        return []
    path = render(cfg(config, "learning", "manifest",
                      default="docs/features/{{ticket_id}}/learning.json"), ticket)
    manifest, error = read_json(root, path)
    if error:
        return [error]
    errors = []
    if manifest.get("schema_version") != 1 or manifest.get("ticket_id") != ticket:
        errors.append("Learning manifest schema_version/ticket_id invalid")
    author = manifest.get("author_session_id")
    learner = registered(state, "learner", author)
    if not learner:
        errors.append("Learner must be separately registered")
    elif learner.get("capture_method") != SESSION_START or learner.get("source") != "startup":
        errors.append("Learner must be a fresh Claude startup session")
    if author == (state.get("builder_session") or {}).get("session_id"):
        errors.append("Builder cannot author its own correction regression")
    rows = manifest.get("correction_tests")
    if not isinstance(rows, list):
        return errors + ["correction_tests must be a list"]
    wanted = sorted(item.get("id") for item in corrections)
    got = sorted(row.get("correction_id") for row in rows if isinstance(row, dict))
    if wanted != got:
        errors.append("Exactly one regression test is required for every correction")
    by_id = {item.get("id"): item for item in corrections}
    for row in rows:
        if isinstance(row, dict) and row.get("correction_id") in by_id:
            errors += check_correction_test(row, by_id[row["correction_id"]], root)
    return errors


# --- Commands and config ---

def run_configured_commands(key, config, ticket, root="."):
    """Run configured commands, writing one log per command. Returns (failures, log_paths)."""
    root = Path(root).resolve()
    if cfg(config, "checks", "enabled", default=False) is not True:
        return ["checks.enabled must be true; fail-closed VERIFY"], []
    stages = [(key.replace("_commands", ""), list(cfg(config, "checks", key, default=[]) or []))]
    if key == "verify_commands":
        e2e = list(cfg(config, "checks", "e2e_commands", default=[]) or [])
        if cfg(config, "verification", "require_e2e", default=True) and not e2e:
            return ["checks.e2e_commands is required"], []
        stages.append(("e2e", e2e))
    empty = [name for name, commands in stages if not commands]
    if empty:
        return [f"No commands configured for required stage: {name}" for name in empty], []

    artifacts_dir = cfg(config, "verification", "artifacts_dir", default="artifacts/verification")
    out = root / artifacts_dir / ticket / "checks"
    out.mkdir(parents=True, exist_ok=True)
    errors, paths = [], []
    for stage, commands in stages:
        for index, command in enumerate(commands, 1):
            if not isinstance(command, str) or not command.strip():
                errors.append(f"Invalid {stage} command")
                continue
            result = subprocess.run(command, shell=True, cwd=str(root), capture_output=True, text=True)
            payload = (f"COMMAND: {command}\nEXIT_CODE: {result.returncode}\n\n"
                       f"--- STDOUT ---\n{result.stdout}\n--- STDERR ---\n{result.stderr}\n")
            path = out / f"{stage}-{index:02d}.log"
            path.write_text(payload, encoding="utf-8")
            relative = path.relative_to(root).as_posix()
            paths.append(relative)
            print(f"Evidence log: {relative}")
            if result.returncode:
                errors.append(f"Command failed ({result.returncode}): {command}\n{payload[-2500:]}")
    return errors, paths


def validate_v51_config(config):
    errors = []
    if config.get("version") != "5.1.0":
        errors.append("version must be 5.1.0")
    workflow = config.get("workflow") or {}
    if "learn" not in (workflow.get("phases") or []) or "learn" not in (workflow.get("phases_high") or []):
        errors.append("Both tiers must include LEARN")
    if set(workflow.get("human_gates_normal") or []) not in ({"plan"}, {"plan", "verify"}):
        errors.append("Normal human gates must be [plan] or [plan, verify]")
    if set(workflow.get("human_gates_high") or []) != {"analysis", "design", "plan", "execute", "verify"}:
        errors.append("High human gates must retain ANALYSIS, DESIGN, PLAN, EXECUTE, VERIFY")
    checks = config.get("checks") or {}
    if checks.get("enabled") is not True:
        errors.append("checks.enabled must be true")
    for key in ("subtask_commands", "verify_commands"):
        if not checks.get(key):
            errors.append(f"checks.{key} must not be empty")
    verification = config.get("verification") or {}
    if verification.get("require_e2e", True) and not checks.get("e2e_commands"):
        errors.append("checks.e2e_commands is required")
    for key in ("feature_map", "manifest", "artifacts_dir"):
        if not verification.get(key):
            errors.append(f"verification.{key} is required")
    if not (config.get("learning") or {}).get("manifest"):
        errors.append("learning.manifest is required")
    return errors
