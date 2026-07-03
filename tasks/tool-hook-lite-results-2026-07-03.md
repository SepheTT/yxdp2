# Tool Hook Lite Results - 2026-07-03

## Baseline

- Branch: `feat/tool-hook-lite`
- Base: `967d37df merge: rich c3 fix pack v2`
- Tree equivalence before edits: `git diff --quiet 967d37df HEAD` passed on `main`
- Plan: `tasks/tool-hook-lite-plan-2026-07-03.md` v2

## Commits

1. `eaed8fb7 docs: record hook-lite v2 baseline`
2. `58fa3514 test: freeze tool observability golden fixtures`
3. `b1984600 feat: add optional observability hooks to ToolBuilder`
4. `e30af804 refactor: dispatch args redaction through ToolBuilder hooks`
5. `a019aba4 refactor: dispatch result trace redaction through ToolBuilder hooks`
6. `cd625701 refactor: dispatch runtime display through ToolBuilder hooks`
7. pending: Task 6 results/doc cleanup commit

## Task Results

### Task 0 - Baseline And Live-Code Recheck

- Verified base tree equality before edits.
- Rechecked active code anchors for args redaction, result preview redaction, progress display, event display payload, and required coverage raw args.
- Baseline regression passed:
  - `Ran 272 tests in 41.195s`
  - `OK (skipped=1)`
- Evidence file: `tasks/tool-hook-lite-baseline-2026-07-03.md`

### Task 1 - Golden Fixtures Before Production Edits

- Added `backend/tests/unit/test_tool_hook_golden.py`.
- Golden count: 50 cases.
- Covered args redaction, result preview redaction, started display, finished display, suffix suppression, and auto-bootstrap display inputs.
- Pre-production golden passed:
  - `Ran 7 tests`
  - `OK`
- `backend.tests.unit.test_deep_agent_runtime` passed:
  - `Ran 189 tests`
  - `OK`

### Task 2 - ToolBuilder Hook Fields

- Added optional hook fields to `ToolBuilder`:
  - `redact_args`
  - `redact_result`
  - `display_projection`
- Added corresponding hook tables and dispatch helpers on `RuntimeToolSet`.
- Focused tests passed:
  - `test_tool_registry`
  - `test_tool_runtime_registry_security`
  - `test_tool_runtime_schema_golden`
  - `test_tool_hook_golden`
  - `Ran 33 tests`
  - `OK`
- `backend.tests.unit.test_deep_agent_runtime` passed:
  - `Ran 189 tests`
  - `OK`

### Task 3 - Args Redaction Hooks

- Moved args observability redaction into ToolBuilder hooks for:
  - `write_file`
  - `execute_command`
  - `query_sqlite_readonly`
  - `create_rich_artifact`
  - `update_rich_document_draft`
- `_tool_args_for_observability` now delegates through `RuntimeToolSet`.
- Coverage still records raw args through `_record_required_coverage_event`.
- Focused tests passed:
  - `test_tool_hook_golden`
  - `test_tool_runtime_observability_redaction`
  - `test_tool_runtime_required_coverage`
  - `Ran 22 tests`
  - `OK`
- `backend.tests.unit.test_deep_agent_runtime` passed:
  - `Ran 189 tests`
  - `OK`

### Task 4 - Result Trace Preview Hooks

- Moved result trace preview redaction into ToolBuilder hooks for:
  - `read_case_context`
  - `search_skill_kb`
  - `web_fetch`
  - `web_search`
  - `query_sqlite_readonly`
  - `validate_json_schema`
  - `update_rich_document_draft`
- `_tool_result_preview_json` now delegates through `RuntimeToolSet`.
- Focused tests passed:
  - `test_tool_hook_golden`
  - `test_tool_runtime_observability_redaction`
  - `test_tool_runtime_case_context_trace_redaction`
  - `test_tool_runtime_network_tools`
  - `Ran 35 tests`
  - `OK`
- `backend.tests.unit.test_deep_agent_runtime` passed:
  - `Ran 189 tests`
  - `OK`

### Task 5 - Runtime Display Hooks

- Moved progress display projection into ToolBuilder hooks for:
  - sandbox tools
  - rich artifact tools
  - rich document draft tools
  - read case context
  - search skill KB
  - web fetch/search
  - file tools
  - orchestration tools
- Added `backend/app/services/tool_runtime/sandbox_tool_display.py`.
- `_tool_runtime_progress_display` and `_tool_runtime_event_display_payload` now delegate through `RuntimeToolSet`.
- `list_skills` suffix suppression is returned by its display hook and popped before returning event display payload.
- Focused tests passed:
  - `test_tool_hook_golden`
  - `test_tool_runtime_network_tools`
  - `test_tool_registry`
  - `test_deep_agent_runtime`
  - `Ran 226 tests`
  - `OK`
- `backend.tests.unit.test_deep_agent_runtime` passed separately:
  - `Ran 189 tests`
  - `OK`

### Task 6 - Final Validation

- Added ToolBuilder hook documentation.
- Removed golden-test old-signature fallback calls.
- Full focused backend regression passed:
  - `Ran 276 tests in 47.232s`
  - `OK (skipped=1)`
- Golden regression passed:
  - `Ran 7 tests in 0.016s`
  - `OK`
- `git diff --check` passed.
- Center helper special-case assertion passed:
  - `_tool_args_for_observability`
  - `_tool_result_preview_json`
  - `_tool_runtime_progress_display`
  - `_tool_runtime_event_display_payload`
- Runner old-call assertion passed:
  - no legacy two-argument calls remain for the migrated helper signatures.

### Final Review Fixup

- Restored `list_skills` suffix suppression to the baseline rule: `total is not None`.
  - Numeric totals still show `找到 N 个可用能力`.
  - Non-numeric totals suppress event suffix while keeping the default discovery display.
- Updated `_tool_runtime_event_display_payload` so returned display text comes through `_tool_runtime_progress_display(tool_set, ...)`.
- Added golden case:
  - `list_skills_string_total_suffix_suppressed`
  - payload: `{"ok": true, "total": "3"}`
  - expected: no completion suffix.
- Golden case count is now 51.
- Rerun evidence:
  - `backend.tests.unit.test_tool_hook_golden`
  - `Ran 7 tests in 0.017s`
  - `OK`
- Full focused backend regression rerun:
  - `Ran 276 tests in 46.274s`
  - `OK (skipped=1)`
- `git diff --check` passed.

## Scope Discipline

- No checkpoint E migration.
- No plugin framework.
- No redaction behavior changes.
- No registry authorization changes.
- No changes to evidence, medical, yibao, PPI, Chart-QC, sandbox permissions, or network gates.

## Final Status

Ready for PR.
