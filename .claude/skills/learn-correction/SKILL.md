---
name: learn-correction
description: Turn a human correction into a deterministic user-level regression test with captured red/green evidence.
---

# Correction-to-regression workflow

Trigger this whenever a human corrects the agent's implementation or behavior. Do not merely append another prompt rule.

1. Before applying the correction, record it:
   `python scripts/ai-feature.py record-correction "brief, specific correction"`
2. After VERIFY, enter LEARN. Start a genuinely fresh Claude session (the CLI rejects a session that ran builder commands). It must author the test without copying the builder's implementation or relying on its reasoning.
3. The fresh author writes a deterministic E2E/user-flow regression test that asserts the user's expected outcome, then registers it:
   `python scripts/ai-feature.py record-learning-test <fresh-nonce> <sonnet|opus> path/to/regression_test`
4. Reproduce the old bug deliberately in a safe local/test environment. Run only that regression test:
   `python scripts/ai-feature.py run-learning-check red -- "your-test-command path/to/regression_test"`
   The command must fail. A failed setup or missing dependency is not valid red evidence.
5. Restore the corrected implementation and rerun the same test:
   `python scripts/ai-feature.py run-learning-check green -- "your-test-command path/to/regression_test"`
   It must pass. Red and green must represent different working-tree fingerprints.
6. Fill the Learning section with the correction, test path, red log and green log. Do not test against production or destructive external services.
7. Run `python scripts/ai-feature.py approve learn` or `advance`. LEARN blocks unless the fresh-authored test exists and both captured runs prove fail → pass.

If no human correction was recorded, Normal-tier LEARN is explicitly skipped and logged as such.
