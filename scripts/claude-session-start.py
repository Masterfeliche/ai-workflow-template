#!/usr/bin/env python3
"""Capture Claude Code SessionStart identity for AI Workflow v5.1."""
import json, os, shlex, sys
from pathlib import Path

def main():
    try:
        event=json.load(sys.stdin)
    except (json.JSONDecodeError,OSError) as exc:
        print(f"SessionStart capture failed: {exc}",file=sys.stderr)
        return 2
    sid=str(event.get("session_id") or "").strip()
    source=str(event.get("source") or "").strip()
    model=str(event.get("model") or "").strip()
    if not sid or not source:
        print("SessionStart must provide session_id and source; role registration blocked.",file=sys.stderr)
        return 2
    # Claude Code may omit `model` (e.g. after /clear or session recovery).
    model=model or "unknown"
    env_file=os.environ.get("CLAUDE_ENV_FILE")
    if env_file:
        with Path(env_file).open("a",encoding="utf-8") as handle:
            handle.write(f"export CLAUDE_CODE_SESSION_ID={shlex.quote(sid)}\n")
            handle.write(f"export CLAUDE_CODE_SESSION_SOURCE={shlex.quote(source)}\n")
            handle.write(f"export CLAUDE_CODE_MODEL_ID={shlex.quote(model)}\n")
            transcript=str(event.get("transcript_path") or "")
            handle.write(f"export CLAUDE_CODE_TRANSCRIPT_PATH={shlex.quote(transcript)}\n")
    context=f"AI Workflow v5.1 session_id={sid}; source={source}; model={model}. Register your workflow role before acting."
    print(json.dumps({"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":context}}))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
