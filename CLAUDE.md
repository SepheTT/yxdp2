# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 工作准则（最高优先级）

以第一性原理从原始需求和问题本质出发，不从惯例或模板出发。

1. 不要假设我清楚自己想要什么。动机或目标不清晰时，停下来讨论。
2. 目标清晰但路径不是最短的，直接告诉我并建议更好的办法。
3. 遇到问题追根因，不打补丁。每个决策都要能回答"为什么"。
4. 输出说重点，砍掉一切不改变决策的信息。

## Project Overview

Pharmacy Review MVP (药学点评系统) — an evidence-constrained medication review system. Uploads patient case PDFs, runs LangGraph workflow to extract facts, reason against clinical skills/rules, retrieve evidence from knowledge base, and produce auditable reports.

**Core invariant:** Every finding must cite evidence. Non-`insufficient_info` findings without evidence are forced to `status=blocked`. No black-box conclusions allowed.

**Priority docs (override older docs on conflict):**
1. `00_READ_FIRST_FOR_CODER_CLAUDE.md` — highest priority developer guide
2. `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` — canonical architecture spec (Method Distillation + Evidence-constrained Runtime)

### Skill Authoring

当任务涉及创建、改造、迁移、评估或接线 skill 时,在修改生产文件前必须先读
`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`,按其中流程查询实时平台能力与资产,
提交接线方案并等待用户确认。查不到的能力必须报告为缺口,不得猜测或自创平台机制。

## Commands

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
MODEL_REGISTRY_ENABLED=false # false | shadow | true
SETTINGS_ENCRYPTION_KEY=     # required outside mock; 32-byte base64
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
