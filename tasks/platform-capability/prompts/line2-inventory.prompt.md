You are a senior platform engineer. In worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-catalog` (branch `docs/platform-capability-catalog`), do the **Line 2 read-only inventory: all capabilities, old skills, and old runtime modes on the platform**. This task is **read-only analysis**. Do not change any code, any database, or the middle machine. Only add files under `tasks/platform-capability/inventory/`.

# Read first

- Section N of `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md` (confirmed today; items 1, 10 and 11 especially), plus sections E, G and K
- `docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md`, `CAPABILITIES.md`, `RUNTIME_FILES.md`, `ledger.yaml`

# Data sources

- **Code**: this worktree (main 3d685f57a).
- **Local main database** `postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review`. Read-only; set `default_transaction_read_only=on` on the connection.
- **Middle machine (real users)**: see the access method in `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/evidence/patient-record-release-20260929/RELEASE.md` (SSH, run directory, compose project).
  - Only run **read-only queries** through the database container's `psql` with `-c "SET default_transaction_read_only=on; SELECT ..."`.
  - Do not restart, write, pull images, or run any write command.
  - Do not print the key or any credential.
  - If the connection fails, write down why and continue with the local part.

# What to take stock of

1. **Capability catalogs**: every catalog and registry in the system, for example:
   - the Skill Studio runtime capability catalog (`runtime_capability_catalog_service.py`);
   - the workflow V2 step catalog;
   - the clinical method catalog (`skill_normalizer/capability_catalog.py` + the `/skills/capability-catalog` page);
   - the external connection operation catalog;
   - the product registry (`product_registry_v1.py`);
   - the capability matrix / agent exposure / type registry and similar pages;
   - the tool_runtime tool registry;
   - the rule collections.

   For each, record: owner (file:line), what it lists, who consumes it (the creation assistant, a page, runtime validation…), and whether it overlaps with others.
2. **Capability items**: every capability those catalogs list (tools, nodes, methods, operations, runtime modes/adapters, rule assets). For each item, assign one of the seven categories from decision N (input type / material retrieval / knowledge / computation / judgement / output form / guardrail), and record:
   - whether anyone is still using it (local and middle machine: runs in the last 90 days, how many published skills depend on it);
   - what it duplicates;
   - whether it has acceptance evidence;
   - whether it is on the already-decided retirement list (workflow V1, clinical-specific runtime modes such as clinical_case / clinical_prescription_json / clinical_table_batch, etc.; deep_agent is "temporarily kept").
3. **Old skills**: every non-archived skill on the local machine and on the middle machine. For each: name, skill_id, owner, runtime mode, published or not, last run time, number of runs in the last 90 days, and which capabilities it depends on.
   - Exclude the "住院用药合理性点评" skill built in phase 3 (the dev-side package skill_id `6e6b7db5-d17a-4aae-a90e-7b3dc72e8305`, plus any later version of the same name).
   - Mark test/smoke junk separately (for example the large number of test-* and Chart QC drafts).
4. **Old runtime modes**: each runtime_mode / runtime_adapter / execution_protocol combination — the number of versions using it, the number published, recent runs, and the code entry point.

# Outputs (`tasks/platform-capability/inventory/`)

- `INVENTORY.md`: plain-language summary first (readable by a non-technical product owner), then details:
  - **Catalog landscape**: how many catalogs there are, how they overlap, who consumes them.
  - **Proposed verdict per capability**: keep / merge into X / retire, applying the four criteria from decision N-10, each with its evidence. Items that genuinely can't be judged go into a "needs user decision" list.
  - **Proposed list of old skills to archive**: local and middle machine separately, as tables. Archiving only happens after the user confirms; **you do not archive anything**.
  - **Old runtime modes**: once the old skills are archived, which runtime modes are left with no users.
- `capabilities.csv`, `skills-local.csv`, `skills-middle.csv`, `runtimes.csv`.
- Do not write patient data; skill names and IDs are fine.

# Discipline

Read-only everywhere (local database, middle machine). Do not read or print `.env` or any secret. Do not call models. Do not commit. Do not touch other worktrees. Every conclusion needs evidence (file:line or the query used); otherwise mark it unverified.

# Final reply (in Chinese)

Summary: number of catalogs and how they overlap; counts of keep / merge / retire; counts of old skills to archive (local / middle); the list needing user decision; whether the middle-machine read succeeded.
