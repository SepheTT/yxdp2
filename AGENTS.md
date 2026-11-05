# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

## Project Overview

General AI agent platform; healthcare is the application scenario, not the platform's identity. Users describe a job in plain language and the authoring assistant turns it into a **skill** (one job: requirements, judgement rules, output format) or a **workflow** (several steps or skills chained, including "run per record/row, then summarise"). At run time the model reads the skill and decides which generic platform tools to call (patient-record tools, knowledge retrieval, label/interaction data, tables, files, sandboxed code execution) and answers in the format the skill asks for. Business rules live in skill content, never in platform code. (Direction set 2026-10-16. New table skills compile to the `check_items/v1` ledger on the tool runtime; the checker is only an opt-in compatibility path.)

The platform itself only provides thin generic shells: citation checking, batch execution, coverage (nothing silently skipped), capacity (a large patient record is delivered as a directory and read on demand; other material still pages through continuation reads and end-of-loop compaction), tolerant output parsing, and traceability. Current direction and acceptance criteria: `tasks/skill-framework-v2/goal-2026-10-16.md`.

**Core invariant:** Every conclusion must be traceable to its source text or reference; no black-box conclusions. Target (Now, not yet uniform across runtimes): an item whose citation cannot be verified is downgraded to "待人工核对" instead of discarding the whole report.

**Priority docs:** `00_READ_FIRST_FOR_CODER_CLAUDE.md` — current developer guide (overrides older docs on conflict); `tasks/skill-framework-v2/goal-2026-10-16.md` — current direction.

**Taking over Claude's work (live status lives here, not in a separate board):** read `~/.claude/projects/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/memory/MEMORY.md` — the `进行中/待问` section first, then the linked `project_*.md` files (done / not done / the user's decisions in their own words / blocker / next step; newer dates win). `feedback_*.md` there are the user's standing rules and authorizations; apply them only within their stated scope and expiry. Claude conversation logs: `~/.claude/projects/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/*.jsonl` (newest first). Everything there is a lead, not proof: verify each status against current code, git and running jobs before acting. `tasks/codex-master-board/` is a frozen 2026-11-04 reconciliation of the old board (history only, not maintained). Step-by-step takeover: the `work-continuity` skill.

## Decision and Execution Standard (Required)

All AI agents and developers working in this repository must follow these rules:

1. **Necessity first.** Freeze one concrete goal, its measurable completion condition, and the observed causal chain before designing or changing code.
2. **Do not overengineer.** Choose the smallest solution that closes the current verified problem. Future possibilities, genericity, architectural elegance, or technical novelty do not justify expanding scope.
3. **Separate problem layers.** Performance, correctness, evidence safety, model policy, infrastructure, and UI/product concerns are separate work unless evidence proves they must change together.
4. **Evidence before expansion.** Every added action must identify the observed failure it prevents, why it is required now, which acceptance metric it changes, and what happens if it is deferred. If these cannot be answered, do not do it.
5. **Require approval for material scope growth.** Before adding infrastructure/services, changing global model or deployment policy, generalizing one case into a platform protocol, crossing into another runtime/UI/Artifact/governance area, or starting large benchmarks/evaluation cycles, explain necessity and cost and obtain explicit user approval.
6. **Use `Now / Later / Not needed`.** Optional hardening and generalization stay out of the current implementation by default. Reviews validate the agreed scope; they do not authorize new scope.
7. **Stop when done.** Verify with the original reproduction and proportionate tests, report what remains optional, and stop once the completion condition is met. If three consecutive actions do not improve the target metric, stop and re-check the root cause.
8. **Review discipline.** A read-only review changes no code, database, running state, branch, or plan. Read the current git state, code, database, and runtime evidence yourself — do not defer to a plan, a Codex summary, or another agent's conclusion. When a review is scoped `closure-only`, re-check only the named findings; do not reopen the architecture. Reserve P0/P1 for issues that directly block the current goal, safety, data consistency, or release; P2 goes to follow-up unless you explain why it blocks. Never describe a planned test as one that already passed — unit tests, real runs, database checks, and browser verification prove different facts, so pick by risk. End with an explicit `APPROVE / CHANGES REQUIRED` or `READY / NOT READY`.
9. **MiniMax-M2.7 is permanently banned.** Never select, recommend, configure, route to, or silently retain it; MiniMax provider endpoints are banned too. The ban is enforced in code at three layers from a single source (`backend/app/core/forbidden_models.py`): config load, registry writes, and model resolution. If a plan, config, environment variable, or database row names it, report the conflict before acting and propose a non-M2.7 alternative — never switch silently, and never carry it forward. An explicit user ban or non-goal outranks any historical plan or default config.
10. **Git and dirty-worktree discipline.** Tracked and untracked user changes belong to the user unless proven part of the current task; never overwrite, revert, delete, or incidentally reformat unrelated work, and never use destructive git operations to clean the tree. Stage only files the current task explicitly covers. Review, implementation, commit, push, merge, and release are separate authorization stages — none of the later ones is implied by an earlier one. If concurrent external edits appear, re-read the affected files and re-judge rather than assuming the repository is unchanged.

