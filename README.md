# AI Engineering Workflow v5.1

Verification-first, risk-aware AI-assisted engineering. The v5 token-lean state machine and zero-dependency Python foundation remain central.

## Lifecycles
Normal (reversible changes): `ANALYSIS → PLAN → EXECUTE → VERIFY → LEARN → FINAL`. Human approvals: PLAN and VERIFY by default. Set `human_gates_normal: [plan]` to let VERIFY advance on its own once the independent review and evidence pass.

High (money, auth, migrations, deleting data, mass emails, publishing and consequential external actions): `ANALYSIS → DESIGN → PLAN → EXECUTE → VERIFY → LEARN → FINAL`. Human approvals: ANALYSIS, DESIGN, PLAN, EXECUTE and VERIFY.

## Quick start

**New project:** click **Use this template** on GitHub, clone the new repo, then run `bash scripts/setup.sh`.

**Existing project:** copy `AGENTS.md`, `CLAUDE.md`, `.ai-workflow.yaml`, `.claude/`, `scripts/`, `docs/FEATURE_MAP.md`, `docs/features/template/` and `tests/` into it, then follow the setup steps below.

**Upgrading from v5.0:** v5.0 configs (`version: "5.0.0"`) keep working unchanged. Change the version to `5.1.0` only after adding the `checks`, `verification` and `learning.manifest` settings.

## Setup
1. Run `bash scripts/setup.sh`.
2. Merge `.claude/settings.json` with existing Claude project settings; review/approve the SessionStart hook.
3. Replace the sample commands in `.ai-workflow.yaml` with your project's commands; the shipped ones run this template's own tests. Optionally restrict models with `verification.normal_builder_models`, `high_builder_models` and `normal_reviewer_models` (empty means any model; Haiku never grades). Browser projects use `scripts/run_e2e.py` to select Playwright automatically when a `playwright.config.*` file exists; otherwise the template runs its CLI user-flow smoke suite.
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
python scripts/ai-feature.py review-info   # HEAD and diff SHA-256 for the review
# Create verification.json from real evidence, then:
python scripts/ai-feature.py approve verify   # or `advance` if VERIFY is not a human gate
python scripts/ai-feature.py advance
python scripts/ai-feature.py finalize
```

Record corrections before fixing:
`python scripts/ai-feature.py correction add "Invoice remains paid after duplicate callback"`

## Trust boundary
Gates verify artifact existence, SHA-256, Feature Map IDs, command logs, full Git HEAD, ticket diff and reviewer records.

Session identity is **self-reported**. The SessionStart hook exports the session ID, source, model and transcript path, and registration checks that the transcript exists under `~/.claude/projects` and belongs to that session ID. That stops accidental or casual self-review (an agent reusing its own session, or inventing an ID), but an agent that deliberately forges environment variables and a transcript file can still pose as a reviewer. Treat the reviewer record as evidence to inspect, not proof.

External cross-provider identity, reviewer behavior and deliberate RED/GREEN mutation remain attestations. Hashes prove artifact integrity, not screenshot truth or actual mutation. Stronger guarantees require isolated trusted CI jobs.

## Token discipline
Detailed steps live in on-demand skills. `docs/FEATURE_MAP.md` is read only during VERIFY. Measure actual token use rather than assuming the old ~573-token figure is unchanged.

## Requirements
- Python 3.8+ and Git; no external Python dependencies (stdlib only)
- Claude Code with project hooks enabled, for session identity

## License
MIT
