import { parseMessageSegments, type MessageSegment } from "../components/chat/parseArtifacts";
import type { ArtifactMeta } from "./api";
import type { RunProgressState } from "./run-progress";
import {
  buildDefaultAgentProducerSelectedPanelData,
  buildDefaultAgentRichPanelData,
  findProducerSelectedArtifactMeta,
  buildRunSkillPanelData,
  isHiddenPinnedRunSkillPart,
  parseRunSkillResult,
  type RunSkillPanelData,
  type RunSkillResultPayload,
} from "./run-skill-artifacts";

export type MessageRole = "user" | "assistant" | string;

export type ToolInvocationLike = {
  toolCallId?: string;
  toolName?: string;
  args?: unknown;
  state?: string;
  result?: unknown;
};

export type MessagePartLike =
  | { type: "text"; text?: string }
  | { type: "tool-invocation"; toolInvocation?: ToolInvocationLike }
  | { type: string; [key: string]: unknown };

export type MessageLike = {
  id: string;
  role: MessageRole;
  content?: string;
  parts?: MessagePartLike[];
  hasArtifact?: boolean;
  artifact_metas?: ArtifactMeta[];
};

export type DuplicateTextCandidate = {
  toolCallId: string;
  toolBlockId: string;
  artifactId: string;
  runId?: string;
  comparison: "exact" | "normalized-whitespace-exact";
};

export type PrimaryArtifactCandidate = {
  toolCallId: string;
  artifactId: string;
  runId: string;
  meta: ArtifactMeta;
  panelData: RunSkillPanelData;
  producerSelected?: boolean;
};

export type ChatTextBlock = {
  type: "text";
  id: string;
  text: string;
  markdown: boolean;
  streaming?: boolean;
  renderAsPre?: boolean;
  partIndex?: number;
  duplicateOfToolOutput?: DuplicateTextCandidate;
};

export type ChatArtifactBlock = {
  type: "artifact";
  id: string;
  segment: MessageSegment & { type: "artifact" };
  artifactId: string;
  meta?: ArtifactMeta | null;
  isLatestAssistantMessage: boolean;
  partIndex: number;
  segmentIndex: number;
};

export type ChatToolBlock = {
  type: "tool";
  id: string;
  invocation: ToolInvocationLike;
  hiddenPinnedRun: boolean;
  skipReason?: "hidden-pinned-run";
  runProgress?: RunProgressState;
  partIndex: number;
  primaryArtifactCandidate?: PrimaryArtifactCandidate;
};

export type ChatMessageBlock = ChatTextBlock | ChatArtifactBlock | ChatToolBlock;

export type PrimaryArtifactEntryOptions = {
  hasOpenArtifactHandler: boolean;
  isComplete: boolean;
};

export type PrimaryArtifactEntry = {
  artifactId: string;
  toolCallId: string;
  panelData: RunSkillPanelData;
};

export type PrimaryArtifactAutoOpenOptions = {
  isInitialHistoryMessage: boolean;
  hydrated: boolean;
  artifactPanelOpen: boolean;
  autoOpenBlocked: boolean;
  alreadyAutoOpened: boolean;
};

export type DeriveMessageBlocksInput = {
  message: MessageLike;
  isStreaming: boolean;
  chatArtifactsEnabled: boolean;
  isLatestAssistantMessage: boolean;
  isInitialHistoryMessage: boolean;
  runProgressByToolCall: Record<string, RunProgressState>;
};

type ToolCandidate = {
  blockId: string;
  invocation: ToolInvocationLike;
  primaryArtifactCandidate?: PrimaryArtifactCandidate;
};

function isTextPart(part: MessagePartLike): part is { type: "text"; text?: string } {
  return part.type === "text";
}

function isToolInvocationPart(
  part: MessagePartLike,
): part is { type: "tool-invocation"; toolInvocation?: ToolInvocationLike } {
  return part.type === "tool-invocation";
}

function blockId(messageId: string, kind: string, partIndex: number, segmentIndex?: number): string {
  return segmentIndex === undefined
    ? `${messageId}:${kind}:${partIndex}`
    : `${messageId}:${kind}:${partIndex}:${segmentIndex}`;
}

function getToolCallId(invocation: ToolInvocationLike | undefined, fallback: string): string {
  const value = invocation?.toolCallId;
  return typeof value === "string" && value ? value : fallback;
}

function normalizeForWhitespaceExact(value: string): string {
  return value
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map((line) => line.replace(/[ \t]+$/g, ""))
    .join("\n")
    .trim();
}

