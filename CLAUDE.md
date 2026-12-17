# Model Policy (v5.1)

- **Sonnet:** normal-risk builder. **Opus:** high-risk builder.
- **Haiku:** read-only search only; never implement, grade or verify.
- **Normal VERIFY:** fresh Claude Code grader session (Sonnet/Opus).
- **High VERIFY:** Codex/second-model review plus human `approve verify`.
- Follow `AGENTS.md`; load `docs/FEATURE_MAP.md` only at VERIFY.
- On-demand procedures: `.claude/skills/verify/SKILL.md` and `.claude/skills/learn-correction/SKILL.md`.
