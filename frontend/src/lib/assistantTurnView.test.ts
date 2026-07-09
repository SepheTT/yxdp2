/**
 * Pure function tests for assistant turn projection.
 * Run with: npx tsx src/lib/assistantTurnView.test.ts
 */
import type { ArtifactMeta } from "./api";
import {
  deriveAssistantTurnView,
  hiddenDownloadKey,
  panelKeyForLivePreview,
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
} = {}) {
  const messageBlocks = blocks(message, options.progress);
  return deriveAssistantTurnView({
    message,
    blocks: messageBlocks,
    hiddenPinnedRunDownloads: collectHiddenPinnedRunDownloads(message.parts),
    artifactPreviewByToolCallId: options.previews,
    artifactPanelState: options.panelState,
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
  assert(view.consumedBlockIds.length === 0);
  assert(view.consumedToolCallIds.length === 0);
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
                { tool: "web_fetch", status: "failed", safety_summary: "DNS 解析到非公网地址" },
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
  assert(view.status === "partial_success");
  assert(view.warnings.some((item) => item.text.includes("DNS")));
  assert(view.consumedToolCallIds.includes("tool-1"));
  assert(view.consumedBlockIds.some((id) => id.includes(":text:")));
  assert(view.autoOpenCandidate?.kind === "persisted_artifact");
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
  assert(view.actions.some((action) => action.kind === "open_panel"));
  assert(view.actions.some((action) => action.kind === "download"));
  assert(view.actions.some((action) => action.kind === "save"));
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

test("unknown tools remain fallback and are not consumed", () => {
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
  assert(view.kind === "plain");
  assert(view.consumedToolCallIds.length === 0);
  assert(view.consumedBlockIds.length === 0);
});

if (failed > 0) {
  console.error(`${failed} failed, ${passed} passed`);
  process.exit(1);
}

console.log(`${passed} passed, ${failed} failed`);
