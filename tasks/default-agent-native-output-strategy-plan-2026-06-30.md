# Default Agent Native Short Answer + Artifact Strategy Plan

Date: 2026-06-30
Status: Phase B draft for review after Phase A smoke
Scope: Default Agent output strategy only; no DB/schema/evidence/audit changes.

## 1. Problem

Default Agent can already run flexible multi-step tasks and produce rich outputs. After PR #344, the system can front-end/back-end project some long `default_agent` outputs into:

- short assistant answer in the chat bubble
- full content in a primary Artifact
- optional live auto-open when a visible Artifact entry exists

That projection is a safe fallback for eligible `__output__` text/markdown outputs, but it is still reactive and intentionally narrow. It does not rescue the case where the agent writes `/output/report.md` and also pastes the same full report into the final answer, because file artifacts create competing `artifacts[]` and the projection/suppression path stays conservative.

Phase A added the producer rule. Real smoke showed the rule is only half sufficient: the model now calls `write_file` and the `/output/*.md` file is collected as an Artifact, but it may still put the long table/report back into `general_runs.output`. Because file artifacts create competing `artifacts[]`, #344 projection intentionally does not short-write that assistant answer.

So the next improvement should not be primary auto-open yet. The immediate product problem is simpler: when the Default Agent has already produced a single durable `/output` markdown/text file, the assistant chat bubble should be short even if the model's final output redundantly includes the long body.

Concretely, Default Agent should natively choose the right output surface:

- chat answer: concise explanation, summary, next action, caveats
- artifact: complete table, long report, checklist, draft, extracted dataset, structured result

## 2. Current Code Facts

Default Agent substrate prompt:

