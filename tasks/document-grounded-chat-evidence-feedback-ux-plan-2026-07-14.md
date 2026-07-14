# Document-Grounded Chat Evidence and Feedback UX Plan

**Date:** 2026-07-14  
**Status:** ready for review  
**Scope:** one implementation branch, one compact Chat UI upgrade  
**Mainline:** distilled document -> approved answer -> visible source evidence -> per-answer feedback

## 0. Goal

Make document-grounded Chat immediately understandable and correct the current feedback ambiguity.

For every assistant answer, the doctor must be able to distinguish:

1. the reviewed conclusion;
2. the original source evidence or unreviewed source locator;
3. the safety limitation;
4. feedback attached to that exact answer.

This is not a new product phase. It is the final presentation and feedback closure for the existing document Chat path.

## 1. Verified Problems

- The backend already persists a structured `document_grounded_answer`, but Chat renders only its flat Markdown text.
- Reviewed conclusions and verbatim evidence therefore look like one paragraph.
- Gap answers use a different loose layout even though they need the same visual hierarchy.
- Long evidence is truncated, so the user cannot inspect the complete source paragraph.
- The feedback controls are global at the bottom of the page and submit against `message_id="latest"`; the user cannot tell which answer is being reviewed.
- “Correct” is only local UI text. It is not durable or reversible.
- A negative report creates a remediation case, but the current UI cannot cancel or replace an accidental report.

## 2. Product Contract

### 2.1 Reviewed answer

Render a dedicated answer block:

- one compact header row: `已审核结论` plus `仅表示该文档的已审知识，不替代患者个体化临床判断`;
- the distilled conclusion as the primary readable text;
- a visually distinct `原文证据` area with document title, page, optional evidence level, and exact source text;
- short evidence is fully expanded by default;
- long evidence shows a useful preview plus `查看完整原文`.

### 2.2 Possible distillation gap

Use the same hierarchy, but make the trust boundary explicit:

- header: `可能存在蒸馏遗漏`;
- explanation: approved knowledge does not currently support a formal answer;
- evidence area label: `原文定位（待审核）`;
- raw source text is never presented as a reviewed conclusion or formal citation;
- provide the same complete-source inspection behavior.

### 2.3 Not found

- Show a restrained no-match state.
- Preserve `absence_proven=false` semantics: “未检索到” must not become “文档没有”.
- Keep the existing suggestion to rephrase or report a possible omission.
- Do not invent an evidence block when no source was found.

### 2.4 Complete source interaction

- Desktop: click or keyboard opens the complete source; hover may preview it but is never the only access path.
- Mobile: tap opens the complete source.
- Use a popover or sheet sized for reading, not a tooltip.
- The full text must wrap, scroll when necessary, and expose page/locator metadata.
- `Escape`, outside click, and an explicit close icon close the surface.
- If only the verified quote is available and the complete paragraph cannot be resolved, say so; never label a truncated excerpt as complete.

### 2.5 Per-answer feedback

Every document-grounded assistant message gets its own compact action row:

- copy;
- thumbs up;
- thumbs down.

Behavior:

- thumbs up persists confirmation for that exact assistant `message_id`;
- clicking the active thumb again cancels it;
- switching thumbs replaces the current reaction;
- thumbs down opens issue choices: `内容遗漏`, `引用不符`, `回答有误`, `超出文档`, plus an optional note;
- negative feedback is persisted only after submission;
- an existing negative report can be reopened and changed;
- cancelling or replacing a negative report dismisses its active remediation case without deleting audit history;
- no feedback action automatically edits, restages, approves, rejects, or redistills knowledge.

Remove the current global bottom feedback bar and remove the `latest` message shortcut from the UI path.

## 3. Implementation

### T0. Preserve structured answer data through history and streaming

- Extend the Chat UI message adapter/API type additively to expose `artifact_json.document_grounded_answer` only when it matches that exact assistant row. The adapter does not infer UI mode; the frontend consumes this field only when `documentMode=true`.
- Classify `document_grounded_answer` separately from renderable generic artifacts. Its presence alone must not set `hasArtifact=true`, open `ArtifactPanel`, or create an artifact action; genuine existing Chat artifacts retain their current behavior.
- Keep `answer_markdown` as a backward-compatible fallback for old messages and non-document Chat.
- When the existing live `document-grounded-answer` data part arrives, store a transient envelope containing its persisted backend `message_id` and payload for the current document turn. The latest assistant bubble may render from that envelope, but feedback/source API calls must use the envelope's backend ID, never the AI SDK client message ID.
- Clear the transient envelope when persisted history supplies the same backend message ID. Never fall back to visual order, `message.id` when it differs, or `"latest"`.
- After reload, use the persisted structured answer and persisted message ID; never infer feedback ownership from visual order or “latest”.
- Add explicit frontend types for the three answer statuses, citations, source refs, and raw matches.

### T1. Build one document-answer renderer

- Add a focused `DocumentGroundedAnswer` component used only when `documentMode=true` and valid structured data exists.
- Pass the existing `documentMode` prop from `ChatView` into `MessageBubble`; keep it false by default for every other caller.
- Render reviewed, gap, and not-found states according to section 2.
- Add a reusable evidence/source-locator component with compact metadata and complete-source affordance.
- Keep the visual design quiet and dense: one answer surface, no nested cards, no large pill buttons, and no duplicate disclaimer blocks.
- Preserve the normal Markdown renderer as the fallback path.
- Outside document mode, keep message adapter output and `MessageBubble` rendering behavior unchanged: no evidence component, document feedback controls, source request, or document-specific artifact state.

