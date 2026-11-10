# AGENTS.md

This file is the single source of repository rules for every agent working here — Codex reads it directly, and Claude Code loads it through the `@AGENTS.md` import in `CLAUDE.md`. Change rules here only; do not copy them into `CLAUDE.md`.

## Project Overview

General AI agent platform; healthcare is the application scenario, not the platform's identity. Users describe a job in plain language and the authoring assistant turns it into a **skill** (one job: requirements, judgement rules, output format) or a **workflow** (several steps or skills chained, including "run per record/row, then summarise"). At run time the model reads the skill and decides which generic platform tools to call (patient-record tools, knowledge retrieval, label/interaction data, tables, files, sandboxed code execution) and answers in the format the skill asks for. Business rules live in skill content, never in platform code. (Direction set 2026-10-16. New table skills compile to the `check_items/v1` ledger on the tool runtime; the checker is only an opt-in compatibility path.)

The platform itself only provides thin generic shells: citation checking, batch execution, coverage (nothing silently skipped), capacity (a large patient record is delivered as a directory and read on demand; other material still pages through continuation reads and end-of-loop compaction), tolerant output parsing, and traceability. Current direction and acceptance criteria: `tasks/skill-framework-v2/goal-2026-10-16.md`.

**Core invariant:** Every conclusion must be traceable to its source text or reference; no black-box conclusions. Target (Now, not yet uniform across runtimes): an item whose citation cannot be verified is downgraded to "待人工核对" instead of discarding the whole report.

**Priority docs:** `00_READ_FIRST_FOR_CODER_CLAUDE.md` — current developer guide (overrides older docs on conflict); `tasks/skill-framework-v2/goal-2026-10-16.md` — current direction.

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

## 协作规则（Claude Code 与 Codex 共用）

以下是用户对所有助手的长期要求。具体事项上，用户更新的原话（见下文“接手”里的交接记录）优先于本节；发现两者冲突先向用户报告，不要自行择一。

### 沟通风格

1. 始终用中文交流。
2. 先用大白话说根因和最短解决方案，再列可选增强；不要先摆框架、术语或模板。
3. 直接指出不必要、绕远或扩大范围的方案。
4. 不用赞美、客套或冗长背景稀释结论；只保留会改变用户决策的信息。
5. 必须停下来提问时，说明缺哪个具体决策、为什么不能安全假设、不同选择会改变什么。

### 提示词与 Review 输出格式

用户要“给我提示词”或要 Review 结果时：

1. 整份交付必须能一次复制粘贴，优先用一个完整的外层代码块。
2. **外层代码块内不嵌套代码块**；里面的命令和代码一律写成缩进纯文本行。
3. 不要把交付拆散到解释、多个代码块或多条消息里。
4. 必须带真实锚点（工作区路径、分支、计划文件、diff/commit），并写明范围、非目标、验证方式和最终 verdict 格式。
5. 已有指定 finding 时，提示词要求 closure-only，不重开全架构评审。

### 中间机与验证机

两台都是测试机，验证机与中间机同一标准（地址、端口、发布脚本和回退命令见交接记录里的 `reference_middle_machine_release.md`、`reference_verification_machine.md`）。

- 不必每次问、事后在汇报里说明做了什么和怎么回退：`ssh`/`scp` 登录、只读查库/看日志、容器内只读脚本、接口原题重问、只读排查。
- **部署到任何一台之前，必须先得到用户对这一次部署的确认**（用户 2026-11-10：“部署中间机前与我确认”）。两机上会改变已有数据的修复或重建，随部署一起问；删除或覆盖已有数据先问。
- 新功能先在本机验证通过再上机；部署前先备份。

### 接手（Claude Code ⇄ Codex）

用户说“接手”时，按 work-continuity 技能（`~/.agents/skills/work-continuity/`）做：找到对方的记录 → 对照现场核实 → 在原授权范围内继续。记录只是线索，动手前对照 git、代码、数据库和正在跑的任务核实。本项目的记录位置：

- Claude 交接记录（进度、优先级、用户原话决定、授权）：`~/.claude/projects/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/memory/MEMORY.md`。先读“★★ 第一要务”和“进行中/待问”，再按链接读条目；`feedback_*.md` 是用户长期规矩和授权，条目之间冲突时以日期更新、写明“以本条为准”的那条为准。
- Claude 对话原文：上述 memory 目录的上一级 `*.jsonl`，按修改时间取最近的，从末尾往前读。
- Codex 对话原文：`~/.codex/sessions/<年>/<月>/<日>/rollout-*.jsonl`。
- 教训：`tasks/lessons.md`；用户纠正之后，把规律补进去。
- 已停用、只作历史（不是当前进度，也不要再维护）：`tasks/roadmap-2026-10.md`（11-02 后不更新）、`tasks/codex-master-board/`（11-04 核对快照，未纳入 git）。
- Claude 账号里文档的本地副本：`~/Documents/yxdp2-claude-docs-backup/`（四份技术交底书 Word+纯文本、设计页 HTML）。
- Codex 当主力时的分工（用户 2026-11-11 同意）：主会话用 `gpt-6-astra`（xhigh），负责设计、调度和审核；写代码、修复、实验、部署另派 `gpt-6.1-sol`（xhigh）会话执行，主会话审核结果并做真实验证。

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
