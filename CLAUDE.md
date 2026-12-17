# Claude Code Policy — AI Engineering Workflow v5.1

## Model policy
- Normal implementation/review: latest Sonnet; reviewer must be a fresh session.
- High-risk implementation: latest Opus.
- High-risk final review: a second model provider (e.g. OpenAI Codex), never the builder.
- Haiku: read-only search/exploration only; never final grading or verification.

## Session identity
The project SessionStart hook captures Claude's session ID, source and model into the shell environment. Register the current role:
`python scripts/ai-feature.py session register builder`
A fresh Normal reviewer runs:
`python scripts/ai-feature.py session register reviewer`
A fresh correction-learning session runs:
`python scripts/ai-feature.py session register learner`
High-risk external reviewer:
`python scripts/ai-feature.py session register reviewer <provider> <model> <external-session-id>`
External identity is an attestation; inspect its review artifact and diff.

## Workflow
Follow `AGENTS.md`. Use `/verify` only at VERIFY and `/learn` only at LEARN. The Feature Map is loaded only during VERIFY. Reviewer artifacts identify full HEAD, diff SHA-256 and reviewer session ID.

## Commits
Format: `type(scope): description` (imperative, lowercase, ≤72 characters, no trailing period).
One commit per atomic subtask; include the ticket SSOT update with code.
