# C3-full Minimal Live Artifact Plan

Date: 2026-07-03

## Decision

Do not start with generic artifact streaming. Start with one supported live surface:

- **Primary target:** `document.v1`
- **Deferred:** `table.v1` row streaming, `chart.v1` point streaming, `file.v1` download progress

Reason: document streaming has the clearest user value, the lowest renderer complexity, and the safest fallback path. The current system already has final `document.v1` artifacts, fallback markdown files, result cards, and rich panel rendering. C3-full should extend that path instead of inventing a parallel live surface.

## Goal

When Default Agent is producing a long readable report, the Artifact panel can open during the run, show the document being drafted, and then switch to the persisted artifact after validation.

The user experience should be:

1. Chat shows the agent is preparing a report.
2. Artifact panel opens only for the live turn and only when the preview is producer-selected.
3. Panel shows a clearly labeled live draft, not a finalized artifact.
4. Final result switches to the validated persisted `document.v1` artifact.
5. History replay shows only the final artifact, not the old live stream.

## Non-goals

- No DB/schema migration.
- No evidence/audit/guardrail changes.
- No arbitrary HTML/JS streaming.
- No run_skill rich streaming.
- No chart/table/file streaming in the first C3-full PR.
- No durable event payloads containing full report bodies.
- No replay of live transient deltas from history.

## Why C3-full waits until now

C3-full needs a stable final result surface. Without the current result object model, streaming would only make the previous UI hierarchy problem happen earlier. The required foundations now exist:

- Default Agent can create rich artifacts through `create_rich_artifact`.
- Backend validates fallback reachability before rich projection.
- Frontend opens validated `rich_summary_plus_artifact` only through Default Agent paths.
- Chat turn layout separates short answer, result object, and activity.
- ArtifactPanel has a rich `document.v1` renderer and file/fallback download behavior.

## Event Contract

Add a metadata-only live artifact channel for Default Agent.

### `artifact_preview.start`

```json
{
  "phase": "start",
  "source": "default_agent",
  "toolCallId": "default-agent-...",
  "runId": "...",
  "previewId": "live-doc-...",
  "renderer": "document.v1",
  "title": "用药分析报告",
  "artifactPath": "report.md",
  "contentType": "markdown",
  "canAutoOpen": true
}
```

Rules:

- Only current live turn.
- Only Default Agent.
- Only one live primary preview per turn.
- `canAutoOpen=true` only before final tool result is emitted.
- Never start for history replay.
- Never start for multi-artifact ambiguity.

### `artifact_preview.delta`

```json
{
  "phase": "delta",
  "previewId": "live-doc-...",
  "seq": 12,
  "appendMarkdown": "..."
}
```

Rules:

- Transient SSE only in v1.
- Not persisted to `general_run_events.payload_json`.
- Payload must be capped.
- Backend may coalesce chunks.
- Frontend reducer must tolerate dropped or duplicated deltas by `seq`.

### `artifact_preview.finish`

```json
{
  "phase": "finish",
  "previewId": "live-doc-...",
  "artifactId": "art_...",
  "artifactPath": "report.md",
  "status": "finalized"
}
```

Rules:

- Finish never opens a new panel.
- Finish only switches an already-open live panel with matching `previewId`.
- If validation fails, emit `error` and leave the final chat/fallback path visible.

### `artifact_preview.error` / `cancelled`

```json
{
  "phase": "error",
  "previewId": "live-doc-...",
  "message": "文档生成失败，已保留聊天结果。"
}
```

Rules:

- Error/cancelled never hides chat content.
- User-visible final answer must still explain failure.
- Last good live draft may remain visible, clearly marked as not final.

## Backend Design

### Producer source

Do not stream arbitrary model tokens into the artifact panel. C3-full should stream from the Default Agent rich artifact authoring path.

For v1, use a narrow helper around `create_rich_artifact(document)` or a future `begin_rich_document` helper:

1. Agent decides it is producing `document.v1`.
2. Backend emits `artifact_preview.start`.
3. Agent writes/report chunks through a controlled document draft buffer.
4. Backend emits capped `delta` chunks from that buffer.
5. At finalization, backend writes `/output/*.md` and internal manifest.
6. Existing bridge + post-bridge rich validator remains final authority.
7. Backend emits `finish` only after persisted artifact exists.

### Persistence

Persist only final artifacts and normal run events. Do not persist full live deltas in `general_run_events`.

Allowed durable fields:

- preview id
- title
- renderer
- path
- status
- error/cancelled marker

Disallowed durable fields:

- full markdown body
- table rows
- chart data points
- file content

## Frontend Design

Extend the current C3-lite reducer:

- support `document.v1` live panel data
- apply `delta` chunks to a transient markdown buffer
- mark panel status as running/finalizing/finalized/error/cancelled
- switch to persisted artifact only on matching finish

Guardrails:

- user close blocks reopen for that `previewId`
- panel already open for another artifact blocks auto-open
- history replay never auto-opens
- finish alone never opens panel
- error/cancelled never hides final chat result

## First PR Scope

### Backend

- Define formatter for `start/delta/finish/error/cancelled`.
- Add unit tests proving deltas are not persisted as full content.
- Emit live events only for Default Agent `document.v1`.

### Frontend

- Extend live reducer for `delta`.
- Render live markdown document in ArtifactPanel.
- Add tests for start/delta/finish/error/cancelled.

### Smoke

- One live Default Agent document scenario.
- Verify panel opens during generation.
- Verify final panel switches to persisted artifact.
- Verify history replay does not auto-open.
- Verify user-close prevents reopen.

## Readiness Checklist

C3-full can start when all are true:

- Result Surface v2 is merged.
- Default Agent adoption smoke passes for document/table/chart/file.
- `document.v1` renderer is readable enough to be the live surface.
- No open P0/P1 around rich artifact fallback reachability.
- The first PR is limited to `document.v1`.

## Explicit Deferrals

- `table.v1` row streaming: requires row identity and partial table semantics.
- `chart.v1` point streaming: requires stable chart update semantics and legend behavior.
- `file.v1` streaming: usually download-first; progress/status is enough.
- dashboard/slides/html_app: requires a separate safety and renderer plan.
