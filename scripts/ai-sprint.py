#!/usr/bin/env python3
"""Create and validate sprint engineering/learning artifacts (stdlib only)."""
import importlib.util
import json
import re
import sys
from pathlib import Path

SPRINT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
ROOT = Path("docs/sprints")
TEMPLATES = ROOT / "templates"


def safe_id(value):
    if not SPRINT_ID.fullmatch(value or "") or value in {".", ".."}:
        raise ValueError("Sprint ID must match [A-Za-z0-9][A-Za-z0-9._-]{0,63}.")
    return value


def read(path):
    return path.read_text(encoding="utf-8") if path.exists() else None


def section_body(document, heading):
    """Body under a heading. A leading '1. ' on the heading is ignored."""
    match = re.search(r"^##\s+(?:\d+\.\s+)?" + re.escape(heading) + r"\s*$", document, re.M | re.I)
    if not match:
        return None
    tail = document[match.end():]
    next_heading = re.search(r"^##\s+", tail, re.M)
    return tail[:next_heading.start()] if next_heading else tail


def section_issue(document, heading):
    """None when the section has real content. Template filler and empty tables fail."""
    body = section_body(document, heading)
    if body is None:
        return f"section is missing: {heading}"
    unchecked = False
    meaningful = False
    in_table = False
    for raw in body.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("<!--") or stripped.startswith(">"):
            continue
        if stripped.lower() in {"-", "*", "tbd", "todo", "n/a", "none"}:
            in_table = False
            continue
        if re.match(r"^[-*]\s+\[ \]", stripped):
            unchecked = True
            in_table = False
            continue
        if re.match(r"^[-*]\s+\[[xX]\]", stripped):
            meaningful = True
            in_table = False
            continue
        if stripped.startswith("|"):
            if re.fullmatch(r"[\s|:-]+", stripped) and "-" in stripped:
                continue
            if not in_table:
                in_table = True
                continue
            meaningful = True
            continue
        in_table = False
        meaningful = True
    if unchecked:
        return f"unchecked checklist items remain: {heading}"
    if not meaningful:
        return f"section is empty or still a placeholder: {heading}"
    return None


_LOADED = {}