export function compareDuplicateText(
  text: string,
  output: string,
): DuplicateTextCandidate["comparison"] | null {
  if (text === output) return "exact";
  if (normalizeForWhitespaceExact(text) === normalizeForWhitespaceExact(output)) {
    return "normalized-whitespace-exact";
  }
  return null;
}

function getParsedToolResult(invocation: ToolInvocationLike): RunSkillResultPayload | null {
  return parseRunSkillResult(invocation.result);
}

function getToolResultOutput(invocation: ToolInvocationLike): string | null {
  const parsed = getParsedToolResult(invocation);
  return typeof parsed?.output === "string" ? parsed.output : null;
}

function hasCompetingResultArtifacts(parsed: RunSkillResultPayload): boolean {
  return Array.isArray(parsed.artifacts) && parsed.artifacts.length > 0;
}

function hasProducerSelectedPrimaryArtifact(
  parsed: RunSkillResultPayload,
  meta: ArtifactMeta,
): boolean {
  const projection = parsed.answer_projection;
  if (!projection || typeof projection !== "object") return false;
  if (projection.mode !== "summary_plus_artifact") return false;
  if (projection.primary_artifact !== true) return false;
  if (projection.auto_open !== true) return false;
  if (typeof projection.artifact_id !== "string" || projection.artifact_id !== meta.artifact_id) return false;
  return true;
}

export function primaryArtifactCandidate(
  invocation: ToolInvocationLike,
): PrimaryArtifactCandidate | null {
  const toolCallId = getToolCallId(invocation, "");
  if (!toolCallId) return null;

  const parsed = getParsedToolResult(invocation);
  if (!parsed) return null;

  if (invocation.toolName === "default_agent") {
    const richPanelData = buildDefaultAgentRichPanelData(parsed, toolCallId);
    const richArtifactId = richPanelData?.artifactId;
    const runId = typeof parsed.run_id === "string" ? parsed.run_id : "";
    if (richPanelData && richArtifactId && runId) {
      const meta = (Array.isArray(parsed.artifact_metas) ? parsed.artifact_metas : [])
        .find((candidate) => candidate.artifact_id === richArtifactId);
      return {
        toolCallId,
        artifactId: richArtifactId,
        runId,
        meta: meta || {
          artifact_id: richArtifactId,
          title: richPanelData.title || "生成结果",
          content_type: "text",
          current_version: richPanelData.currentVersion || 1,
          editable: false,
          source_type: "job_run",
        },
        panelData: richPanelData,
        producerSelected: true,
      };
    }
  }

  const metas = Array.isArray(parsed.artifact_metas) ? parsed.artifact_metas : [];
  if (metas.length !== 1) {
    if (invocation.toolName === "default_agent") {
      const meta = findProducerSelectedArtifactMeta(parsed);
      const panelData = buildDefaultAgentProducerSelectedPanelData(parsed, toolCallId);
      const runId = typeof parsed.run_id === "string" ? parsed.run_id : "";
      if (meta && panelData && runId) {
        return {
          toolCallId,
          artifactId: meta.artifact_id,
          runId,
          meta,
          panelData,
          producerSelected: true,
        };
      }
    }
    return null;
  }

  const meta = metas[0];
  if (!meta || meta.source_type !== "job_run") return null;
  if (typeof meta.artifact_id !== "string" || !meta.artifact_id) return null;

  const runId = typeof parsed.run_id === "string" ? parsed.run_id : "";
  if (!runId) return null;
  if (hasCompetingResultArtifacts(parsed)) return null;

  const producerSelected = hasProducerSelectedPrimaryArtifact(parsed, meta);
  const panelData = buildRunSkillPanelData(parsed, toolCallId)
    || (
      invocation.toolName === "default_agent" && producerSelected
        ? buildDefaultAgentProducerSelectedPanelData(parsed, toolCallId)
        : null
    );
  if (!panelData) return null;

  return {
    toolCallId,
    artifactId: meta.artifact_id,
    runId,
    meta,
    panelData,
    producerSelected: producerSelected || undefined,
  };
}

export function duplicateExactAgainstToolOutput(
  text: string,
  tool: ToolCandidate,
): DuplicateTextCandidate | null {
  const output = getToolResultOutput(tool.invocation);
  if (output === null) return null;

  const comparison = compareDuplicateText(text, output);
  if (!comparison) return null;

  const candidate = tool.primaryArtifactCandidate;
  if (!candidate) return null;

  return {
    toolCallId: candidate.toolCallId,
    toolBlockId: tool.blockId,
    artifactId: candidate.artifactId,
    runId: candidate.runId,
    comparison,
  };
}