### Skill Authoring

当任务涉及创建、改造、迁移、评估或接线 skill 时,在修改生产文件前必须先读
`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`,按其中流程查询实时平台能力与资产,
提交接线方案并等待用户确认。查不到的能力必须报告为缺口,不得猜测或自创平台机制。

## Commands

### Local Dev Full Stack (canonical first)
When the user asks to start/restart all local services, use these scripts first. Do not hand-start backend/frontend/workers/databases unless these scripts fail and you are diagnosing the failure.

```bash
# Read-only diagnosis: no start/stop/delete/reset/prune.
scripts/dev/doctor-local-stack.sh

# Start the full local dev stack on the canonical ports:
# - native PostgreSQL 16 on 127.0.0.1:5432
# - native Redis on 127.0.0.1:6379
# - native Qdrant on 127.0.0.1:6333
# - OCR adapter on 127.0.0.1:8090
# - backend API on 127.0.0.1:8000
# - all backend workers/scheduler
# - frontend on http://127.0.0.1:3000
scripts/dev/start-local-stack.sh

# Status and health after startup.
scripts/dev/status-local-stack.sh

# Stop app processes only; keep local databases running.
scripts/dev/stop-local-stack.sh

# Stop app processes plus the managed native PostgreSQL/Redis/Qdrant processes.
# This never deletes/reset/prunes Colima or its disk.
scripts/dev/stop-local-stack.sh --infra
```

