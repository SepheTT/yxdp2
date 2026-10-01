Continue in the worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1`, branch `feat/phase3-medication-prototype`. The previous round's uncommitted output is the starting point. Read `tasks/patient-record-platform/prompts/phase3-medication-prototype.report.md` and `evaluation/medication/RESULTS.md` first.

# Claude's review conclusions

- I checked the sample 4 gold standard for p59–61 against the original page images row by row. It is correct: p59 has 2 drugs, p60 has 0 (all lab tests and examinations), p61 has 7 drugs, for 9 in total. The other 50 rows are non-drug.
- The two missed drugs are the two `葡萄糖氯化钠钾注射液 200 ml iv drip` rows. The vocabulary only contains `葡萄糖氯化钠注射液`. After the longest-prefix match, a "钾" is left unexplained, so the rows went to undetermined. Not dropping the leftover text was the right call.
- The p61 row `拟定于[...][全身麻醉]下行[颈淋巴结切除术]` is a surgery arrangement and should be non-drug.

# User decision (2026-10-01, option A): recognise drugs from how the order is written

1. Add a deterministic rule. When the parsed name part of an order row ends in a **dosage-form word** (e.g. 注射液 / 注射剂 / 注射用… / 片 / 胶囊 / 颗粒 / 口服液 / 口服溶液 / 混悬液 / 乳膏 / 软膏 / 气雾剂 / 栓 / 滴眼液 / 溶液 — build a reviewable list based on the existing vocabulary and real records) **and** the same row has a parseable **dose plus unit** and a **route of administration**, classify the row as a drug even when the vocabulary does not hit.
   - Mark it `catalog_unmatched` (or an equivalent issue), keep the classification basis `order_grammar`, and keep `canonical_name/drug_code` as null.
   - Never treat a partially matched vocabulary name as the canonical name.
2. Rows that do not satisfy all three conditions keep their current behaviour: undetermined. Do not relax to "it contains 注射液" or "it contains a drug-like character".
3. Add a reviewable non-drug rule for surgery/operation arrangements such as `拟定于…下行…术` / `拟行…术`. When it conflicts with a drug signal, the row goes to undetermined.
4. Add unit tests:
   - a drug not in the vocabulary is recognised by grammar;
   - a dosage-form word without a dose or route stays undetermined;
   - a non-drug row that happens to contain dosage-form-like characters is not misclassified;
   - a surgery arrangement is non-drug;
   - `catalog_unmatched` is preserved.
5. Re-score with the frozen gold standard (do not change it): sample 4 p59–61. Re-run the old-version p62–67 regression too, and report row by row every row whose classification changed and why.
   - Classification precision must stay ≥98%. If this rule introduces a false drug, report it as it is; do not tune the rule against the gold standard.
   - If the old version gains new grammar-recognised drugs that are not in the vocabulary, list them separately for Claude to check against the original pages.

# Discipline

Same as last round: database is read-only; no models; data goes outside the repo; do not commit; do not touch other worktrees.

# Final reply (in Chinese)

The before/after metrics table, the list of classification changes, the newly grammar-recognised drugs in the old version, the files changed, and test results.
