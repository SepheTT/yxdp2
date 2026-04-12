# Phase 6 Clinical Event MVP Closeout

Date: 2026-04-13
Status: complete

## Scope

Phase 6 was scoped as a bounded hardening pass on top of Phase 5+ `clinical_event` support.

Included:

1. Replace raw JSON authoring for `clinical_event` with a structured editor.
2. Harden runtime/constants around the `clinical_event` adapter.
3. Add smoke/regression coverage for the end-to-end `clinical_event` path.
4. Record the resulting closure state and remaining backlog.

Out of scope:

1. Multi-event routing trees or conditional trigger graphs.
2. Event-native orchestration beyond the current general/public run substrate.
3. Fully structured visual builder for complex trigger logic.

## Delivered

### 1. Structured `clinical_event` authoring

The chart workbench no longer relies on raw JSON textarea editing for event-mode skills.

Delivered changes:

- `frontend/src/components/chart-skill/ClinicalEventConfigPanel.tsx`
  - structured editor for:
    - `trigger_type`
    - `dispatch_mode`
    - `summary_field`
    - `supported_event_types`
    - `input_schema.fields`
  - reuses `SchemaEditor`
  - includes a live form preview
- `frontend/src/components/chart-skill/ChartSkillWorkbenchV2.tsx`
  - event mode now persists structured `event_trigger` / `input_schema`
  - save / validate still use the existing backend contract

### 2. Runtime hardening

`clinical_event` routing now reuses the canonical runtime adapter constant instead of scattered raw strings.

Delivered changes:

- `backend/app/services/launch_contract_service.py`
- `backend/app/services/general_task_service.py`
- `backend/app/services/skill_run_router_service.py`
- `backend/app/services/skill_run_service.py`
- `backend/app/services/clinical_method_bundle_service.py`

This keeps the event path aligned across:

- launch contract inference
- router scope resolution
- public run target resolution
- general engine acceptance
- bundle truth resolution

### 3. Coverage expansion

Delivered tests:

- `backend/tests/unit/test_clinical_method_bundle_service.py`
  - flat runtime bundle extraction
  - legacy event adapter marker
  - null authoring bundle fallback
- `backend/tests/unit/test_clinical_event_smoke.py`
  - create -> update -> validate -> publish -> public run -> general task path

## Validation

Focused backend suite:

```bash
FEATURE_MCP=false PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend \
python3 -m unittest \
  backend.tests.unit.test_clinical_method_bundle_service \
  backend.tests.unit.test_chart_studio_phase5 \
  backend.tests.unit.test_skill_runs_api \
  backend.tests.unit.test_skill_run_service \
  backend.tests.unit.test_general_engine \
  backend.tests.unit.test_launch_contract \
  backend.tests.unit.test_clinical_event_smoke -v
```

Result: `93` tests passed.

Additional checks:

- `python3 -m py_compile` on touched backend files: passed
- `git diff --check`: passed
- `frontend` typecheck:
  - no new Phase 6-specific errors observed
  - repo still has pre-existing missing test deps:
    - `jsdom`
    - `@testing-library/react`

## Remaining backlog

Non-blocking follow-ups:

1. If `event_trigger` evolves beyond the current flat structure, promote it from authoring-only convenience into a more explicit runtime schema surface.
2. Replace the current structured-but-generic trigger controls with a richer event trigger builder when conditional routing is introduced.
3. Add dedicated frontend tests for `ClinicalEventConfigPanel` and event-mode workbench state persistence.
4. Add a true integration/environment smoke in a deployed stack if clinical_event becomes externally exposed.

## Conclusion

Phase 6 closes the main gap left after Phase 5+:

- `clinical_event` is no longer only technically runnable
- it is now also authorable through a structured workflow
- and the route from authoring truth to runtime execution has explicit regression coverage

This is sufficient to treat the post-Phase-5 `clinical_event` path as a stable MVP baseline rather than an experimental branch.
