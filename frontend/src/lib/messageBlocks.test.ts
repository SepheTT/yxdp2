/**
 * Pure function tests for chat message block derivation.
 * Run with: npx tsx src/lib/messageBlocks.test.ts
 */
import type { ArtifactMeta } from "./api";
import {
  compareDuplicateText,
  deriveMessageBlocks,
  duplicateExactAgainstToolOutput,
  primaryArtifactEntryIdForToolBlock,
  primaryArtifactCandidate,
  shouldAutoOpenPrimaryArtifactEntry,
  shouldSuppressDuplicateTextBlock,
  type ChatMessageBlock,
  type MessageLike,
  type ToolInvocationLike,
} from "./messageBlocks";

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
    title: "Default Agent 输出",
    content_type: "markdown",
    current_version: 1,
    editable: true,
    source_type: "job_run",
    ...overrides,
  };
}

function longMarkdown(label = "Drug list"): string {
  return `# ${label}\n\n${"| 序号 | 药品名称 |\n| --- | --- |\n".repeat(20)}`;
}

function longText(label = "Drug list"): string {
  return Array.from({ length: 20 }, (_, i) => `${i + 1}. ${label} ${i + 1}`).join("\n");
}

function shortMultilineMarkdown(label = "Drug list"): string {
  return Array.from({ length: 24 }, (_, i) => `${i + 1}. ${label} ${i + 1}`).join("\n");
}

function resultPayload(overrides: Record<string, unknown> = {}): string {
  return JSON.stringify({
    skill_name: "助手",
    output: longMarkdown(),
    output_format: "markdown",
    runtime_mode: "deep_agent",
    run_id: "run-1",
    artifact_metas: [meta()],
    ...overrides,
  });
}

function defaultInput(message: MessageLike) {
  return {
    message,
    isStreaming: false,
    chatArtifactsEnabled: true,
    isLatestAssistantMessage: false,
    isInitialHistoryMessage: true,
    runProgressByToolCall: {},
  };
}

function blockTypes(blocks: ChatMessageBlock[]): string[] {
  return blocks.map((block) => block.type);
}

console.log("messageBlocks tests:");

test("text-only assistant message produces one text block", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m1",
    role: "assistant",
    content: "hello",
    parts: [{ type: "text", text: "hello" }],
  }));

  assert(blocks.length === 1);
  assert(blocks[0].type === "text");
  if (blocks[0].type === "text") {
    assert(blocks[0].text === "hello");
    assert(blocks[0].markdown === true);
  }
});

test("user text-only message stays text-only and does not parse artifacts", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-user",
    role: "user",
    content: "",
    parts: [{ type: "text", text: '<artifact type="markdown" title="X"># x</artifact>' }],
    hasArtifact: true,
  }));

  assert(blocks.length === 1);
  assert(blocks[0].type === "text");
  if (blocks[0].type === "text") {
    assert(blocks[0].markdown === false);
    assert(blocks[0].text.includes("<artifact"));
  }
});

test("complete artifact text produces text/artifact/text sequence when enabled", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-art",
    role: "assistant",
    content: "",
    hasArtifact: true,
    artifact_metas: [meta({ artifact_id: "art-real" })],
    parts: [{
      type: "text",
      text: 'Before\n<artifact type="markdown" title="Demo"># Demo</artifact>\nAfter',
    }],
  }));

  assert(blockTypes(blocks).join(",") === "text,artifact,text");
  assert(blocks[1].type === "artifact");
  if (blocks[1].type === "artifact") {
    assert(blocks[1].artifactId === "art-real");
    assert(blocks[1].meta?.artifact_id === "art-real");
  }
});

test("artifact parsing disabled produces one text block", () => {
  const blocks = deriveMessageBlocks({
    ...defaultInput({
      id: "m-disabled",
      role: "assistant",
      content: "",
      hasArtifact: true,
      parts: [{ type: "text", text: '<artifact type="markdown" title="Demo"># Demo</artifact>' }],
    }),
    chatArtifactsEnabled: false,
  });

  assert(blocks.length === 1);
  assert(blocks[0].type === "text");
});