### T2. Add a narrowly scoped complete-source endpoint

- Render an approved source ref's verified `quote_text` directly from the persisted answer payload; do not make a network request merely to display text already present and hash-verified.
- Call the endpoint only when the user explicitly requests surrounding/full block context that is not present in the payload, or when raw/long source content was truncated or windowed.

Add an authenticated endpoint scoped to:

```text
session_id + assistant_message_id + source_key
```

The server must:

1. verify session ownership before resolving source data;
2. load the persisted assistant artifact and prove `source_key` belongs to that answer;
3. validate the pinned document version/context;
4. resolve only the approved source ref or raw structural block named by that answer;
5. recheck `quote_hash` or `raw_text_hash` and source/block identity;
6. return only the complete role-homogeneous source block surrounding that already-authorized ref/match when available;
7. return a bounded “complete paragraph unavailable” result otherwise.

The endpoint must never accept a filesystem path, arbitrary `run_dir`, or document-wide free-form locator. It must not write DB rows, local artifacts, logs containing source text, or committed reports.

### T3. Persist reversible per-message reactions

Add one narrow state table, `document_chat_message_feedback`, with a unique row per:

```text
chat_message_id + reported_by
```

Retain `chat_session_id` for ownership validation and indexed session lookup, but do not duplicate it in the uniqueness rule. Store only current reaction state, issue type/note, linked remediation case ID, status, and timestamps.

- Upsert thumbs-up directly.
- On submitted thumbs-down, create a normal `document_distillation_remediation_cases` row and link it.
- If the reporter changes the negative issue, dismiss the old case and create a replacement in the same transaction.
- If the reporter cancels or switches away from negative, mark the linked case `dismissed`; never delete it.
- Reject feedback for a user message, another session, another owner, or a non-document answer.
- Return current feedback state with session history so the UI survives reload.

### T4. Integrate message-local controls

- Pass the exact persisted assistant message ID and feedback state into each document answer renderer.
- Put copy/thumb controls directly beneath that answer, not in the page footer.
- Use lucide `Copy`, `ThumbsUp`, and `ThumbsDown` icons with tooltips and accessible labels.
- Show the issue picker only for the selected answer.
- Keep submitted state editable and cancellable; avoid irreversible “thank you” toasts that hide what was recorded.
- Prevent one answer’s open feedback editor or status from appearing under another answer.

## 4. Tests

### Backend

- Structured document answers survive history replay with their original assistant message IDs.
- Full-source lookup rejects wrong owner/session/message/source key, arbitrary paths, superseded context, and hash drift.
- Approved lookup returns only verified evidence; raw lookup remains labelled unreviewed.
- Thumbs-up, second-click cancel, thumbs switching, negative submit, negative edit, and negative cancel are idempotent and message-specific.
- Changing/cancelling negative feedback preserves audit history and never mutates knowledge items, capsules, reviews, rules, versions, or distillation artifacts.
- The legacy `message_id="latest"` route is not used by the new UI; explicit IDs are required for new feedback state operations.

### Frontend

- Ordinary Chat, default Agent Chat, Skill Chat, and file Chat render the same DOM/actions as before and never issue document source/feedback requests.
- A `document_grounded_answer` artifact does not set `hasArtifact`, open the generic ArtifactPanel, or create a generic artifact chip.
- The live answer uses the backend `message_id` from its data envelope for feedback/source calls; client IDs and `"latest"` are rejected as fallbacks.
- Reviewed conclusion, disclaimer, and source evidence are visually distinct.
- Gap answers use the same layout but cannot look approved.
- Short evidence is fully visible; long evidence opens the complete source by mouse, keyboard, and touch.
- Every document assistant answer has exactly one local copy/up/down action row; the global footer is absent.
- Feedback state persists after reload, can be cancelled, and never leaks to another message.
- Legacy messages without structured answer data still render safely as Markdown.

### Visual acceptance

- Verify the real anti-seizure Chat flow at desktop and mobile widths with screenshots.
- Check long Chinese text wrapping, popover/sheet bounds, focus order, keyboard dismissal, and no overlap with later messages or the composer.
- Confirm the two real examples: reviewed phenytoin cardiac-monitoring evidence and the pregnancy-related possible-gap answer.

## 5. Non-Goals

- No redistillation, prompt tuning, retrieval scoring, semantic embedding, or accuracy holdout.
- No document/version lifecycle, Skill binding, rule publication, or hard-finding changes.
- No PDF/OCR parser work and no arbitrary source-document browser.
- No new Chat page, landing page, large redesign, or global feedback dashboard.
- No automatic knowledge repair from feedback.

## 6. Exit

This work is complete when:

- conclusions and source evidence are unambiguously separated;
- complete source paragraphs can be inspected without exposing arbitrary files;
- reviewed and unreviewed evidence remain visibly different;
- feedback belongs to one exact assistant answer and can be changed or cancelled;
- negative feedback still enters the existing remediation workflow without automatically changing knowledge;
- desktop/mobile UI and focused backend/frontend tests pass.
