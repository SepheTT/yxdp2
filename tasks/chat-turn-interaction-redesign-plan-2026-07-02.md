# Chat Turn Interaction Redesign Plan

Date: 2026-07-02
Status: Revised draft for review; do not implement until the turn-level layout and screenshots are approved
Branch context: `codex/rich-artifact-surface-v2` / PR #363

## Why This Exists

The last pass reduced visual borders, but it did not solve the deeper interaction problem.

The real issue is not only that the Chat screen has too many lines. It is that one assistant turn currently mixes four different meanings at nearly the same visual level:

1. The user-facing answer.
2. The execution status (`已完成`, `请求已处理完成`, progress detail).
3. The result object entry (`文档 / 表格 / 图表 / 文件 Artifact`).
4. Secondary actions (`打开`, `下载`, `保存到资料库`, `复制`).

This makes the UI feel like a stack of system widgets instead of a conversation with a clear answer and a clear result.

## Product Goal

Make each assistant turn read like ChatGPT / Claude:

- the answer is the main content;
- the generated artifact is shown as a deliberate result object;
- execution details are available but quiet;
- secondary actions exist but do not compete with the answer.

This is an interaction redesign of the chat turn. It is not another border-removal pass.

## Design Brief

Product/screen: yxdp2 Chat page, assistant response turns that include Default Agent activity and rich artifacts.

Visual target: calmer ChatGPT/Claude-style message flow, using the current yxdp2 design system. Keep the clinical/work product restrained, but avoid dense cards, nested boxes, and system-console feel.

Interactivity level: fully functional existing controls. No mock-only UI.

## First-Principles Rules

1. A chat turn should answer the user's question before exposing machinery.
2. A durable output should look like a result object, not a loose tool button.
3. There should be one obvious primary action per result.
4. Execution details are evidence of work, but not the result itself.
5. Do not hide warnings, errors, cancellation badges, or content needed for reachability.
6. Do not infer semantics from arbitrary prose. Use existing typed data: tool name, `answer_projection`, rich artifact data, artifact path/meta, run progress.

## Current Code Diagnosis

### Main Sources Of Visual/Interaction Clutter

- `frontend/src/components/chat/ChatView.tsx`
  - `MessageBubble` renders answer blocks, tool blocks, hidden pinned downloads, and copy action in one vertical stream.
  - `ToolInvocationCard` builds `defaultAgentActionSlot` as a cluster of pill buttons.
  - `defaultAgentActionSlot` can show artifact chip, save button, and `在面板中打开` at the same level.

- `frontend/src/components/chat/AgentActivityCard.tsx`
  - Completed Default Agent work still reads like a process card.
  - The card gives status, task progress, discovery, used skills, notices, action slot, and details the same container vocabulary.

- `frontend/src/components/chat/rich-artifacts/RichArtifactRenderers.tsx`
  - The artifact panel is now usable, but the chat entry into it is still chip-like instead of result-like.

### Important Constraint From Current Rendering

The target order cannot be achieved by only replacing `defaultAgentActionSlot` with a larger card.

Current rendering is part-order driven:

1. `MessageBubble` calls `deriveMessageBlocks(...)`.
2. Blocks are rendered in message part order through `MessageBlockRenderer`.
3. Tool blocks render `ToolInvocationCard`.
4. `ToolInvocationCard` embeds Default Agent artifact buttons inside `AgentActivityCard.actionSlot`.

If the result object stays inside `AgentActivityCard.actionSlot`, it remains visually and structurally part of the execution card. That fails the product goal.

Therefore this plan requires a small turn-level layout model in `MessageBubble`: collect the assistant answer text, primary Default Agent result entry, and Default Agent activity block, then render them in the desired turn order.

## Target Interaction Model

### Assistant Turn With A Rich Artifact

Desired order:

1. Short answer / summary text.
2. Promoted result object row/card.
3. Quiet execution status line.
4. Optional collapsed details.
5. Subtle copy action.

Example shape:

```text
我整理成了一份用药结构化分析报告，完整内容已放在右侧面板。

[ 文档 icon ] 用药结构化分析报告
             阅读型文档 · 73 行 · markdown
             [打开]   下载   保存

已完成 · 查看执行过程
```

Implementation note: this order is the actual target. Do not interpret it as "put a bigger card inside the existing activity card."

For table/chart/file:

```text
[ 图表 icon ] 医院常见药品类别统计
             柱状图 · 10 项
             [打开]   下载完整内容   保存
```

```text
[ 文件 icon ] 药品明细 CSV
             下载型文件 · CSV
             [下载]   查看详情   保存
```

For `file.v1`, the card itself/title/detail area should still open the rich panel. The primary CTA is `下载`, but there must remain a clear panel path so file rich artifacts do not degrade into ordinary attachments.

### Assistant Turn Without Artifact

Keep the current plain message flow. Do not invent result cards.

### Running State

While the agent is running:

- keep a compact activity status;
- do not show a final result object until a real artifact candidate exists;
- progress details can remain collapsible.