test("streaming incomplete artifact produces one streaming pre text block", () => {
  const blocks = deriveMessageBlocks({
    ...defaultInput({
      id: "m-streaming",
      role: "assistant",
      content: "",
      parts: [{ type: "text", text: '<artifact type="markdown" title="Demo"># partial' }],
    }),
    isStreaming: true,
    isLatestAssistantMessage: true,
    isInitialHistoryMessage: false,
  });

  assert(blocks.length === 1);
  assert(blocks[0].type === "text");
  if (blocks[0].type === "text") {
    assert(blocks[0].streaming === true);
    assert(blocks[0].renderAsPre === true);
  }
});

test("tool invocation produces one tool block with parsed progress", () => {
  const blocks = deriveMessageBlocks({
    ...defaultInput({
      id: "m-tool",
      role: "assistant",
      content: "",
      parts: [{
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "tool-1",
          toolName: "run_skill",
          state: "result",
          result: resultPayload(),
        },
      }],
    }),
    runProgressByToolCall: {
      "tool-1": {
        runId: "run-1",
        status: "success",
        events: [{ seq: 1, event_type: "done", status: "success", label: "done" }],
      },
    },
  });

  assert(blocks.length === 1);
  assert(blocks[0].type === "tool");
  if (blocks[0].type === "tool") {
    assert(blocks[0].runProgress?.status === "success");
    assert(blocks[0].primaryArtifactCandidate?.artifactId === "art-1");
  }
});

test("hidden pinned run produces an explicit skipped tool block", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-pinned",
    role: "assistant",
    content: "",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "pinned-run-1",
          toolName: "run_skill",
          state: "result",
          result: JSON.stringify({
            run_id: "run-1",
            artifacts: [{ name: "report.docx" }],
          }),
        },
      },
      { type: "text", text: "done" },
    ],
  }));

  assert(blocks[0].type === "tool");
  if (blocks[0].type === "tool") {
    assert(blocks[0].hiddenPinnedRun === true);
    assert(blocks[0].skipReason === "hidden-pinned-run");
  }
});

test("missing or invalid tool result JSON still produces a safe tool block", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-invalid-tool",
    role: "assistant",
    content: "",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "tool-invalid",
        toolName: "default_agent",
        state: "result",
        result: "{not-json",
      },
    }],
  }));

  assert(blocks.length === 1);
  assert(blocks[0].type === "tool");
  if (blocks[0].type === "tool") {
    assert(!blocks[0].primaryArtifactCandidate);
  }
});

test("artifact meta id wins over live temp id", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-meta",
    role: "assistant",
    content: "",
    hasArtifact: true,
    artifact_metas: [meta({ artifact_id: "art-meta" })],
    parts: [{ type: "text", text: '<artifact type="markdown" title="Demo"># Demo</artifact>' }],
  }));

  assert(blocks[0].type === "artifact");
  if (blocks[0].type === "artifact") {
    assert(blocks[0].artifactId === "art-meta");
  }
});

test("hasBackendArtifact=true permits artifact parsing", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-backend",
    role: "assistant",
    content: "",
    hasArtifact: true,
    parts: [{ type: "text", text: '<artifact type="markdown" title="Demo"># Demo</artifact>' }],
  }));

  assert(blocks[0].type === "artifact");
});

test("latest live assistant message permits artifact parsing when not initial history", () => {
  const blocks = deriveMessageBlocks({
    ...defaultInput({
      id: "m-live",
      role: "assistant",
      content: "",
      parts: [{ type: "text", text: '<artifact type="markdown" title="Demo"># Demo</artifact>' }],
    }),
    isLatestAssistantMessage: true,
    isInitialHistoryMessage: false,
  });

  assert(blocks[0].type === "artifact");
  if (blocks[0].type === "artifact") {
    assert(blocks[0].artifactId === "live-m-live-0");
  }
});

