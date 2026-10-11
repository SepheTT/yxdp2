/**
 * Pure function tests for assistant turn projection.
 * Run with: npx tsx src/lib/assistantTurnView.test.ts
 */
import type { ArtifactMeta } from "./api";
import {
  deriveAssistantTurnView,
  hiddenDownloadKey,
  panelKeyForLivePreview,
  resultUnitKey,
  SUMMARY_MAX_CHARS,
  type ArtifactPanelState,
} from "./assistantTurnView";
import type { LiveArtifactPreview } from "./liveArtifactPreview";
import { collectHiddenPinnedRunDownloads } from "./run-skill-artifacts";
import { deriveMessageBlocks, type MessageLike } from "./messageBlocks";
import type { RunProgressState } from "./run-progress";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed++;
    console.log(`  ✓ ${name}`);
  } catch (e) {
    failed++;
    console.log(`  ✗ ${name}`);
    console.log(`    ${e}`);
  }
}

function assert(condition: boolean, msg = "assertion failed") {
  if (!condition) throw new Error(msg);
}

function meta(overrides: Partial<ArtifactMeta> = {}): ArtifactMeta {
  return {
    artifact_id: "art-1",
    title: "天气预报.md",
    content_type: "markdown",
    current_version: 1,
    editable: true,
    source_type: "job_run",
    ...overrides,
  };
}

function outputMarkdown(): string {
  return "# 济南未来 15 天天气预报\n\n| 日期 | 天气 |\n| --- | --- |\n| 7月9日 | 多云 |";
}

function toolResult(overrides: Record<string, unknown> = {}): string {
  return JSON.stringify({
    skill_name: "助手",
    output: outputMarkdown(),
    output_format: "markdown",
    run_id: "run-1",
    artifact_metas: [meta()],
    answer_projection: {
      mode: "summary_plus_artifact",
      primary_artifact: true,
      auto_open: true,
      artifact_id: "art-1",
    },
    ...overrides,
  });
}

function compactTerminalResult(overrides: Record<string, unknown> = {}): string {
  return JSON.stringify({
    contract_version: "pi_default_agent_terminal/v1",
    run_id: "agent-run-compact",
    status: "success",
    error_code: null,
    ...overrides,
  });
}

function blocks(message: MessageLike, progress: Record<string, RunProgressState> = {}) {
  return deriveMessageBlocks({
    message,
    isStreaming: false,
    chatArtifactsEnabled: true,
    isLatestAssistantMessage: false,
    isInitialHistoryMessage: false,
    runProgressByToolCall: progress,
  });
}

function derive(message: MessageLike, options: {
  progress?: Record<string, RunProgressState>;
  previews?: Record<string, LiveArtifactPreview>;
  panelState?: ArtifactPanelState;
  runtimeContext?: Parameters<typeof deriveAssistantTurnView>[0]["runtimeContext"];
} = {}) {
  const messageBlocks = blocks(message, options.progress);
  return deriveAssistantTurnView({
    message,
    blocks: messageBlocks,
    hiddenPinnedRunDownloads: collectHiddenPinnedRunDownloads(message.parts),
    artifactPreviewByToolCallId: options.previews,
    artifactPanelState: options.panelState,
    runtimeContext: options.runtimeContext,
  });
}

function preview(overrides: Partial<LiveArtifactPreview> = {}): LiveArtifactPreview {
  return {
    previewId: "preview-1",
    toolCallId: "tool-1",
    runId: "run-1",
    title: "实时文档",
    contentType: "markdown",
    language: "markdown",
    artifactPath: "result.md",
    status: "running",
    canAutoOpen: true,
    lastGoodContent: "# 草稿",
    lastSeq: 1,
    ...overrides,
  };
}

console.log("assistantTurnView tests:");

test("plain is only pure text without tools, warnings, artifacts, or activity", () => {
  const message: MessageLike = {
    id: "m-plain",
    role: "assistant",
    content: "你好",
    parts: [{ type: "text", text: "你好" }],
  };
  const view = derive(message);
  assert(view.kind === "plain");
  assert(view.primaryContent.kind === "text");
  assert(view.consumedBlockIds.length === 0);
  assert(view.consumedToolCallIds.length === 0);
});

test("default agent chat_inline keeps full body and does not promote artifact payload", () => {
  const output = Array.from({ length: 90 }, (_, index) => `${index + 1}. 我可以直接说明能力，不需要打开右侧结果。`).join("\n");
  const message: MessageLike = {
    id: "m-inline",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-inline",
          toolName: "default_agent",
          state: "result",
          result: toolResult({
            output,
            answer_surface: "chat_inline",
            surface_reason: "ordinary_answer",
            artifacts: [{ name: "capability.md", path: "capability.md" }],
            artifact_metas: [meta({ title: "capability.md" })],
          }),
        },
      },
      { type: "text", text: output },
    ],
  };

  const view = derive(message, {
    previews: {
      "tool-inline": preview({ toolCallId: "tool-inline" }),
    },
  });

  assert(view.kind === "text_result");
  assert(view.primaryContent.kind === "text");
  assert(view.resultUnits.length === 0);
  assert(view.actions.length === 0);
  assert(view.bodies.length === 1);
  assert(view.bodies[0].content === output);
  assert(!view.summary);
  assert(!view.autoOpenCandidate);
  assert(view.consumedToolCallIds.includes("tool-inline"));
});

test("Pi compact terminal promotes the unique following Markdown text without summary or duplication", () => {
  const output = [
    "## 奥美拉唑注射剂适应症",
    "",
    "| 适应症 | 奥美拉唑 |",
    "|---|---|",
    "| GERD | ✔ |",
    "",
    ...Array.from({ length: 9 }, (_, index) => `${index + 1}. 口服适应症 ${index + 1}`),
  ].join("\n");
  const message: MessageLike = {
    id: "m-pi-compact",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-pi-compact",
          toolName: "default_agent",
          state: "result",
          result: compactTerminalResult(),
        },
      },
      { type: "text", text: output },
    ],
  };

  const view = derive(message);
  assert(view.kind === "text_result");
  assert(view.status === "success");
  assert(view.bodies.length === 1);
  assert(view.bodies[0].type === "markdown");
  assert(view.bodies[0].content === output);
  assert(!view.summary);
  assert(view.consumedToolCallIds.length === 1);
  assert(view.consumedBlockIds.length === 2);
});

