# Default Agent Native Short Answer + Artifact Strategy Plan

Date: 2026-06-30
Status: Draft for review
Scope: Default Agent output strategy only; no DB/schema/evidence/audit changes.

## 1. Problem

Default Agent can already run flexible multi-step tasks and produce rich outputs. After PR #344, the system can front-end/back-end project some long `default_agent` outputs into:

- short assistant answer in the chat bubble
- full content in a primary Artifact
- optional live auto-open when a visible Artifact entry exists

That projection is a safe fallback for eligible `__output__` text/markdown outputs, but it is still reactive and intentionally narrow. It does not rescue the case where the agent writes `/output/report.md` and also pastes the same full report into the final answer, because file artifacts create competing `artifacts[]` and the projection/suppression path stays conservative.

So the next improvement should not assume the platform will always clean up duplicated long content after the fact. The producer itself needs a clearer rule: when the result is a durable object, write the object to `/output` and keep the chat answer short.

Concretely, Default Agent should natively choose the right output surface:

- chat answer: concise explanation, summary, next action, caveats
- artifact: complete table, long report, checklist, draft, extracted dataset, structured result

## 2. Current Code Facts

Default Agent substrate prompt:

- `backend/app/services/default_agent_chat_service.py`
- `_DEFAULT_AGENT_SKILL_MD` tells the agent to "produce a clear final answer or artifact".
- It does not define when to create an artifact, what path to use, or how final chat text should relate to `/output` files.

Default Agent turn handling:

- `backend/app/api/v1/chat.py`
- `_handle_default_agent_turn(...)` runs the hidden Default Agent via `run_skill_sync(...)`.
- It loads `general_runs.output` into `user_visible_output`.
- It calls `build_skill_tool_result("Default Agent", result)`.
- It bridges artifacts through `bridge_run_artifacts_to_session(...)`.
- It calls `project_default_agent_answer(...)` after `artifact_metas` are attached.

Artifact indexing:

- `backend/app/services/chat_inline_artifact_service.py`
- `bridge_run_artifacts_to_session(...)` indexes `/output` files and substantial `output` text.
- If a file artifact exists, the bridge avoids double-indexing the same result as `__output__`.
- `build_skill_tool_result(...)` can surface stored HTML/SVG, markdown, text, and output metadata.

Frontend visibility:

- `frontend/src/lib/run-skill-artifacts.ts`
- `frontend/src/lib/messageBlocks.ts`
- `frontend/src/components/chat/ChatView.tsx`
- Current safe visible-entry cases include text/markdown primary output, stored HTML/SVG, and panel-capable tool results.
- Plain `/output/*.md` file artifacts are visible as file/download artifacts, but they do not automatically become the same primary panel entry as long `__output__` markdown/text.

Important recent guardrails:

- Projection only supports openable content types: `markdown` and `text`.
- Projection skips results with competing `artifacts[]`.
- Frontend primary candidate selection also excludes competing file artifacts.
- Auto-open is not a reachability guarantee; it only runs after a visible entry exists.
- History replay does not auto-open, but the entry remains visible.
- `ArtifactPanel` now keeps optimistic content if persisted hydrate returns empty text.

## 3. Desired Behavior

For tasks where the natural answer is long or structured, Default Agent should produce:

1. A durable artifact under `/output`.
2. A short final chat answer that references the artifact.
3. In a later phase, a machine-readable or deterministic signal that the produced artifact is the primary result.

Example user request:

> 列出40个常见药品，按 Markdown 表格输出。

Target output:

- `/output/medications.md` contains the complete table.
- chat bubble says: "已生成完整药品表，共 40 条，已保存为 Artifact。你可以在会话文件中查看或下载。"
- Phase A success is file visibility plus short chat answer, not auto-open.
- Phase B/C can add a primary signal and panel/auto-open affordance after real smoke proves the producer pattern.

## 4. Non-Goals

Do not do these in this phase:

- Do not add persisted `blocks` schema.
- Do not introduce semantic block types such as `summary`, `evidence`, `table`.
- Do not change clinical finding/evidence/guardrail logic.
- Do not require every answer to become an artifact.
- Do not parse arbitrary prose/table content in the frontend.
- Do not auto-open multiple artifacts.
- Do not make run_skill behavior depend on Default Agent-specific rules.

## 5. First-Principles Rule

The producer should choose Artifact when the output has product-object behavior.

Artifact-worthy content:

- long tables
- reports
- drafts intended for reuse
- structured lists over a threshold
- generated files
- content the user may want to inspect, copy, download, edit, or revisit

Chat-bubble content:

- short answers
- explanation of what was generated
- key summary
- next step
- warnings or limitations

If the producer is unsure, prefer full chat output over hiding content behind an uncertain artifact. Content reachability is more important than tidiness.