test("latest assistant message from initial history does not parse without backend artifact", () => {
  const blocks = deriveMessageBlocks({
    ...defaultInput({
      id: "m-live-history",
      role: "assistant",
      content: "",
      parts: [{ type: "text", text: '<artifact type="markdown" title="Demo"># Demo</artifact>' }],
    }),
    isLatestAssistantMessage: true,
    isInitialHistoryMessage: true,
  });

  assert(blocks.length === 1);
  assert(blocks[0].type === "text");
});

test("neither backend artifact nor latest-live condition means no artifact parsing", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-no-art",
    role: "assistant",
    content: "",
    parts: [{ type: "text", text: '<artifact type="markdown" title="Demo"># Demo</artifact>' }],
  }));

  assert(blocks.length === 1);
  assert(blocks[0].type === "text");
});

test("[text, tool, text] only parses the final text after all tools", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-order",
    role: "assistant",
    content: "",
    hasArtifact: true,
    parts: [
      { type: "text", text: '<artifact type="markdown" title="Early"># Early</artifact>' },
      {
        type: "tool-invocation",
        toolInvocation: { toolCallId: "tool-1", toolName: "run_skill", state: "result", result: "{}" },
      },
      { type: "text", text: '<artifact type="markdown" title="Late"># Late</artifact>' },
    ],
  }));

  assert(blockTypes(blocks).join(",") === "text,tool,artifact");
  assert(blocks[0].type === "text");
  if (blocks[0].type === "text") assert(blocks[0].text.includes("Early"));
});

test("[text, text] only parses the final text part", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-two-texts",
    role: "assistant",
    content: "",
    hasArtifact: true,
    parts: [
      { type: "text", text: '<artifact type="markdown" title="First"># First</artifact>' },
      { type: "text", text: '<artifact type="markdown" title="Second"># Second</artifact>' },
    ],
  }));

  assert(blockTypes(blocks).join(",") === "text,artifact");
  assert(blocks[0].type === "text");
  if (blocks[0].type === "text") assert(blocks[0].text.includes("First"));
  assert(blocks[1].type === "artifact");
  if (blocks[1].type === "artifact") assert(blocks[1].segment.title === "Second");
});

test("earlier text parts before tool invocations never parse artifacts", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-before-tool",
    role: "assistant",
    content: "",
    hasArtifact: true,
    parts: [
      { type: "text", text: '<artifact type="markdown" title="Before"># Before</artifact>' },
      {
        type: "tool-invocation",
        toolInvocation: { toolCallId: "tool-1", toolName: "run_skill", state: "result", result: "{}" },
      },
    ],
  }));

  assert(blockTypes(blocks).join(",") === "text,tool");
});

test("output order preserves current message part order", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-preserve-order",
    role: "assistant",
    content: "",
    parts: [
      { type: "text", text: "A" },
      {
        type: "tool-invocation",
        toolInvocation: { toolCallId: "tool-1", toolName: "default_agent", state: "result", result: "{}" },
      },
      { type: "text", text: "B" },
    ],
  }));

  assert(blockTypes(blocks).join(",") === "text,tool,text");
});

test("multiple artifact metas preserve current first-meta behavior for inline artifacts", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-multi-meta",
    role: "assistant",
    content: "",
    hasArtifact: true,
    artifact_metas: [
      meta({ artifact_id: "art-first" }),
      meta({ artifact_id: "art-second" }),
    ],
    parts: [{ type: "text", text: '<artifact type="markdown" title="Demo"># Demo</artifact>' }],
  }));

  assert(blocks[0].type === "artifact");
  if (blocks[0].type === "artifact") {
    assert(blocks[0].artifactId === "art-first");
  }
});

