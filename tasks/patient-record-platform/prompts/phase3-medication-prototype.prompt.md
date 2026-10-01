You are a senior backend engineer. In the worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1` (branch `feat/phase3-medication-prototype`, based on f4bf04bbb), build the **medication-list offline prototype** for phase 3, slice 1. The user has confirmed the plan and authorised the new files in this step.

# Read first

1. `tasks/patient-record-platform/phase3-slice1-plan.md` (overall plan, confirmed)
2. `tasks/patient-record-platform/phase3-medication-list-plan.md` (detailed plan). Key sections: §2 data survey, §3 root causes, §5 output contract, §6 classification, §7 group splitting and field parsing, §8 gold standard and scoring, §11 "Now-1".
3. `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`, sections L and M

# Confirmed decisions (do not reopen)

- Build a deterministic view on top of the existing facts. Do not change the extraction and do not re-run models.
- Show every source, partitioned. Separate drugs / non-drugs / undetermined. Nothing may be silently dropped.
- Start with the existing `drug_names.txt` / `drug_aliases.txt`. Anything not recognised goes to undetermined; never default it to non-drug.
- Acceptance environment is the local main database `pharmacy_review`, read-only, with every connection set to `default_transaction_read_only=on`.

# Scope of this step (prototype only)

1. New pure-function module `backend/app/services/patient_record_medication_projection.py`. Input is a frozen snapshot of one version's `medication_order` facts (with sources) plus the transcribed rows of the order-sheet documents. It must handle:
   - classifying drugs / non-drugs / undetermined;
   - administration suffixes within a single cell;
   - a group state machine for `┓┛` and `┐┘┌└`, scanned in the document's physical row order and never guessed independently per work package;
   - one record per drug inside a group;
   - shared usage inherited only when it is explicit;
   - keeping both raw values and parsed values;
   - field-level sources;
   - per-row decisions (every non-empty row gets a decision);
   - `issues[]`.

   No database writes, no API, no schema changes, no changes to the original facts or the extraction.
2. Snapshot export script (new, under `scripts/dev/` or `tasks/patient-record-platform/evaluation/medication/`). It reads the snapshot read-only from the main database and writes it **outside the repo** to `~/.yxdp2/prp-phase3-gold/snapshots/`. Record the version/generation/parse_run/file hash.
3. **Gold standard (independent of the system's output)**: for sample 4 (main-database version `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2`, source file `docs/病历导出/山东省_济南市儿童医院_1238805_20260301.pdf`, SHA256 must equal `09438881…111b`), render PDF physical pages 59–61 to images and **read the original images** to label every non-empty order row: row number, drug/non-drug/undetermined, group, each drug member's raw name, dose, unit, route, frequency, start/stop time, long-term/temporary.
   - Do not consult the system facts or the OCR transcription while labelling. You may compare against them afterwards to find disagreements, but the gold standard is decided by the original image.
   - Unreadable items go in a separate list.
   - The gold standard and page images are stored outside the repo, under `~/.yxdp2/prp-phase3-gold/s4/`.
   - Write a labelling log for Claude's review: per row, raw text → decision → reason.
4. Scoring script `tasks/patient-record-platform/evaluation/medication/score_medication.py` (new), using the §8.4 scoring rules:
   - drug recall;
   - classification precision;
   - field accuracy, where a field the gold has but the tool left empty counts as wrong;
   - required-field coverage;
   - group cross-contamination and silent dropping as hard gates;
   - numerator and denominator reported per source.

   Small denominators are reported as raw counts and never rounded up to pass.
5. Regression: run the prototype on the main-database old version `f9a81953-1c07-4de8-bbce-78ae9feaecd8`, order sheets p62–67, and report row by row the handling of the 42 thick-line `┓┛` records and of tails such as `术前30min`. There is no gold standard for this; it is a diagnostic report, not a pass/fail claim.
6. Unit tests `backend/tests/unit/test_patient_record_medication_projection.py`: tests with synthetic rows cover the grammar (groups, suffixes, inheritance, conflicts, ambiguity). Tests that use real snapshots read the files outside the repo via `tests/support/patient_record_real_fixture.resolve_real_fixture` (follow the existing environment-variable convention) and are skipped when the files are missing.

# Target (sample 4, p59–61, order sheets only)

- drug recall ≥95%
- field accuracy ≥98%
- classification precision ≥98%
- group cross-contamination 0
- silent dropping 0

If you cannot reach these, report the real numbers and the categories of failure; do not loosen the rules to make it pass. If the same metric fails to improve after three consecutive changes, stop and go back to the original page to diagnose.

# Discipline

- Do not read or print `.env`/secrets. Database is read-only. Do not call real models (none are needed). Do not restart services.
- Patient source text, page images and gold standards must not enter the repo. The repo holds only code, scripts, the protocol and de-identified statistics.
- Do not commit or push. Do not touch other worktrees (`yxdp2-wt-p3-s1` is building step 1 in parallel).
- Run unit tests from `backend/`. Confirm first that imports resolve to this worktree's `app`.

# Final reply (in Chinese)

The metrics table (numerator/denominator), the failure categories, the old-version regression summary, the file list, the gold-standard labelling log location, open questions, and anything not done.