function findDuplicateCandidate(
  text: string,
  tools: ToolCandidate[],
): DuplicateTextCandidate | undefined {
  const matches = tools
    .map((tool) => duplicateExactAgainstToolOutput(text, tool))
    .filter((candidate): candidate is DuplicateTextCandidate => Boolean(candidate));

  return matches.length === 1 ? matches[0] : undefined;
}

export function primaryArtifactEntryIdForToolBlock(
  block: ChatToolBlock,
  options: PrimaryArtifactEntryOptions,
): string | null {
  return primaryArtifactEntryForToolBlock(block, options)?.artifactId || null;
}

export function primaryArtifactEntryForToolBlock(
  block: ChatToolBlock,
  options: PrimaryArtifactEntryOptions,
): PrimaryArtifactEntry | null {
  if (block.hiddenPinnedRun) return null;
  if (block.invocation.toolName !== "default_agent") return null;
  if (!options.hasOpenArtifactHandler) return null;
  if (!options.isComplete) return null;
  const candidate = block.primaryArtifactCandidate;
  if (!candidate) return null;
  return {
    artifactId: candidate.artifactId,
    toolCallId: candidate.toolCallId,
    panelData: candidate.panelData,
  };
}

export function shouldSuppressDuplicateTextBlock(
  block: ChatTextBlock,
  visibleArtifactEntryIds: ReadonlySet<string>,
): boolean {
  const duplicate = block.duplicateOfToolOutput;
  if (!duplicate) return false;
  return visibleArtifactEntryIds.has(duplicate.artifactId);
}

export function shouldAutoOpenPrimaryArtifactEntry(
  entry: PrimaryArtifactEntry | null | undefined,
  options: PrimaryArtifactAutoOpenOptions,
): entry is PrimaryArtifactEntry {
  if (!entry) return false;
  if (options.isInitialHistoryMessage) return false;
  if (!options.hydrated) return false;
  if (options.artifactPanelOpen) return false;
  if (options.autoOpenBlocked) return false;
  if (options.alreadyAutoOpened) return false;
  return true;
}

function shouldParseArtifactSegments(params: {
  message: MessageLike;
  partIndex: number;
  parts: MessagePartLike[];
  isStreaming: boolean;
  chatArtifactsEnabled: boolean;
  isLatestAssistantMessage: boolean;
  isInitialHistoryMessage: boolean;
}): boolean {
  if (params.message.role === "user") return false;
  if (!params.chatArtifactsEnabled) return false;
  if (params.isStreaming) return false;

  const isLastTextPart = !params.parts.slice(params.partIndex + 1).some(isTextPart);
  if (!isLastTextPart) return false;

  const isAfterAllTools = !params.parts.slice(params.partIndex + 1).some(isToolInvocationPart);
  if (!isAfterAllTools) return false;

  const hasBackendArtifact = params.message.hasArtifact === true;
  const isLiveLatestAssistant = params.isLatestAssistantMessage && !params.isInitialHistoryMessage;
  return hasBackendArtifact || isLiveLatestAssistant;
}

function textBlock(params: {
  message: MessageLike;
  id: string;
  text: string;
  isStreaming: boolean;
  partIndex?: number;
  duplicateOfToolOutput?: DuplicateTextCandidate;
  renderRawArtifactAsPre?: boolean;
}): ChatTextBlock {
  return {
    type: "text",
    id: params.id,
    text: params.text,
    markdown: params.message.role !== "user",
    streaming: params.isStreaming || undefined,
    renderAsPre: params.renderRawArtifactAsPre && params.isStreaming && params.text.includes("<artifact") || undefined,
    partIndex: params.partIndex,
    duplicateOfToolOutput: params.duplicateOfToolOutput,
  };
}