test("exact duplicate default_agent output is marked as artifact-backed duplicate candidate", () => {
  const output = longMarkdown("All drugs");
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-duplicate",
    role: "assistant",
    content: output,
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "default-agent-1",
          toolName: "default_agent",
          state: "result",
          result: resultPayload({ output, run_id: "run-dup" }),
        },
      },
      { type: "text", text: output },
    ],
  }));

  assert(blocks[0].type === "tool");
  assert(blocks[1].type === "text");
  if (blocks[1].type === "text") {
    assert(blocks[1].duplicateOfToolOutput?.toolCallId === "default-agent-1");
    assert(blocks[1].duplicateOfToolOutput?.artifactId === "art-1");
    assert(blocks[1].duplicateOfToolOutput?.comparison === "exact");
  }
});

test("duplicate text is suppressed only after a visible artifact entry is emitted", () => {
  const output = longMarkdown("Visible entry");
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-visible-entry",
    role: "assistant",
    content: output,
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "default-agent-visible",
          toolName: "default_agent",
          state: "result",
          result: resultPayload({ output }),
        },
      },
      { type: "text", text: output },
    ],
  }));

  assert(blocks[0].type === "tool");
  assert(blocks[1].type === "text");
  if (blocks[0].type === "tool" && blocks[1].type === "text") {
    assert(!shouldSuppressDuplicateTextBlock(blocks[1], new Set()));

    const entryId = primaryArtifactEntryIdForToolBlock(blocks[0], {
      hasOpenArtifactHandler: true,
      isComplete: true,
    });
    assert(entryId === "art-1");
    if (!entryId) throw new Error("expected primary artifact entry id");

    assert(shouldSuppressDuplicateTextBlock(blocks[1], new Set([entryId])));
  }
});

test("primary artifact entry requires default_agent, completion, and panel handler", () => {
  const output = longMarkdown("Entry gates");
  const defaultAgentBlocks = deriveMessageBlocks(defaultInput({
    id: "m-entry-default-agent",
    role: "assistant",
    content: output,
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "default-agent-entry",
        toolName: "default_agent",
        state: "result",
        result: resultPayload({ output }),
      },
    }],
  }));
  const runSkillBlocks = deriveMessageBlocks(defaultInput({
    id: "m-entry-run-skill",
    role: "assistant",
    content: output,
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "run-skill-entry",
        toolName: "run_skill",
        state: "result",
        result: resultPayload({ output }),
      },
    }],
  }));

  assert(defaultAgentBlocks[0].type === "tool");
  assert(runSkillBlocks[0].type === "tool");
  if (defaultAgentBlocks[0].type === "tool" && runSkillBlocks[0].type === "tool") {
    assert(primaryArtifactEntryIdForToolBlock(defaultAgentBlocks[0], {
      hasOpenArtifactHandler: true,
      isComplete: true,
    }) === "art-1");
    assert(primaryArtifactEntryIdForToolBlock(defaultAgentBlocks[0], {
      hasOpenArtifactHandler: false,
      isComplete: true,
    }) === null);
    assert(primaryArtifactEntryIdForToolBlock(defaultAgentBlocks[0], {
      hasOpenArtifactHandler: true,
      isComplete: false,
    }) === null);
    assert(primaryArtifactEntryIdForToolBlock(runSkillBlocks[0], {
      hasOpenArtifactHandler: true,
      isComplete: true,
    }) === null);
  }
});

