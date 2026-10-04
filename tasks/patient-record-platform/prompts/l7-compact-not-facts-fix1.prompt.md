Same worktree, uncommitted changes from l7-compact-not-facts. One review change; nothing else.

Review finding: you changed enriched medication items (those with delivered originals) from the pre-#621 form to a new `original_refs` form, so that the model must assemble medication facts itself.

The pre-#621 form passed 6/6 real L7 runs (most first drafts accepted):
- `linked()` returned `fact_id=identity`, `dimension`, `record_refs=[{source_ref, subrange}]` and `originals`.

The new form has never been validated with the real model, and it widens the change. The only real defect was that `compact_medication()` gave compact rows a fake `fact_id` / `dimension` / `record_refs=[]`.

Do this:
1. Restore `linked()` for medications to the pre-#621 behaviour: the same dict as the other kinds (`fact_id` / `dimension` / `record_refs` / `originals`). Keep `compact_medication()` without any fact-like keys (your fix there is right).
2. Keep your incremental trimming in `select_materials`, adapted to the restored form. When one entry loses its originals:
   - remove that item's `fact_id`, `dimension` and `record_refs`;
   - `prune_originals`;
   - record the gap.

   Last entry first, and only after the non-medication blocks are exhausted, exactly as you ordered it. Drop the `original_refs` addition to `prune_originals` if it is no longer needed.
3. Restore the medication `model_note` to the pre-#621 text, plus one sentence: "没有 record_refs 的用药条目只是台账导航：该条无原文，只能记台账，不能作为事实引用。" Keep the not_applicable wording that #621 added to the block description.
4. Update your new tests and `test_patient_record_ledger_coverage.py` to the restored form.

Your finding that the sample-4 discharge entries are non-drug discharge instructions (an upstream mislabel) is fine; leave the rule as is, and state the evidence in the report.

Run `-p 'test_patient_record*.py'` and the FULL suite against origin/main (from backend/, `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_l7ledger_test`). No `.env`, no real models, no commit. Reply in Chinese, short.