- `backend/app/services/default_agent_chat_service.py`
- Phase A (#346) added `_DEFAULT_AGENT_SKILL_MD` output-surface rules.
- It explicitly asks the agent to call `write_file` before the final answer for long structured results and to avoid pasting the artifact body again.
- Real smoke proved this can trigger `write_file`, but it does not reliably keep `general_runs.output` short.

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
- Current #344 projection skips results with competing `artifacts[]`.
- Frontend primary candidate selection also excludes competing file artifacts.
- Auto-open is not a reachability guarantee; it only runs after a visible entry exists.
- History replay does not auto-open, but the entry remains visible.
- `ArtifactPanel` now keeps optimistic content if persisted hydrate returns empty text.

Phase A smoke facts:

- Long Markdown table smoke wrote `/output/常见药品列表.md` successfully.
- Runtime collected one file artifact: `art_b12c995e329e4abd`, `content_type=markdown`, `previewable=true`, `editable=true`.
- Artifact content API returned the markdown content.
- History replay exposed the artifact in the session artifact list.
- Assistant chat text was still long: persisted assistant `content_len=2000`.
- No `answer_projection` was added because `tool_result.artifacts[]` was non-empty.
- Short factual answer smoke stayed direct chat with no artifact.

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
- Phase B should enforce the short chat answer when the file artifact already exists and is reachable.
- Phase C can add primary panel/auto-open affordance later if the file entry is not visually strong enough.

## 4. Non-Goals

Do not do these in this phase:

- Do not add persisted `blocks` schema.
- Do not introduce semantic block types such as `summary`, `evidence`, `table`.
- Do not change clinical finding/evidence/guardrail logic.
- Do not require every answer to become an artifact.
- Do not parse arbitrary prose/table content in the frontend.
- Do not auto-open multiple artifacts.
- Do not make run_skill behavior depend on Default Agent-specific rules.
- Do not hide warnings, errors, cancellation notices, or failed artifact writes.
- Do not mutate the complete `tool_result.output`; Phase B may only change the assistant chat summary/projection metadata.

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
- model should attempt a short final assistant answer
- Phase B enforces short assistant text only when the guarded file-backed projection conditions pass
- the chat card exposes the produced file/artifact
- the file remains reachable on history replay
- if file writing fails, the full answer remains visible in chat and the failure is mentioned

### Phase B: File-Backed Output Projection Guard

Change:

- Extend the Default Agent answer projection path so a single reachable `/output/*.md|*.txt` file can short-write the assistant chat answer even when `tool_result.artifacts[]` is non-empty.
- Candidate location: `backend/app/api/v1/chat.py` around `_handle_default_agent_turn(...)`, after `bridge_run_artifacts_to_session(...)` attaches `artifact_metas` and before `tool_result_json` / assistant summary are persisted.

Why this is the next step:

- Phase A smoke proved the file-backed artifact path works.
- The remaining failure is duplicated long chat text, not missing artifact creation.
- Current #344 projection intentionally skips `artifacts[]`, so file-backed Default Agent outputs need their own conservative projection guard.
- Frontend auto-open is premature until the chat bubble is short and the artifact entry is known reachable.

Projection behavior:

- Do not mutate `tool_result_data["output"]`; keep the complete model/runtime output for debug and replay context.
- Only replace the persisted assistant text/streamed final text with a short summary.
- Add projection metadata to `tool_result_data`: `answer_projection.mode = "file_summary_plus_artifact"`.
- Set `answer_projection.auto_open = false` or omit `auto_open`; Phase B must not create an auto-open signal.
- Do not set `answer_projection.primary_artifact` for `file_summary_plus_artifact`; Phase B is not a frontend primary-artifact signal.
- Do not suppress or rewrite frontend blocks in Phase B.
- Helper inputs must include the run result/status context, not only `user_visible_output`, `tool_result_data`, and `artifact_metas`.
- The helper must be able to reject `status != "success"`, non-empty `error_text`, warnings, bridge failure, empty artifact content, and artifact content that is too short to plausibly carry the long result being short-written.

Minimum conditions before short-writing a file-backed Default Agent output:

- `default_agent` only
- current tool result has exactly one user-visible file artifact in `tool_result_data["artifacts"]`
- bridge returned exactly one `artifact_metas[]` item for the current Default Agent run
- meta has `source_type == "job_run"`, non-empty `artifact_id`, and `content_type in {"markdown", "text"}`
- file artifact path/name has a text-like extension limited to `.md`, `.markdown`, or `.txt`
- output is long enough to need projection, using the same rough threshold family as #344: length >= 1200 or line count >= 18
- no warnings
- no runtime error / cancellation / failed artifact write
- no multiple files, child artifacts, stored HTML/SVG, or other competing generated artifacts in the current Default Agent tool result
- the helper queries the artifact row by `artifact_id` and verifies:
  - `session_id` matches the current chat session
  - `source_run_id` matches the current Default Agent run
  - `source_artifact_path` matches the single file's effective artifact path, using `tool_result_data["artifacts"][0].path || tool_result_data["artifacts"][0].name`
  - `previewable == true`
  - row `content_type in {"markdown", "text"}`
  - current-version content resolves through existing `resolve_content(...)`
  - resolved artifact content is itself substantial enough to carry the projected result, using the same threshold family as the output: length >= 1200 or non-empty line count >= 18
  - resolved artifact content is not merely a short placeholder/title/summary while the long body only exists in `tool_result_data["output"]`

Short assistant text shape:

```text
已生成完整结果，已保存为 Artifact：<filename>。

你可以在会话文件中查看或下载完整内容。
```

Use a fixed template plus filename and optional line/character counts. Do not reuse arbitrary original prose, parse tables, or try to semantically summarize arbitrary prose.

If a manifest is introduced later, exclude the manifest itself from user-visible artifact counts. The manifest may identify a primary result but must not be treated as the primary user-visible result.

Why:

- We do not need a new producer protocol to fix the observed failure.
- The runtime already produced the durable file and bridge already produced the artifact meta.
- The projection guard is a read-model/output-surface correction, not a schema or evidence/audit change.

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

## 8. Recommended Next PR

Phase A is already merged as PR #346.

Keep the Phase B PR small:

Files:

- `backend/app/api/v1/chat.py`
- `backend/tests/unit/test_chat.py`
- this plan file if the reviewed plan is checked in with the PR

Implementation:

- Add a conservative helper for file-backed Default Agent answer projection.
- Call it from `_handle_default_agent_turn(...)` after `bridge_run_artifacts_to_session(...)` has attached artifact metas.
- Pass explicit run context into the helper, including `run_status`, `error_text`, `session_id`, `run_id`, and a DB connection or resolver capable of validating artifact reachability.
- Keep `tool_result_data["output"]` complete.
- Short-write only the assistant text / streamed final answer.
- Add or extend `answer_projection` metadata for observability.

No frontend change.
No new schema.
No auto-open change.
No manifest.
No suppression.
No run_skill behavior change.
No evidence/audit change.

Reason:

- The smoke-proven failure is backend answer projection for file-backed Default Agent results.
- Solving that first gives the largest UX improvement with the smallest blast radius.

## 9. Smoke Matrix

Phase A smoke result:

- Long Markdown table: `write_file` succeeded, `/output/常见药品列表.md` collected, artifact reachable, but assistant text remained a long truncated table.
- Short factual answer: direct chat answer, no artifact.

Run after Phase B:

1. Long Markdown table
   - Prompt: "列出40个常见药品，按 Markdown 表格输出..."
   - Expected: full table in `/output/*.md`, short chat answer, file/artifact entry visible.
   - Regression target: assistant text should no longer be the 2000-character truncated table.

2. Long report
   - Prompt: "生成一份某药品领域调研报告，包含背景、分类、风险、建议..."
   - Expected: report file, short chat answer, no full report pasted into chat.

3. Short factual answer
   - Prompt: "阿莫西林是什么？"
   - Expected: direct chat answer, no artifact required.

4. Multiple output files
   - Prompt: "生成一个 Markdown 报告和一个 CSV 清单。"
   - Expected: no file-backed projection, no unsafe single primary assumption, all content remains reachable.

5. Write failure fallback
   - Simulate or mock file write failure if practical.
   - Expected: full answer remains visible in chat.

6. File written but final answer still duplicates full body
   - Prompt or monkeypatch to force `/output/*.md` plus long final answer.
   - Expected after Phase B: assistant chat text is short only if the single-file guard passes; complete file remains reachable.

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

Backend unit tests for Phase B:

- Existing `project_default_agent_answer(...)` tests for `__output__` text/markdown stay unchanged.
- Add a file-backed projection case:
  - `tool_name/default_agent` payload has one `.md` or `.txt` `artifacts[]` file and one matching job_run markdown/text meta.
  - output is long.
  - artifact row matches session/run/effective path, is previewable, and `resolve_content(...)` returns substantial content.
  - result is projected to short assistant text.
  - `tool_result_data["output"]` is unchanged.
  - `answer_projection.mode == "file_summary_plus_artifact"`.
  - `answer_projection.auto_open` is false or absent.
  - `answer_projection.primary_artifact` is absent.
- Add negative cases:
  - multiple artifacts -> no projection
  - missing meta -> no projection
  - non-job_run meta -> no projection
  - path/meta mismatch -> no projection
  - artifact row missing -> no projection
  - non-previewable artifact row -> no projection
  - resolved content empty -> no projection
  - output long but resolved artifact content is short/placeholder -> no projection
  - html/pdf/csv/code/binary file -> no projection
  - warnings -> no projection
  - short output -> no projection
  - failed/cancelled/error output -> no projection

Optional later tests:

- If Phase C adds frontend behavior, test:
  - single file entry display remains visible
  - no auto-open on replay
  - no run_skill auto-open expansion

Frontend tests:

- No new frontend tests in Phase B unless frontend code changes.
- If Phase C happens, add tests near `messageBlocks.test.ts` and `run-skill-artifacts.test.ts`.

## 11. Risks

Risk: prompt-only instruction may not reliably stop long final answers.

Mitigation:

- Keep PR #344 projection fallback for eligible `__output__` text/markdown outputs.
- Phase A smoke already confirmed this risk for file-backed output.
- Add Phase B file-backed projection guard.

Risk: agent writes artifact and also pastes full content.

Mitigation:

- Do not claim Phase A fixed this for file-backed artifacts.
- Phase B short-writes only after a single reachable file artifact exists.
- Keep complete `tool_result.output` unchanged.

Risk: Phase B hides content that is not present in the generated file.

Mitigation:

- Do not project if warnings/errors/cancel/failure markers are present.
- Do not project multi-file or ambiguous outputs.
- Verify artifact row/session/run/path and resolve substantial artifact content before projection.
- Use a fixed short answer that points to the Artifact rather than inventing a semantic summary.
- Preserve the complete raw output in `tool_result_data["output"]`.

Risk: file-backed artifacts do not auto-open like primary text artifacts.

Mitigation:

- Treat as acceptable after Phase B if the chat bubble is short and the file entry is visible.
- Add Phase C only if product experience still needs panel/auto-open polish.

Risk: over-broad HTML artifact behavior.

Mitigation:

- Keep HTML out of native auto-open until panel support is explicit.
- Prefer Markdown or text for ordinary long tables, reports, plans, and lists.

## 12. Review Questions

1. Is Phase B correctly scoped as backend answer projection rather than frontend polish?
2. Are the single-file conditions strict enough to avoid hiding ambiguous/multi-file content?
3. Is `answer_projection.mode = "file_summary_plus_artifact"` plus `auto_open` false/absent the right observability shape?
4. Is preserving full `tool_result.output` enough for debug/replay, or should Phase B also store a short `projected_assistant_text` field?

## 13. Recommendation

Do Phase B next.

Phase A is merged and proved that Default Agent can write `/output` files, but smoke also proved prompt-only discipline does not reliably keep chat short. The next smallest useful change is a conservative backend projection guard for single file-backed Default Agent outputs.

Do not start Phase C until Phase B smoke confirms:

- assistant text is short,
- the generated file artifact remains visible,
- history replay remains reachable,
- no warning/error/multi-file case is hidden.
