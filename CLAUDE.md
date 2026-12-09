# Project Configuration

## Model Policy

Use **Sonnet** as the default model for all sessions and subagents.
Escalate to **Opus** only for high-risk tier tickets (money, auth, migrations, external integrations).
Use **Haiku** for read-only subagents (file search, test running, exploration).

## Workflow

This project uses the AI Engineering Workflow v5 (see AGENTS.md).
Human gates: **plan** and **verify** for normal tier. Do not auto-approve gates.

## Commits

- Format: `type(scope): description` (imperative, lowercase, no period, max 72 chars)
- One commit per subtask, include the SSOT update in the same commit as code
