You are a senior platform engineer. Work in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planA` (branch `docs/catalog-unify-plan`, based on main 3f40d2d53).

Your job is to **verify Claude's plan skeleton against the real code and complete it**. This is a planning task only: do not change any production code, tests or databases.

# Read first

1. `tasks/platform-capability/catalog-unify-plan.md`: Claude's skeleton. It is the scope; do not widen it.
2. Decisions doc `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`, section N (all 11 points).
3. `tasks/platform-capability/inventory/INVENTORY.md` and `inventory/capabilities.csv` / `catalogs.csv` (read-only inventory from 2026-10-03).
4. Current catalog code:
   - `backend/app/services/runtime_capability_catalog_service.py`;
   - `backend/app/services/material_blocks/registry.py` and `templates.py` (material, computation and template blocks generated from code);
   - `backend/app/services/general_workflow_v2_registry.py`;
   - the general authoring services and prompt (`general_authoring_*`, `llm/prompts/tasks/general_capability_authoring_v1.md`).
5. `AGENTS.md` section `## Decision and Execution Standard (Required)`.

# Deliverable

Write `tasks/platform-capability/catalog-unify-plan.v1.md`. Answer every item under "交给 Codex 核实与补全" in the skeleton, with file:line evidence for every claim about the code. It must include:

- every current registry/catalog source: its owner, item count, who reads it, and which of the seven categories it maps to;
- the unified catalog schema and generator: where it lives, and how it extends `build_runtime_capability_catalog` instead of creating a parallel one;
- the list of readers that must change;
- how the 115 "merge" and 371 "retire" inventory verdicts land in the catalog layer: generated from the CSV or encoded, with the trade-off;
- a table of the 32 pending items, each with evidence and a recommended verdict;
- the consistency test design, and how acceptance records attach to entries;
- implementation slices (each independently testable) with file scope;
- a section "骨架与代码不符之处" listing anything in the skeleton that the code contradicts.

Write the document in Chinese and in plain language, with the code detail kept in tables. Local main DB queries, if you need any, must be read-only (`SET default_transaction_read_only=on`).

# Discipline

- Do not read or print `.env` or secrets.
- Do not change code, tests or databases.
- Do not commit. Do not touch other worktrees. Do not call models.

# Final reply (in Chinese)

A short summary: sources found, the proposed schema in one paragraph, the slices, the counts of pending-item recommendations, and the skeleton mismatches.
