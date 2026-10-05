Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limits` (branch `docs/limits-audit`, from main). This step is an audit only; do not change production code. Reply in Chinese.

The user observed (2026-10-05) that many failures in the last two days came from hard numeric limits:
- PPI output truncated at 4096/8192 tokens;
- reason maxLength 30/60 failing whole prescriptions;
- L7 material budgets evicting weight and originals;
- 5-call / 300 s run limits;
- compaction suppressing findings.

The user's guidance: limits that protect correctness or prevent runaway stay; format/size limits must never make a whole item fail; numbers must come from measurement, not guesses.

Do:
1. List EVERY numeric limit in these paths:
   - the PPI table review (workflow V2 nodes, the result contract, supply days, retrieval caps);
   - the L7 material blocks runtime (`material_blocks/*`, `run_budget.py`, the result contract);
   - M4 fact extraction (`patient_record_facts*`);
   - the creation assistant;
   - the V2 registry caps.

   For each limit give: file:line, value, purpose, who introduced it and when (git blame / commit), what happens when it is exceeded (whole item fails / degrade / truncate with a marker / silent drop), and how often it fired in recent real runs if traces or ledgers show it. Use the local DB read-only: `postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review`, `SET default_transaction_read_only=on`; never print patient content.
2. Classify each limit: (a) model capability limit; (b) runaway/cost protection; (c) evidence/correctness rule; (d) format/size preference.
3. Recommend, per limit:
   - keep;
   - raise to X, with the reason;
   - make soft (prompt guidance + host truncation with a marker, never failing the item);
   - remove.

   Rule: no (d) limit may hard-fail an item, and (c) rules are not loosened.
4. Propose a measurement script (do not run models) that probes the real qwen3.8-27b limits through the existing registry route: max input that still answers correctly, max output before truncation, and latency vs length. Claude will run it via `scripts/dev/run-with-local-env.sh`. Put it at `scripts/dev/probe_model_limits.py`. It prints numbers only.

Write `tasks/platform-capability/limits/limits-audit.md` (a table plus recommendations). No production changes, no `.env`, no models, no commit.
