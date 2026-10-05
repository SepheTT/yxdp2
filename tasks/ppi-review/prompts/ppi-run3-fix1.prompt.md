Same worktree, uncommitted run-3 fix. A new user principle (2026-10-05) applies: **quality and completeness first, speed only "appropriately fast"; no hard character or second limits; format-size limits can only be soft, i.e. prompt guidance + host truncation with a marker, and must never fail an item.** Reply in Chinese.

Change:
1. Remove the per-verdict character limits (reason 30/120, recommendation 40/0) from the shared schema, the prompt and the host checks. Keep ONE generous runaway guard per text field (e.g. 2000 characters), applied by host truncation with a visible "（已截断）" marker. Never reject on it.
2. The prompt should ask for clear, non-repetitive reasons that state the evidence used. For 不合理 and 需人工, ask for enough detail for a pharmacist to verify the finding. Do not ask for brevity at the cost of content.
3. Keep `max_tokens` at the current registry maximum (8192). If the stored run-2/run-3 responses suggest outputs will exceed it after removing the limits, say so in the report with numbers. Do not re-introduce hard limits to compensate.
4. Keep everything else from this branch (host applicability, coverage, diagnostics) and every evidence rule.

Re-run the offline replays (run 2 and run 3) and the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access) against origin/main. No `.env`, no real models, no commit. Write the detailed report to `tasks/ppi-review/prompts/ppi-run3-fix1.report.md`.