### Completed State

When complete:

- Default Agent activity should collapse to a one-line status by default;
- artifact result object should become the visible focus;
- warnings/errors remain visible and never collapse into nothing.

## Proposed UI Components

### 1. Turn-Level Layout Model

Add a narrow render model inside `MessageBubble`, not a new backend model.

The model should derive from existing `messageBlocks` and current tool result helpers:

- `answerBlocks`: assistant text blocks that should remain user-facing answer prose.
- `primaryResult`: a Default Agent result object view model, if present.
- `activityBlock`: the Default Agent tool block.
- `otherBlocks`: all blocks that must keep current order/behavior.

Render order for the Default Agent rich/file case:

1. `answerBlocks`
2. `DefaultAgentResultCard`
3. compact `AgentActivityCard`
4. hidden pinned downloads / copy action

Safety rules:

- Apply this special layout only to Default Agent primary rich/file results.
- Keep non-Default-Agent and ordinary `run_skill` rendering unchanged.
- Do not suppress or reorder warning/error/cancelled notices into invisibility.
- If the model cannot confidently identify a primary result, fall back to current block order.

### 2. `DefaultAgentResultCard`

New focused component for Default Agent result entries.

This must be a dumb view component. It should not parse raw tool result JSON, inspect `answer_projection`, or perform artifact path matching.

Inputs should be a pre-derived view model plus callbacks, for example:

```ts
type DefaultAgentResultViewModel = {
  artifactId?: string;
  artifactType: "document" | "table" | "chart" | "file";
  renderer?: string;
  title: string;
  description: string;
  metadata: string[];
  primaryAction: "open" | "download";
  canOpenPanel: boolean;
  canDownload: boolean;
  canSave: boolean;
  downloadName?: string;
  panelData?: RunSkillPanelData;
  openTarget?: {
    kind: "panel";
  };
  downloadTarget?: {
    runId: string;
    path: string;
    filename: string;
  };
  saveTarget?: {
    runId: string;
    path: string;
    title: string;
  };
};
```

The view model should be built near the existing safe derivation path, reusing:

- `buildDefaultAgentRichPanelData(...)`
- `richArtifactPathsMatch(...)`
- `richArtifactPrimaryPath(...)`
- existing save/download/open callbacks

Do not reimplement those checks inside the card.

Do not use a single generic `path` for every action. Open, download, and save can point at different concepts:

- rich document/table/chart open target: validated `panelData`;
- rich document/table/chart download target: fallback file path;
- `file.v1` download target: source file path;
- save target: the persisted session artifact path currently accepted by `useSavedArtifacts`.

This split is required to avoid mixing artifact id, rich fallback path, file source path, and panel hydration data.

Responsibilities:

- show title, type label, short metadata, and one primary action;
- expose secondary actions with lower visual weight;
- keep or deliberately migrate existing smoke selectors;
- replace the current pill-only artifact chip for Default Agent rich outputs.

Non-goals:

- no backend changes;
- no new artifact protocol;
- no prose guessing.

### 3. Compact Completed `AgentActivityCard`

Add a completed/compact presentation for Default Agent.

Default compact state:

```text
已完成 · 查看执行过程
```

Expanded state:

- existing tasks / discovery / skill calls / step details;
- warnings and cancelled states stay visible.

Collapse is allowed only when all are true:

- Default Agent tool;
- complete;
- success;
- no warnings;
- no error;
- not cancelled;
- not blocked/stuck;
- no post-cancel remnant.

Never collapse into a single quiet line for running, failed, cancelled, blocked, warning, or error states.

Implementation must not rely only on `AgentActivityCard`'s derived `view.notices`. `buildAgentActivityView(...)` can normalize or suppress some details for a success view. Add a focused helper such as:

```ts
isSafeToCompactDefaultAgentActivity({
  runProgress,
  parsedResult,
  isComplete,
}): boolean
```

That helper should inspect raw `runProgress.status`, raw progress events, parsed warnings/errors, cancellation/stuck signals, and completion state. Compacting is allowed only when that helper returns true.

This should not affect ordinary `run_skill` cards unless explicitly verified.

### 4. Action Hierarchy

Primary action:

- rich document/table/chart: `打开`
- file.v1: `下载`, while the card title/body still opens the panel details

Secondary actions:

- `下载完整内容`
- `保存到资料库`
- `复制`

Rules:

- avoid showing `打开` twice;
- avoid showing `保存到资料库` as equal-weight next to the primary action;
- copy should be icon/subtle text, not a competing row-level button.
- on mobile, keep one primary button visible and wrap secondary actions below as quiet text/icon buttons.

### 5. Selector Migration

Current UX smoke clicks `data-testid="rich-artifact-action-chip"`.

The implementation must choose one path:

1. Preserve the old test id as an alias on the new card/click target, and add `data-testid="rich-artifact-result-card"` for future tests; or
2. Update UX smoke and unit tests in the same PR, with a clear migration note.

Do not introduce a new selector and silently break smoke coverage.

### 6. Copywriting Cleanup

