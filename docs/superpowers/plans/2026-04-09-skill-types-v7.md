# Skill Types V7 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement unified dual-entry (LaunchContract), standard import (Markdown DSL + JSON), and document output display for the platform skill system.

**Architecture:** Add `launch_contract` inference to skill metadata API, build a stateless import-checkpoints endpoint (preview/confirm) on chart-studio, propagate `rule_ref/reference/source` through the runtime finding pipeline, and wire `platform_document_outputs` into review detail.

**Tech Stack:** FastAPI, Python 3.9+, Next.js 14.2, TypeScript, PostgreSQL, psycopg

**Spec:** `tasks/skill-types-implementation-plan.md` (v7)

---

## File Map

### New Files
- `backend/app/services/launch_contract_service.py` — LaunchContract inference logic
- `backend/app/services/checkpoint_import_service.py` — Markdown DSL parser, JSON parser, preview/confirm logic
- `backend/tests/unit/test_launch_contract.py` — Unit tests for contract inference
- `backend/tests/unit/test_checkpoint_import.py` — Unit tests for import parsing & merge

### Modified Files
- `backend/app/services/skill_run_service.py:284-301` — Add `launch_contract` to run-config-v2 response
- `backend/app/api/v1/chart_studio.py` — Add `POST /{skill_id}/import-checkpoints` endpoint
- `backend/app/schemas/chart_studio.py` — Add `ImportCheckpointsRequest` Pydantic model
- `backend/app/graph/nodes/run_reasoning_units.py:704-719,977-1002` — Propagate rule_ref/reference/source in findings
- `backend/app/services/review_service.py:1731-1772,1965-2003` — Add platform_document_outputs + shared-safe
- `frontend/src/lib/api.ts:332-346,154-191` — Add LaunchContract type, extend ReviewDetail & SkillRunConfigV2
- `frontend/src/app/my-skills/page.tsx:67-159` — Route CTA by launch_contract.mode
- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx` — Render PlatformDocumentSection

---

### Task 1: LaunchContract inference service + tests

**Files:**
- Create: `backend/app/services/launch_contract_service.py`
- Create: `backend/tests/unit/test_launch_contract.py`

### Task 2: Wire LaunchContract into run-config-v2

**Files:**
- Modify: `backend/app/services/skill_run_service.py:284-301`

### Task 3: Frontend LaunchContract type + SkillCard routing

**Files:**
- Modify: `frontend/src/lib/api.ts`
- Modify: `frontend/src/app/my-skills/page.tsx:67-159`

### Task 4: Checkpoint import service — Markdown DSL parser + JSON parser + tests

**Files:**
- Create: `backend/app/services/checkpoint_import_service.py`
- Create: `backend/tests/unit/test_checkpoint_import.py`

### Task 5: Import-checkpoints API endpoint (preview + confirm)

**Files:**
- Modify: `backend/app/api/v1/chart_studio.py`
- Modify: `backend/app/schemas/chart_studio.py`

### Task 6: rule_ref/reference/source propagation in run_reasoning_units

**Files:**
- Modify: `backend/app/graph/nodes/run_reasoning_units.py`

### Task 7: platform_document_outputs in review detail + shared-safe

**Files:**
- Modify: `backend/app/services/review_service.py`
- Modify: `frontend/src/lib/api.ts`

### Task 8: Frontend — checkpoint display + document output section

**Files:**
- Modify: `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`

---

Execution: subagent-driven, task-by-task with commit per task.