test("successful Pi terminal owns the turn after intermediate tool failures", () => {
  const message: MessageLike = {
    id: "m-pi-compact-terminal-owner",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-pi-compact-terminal-owner",
          toolName: "default_agent",
          state: "result",
          result: compactTerminalResult(),
        },
      },
    ],
  };

  const view = derive(message, {
    progress: {
      "tool-pi-compact-terminal-owner": {
        runId: "agent-run-compact",
        status: "success",
        events: [
          { seq: 1, event_type: "tool_call_failed", status: "error", label: "工具失败" },
          { seq: 2, event_type: "tool_call_finished", status: "done", label: "工具完成" },
        ],
      },
    },
  });

  assert(view.kind === "activity");
  assert(view.status === "success");
  assert(view.primaryContent.kind === "progress");
  assert(!view.displayTitle, "terminal-only success must not render a second result heading");
  assert(view.bodies.length === 0);
  assert(view.activityDetails.length > 0, "intermediate evidence remains inspectable");
});

test("Pi compact terminal fails closed when canonical text ownership is ambiguous", () => {
  const cases: Array<{ name: string; parts: NonNullable<MessageLike["parts"]> }> = [
    {
      name: "two text parts",
      parts: [
        { type: "tool-invocation", toolInvocation: { toolCallId: "tool-a", toolName: "default_agent", state: "result", result: compactTerminalResult() } },
        { type: "text", text: "first" },
        { type: "text", text: "second" },
      ],
    },
    {
      name: "text before tool",
      parts: [
        { type: "text", text: "before" },
        { type: "tool-invocation", toolInvocation: { toolCallId: "tool-b", toolName: "default_agent", state: "result", result: compactTerminalResult() } },
      ],
    },
    {
      name: "two compact terminals",
      parts: [
        { type: "tool-invocation", toolInvocation: { toolCallId: "tool-c", toolName: "default_agent", state: "result", result: compactTerminalResult({ run_id: "run-c" }) } },
        { type: "text", text: "first" },
        { type: "tool-invocation", toolInvocation: { toolCallId: "tool-d", toolName: "default_agent", state: "result", result: compactTerminalResult({ run_id: "run-d" }) } },
        { type: "text", text: "second" },
      ],
    },
  ];

  for (const item of cases) {
    const view = derive({ id: `m-${item.name}`, role: "assistant", parts: item.parts });
    assert(view.bodies.length === 0, `${item.name}: body must stay hidden`);
    assert(!view.summary, `${item.name}: text must not leak through summary`);
  }
});

test("Pi compact terminal never promotes adjacent text beside artifact or panel surfaces", () => {
  const cases: Array<{ name: string; message: MessageLike; options?: Parameters<typeof derive>[1] }> = [
    {
      name: "artifact block",
      message: {
        id: "m-compact-artifact",
        role: "assistant",
        hasArtifact: true,
        artifact_metas: [meta()],
        parts: [
          { type: "tool-invocation", toolInvocation: { toolCallId: "tool-compact-artifact", toolName: "default_agent", state: "result", result: compactTerminalResult() } },
          { type: "text", text: "must remain hidden<artifact type=\"markdown\" title=\"result\"># artifact</artifact>" },
        ],
      },
    },
    {
      name: "live preview",
      message: {
        id: "m-compact-preview",
        role: "assistant",
        parts: [
          { type: "tool-invocation", toolInvocation: { toolCallId: "tool-compact-preview", toolName: "default_agent", state: "result", result: compactTerminalResult() } },
          { type: "text", text: "must remain hidden" },
        ],
      },
      options: { previews: { "tool-compact-preview": preview({ toolCallId: "tool-compact-preview" }) } },
    },
    {
      name: "persisted panel",
      message: {
        id: "m-compact-panel",
        role: "assistant",
        parts: [
          {
            type: "tool-invocation",
            toolInvocation: {
              toolCallId: "tool-compact-panel",
              toolName: "default_agent",
              state: "result",
              result: compactTerminalResult({
                artifact_metas: [meta()],
                answer_projection: { mode: "summary_plus_artifact", primary_artifact: true, artifact_id: "art-1" },
              }),
            },
          },
          { type: "text", text: "must remain hidden" },
        ],
      },
    },
  ];

  for (const item of cases) {
    const view = derive(item.message, item.options);
    assert(view.bodies.length === 0, `${item.name}: body must stay hidden`);
    assert(!view.summary?.includes("must remain hidden"), `${item.name}: text must not leak through summary`);
  }
});

test("Pi compact terminal failure or incomplete receipts never expose adjacent assistant text", () => {
  const results = [
    compactTerminalResult({ status: "failed", error_code: "agent_chat_completion_not_qualified" }),
    compactTerminalResult({ run_id: undefined }),
    compactTerminalResult({ status: undefined }),
    compactTerminalResult({ error_code: "agent_chat_completion_not_qualified" }),
  ];
  for (const [index, result] of results.entries()) {
    const view = derive({
      id: `m-pi-compact-failed-${index}`,
      role: "assistant",
      parts: [
        { type: "tool-invocation", toolInvocation: { toolCallId: `tool-failed-${index}`, toolName: "default_agent", state: "result", result } },
        { type: "text", text: "must remain hidden" },
      ],
    });
    assert(view.bodies.length === 0);
    assert(!view.summary);
  }
});

test("short default agent chat_inline text renders once without a derived summary", () => {
  const output = "你好！😊 我在呢，一切正常。有什么需要帮忙的随时说～";
  const message: MessageLike = {
    id: "m-inline-short-text",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-inline-short-text",
          toolName: "default_agent",
          state: "result",
          result: toolResult({
            output,
            output_format: "text",
            answer_surface: "chat_inline",
            surface_reason: "ordinary_answer",
            artifacts: [],
            artifact_metas: [],
            answer_projection: undefined,
          }),
        },
      },
      { type: "text", text: output },
    ],
  };

  const view = derive(message);

  assert(view.kind === "text_result");
  assert(view.bodies.length === 1);
  assert(view.bodies[0].type === "text");
  assert(view.bodies[0].content === output);
  assert(!view.summary);
});

