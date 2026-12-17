# AI Engineering Workflow (v5.1)

Version: 5.1.0 — token-lean, verification-first.

## Lifecycle

**Normal:** IDLE → ANALYSIS → DESIGN → PLAN → EXECUTE → VERIFY → LEARN → FINAL.
Human gates: **plan** and **verify** (verify can be dropped in .ai-workflow.yaml). VERIFY needs proof + a fresh grader; LEARN skips if no human correction.
**High:** same phases. Human gates: analysis, design, plan, execute, verify. VERIFY needs proof + cross-model grade.

## Rules

1. Evidence before decisions; never invent repository facts or test results.
2. Keep ANALYSIS → DESIGN → PLAN → EXECUTE strict; use atomic subtasks and one commit per subtask.
3. Update the feature SSOT in the code commit; log paths, commands, results and commit SHA.
4. At VERIFY, load docs/FEATURE_MAP.md only then; run /verify, exercise user flows, save proof under artifacts/verification/<ID>/.
5. Builder never grades its own work. Normal: fresh Claude session. High: Codex/second model + human approval. Haiku is read-only, never grader.
6. Done means proven: unit checks plus user-level evidence (screenshots, flow output or verify-session.md).
7. Preserve diff hygiene: fix root causes; no excuse comments or TypeScript any.
8. On every human correction, record it; fresh-session LEARN must prove its regression test red then green.

## Commands

```
python scripts/ai-feature.py start <ID> --tier normal|high
python scripts/ai-feature.py status|advance|verify|finalize
python scripts/ai-feature.py ci-audit [--base origin/main]   # what the PR check runs
python scripts/ai-feature.py approve <phase>
python scripts/ai-feature.py record-review <nonce> <model> <pass|changes_requested> <report>
python scripts/ai-feature.py record-correction "<correction>"
python scripts/ai-feature.py record-learning-test <nonce> <model> <test-path>
python scripts/ai-feature.py run-learning-check <red|green> -- <test-command>
python scripts/ai-feature.py next-subtask|complete-subtask <SUB-KEY>
```

On-demand procedures: .claude/skills/verify/SKILL.md and .claude/skills/learn-correction/SKILL.md.
