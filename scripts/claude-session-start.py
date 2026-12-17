#!/usr/bin/env python3
"""SessionStart hook: expose the Claude Code session identity to workflow commands.

Claude Code passes session_id, source, transcript_path and (usually) model on stdin.
This hook appends them to $CLAUDE_ENV_FILE so `scripts/ai-feature.py` can tell the
builder session apart from a fresh grader or regression-test author.
"""
import json
import os
import shlex
import sys
from pathlib import Path


def main():
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError) as exc:
        print(f"SessionStart capture failed: {exc}", file=sys.stderr)
        return 2
    session_id = str(event.get("session_id") or "").strip()
    source = str(event.get("source") or "").strip()
    if not session_id or not source:
        print("SessionStart did not provide session_id and source; workflow identity not captured.", file=sys.stderr)
        return 2
    # Claude Code may omit `model`, for example after /clear or session recovery.
    model = str(event.get("model") or "").strip() or "unknown"
    transcript = str(event.get("transcript_path") or "").strip()
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if env_file:
        with Path(env_file).open("a", encoding="utf-8") as handle:
            handle.write(f"export CLAUDE_CODE_SESSION_ID={shlex.quote(session_id)}\n")
            handle.write(f"export CLAUDE_CODE_SESSION_SOURCE={shlex.quote(source)}\n")
            handle.write(f"export CLAUDE_CODE_MODEL_ID={shlex.quote(model)}\n")
            handle.write(f"export CLAUDE_CODE_TRANSCRIPT_PATH={shlex.quote(transcript)}\n")
    context = f"AI Workflow session_id={session_id}; source={source}; model={model}."
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
