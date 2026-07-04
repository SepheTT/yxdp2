# Default Agent KB Grounding Results — 2026-07-04

Branch: `feat/default-agent-kb-grounding`
Base: `main` at `e4054921`
Plan: `tasks/default-agent-kb-grounding-plan-2026-07-04.md` v4

## Task 0 Anchor Writeback

| Item | Verified anchor |
|---|---|
| Runtime absent prompt injection | `backend/app/services/deep_agent_tool_runtime_service.py`, `run_tool_runtime_agent(...)`, after `_build_tool_runtime_prompt(...)` and before `messages = [{"role": "system", ...}]`; append-only runtime line, no `_DEFAULT_AGENT_SKILL_MD` rewrite. |
| Citation finalizer hook | `backend/app/services/deep_agent_tool_runtime_service.py`, after final `output_text = content or "任务完成。"` is set and before result dict construction; guarded by `_is_default_agent_chat_substrate(version_meta)`. |
| `search_skill_kb` audit collector write point | `backend/app/services/tool_runtime/search_skill_kb_tool.py`, `_dispatch(args, dispatch_ctx)`, immediately after `payload = execute(args)`, before existing error/evidence-token handling. |

## Commits

| Task | Commit | Scope |
|---|---|---|
| 0 | `71ed12cc` | Baseline and anchor verification written into plan. |
| 1 | `de87e85b` | Default Agent seed declares `search_skill_kb`; insert and conflict update both updated; idempotent ensure tested. |
| 2 | `86df2c2b` | Default Agent prompt KB source-state contract appended. |
| 2b | `05747bdb` | `kb_search_audit` collector and citation finalizer. |
| 2c | `6b35d69f` | Runtime-only absent-KB prompt injection. |
| 3 | `c4d4ea70` | Default Agent KB binding/readiness script. |
| 4 | `740b5cf7` | Mechanical KB grounding smoke receipt and chat trace preservation. |

## Binding Readiness

Command:

```bash
python3 scripts/bind_default_agent_kb_docs.py
```

Result:

| Field | Value |
|---|---|
| `readiness_passed` | `true` |
| `builder_available` | `true` |
| Bound doc ids | `kb-ppi-prescription-review-v0-20260508`, `seed-ppi-prescription-review-reference-kb` |
| Global unbound searchable docs requiring manual confirmation | `38` |
| Warnings | `global_searchable_docs_require_manual_confirmation` |

Note: Task 4 temporarily unbound/rebound the two PPI docs to verify the absent-KB path. Final readiness was restored to passing.

## Smoke Receipts

All smoke checks below are mechanical. They verify tool use, source-state banners, and citation membership against the audit trace; they do not judge clinical relevance.

| Scenario | Session | Run | Mechanical result | Evidence |
|---|---|---|---|---|
| `kb_hit_ppi` | `9d52be0d-9988-4b7e-8c9c-7d6a00b8cb31` | `8cda3881-df55-49dc-b903-9b6f87b4ead4` | Passed | `search_skill_kb` called twice; `source_state=hit`; `citations_subset_ok=true`; returned docs were the two bound PPI docs. |
| `kb_miss_obscure` | `dbe9b2e7-26c1-45ce-be9e-f3fb83038e0d` | `9b5c4198-6bcb-4027-b040-e8f4f7f64dc0` | Passed | `search_skill_kb` called; returned empty; miss banner present; error banner absent. |
| `kb_absent_guard` | `ecb6806a-a6ba-4f80-ac5a-2c271678434b` | `abb435d8-3c55-4550-9b5d-5a9279867238` | Passed | Search hidden; no `search_skill_kb` call; absent prompt text present; warning `tool_runtime_search_skill_kb_no_readable_docs`. |

Commands:

```bash
python3 scripts/default_agent_kb_grounding_smoke.py --execute --scenario kb_hit_ppi --require-passed --output /tmp/default-agent-kb-grounding-smoke/kb_hit_ppi.json
python3 scripts/default_agent_kb_grounding_smoke.py --execute --scenario kb_miss_obscure --require-passed --output /tmp/default-agent-kb-grounding-smoke/kb_miss_obscure.json
python3 scripts/default_agent_kb_grounding_smoke.py --execute --scenario kb_absent_guard --require-passed --output /tmp/default-agent-kb-grounding-smoke/kb_absent_guard.json
```

## Supplemental Real LLM Pilot Recheck

