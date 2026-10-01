Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1` (branch `feat/phase3-medication-prototype`). The previous round's output is still uncommitted; see `prompts/phase3-medication-tool-r2.report.md` and `evaluation/medication/RESULTS.md`.

# Claude's review conclusions

- I checked every newly recognised drug from the last round against the original pages. All are correct: sample 1 p28/p29 (7 drugs), old version p62 (复方碳酸钙泡腾颗粒, 维生素D滴剂, 槐杞黄颗粒, 泼尼松), and the route/frequency field changes as well.
- Remaining issue 1: **mixed full-width/half-width brackets.** For example 醒脑静注射液(集采）. Bracketed annotations that mix the two widths are not stripped, so this drug fell back to undetermined (a regression). The sample 1 classification miss of 20/21 also comes from a bracket-width mismatch between the gold standard and the output.
- Remaining issue 2: `神经节苷脂(申捷)` is neither in the vocabulary nor carries a dosage form. Under the rules it is undetermined. This is a vocabulary gap.

# User decision (2026-10-01, option A)

An item that is undetermined because of a vocabulary gap does not block slice 1, **as long as** it is explicitly listed in the gaps (`unresolved_items` + coverage/limitations, with a Chinese note such as "药名未收录于当前词表，待院内药品目录补充") and is not silently dropped. Drug recall is still reported as is. Write this rule into the acceptance protocol.

# What to do this round

1. **Generic text normalisation**: before stripping annotations and matching against the vocabulary, unify full-width/half-width brackets, along with other common full-width/half-width punctuation and spaces. Keep `name_raw` as the original text. This is a generic rule, not a fix aimed at any particular sample.
2. **Scoring protocol**: compare drug names after the same width normalisation. Document this in PROTOCOL.md, stating that it only removes glyph-width differences and does not merge different drugs.
3. **Vocabulary gap as non-blocking**: add a `catalog_gap` count to the contract and coverage. The score report shows the original recall alongside a separate verdict of "acceptance-gate pass/fail (catalog gaps excluded, but listed)". **Do not count catalog-gap items as hits.**
4. Re-score samples 1, 4 and 5 (gating sources: orders and discharge medication). List every change for Claude to check against the original pages. Re-run the old-version regression.
5. Unit tests: mixed brackets, width normalisation does not merge different drugs, a catalog gap is listed and not dropped, recall is reported honestly.

# Discipline

Same as before: database read-only; no models; data outside the repo; do not change the frozen gold standard; do not commit; do not touch other worktrees.

# Final reply (in Chinese)

A before/after metrics table with original recall and the gate verdict shown separately, the list of changes, tests, and anything not done.
