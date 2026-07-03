# Rich/C3 修复包 v2 执行结果

Date: 2026-07-03
Completed at: 2026-07-03 21:43:55 CST
Branch: `fix/rich-c3-fix-pack-v2`
Base: `acb720d9bd983a4fdd8cea0436b85b090cfb07ab`
Plan: `tasks/rich-c3-fix-pack-plan-v2-2026-07-03.md`

## Summary

按 v2 plan 的 Task 0-5 顺序执行完成。每个实现 Task 均在本 Task 测试门通过后提交，最终全量回归通过。

本批次没有修改 registry / realm / schema / DB / SSE data part 类型。

## Task Results

### Task 0: Baseline And Fact Check

Status: passed

Evidence:
- Branch created from `acb720d9`: `fix/rich-c3-fix-pack-v2`
- Initial tree check: no diff from `acb720d9`
- Verified PR #370 and `acb720d9` completed items were already present and were not reimplemented:
  - Default Agent live preview terminal event wiring.
  - `hasSignal(parsed?.warnings)` / `hasSignal(parsed?.blocked)` activity parsing.
  - Prompt hand-written manifest fallback removal while retaining the manifest prohibition.
  - Storage guard baseline fix.
  - `TOOL_RUNTIME_VALIDATION_TOOLS_ENABLED=false` fail-closed default.

Baseline gates:
- Backend selected regression: passed.
- `frontend` `npm run test:artifacts`: passed.
- `frontend` `npx tsc --noEmit`: passed.
- `python3 tools/check_storage_guard.py`: passed.

Commit: none, verification only.

### Task 1: Live Preview Terminal States Are Monotonic

Status: passed

Commit: `64737bd4 fix: make live preview terminal states monotonic`

Files:
- `frontend/src/lib/liveArtifactPreview.ts`
- `frontend/src/lib/liveArtifactPreview.test.ts`

Result:
- `finalized`, `error`, and `cancelled` are absorbing preview states.
- Late `delta`, `finish`, `start`, and `snapshot` events no longer revive terminal previews or overwrite preserved content.
- Existing running-to-error and running-to-cancelled paths still work.

Task gate:
- `cd frontend && npx tsx src/lib/liveArtifactPreview.test.ts`: passed, 10 tests.
- `cd frontend && npm run test:artifacts`: passed.
- `cd frontend && npx tsc --noEmit`: passed.

### Task 2: Missing Finish Artifact And Empty Artifact Content Errors

Status: passed

Commit: `94e90501 fix: surface errors for missing finish artifactId and empty artifact content`

Files:
- `frontend/src/lib/liveArtifactPreview.ts`
- `frontend/src/lib/liveArtifactPreview.test.ts`
- `frontend/src/components/chat/artifact-panel-content.ts`
- `frontend/src/components/chat/artifact-panel-content.test.ts`
- `frontend/src/components/chat/ArtifactPanel.tsx`

Result:
- A `finish` event without a valid `artifactId` now moves a running preview to `error` and preserves `lastGoodContent`.
- Silent empty persisted artifact fetches are surfaced as an explicit user-facing load error.
- Empty persisted content no longer silently replaces an empty optimistic preview.

Task gate:
- `cd frontend && npx tsx src/lib/liveArtifactPreview.test.ts`: passed, 11 tests.
- `cd frontend && npx tsx src/components/chat/artifact-panel-content.test.ts`: passed, 4 tests.
- `cd frontend && npm run test:artifacts`: passed.
- `cd frontend && npx tsc --noEmit`: passed.

### Task 3: Raw Coverage Args And Redacted Observability Args

Status: passed

Commit: `91e6b694 fix: split coverage raw args from redacted observability args`

Files:
- `backend/app/services/tool_runtime/sandbox_tool_redaction.py`
- `backend/app/services/tool_runtime/file_tools.py`
- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/tests/unit/test_tool_runtime_observability_redaction.py`

Result:
- `_record_required_coverage_event` now records raw dispatch-time tool args for in-memory coverage matching.
- `_tool_args_for_observability` redacts durable/display observability args for:
  - `write_file`
  - `execute_command`
  - `query_sqlite_readonly`
- Coverage matching still sees raw content, while SSE started events, durable progress events, and trace/display previews receive redacted arguments.

Task gate:
- `PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest backend.tests.unit.test_tool_runtime_observability_redaction -v`: passed, 6 tests.
- `PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest backend.tests.unit.test_tool_runtime_file_tools -v`: passed, 8 tests, 1 skipped.
- `PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest backend.tests.unit.test_deep_agent_runtime -v`: passed, 189 tests.

### Task 4: search_skill_kb Trace Preview Redaction

Status: passed

Commit: `d919be5c fix: redact search_skill_kb chunk content in trace preview`

Files:
- `backend/app/services/tool_runtime/search_skill_kb_tool.py`
- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/tests/unit/test_tool_runtime_observability_redaction.py`

Result:
- `search_skill_kb` trace previews redact only `results[].content` into `{"chars": N}`.
- Short scalar fields remain visible for debugging and display:
  - `doc_title`
  - `page_no`
  - `score`
  - `evidence_token_id`
  - top-level `total`
- LLM messages still receive the raw `search_skill_kb` payload; redaction is limited to trace preview output.

Task gate:
- `PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest backend.tests.unit.test_tool_runtime_observability_redaction -v`: passed, 8 tests.
- `PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest backend.tests.unit.test_tool_runtime_host_search_kb backend.tests.unit.test_search_skill_kb_tool_builder -v`: passed, 13 tests.
- `PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner -v`: passed, 53 tests.

### Task 5: Final Regression And Result Record

Status: passed

Final gates:

Backend:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest \
  backend.tests.unit.test_tool_runtime_file_tools \
  backend.tests.unit.test_tool_runtime_network_tools \
  backend.tests.unit.test_tool_runtime_rich_artifact_tools \
  backend.tests.unit.test_tool_runtime_rich_document_draft_tools \
  backend.tests.unit.test_tool_runtime_registry_security \
  backend.tests.unit.test_rich_artifact_adoption_smoke \
  backend.tests.unit.test_rich_document_live_ux_smoke \
  backend.tests.unit.test_chat \
  backend.tests.unit.test_tool_runtime_observability_redaction -v
```

Result: passed, 157 tests, 1 skipped.

Frontend:

```bash
cd frontend && npm run test:artifacts
cd frontend && npx tsc --noEmit
```

Result: passed.

Storage guard:

```bash
python3 tools/check_storage_guard.py
```

Result: passed.

Commit: this document.

## Decisions Recorded

1. Validation tools remain fail-closed by default.
   - `TOOL_RUNTIME_VALIDATION_TOOLS_ENABLED=false` is retained.
   - This matches v2's accepted decision and the sqlite-like fail-closed posture.

2. PR #370 and `acb720d9` completed items were not reimplemented.
   - Live preview backend terminal event wiring.
   - Default Agent activity `hasSignal` parsing.
   - Prompt hand-written manifest fallback removal.
   - Storage guard baseline fix.
   - Validation tool env flag default.

3. Coverage and observability use separate feeds.
   - Coverage keeps raw in-memory dispatch args for required-check matching.
   - Durable/display observability paths use redacted args.

## Commit List

- `64737bd4 fix: make live preview terminal states monotonic`
- `94e90501 fix: surface errors for missing finish artifactId and empty artifact content`
- `91e6b694 fix: split coverage raw args from redacted observability args`
- `d919be5c fix: redact search_skill_kb chunk content in trace preview`
- `docs: record fix-pack v2 results`