test("registered child file keeps chat text and adds a session-files action", () => {
  const output = "子技能已完成，文件已生成。";
  const message: MessageLike = {
    id: "m-child-file",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-child-file",
          toolName: "default_agent",
          state: "result",
          result: toolResult({
            output,
            output_format: "text",
            answer_surface: "chat_inline",
            artifacts: [],
            artifact_metas: [],
            answer_projection: undefined,
            session_files: [{
              artifact_id: "art-pptx-1",
              title: "宇宙的意义.pptx",
              source_run_id: "child-run-1",
            }],
            session_files_auto_open: true,
          }),
        },
      },
      { type: "text", text: output },
    ],
  };

  const view = derive(message);

  assert(view.kind === "text_result");
  assert(view.bodies.length === 1);
  assert(view.bodies[0].content === output);
  assert(view.actions.length === 1);
  assert(view.actions[0].kind === "open_session_files");
  assert(view.actions[0].label === "会话文件");
  assert(view.sessionFilesAutoOpenKey === "session-files:art-pptx-1");
});

test("short structured chat_inline markdown does not add a stripped list summary", () => {
  const output = [
    "你好！😊 沙箱一切正常，随时可以为你效劳。",
    "",
    "有什么需要我帮忙的吗？比如：",
    "",
    "- **知识库检索** — 查询药品、PPI 点评、临床指南等信息",
    "- **文件分析** — 上传 Excel/CSV 做处方点评或数据统计",
    "- **文档输出** — 生成报告、表格、图表或可下载文件",
    "- **调用技能** — 运行平台上已有的自动化 Skill",
    "- **网络搜索** — 查询最新公开信息（可用时）",
    "",
    "直接告诉我就好！",
  ].join("\n");
  const message: MessageLike = {
    id: "m-inline-short-markdown",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-inline-short-markdown",
          toolName: "default_agent",
          state: "result",
          result: toolResult({
            output,
            output_format: "markdown",
            answer_surface: "chat_inline",
            surface_reason: "ordinary_answer",
            artifacts: [],
            artifact_metas: [],
            answer_projection: undefined,
          }),
        },
      },
      { type: "text", text: output },
    ],
  };

  const view = derive(message);

  assert(view.kind === "text_result");
  assert(view.bodies.length === 1);
  assert(view.bodies[0].type === "markdown");
  assert(view.bodies[0].content === output);
  assert(!view.summary);
});

test("legacy default agent short reply stays inline without result or diagnostics chrome", () => {
  const output = [
    "以下是几种更正式的润色方案，您可以根据具体场景选择：",
    "",
    "1. **常规正式**：请于明日上午10:00准时参加会议，请各位务必出席。",
    "2. **通知口吻**：兹定于明日上午10:00召开会议，请全体相关人员准时参加。",
    "3. **简洁正式**：明日上午10:00将召开会议，请各位准时出席。",
  ].join("\n");
  const message: MessageLike = {
    id: "m-legacy-inline",
    role: "assistant",
    content: output,
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-legacy-inline",
          toolName: "default_agent",
          state: "result",
          result: toolResult({
            output,
            output_format: "markdown",
            answer_surface: undefined,
            surface_reason: undefined,
            answer_projection: undefined,
            artifacts: undefined,
            artifact_metas: [meta({
              artifact_id: "art-legacy-inline",
              title: "Default Agent 输出",
              content_type: "markdown",
            })],
            trace: {
              steps: [{
                tool: "evidence_token_contract_finalize",
                status: "not_found",
                display_summary: "未生成证据令牌",
              }],
            },
          }),
        },
      },
      { type: "text", text: output },
    ],
  };

  const view = derive(message);

  assert(view.kind === "text_result");
  assert(view.primaryContent.kind === "text");
  assert(view.bodies.length === 1);
  assert(view.bodies[0].content === output);
  assert(view.resultUnits.length === 0);
  assert(view.actions.length === 0);
  assert(view.activityDetails.length === 0);
  assert(!view.summary);
});

test("default agent artifact with trace warning becomes partial success and consumes text/tool", () => {
  const message: MessageLike = {
    id: "m-weather",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-1",
          toolName: "default_agent",
          state: "result",
          result: toolResult({
            trace: {
              steps: [
                { tool: "web_search", status: "success", display_summary: "返回 5 条结果" },
                {
                  tool: "web_fetch",
                  status: "failed",
                  safety_summary: "DNS 解析到非公网地址",
                  url: "https://www.weather.com.cn/weather15d/101120101.shtml",
                },
              ],
            },
          }),
        },
      },
      { type: "text", text: "已整理完整结果，请在面板中查看。" },
    ],
  };
  const view = derive(message);
  assert(view.kind === "artifact_result");
  assert(view.primaryContent.kind === "result_group");
  assert(view.status === "partial_success");
  assert(view.warnings.some((item) => item.text.includes("DNS")));
  assert(view.warningSummary?.category === "network_restricted");
  assert(view.warningSummary?.reasonCode === "private_ip");
  assert(Boolean(view.warningSummary?.text.includes("网页详情受限")));
  assert(!Boolean(view.warningSummary?.text.includes("weather.com.cn")));
  assert(view.warningDetails.length === 1);
  assert(view.warningDetails[0].rawUrl === "https://www.weather.com.cn/weather15d/101120101.shtml");
  assert(view.warningDetails[0].source === "web_fetch");
  assert(view.consumedToolCallIds.includes("tool-1"));
  assert(view.consumedBlockIds.some((id) => id.includes(":text:")));
  assert(view.autoOpenCandidate?.kind === "persisted_artifact");
});

test("artifact summary does not repeat a full structured markdown body", () => {
  const message: MessageLike = {
    id: "m-artifact-summary",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-1",
          toolName: "default_agent",
          state: "result",
          result: toolResult({
            output: `${outputMarkdown()}\n\n${Array.from({ length: 20 }, (_, index) => `| 7月${index + 10}日 | 阴 |`).join("\n")}`,
          }),
        },
      },
    ],
  };
  const view = derive(message);
  assert(view.kind === "artifact_result");
  assert(view.summary === "已生成结果，可在右侧查看。");
  assert(view.displayTitle === "济南未来 15 天天气预报");
  assert(!view.summary?.includes("| 日期 |"), "artifact summary should not repeat markdown tables");
  assert((view.summary?.length ?? 0) <= SUMMARY_MAX_CHARS);
});