test("long text job_run artifact can be a default_agent primary entry without enabling run_skill primary entry", () => {
  const output = longText("Text artifact");
  const textResult = resultPayload({
    output,
    output_format: "text",
    artifact_metas: [meta({ content_type: "text", artifact_id: "art-text" })],
  });
  const defaultAgentBlocks = deriveMessageBlocks(defaultInput({
    id: "m-text-entry-default-agent",
    role: "assistant",
    content: output,
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "default-agent-text-entry",
        toolName: "default_agent",
        state: "result",
        result: textResult,
      },
    }],
  }));
  const runSkillBlocks = deriveMessageBlocks(defaultInput({
    id: "m-text-entry-run-skill",
    role: "assistant",
    content: output,
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "run-skill-text-entry",
        toolName: "run_skill",
        state: "result",
        result: textResult,
      },
    }],
  }));

  assert(defaultAgentBlocks[0].type === "tool");
  assert(runSkillBlocks[0].type === "tool");
  if (defaultAgentBlocks[0].type === "tool" && runSkillBlocks[0].type === "tool") {
    assert(defaultAgentBlocks[0].primaryArtifactCandidate?.panelData.type === "text");
    assert(primaryArtifactEntryIdForToolBlock(defaultAgentBlocks[0], {
      hasOpenArtifactHandler: true,
      isComplete: true,
    }) === "art-text");
    assert(primaryArtifactEntryIdForToolBlock(runSkillBlocks[0], {
      hasOpenArtifactHandler: true,
      isComplete: true,
    }) === null);
  }
});

test("producer answer projection marks matching primary artifact candidate for auto-open", () => {
  const output = longText("Projected text artifact");
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-producer-selected-entry",
    role: "assistant",
    content: "已生成完整结果，已保存为 Artifact。",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "default-agent-producer-entry",
        toolName: "default_agent",
        state: "result",
        result: resultPayload({
          output,
          output_format: "text",
          artifact_metas: [meta({ content_type: "text", artifact_id: "art-text" })],
          answer_projection: {
            mode: "summary_plus_artifact",
            primary_artifact: true,
            auto_open: true,
            artifact_id: "art-text",
          },
        }),
      },
    }],
  }));

  assert(blocks[0].type === "tool");
  if (blocks[0].type === "tool") {
    assert(blocks[0].primaryArtifactCandidate?.artifactId === "art-text");
    assert(blocks[0].primaryArtifactCandidate?.producerSelected === true);
  }
});

test("producer-selected short multiline markdown can be a default_agent primary entry", () => {
  const output = shortMultilineMarkdown("Rx");
  assert(output.length < 500);
  const projectedResult = resultPayload({
    output,
    output_format: "markdown",
    artifact_metas: [meta({ content_type: "markdown", artifact_id: "art-markdown" })],
    answer_projection: {
      mode: "summary_plus_artifact",
      primary_artifact: true,
      auto_open: true,
      artifact_id: "art-markdown",
    },
  });

  const defaultAgentBlocks = deriveMessageBlocks(defaultInput({
    id: "m-producer-short-markdown",
    role: "assistant",
    content: "已生成完整结果，已保存为 Artifact。",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "default-agent-short-markdown",
        toolName: "default_agent",
        state: "result",
        result: projectedResult,
      },
    }],
  }));
  const runSkillBlocks = deriveMessageBlocks(defaultInput({
    id: "m-run-skill-short-markdown",
    role: "assistant",
    content: "done",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "run-skill-short-markdown",
        toolName: "run_skill",
        state: "result",
        result: projectedResult,
      },
    }],
  }));

  assert(defaultAgentBlocks[0].type === "tool");
  assert(runSkillBlocks[0].type === "tool");
  if (defaultAgentBlocks[0].type === "tool" && runSkillBlocks[0].type === "tool") {
    assert(defaultAgentBlocks[0].primaryArtifactCandidate?.artifactId === "art-markdown");
    assert(defaultAgentBlocks[0].primaryArtifactCandidate?.producerSelected === true);
    assert(defaultAgentBlocks[0].primaryArtifactCandidate?.panelData.type === "markdown");
    assert(defaultAgentBlocks[0].primaryArtifactCandidate?.panelData.code === output);
    assert(primaryArtifactEntryIdForToolBlock(defaultAgentBlocks[0], {
      hasOpenArtifactHandler: true,
      isComplete: true,
    }) === "art-markdown");
    assert(!runSkillBlocks[0].primaryArtifactCandidate);
  }
});

