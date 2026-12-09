# AI Engineering Workflow (v5)

Version: 5.0.0 — Token-lean edition.

## Lifecycle

**Normal:** `IDLE → ANALYSIS → PLAN → EXECUTE → VERIFY → FINAL`
Human gates: **plan**, **verify**. `advance` auto-closes the rest.

**High-risk:** `IDLE → ANALYSIS → DESIGN → PLAN → EXECUTE → VERIFY → LEARN → FINAL`
Human gates: analysis, design, plan, execute, verify. Use for money, auth, migrations, external integrations.

## Rules

1. Evidence before decisions. Never invent repository facts.
2. One commit per subtask. Include the SSOT update in the same commit as the code — no separate doc commits.
3. Execution log: one line per subtask — paths changed, test command, result. High-risk adds mutation check.
4. Learning section: fill only when something surprising or reusable was discovered. Otherwise write "Nothing novel."
5. `complete-subtask` refuses until HEAD moves.
6. Commit format: `type(scope): description` (imperative, ≤72 chars, no period).
7. Fix root causes. No excuse comments (`hack`, `TODO`, `FIXME`) or TS `any`; `complete-subtask` rejects them, and also runs the configured lint checks.
8. At verify, record observed runtime behaviour (API response, browser console/network), not code reading alone. `approve verify` runs the full configured checks.

## Commands

```
python scripts/ai-feature.py start <ID> --tier normal|high
python scripts/ai-feature.py status
python scripts/ai-feature.py approve <phase>
python scripts/ai-feature.py advance
python scripts/ai-feature.py next-subtask <SUB-KEY>
python scripts/ai-feature.py complete-subtask <SUB-KEY>
python scripts/ai-feature.py finalize
python scripts/ai-feature.py reset
```

## Repo layout

```
.ai-workflow.yaml        # config
AGENTS.md                # this file
scripts/ai-feature.py    # state + gates
docs/features/           # SSOTs (one per ticket)
docs/architecture/       # codebase intelligence
docs/design/             # EDDs, ADRs
docs/kb/                 # knowledge base
```
