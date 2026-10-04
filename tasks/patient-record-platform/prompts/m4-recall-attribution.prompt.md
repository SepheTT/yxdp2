Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4attr` (branch `fix/m4-recall-attribution`, from main aecbacbef). This step is analysis only; do not change production code. Reply in Chinese.

The user asked why M4 layer-3 recall is low (real double run 2026-10-04, worse run: s1 92.3%, s4 79.3%, s5 76.6% on electronic, transcript-complete pages; see `tasks/patient-record-platform/evaluation/M4-STATUS.md`, last section). Specifically: is it document segmentation, recognition, or something else?

Data, outside the repo (keep all outputs there; commit nothing with patient text):
- `~/.yxdp2/m4-closeout-20261004/real-score/run-1|run-2/` (remaining-by-category.json, disagreements/);
- `real/run-*/s*.json|results.json|snapshot.json`;
- the evaluation gold under `evaluation/`.

## Task

For EVERY missed gold item (category `missed`) in the worse run of each sample, attribute exactly one primary cause, with evidence:

- **A. transcription**: the gold core value is not in the page transcription text (should be rare on complete pages);
- **B. segmentation / document type**: the unit holding the value was assigned to a document type or section where that dimension is not extracted, or the unit was split or merged wrongly;
- **C. unit classified as no_fact / needs_review / failed**: the work item outcome for that unit, with its reason code;
- **D. rule-based table parsing miss**: a table row exists, but the rule parser produced no fact or produced a fact under another dimension;
- **E. model omission**: a narrative unit was sent to the model, the model returned nothing for this item, or returned it merged into another item;
- **F. granularity / matching**: the system has the same information under different granularity or naming that the scorer could not pair (for example, one combined fact vs several gold facts). Say whether the protocol §4 would count it;
- **G. gold problem**: the gold item itself looks wrong or not countable;
- **H. other**: explain.

Deliverables, in `~/.yxdp2/m4-closeout-20261004/attribution/`:
- a per-item table (id, sample, page, dimension, cause, short evidence: unit_id, document_type, outcome code; no patient text beyond the field name);
- a summary in the repo at `tasks/patient-record-platform/evaluation/m4-recall-attribution-2026-10-04.md` with counts only: per sample × dimension × cause, plus the top 5 concrete root causes ranked by how many missed items they explain. For each root cause, name the code location responsible (file:line) and a fix direction, and estimate how many points of recall it would recover per sample;
- additionally, the s4 mislabel: discharge advice lines extracted as `medication_order` with `order_type=出院带药`. Find where it happens and include it in the root-cause list.

Do not modify production code and do not run real models. Committing is not needed; I will review.