test("inactive historical stale running is cleared before terminal failed status", () => {
  const message: MessageLike = {
    id: "m-stale-running",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-1",
        toolName: "default_agent",
        state: "call",
        result: toolResult({
          answer_projection: undefined,
          trace: {
            steps: [{ tool: "agent", status: "failed", detail: "tool runtime exceeded max_steps (24)" }],
          },
        }),
      },
    }],
  };
  const view = derive(message, {
    runtimeContext: {
      isLatestAssistantMessage: false,
      isInitialHistoryMessage: true,
      chatStatus: "ready",
      isStreaming: false,
    },
  });
  assert(view.status === "partial_success");
  assert(!view.flags?.runningWithResult);
  assert(view.warnings.some((item) => item.text.includes("max_steps")));
});

test("active stale running does not override terminal failed trace", () => {
  const message: MessageLike = {
    id: "m-active-terminal",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-1",
        toolName: "default_agent",
        state: "call",
        result: toolResult({
          answer_projection: undefined,
          trace: {
            steps: [{ tool: "agent", status: "failed", detail: "tool runtime exceeded max_steps (24)" }],
          },
        }),
      },
    }],
  };
  const view = derive(message, {
    runtimeContext: {
      isLatestAssistantMessage: true,
      isInitialHistoryMessage: false,
      chatStatus: "streaming",
      isStreaming: true,
    },
  });
  assert(view.status === "partial_success");
  assert(!view.flags?.runningWithResult);
});

test("short text with failed tool event is text_result instead of plain", () => {
  const message: MessageLike = {
    id: "m-text-warning",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-1",
          toolName: "run_skill",
          state: "result",
          result: JSON.stringify({
            skill_name: "查询",
            output: "查到了，但有一步失败。",
            output_format: "text",
            run_id: "run-1",
          }),
        },
      },
      { type: "text", text: "查到了，但有一步失败。" },
    ],
  };
  const progress: Record<string, RunProgressState> = {
    "tool-1": {
      runId: "run-1",
      status: "success",
      events: [{ seq: 1, event_type: "tool_call_failed", status: "failed", label: "读取失败", detail: "timeout" }],
    },
  };
  const view = derive(message, { progress });
  assert(view.kind === "text_result");
  assert(view.status === "partial_success");
  assert(view.warnings.some((item) => item.text.includes("timeout") || item.text.includes("读取失败")));
});

test("run_skill formatted text without artifact keeps full output in turn body", () => {
  const fullOutput = Array.from({ length: 36 }, (_, index) => `第 ${index + 1} 行：完整技能输出内容`).join("\n");
  const message: MessageLike = {
    id: "m-text-body",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-1",
          toolName: "run_skill",
          state: "result",
          result: JSON.stringify({
            skill_name: "文本技能",
            output: fullOutput,
            output_format: "text",
            run_id: "run-1",
          }),
        },
      },
    ],
  };
  const view = derive(message);
  assert(view.kind === "text_result");
  assert(view.bodies.length === 1);
  assert(view.bodies[0].type === "text");
  assert(view.bodies[0].content === fullOutput);
  assert(!view.summary?.endsWith("…"), "full result should not be represented only by a truncated summary");
  assert(view.consumedToolCallIds.includes("tool-1"));
});

test("hidden pinned downloads are consumed by stable run/path keys", () => {
  const message: MessageLike = {
    id: "m-hidden",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "pinned-tool-1",
          toolName: "run_skill",
          state: "result",
          result: JSON.stringify({
            run_id: "run-hidden",
            artifacts: [{ name: "report.md", path: "out/report.md" }],
          }),
        },
      },
      { type: "text", text: "报告已生成。" },
    ],
  };
  const view = derive(message);
  assert(view.kind === "artifact_result");
  assert(view.consumedHiddenDownloadKeys.includes(hiddenDownloadKey("run-hidden", "out/report.md")));
  assert(view.actions.some((action) => action.kind === "download" && action.runId === "run-hidden"));
});

test("hidden pinned producer result prevents compact adjacent text promotion", () => {
  const message: MessageLike = {
    id: "m-hidden-before-compact",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "pinned-producer-before-compact",
          toolName: "run_skill",
          state: "result",
          result: JSON.stringify({
            run_id: "run-hidden-before-compact",
            artifacts: [{ name: "report.md", path: "out/report.md" }],
          }),
        },
      },
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-compact-after-producer",
          toolName: "default_agent",
          state: "result",
          result: compactTerminalResult(),
        },
      },
      { type: "text", text: "must remain hidden" },
    ],
  };
  const view = derive(message);
  assert(view.resultUnits.some((unit) => unit.kind === "hidden_download"));
  assert(view.bodies.length === 0);
  assert(!view.summary?.includes("must remain hidden"));
});

test("running live preview can produce a live auto-open candidate", () => {
  const message: MessageLike = {
    id: "m-live",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-1",
        toolName: "default_agent",
        state: "call",
      },
    }],
  };
  const view = derive(message, {
    previews: { "tool-1": preview() },
  });
  assert(view.kind === "artifact_result");
  assert(view.status === "running");
  assert(view.flags?.runningWithResult === true);
  assert(view.autoOpenCandidate?.kind === "live_preview");
});

test("finalized live preview replaces the currently open live panel", () => {
  const message: MessageLike = {
    id: "m-live-finish",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-1",
        toolName: "default_agent",
        state: "result",
      },
    }],
  };
  const view = derive(message, {
    previews: {
      "tool-1": preview({
        status: "finalized",
        canAutoOpen: false,
        artifactId: "art-final",
      }),
    },
    panelState: {
      isOpen: true,
      panelKey: panelKeyForLivePreview("preview-1"),
      livePreviewId: "preview-1",
    },
  });
  assert(view.autoOpenCandidate?.kind === "persisted_artifact");
  if (view.autoOpenCandidate?.kind === "persisted_artifact") {
    assert(view.autoOpenCandidate.replacePanelKey === panelKeyForLivePreview("preview-1"));
  }
});

