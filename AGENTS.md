# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

## Project Overview

Pharmacy Review MVP (药学点评系统) — an evidence-constrained medication review system. Uploads patient case PDFs, runs LangGraph workflow to extract facts, reason against clinical skills/rules, retrieve evidence from knowledge base, and produce auditable reports.

**Core invariant:** Every finding must cite evidence. Non-`insufficient_info` findings without evidence are forced to `status=blocked`. No black-box conclusions allowed.

**Priority docs (override older docs on conflict):**
1. `00_READ_FIRST_FOR_CODER_CLAUDE.md` — highest priority developer guide
2. `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` — canonical architecture spec (Method Distillation + Evidence-constrained Runtime)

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
- Startup refuses to continue if the local DB does not contain sentinel skill `chart_qc_0603` (`病历质控0603`), to avoid silently mounting/starting the wrong database.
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

### Chart-QC Flow Validation
Use this script instead of ad hoc SQL/Python when re-checking the current Chart-QC `max_parallel=2` flow, cancel handling, and cross-skill smoke.

```bash
# Read-only summary mode: reuse existing run IDs and regenerate the validation pack.
PYTHONPATH=backend backend/.venv/bin/python scripts/chart_qc_flow_validation.py \
  --full-flow-run-id <chart_qc_success_run_id> \
  --cancel-run-id <chart_qc_cancelled_run_id> \
  --general-run-id <general_skill_success_run_id> \
  --medication-run-id <medication_skill_success_run_id>

# Execute mode: launches real backend runs; backend + worker must already be running.
PYTHONPATH=backend backend/.venv/bin/python scripts/chart_qc_flow_validation.py --execute

# Execute mode with a real local PDF. Use a sanitized upload filename so local
# PHI-bearing paths/names are not written into committed artifacts.
PYTHONPATH=backend backend/.venv/bin/python scripts/chart_qc_flow_validation.py \
  --execute \
  --case-input-file /absolute/path/to/real-case.pdf \
  --upload-filename chart-qc-validation.pdf
```

The script writes `tasks/chart-qc-flow-validation-pack-YYYY-MM-DD.{json,md}` by default and intentionally keeps `max_parallel=3/4` experiments out of scope.

## Architecture

### Stack
- **Backend:** FastAPI + LangGraph + SQLAlchemy (Python >=3.9)
- **Frontend:** Next.js 14.2 (App Router) + TypeScript + React 18
- **Databases:** PostgreSQL 16 (via psycopg), Qdrant (vectors), Redis (job queue via arq)
- **LLM:** OpenAI-compatible API with mock mode (`LLM_MOCK_MODE=true`). Uses `instructor` + Pydantic for structured output.

### LangGraph Workflow (`backend/app/graph/`)

The review pipeline is a LangGraph `StateGraph` sharing `GraphState` (TypedDict in `state.py`):

```
ingest_case →[blocked?]→ parse_pdf → chunk_and_index → extract_patient_facts
→ load_skill_version →[blocked?]→ gate_rules → pre_retrieve_kb
→ run_skill_reasoning → aggregate_findings → strategy_review
  →[revise?]→ (loop back to run_skill_reasoning)
  →[continue]→ apply_guardrails → generate_report → finalize
```

Key patterns:
- Conditional edges handle blocked/error states (skip to finalize)
- `strategy_review` can loop back to `run_skill_reasoning` for multi-round refinement
- Each standalone node: `def node_name(state: GraphState) -> GraphState`
- Nodes needing DB get `conn` injected via closure in `workflow.py`
- Graph wired in `workflow.py`, individual nodes in `graph/nodes/`

### GraphState Keys (most important)
- `run_id`, `case_id` — identity
- `parsed_text`, `parsed_pages`, `chunks` — document processing output
- `patient_facts`, `clinical_decision_facts` — extracted clinical data
- `gated_rules`, `per_rule_evidence` — skill reasoning inputs
- `findings` — list of dicts with `finding_type`, `risk_level`, `evidence[]`, `blocked`
- `report` — final output dict with `final_outcome`, `overall_summary`, `findings`
- `flags` — `GraphFlags(blocked, insufficient_info)` for conditional routing
- `skill_dsl_bundle`, `skill_meta_bundle` — loaded skill definitions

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

- `(admin)/` — skills management, KB upload, sandbox testing, releases, audits
- `(reviewer)/` — review list, create review, review detail with findings
- API client in `frontend/src/lib/api.ts` — all backend calls + TypeScript types

### Key Services (`backend/app/services/`)

- `review_service.py` — orchestrates review workflow, SSE streaming
- `skill_service.py` — skill CRUD, publish versions, import from markdown
- `kb_service.py` — KB document indexing, rebinding to skills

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

- **Evidence enforcement is runtime-specific:** case-review findings use the graph evidence binding/validation path (`qc_verifier/rule_gate.py:check_evidence_integrity`, called inside `bind_evidence`); tool-runtime text citations (`tool_runtime/kb_citation_audit.py`), structured result contracts (`tool_runtime/evidence_contract.py`), and Evidence Tokens (`tool_runtime/evidence_tokens.py`) have separate validators. When changing a skill, identify and verify the selected runtime's actual evidence mechanism and failure semantics.
- **Audit metadata is runtime- and lifecycle-specific:** verify the selected runtime's persisted run/audit fields, and separately verify skill-version/package provenance and publish-gate requirements; do not assume one universal four-field run contract.
- **Commit messages:** conventional format `feat:`, `fix:`, `chore:`
- **Output structure:** 问题点 + 触发条件 + 推理链路 + 证据段落 + 建议动作
- **Method Studio → Runtime:** "Skill" in code maps to "Method" in architecture docs. Skill Studio = Method Studio.