test("file_summary projection does not create a short markdown primary entry", () => {
  const output = shortMultilineMarkdown("Fs");
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-file-summary-short-markdown",
    role: "assistant",
    content: "已生成文件。",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "default-agent-file-summary",
        toolName: "default_agent",
        state: "result",
        result: resultPayload({
          output,
          output_format: "markdown",
          artifact_metas: [meta({ content_type: "markdown", artifact_id: "art-file-summary" })],
          answer_projection: {
            mode: "file_summary_plus_artifact",
            primary_artifact: false,
            auto_open: false,
            artifact_id: "art-file-summary",
          },
        }),
      },
    }],
  }));

  assert(blocks[0].type === "tool");
  if (blocks[0].type === "tool") {
    assert(!blocks[0].primaryArtifactCandidate);
  }
});

test("rich projection creates a default_agent primary entry even with fallback files", () => {
  const richResult = resultPayload({
    output: "已生成表格 Artifact。",
    output_format: "markdown",
    artifacts: [{ name: "medications.md", path: "medications.md" }],
    artifact_metas: [meta({ artifact_id: "art-med", content_type: "markdown" })],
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
            columns: [{ key: "name", label: "药品", type: "text" }],
            rows: [{ name: "阿司匹林" }],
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
  });

  const defaultAgentBlocks = deriveMessageBlocks(defaultInput({
    id: "m-rich-default-agent",
    role: "assistant",
    content: "已生成表格 Artifact。",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "default-agent-rich",
        toolName: "default_agent",
        state: "result",
        result: richResult,
      },
    }],
  }));
  const runSkillBlocks = deriveMessageBlocks(defaultInput({
    id: "m-rich-run-skill",
    role: "assistant",
    content: "done",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "run-skill-rich",
        toolName: "run_skill",
        state: "result",
        result: richResult,
      },
    }],
  }));

  assert(defaultAgentBlocks[0].type === "tool");
  assert(runSkillBlocks[0].type === "tool");
  if (defaultAgentBlocks[0].type === "tool" && runSkillBlocks[0].type === "tool") {
    const candidate = defaultAgentBlocks[0].primaryArtifactCandidate;
    assert(candidate?.artifactId === "art-med");
    assert(candidate?.producerSelected === true);
    assert(candidate?.panelData.richArtifact?.renderer === "table.v1");
    assert(primaryArtifactEntryIdForToolBlock(defaultAgentBlocks[0], {
      hasOpenArtifactHandler: true,
      isComplete: true,
    }) === "art-med");
    assert(!runSkillBlocks[0].primaryArtifactCandidate);
  }
});

test("producer answer projection must match the primary artifact id", () => {
  const output = longText("Mismatched projected text artifact");
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-producer-mismatch",
    role: "assistant",
    content: "已生成完整结果，已保存为 Artifact。",
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "default-agent-producer-mismatch",
        toolName: "default_agent",
        state: "result",
        result: resultPayload({
          output,
          output_format: "text",
          artifact_metas: [meta({ content_type: "text", artifact_id: "art-text" })],
          answer_projection: {
            mode: "summary_plus_artifact",
            primary_artifact: true,
            auto_open: true,
            artifact_id: "art-other",
          },
        }),
      },
    }],
  }));

  assert(blocks[0].type === "tool");
  if (blocks[0].type === "tool") {
    assert(blocks[0].primaryArtifactCandidate?.artifactId === "art-text");
    assert(!blocks[0].primaryArtifactCandidate?.producerSelected);
  }
});