function deriveTextPartBlocks(params: {
  message: MessageLike;
  part: { type: "text"; text?: string };
  partIndex: number;
  input: DeriveMessageBlocksInput;
  parts: MessagePartLike[];
  tools: ToolCandidate[];
}): ChatMessageBlock[] {
  const text = params.part.text ?? "";
  const duplicateOfToolOutput = params.message.role === "assistant"
    ? findDuplicateCandidate(text, params.tools)
    : undefined;

  if (!shouldParseArtifactSegments({
    message: params.message,
    partIndex: params.partIndex,
    parts: params.parts,
    isStreaming: params.input.isStreaming,
    chatArtifactsEnabled: params.input.chatArtifactsEnabled,
    isLatestAssistantMessage: params.input.isLatestAssistantMessage,
    isInitialHistoryMessage: params.input.isInitialHistoryMessage,
  })) {
    return [
      textBlock({
        message: params.message,
        id: blockId(params.message.id, "text", params.partIndex),
        text,
        isStreaming: params.input.isStreaming,
        partIndex: params.partIndex,
        duplicateOfToolOutput,
        renderRawArtifactAsPre: true,
      }),
    ];
  }

  const segments = parseMessageSegments(text);
  const hasArtifactSegment = segments.some((segment) => segment.type === "artifact");
  if (!hasArtifactSegment) {
    return [
      textBlock({
        message: params.message,
        id: blockId(params.message.id, "text", params.partIndex),
        text,
        isStreaming: params.input.isStreaming,
        partIndex: params.partIndex,
        duplicateOfToolOutput,
        renderRawArtifactAsPre: true,
      }),
    ];
  }

  const metas = params.message.artifact_metas || [];
  const meta = metas[0] || null;
  const artifactId = meta?.artifact_id || `live-${params.message.id}-0`;

  return segments.map((segment, segmentIndex): ChatMessageBlock => {
    if (segment.type === "text") {
      return textBlock({
        message: params.message,
        id: blockId(params.message.id, "text", params.partIndex, segmentIndex),
        text: segment.content,
        isStreaming: params.input.isStreaming,
        partIndex: params.partIndex,
      });
    }
    return {
      type: "artifact",
      id: blockId(params.message.id, "artifact", params.partIndex, segmentIndex),
      segment,
      artifactId,
      meta,
      isLatestAssistantMessage: params.input.isLatestAssistantMessage,
      partIndex: params.partIndex,
      segmentIndex,
    };
  });
}

function deriveToolPartBlock(params: {
  message: MessageLike;
  part: { type: "tool-invocation"; toolInvocation?: ToolInvocationLike };
  partIndex: number;
  parts: MessagePartLike[];
  runProgressByToolCall: Record<string, RunProgressState>;
}): ChatToolBlock {
  const invocation = params.part.toolInvocation || {};
  const id = blockId(params.message.id, "tool", params.partIndex);
  const toolCallId = getToolCallId(invocation, id);
  const hiddenPinnedRun = isHiddenPinnedRunSkillPart(params.parts, params.partIndex);

  return {
    type: "tool",
    id,
    invocation,
    hiddenPinnedRun,
    skipReason: hiddenPinnedRun ? "hidden-pinned-run" : undefined,
    runProgress: params.runProgressByToolCall[toolCallId],
    partIndex: params.partIndex,
    primaryArtifactCandidate: primaryArtifactCandidate(invocation) || undefined,
  };
}

function collectToolCandidates(
  message: MessageLike,
  parts: MessagePartLike[],
  beforePartIndex?: number,
): ToolCandidate[] {
  return parts.flatMap((part, partIndex): ToolCandidate[] => {
    if (beforePartIndex !== undefined && partIndex >= beforePartIndex) return [];
    if (!isToolInvocationPart(part)) return [];
    const invocation = part.toolInvocation || {};
    return [{
      blockId: blockId(message.id, "tool", partIndex),
      invocation,
      primaryArtifactCandidate: primaryArtifactCandidate(invocation) || undefined,
    }];
  });
}

export function deriveMessageBlocks(input: DeriveMessageBlocksInput): ChatMessageBlock[] {
  const parts = input.message.parts || [];
  if (parts.length === 0) {
    return [
      textBlock({
        message: input.message,
        id: blockId(input.message.id, "content", 0),
        text: input.message.content || "",
        isStreaming: input.isStreaming,
      }),
    ];
  }

  const blocks: ChatMessageBlock[] = [];

  for (let partIndex = 0; partIndex < parts.length; partIndex += 1) {
    const part = parts[partIndex];
    if (isTextPart(part)) {
      const previousTools = collectToolCandidates(input.message, parts, partIndex);
      blocks.push(...deriveTextPartBlocks({
        message: input.message,
        part,
        partIndex,
        input,
        parts,
        tools: previousTools,
      }));
      continue;
    }

    if (isToolInvocationPart(part)) {
      blocks.push(deriveToolPartBlock({
        message: input.message,
        part,
        partIndex,
        parts,
        runProgressByToolCall: input.runProgressByToolCall,
      }));
    }
  }

  return blocks;
}
