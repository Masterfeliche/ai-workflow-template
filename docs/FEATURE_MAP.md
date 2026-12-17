# User-Facing Feature Map

> VERIFY-only reference. Keep journeys observable and user-centred, not implementation-file-centred.
> Add/update a flow when a user-visible capability or acceptance path changes.

## FM-001 — Primary user journey
- **User:** [role/persona]
- **Entry point:** [page, command, endpoint or device]
- **Preconditions:** [account, permissions, required data/state]
- **Steps:** [actions in user order]
- **Expected outcome:** [observable success state]
- **Evidence:** [Playwright flow, E2E report, screenshot, API trace or runtime log]

## FM-002 — Failure and recovery journey
- **User:** [role/persona]
- **Entry point:** [page, command, endpoint or device]
- **Preconditions:** [state that triggers the edge case]
- **Steps:** [user actions, including invalid action]
- **Expected outcome:** [visible error, safe rejection or recovery]
- **Evidence:** [Playwright flow, E2E report, screenshot, API trace or runtime log]

## Maintenance
- Use stable FM-NNN identifiers and reference only affected flows in ticket manifests.
- Prefer user-observable outcomes over implementation details.
- Never mark a flow verified without a real, non-empty evidence artifact.