def _sibling(name):
    if name not in _LOADED:
        path = Path(__file__).resolve().parent / name
        module_name = "sprint_runtime_" + name.replace(".py", "").replace("-", "_")
        spec = importlib.util.spec_from_file_location(module_name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _LOADED[name] = module
    return _LOADED[name]


def knowledge_delta_errors(delta, sprint_id):
    if not isinstance(delta, dict) or delta.get("sprint_id") != sprint_id or not isinstance(delta.get("items"), list):
        return ["KNOWLEDGE_DELTA.json must contain matching sprint_id and an items array."]
    workflow = _sibling("ai-feature.py")
    validate_record = _sibling("ai-knowledge.py").validate_record
    publish_only = workflow.flag_enabled("learning", "publish_only_after_approval")
    errors = []
    for index, record in enumerate(delta["items"]):
        errors.extend(validate_record(record, f"items[{index}]"))
        if publish_only and isinstance(record, dict) and record.get("status") not in {"approved", "deprecated", "superseded"}:
            errors.append(
                f"items[{index}]: status must be approved, deprecated, or superseded before sprint finalization"
            )
    return errors


def feature_finalized_error(feature_id, state_dir=None):
    workflow = _sibling("ai-feature.py")
    try:
        workflow.validate_ticket(feature_id)
    except ValueError as exc:
        return f"{feature_id}: {exc}"
    path = Path(state_dir) / f"{feature_id}.json" if state_dir else workflow.feature_state_path(feature_id)
    if not path.exists():
        return f"{feature_id}: workflow state is missing. Run ai-feature.py finalize before closing the sprint."
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return f"{feature_id}: workflow state is not valid JSON."
    if state.get("phase") != "final" or not state.get("finalized_at"):
        return (
            f"{feature_id}: feature phase is '{state.get('phase')}', "
            "expected final with finalized_at recorded."
        )
    return None


def feature_ids(plan):
    match = re.search(r"^##\s+Feature IDs\s*$", plan, re.M | re.I)
    if not match:
        return []
    tail = plan[match.end():]
    next_heading = re.search(r"^##\s+", tail, re.M)
    body = tail[:next_heading.start()] if next_heading else tail
    ids = []
    for line in body.splitlines():
        candidate = line.strip().lstrip("-* ").strip().strip("`")
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", candidate):
            ids.append(candidate)
    return list(dict.fromkeys(ids))


def start(sprint_id):
    sprint_id = safe_id(sprint_id)
    directory = ROOT / sprint_id
    if directory.exists():
        raise ValueError(f"{directory} already exists; refusing to overwrite sprint artifacts.")
    directory.mkdir(parents=True)
    mapping = {
        "SPRINT_PLAN.md": "SPRINT_PLAN.md",
        "SPRINT_SUMMARY.md": "SPRINT_SUMMARY.md",
        "LEARNING_PACK.md": "LEARNING_PACK.md",
        "ASSESSMENT.md": "ASSESSMENT.md",
    }
    for target, source in mapping.items():
        template = TEMPLATES / source
        if not template.exists():
            raise FileNotFoundError(f"Required sprint template is missing: {template}")
        content = template.read_text(encoding="utf-8").replace("<SPRINT-ID>", sprint_id)
        (directory / target).write_text(content, encoding="utf-8")
    (directory / "KNOWLEDGE_DELTA.json").write_text(
        json.dumps({"schema_version": "1.0.0", "sprint_id": sprint_id, "items": []}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Created sprint workspace: {directory}")
    print("Add real feature IDs, objectives and evidence. No work or learning has been inferred.")


def validate(sprint_id):
    sprint_id = safe_id(sprint_id)
    directory = ROOT / sprint_id
    required = ["SPRINT_PLAN.md", "SPRINT_SUMMARY.md", "LEARNING_PACK.md", "ASSESSMENT.md", "KNOWLEDGE_DELTA.json"]
    errors = [f"Missing required artifact: {name}" for name in required if not (directory / name).exists()]
    if errors:
        return errors
    plan = read(directory / "SPRINT_PLAN.md")
    summary = read(directory / "SPRINT_SUMMARY.md")
    learning = read(directory / "LEARNING_PACK.md")
    assessment = read(directory / "ASSESSMENT.md")
    ids = feature_ids(plan)
    if not ids:
        errors.append("Sprint Plan must list at least one Feature ID under '## Feature IDs'.")
    if "<SPRINT-ID>" in plan or "<SPRINT-ID>" in summary or "<SPRINT-ID>" in learning:
        errors.append("Replace remaining <SPRINT-ID> placeholders.")
    for label, document, headings in (
        ("Sprint Plan", plan, ["Sprint objective", "Success measures", "Feature IDs", "Learning objectives", "Sprint acceptance criteria"]),
        ("Sprint Summary", summary, ["Objective and outcome", "Delivered features", "Incomplete work and carryover", "Architecture drift review", "Approval"]),
        ("Learning Pack", learning, [
            "Sprint learning overview", "System walkthrough", "System design lessons", "Engineering concepts",
            "Architecture and design decisions", "Codebase walkthrough", "Data, API and event flows",
            "Testing and verification", "Failure modes and debugging", "Practical exercises",
            "Teach-back assessment", "Knowledge delta", "Review and limitations",
        ]),
        ("Assessment", assessment, ["Understanding objectives", "Teach-back questions", "Practical exercise", "Assessment outcome"]),
    ):
        for heading in headings:
            issue = section_issue(document, heading)
            if issue:
                errors.append(f"{label} {issue}")
    for feature_id in ids:
        feature_path = Path("docs/features") / feature_id / "README.md"
        if not feature_path.exists():
            errors.append(f"Linked feature SSOT does not exist: {feature_path}")
            continue
        feature_doc = read(feature_path)
        dod = re.search(r"^##\s+(?:\d+\.\s+)?Definition of Done\s*$([\s\S]*?)(?=^##\s+|\Z)", feature_doc, re.M)
        if not dod:
            errors.append(f"{feature_id}: Definition of Done section missing.")
        elif re.search(r"^- \[ \] ", dod.group(1), re.M):
            errors.append(f"{feature_id}: unchecked Definition of Done items remain.")
        finalized = feature_finalized_error(feature_id)
        if finalized:
            errors.append(finalized)
    try:
        delta = json.loads(read(directory / "KNOWLEDGE_DELTA.json"))
        errors.extend(knowledge_delta_errors(delta, sprint_id))
    except (json.JSONDecodeError, TypeError):
        errors.append("KNOWLEDGE_DELTA.json is not valid JSON.")
    return errors


def main(argv):
    if len(argv) != 3 or argv[1] not in {"start", "status", "validate", "finalize"}:
        print("Usage: ai-sprint.py <start|status|validate|finalize> <SPRINT-ID>")
        return 2
    action, sprint_id = argv[1], safe_id(argv[2])
    directory = ROOT / sprint_id
    if action == "start":
        start(sprint_id)
        return 0
    if action == "status":
        if not directory.exists():
            print(f"Unknown sprint: {sprint_id}")
            return 1
        for name in sorted(path.name for path in directory.iterdir() if path.is_file()):
            print(f"{'present':8} {name}")
        return 0
    errors = validate(sprint_id)
    if errors:
        print(f"Sprint {sprint_id} has validation errors:")
        for error in errors:
            print(f"- {error}")
        return 1
    label = "Finalization gate passed" if action == "finalize" else "Validation passed"
    print(f"{label} for {sprint_id}. This validates local artifacts only; it does not publish knowledge, merge PRs or deploy.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