Replace system-flavored UI text in the frontend where deterministic.

Examples:

- Prefer: `完整内容已放在右侧面板。`
- Avoid: `已生成 文档 Artifact：请在面板中查看完整内容。`

Boundary:

- do not regex-rewrite arbitrary model prose;
- do not change backend projection text in this PR;
- only change deterministic frontend labels where they are tied to typed UI states.

## Implementation Scope

### In Scope

- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/AgentActivityCard.tsx`
- a new small dumb component under `frontend/src/components/chat/`, likely `DefaultAgentResultCard.tsx`
- `frontend/src/lib/rich-artifact-ui.ts` only for labels/helpers if needed
- frontend tests and UX smoke updates

### Out Of Scope

- backend changes;
- DB/schema changes;
- evidence/audit/guardrail changes;
- C3 full streaming;
- new artifact types;
- chart library adoption;
- arbitrary HTML/JS rendering;
- run_skill rich redesign, unless a regression test proves unchanged behavior.

## Suggested PR Shape

This can be done as one focused PR on top of #363, but only after a screenshot/mock review confirms the target hierarchy.

### Step 0: Screenshot / Fixture Review Gate

Before production wiring, create a thin JSX fixture or local screenshot state that demonstrates the target layout for:

- table rich result;
- chart rich result;
- document rich result;
- file rich result;
- direct answer with no artifact;
- warning/error/cancelled Default Agent state.

The goal is to review hierarchy, mobile wrapping, and action placement before changing the production render path.

This fixture/mock should not become a new product surface. It is a design validation gate.

### Step 1: Turn-Level Layout Derivation

- Add a small helper or local derivation inside `MessageBubble` that identifies:
  - answer text;
  - Default Agent primary result entry;
  - Default Agent activity block.
- Add or reuse a focused `isSafeToCompactDefaultAgentActivity(...)` helper before enabling compact completed activity.
- Build a `DefaultAgentResultViewModel` with separate `panelData`, `downloadTarget`, and `saveTarget`; do not pass raw parsed tool result into the card.
- Fall back to current rendering if identification is ambiguous.
- Keep `run_skill` and non-Default-Agent blocks unchanged.

### Step 2: Result Object Card

- Extract Default Agent rich/file action rendering out of `AgentActivityCard.actionSlot`.
- Render it as a sibling result object in the assistant turn.
- Preserve existing click behavior, save behavior, download behavior, and smoke selectors.
- For `file.v1`, support both download primary CTA and panel opening from the card body/title.

### Step 3: Completed Activity Collapse

- Make completed Default Agent activity visually secondary.
- Keep details available through a disclosure.
- Keep warnings/errors/cancelled states visible.
- Collapse only success + complete + no-warning states.

### Step 4: Action Cleanup

- Remove duplicate `在面板中打开` when a primary result card is present.
- Move save/copy/download into clear primary/secondary hierarchy.
- Ensure mobile layout does not wrap into noisy button soup.

### Step 5: Tests And Smoke

- Update `npm run test:artifacts` tests if selectors/labels change.
- Run TypeScript.
- Run UX smoke screenshots for:
  - `drug_list_table`
  - `drug_category_bar`
  - `medication_report`
  - `downloadable_detail_file`
  - `short_direct_answer`
- Add warning/error/cancelled screenshots or fixtures before merge.
- Manual visual review on desktop and mobile screenshots before merge.

## Review Questions

Please review these before implementation:

1. Should the artifact result object appear above or below the short answer?
   - Recommended: below the answer, above execution status.

2. Should completed execution details be collapsed by default?
   - Recommended: yes, except warnings/errors/cancelled notices.

3. Should `保存到资料库` be visible inline or moved into a secondary/more action?
   - Recommended: visible but lower-weight; do not hide it behind a menu in v1.

4. Should copy action remain visible under every assistant answer?
   - Recommended: keep it subtle; do not make it equal to artifact actions.

5. Should this PR change backend-generated short answer text?
   - Recommended: no, unless the text is deterministic projection boilerplate.

6. Should the first implementation include a screenshot/fixture review gate?
   - Recommended: yes. This is interaction hierarchy, not a safe CSS-only change.

## Acceptance Criteria

- A completed rich-artifact assistant turn has one obvious result object and one obvious primary action.
- Execution process is still accessible but no longer visually dominates the answer.
- There is no duplicate `打开` affordance for the same artifact.
- `file.v1` still has a panel path and a direct download path.
- Warnings/errors/cancelled messages remain visible.
- Existing rich artifact UX smoke still passes.
- Existing smoke selectors are preserved or migrated in the same PR.
- Short direct answers remain plain chat answers.
- run_skill behavior is unchanged.
- Completed activity collapses only for success + no-warning states.

## Why This Is Worth Doing Before More Features

More artifact types or streaming will not fix a confusing turn layout. If the chat turn does not clearly separate answer, result, and process, every new capability will add more UI clutter.

This pass creates the interaction foundation that lets richer outputs feel intentional instead of merely supported.
