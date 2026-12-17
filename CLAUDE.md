# Project Configuration

## Model Policy

- **Sonnet:** default builder and normal-risk work.
- **Opus:** builder for high-risk work (money, auth, migrations, deletion, publishing, external effects).
- **Haiku:** read-only search/exploration only. Never implement, grade, approve or perform final verification.
- **Normal grader:** fresh Claude session (Sonnet or Opus), different from the builder session.
- **High-risk grader:** cross-model review (Codex/another OpenAI coding model), followed by mandatory human `approve verify`.

## Workflow

Follow AI Engineering Workflow v5.1 in `AGENTS.md`.
Normal human gate: `plan` only; VERIFY auto-advances only after checks, user-level proof and independent grading.
High-risk gates remain mandatory: analysis, design, plan, execute and verify.
Load `docs/FEATURE_MAP.md` only when the ticket reaches VERIFY; use the on-demand `/verify` skill.
Never let the builder session grade its own work. See `.claude/skills/verify/SKILL.md`.
