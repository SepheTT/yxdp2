# PDF OCR P1-B Backfill Execution Runbook

> Scope: execute the guarded `legacy` parse_strategy backfill after P1-B audit tooling has landed. This runbook does not delete legacy parser code and does not enqueue reparse jobs by itself.

## Hard Gates

- Use the current `origin/main` that contains `scripts/parse_strategy_backfill.py` with `--apply`, `--verify`, and `--reparse-plan`.
- Run against the intended database environment only. Confirm `PG_DSN` before every command.
- Do not apply a report produced with `--limit`.
- Do not apply while `coverage.passes=false` or `summary.unknown>0`.
- Do not delete `docling_parser.py`, `ocrmypdf_runner.py`, or `paddle_ocr.py` until `--verify` reports `passes=true`.

## 1. Dry-Run Scan

```bash
TS=$(date +%Y%m%dT%H%M%S)

python3 scripts/parse_strategy_backfill.py \
  --format json \
  --output "tasks/pdf-ocr-p1b-backfill-dry-run-${TS}.json"

python3 scripts/parse_strategy_backfill.py \
  --format markdown \
  --output "tasks/pdf-ocr-p1b-backfill-dry-run-${TS}.md"
```

Required checks:

```bash
jq '.coverage' "tasks/pdf-ocr-p1b-backfill-dry-run-${TS}.json"
jq '.summary' "tasks/pdf-ocr-p1b-backfill-dry-run-${TS}.json"
jq -e '.coverage.passes == true and .coverage.limited == false and .summary.unknown == 0' \
  "tasks/pdf-ocr-p1b-backfill-dry-run-${TS}.json"
```

If the final `jq -e` fails, stop. Resolve the reported `unknown` rows or coverage mismatch first.

## 2. Reparse Candidate Review

This step is read-only. It only lists rows that would become `vlm_ocr` after apply; it does not enqueue jobs.

```bash
python3 scripts/parse_strategy_backfill.py \
  --reparse-plan \
  --input-report "tasks/pdf-ocr-p1b-backfill-dry-run-${TS}.json" \
  --format json \
  --output "tasks/pdf-ocr-p1b-reparse-plan-${TS}.json"

python3 scripts/parse_strategy_backfill.py \
  --reparse-plan \
  --input-report "tasks/pdf-ocr-p1b-backfill-dry-run-${TS}.json" \
  --format markdown \
  --output "tasks/pdf-ocr-p1b-reparse-plan-${TS}.md"
```

Decision point:

- `candidate_count == 0`: no reparse decision is needed.
- `candidate_count > 0`: decide whether these documents should be reparsed in a separate, explicit reparse slice. The backfill apply below only updates `kb_documents.parse_strategy`; it intentionally does not enqueue reparse jobs.

## 3. Apply

Run this only after the dry-run JSON has been reviewed and the hard gates pass.

```bash
python3 scripts/parse_strategy_backfill.py \
  --apply \
  --input-report "tasks/pdf-ocr-p1b-backfill-dry-run-${TS}.json" \
  --confirm-apply \
  --output "tasks/pdf-ocr-p1b-backfill-apply-${TS}.json"
```

Expected properties of the apply result:

- `mode == "apply"`
- `would_write_db == true`
- `updated_total == summary.total_legacy_pdf_docs` from the reviewed dry-run
- `reparse_enqueued == false`

## 4. Verify

```bash
python3 scripts/parse_strategy_backfill.py \
  --verify \
  --format json \
  --output "tasks/pdf-ocr-p1b-backfill-verify-${TS}.json"
```

If this command returns non-zero, inspect the JSON output and stop. It means legacy rows still remain.

```bash
python3 scripts/parse_strategy_backfill.py \
  --verify \
  --format markdown \
  --output "tasks/pdf-ocr-p1b-backfill-verify-${TS}.md"

jq -e '.passes == true and .summary.legacy_rows_remaining == 0' \
  "tasks/pdf-ocr-p1b-backfill-verify-${TS}.json"
```

Only after this verification passes may the next code slice remove the legacy PDF fallback files.

## 5. Rollback Note

This tool changes only `kb_documents.parse_strategy` and `status_updated_at`. It does not modify chunks, parse status, index status, files, or queues.

If apply must be rolled back, restore the affected `doc_id` rows from the reviewed dry-run report by setting their `parse_strategy` back to `legacy`. Do this as a separate, reviewed SQL operation; do not add rollback behavior to the guarded apply script unless the rollback contract is reviewed independently.

## 6. Next Slice Boundary

After `--verify` passes:

1. Remove the legacy PDF fallback code path.
2. Delete `backend/app/parsing/ocrmypdf_runner.py` and `backend/app/parsing/paddle_ocr.py` if no non-PDF path imports them.
3. Change router fallback for `VLM_OCR_ENABLED=false` from legacy to fast.
4. Update admin UI copy to state that disabling VLM OCR means scanned PDFs will not be OCR-recognized.
