Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppicite` (branch `fix/ppi-citation-linkage`, from main). Production fix authorised. Reply in Chinese.

## Evidence: first real 60-prescription PPI run (run `3dc05bb0-0777-49f6-801f-ed943224d312`; cancelled by Claude after 4–5 items)

Local DB, read-only: `postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review`, `SET default_transaction_read_only=on`. The data contains real patient content: keep everything outside the repo, and never print it in reports.

- Every finished prescription came back as **需人工**; nearly every check was `assessability=missing` with 0 basis items.
- gap_reasons across checks: `依据未核实` ×46, `basis_not_delivered_this_item` ×23, `same_prescription_drug_facts_not_bound` ×7, others ×1–2.
- Example: for an esophagitis diagnosis the model wrote "依据未核实；食管炎为PPI适应证，符合指南胃食管反流病治疗范畴" and gave basis=[].
- Per item: about 13k prompt tokens, about 4.2k completion tokens, about 76 s.

So the clinical reasoning is there, but the guideline-citation link between knowledge retrieval → judge prompt → result contract is broken.

Find the root cause:
- What does `knowledge_retrieval` return for these items (re-run retrieval offline for the items' queries; no model needed)?
- How are passages rendered into `{{guidelines}}` (are `source_ref` ids and excerpts visible and in the exact form the contract expects)?
- How does `table_review_result` decide `basis_not_delivered_this_item`, including the scope and receipt registry per item?
- Is the retrieval query (diagnosis + drug names) good enough to fetch relevant passages from the 8 bound documents?
- Also explain `same_prescription_drug_facts_not_bound`.

Fix the real cause(s). Keep the rule that every 不合理 must cite a delivered passage; do not loosen the evidence check. If the model sometimes cites wrongly, consider a clear citation format in the prompt (e.g. numbered passages [G1], [G2] mapped by the host to receipts), as the patient-record report does.

Also make the full model response for each item persistable for diagnosis. Store it with the item result in the existing ledger row (the run's own storage), not in traces or logs. Trim it to a sane size.

Tests: replay at least one real item's retrieval and prompt rendering offline with **synthetic** text in the committed tests. Run the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access) and compare against origin/main.

No `.env`, no real model calls, no commit. Write the detailed report to `tasks/ppi-review/prompts/ppi-citation.report.md`.