## 6. Proposed Output Contract

Default Agent should follow a simple convention rather than a new schema:

When creating a primary long result:

1. Write the full result to `/output/<descriptive-name>.<ext>`.
2. Keep the final answer short.
3. Mention the file/artifact in the final answer.

Recommended file types:

- markdown: `.md` for tables, reports, notes, plans
- text: `.txt` for plain lists or logs
- html: only when the user explicitly asks for interactive/web/document-like HTML and existing panel rules support it

Default to `.md` or `.txt` for ordinary long tables, reports, plans, and lists. Do not turn normal structured text into HTML just to make it feel richer.

Preferred final answer shape:

```text
已生成 <result description>，共 <N> 条/行，已保存为 Artifact。

简要说明：<1-3 bullets or one sentence>
```

Do not paste the full long table/report into the final answer if it has already been written to `/output`.

## 7. Phase Plan

### Phase A: Prompt-Only Producer Discipline

Change:

- Update `_DEFAULT_AGENT_SKILL_MD` in `backend/app/services/default_agent_chat_service.py`.

Add explicit rules:

- For long tables/reports/lists, write full content to `/output`.
- Use a soft threshold: outputs roughly over 15 lines or 1200 characters should usually become `/output/*.md` or `/output/*.txt`.
- Name the mechanism explicitly in the prompt: call `write_file` before the final answer; do not rely on final-answer projection to create an Artifact.
- Use short final answers for artifact-backed outputs.
- Prefer markdown files for readable structured content.
- Do not duplicate the full artifact body in the chat final answer.
- If writing a file fails, do not repeatedly retry `write_file`; fall back to full chat answer and say the artifact write failed.

Why first:

- Lowest risk.
- No backend protocol changes.
- Directly improves producer behavior.
- Existing bridge already indexes `/output` files.

Expected limitation:

- Model compliance may vary.
- PR #344 fallback remains useful for eligible `__output__` text/markdown outputs.
- PR #344 does not suppress or auto-open the duplicate case where the agent writes `/output/*` and still pastes the full body into final chat.
- Phase A must be treated as a best-effort producer discipline experiment, not as a guaranteed UI de-duplication layer.

Phase A does not promise:

- live auto-open
- primary panel entry parity for file-backed artifacts
- suppression of duplicated final answers when `artifacts[]` is non-empty
- frontend guessing about which file is "primary"

Phase A success criteria:

- long result is written to `/output/*.md` or `/output/*.txt`
- final assistant answer is short
- the chat card exposes the produced file/artifact
- the file remains reachable on history replay
- if file writing fails, the full answer remains visible in chat and the failure is mentioned

### Phase B: Lightweight Primary Artifact Signal

Change:

- Extend the runtime/tool result path only if Phase A smoke shows duplicated final answers or ambiguous primary file behavior.
- Candidate location: `backend/app/api/v1/chat.py` around `_handle_default_agent_turn(...)`.

Possible signal:

- If exactly one `/output` file is generated and final answer is short, mark it as primary.
- If the agent writes a small manifest such as `/output/.default-agent-result.json`, consume it.

Preferred first implementation:

- Avoid manifest unless needed.
- Use deterministic metadata only; do not infer primary status from prose.
- Keep no new DB column.

Minimum conditions before treating a file artifact as producer-selected primary:

- `default_agent` only
- exactly one persisted job_run artifact produced by the current default_agent parent run/tool result
- exactly one user-visible file artifact produced by the current default_agent parent run/tool result
- content type is `markdown` or `text`
- final answer is short
- no warnings
- no child/competing artifacts in the current default_agent parent run/tool result
- artifact content is resolvable or previewable
- a visible entry can be generated before any auto-open or suppression happens

If a manifest is introduced later, exclude the manifest itself from user-visible artifact counts. The manifest may identify a primary result but must not be treated as the primary user-visible result.

Why:

- We should not add a new producer protocol until prompt-only output proves insufficient.

### Phase C: Frontend Polish For File-Backed Primary Results

Change only if needed after Phase A/B:

- Ensure a single primary file-backed result has the same visible-entry and optional auto-open affordance as primary text output.
- Candidate files:
  - `frontend/src/lib/run-skill-artifacts.ts`
  - `frontend/src/lib/messageBlocks.ts`
  - `frontend/src/components/chat/ChatView.tsx`

Constraints:

- Must not auto-open multiple artifacts.
- Must not hide assistant text unless a visible entry exists.
- Must not change run_skill auto-open behavior unless explicitly intended.
- Must not treat a file download strip as proof that full content is panel-previewable unless the content path is actually openable.

## 8. Recommended First PR

Keep the first PR very small:

Files:

