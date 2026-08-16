# Pharmacy Review MVP

Phase 1 bootstrap implementation is now in place with a runnable backend and UI skeleton.

## Implemented Scope (Phase 1 bootstrap)
- Backend: FastAPI + PostgreSQL workflow
- Workflow: ingest -> parse -> chunk -> extract facts -> load skill -> run rules -> retrieve evidence -> bind evidence -> report -> audit -> finalize
- Hard gate: non-`insufficient_info` findings without evidence are forced to `status=blocked`
- LLM integration: `backend/app/llm` with layered prompts (`system/task/context`) and structured output validation
- APIs: `/api/v1/files`, `/api/v1/reviews`, `/api/v1/skills`, `/api/v1/kb/documents`, `/api/v1/sandbox/runs`, `/api/v1/audits`
- Frontend: reviewer/admin page scaffolds under `frontend/src/app`

## Quick Start

### 1) Backend
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install .
uvicorn app.main:app --reload
```

Backend health check:
```bash
curl http://127.0.0.1:8000/health
```

### 2) Frontend
```bash
cd frontend
npm install
npm run dev
```

## Notes
- This is the first engineering baseline, focused on closing the loop end-to-end.
- OCR/Doc parsing, vector retrieval, and DSL engine are bootstrap placeholders and can be swapped with production integrations in next iterations.
- Python runtime target is `>=3.9`.
- Default LLM mode is mock (`LLM_MOCK_MODE=true`) to keep local development deterministic.

## Real LLM Quick Config
When switching from mock to a real OpenAI-compatible endpoint:

```bash
export LLM_MOCK_MODE=false
export OPENAI_BASE_URL=https://aiapi.chocwell.com/v1
export OPENAI_API_KEY=your_api_key
# optional
export LLM_MODEL_NAME=qwen3-32b
export LLM_REASONING_SPLIT=true
```

`OPENAI_BASE_URL` / `OPENAI_API_KEY` are accepted as aliases of `LLM_API_BASE` / `LLM_API_KEY`.

## Offline Verification
When network is restricted and dependencies cannot be installed, you can still run workflow-level tests:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s backend/tests -p 'test_*.py' -v
```

Skill asset import has opt-in PostgreSQL integration coverage for the real
export -> import -> verified activation path. Run it when PostgreSQL is
available and the asset import flow changes:

```bash
SKILL_ASSET_IMPORT_PG_INTEGRATION=1 PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.integration.test_skill_asset_import_service -v
```

## Pi Agent Runtime V1

The Phase 6 runtime is packaged as the optional `agent-runtime` production
service. Product routing remains fail-closed on
`DEFAULT_AGENT_RUNTIME_FOR_NEW_SESSIONS=legacy`; enabling the infrastructure
does not migrate an existing Chat session or route new product traffic by
itself.

Production enablement requires the dedicated `agent_runtime_app` DSN secret,
the three independent service/grant keys, the role bootstrap, and the shared
network-namespace health gate. Build and delivery validation use:

```bash
scripts/validate_agent_runtime_offline_delivery.sh
ENV_FILE=.env.production scripts/bootstrap-agent-runtime-db-role.sh --ensure-schema
scripts/healthcheck.sh --env .env.production
```
