# AI Engineering Workflow v5.1

Verification-first, risk-aware AI-assisted engineering. The v5 token-lean state machine and zero-dependency Python foundation remain central.

## Lifecycles
Normal (reversible changes): `ANALYSIS → PLAN → EXECUTE → VERIFY → LEARN → FINAL`. Human approval: PLAN only.

High (money, auth, migrations, deleting data, mass emails, publishing and consequential external actions): `ANALYSIS → DESIGN → PLAN → EXECUTE → VERIFY → LEARN → FINAL`. Human approvals: ANALYSIS, DESIGN, PLAN, EXECUTE and VERIFY.

## Setup
1. Copy the template into the target project and run `bash scripts/setup.sh`.
2. Merge `.claude/settings.json` with existing Claude project settings; review/approve the SessionStart hook.
3. Replace sample commands in `.ai-workflow.yaml` with target-project commands. Browser projects use `scripts/run_e2e.py` to select Playwright automatically when a `playwright.config.*` file exists; otherwise the template runs its CLI user-flow smoke suite.
4. Populate `docs/FEATURE_MAP.md` with actual user journeys.
5. Run `python scripts/ai-feature.py validate-config` and `python -m unittest discover -s tests -v`.

## Usage
```bash
python scripts/ai-feature.py start TICKET-001 --tier normal
python scripts/ai-feature.py session register builder
python scripts/ai-feature.py approve plan
python scripts/ai-feature.py next-subtask SUB-1.1
python scripts/ai-feature.py complete-subtask SUB-1.1
python scripts/ai-feature.py verify
# Fresh Claude session:
python scripts/ai-feature.py session register reviewer
# Create verification.json from real evidence, then:
python scripts/ai-feature.py advance
```

Record corrections before fixing:
`python scripts/ai-feature.py correction add "Invoice remains paid after duplicate callback"`

## Trust boundary
The SessionStart hook captures Claude's session ID, source and model, rather than accepting model-authored IDs. Gates verify artifact existence, SHA-256, Feature Map IDs, command logs, full Git HEAD, ticket diff and reviewer records.

External cross-provider identity, reviewer behavior and deliberate RED/GREEN mutation remain attestations. Hashes prove artifact integrity, not screenshot truth or actual mutation. Stronger guarantees require isolated trusted CI jobs.

## Token discipline
Detailed steps live in on-demand skills. `docs/FEATURE_MAP.md` is read only during VERIFY. Measure actual token use rather than assuming the old ~573-token figure is unchanged.