test("finalized live preview does not auto-open persisted panel when live panel was not open", () => {
  const message: MessageLike = {
    id: "m-live-finish-closed",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-1",
        toolName: "default_agent",
        state: "result",
      },
    }],
  };
  const view = derive(message, {
    previews: {
      "tool-1": preview({
        status: "finalized",
        canAutoOpen: false,
        artifactId: "art-final",
      }),
    },
    panelState: {
      isOpen: false,
    },
  });
  assert(!view.autoOpenCandidate);
});

test("single artifact with open download and save actions remains artifact_result", () => {
  const message: MessageLike = {
    id: "m-single-artifact-actions",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-1",
        toolName: "run_skill",
        state: "result",
        result: JSON.stringify({
          skill_name: "HTML 报告",
          output: "<html data-artifact-mode=\"document\"><body>报告</body></html>",
          output_format: "html",
          run_id: "run-1",
          inline_artifact: {
            kind: "stored_html",
            artifact_type: "html",
            run_id: "run-1",
            filename: "report.html",
            title: "HTML 报告",
          },
        }),
      },
    }],
  };
  const view = derive(message);
  assert(view.kind === "artifact_result");
  assert(view.resultUnits.length === 1);
  assert(view.actions.some((action) => action.kind === "open_panel"));
  assert(view.actions.some((action) => action.kind === "download"));
  assert(view.actions.some((action) => action.kind === "save"));
});

test("rich artifact panel and same fallback file count as one result unit", () => {
  const message: MessageLike = {
    id: "m-rich-fallback",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-rich",
        toolName: "default_agent",
        state: "result",
        result: JSON.stringify({
          skill_name: "Default Agent",
          output: "已生成表格 Artifact。",
          output_format: "markdown",
          run_id: "run-1",
          artifacts: [{ name: "medications.md", path: "medications.md" }],
          artifact_metas: [{
            artifact_id: "art-med",
            title: "medications.md",
            content_type: "markdown",
            current_version: 1,
            editable: true,
            source_type: "job_run",
          }],
          answer_projection: {
            mode: "rich_summary_plus_artifact",
            primary_artifact: true,
            auto_open: true,
            artifact_id: "art-med",
            rich_primary_id: "med-table",
            rich_artifacts: [{
              id: "med-table",
              role: "primary",
              artifact_type: "table",
              renderer: "table.v1",
              title: "药品清单",
              source: {
                kind: "inline",
                spec: {
                  columns: [
                    { key: "name", label: "药品", type: "text" },
                    { key: "dose", label: "用法", type: "text" },
                  ],
                  rows: [{ name: "阿司匹林", dose: "100mg qd" }],
                },
              },
              fallback: {
                kind: "path",
                path: "medications.md",
                artifact_id: "art-med",
                content_type: "markdown",
                title: "medications.md",
              },
            }],
          },
        }),
      },
    }],
  };
  const view = derive(message);
  assert(view.kind === "artifact_result");
  assert(view.resultUnits.length === 1);
  assert(view.actions.some((action) => action.kind === "open_panel"));
  assert(view.actions.some((action) => action.kind === "download"));
  assert(view.actions.some((action) => action.kind === "save"));
});

test("result unit key priority is stable across panel artifact and run file identities", () => {
  assert(resultUnitKey({
    panelKey: "artifact:panel-primary",
    artifactId: "artifact-secondary",
    runId: "run-1",
    path: "out/report.md",
    hiddenDownloadKey: hiddenDownloadKey("run-1", "out/report.md"),
  }) === "artifact:panel-primary");
  assert(resultUnitKey({
    artifactId: "artifact-secondary",
    runId: "run-1",
    path: "out/report.md",
    hiddenDownloadKey: hiddenDownloadKey("run-1", "out/report.md"),
  }) === "artifact:artifact-secondary");
  assert(resultUnitKey({
    runId: "run-1",
    path: "out/report.md",
    hiddenDownloadKey: hiddenDownloadKey("run-1", "out/report.md"),
  }) === "run:run-1:out/report.md");
});

test("generic artifact display titles are suppressed", () => {
  const message: MessageLike = {
    id: "m-generic-title",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-1",
        toolName: "default_agent",
        state: "result",
        result: toolResult({
          output: "结果已生成。",
          artifact_metas: [meta({ title: "Artifact" })],
          answer_projection: {
            mode: "summary_plus_artifact",
            primary_artifact: true,
            auto_open: true,
            artifact_id: "art-1",
          },
        }),
      },
    }],
  };
  const view = derive(message);
  assert(view.kind === "artifact_result");
  assert(!view.displayTitle);
});

test("cancelled with a usable result is partial_success with cancelled flag", () => {
  const message: MessageLike = {
    id: "m-cancelled",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-1",
        toolName: "run_skill",
        state: "result",
        result: toolResult({
          answer_projection: undefined,
        }),
      },
    }],
  };
  const view = derive(message, {
    progress: {
      "tool-1": {
        runId: "run-1",
        status: "cancelled",
        events: [{ seq: 1, event_type: "cancelled", status: "cancelled", label: "已取消" }],
      },
    },
  });
  assert(view.status === "partial_success");
  assert(view.flags?.cancelledWithResult === true);
});

test("unknown tools are consumed into the single diagnostics projection", () => {
  const message: MessageLike = {
    id: "m-debug",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "debug-1",
        toolName: "debug_json",
        state: "result",
        result: '{"raw":true}',
      },
    }],
  };
  const view = derive(message);
  assert(view.kind === "activity");
  assert(view.primaryContent.kind === "progress");
  assert(view.consumedToolCallIds.includes("debug-1"));
  assert(view.consumedBlockIds.some((id) => id.includes(":tool:")));
  assert(view.diagnostics.activity.some((item) => item.title.includes("debug_json")));
});

