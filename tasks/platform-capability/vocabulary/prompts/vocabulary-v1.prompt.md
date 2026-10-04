Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab` (branch `docs/vocabulary-plan`, from main). This step is planning only; do not change production code. Reply in Chinese.

Read:
- the skeleton `tasks/platform-capability/vocabulary/vocabulary-plan.md` (Claude; the user approved starting on 2026-10-05);
- the prior research in `~/.yxdp2/vocab-sources/` (PROPOSAL.md, CODE_MAP.md, tables/, SOURCES.md; read-only);
- AGENTS.md "Decision and Execution Standard".

Verify the skeleton against the CURRENT code (file:line); the code changed a lot on 2026-10-04 (material blocks, M4 fact rules, PPI table review, supply days). Answer the 6 items under "交给 Codex 核实与补全". The PPI table supply-days code (`table_supply_days.py`) also hard-codes frequencies; include it.

Write `tasks/platform-capability/vocabulary/vocabulary-plan.v1.md`:
- the skeleton completed;
- the change list (file:line);
- slices in implementation order, each independently testable (first slice: versioned vocabulary + seed + one consumer);
- the test plan, risks, and conflicts with the code.

Keep the user's decisions:
- three layers;
- deployment-time collection + human batch confirmation;
- the model only suggests and never writes the vocabulary;
- first step = frequency + route only;
- all the red lines in the skeleton.

No production code, no `.env`, no models, no commit. Write the detailed plan to the v1 file, and your final reply (short) separately.
