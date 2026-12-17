---
name: verify
description: Run verification-first checks for a feature, including user journeys, automated tests, evidence capture and independent grading. Use only during VERIFY.
---

# VERIFY — prove the feature works

1. Confirm the active ticket is in VERIFY; inspect risk tier, acceptance criteria and changed files.
2. Load `docs/FEATURE_MAP.md` now. Do not load it during ANALYSIS, PLAN or EXECUTE. Select affected FM-NNN journeys; add missing journeys before verification.
3. Commit all implementation and ticket SSOT changes first. Do not include generated verification evidence/manifests in the source diff. The grading gate requires a clean tracked worktree. Then run `python scripts/ai-feature.py verify`; it executes configured checks and E2E commands, recording exact revision and logs under `artifacts/verification/<TICKET>/checks/`. Stop on failure.
4. Exercise flows as a real user. For browser apps use Playwright; verify navigation, buttons, links, forms, state changes and failure paths. Capture screenshots and Playwright report/trace/video. For API/CLI products capture requests, responses and user-level E2E output.
5. Normal: start a NEW Claude Code session and run `python scripts/ai-feature.py session register reviewer`. SessionStart source must be startup. Reviewer inspects ticket-base..HEAD, acceptance criteria, Feature Map and evidence, but does not implement fixes.
6. High: obtain review from a different model provider (e.g. Codex) and register the external reviewer. Haiku is prohibited.
7. Reviewer runs `python scripts/ai-feature.py review-info` and writes `artifacts/reviews/<TICKET>/review.md` containing verdict, the full HEAD SHA and diff SHA-256 it prints, and the reviewer session ID. Builder must not write the verdict.
8. Create the gitignored `docs/features/<TICKET>/verification.json` from the template, including command-log/evidence paths and hashes, affected FM IDs, reviewed HEAD and reviewer identity. Do not change tracked source or SSOT files after independent review; any code change requires rerunning VERIFY and review.
9. Run `python scripts/ai-feature.py advance`. If VERIFY is a human gate (the default for both tiers), it stops there and a human runs `python scripts/ai-feature.py approve verify`; otherwise Normal advances once evidence passes.
10. Report passed checks, evidence, review findings and limitations. Never invent outcomes/screenshots.
