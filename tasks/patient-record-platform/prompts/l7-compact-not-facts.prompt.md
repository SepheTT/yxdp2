Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7compact` (branch `fix/l7-compact-not-facts`, from main ebe4ab1fd). Production fix authorised. Verify every claim first.

## Regression introduced by #621 (compact medication delivery), real L7 round 2026-10-04, skill 0.3.4

The previous round (main before #621) passed 6/6, with most first drafts accepted. After #621:
- sample 1: 0 issues in both runs;
- sample 5: 6 issues removed by salvage;
- first drafts are rejected on FACTS, not issues:
  - `facts[0..6]: PATIENT_RECORD_SOURCE_INVALID, record_evidence_missing, ref_not_delivered_to_model`;
  - 3–4 drafts in a row, until the run budget ran out.

The delivered record ranges are still there (s1: 25 ranges, all distinct; s5: 20). So the originals were not stripped.

Root cause, to confirm with evidence: `assembly.compact_medication()` gives every medication item `fact_id='m_<entry_id>'`, `dimension='medication'` and `record_refs=[]`. The item then looks exactly like a ready-made report fact. The model copies these items into `facts` and cites them, but they have no receipt-backed source, so the gate rejects them.

Before #621, medication items carried fields + `originals` with `source_ref` receipts, and the model built facts from those receipts.

## Fix

- Compact medication rows are navigation only. They must not look like facts:
  - no `fact_id`, no `record_refs`, no `dimension`;
  - keep `entry_id` and the plain fields.
- The model must still be able to build a medication fact from the receipts of that entry's originals, exactly as before #621.
- Keep the #621 guarantee: every ledger entry is listed, with entry_id and fields, even when originals are trimmed under budget.
- When an entry's original is trimmed, the model has nothing to cite. The prompt / medication block note must make that explicit ("该条无原文，只能记台账，不能作为事实引用"), and the gate behaviour for such entries must stay as it is.
- Check the select_materials change from #621. It strips ALL medication originals at once as the first trimming step. Make it trim incrementally (one entry's originals at a time, after non-medication blocks have been trimmed by the existing order). Otherwise one small overflow removes every citable medication source. Explain the order you choose.

## Second problem: the discharge rule (skill 0.3.4) never fired

Sample 4 has 4 `出院带药` entries without dose/frequency, but in 2 runs there were 0 discharge issues. Find out whether:
- the delivered medication items carry `order_type` / `source_role=discharge_medication` for those entries;
- they are classified as drugs and included in the ledger universe;
- the model saw the rule text. The rule is in SKILL.md; check what part of SKILL.md actually reaches the model prompt for this runtime.

Fix whatever is broken. Do not change the rule wording.

## Tests

- Unit tests: compact rows contain no fact-like keys; a medication fact built from an original receipt passes the gate; incremental trimming keeps the other entries' originals; the discharge entry carries its order_type to the model.
- Replay the sample-1 frozen materials if `tests/support/material_blocks_replay.py` supports it.
- Run from `backend/` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_l7ledger_test`:
  - `-p 'test_patient_record*.py'`;
  - then the FULL suite `-p 'test_*.py'`, comparing failures against origin/main. Missing local fixtures (FileNotFoundError on evidence/*.json) are pre-existing.

No `.env`, no real model calls, no commit. Write the report to `tasks/patient-record-platform/prompts/l7-compact-not-facts.report.md`; final reply in Chinese, short.