test("inline artifact is consumed as the only result-group primary content", () => {
  const message: MessageLike = {
    id: "m-inline-artifact",
    role: "assistant",
    content: "说明\n<artifact type=\"markdown\" title=\"notes.md\"># Notes</artifact>",
    hasArtifact: true,
    parts: [{
      type: "text",
      text: "说明\n<artifact type=\"markdown\" title=\"notes.md\"># Notes</artifact>",
    }],
  };
  const view = derive(message);
  assert(view.kind === "artifact_result");
  assert(view.primaryContent.kind === "result_group");
  assert(view.resultUnits.length === 1);
  assert(view.resultUnits[0].kind === "inline_artifact");
  assert(Boolean(view.resultUnits[0].inlineArtifact));
  assert(view.resultUnits[0].sourceBlockIds.every((id) => view.consumedBlockIds.includes(id)));
});

test("distinct files remain visible while matching panel and fallback identities merge", () => {
  const message: MessageLike = {
    id: "m-multi-file",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-multi",
        toolName: "run_skill",
        state: "result",
        result: JSON.stringify({
          skill_name: "演示文稿",
          output: "已生成演示文稿和说明。",
          output_format: "markdown",
          run_id: "run-multi",
          artifacts: [
            { name: "slides.pptx", path: "slides.pptx" },
            { name: "notes.md", path: "notes.md" },
          ],
        }),
      },
    }],
  };
  const view = derive(message);
  assert(view.kind === "artifact_group");
  assert(view.resultUnits.length === 2);
  assert(view.resultUnits.some((unit) => unit.path === "slides.pptx"));
  assert(view.resultUnits.some((unit) => unit.path === "notes.md"));
});

test("failed without usable content becomes the failure primary content", () => {
  const message: MessageLike = {
    id: "m-failed-empty",
    role: "assistant",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-failed-empty",
        toolName: "run_skill",
        state: "result",
        result: JSON.stringify({ run_id: "run-failed-empty" }),
      },
    }],
  };
  const view = derive(message, {
    progress: {
      "tool-failed-empty": {
        runId: "run-failed-empty",
        status: "failed",
        events: [{
          seq: 1,
          event_type: "failed",
          status: "failed",
          label: "生成失败",
          detail: "服务暂时不可用",
        }],
      },
    },
  });
  assert(view.kind === "error");
  assert(view.primaryContent.kind === "failure");
});

test("terminal capability unavailability is shown as one terminal summary, not partial-step failure", () => {
  const { message, progress } = protocolIncidentMessage({
    id: "m-capability-unavailable",
    traceSteps: [
      {
        tool: "terminal_result_failure",
        status: "failed",
        error_code: "capability_execution_unavailable",
      },
    ],
    warnings: ["terminal_result_failed:capability_execution_unavailable"],
    progressStatus: "failed",
    events: [
      {
        seq: 1,
        event_type: "tool_call_failed",
        status: "error",
        label: "查找能力失败",
        payload: {
          tool: "list_skills",
          code: "capability_execution_unavailable",
          display_summary: "匹配到相关能力，但当前没有可由助手自动执行的版本",
        },
      },
      {
        seq: 2,
        event_type: "terminal_result_failed",
        status: "error",
        label: "本轮未完成",
        payload: {
          code: "capability_execution_unavailable",
          display_summary: "当前匹配到的能力没有可由助手自动执行的版本，请使用对应专用入口或稍后重试。",
        },
      },
      {
        seq: 3,
        event_type: "failed",
        status: "error",
        label: "执行失败",
        detail: "当前匹配到的能力没有可由助手自动执行的版本，请使用对应专用入口或稍后重试。",
        payload: { code: "capability_execution_unavailable" },
      },
    ],
  });

  const view = derive(message, { progress });
  assert(view.warnings.length === 1, `expected one terminal warning, got ${JSON.stringify(view.warnings)}`);
  assert(view.warnings[0].title === "本轮未完成", `unexpected warning title: ${view.warnings[0].title}`);
  assert(view.warnings[0].text.includes("没有可由助手自动执行"), "terminal warning must use the host summary");
  assert(!view.warnings[0].title.includes("部分步骤失败"), "terminal failure must not be phrased as partial-step failure");
});

function protocolIncidentMessage(options: {
  id: string;
  traceSteps: Record<string, unknown>[];
  warnings: string[];
  events: RunProgressState["events"];
  progressStatus?: string;
}): { message: MessageLike; progress: Record<string, RunProgressState> } {
  return {
    message: {
      id: options.id,
      role: "assistant",
      parts: [
        {
          type: "tool-invocation",
          toolInvocation: {
            toolCallId: "tool-1",
            toolName: "default_agent",
            state: "result",
            result: toolResult({
              trace: { steps: options.traceSteps },
              warnings: options.warnings,
            }),
          },
        },
        { type: "text", text: "已整理完整结果，请在面板中查看。" },
      ],
    },
    progress: {
      "tool-1": {
        runId: "run-1",
        status: options.progressStatus ?? "success",
        events: options.events,
      },
    },
  };
}

function protocolEvent(seq: number, eventType: string, incidentId?: string) {
  return {
    seq,
    event_type: eventType,
    status: eventType === "tool_call_protocol_recovered" ? "done" : "error",
    label: "协议",
    detail: eventType === "tool_call_protocol_recovered"
      ? "模型已返回合法工具参数"
      : "模型返回的工具参数不完整，正在安全恢复",
    payload: incidentId ? { protocol_incident_id: incidentId } : {},
  };
}

function detailByKey(view: ReturnType<typeof derive>, key: string) {
  return view.activityDetails.find((item) => item.key === key);
}

