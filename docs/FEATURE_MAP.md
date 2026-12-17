# Feature Map

Project: AI Engineering Workflow v5.1
Purpose: user-facing inventory for independent verification.
Read this file only when a ticket enters VERIFY. Keep rows focused on observable user outcomes.

## User-facing Features

| Feature | Entry point | User action | Expected outcome | Verification |
|---|---|---|---|---|
| Start a feature | `python scripts/ai-feature.py start <ID> --tier normal` | Create or resume a ticket | SSOT and per-feature state exist; phase is ANALYSIS | CLI flow test |
| Inspect workflow | `python scripts/ai-feature.py status` | Request current status | Active ticket, phase, risk and progress are printed | CLI flow test |
| Advance phases | `python scripts/ai-feature.py advance` | Request next eligible phase | State advances only when phase evidence and gates pass | Workflow tests |
| Complete a subtask | `next-subtask` then `complete-subtask` | Commit implementation and finish subtask | New commit, hygiene and configured checks are enforced | Workflow tests |
| Verify a feature | `python scripts/ai-feature.py verify` | Run verification and inspect feature flows | Logs and user-level proof are saved; independent review is required | CLI flow / project E2E |
| Learn from correction | `record-correction`, then LEARN commands | Record a human correction | Fresh-session regression test proves red then green | Learning-gate tests |

## Verification Rules

- Test every listed user action and its expected outcome, not only internal functions.
- For browser applications, add real Playwright flows and save screenshots/video under the ticket evidence directory.
- For CLI/API-only work, save repeatable command output or a concise `verify-session.md`.
- Add new user-visible features here when their behavior or entry points change.
- Tickets list covered flows by the Feature column name, and the proof (`verify-session.md` or the review report) must mention each one.
