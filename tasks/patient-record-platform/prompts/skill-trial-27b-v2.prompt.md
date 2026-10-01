You are a senior engineer. In worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-phase3`, prepare the **second 27B medication-review trial (v2)** based on skill draft v0.2. This task does not change production code: it only updates the trial script, and results go outside the repo.

# Read first

- `tasks/patient-record-platform/skill-inpatient-medication-review-draft.md` (v0.2; this is the skill content)
- `tasks/patient-record-platform/evaluation/skill-trial/run_trial.py` and `README.md` (v1 script)
- `~/.yxdp2/prp-phase3-gold/skill-trial/REVIEW.md` (v1 results: 142k input tokens; the model paraphrased source text so facts were judged invalid; issues were reported without a per-drug ledger; the KB did not match the questions)

# v2 changes

1. **Slim input** (target: input clearly under 30k tokens; record the actual figure):
   - Only the drug entries from the orders and discharge-medication partitions, with fields and IDs. Entries with the same name and the same field values may be shown once with a list of occurrences.
   - Anaesthesia, narrative and billing: counts and a summary only, marked "仅供参考".
   - Undetermined items: count only.
   - Patient facts: only age, sex, weight, diagnoses, surgery (name/time), allergies, and the latest values of key labs (liver and kidney function, complete blood count, CRP, cultures), each with its host ID.
2. **Facts cite IDs only**: in the model output, `facts[]` is replaced by `fact_refs[]`, which only lists input IDs (for example M002, P037). The script fills in the source text and page numbers from those IDs. Invalid IDs are listed separately.
3. **Per-drug check ledger**: the output adds `ledger[]`. Each item in the input's orders/discharge drug list gets exactly one row: `{item_id, verdict: "no_concern"|"issue:<I号>"|"not_checked", reason}`. The script checks for missing or extra items.
4. **Knowledge base**: the local KB has newly added 《抗菌药物临床应用指导原则（2015年版）》 (doc_id `3c5ba92b-8d35-4fab-a53c-bfec1e42d687`). Derive 3 search queries from the drugs and surgery in the input (still at most 3, matching the formal run). Record whether the hits come from this guideline.
5. Model calls: qwen3.8-27b, thinking **off**, run twice. Keep the other v1 parameters and audit approach.
6. Review report `REVIEW-v2.md`. In addition to the v1 content, it includes:
   - input token count;
   - ledger coverage (orders/discharge drugs N, ledger rows, missing, extra);
   - fact_refs validity rate;
   - a comparison against v1.

   Do not make clinical judgements.

# Output

Use the new directory `~/.yxdp2/prp-phase3-gold/skill-trial-v2/`. Do not overwrite v1.

# Execution

Only run `--mode prepare` (no model calls). Claude will run `run` and `review` outside the sandbox.

# Discipline

Do not read or print `.env`/secrets. Database read-only. Do not change production code. Do not commit. Do not touch other worktrees (read-only import of the projection module is allowed).

# Final reply (in Chinese)

The script changes, the actual input size from prepare, the 3 search queries with their hit documents, and the commands for Claude to run.
