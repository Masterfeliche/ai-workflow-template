---
name: verify
description: Independently verify a completed feature using its user-facing feature map and concrete runtime evidence.
---

# Verification workflow

Run only when the active ticket is in VERIFY. Do not load the Feature Map during ordinary analysis or implementation.

1. Read the active ticket SSOT, current diff, acceptance criteria and `.ai-workflow-state.json`.
2. Read `docs/FEATURE_MAP.md` now. Identify every affected feature row and expected user outcome. List them in the SSOT's **Feature Map Flows Covered** field by their exact Feature column name, one per line; the gate rejects names that are not rows.
3. Run `python scripts/ai-feature.py verify`. This runs configured verification and user-flow commands and writes their output under `artifacts/verification/<TICKET>/`.
4. Exercise the changed feature as a real user. Use the browser for UI work; click every affected button/link, submit relevant forms, test empty/error/success states and inspect console/network failures. For CLI/API-only work, execute the actual documented user command or request.
5. Save screenshots/video, or `verify-session.md` naming every covered flow, exact actions, expected/actual results, commands and limitations. Never use a screenshot of source code as UI proof.
6. Inspect generated E2E output. A green unit suite alone is insufficient. Ensure the artifact describes the current commit and user flow.
7. Stop building. A different session grades the diff, feature-map outcomes, test output and evidence:
   - Normal: open a fresh Claude Code session using Sonnet/Opus.
   - High: use Codex/another OpenAI coding model; human approval remains mandatory.
   - Haiku is never a grader.
8. Write the grader report to `artifacts/verification/<TICKET>/review.md`. Its first line must be exactly `Verdict: PASS` or `Verdict: CHANGES_REQUESTED`. Include findings, tested flows, evidence paths, uncovered risks and reviewed revision.
9. From the fresh grader session (the SessionStart hook must be active; the builder's session is rejected), generate a reviewer nonce and run:
   `python scripts/ai-feature.py record-review <nonce> <sonnet|opus|codex> <pass|changes_requested> artifacts/verification/<TICKET>/review.md`
10. Commit `artifacts/verification/<TICKET>/` (including `verification-record.json`) after `approve verify`; the PR's `verification-audit` job re-checks it. A changed diff invalidates the review. Fix findings, rerun `/verify`, and obtain a new independent review. Normal work auto-advances only after all gates pass; high-risk work still requires human `approve verify`.

For browser projects, configure Playwright's `outputDir` from `process.env.AI_WORKFLOW_EVIDENCE_DIR` (for example, `${process.env.AI_WORKFLOW_EVIDENCE_DIR}/playwright`) and retain screenshots/video or traces there. Normal-tier reviews are bound to the grader's Claude session ID and transcript, which is self-reported: it catches accidental self-review, not deliberate forgery. The Codex nonce is a CLI attestation. Keep the builder and grader in genuinely separate sessions.
