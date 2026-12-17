# AI Engineering Workflow v5.1

## Lifecycle
Normal: `ANALYSIS → PLAN → EXECUTE → VERIFY → LEARN → FINAL` (human gates: PLAN, VERIFY; VERIFY is optional via `human_gates_normal`).
High: `ANALYSIS → DESIGN → PLAN → EXECUTE → VERIFY → LEARN → FINAL` (human gates: ANALYSIS, DESIGN, PLAN, EXECUTE, VERIFY).

## Rules
1. Evidence before decisions; never invent repository facts or test results.
2. Keep ANALYSIS → DESIGN (high only) → PLAN → EXECUTE strict; atomic subtasks, one commit per subtask.
3. Include ticket SSOT updates in code commits. Log paths, commands, actual results and commit SHA.
4. Keep `block_excuse_comments: true`; fix root causes, never add excuse comments or TypeScript `any`.
5. Register the builder before coding: `python scripts/ai-feature.py session register builder`.
6. At VERIFY, use `/verify`. It loads `docs/FEATURE_MAP.md` only then, runs configured checks/E2E and gathers user evidence.
7. VERIFY requires a separate reviewer session, current HEAD/diff fingerprint and real artifacts. Never grade your own work; Haiku is never a grader.
8. High-risk VERIFY requires a different model provider and human `approve verify`.
9. Record human corrections before fixing: `python scripts/ai-feature.py correction add "summary"`.
10. At LEARN, `/learn` skips when no corrections exist; otherwise a fresh session adds a regression test and RED/GREEN evidence.
11. Missing commands, stale evidence, failed checks or absent artifacts block gates.

## Commands
```
python scripts/ai-feature.py start <ID> --tier normal|high
python scripts/ai-feature.py status
python scripts/ai-feature.py session register builder|reviewer|learner
python scripts/ai-feature.py correction add "summary"
python scripts/ai-feature.py approve <phase>
python scripts/ai-feature.py advance
python scripts/ai-feature.py next-subtask <SUB-KEY>
python scripts/ai-feature.py complete-subtask <SUB-KEY>
python scripts/ai-feature.py verify
python scripts/ai-feature.py review-info
python scripts/ai-feature.py finalize
python scripts/ai-feature.py reset
```

## Layout
`.ai-workflow.yaml` · `AGENTS.md` · `CLAUDE.md` · `scripts/ai-feature.py`
`scripts/verification_gates.py` · `docs/features/` · `docs/FEATURE_MAP.md`
`.claude/skills/verify/` · `.claude/skills/learn/` · `artifacts/verification/`