test("primary artifact auto-open requires live hydrated suppressed output and no panel conflict", () => {
  const output = longMarkdown("Auto open gates");
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-auto-open-gates",
    role: "assistant",
    content: output,
    parts: [{
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "default-agent-auto-open",
        toolName: "default_agent",
        state: "result",
        result: resultPayload({ output }),
      },
    }],
  }));

  assert(blocks[0].type === "tool");
  if (blocks[0].type === "tool") {
    const entryId = primaryArtifactEntryIdForToolBlock(blocks[0], {
      hasOpenArtifactHandler: true,
      isComplete: true,
    });
    assert(entryId === "art-1");

    const entry = blocks[0].primaryArtifactCandidate
      ? {
        artifactId: blocks[0].primaryArtifactCandidate.artifactId,
        toolCallId: blocks[0].primaryArtifactCandidate.toolCallId,
        panelData: blocks[0].primaryArtifactCandidate.panelData,
      }
      : null;
    assert(shouldAutoOpenPrimaryArtifactEntry(entry, {
      isInitialHistoryMessage: false,
      hydrated: true,
      artifactPanelOpen: false,
      autoOpenBlocked: false,
      alreadyAutoOpened: false,
    }));
    assert(!shouldAutoOpenPrimaryArtifactEntry(entry, {
      isInitialHistoryMessage: true,
      hydrated: true,
      artifactPanelOpen: false,
      autoOpenBlocked: false,
      alreadyAutoOpened: false,
    }));
    assert(!shouldAutoOpenPrimaryArtifactEntry(entry, {
      isInitialHistoryMessage: false,
      hydrated: false,
      artifactPanelOpen: false,
      autoOpenBlocked: false,
      alreadyAutoOpened: false,
    }));
    assert(!shouldAutoOpenPrimaryArtifactEntry(entry, {
      isInitialHistoryMessage: false,
      hydrated: true,
      artifactPanelOpen: true,
      autoOpenBlocked: false,
      alreadyAutoOpened: false,
    }));
    assert(!shouldAutoOpenPrimaryArtifactEntry(entry, {
      isInitialHistoryMessage: false,
      hydrated: true,
      artifactPanelOpen: false,
      autoOpenBlocked: true,
      alreadyAutoOpened: false,
    }));
    assert(!shouldAutoOpenPrimaryArtifactEntry(entry, {
      isInitialHistoryMessage: false,
      hydrated: true,
      artifactPanelOpen: false,
      autoOpenBlocked: false,
      alreadyAutoOpened: true,
    }));
  }
});

test("normalized-whitespace duplicate is marked without collapsing semantic text", () => {
  const output = `${longMarkdown("Whitespace")}\n`;
  const text = longMarkdown("Whitespace").replace(/\n/g, "\r\n");
  assert(compareDuplicateText(text, output) === "normalized-whitespace-exact");
});

test("derive marks normalized-whitespace duplicate candidates", () => {
  const output = `${longMarkdown("Whitespace derive")}\n`;
  const text = longMarkdown("Whitespace derive").replace(/\n/g, "\r\n");
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-whitespace-duplicate",
    role: "assistant",
    content: text,
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "default-agent-1",
          toolName: "default_agent",
          state: "result",
          result: resultPayload({ output }),
        },
      },
      { type: "text", text },
    ],
  }));

  assert(blocks[1].type === "text");
  if (blocks[1].type === "text") {
    assert(blocks[1].duplicateOfToolOutput?.comparison === "normalized-whitespace-exact");
  }
});

test("near-duplicate text is not marked as duplicate", () => {
  const output = longMarkdown("All drugs");
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-near-duplicate",
    role: "assistant",
    content: output,
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "default-agent-1",
          toolName: "default_agent",
          state: "result",
          result: resultPayload({ output }),
        },
      },
      { type: "text", text: `${output}\n\nExtra explanation` },
    ],
  }));

  assert(blocks[1].type === "text");
  if (blocks[1].type === "text") {
    assert(!blocks[1].duplicateOfToolOutput);
  }
});

test("duplicate candidates only match tool outputs before the text part", () => {
  const output = longMarkdown("Future tool");
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-future-tool",
    role: "assistant",
    content: output,
    parts: [
      { type: "text", text: output },
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "default-agent-future",
          toolName: "default_agent",
          state: "result",
          result: resultPayload({ output }),
        },
      },
    ],
  }));

  assert(blocks[0].type === "text");
  if (blocks[0].type === "text") {
    assert(!blocks[0].duplicateOfToolOutput);
  }
});

