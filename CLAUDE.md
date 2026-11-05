# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 工作准则（最高优先级）

**本仓库的决策与执行标准以 `AGENTS.md` 的 `## Decision and Execution Standard (Required)` 十条为唯一真源（必要性优先、禁止过度设计、问题分层、范围扩张需批准、Now/Later/Not needed、完成即停、评审纪律、M2.7 禁令、Git 纪律）。会话开始处理本仓库任务前必须先读那一节** —— 该文件不会自动进入上下文，不读就等于没有这些约束。本节只保留 Claude Code 特有的部分，不复述那十条。

以第一性原理从原始需求和问题本质出发，不从惯例或模板出发。

1. 不要假设我清楚自己想要什么。动机或目标不清晰时，停下来讨论。
2. 目标清晰但路径不是最短的，直接告诉我并建议更好的办法。
3. 遇到问题追根因，不打补丁。每个决策都要能回答"为什么"。
4. 输出说重点，砍掉一切不改变决策的信息。

### 模型硬约束（与 AGENTS.md 第 9 条重复是刻意的）

**禁止选择、推荐、配置、路由、调用或静默保留 MiniMax-M2.7**，MiniMax 供应商端点同样禁用。这是唯一一条"违反一次就不可接受"的规则，因此在两个入口文件都写一份。计划、代码、registry、环境变量或部署配置中出现 M2.7，必须在执行前报告冲突并提出非 M2.7 替代方案，不得静默切换或沿用。代码级门禁的单一真源是 `backend/app/core/forbidden_models.py`（配置入口 / registry 写入 / 模型解析出口三层）。

### 中间机硬约束

中间机有真实使用者。用 `ssh`/`scp` 登录、拷贝或部署到中间机前，必须在本次对话里得到用户明确授权；授权只对当次操作有效，不沿用到之后。新功能先在本机验证通过再上中间机。

### 跨助手接手

- 我的进行中状态只记在长期记忆 `MEMORY.md` 的“进行中/待问”和它链接的 `project_*.md`；每条写清已完成、未完成、用户原话决定、卡在哪、下一步，状态一变就更新，让 Codex 不问我也能接着干。不另维护看板；`tasks/roadmap-2026-10.md` 和 `tasks/codex-master-board/` 都只作历史。
- 接手 Codex 的工作：先看 `~/.codex/sessions/<年>/<月>/<日>/` 下最近的 rollout 日志，再查 `~/.codex/memories/memory_summary.md`（自动生成，会滞后）。所有状态都要对照当前代码、git 和运行中的任务核实后再动手；步骤见 `work-continuity` 技能。

### 沟通风格

1. 始终用中文交流。
2. 先用大白话说根因和最短解决方案，再列可选增强；不要先摆框架、术语或模板。
3. 直接指出不必要、绕远或扩大范围的方案。
4. 不用赞美、客套或冗长背景稀释结论；只保留会改变我决策的信息。
5. 必须停下来提问时，说明缺哪个具体决策、为什么不能安全假设、不同选择会改变什么。

### 提示词与 Review 输出格式

当我要"给我提示词"或要 Review 结果时：

1. 整份交付必须能一次复制粘贴，优先用一个完整的外层代码块。
2. **外层代码块内不嵌套代码块**；里面的命令和代码一律写成缩进纯文本行。
3. 不要把交付拆散到解释、多个代码块或多条消息里。
4. 必须带真实锚点（工作区路径、分支、计划文件、diff/commit），并写明范围、非目标、验证方式和最终 verdict 格式。
5. 已有指定 finding 时，提示词要求 closure-only，不重开全架构评审。

## Project Overview

General AI agent platform; healthcare is the application scenario, not the platform's identity. Users describe a job in plain language and the authoring assistant turns it into a **skill** (one job: requirements, judgement rules, output format) or a **workflow** (several steps or skills chained, including "run per record/row, then summarise"). At run time the model reads the skill and decides which generic platform tools to call (patient-record tools, knowledge retrieval, label/interaction data, tables, files, sandboxed code execution) and answers in the format the skill asks for. Business rules live in skill content, never in platform code. (Direction set 2026-10-16. New table skills compile to the `check_items/v1` ledger on the tool runtime; the checker is only an opt-in compatibility path.)

The platform itself only provides thin generic shells: citation checking, batch execution, coverage (nothing silently skipped), capacity (a large patient record is delivered as a directory and read on demand; other material still pages through continuation reads and end-of-loop compaction), tolerant output parsing, and traceability. Current direction and acceptance criteria: `tasks/skill-framework-v2/goal-2026-10-16.md`.

**Core invariant:** Every conclusion must be traceable to its source text or reference; no black-box conclusions. Target (Now, not yet uniform across runtimes): an item whose citation cannot be verified is downgraded to "待人工核对" instead of discarding the whole report.

**Priority docs:** `00_READ_FIRST_FOR_CODER_CLAUDE.md` — current developer guide (overrides older docs on conflict); `tasks/skill-framework-v2/goal-2026-10-16.md` — current direction.

### Skill Authoring

当任务涉及创建、改造、迁移、评估或接线 skill 时,在修改生产文件前必须先读
`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`,按其中流程查询实时平台能力与资产,
提交接线方案并等待用户确认。查不到的能力必须报告为缺口,不得猜测或自创平台机制。

## Commands

### Backend

测试从**仓库根**运行，用 venv 解释器（`backend/.venv/bin/python` 已把 `backend/` 放进 `sys.path`，无需 activate，也无需 `PYTHONPATH`）：

```bash
# Run all tests
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v

# Run single test
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_phase1_workflow -v
```

模块路径 `backend.tests.*` 与 `-s backend/tests` **只在仓库根成立**：`cd backend` 后 `backend` 这个包名就不存在了（改用 `tests.*`）。用系统 `python3` 而非 venv 解释器则会 `ModuleNotFoundError: No module named 'app'`。

其余命令在 `backend/` 内运行：

```bash
cd backend && source .venv/bin/activate

# Run dev server
uvicorn app.main:app --reload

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

- **Evidence enforcement is runtime-specific:** tool-runtime text citations (`tool_runtime/kb_citation_audit.py`), structured result contracts (`tool_runtime/evidence_contract.py`), Evidence Tokens (`tool_runtime/evidence_tokens.py`), record reports (`services/patient_record_result_contract.py`) and checker cells (`services/check_runner/cells.py`, `report.py`) have separate validators. When changing a skill, identify and verify the selected runtime's actual evidence mechanism and failure semantics.
- **Audit metadata is runtime- and lifecycle-specific:** verify the selected runtime's persisted run/audit fields, and separately verify skill-version/package provenance and publish-gate requirements; do not assume one universal four-field run contract.
- **Commit messages:** conventional format `feat:`, `fix:`, `chore:`
- **Results show what matters (current for check-type contracts — `check_items/v1`, checker, record and table reports; see `result_display.is_check_contract`):** list issues and needs-manual items (problem, reason, source, suggestion); normal items are only counted; anything not checked is stated. Execution still records full coverage internally.
- **Retire with the new:** a change that supersedes old UI, APIs, data or artifacts removes them in the same batch (or records why and when); never keep an old capability alive just to serve old artifacts. Before removing something "superseded by X", confirm X covers every entry point that used it (table / record / document / batch).
