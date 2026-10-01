Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1` (branch `feat/phase3-medication-prototype`; prototype committed as ede35b60a). The user has authorised this step: **build the medication list into a complete tool (computation and service layers) and run acceptance on three electronic records**. Registering it as a shared tool and adding the API will be done after the step 1/2 branches are merged. They are out of scope here.

# Read first

- `tasks/patient-record-platform/phase3-slice1-plan.md` (overall plan; "清单工具" row and section 5 acceptance)
- `tasks/patient-record-platform/phase3-medication-list-plan.md` §5 (output contract, coverage/completeness declaration), §6–7 (anaesthesia, narrative, billing partitions; groups; no merging into execution facts), §8 (gold standard, thresholds, regression), §11 Now-2
- `tasks/patient-record-platform/evaluation/medication/PROTOCOL.md` and `RESULTS.md` (prototype results: sample 4 order sheets 9/9; order-grammar drug recognition has been confirmed by the user)

# Samples (local main DB `pharmacy_review`, read-only, connect with `default_transaction_read_only=on`)

| Sample | version_id | Source file |
|---|---|---|
| Sample 1 (49 pages) | `6ea3cfa0-8ce0-48b3-a92b-de17d1631d59` | `docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf` |
| Sample 4 (80 pages) | `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2` | `docs/病历导出/山东省_济南市儿童医院_1238805_20260301.pdf` |
| Sample 5 (43 pages) | `f5214368-dce2-46af-8822-84da1a5ef67a` | `docs/病历导出/山东省_济南市儿童医院_1212419_20260213.pdf` |

Main DB facts for samples 1 and 5 were published at 2026-10-01 11:33. First verify that each source file's SHA256 equals `encounter_versions.file_sha256`; stop on mismatch. **Re-check every page range below against the document catalogue and the original PDF pages** (these ranges come from an earlier survey).

- Sample 1: order sheets p28–30, anaesthesia p44 / summary p45 / follow-up p48
- Sample 4: order sheets p59–61 (gold already exists), anaesthesia p74 / summary p75 / PACU p77 / anaesthesia documents p78–80, discharge p12–13, billing p66–73
- Sample 5: order sheets p26–28, discharge p14–15, no anaesthesia record (if it really has none, mark that source N/A; it must not count as 100%)

# Scope

1. **Gold standard (from the original images, without looking at system output)**, stored outside the repo under `~/.yxdp2/prp-phase3-gold/{s1,s4,s5}/`:
   - order sheets for samples 1 and 5;
   - anaesthesia-record medication for samples 1 and 4 (pre-anaesthetic / intra-operative / event column), with dose units kept as written (mg/kg, ug/kg·min, %, etc.) and not converted;
   - discharge medication for samples 4 and 5;
   - for billing, only check that billed drug items are labelled correctly (in the billing partition) and that they never enter the order partition; billing has no recall threshold.

   Before freezing, run one source screen across every page of all three records, recording other medication passages, negative examples (prior to admission / planned / consent) and unrecognised documents. Write labelling logs for Claude to review.
2. **Computation layer**:
   - Extend `patient_record_medication_projection.py`: anaesthesia partition (preserve the distinction between administration time and event time; ambiguous dose strings keep the raw string and `needs_review`; never auto-correct "4m g"), narrative and discharge partitions (`assertion` / `encounter_scope`; prior, planned, negated and consented items go in their own partitions), billing partition (quantity is not a dose).
   - No merging of execution facts by drug name, no dose accumulation.
3. **Service layer**: new `patient_record_medication_contract.py` (fields per §5) and a thin `patient_record_medication_service.py`.
   - Read facts, transcription and coverage for a fixed version/generation, and produce `items/unresolved_items/excluded_items`, `coverage` (per document/page: expected/read/failed/scan risk; row count and decision count per order table) and `limitations`.
   - Report `partial` whenever coverage is incomplete. "No medication" may only mean "no medication record found within the confirmed scope".
   - **No API registration, no changes to `patient_record_tools.py` / the shared tool catalog** (that is a later step). Pure functions plus service functions, unit tests and contract tests only.
4. **Scoring**: `score_medication.py` scores all three records by sample and by source (order / anaesthesia / narrative and discharge / billing) with numerators and denominators.
   - Thresholds: drug recall ≥95%, field accuracy ≥98%, classification precision ≥98%, source locatable 100%.
   - Hard gates: key-field error without a warning = 0, silent dropping = 0, group cross-contamination = 0.
   - Sources that fail must be reported as they are, marked `partial`. Do not tune rules against the gold standard. If the same metric does not improve after three consecutive changes, stop and go back to the original page to diagnose.
5. Regression: sample 4 order sheets stay 9/9; the old version (`f9a81953-…`) row-by-row report shows no unexplained classification changes.

# Discipline

- Database is read-only; no model calls; no service restarts.
- Patient text, images and the gold standard go outside the repo; the repo holds only code, the protocol and de-identified statistics.
- Do not commit; do not touch other worktrees (`yxdp2-wt-p3-s1` is running step 2).
- Unit tests run from `backend/`; confirm first that the `app` being imported is this worktree's.

# Final reply (in Chinese)

1. Metrics table by sample × source (numerator/denominator).
2. Failure categories and which sources are partial.
3. Page-range corrections made against the original pages.
4. Location of the labelling logs.
5. Files changed and test results.
6. What was not done.