test("missing artifact meta means no duplicate candidate", () => {
  const output = longMarkdown("No meta");
  const invocation: ToolInvocationLike = {
    toolCallId: "default-agent-1",
    toolName: "default_agent",
    state: "result",
    result: resultPayload({ output, artifact_metas: [] }),
  };

  assert(!primaryArtifactCandidate(invocation));
  assert(!duplicateExactAgainstToolOutput(output, {
    blockId: "tool-block",
    invocation,
    primaryArtifactCandidate: primaryArtifactCandidate(invocation) || undefined,
  }));
});

test("multiple artifact metas without producer selection means no primary artifact candidate", () => {
  const invocation: ToolInvocationLike = {
    toolCallId: "default-agent-1",
    toolName: "default_agent",
    state: "result",
    result: resultPayload({
      artifact_metas: [meta({ artifact_id: "art-a" }), meta({ artifact_id: "art-b" })],
    }),
  };

  assert(!primaryArtifactCandidate(invocation));
});

test("multiple artifact metas can use producer-selected primary artifact", () => {
  const invocation: ToolInvocationLike = {
    toolCallId: "default-agent-multi-primary",
    toolName: "default_agent",
    state: "result",
    result: resultPayload({
      artifact_metas: [
        meta({ artifact_id: "art-a", title: "A" }),
        meta({ artifact_id: "art-b", title: "B" }),
      ],
      answer_projection: {
        mode: "summary_plus_artifact",
        primary_artifact: true,
        auto_open: true,
        artifact_id: "art-b",
      },
    }),
  };

  const candidate = primaryArtifactCandidate(invocation);
  assert(candidate?.artifactId === "art-b");
  assert(candidate?.producerSelected === true);
});

test("empty artifact id means no primary artifact candidate", () => {
  const invocation: ToolInvocationLike = {
    toolCallId: "default-agent-empty-artifact-id",
    toolName: "default_agent",
    state: "result",
    result: resultPayload({
      artifact_metas: [meta({ artifact_id: "" })],
    }),
  };

  assert(!primaryArtifactCandidate(invocation));
});

test("competing generated files mean no primary artifact candidate", () => {
  const invocation: ToolInvocationLike = {
    toolCallId: "default-agent-1",
    toolName: "default_agent",
    state: "result",
    result: resultPayload({
      artifacts: [{ name: "report.docx", path: "report.docx" }],
    }),
  };

  assert(!primaryArtifactCandidate(invocation));
});

test("primary artifact candidate requires panel data that can open the output", () => {
  const invocation: ToolInvocationLike = {
    toolCallId: "default-agent-1",
    toolName: "default_agent",
    state: "result",
    result: resultPayload({
      output: "short markdown",
      output_format: "markdown",
    }),
  };

  assert(!primaryArtifactCandidate(invocation));
});

test("fallback content without parts produces one text block", () => {
  const blocks = deriveMessageBlocks(defaultInput({
    id: "m-fallback",
    role: "assistant",
    content: "fallback content",
  }));

  assert(blocks.length === 1);
  assert(blocks[0].type === "text");
  if (blocks[0].type === "text") {
    assert(blocks[0].text === "fallback content");
  }
});

test("fallback streaming content with raw artifact keeps old markdown path", () => {
  const blocks = deriveMessageBlocks({
    ...defaultInput({
      id: "m-fallback-streaming-artifact",
      role: "assistant",
      content: '<artifact type="markdown" title="Partial"># partial',
    }),
    isStreaming: true,
  });

  assert(blocks.length === 1);
  assert(blocks[0].type === "text");
  if (blocks[0].type === "text") {
    assert(blocks[0].streaming === true);
    assert(blocks[0].text.includes("<artifact"));
    assert(!blocks[0].renderAsPre);
  }
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