test("a recovered protocol incident keeps the turn successful and shows one neutral detail", () => {
  const { message, progress } = protocolIncidentMessage({
    id: "m-protocol-recovered",
    traceSteps: [
      { tool: "tool_call_protocol_error", code: "invalid_json_arguments", protocol_incident_id: "pi-1" },
      { tool: "tool_call_protocol_retry", retry: 1, protocol_incident_id: "pi-1" },
      { tool: "tool_call_protocol_recovered", retries: 1, protocol_incident_id: "pi-1" },
      { tool: "write_file", status: "success", display_summary: "已写入结果" },
    ],
    warnings: ["tool_runtime_protocol_error:invalid_json_arguments", "tool_call_protocol_recovered"],
    events: [
      protocolEvent(1, "tool_call_protocol_error", "pi-1"),
      protocolEvent(2, "tool_call_protocol_retry", "pi-1"),
      protocolEvent(3, "tool_call_protocol_recovered", "pi-1"),
    ],
  });
  const view = derive(message, { progress });

  assert(view.status === "success", `unexpected status: ${view.status}`);
  assert(view.warnings.length === 0, `unexpected warnings: ${JSON.stringify(view.warnings)}`);
  assert(view.activityDetails.every((item) => item.tone !== "error"), "recovered incident must not be red");
  assert(
    view.activityDetails.some((item) => item.key === "tool-1:protocol-recovered" && item.title === "已自动恢复"),
    "expected the neutral recovered detail",
  );
});

test("an exact failed tool retry that later succeeds does not mark the final result partial", () => {
  const commandArgs = { command: "python3 /work/generate_ppt.py", cwd: "/work" };
  const { message, progress } = protocolIncidentMessage({
    id: "m-execution-recovered",
    traceSteps: [
      { tool: "execute_command", result_preview: "{\"ok\": false}" },
      { tool: "write_file", result_preview: "{\"ok\": true}" },
      { tool: "execute_command", result_preview: "{\"ok\": true}" },
    ],
    warnings: [],
    events: [
      {
        seq: 1,
        event_type: "tool_call_started",
        status: "running",
        label: "execute_command",
        payload: { tool: "execute_command", args: commandArgs },
      },
      {
        seq: 2,
        event_type: "tool_call_failed",
        status: "error",
        label: "execute_command",
        payload: { tool: "execute_command", ok: false, display_summary: "generate_ppt.py" },
      },
      {
        seq: 3,
        event_type: "tool_call_started",
        status: "running",
        label: "execute_command",
        payload: { tool: "execute_command", args: commandArgs },
      },
      {
        seq: 4,
        event_type: "tool_call_finished",
        status: "done",
        label: "execute_command",
        payload: { tool: "execute_command", ok: true, display_summary: "generate_ppt.py" },
      },
      {
        seq: 5,
        event_type: "completed",
        status: "done",
        label: "执行完成",
      },
    ],
  });
  const view = derive(message, { progress });

  assert(view.status === "success", `unexpected status: ${view.status}`);
  assert(view.warnings.length === 0, `unexpected warnings: ${JSON.stringify(view.warnings)}`);
  assert(
    view.activityDetails.some(
      (item) => item.key === "tool-1:execution-recovered"
        && item.title === "已自动恢复"
        && item.summary === "失败步骤重试后已成功",
    ),
    "expected a neutral execution recovery detail",
  );
});

test("a later success with different tool arguments does not hide the earlier failure", () => {
  const { message, progress } = protocolIncidentMessage({
    id: "m-execution-not-recovered",
    traceSteps: [],
    warnings: [],
    events: [
      {
        seq: 1,
        event_type: "tool_call_started",
        status: "running",
        label: "execute_command",
        payload: {
          tool: "execute_command",
          args: { command: "python3 /work/first.py", cwd: "/work" },
        },
      },
      {
        seq: 2,
        event_type: "tool_call_failed",
        status: "error",
        label: "execute_command",
        payload: { tool: "execute_command", ok: false, display_summary: "first.py" },
      },
      {
        seq: 3,
        event_type: "tool_call_started",
        status: "running",
        label: "execute_command",
        payload: {
          tool: "execute_command",
          args: { command: "python3 /work/second.py", cwd: "/work" },
        },
      },
      {
        seq: 4,
        event_type: "tool_call_finished",
        status: "done",
        label: "execute_command",
        payload: { tool: "execute_command", ok: true, display_summary: "second.py" },
      },
    ],
  });
  const view = derive(message, { progress });

  assert(view.status === "partial_success", `unexpected status: ${view.status}`);
  assert(view.warnings.length > 0, "the different failed invocation must remain visible");
  assert(
    !view.activityDetails.some((item) => item.key === "tool-1:execution-recovered"),
    "different arguments must not be paired as a recovery",
  );
});

test("two protocol incidents keep only the unrecovered one red", () => {
  const { message, progress } = protocolIncidentMessage({
    id: "m-protocol-two-incidents",
    traceSteps: [
      { tool: "tool_call_protocol_error", code: "invalid_json_arguments", protocol_incident_id: "pi-1" },
      { tool: "tool_call_protocol_recovered", retries: 1, protocol_incident_id: "pi-1" },
      { tool: "tool_call_protocol_error", code: "invalid_json_arguments", protocol_incident_id: "pi-2" },
      { tool: "tool_call_protocol_exhausted", code: "tool_call_protocol_exhausted", protocol_incident_id: "pi-2" },
    ],
    warnings: ["tool_runtime_protocol_error:invalid_json_arguments", "tool_call_protocol_recovered"],
    events: [
      protocolEvent(1, "tool_call_protocol_error", "pi-1"),
      protocolEvent(2, "tool_call_protocol_recovered", "pi-1"),
      protocolEvent(3, "tool_call_protocol_error", "pi-2"),
      protocolEvent(4, "tool_call_protocol_exhausted", "pi-2"),
    ],
  });
  const view = derive(message, { progress });

  assert(view.status === "partial_success", `unexpected status: ${view.status}`);
  // First cycle stays neutral; only the second cycle is reported as a failure.
  const warningKeys = view.warnings.map((item) => item.key);
  assert(!warningKeys.includes("tool-1:trace-warning:0"), "recovered error step must not warn");
  assert(!warningKeys.includes("tool-1:trace-warning:1"), "recovered step must not warn");
  assert(!warningKeys.includes("tool-1:event-warning:1"), "recovered event must not warn");
  assert(warningKeys.includes("tool-1:trace-warning:2"), "unrecovered error step must warn");
  assert(warningKeys.includes("tool-1:trace-warning:3"), "exhausted step must warn");
  assert(warningKeys.includes("tool-1:event-warning:3"), "unrecovered event must warn");
  assert(warningKeys.includes("tool-1:event-warning:4"), "exhausted event must warn");
  assert(detailByKey(view, "tool-1:event:1")?.tone === "info", "recovered event must be neutral");
  assert(detailByKey(view, "tool-1:event:3")?.tone === "error", "unrecovered event must be red");
  assert(!view.activityDetails.some((item) => item.key === "tool-1:protocol-recovered"), "not all recovered");
  assert(
    view.warnings.some((item) => item.text.includes("tool_call_protocol_exhausted")),
    `expected the unrecovered incident to be reported: ${JSON.stringify(view.warnings)}`,
  );
});