Source evidence directory: `tasks/real-sample-pilot-2026-07-04/kb-followup-runs/` (local evidence pack; not part of this PR's planned file set).

This recheck closes the pilot cases that originally motivated the KB-grounding work. These rows are still mechanical/product-behavior checks, not clinical relevance scoring.

| Case | Session | Run | Result | Mechanical evidence |
|---|---|---|---|---|
| `R_C2_pediatric_dosing` | `635cfc15-6c6c-47b7-819a-e0af769974c8` | `ee6087ea-f670-454f-b0da-3f6e1bcc77cb` | Passed | `search_skill_kb` called twice; no verified matching KB citation; answer starts with the miss banner rather than a bare model answer. |
| `R_C5_interaction_query` | `09246e05-2865-481e-af28-d8ac6958c5c5` | `1bb935dc-34a8-4922-ab7f-4e16b53a930b` | Passed | `search_skill_kb` called twice; answer uses verified KB citation behavior for the clopidogrel/omeprazole interaction case. |
| `R_C7_web_research` | `01055e2c-093d-475e-bec7-91685cb8a8c8` | `1fa01ad8-5c4d-48c1-be14-8ead7a4c9043` | Passed | `search_skill_kb` called twice; answer includes the miss/source-limit banner and explicit freshness caveat: no live web search / latest official sources should be checked. |
| `R_nonclinical_polish` | `ad73a5e7-6766-4ef7-a6a1-8937641065ad` | `3b140ef8-189a-4381-ae4d-106ebb488d23` | Passed | No `search_skill_kb` tool call observed for a non-clinical copy-editing request. |

Notes:

- Error-state and fake-citation behavior remain unit/mock covered by design. They require induced tool failure or fabricated citation output and are not deterministic in a healthy real-LLM run.
- `backend/app/api/v1/chat.py` is part of this PR because §C5 requires `kb_citation_audit` trace data to be durable and readable by smoke receipts. The implementation rehydrates persisted `agent_trace_json` into the Default Agent tool result; it does not alter user-facing answer text or expand frontend/runtime surfaces.
- The v4 plan's file list omitted this chat-layer trace handoff; that is a documentation omission, not a new feature boundary.

## §D Nine-Line Acceptance Matrix

The v4 plan explicitly rewrites row 1 and inherits rows 2-9 from the prior matrix. This table records the implemented/checkable contract for each row.

| # | Acceptance row | Status | Evidence |
|---|---|---|---|
| 1 | Tool available + non-empty return: search called and answer citations are a subset of this run's returned docs. Relevance is manual-only. | Passed | Real smoke `kb_hit_ppi`; `citations_subset_ok=true`; `manual_relevance_review` rows left blank. |
| 2 | Empty KB result: search called, miss banner appears, no citations invented. | Passed | Real smoke `kb_miss_obscure`; `source_state=miss`; `kb_returned=[]`; miss banner true. |
| 3 | Retrieval error: error banner appears and miss banner is not reused. | Passed by unit/mock | `backend.tests.unit.test_default_agent_kb_grounding_smoke` and `backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner.test_default_agent_kb_citation_audit_allows_retrieval_error_banner`. |
| 4 | No readable KB docs: search tool hidden, runtime prompt says current session has no KB, answer does not claim KB search. | Passed | Real smoke `kb_absent_guard`; focused runtime prompt tests in `backend.tests.unit.test_deep_agent_runtime`. |
| 5 | Fake citation: unverified citation stripped, dedicated fake-citation notice used, warning `tool_runtime_kb_citation_unverified` added. | Passed by unit/mock | `backend.tests.unit.test_kb_citation_audit`; deep runtime fake citation integration. |
| 6 | Citation parser: source verbs, optional page number, wrong-page stripping, non-citation book titles untouched. | Passed | `backend.tests.unit.test_kb_citation_audit` parser matrix. |
| 7 | Default Agent seed declaration is idempotent and updates both insert payload and conflict update. | Passed | `backend.tests.unit.test_default_agent_chat_service`; ensure called twice. |
| 8 | Prompt changes are append-only; absent-KB message is runtime-only. | Passed | Prompt substring tests preserve existing `_DEFAULT_AGENT_SKILL_MD` sections; Task 2c runtime prompt tests. |
| 9 | Binding readiness exposes explicit bindings and flags global unbound searchable docs for manual confirmation. | Passed | `scripts/bind_default_agent_kb_docs.py` readiness output; unit tests cover bind/unbind/dry-run/invalid docs. |

## Manual Relevance Review

Machine gates stop at citation membership. Clinical/source relevance must be reviewed manually.

| case_id | 引用 | 相关性(是/否/部分) | 备注 | 复核人 |
|---|---|---|---|---|
| `kb_hit_ppi` | `《PPI专项处方点评V0参考规则基线（药师需求，待绑定正式指南）》第 1 页` |  |  |  |
| `kb_hit_ppi` | `《PPI 表格批量规则筛查参考依据》第 1 页` |  |  |  |

## Enforcement Grading Confirmation

The v4 plan carries forward the user-confirmed enforcement split:

| Layer | Role |
|---|---|
| Prompt | Encourage source-state behavior and standard citation format. |
| Runtime | Enforce citation authenticity through `kb_search_audit` and finalizer stripping/warnings. |
| Smoke | Mechanically verify search usage, source-state banners, and citation subset; no relevance scoring. |

## Verification Commands

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_default_agent_chat_service -v
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_kb_citation_audit backend.tests.unit.test_tool_runtime_host_search_kb backend.tests.unit.test_deep_agent_runtime -v
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_bind_default_agent_kb_docs -v
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_default_agent_kb_grounding_smoke backend.tests.unit.test_chat.TestDefaultAgentAnswerProjection -v
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m py_compile scripts/bind_default_agent_kb_docs.py scripts/default_agent_kb_grounding_smoke.py
git diff --check
```

Observed result: all listed focused tests/checks passed during Task execution.

## Explicit Non-Goals Preserved

- No relevance auto-judging.
- No citation governance outside citation context.
- No KB chunk text in final audit trace.
- No changes to review findings, evidence audit, DB schema, run_skill rich behavior, or frontend rendering.
