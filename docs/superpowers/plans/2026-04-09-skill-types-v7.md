# Skill Types V7 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement unified dual-entry (LaunchContract), standard import (Markdown DSL + JSON), and document output display for the platform skill system.


**Tech Stack:** FastAPI, Python 3.9+, Next.js 14.2, TypeScript, PostgreSQL, psycopg

**Spec:** `tasks/skill-types-implementation-plan.md` (v7)

---

## File Map

### New Files
- `backend/app/services/launch_contract_service.py` — LaunchContract inference logic
- `backend/tests/unit/test_launch_contract.py` — Unit tests for contract inference
- `backend/tests/unit/test_checkpoint_import.py` — Unit tests for import parsing & merge

### Modified Files
- `backend/app/services/skill_run_service.py:284-301` — Add `launch_contract` to run-config-v2 response
- `backend/app/api/v1/chart_studio.py` — Add `POST /{skill_id}/import-checkpoints` endpoint
- `backend/app/schemas/chart_studio.py` — Add `ImportCheckpointsRequest` Pydantic model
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
