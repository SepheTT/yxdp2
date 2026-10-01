Continue in the worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1` (branch `feat/phase3-medication-prototype`). The previous round's uncommitted output is in `prompts/phase3-medication-tool.report.md` and `~/.yxdp2/prp-phase3-gold/tool-acceptance-report.json`.

# Claude's review conclusions

- I checked the gold standard for sample 1, order sheets p28 and p29, against the original images. It is correct. The missed drugs are real drugs.
- The root causes of misses and field errors on order sheets are concentrated in generic order-writing rules. None of them is a gold-standard problem:
  1. **The route-of-administration vocabulary is too narrow.** 外用, 喷口腔, 瘤体内注射, 管路冲洗, 穴位注射 and 涂患处 are not recognised. As a result the order-grammar rule cannot fire, and the route field is empty.
  2. **The dosage-form list is incomplete.** For example 散/散剂 (肠胃散 2 g 外用 qd).
  3. **Bracketed notes after a drug name interfere with catalogue matching.** Examples: （省集采）（集采）（国采）（安束喜）（冲洗用）（科伦）. Match after stripping them, keep `name_raw` unchanged, and record the stripped notes.
  4. **Relative timing is not used as frequency.** Examples: 术中, 术前, 术前30min.
  5. **Order-sheet drug rows have no structural default.** They should default to `assertion=recorded_order` and `encounter_scope=current`, because that is what an order sheet means. Explain the basis.

# User decisions (2026-10-01, option A)

- **The slice-1 acceptance gate covers only the order and discharge-medication sources.** Thresholds: drug recall ≥95%, field accuracy ≥98%, classification precision ≥98%, source locatable 100%. Hard gates: silent dropping = 0, key-field error without a warning = 0, cross-group contamination = 0.
- The **anaesthesia and narrative sources** are still produced, but in the contract and the coverage/limitations section they must be uniformly marked `reference_only` with a Chinese note "仅供参考，可能不全", so that downstream skills can see this. Their scores are still reported but do not gate acceptance. Improving them later (for example local 27B re-extraction) is out of scope for this round.

# What to do this round

1. Implement points 1–5 of the conclusions as **generic, reviewable** vocabularies and rules. Base them on common Chinese order-writing conventions and the vocabulary resources. **Rule changes may only use sample 1's failures plus generic medical knowledge.** Sample 5 was supposed to be the holdout; this round you **must not tune against its failure list**. Score it only at the end, and note in the results that "样例 5 已被看过一次，非严格保留".
2. **Itemise the hard-gate items.** List the rows behind "silent dropping" and "key-field error without a warning" for samples 1, 4 and 5 (page/row/source/reason), then fix them where they fall within the order and discharge scope. The ones in the anaesthesia and narrative scope are marked `reference_only`, but **silent dropping must still be 0**. Silent dropping means the input exists and the output has no decision at all. That is a correctness bug and is not exempt because of `reference_only`.
3. Add `reference_only` marking and the note to the contract and the service.
4. Re-score: by sample × source, with numerators and denominators; mark separately which sources gate acceptance. Sample 4 order sheets must still be 9/9. The old version's row-by-row report must show no unexplained changes. List every newly recognised drug and every newly changed field for Claude to check against the original pages.
5. Unit tests: route words, dosage forms, bracketed notes, relative timing, order-sheet defaults, `reference_only`, silent dropping = 0.

# Discipline

Same as before: database read-only; no model calls; data outside the repo; do not commit; do not touch other worktrees; do not change the frozen gold standard (if you think a gold item is wrong, list it for Claude to adjudicate — do not change it yourself). If the same metric fails to improve after three consecutive changes, stop and diagnose.

# Final reply (in Chinese)

A before/after metrics table (gating sources shown separately), the itemised hard-gate list and how each was handled, the list of new changes waiting for Claude's review, the files and tests, and anything not done.
