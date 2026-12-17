# AI Engineering Workflow v5.1

A token-lean Claude Code workflow with a zero-dependency Python state machine and verification-first gates.

## Lifecycle

**Normal:** `IDLE → ANALYSIS → DESIGN → PLAN → EXECUTE → VERIFY → LEARN → FINAL`
Human gates: **plan** and **verify**. A team that trusts the automated proof can set `human_gates_normal: [plan]` to auto-close VERIFY. VERIFY requires automated checks, user-level proof and a fresh-session grader. LEARN auto-skips when no human correction was recorded.

**High risk:** same phases; mandatory human gates at **analysis, design, plan, execute and verify**. VERIFY additionally requires a cross-model grade (Codex/another OpenAI coding model). Use for money, auth, migrations, destructive data changes, mass communication, publishing and external side effects.

## Quick Start

```bash
bash scripts/setup.sh
python scripts/ai-feature.py validate-config
python scripts/ai-feature.py start TICKET-001 --tier normal
python scripts/ai-feature.py status
python scripts/ai-feature.py advance
```

Complete atomic subtasks with one commit each:

```bash
python scripts/ai-feature.py next-subtask SUB-1.1
# implement, test, update SSOT, commit
python scripts/ai-feature.py complete-subtask SUB-1.1
```

At VERIFY, run `/verify` (or `python scripts/ai-feature.py verify`). Review procedure: `.claude/skills/verify/SKILL.md`. A fresh grader writes `artifacts/verification/<TICKET>/review.md` and records it:

```bash
python scripts/ai-feature.py record-review <reviewer-nonce> sonnet pass artifacts/verification/TICKET-001/review.md
# High-risk: use codex. Then the human approves (unless verify was dropped from normal gates)
python scripts/ai-feature.py approve verify
```

When a human corrects the agent, record it immediately:

```bash
python scripts/ai-feature.py record-correction "Expected behavior differs when ..."
# At LEARN, fresh session writes and registers the regression test:
python scripts/ai-feature.py record-learning-test <author-nonce> sonnet tests/e2e/regression.spec.ts
python scripts/ai-feature.py run-learning-check red -- "npx playwright test tests/e2e/regression.spec.ts"
# restore the fix
python scripts/ai-feature.py run-learning-check green -- "npx playwright test tests/e2e/regression.spec.ts"
python scripts/ai-feature.py approve learn
```

See `.claude/skills/learn-correction/SKILL.md`. Do not reproduce failures against production or destructive external systems.

## Verification Configuration

`.ai-workflow.yaml` enables project checks and captures command output under `artifacts/verification/<TICKET>/`. The template repository uses Python unit/CLI-flow tests. For a browser application, configure:

```yaml
checks:
  enabled: true
  verify_commands: ["npm run lint", "npm run typecheck", "npm test"]
  user_flow_commands: ["npx playwright test --reporter=line"]
```

Set Playwright screenshots/video output to `$AI_WORKFLOW_EVIDENCE_DIR`. For CLI/API-only features, provide a real command transcript or `verify-session.md`.

## Reviewer Policy

- Normal: a genuinely fresh Claude Code session (Sonnet/Opus) grades the builder's diff and proof.
- High risk: Codex/another OpenAI coding model grades; human `approve verify` remains mandatory.
- Haiku: read-only search/exploration only; never final grading.
- Normal-tier graders and LEARN test authors must run in a Claude Code session that never ran `start`, `next-subtask` or `complete-subtask` for the ticket. The SessionStart hook in `.claude/settings.json` (`scripts/claude-session-start.py`) exports the session ID and transcript path; `record-review` and `record-learning-test` check that the transcript exists under `~/.claude/projects` and belongs to that session. Set `verification.require_claude_session: false` only if you cannot run the hook.
- Session identity is **self-reported**. It stops accidental or casual self-review (the builder grading its own work, or an invented session ID), but an agent that deliberately forges environment variables and a transcript file can still pose as a reviewer. Treat the review record as evidence to inspect, not proof. The nonce is kept for Codex reviewers, which have no Claude transcript.

## Token Discipline

Keep `AGENTS.md` and `docs/features/template/LEAN.md` lean. Detailed verification and correction workflows live in on-demand skills, and `docs/FEATURE_MAP.md` is loaded only at VERIFY. Enforcement belongs in `scripts/ai-feature.py`, not longer always-loaded prompts.

## Verification in CI

Local workflow state is gitignored and could be edited by hand, so VERIFY also writes `artifacts/verification/<TICKET>/verification-record.json`. Commit the evidence directory (logs, `verify-session.md`, screenshots, `review.md`, the record) with the PR. Reviews must be recorded on a clean tree, so the reviewed commit is exactly what was graded.

The `verification-audit` job in `.github/workflows/verify.yml` runs `python scripts/ai-feature.py ci-audit` on every PR. For each ticket the PR touches it checks:

- the proof files, Feature Map rows and covered flows (same rules as the local gate)
- the review report is unchanged, says `Verdict: PASS`, and came from an allowed model
- normal tier: the reviewer's Claude session is not one of the builder sessions
- the reviewed commit is in the branch history and no files outside the evidence directory and the ticket SSOT changed after it
- `approve verify` is recorded when verify is a human gate

It then re-runs `checks.verify_commands` and `checks.user_flow_commands` on GitHub. Add your project's setup steps (dependencies, browsers) to the job. Set `verification.ci_require_ticket: true` to fail PRs that change files without a ticket.

Forging still works if someone edits the committed record and report by hand, but those edits now show up in the PR diff and the checks re-run on GitHub, not only on the builder's machine.

## Upgrading from v5.0

The v5.1 evidence rules (Feature Map, proof files, reviewer record, check logs) apply only when `version: "5.1.0"`. A project still on `version: "5.0.0"` keeps v5 behaviour: optional checks from the repo root and SSOT-only VERIFY fields. Bump the version once the project has a Feature Map and `checks.user_flow_commands`.

## Requirements

Python 3.8+, Git and project-specific test tools. The workflow itself uses only the Python standard library.
