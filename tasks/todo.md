# Deep Agents + llm-sandbox Runtime

## Phase 1: DB + Model
- [ ] `skill_versions` add `runtime_mode`, `agent_policy_json`, `runtime_status`, `runtime_error_text`
- [ ] `general_runs` add `runtime_mode`, `sandbox_session_id`, `bound_files_snapshot_json`, `caller_is_admin`, `agent_trace_json`, `output_artifacts_json`, `error_stage`
- [ ] Migrations in `init_pg_tables`

## Phase 2: Schemas
- [ ] `CreateSkillVersionRequest` add `runtime_mode`, `agent_policy`
- [ ] `GeneralTaskRequest` add `safe_mode`
- [ ] `GeneralTaskDetailResponse` add new fields

## Phase 3: Config
- [ ] Add `sandbox_image`, `sandbox_staged_dir`, `sandbox_timeout_seconds`

## Phase 4: Skill Service
- [ ] `create_skill_version` handle `runtime_mode` + `agent_policy_json`
- [ ] `publish_version` add deep_agent preflight
- [ ] New `revalidate_version` function
- [ ] Enforce `medical_strict` cannot use `deep_agent`

## Phase 5: General Task Service
- [ ] Runtime dispatch + safe_mode + bound files snapshot
- [ ] Filter `runtime_status=failed` from list/resolve
- [ ] Sync `run_skill` audit record

## Phase 6: Agent Runtime Service
- [ ] `general_agent_runtime_service.py`
- [ ] `sandbox_backend_adapter.py`
- [ ] Bound file resolution + host temp dir + janitor

## Phase 7: API Routes + Chat Tools
- [ ] `PUT /skills/{id}/versions/{vid}/revalidate`
- [ ] Chat tools: filter failed, support deep_agent

## Phase 8: Tests
- [ ] Comprehensive test coverage per spec