- `backend/app/services/default_agent_chat_service.py`
- `backend/tests/unit/test_default_agent_chat_service.py` or existing suitable test file

Implementation:

- Update Default Agent prompt with native artifact-surface rules.
- Add a test that verifies the bootstrapped `SKILL.md` contains the core artifact rules.

No frontend change in first PR.
No new schema.
No auto-open change.
No projection change.
No reliance on PR #344 to clean up file-backed duplicate final answers.

Reason:

- PR #344/#345 already provide the safe fallback for eligible `__output__` text/markdown results.
- The first native-output step should only steer the producer.

## 9. Smoke Matrix

Run after Phase A:

1. Long Markdown table
   - Prompt: "列出40个常见药品，按 Markdown 表格输出..."
   - Expected: full table in `/output/*.md`, short chat answer, file/artifact entry visible.

2. Long report
   - Prompt: "生成一份某药品领域调研报告，包含背景、分类、风险、建议..."
   - Expected: report file, short chat answer, no full report pasted into chat.

3. Short factual answer
   - Prompt: "阿莫西林是什么？"
   - Expected: direct chat answer, no artifact required.

4. Multiple output files
   - Prompt: "生成一个 Markdown 报告和一个 CSV 清单。"
   - Expected: no unsafe single primary assumption unless the agent clearly identifies one.

5. Write failure fallback
   - Simulate or mock file write failure if practical.
   - Expected: full answer remains visible in chat.

6. File written but final answer still duplicates full body
   - Prompt or monkeypatch to force `/output/*.md` plus long final answer.
   - Expected in current system: no suppression and no auto-open; record as Phase B input, not as a Phase A success.

7. History replay reachability
   - Reload the session after a file-backed long result.
   - Expected: short answer remains, file entry remains reachable, no replay auto-open requirement.

Record these fields for every smoke:

- `assistant_text_len`
- `general_runs.output_len`
- `tool_result.artifacts[]`
- `tool_result.artifact_metas[]`
- whether assistant text duplicates full content
- whether the file/artifact entry is visible
- whether history replay still exposes the content

## 10. Tests

Backend unit tests:

- Default Agent prompt contains artifact-surface instructions.
- Bootstrap returns updated `logic_notes`.
- Bootstrap writes updated `SKILL.md` to bundle path.
- Existing `project_default_agent_answer(...)` tests remain unchanged.
- Add or preserve a test showing `project_default_agent_answer(...)` does not project when `artifacts[]` is non-empty.
- Prompt/bootstrap test should cover the write-file failure rule: if writing `/output` fails, the agent must keep the full content visible in chat and mention the failure.
- Unit tests only prove the prompt/bootstrap contract. If a write-failure runtime smoke cannot be automated in the first PR, record the reason and keep the prompt assertion as the minimum coverage.

Optional later tests:

- If manifest/primary signal is added, test:
  - single primary artifact accepted
  - multiple artifacts not auto-opened
  - missing artifact does not short-write
  - warnings do not disappear

Frontend tests:

- No new frontend tests in Phase A.
- If Phase C happens, add tests near `messageBlocks.test.ts` and `run-skill-artifacts.test.ts`.

## 11. Risks

Risk: prompt-only instruction may not reliably stop long final answers.

Mitigation:

- Keep PR #344 projection fallback for eligible `__output__` text/markdown outputs.
- Measure with real smoke before adding protocol.

Risk: agent writes artifact and also pastes full content.

Mitigation:

- Do not claim Phase A fixed this for file-backed artifacts.
- Treat the current expected result as visible duplication, then use the smoke as evidence for Phase B.
- Add examples in prompt.

Risk: file-backed artifacts do not auto-open like primary text artifacts.

Mitigation:

- Treat as acceptable after Phase A if visible entry exists.
- Add Phase C only if product experience needs it.

Risk: over-broad HTML artifact behavior.

Mitigation:

- Keep HTML out of native auto-open until panel support is explicit.
- Prefer Markdown or text for ordinary long tables, reports, plans, and lists.

## 12. Review Questions

1. Is prompt-only Phase A enough for the first native-output PR?
2. Should the first PR require `/output` files, or only recommend them?
3. If Phase A still duplicates file-backed content, should Phase B add deterministic single-file primary inference or a tiny manifest?
4. Should file-backed primary artifacts get a panel entry before live auto-open is considered?
5. What threshold should the prompt use for "long"?
   - Proposed: "long table/report/list, roughly more than 15 rows or 1200 characters."

## 13. Recommendation

Do Phase A first.

It gives the Default Agent an explicit native output discipline without pretending frontend/backend fallback can fix every duplicated file-backed result. If smoke shows the model still duplicates content too often, add Phase B after reviewing real failures and only with deterministic primary-file conditions.
