# JSON Parser Platform Follow-Up

Date: 2026-05-14
Repo: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`
Status: triaged backlog; chart-QC blocking parser path has landed and been validated
Owner: `@TBD-engineering`
Initial owner assignment due: 7 days after chart-QC S3 merge
Decision deadline: 30 days after chart-QC S3 merge

## Purpose

Stabilization S3 intentionally keeps JSON parse repair and diagnostics local to
chart-QC so that stuck chart-QC runs can be fixed without turning the PR into a
platform-wide parser migration.

This follow-up exists to prevent that local fix from becoming forgotten
technical debt. The chart-QC blocking path has now been closed: direct segment
fact extraction uses the shared chart-QC parser, has semantic retry metadata, and
is covered by the 2026-05-16 flow validation pack. The remaining decision is
whether non-chart-QC JSON boundaries should migrate to the same helper or remain
local parsers.

If the owner is still `@TBD-engineering` 7 days after S3 merge, escalate to the
release owner or method owner named in
`tasks/chart-qc-rule-compiler-rfc-2026-05-14.md` section 6.
If those RFC owners are still `@TBD-*` at escalation time, escalate to repo
CODEOWNERS or the user/PM who selected the Product-Hardening Cadence.

## Candidate Paths

Evaluate at least these paths:

- Chat/tool-call argument parsing:
  - `backend/app/services/general_task_service.py`
  - `backend/app/services/deep_agent_tool_runtime_service.py`
  - `backend/app/llm/chat_stream.py`
  - `backend/app/services/chat_message_adapter.py`
  - Current classification: `leave_as_is` for the chart-QC stabilization
    stream. Reopen as a separate chat/tool-call resilience task if there is a
    concrete stuck-run or malformed-tool-call incident.
- Report generation:
  - `backend/app/graph/nodes/generate_report.py`
  - `backend/app/llm/integration.py`
  - Current classification: `leave_as_is` for the chart-QC stabilization
    stream. Reopen as a report-generation hardening task if report JSON parsing
    becomes a current blocker.
- Segment fact extraction:
  - `backend/app/graph/nodes/extract_patient_facts.py`
  - `backend/app/llm/integration.py`
  - Status: `share_parser` landed in PR #279 for direct `extract_segment_facts`
    responses. Segment-level semantic retry and audit metadata landed later in
    the JSON stability hardening stream. The 2026-05-16 full-flow validation
    pack confirms retry metadata is queryable in `llm_call_audit` for the real
    uploaded PDF run.
  - Remaining classification: `leave_as_is` for `llm_extract_segment_facts` /
    `call_structured` unless a structured-output failure becomes a current
    incident; that path already has a different structured-output contract.

## Decision Questions

- Which call sites parse raw model text versus already structured
  `call_structured` output?
- Which failures can leave a run stuck, and which only degrade output quality?
- Which call sites need repair, and which need fail-closed diagnostics only?
- Can a shared helper preserve task-specific schema validation and evidence
  constraints?
- What regression smoke is required for chat/general skills, medication review,
  and chart-QC?

## Non-Goals

- Do not broaden chart-QC S3 scope.
- Do not invent or complete invalid JSON into clinical findings.
- Do not change evidence or guardrail semantics.

## Acceptance For Closing This Follow-Up

- Each candidate path is classified as `share_parser`, `local_parser`, or
  `leave_as_is`.
- `extract_segment_facts` direct raw-response parsing is classified as
  `share_parser` and implemented; do not reopen it unless a regression appears.
- Chat/tool-call and report-generation parser migration are explicitly backlog
  items, not blockers for the current chart-QC flow-validation PR.
- Any future implementation plan names tests and cross-skill smoke before code
  starts.
