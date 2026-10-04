Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-packet` (branch `feat/pharmacist-review-packet`, from main). Reply in Chinese.

Goal: a **pharmacist spot-check packet**, so a pharmacist can review results quickly whenever one is available (user request, 2026-10-05). The output contains patient content, so it is written ONLY outside the repo, to `~/.yxdp2/pharmacist-review/`. The repo gets only the generator script.

Part A — L7 inpatient medication-check reports:
- Source: the latest real runs, listed in `~/.yxdp2/prp-phase3-gold/l7x-run-ids.txt` (sample + run_id). Read `general_runs.output_object_json` read-only from `postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review` with `SET default_transaction_read_only=on`.
- For each sample, use one run: the one with more issues; the other is listed as the second run.
- Render one plain HTML page per sample (static, no external resources), printable:
  - each issue: 问题点, 触发条件, 推理链路, 建议, the record facts with their original text excerpts, and the guideline citations (document title + page + excerpt);
  - the per-drug ledger, including 未检查 with reasons and 不适用 grouped separately;
  - the gaps.
- Each issue gets a review box: 同意 / 不同意 / 部分同意, plus a comment, as printable checkboxes. Add an Excel review sheet with the same rows and columns (样本, 问题编号, 问题点, 结论, 药师意见, 备注).

Part B — PPI 60-prescription comparison (prepare now, fill later):
- A generator that takes (1) my provisional labels `~/.yxdp2/ppi-gold/claude-provisional-v1.json` and (2) a PPI workflow run_id (table-review ledger rows, `workflow_v2_iteration_items` with profile `ppi_table_review/v1`).
- It writes an Excel/HTML comparison: per prescription, Claude verdict + reason vs workflow verdict + reasons + citations; disagreements first; a pharmacist column.
- Until a real run exists, test it with a synthetic run fixture only.

Write `scripts/dev/pharmacist_review_packet.py` with subcommands `l7` and `ppi`. It prints only counts and output paths, never patient content. Run part A now for real (read-only DB). Add unit tests with synthetic data for both parts.

No `.env`, no models, no commit, and no patient content in the repo or in your final reply. Write the detailed report to `tasks/patient-record-platform/prompts/pharmacist-packet.report.md`.