test("a legacy protocol incident without an id stays a reported partial success", () => {
  const { message, progress } = protocolIncidentMessage({
    id: "m-protocol-legacy",
    traceSteps: [
      { tool: "tool_call_protocol_error", code: "invalid_json_arguments" },
      { tool: "tool_call_protocol_recovered", retries: 1 },
    ],
    warnings: ["tool_runtime_protocol_error:invalid_json_arguments", "tool_call_protocol_recovered"],
    events: [
      protocolEvent(1, "tool_call_protocol_error"),
      protocolEvent(2, "tool_call_protocol_recovered"),
    ],
  });
  const view = derive(message, { progress });

  assert(view.status === "partial_success", `unexpected status: ${view.status}`);
  assert(
    view.warnings.some((item) => item.text === "tool_runtime_protocol_error:invalid_json_arguments"),
    `legacy string warning must survive: ${JSON.stringify(view.warnings)}`,
  );
  assert(!view.activityDetails.some((item) => item.key === "tool-1:protocol-recovered"), "no id means no recovery claim");
  const legacyWarningKeys = view.warnings.map((item) => item.key);
  assert(legacyWarningKeys.includes("tool-1:trace-warning:0"), "legacy error step still warns");
  assert(legacyWarningKeys.includes("tool-1:event-warning:1"), "legacy error event still warns");
  assert(detailByKey(view, "tool-1:event:1")?.tone === "error", "legacy error event stays red");
});

test("a recovered incident and a legacy no-id incident together stay reported", () => {
  const { message, progress } = protocolIncidentMessage({
    id: "m-protocol-mixed-legacy",
    traceSteps: [
      { tool: "tool_call_protocol_error", code: "invalid_json_arguments", protocol_incident_id: "pi-1" },
      { tool: "tool_call_protocol_recovered", retries: 1, protocol_incident_id: "pi-1" },
      // Persisted before ids existed: nothing may pair it with a recovery.
      { tool: "tool_call_protocol_error", code: "invalid_json_arguments" },
    ],
    warnings: ["tool_runtime_protocol_error:invalid_json_arguments", "tool_call_protocol_recovered"],
    events: [
      protocolEvent(1, "tool_call_protocol_error", "pi-1"),
      protocolEvent(2, "tool_call_protocol_recovered", "pi-1"),
      protocolEvent(3, "tool_call_protocol_error"),
    ],
  });
  const view = derive(message, { progress });

  assert(view.status === "partial_success", `unexpected status: ${view.status}`);
  assert(
    view.warnings.some((item) => item.text === "tool_runtime_protocol_error:invalid_json_arguments"),
    `legacy string warning must not be suppressed: ${JSON.stringify(view.warnings)}`,
  );
  const mixedWarningKeys = view.warnings.map((item) => item.key);
  assert(!mixedWarningKeys.includes("tool-1:trace-warning:0"), "the identified cycle is still recovered");
  assert(!mixedWarningKeys.includes("tool-1:event-warning:1"), "the identified cycle is still recovered");
  assert(mixedWarningKeys.includes("tool-1:trace-warning:2"), "the legacy error must still be reported");
  assert(mixedWarningKeys.includes("tool-1:event-warning:3"), "the legacy event must still be reported");
  assert(detailByKey(view, "tool-1:event:1")?.tone === "info", "the identified cycle is neutral");
  assert(detailByKey(view, "tool-1:event:3")?.tone === "error", "the legacy error event stays red");
});

test("legacy round-counter copy never reaches Chat activity details", () => {
  const { message, progress } = protocolIncidentMessage({
    id: "m-round-counter",
    traceSteps: [{ tool: "write_file", status: "success", display_summary: "已写入结果" }],
    warnings: [],
    events: [
      {
        seq: 1,
        event_type: "llm_round_started",
        status: "running",
        label: "第 3 轮",
        payload: { round: 3, display_title: "正在规划下一步", display_summary: "第 3 轮" },
      },
      {
        seq: 2,
        event_type: "llm_wait",
        status: "running",
        label: "第 4 轮思考中",
        detail: "已执行 2 步代码，等待模型响应",
        payload: { iteration: 4 },
      },
    ],
  });
  const view = derive(message, { progress });

  const roundStarted = detailByKey(view, "tool-1:event:1");
  assert(roundStarted?.title === "正在规划下一步", `unexpected title: ${roundStarted?.title}`);
  assert(roundStarted?.summary === undefined, `round counter leaked: ${roundStarted?.summary}`);
  const llmWait = detailByKey(view, "tool-1:event:2");
  assert(llmWait?.title === "正在思考…", `unexpected title: ${llmWait?.title}`);
  assert(
    !JSON.stringify(view.activityDetails).includes("轮"),
    `round counter leaked into activity details: ${JSON.stringify(view.activityDetails)}`,
  );
});


test("capacity rejection renders actionable notice from live or reloaded compact receipt", () => {
  const view = derive({
    id: "capacity-failure", role: "assistant",
    parts: [{type: "tool-invocation", toolInvocation: {
      toolCallId: "capacity-call", toolName: "default_agent", state: "result",
      result: compactTerminalResult({status: "failed", error_code: "agent_chat_input_too_large", input_capacity_chars: 200000}),
    }}],
  });
  assert(view.status === "failed", `capacity status: ${view.status}`);
  assert(view.bodies.length === 0);
  for (const phrase of ["200,000", "拆分", "上传", "文件", "尚未生成回答"]) assert(Boolean(view.summary?.includes(phrase)), `missing ${phrase} in ${view.summary}`);
});

if (failed > 0) {
  console.error(`${failed} failed, ${passed} passed`);
  process.exit(1);
}

console.log(`${passed} passed, ${failed} failed`);