Local stack rules:
- This is a **native local dev** startup path, not Docker/compose for app or DB services.
- Colima is guarded as external data: expected `~/.colima -> /Volumes/KIOXIA1T/colima`.
- Never delete, reset, prune, recreate, or `rm -rf` Colima, Lima disks, Docker data, or `/Volumes/KIOXIA1T/colima`.
- Startup refuses to continue if the local DB does not contain sentinel skill `platform_default_agent_chat` (the platform's built-in default assistant, never retired with business skills), to avoid silently mounting/starting the wrong database.
- Process logs and pid files live under `storage/dev-processes/`.
- KB repair has one automatic owner: backend startup. Restarting only `kb-worker` does not run repair; on a long-running backend use the admin `POST /api/v1/kb/repair` endpoint for an explicit repair pass.

### Backend
```bash
cd backend && source .venv/bin/activate

# Run dev server
uvicorn app.main:app --reload

# Run all tests
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s backend/tests -p 'test_*.py' -v

# Run single test
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_phase1_workflow -v

# Start async job workers (Redis required)
arq app.worker.WorkerSettings         # review worker + KB compatibility fallback
arq app.kb_worker.KBWorkerSettings    # dedicated KB ingest worker (recommended)

# Install backend deps
pip install .
```

### Frontend
```bash
cd frontend
npm install
npm run dev          # Dev server on http://127.0.0.1:3000
npm run build        # Production build (output to .next-build)
npm run dev:clean    # Equivalent to dev (both clean .next first)
```

Note: Frontend uses custom `NEXT_DIST_DIR` — dev builds go to `.next-dev`, production builds to `.next-build`.

### Infrastructure
```bash
docker-compose up -d   # PostgreSQL 16, Redis 7, Qdrant v1.11
```

## Architecture

### Stack
- **Backend:** FastAPI + SQLAlchemy Core + psycopg (Python >=3.9)
- **Frontend:** Next.js 14.2 (App Router) + TypeScript + React 18
- **Databases:** PostgreSQL 16 (via psycopg), Qdrant (vectors), Redis (job queue via arq)
- **LLM:** OpenAI-compatible API with mock mode (`LLM_MOCK_MODE=true`). Uses `instructor` + Pydantic for structured output.

### Runtimes (what executes what)

- **Default assistant chat:** `backend/app/api/v1/chat.py` + Node runtime in `agent-runtime/` — the only ordinary-chat runtime (`AGENT_RUNTIME_ENABLED`); when off or not ready, chat fails closed; source Q&A in `services/source_qa_service.py`.
- **Skills (model calls tools):** `services/deep_agent_tool_runtime_service.py` (`tool_runtime_v1`); generic tools in `services/tool_runtime/` (knowledge search/section read, patient-record tools, files, table rows, sandboxed code execution).
- **Record skills' prepared material and per-item ledger:** `services/material_blocks/` (record per-object / packet checks use the `check_items/v1` ledger).
- **Workflows:** `services/general_workflow_v2_*` (per-item, batch, summary); table batch entry `services/user_table_review.py`; record batch `services/batch_check_service.py`.
- **Checker (table cell-by-cell, compatibility only):** `services/check_runner/` — runs only for a version carrying the `check_runner` marker; new authoring adds it only with `CHECK_RUNNER_AUTHORING=1` (default off, see `check_runner/contract.py`). New table skills run on the tool runtime with the `check_items/v1` ledger. No new checker features; retiring its code is not done yet.
- **Patient-record centre:** `services/patient_record_*` (PDF/HIS import, document structuring, fact extraction, record tools, record report).
- **Knowledge ingest and retrieval:** `services/canonical_ingest_service.py` + `backend/app/retrieval/`.
- **Authoring and release:** `services/authoring_form_*`, `services/general_authoring_*`; publishing in `services/skill_service.py`; cross-environment content release in `services/content_release_service.py` / `content_deployment_service.py`.
- **Model routing:** `services/llm_registry_service.py`; banned-model gate `core/forbidden_models.py`.
- **Retired 2026-10-16:** the LangGraph review pipeline, `medical_strict`, the old chart-QC chain, PPI-specific flows, the clinical-bundle trial sandbox, old editors and seeded sample skills. `backend/app/graph/` keeps only a few parts still referenced by current code — do not build on them.

### Retrieval Stack (`backend/app/retrieval/`)

Hybrid search: BM25 (PostgreSQL FTS) + Qdrant vector search → RRF merge (0.40 lexical + 0.50 semantic + 0.10 rrf) → optional BGE reranker.

### LLM Integration (`backend/app/llm/`)

```python
llm_client.call_structured(
    task_name="extract_patient_facts",
    context={...},
    output_model=PatientFactsSchema
)
```

- Prompts stored as `.md` files in `llm/prompts/` (system → tasks → templates)
- Mock mode returns deterministic responses for offline dev
- `LLM_REASONING_SPLIT=true` strips `<think>` blocks from model output (for reasoning models like qwen3)

### Database (`backend/app/core/database.py`)

PostgreSQL only (via `psycopg` with `dict_row`). Table definitions in `database_pg.py` (SQLAlchemy Core). `init_db()` calls `init_pg_tables()` to create all tables. Helper functions `fetch_all/fetch_one/execute` use `%s` placeholders (psycopg style). Retrieval FTS uses `retrieval_chunks` table with tsvector in `pg_fts.py`.

### Frontend Routes (`frontend/src/app/`)

- `(admin)/skill-studio` — authoring (form + workflow cards, trial, publish); `(admin)/library`, `kb` — knowledge; `(admin)/skill-assets` — cross-environment content release; admin/config pages
- `(reviewer)/chat` — assistant chat; `(reviewer)/patient-records` — record centre and record batch; `(reviewer)/scheduled-tasks`
- `skills/[skillId]` — skill detail (versions, rollback, "对话自动选用") and run page; `my-skills`; `skill-runs` — run records
- API client in `frontend/src/lib/api.ts` — all backend calls + TypeScript types

## Environment Variables

Config loaded from `.env` at repo root or `backend/.env` (existing env vars take precedence). Key vars:

```
LLM_MOCK_MODE=true          # false to use real LLM
LLM_API_BASE / OPENAI_BASE_URL
LLM_API_KEY / OPENAI_API_KEY
LLM_MODEL_NAME=qwen3-32b
LLM_REASONING_SPLIT=true    # strip <think> blocks
RETRIEVAL_STACK=pg_qdrant   # PostgreSQL is the only backend
PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review
QDRANT_URL=http://127.0.0.1:6333
EMBEDDING_MODEL_NAME=qwen3-embedding
RERANKER_ENABLED=true
MINERU_ENABLED=false         # MinerU PDF parser (alternative to pymupdf)
REDIS_URL=redis://127.0.0.1:6379
```

## Conventions

- **Evidence enforcement is runtime-specific:** tool-runtime text citations (`tool_runtime/kb_citation_audit.py`), structured result contracts (`tool_runtime/evidence_contract.py`), Evidence Tokens (`tool_runtime/evidence_tokens.py`), record reports (`services/patient_record_result_contract.py`) and checker cells (`services/check_runner/cells.py`, `report.py`) have separate validators. When changing a skill, identify and verify the selected runtime's actual evidence mechanism and failure semantics.
- **Audit metadata is runtime- and lifecycle-specific:** verify the selected runtime's persisted run/audit fields, and separately verify skill-version/package provenance and publish-gate requirements; do not assume one universal four-field run contract.
- **Commit messages:** conventional format `feat:`, `fix:`, `chore:`
- **Results show what matters (current for check-type contracts — `check_items/v1`, checker, record and table reports; see `result_display.is_check_contract`):** list issues and needs-manual items (problem, reason, source, suggestion); normal items are only counted; anything not checked is stated. Execution still records full coverage internally.
- **Retire with the new:** a change that supersedes old UI, APIs, data or artifacts removes them in the same batch (or records why and when); never keep an old capability alive just to serve old artifacts. Before removing something "superseded by X", confirm X covers every entry point that used it (table / record / document / batch).
