---
name: learn
description: Convert human corrections into deterministic regression E2E tests with recorded RED and GREEN evidence. Use only during LEARN.
---

# LEARN — turn corrections into tests

1. Read the active ticket's `human_corrections` in workflow state.
2. If none exist, write `Nothing novel.` in the Learning section; Normal LEARN skips automatically.
3. If corrections exist, start a NEW Claude Code session and run `python scripts/ai-feature.py session register learner`.
4. For each correction, add a deterministic user-level regression test (prefer Playwright/E2E) asserting observable user behavior.
5. Reproduce the corrected defect deliberately while keeping the test unchanged. Capture a non-zero RED run/log. Restore the correct implementation; run the SAME test and capture zero GREEN.
6. Commit the regression test after its recorded pre-fix revision. Store test path, commands, exit codes, log paths/hashes and mutation note in `docs/features/<TICKET>/learning.json`.
7. Update ticket Learning with correction, root cause, regression journey and why the test prevents recurrence.
8. Run `python scripts/ai-feature.py advance` to pass LEARN.

Never fabricate RED/GREEN results. Manifests validate attestations/files; trusted CI/container isolation is needed to prove the mutation occurred.
