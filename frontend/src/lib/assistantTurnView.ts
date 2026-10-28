import type { ArtifactPanelData } from "@/components/chat/ArtifactPanel";
import { chatReviewFailureMessage } from "./chat-review-failure";
import {
  buildArtifactMetaPanelData,
  buildDefaultAgentProducerSelectedPanelData,
  buildDefaultAgentRichPanelData,
  buildDefaultAgentRichPanelDataFromProjection,
  buildRunSkillAutoOpenPanelData,
  buildRunSkillPanelData,
  checkRunnerReportFromRunSkillResult,
  checkRunnerReportSummary,
  getRunSkillOutputDisplayType,
  parseRunSkillResult,
  type HiddenPinnedRunDownload,
  type RunSkillArtifactFile,
  type RunSkillOutputDisplayType,
  type RunSkillResultPayload,
  sessionFilesFromRunSkillResult,
} from "./run-skill-artifacts";
import type { ArtifactMeta } from "./api";
import type { CheckRunnerReportValue } from "@/components/skill-run/CheckRunnerReport";
import { parsePiChatActivity } from "./pi-chat-activity";
import {
  liveArtifactPanelData,
  persistedPanelDataFromPreview,
  type LiveArtifactPreview,
} from "./liveArtifactPreview";
import type {
  ChatArtifactBlock,
  ChatMessageBlock,
  ChatTextBlock,
  ChatToolBlock,
  MessageLike,
} from "./messageBlocks";
import {
  buildProtocolIncidentLedger,
  isRecoveredProtocolMarker,
  isRoundCounterCopy,
  protocolIncidentMarkerFromEvent,
  protocolIncidentMarkerFromTraceStep,
  RUN_PHASE_THINKING_COPY,
  type ProtocolIncidentLedger,
  type RunProgressEvent,
  type RunProgressState,
} from "./run-progress";

export type TurnKind =
  | "plain"
  | "text_result"
  | "artifact_result"
  | "artifact_group"
  | "activity"
  | "error";

export type TurnStatus =
  | "running"
  | "success"
  | "partial_success"
  | "failed"
  | "blocked"
  | "cancelled";

export type PrimaryContentKind =
  | "text"
  | "grounded_answer"
  | "result_group"
  | "selection_prompt"
  | "progress"
  | "failure";

export const SUMMARY_MAX_CHARS = 220;

const TERMINAL_RESULT_FAILURE_COPY: Record<string, string> = {
  capability_execution_unavailable: "匹配到相关能力，但当前没有可由助手自动执行的版本，请使用对应专用入口或稍后重试。",
};

export type AssistantTurnRuntimeContext = {
  isLatestAssistantMessage?: boolean;
  chatStatus?: "submitted" | "streaming" | "ready" | "error" | string;
  isStreaming?: boolean;
  isInitialHistoryMessage?: boolean;
  isActiveTurn?: boolean;
};

export type ArtifactPanelState = {
  isOpen: boolean;
  panelKey?: string;
  artifactId?: string;
  livePreviewId?: string;
  toolCallId?: string;
  sourceRunId?: string;
};

export type TurnWarningCategory =
  | "network_restricted"
  | "timeout"
  | "tool_failed"
  | "blocked"
  | "cancelled"
  | "source_quality"
  | "unknown";

export type TurnWarningSeverity = "notice" | "warning" | "error";

export type TurnWarning = {
  key: string;
  text: string;
  tone: "warning" | "error";
  category: TurnWarningCategory;
  reasonCode?: string;
  title: string;
  detail?: string;
  rawUrl?: string;
  source?: string;
  severity: TurnWarningSeverity;
  affectsResult: boolean;
};

export type TurnWarningSummary = {
  text: string;
  count: number;
  severity: TurnWarningSeverity;
  affectsResult: boolean;
  category: TurnWarningCategory;
  reasonCode?: string;
};

export type ActivityDetail = {
  key: string;
  title: string;
  summary?: string;
  status?: string;
  tone?: "info" | "warning" | "error";
};

export type TurnAction =
  | {
      kind: "open_panel";
      key: string;
      label: string;
      panelKey: string;
      panelData: ArtifactPanelData;
      artifactId?: string;
      primary?: boolean;
    }
  | {
      kind: "download";
      key: string;
      label: string;
      runId: string;
      path: string;
      filename: string;
      sizeBytes?: number;
    }
  | {
      kind: "save";
      key: string;
      label: string;
      runId: string;
      path: string;
      filename: string;
    }
  | {
      kind: "copy";
      key: string;
      label: string;
      text: string;
    }
  | {
      kind: "open_session_files";
      key: string;
      label: string;
      artifactIds: string[];
    };

export type TurnBody = {
  key: string;
  type: RunSkillOutputDisplayType;
  content: string;
  title?: string;
  charCount?: number;
};

export type ResultUnit = {
  key: string;
  kind: "panel" | "artifact" | "run_file" | "hidden_download" | "inline_artifact";
  label?: string;
  panelKey?: string;
  artifactId?: string;
  runId?: string;
  path?: string;
  hiddenDownloadKey?: string;
  primary?: boolean;
  sourceBlockIds: string[];
  inlineArtifact?: ChatArtifactBlock;
};

export type AutoOpenCandidate =
  | {
      kind: "live_preview";
      panelKey: string;
      toolCallId: string;
      livePreviewId: string;
      panelData: ArtifactPanelData;
    }
  | {
      kind: "persisted_artifact";
      panelKey: string;
      toolCallId: string;
      artifactId?: string;
      panelData: ArtifactPanelData;
      replacePanelKey?: string;
    };

export type AssistantTurnView = {
  kind: TurnKind;
  status: TurnStatus;
  primaryContent: {
    kind: PrimaryContentKind;
    sourceBlockIds: string[];
  };
  displayTitle?: string;
  summary?: string;
  bodies: TurnBody[];
  /** Saved check reports from run_skill results; shown in place of their raw output. */
  checkRunnerReports?: Array<{ key: string; report: CheckRunnerReportValue }>;
  /** Skill runs of this turn; each is shown in its author shape when the skill has one. */
  skillRunIds?: string[];
  primaryPanel?: ArtifactPanelData;
  actions: TurnAction[];
  activitySummary?: string;
  activityDetails: ActivityDetail[];
  warnings: TurnWarning[];
  warningSummary?: TurnWarningSummary;
  warningDetails: TurnWarning[];
  diagnostics: {
    warnings: TurnWarning[];
    activity: ActivityDetail[];
  };
  resultUnits: ResultUnit[];
  flags?: {
    cancelledWithResult?: boolean;
    runningWithResult?: boolean;
    postCancelRemnant?: boolean;
  };
  autoOpenCandidate?: AutoOpenCandidate;
  sessionFilesAutoOpenKey?: string;
  hiddenDownloads: HiddenPinnedRunDownload[];
  consumedBlockIds: string[];
  consumedToolCallIds: string[];
  consumedHiddenDownloadKeys: string[];
};

export type DeriveAssistantTurnViewInput = {
  message: MessageLike;
  blocks: ChatMessageBlock[];
  hiddenPinnedRunDownloads?: HiddenPinnedRunDownload[];
  artifactPreviewByToolCallId?: Record<string, LiveArtifactPreview>;
  artifactPanelState?: ArtifactPanelState;
  runtimeContext?: AssistantTurnRuntimeContext;
};

type ToolAnalysis = {
  block: ChatToolBlock;
  toolCallId: string;
  toolName: string;
  isDefaultAgentChatInline: boolean;
  isDefaultAgentCompactTerminal: boolean;
  isDefaultAgentCompactEnvelope: boolean;
  parsed: RunSkillResultPayload | null;
  panelData: ArtifactPanelData | null;
  panels: ArtifactPanelData[];
  artifacts: RunSkillArtifactFile[];
  runId: string;
  formattedOutput: string;
  formattedOutputType: RunSkillOutputDisplayType | null;
  shouldConsume: boolean;
  hasUsableResult: boolean;
  canAutoOpenPanel: ArtifactPanelData | null;
  warnings: TurnWarning[];
  details: ActivityDetail[];
  statusHints: {
    running: boolean;
    failed: boolean;
    blocked: boolean;
    cancelled: boolean;
    postCancelRemnant: boolean;
  };
  sessionFileArtifactIds: string[];
  sessionFilesAutoOpen: boolean;
};

const TERMINAL_STATUSES = new Set(["success", "done", "completed", "succeeded", "failed", "error", "blocked", "cancelled"]);

export function hiddenDownloadKey(runId: string, pathOrName: string): string {
  return `${runId}\u0000${pathOrName}`;
}

export function panelKeyForArtifact(artifactId: string): string {
  return `artifact:${artifactId}`;
}

export function panelKeyForLivePreview(previewId: string): string {
  return `live:${previewId}`;
}

export function panelKeyForRunFile(runId: string, pathOrName: string): string {
  return `run:${runId}:${pathOrName}`;
}

export function panelKeyForPanelData(data?: ArtifactPanelData | null): string | undefined {
  if (!data) return undefined;
  if (data.livePreviewId) return panelKeyForLivePreview(data.livePreviewId);
  if (data.artifactId && !data.artifactId.startsWith("live-")) return panelKeyForArtifact(data.artifactId);
  if (data.storedArtifact?.runId && data.storedArtifact.filename) {
    return panelKeyForRunFile(data.storedArtifact.runId, data.storedArtifact.filename);
  }
  return data.id ? `panel:${data.id}` : undefined;
}

export function resultUnitKey(unit: Pick<ResultUnit, "panelKey" | "artifactId" | "runId" | "path" | "hiddenDownloadKey">): string {
  if (unit.panelKey) return unit.panelKey;
  if (unit.artifactId) return `artifact:${unit.artifactId}`;
  if (unit.runId && unit.path) return `run:${unit.runId}:${unit.path}`;
  if (unit.hiddenDownloadKey) return unit.hiddenDownloadKey;
  return "";
}

function cleanString(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function textBlocks(blocks: ChatMessageBlock[]): ChatTextBlock[] {
  return blocks.filter((block): block is ChatTextBlock => block.type === "text");
}

function toolBlocks(blocks: ChatMessageBlock[]): ChatToolBlock[] {
  return blocks.filter((block): block is ChatToolBlock => block.type === "tool");
}

function artifactBlocks(blocks: ChatMessageBlock[]): ChatArtifactBlock[] {
  return blocks.filter((block): block is ChatArtifactBlock => block.type === "artifact");
}

function toolCallIdOf(block: ChatToolBlock): string {
  return cleanString(block.invocation.toolCallId) || block.id;
}

function isRecognizedTurnTool(block: ChatToolBlock): boolean {
  const name = cleanString(block.invocation.toolName);
  return name === "default_agent" || name === "run_skill";
}

function isRunningInvocation(block: ChatToolBlock): boolean {
  const state = cleanString(block.invocation.state).toLowerCase();
  if (state && state !== "result") return true;
  const status = cleanString(block.runProgress?.status).toLowerCase();
  return Boolean(status && !TERMINAL_STATUSES.has(status));
}

function classifyWarning(text: string, status?: string, code?: string): Pick<TurnWarning, "category" | "reasonCode" | "title" | "severity" | "affectsResult"> {
  const value = `${text} ${status || ""} ${code || ""}`.toLowerCase();
  if (value.includes("非公网") || value.includes("private") || value.includes("dns_private")) {
    return {
      category: "network_restricted",
      reasonCode: "private_ip",
      title: "网页详情受限",
      severity: "warning",
      affectsResult: true,
    };
  }
  if (value.includes("403") || value.includes("forbidden")) {
    return {
      category: "network_restricted",
      reasonCode: "http_403",
      title: "网页访问受限",
      severity: "warning",
      affectsResult: true,
    };
  }
  if (value.includes("robots")) {
    return {
      category: "network_restricted",
      reasonCode: "robots",
      title: "网页规则限制访问",
      severity: "warning",
      affectsResult: true,
    };
  }
  if (value.includes("cors")) {
    return {
      category: "network_restricted",
      reasonCode: "cors",
      title: "网页跨域限制",
      severity: "warning",
      affectsResult: true,
    };
  }
  if (value.includes("timeout") || value.includes("超时")) {
    return {
      category: "timeout",
      reasonCode: "timeout",
      title: "部分步骤超时",
      severity: "warning",
      affectsResult: true,
    };
  }
  if (status === "blocked") {
    return {
      category: "blocked",
      reasonCode: code || undefined,
      title: "部分步骤受限",
      severity: "warning",
      affectsResult: true,
    };
  }
  if (status === "cancelled") {
    return {
      category: "cancelled",
      reasonCode: code || undefined,
      title: "处理已停止",
      severity: "notice",
      affectsResult: false,
    };
  }
  if (status === "failed" || status === "error") {
    return {
      category: "tool_failed",
      reasonCode: code || undefined,
      title: "部分步骤失败",
      severity: "error",
      affectsResult: true,
    };
  }
  return {
    category: "unknown",
    reasonCode: code || undefined,
    title: "处理提示",
    severity: "warning",
    affectsResult: true,
  };
}

type WarningMeta = Partial<Pick<TurnWarning, "category" | "reasonCode" | "title" | "detail" | "rawUrl" | "source" | "severity" | "affectsResult">> & {
  status?: string;
  code?: string;
};

function warning(
  key: string,
  text: string,
  tone: TurnWarning["tone"] = "warning",
  meta: WarningMeta = {},
): TurnWarning | null {
  const cleaned = cleanString(text);
  if (!cleaned) return null;
  const classified = classifyWarning(cleaned, cleanString(meta.status).toLowerCase(), cleanString(meta.code));
  const severity = meta.severity ?? classified.severity ?? (tone === "error" ? "error" : "warning");
  return {
    key,
    text: cleaned,
    tone,
    category: meta.category ?? classified.category,
    reasonCode: meta.reasonCode ?? classified.reasonCode,
    title: meta.title ?? classified.title,
    detail: cleanString(meta.detail) || undefined,
    rawUrl: cleanString(meta.rawUrl) || undefined,
    source: cleanString(meta.source) || undefined,
    severity,
    affectsResult: meta.affectsResult ?? classified.affectsResult,
  };
}

function detail(key: string, title: string, summary?: string, status?: string, tone: ActivityDetail["tone"] = "info"): ActivityDetail | null {
  const cleanedTitle = cleanString(title);
  if (!cleanedTitle) return null;
  return {
    key,
    title: cleanedTitle,
    summary: cleanString(summary) || undefined,
    status: cleanString(status) || undefined,
    tone,
  };
}

function uniqueByKey<T extends { key: string }>(items: T[]): T[] {
  const seen = new Set<string>();
  const result: T[] = [];
  for (const item of items) {
    if (seen.has(item.key)) continue;
    seen.add(item.key);
    result.push(item);
  }
  return result;
}

function severityRank(severity: TurnWarningSeverity): number {
  if (severity === "error") return 3;
  if (severity === "warning") return 2;
  return 1;
}

function summarizeWarnings(warnings: TurnWarning[]): TurnWarningSummary | undefined {
  if (warnings.length === 0) return undefined;
  const groups = new Map<string, TurnWarning[]>();
  for (const item of warnings) {
    const key = `${item.category}:${item.reasonCode || ""}`;
    groups.set(key, [...(groups.get(key) || []), item]);
  }
  const ordered = Array.from(groups.values()).sort((left, right) => {
    const leftRank = Math.max(...left.map((item) => severityRank(item.severity)));
    const rightRank = Math.max(...right.map((item) => severityRank(item.severity)));
    if (leftRank !== rightRank) return rightRank - leftRank;
    return right.length - left.length;
  });
  const primary = ordered[0][0];
  const count = warnings.length;
  const affectsResult = warnings.some((item) => item.affectsResult);
  const severity = warnings.reduce<TurnWarningSeverity>((current, item) => (
    severityRank(item.severity) > severityRank(current) ? item.severity : current
  ), "notice");
  const text = count > 1
    ? `${primary.title}，另有 ${count - 1} 项限制`
    : primary.title;
  return {
    text,
    count,
    severity,
    affectsResult,
    category: primary.category,
    reasonCode: primary.reasonCode,
  };
}

function resultUnitFileAlias(unit: Pick<ResultUnit, "runId" | "path" | "hiddenDownloadKey">): string {
  if (unit.runId && unit.path) return hiddenDownloadKey(unit.runId, unit.path);
  return unit.hiddenDownloadKey || "";
}

function mergeResultUnit(existing: ResultUnit, unit: Omit<ResultUnit, "key">): ResultUnit {
  return {
    ...existing,
    kind: existing.kind === "panel" || unit.kind === "panel" ? "panel" : existing.kind,
    label: existing.label || unit.label,
    panelKey: existing.panelKey || unit.panelKey,
    artifactId: existing.artifactId || unit.artifactId,
    runId: existing.runId || unit.runId,
    path: existing.path || unit.path,
    hiddenDownloadKey: existing.hiddenDownloadKey || unit.hiddenDownloadKey,
    primary: existing.primary || unit.primary,
    sourceBlockIds: Array.from(new Set([...existing.sourceBlockIds, ...unit.sourceBlockIds])),
    inlineArtifact: existing.inlineArtifact || unit.inlineArtifact,
  };
}

function addResultUnit(units: Map<string, ResultUnit>, unit: Omit<ResultUnit, "key">): string {
  const alias = resultUnitFileAlias(unit);
  if (alias) {
    const existing = Array.from(units.values()).find((candidate) => resultUnitFileAlias(candidate) === alias);
    if (existing) {
      const merged = mergeResultUnit(existing, unit);
      units.set(existing.key, merged);
      return existing.key;
    }
  }
  const key = resultUnitKey(unit);
  if (!key) return "";
  if (!units.has(key)) {
    units.set(key, { ...unit, key });
  }
  return key;
}

function firstMarkdownHeading(text: string): string {
  const match = text.match(/^\s{0,3}#{1,3}\s+(.+)$/m);
  return match?.[1]?.replace(/[*_`#]/g, "").trim() || "";
}

function stripStructuredMarkdown(text: string): string {
  const withoutCode = text.replace(/```[\s\S]*?```/g, " ");
  const lines = withoutCode
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map((line) => line.trim());
  const listLineCount = lines.filter((line) => /^([-*+]|\d+[.)])\s+/.test(line)).length;
  return lines
    .filter((line) => line)
    .filter((line) => !/^#{1,6}\s/.test(line))
    .filter((line) => !line.startsWith("|"))
    .filter((line) => !/^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?$/.test(line))
    .filter((line) => !(listLineCount >= 4 && /^([-*+]|\d+[.)])\s+/.test(line)))
    .join("\n");
}

function summarizeText(text: string, max = SUMMARY_MAX_CHARS): string {
  const lines = stripStructuredMarkdown(text)
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line);
  const joined = lines.join(" ").replace(/\s+/g, " ").trim();
  if (joined.length <= max) return joined;
  return `${joined.slice(0, max - 1).trim()}…`;
}

function looksLikeStructuredMarkdown(text: string): boolean {
  const value = text.replace(/\r\n?/g, "\n");
  const tableLines = value.split("\n").filter((line) => line.trim().startsWith("|")).length;
  const listLines = value.split("\n").filter((line) => /^([-*+]|\d+[.)])\s+/.test(line.trim())).length;
  return tableLines >= 2 || listLines >= 5 || /```[\s\S]*?```/.test(value);
}

function isGenericPanelTitle(value: string | undefined): boolean {
  const title = cleanString(value);
  const normalized = title.toLowerCase();
  return !title
    || title === "助手"
    || title === "助手结果"
    || title === "Default Agent 输出"
    || title === "生成结果"
    || title === "已生成结果"
    || title === "技能输出"
    || normalized === "artifact";
}

function isLegacyDefaultAgentChatInline(
  parsed: RunSkillResultPayload | null,
  toolCallId: string,
): boolean {
  if (!parsed || cleanString(parsed.answer_surface) || parsed.answer_projection) return false;
  if (!cleanString(parsed.output) || parsed.inline_artifact) return false;
  if (Array.isArray(parsed.artifacts) && parsed.artifacts.length > 0) return false;
  const metas = Array.isArray(parsed.artifact_metas) ? parsed.artifact_metas : [];
  if (metas.length !== 1 || !isGenericPanelTitle(metas[0]?.title)) return false;
  return buildRunSkillPanelData(parsed, toolCallId) === null;
}

function isDefaultAgentCompactEnvelope(
  toolName: string,
  parsed: RunSkillResultPayload | null,
): boolean {
  if (toolName !== "default_agent" || !parsed) return false;
  const payload = asRecord(parsed);
  if (cleanString(payload.output) || cleanString(payload.answer_surface)) return false;
  return cleanString(payload.contract_version) === "pi_default_agent_terminal/v1"
    || ["final_message_ref", "finalization_receipt_id", "completion_receipt_id"].some(
      (key) => Object.prototype.hasOwnProperty.call(payload, key),
    );
}

function isSuccessfulDefaultAgentCompactTerminal(
  block: ChatToolBlock,
  toolName: string,
  parsed: RunSkillResultPayload | null,
): boolean {
  if (!isDefaultAgentCompactEnvelope(toolName, parsed)) return false;
  const payload = asRecord(parsed);
  return cleanString(block.invocation.state).toLowerCase() === "result"
    && Boolean(cleanString(payload.run_id))
    && cleanString(payload.status).toLowerCase() === "success"
    && payload.error_code === null;
}

function panelFromMeta(meta: ArtifactMeta, toolCallId: string): ArtifactPanelData | null {
  return buildArtifactMetaPanelData(meta, toolCallId);
}

function panelsFromMetas(parsed: RunSkillResultPayload | null, toolCallId: string): ArtifactPanelData[] {
  const metas = Array.isArray(parsed?.artifact_metas) ? parsed!.artifact_metas : [];
  return metas
    .map((meta) => panelFromMeta(meta, toolCallId))
    .filter((panel): panel is ArtifactPanelData => Boolean(panel));
}

function samePanel(left: ArtifactPanelData, right: ArtifactPanelData): boolean {
  const leftKey = panelKeyForPanelData(left);
  const rightKey = panelKeyForPanelData(right);
  return Boolean(leftKey && rightKey && leftKey === rightKey);
}

function addPanelUnique(panels: ArtifactPanelData[], panel: ArtifactPanelData | null | undefined): void {
  if (!panel) return;
  if (panels.some((existing) => samePanel(existing, panel))) return;
  panels.push(panel);
}

function panelFromFinalizedPreview(preview: LiveArtifactPreview): ArtifactPanelData | null {
  const projection = preview.projectionMode === "rich_summary_plus_artifact" && preview.richArtifacts?.length
    ? {
        mode: preview.projectionMode,
        primary_artifact: true,
        artifact_id: preview.artifactId,
        rich_primary_id: preview.richPrimaryId,
        rich_artifacts: preview.richArtifacts,
      }
    : null;
  const richPanel = projection
    ? buildDefaultAgentRichPanelDataFromProjection(projection, preview.toolCallId, preview.runId)
    : null;
  if (richPanel?.richArtifact?.renderer === "document.v1") return richPanel;
  return persistedPanelDataFromPreview(preview);
}

function panelForPreview(preview?: LiveArtifactPreview): ArtifactPanelData | null {
  if (!preview) return null;
  if (preview.status === "finalized") return panelFromFinalizedPreview(preview);
  return liveArtifactPanelData(preview);
}

function traceSteps(parsed: RunSkillResultPayload | null): Record<string, unknown>[] {
  const trace = asRecord((parsed as Record<string, unknown> | null)?.trace);
  const steps = trace.steps;
  return Array.isArray(steps)
    ? steps.filter((step): step is Record<string, unknown> => Boolean(step && typeof step === "object" && !Array.isArray(step)))
    : [];
}

function phaseCopy(value: string): string {
  return isRoundCounterCopy(value) ? RUN_PHASE_THINKING_COPY : value;
}

function eventTitle(event: RunProgressEvent): string {
  const payload = asRecord(event.payload);
  return phaseCopy(cleanString(payload.display_title))
    || phaseCopy(cleanString(event.label))
    || cleanString(event.event_type)
    || "执行步骤";
}

function eventSummary(event: RunProgressEvent): string {
  const payload = asRecord(event.payload);
  const summary = cleanString(payload.display_summary) || cleanString(event.detail);
  return isRoundCounterCopy(summary) ? "" : summary;
}

function statusTone(status: string): ActivityDetail["tone"] {
  if (["error", "failed", "blocked"].includes(status)) return "error";
  if (status === "cancelled" || status === "warning") return "warning";
  return "info";
}

type ToolExecutionRecoveryLedger = {
  recoveredFailureEventSeqs: Set<number>;
  recoveredCount: number;
};

function stableEventValue(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stableEventValue);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.entries(value as Record<string, unknown>)
      .sort(([left], [right]) => left.localeCompare(right))
      .map(([key, item]) => [key, stableEventValue(item)]),
  );
}

function executionAttemptKey(event: RunProgressEvent): { tool: string; key: string } | null {
  const payload = asRecord(event.payload);
  const tool = cleanString(payload.tool);
  const args = payload.args;
  if (!tool || !args || typeof args !== "object") return null;
  return {
    tool,
    key: `${tool}:${JSON.stringify(stableEventValue(args))}`,
  };
}

/**
 * Reconcile an exact tool retry from persisted progress events.
 *
 * The runtime emits a start event with redacted arguments before each terminal
 * event. When the exact same tool call later finishes successfully, its earlier
 * failure is an implementation retry, not a remaining partial-result failure.
 * Different arguments are deliberately not paired.
 */
function buildToolExecutionRecoveryLedger(events: RunProgressEvent[]): ToolExecutionRecoveryLedger {
  const activeAttemptByTool = new Map<string, string>();
  const pendingFailureSeqsByKey = new Map<string, number[]>();
  const recoveredFailureEventSeqs = new Set<number>();

  for (const event of events) {
    const payload = asRecord(event.payload);
    const tool = cleanString(payload.tool);
    if (event.event_type === "tool_call_started") {
      const attempt = executionAttemptKey(event);
      if (attempt) activeAttemptByTool.set(attempt.tool, attempt.key);
      continue;
    }
    if (!tool) continue;
    const attemptKey = activeAttemptByTool.get(tool);
    if (!attemptKey) continue;
    if (event.event_type === "tool_call_failed") {
      pendingFailureSeqsByKey.set(
        attemptKey,
        [...(pendingFailureSeqsByKey.get(attemptKey) ?? []), event.seq],
      );
      activeAttemptByTool.delete(tool);
      continue;
    }
    if (event.event_type === "tool_call_finished") {
      for (const seq of pendingFailureSeqsByKey.get(attemptKey) ?? []) {
        recoveredFailureEventSeqs.add(seq);
      }
      pendingFailureSeqsByKey.delete(attemptKey);
      activeAttemptByTool.delete(tool);
    }
  }

  return {
    recoveredFailureEventSeqs,
    recoveredCount: recoveredFailureEventSeqs.size,
  };
}

function progressWarnings(
  block: ChatToolBlock,
  toolCallId: string,
  ledger: ProtocolIncidentLedger,
  executionRecovery: ToolExecutionRecoveryLedger,
): TurnWarning[] {
  const events = block.runProgress?.events ?? [];
  const hasTerminalResultFailure = events.some((event) => {
    const payload = asRecord(event.payload);
    return event.event_type === "terminal_result_failed"
      || cleanString(payload.terminal_reason) === "terminal_result_failed";
  });
  return events.flatMap((event) => {
    const status = cleanString(event.status).toLowerCase();
    if (!["error", "failed", "blocked", "cancelled"].includes(status)) return [];
    // A protocol incident that the backend recovered is not a current failure.
    if (isRecoveredProtocolMarker(protocolIncidentMarkerFromEvent(event), ledger)) return [];
    if (executionRecovery.recoveredFailureEventSeqs.has(event.seq)) return [];
    const payload = asRecord(event.payload);
    const code = cleanString(payload.code);
    if (
      hasTerminalResultFailure
      && (event.event_type === "failed" || event.event_type === "tool_call_failed")
    ) return [];
    const text = eventSummary(event) || eventTitle(event);
    const item = warning(`${toolCallId}:event-warning:${event.seq}`, text, status === "cancelled" ? "warning" : "error", {
      status,
      code,
      title: event.event_type === "terminal_result_failed" || code === "capability_execution_unavailable"
        ? "本轮未完成"
        : undefined,
    });
    return item ? [item] : [];
  });
}

function progressDetails(
  block: ChatToolBlock,
  toolCallId: string,
  ledger: ProtocolIncidentLedger,
  executionRecovery: ToolExecutionRecoveryLedger,
): ActivityDetail[] {
  const events = block.runProgress?.events ?? [];
  return events.slice(-8).flatMap((event) => {
    const status = cleanString(event.status).toLowerCase();
    const recovered = isRecoveredProtocolMarker(protocolIncidentMarkerFromEvent(event), ledger);
    if (executionRecovery.recoveredFailureEventSeqs.has(event.seq)) return [];
    const item = detail(
      `${toolCallId}:event:${event.seq}`,
      eventTitle(event),
      eventSummary(event),
      status,
      recovered ? "info" : statusTone(status),
    );
    return item ? [item] : [];
  });
}

function traceWarnings(
  parsed: RunSkillResultPayload | null,
  toolCallId: string,
  ledger: ProtocolIncidentLedger,
): TurnWarning[] {
  return traceSteps(parsed).flatMap((step, index) => {
    const status = cleanString(step.status).toLowerCase();
    const code = cleanString(step.code) || cleanString(step.error_code);
    if (status !== "failed" && status !== "error" && !code) return [];
    if (isRecoveredProtocolMarker(protocolIncidentMarkerFromTraceStep(step), ledger)) return [];
    const terminalFailureCopy = cleanString(step.tool) === "terminal_result_failure"
      ? TERMINAL_RESULT_FAILURE_COPY[code] || "本轮执行未完成，终止结果未通过。"
      : "";
    const text = cleanString(step.safety_summary)
      || cleanString(step.display_summary)
      || cleanString(step.detail)
      || cleanString(step.reason)
      || cleanString(step.url)
      || terminalFailureCopy
      || cleanString(step.tool)
      || code;
    const item = warning(`${toolCallId}:trace-warning:${index}`, text, status === "failed" || status === "error" ? "error" : "warning", {
      status,
      code,
      title: code === "capability_execution_unavailable" || cleanString(step.tool) === "terminal_result_failure"
        ? "本轮未完成"
        : undefined,
      rawUrl: cleanString(step.url),
      source: cleanString(step.tool) || cleanString(step.name),
    });
    return item ? [item] : [];
  });
}

function traceDetails(
  parsed: RunSkillResultPayload | null,
  toolCallId: string,
  ledger: ProtocolIncidentLedger,
): ActivityDetail[] {
  return traceSteps(parsed).slice(-8).flatMap((step, index) => {
    const status = cleanString(step.status).toLowerCase();
    const tool = cleanString(step.tool) || cleanString(step.name) || `步骤 ${index + 1}`;
    const summary = cleanString(step.safety_summary)
      || cleanString(step.display_summary)
      || cleanString(step.detail)
      || cleanString(step.url);
    const recovered = isRecoveredProtocolMarker(protocolIncidentMarkerFromTraceStep(step), ledger);
    const item = detail(
      `${toolCallId}:trace:${index}`,
      tool,
      summary,
      status,
      recovered ? "info" : statusTone(status),
    );
    return item ? [item] : [];
  });
}

/**
 * String warnings the backend appends for every protocol incident. They carry no
 * incident id of their own, so they can only be dropped when the ledger proves
 * every protocol marker in this run was identified and recovered — then the
 * neutral "已自动恢复" detail replaces them. If any marker is unrecovered, or is a
 * historical record with no id, the strings stay: they are the only surviving
 * report of that failure.
 */
const PROTOCOL_INCIDENT_WARNING = /^(tool_runtime_protocol_error\b|tool_call_protocol_recovered$)/;

function parsedWarnings(
  parsed: RunSkillResultPayload | null,
  toolCallId: string,
  ledger: ProtocolIncidentLedger,
): TurnWarning[] {
  const warnings = Array.isArray(parsed?.warnings) ? parsed!.warnings : [];
  return warnings.flatMap((item, index) => {
    // The terminal result itself and its persisted trace/event carry the
    // user-facing reason. Do not render the internal warning token as a second
    // generic "处理提示" row.
    if (cleanString(item).startsWith("terminal_result_failed:")) return [];
    if (ledger.allRecovered && PROTOCOL_INCIDENT_WARNING.test(cleanString(item))) return [];
    const value = warning(`${toolCallId}:warning:${index}`, item);
    return value ? [value] : [];
  });
}

function runStatusHints(
  block: ChatToolBlock,
  parsed: RunSkillResultPayload | null,
  ledger: ProtocolIncidentLedger,
  executionRecovery: ToolExecutionRecoveryLedger,
): ToolAnalysis["statusHints"] {
  // A persisted compact receipt also owns failure status after history reload,
  // where the live progress snapshot may no longer be present.
  const compactStatus = isDefaultAgentCompactEnvelope(cleanString(block.invocation.toolName), parsed)
    ? cleanString(asRecord(parsed).status).toLowerCase() : "";
  const status = ["failed", "error", "blocked", "cancelled"].includes(compactStatus)
    ? compactStatus : cleanString(block.runProgress?.status).toLowerCase();
  const events = (block.runProgress?.events ?? []).filter(
    (event) => (
      !isRecoveredProtocolMarker(protocolIncidentMarkerFromEvent(event), ledger)
      && !executionRecovery.recoveredFailureEventSeqs.has(event.seq)
    ),
  );
  const eventStatuses = events.map((event) => cleanString(event.status).toLowerCase());
  const trace = traceSteps(parsed).filter(
    (step) => !isRecoveredProtocolMarker(protocolIncidentMarkerFromTraceStep(step), ledger),
  );
  const traceStatuses = trace.map((step) => cleanString(step.status).toLowerCase());
  const skillLifecycle = cleanString(block.invocation.toolName) === "run_skill" && Boolean(status);
  return {
    running: isRunningInvocation(block),
    failed: status === "failed" || status === "error" || (!skillLifecycle && (eventStatuses.some((item) => item === "failed" || item === "error") || traceStatuses.some((item) => item === "failed" || item === "error"))),
    blocked: status === "blocked" || (!skillLifecycle && eventStatuses.includes("blocked")),
    cancelled: status === "cancelled" || (!skillLifecycle && eventStatuses.includes("cancelled")),
    postCancelRemnant: status === "cancelled" && cleanString(block.invocation.state) === "result",
  };
}

function analyzeTool(
  block: ChatToolBlock,
  preview?: LiveArtifactPreview,
): ToolAnalysis {
  const toolCallId = toolCallIdOf(block);
  const toolName = cleanString(block.invocation.toolName);
  const parsed = parseRunSkillResult(block.invocation.result);
  const isDefaultAgentChatInline = toolName === "default_agent"
    && (
      cleanString(parsed?.answer_surface).toLowerCase() === "chat_inline"
      || isLegacyDefaultAgentChatInline(parsed, toolCallId)
    );
  const isDefaultAgentCompactEnvelopeValue = isDefaultAgentCompactEnvelope(toolName, parsed);
  const isDefaultAgentCompactTerminal = isSuccessfulDefaultAgentCompactTerminal(
    block,
    toolName,
    parsed,
  );
  const panels: ArtifactPanelData[] = [];

  addPanelUnique(panels, !isDefaultAgentChatInline && preview ? panelForPreview(preview) : null);
  if (!isDefaultAgentChatInline) {
    addPanelUnique(panels, toolName === "default_agent" ? buildDefaultAgentRichPanelData(parsed, toolCallId) : null);
    addPanelUnique(panels, toolName === "default_agent" ? buildDefaultAgentProducerSelectedPanelData(parsed, toolCallId) : null);
    addPanelUnique(panels, buildRunSkillPanelData(parsed, toolCallId));
    for (const panel of panelsFromMetas(parsed, toolCallId)) {
      addPanelUnique(panels, panel);
    }
  }

  const panelData = panels[0] || null;
  const artifacts = !isDefaultAgentChatInline && Array.isArray(parsed?.artifacts) ? parsed!.artifacts : [];
  const runId = cleanString(parsed?.run_id) || cleanString(panelData?.storedArtifact?.runId) || cleanString(preview?.runId);
  const formattedOutput = typeof parsed?.output === "string" ? parsed.output : "";
  const formattedOutputType = getRunSkillOutputDisplayType(parsed);
  // One ledger per tool call reconciles progress events and persisted trace
  // steps, so the live stream and a page refresh reach the same verdict.
  const incidents = buildProtocolIncidentLedger({
    events: block.runProgress?.events ?? [],
    traceSteps: traceSteps(parsed),
  });
  const executionRecovery = buildToolExecutionRecoveryLedger(block.runProgress?.events ?? []);
  const terminalFailureCodes = new Set(
    [
      ...(block.runProgress?.events ?? [])
        .filter((event) => event.event_type === "terminal_result_failed")
        .map((event) => cleanString(asRecord(event.payload).code)),
      ...traceSteps(parsed)
        .filter((step) => cleanString(step.tool) === "terminal_result_failure")
        .map((step) => cleanString(step.code) || cleanString(step.error_code)),
    ].filter(Boolean),
  );
  const warnings = uniqueByKey([
    ...parsedWarnings(parsed, toolCallId, incidents),
    ...traceWarnings(parsed, toolCallId, incidents),
    ...progressWarnings(block, toolCallId, incidents, executionRecovery),
  ]).filter((item, index, all) => {
    // A terminal failure is recorded once in the persisted trace and once in
    // the live event stream. Keep the first host-projected reason only.
    if (!item.reasonCode || !terminalFailureCodes.has(item.reasonCode)) return true;
    return all.findIndex((candidate) => candidate.reasonCode === item.reasonCode) === index;
  });
  const recoveredDetail = incidents.allRecovered
    ? detail(`${toolCallId}:protocol-recovered`, "已自动恢复", "内部重试后已继续执行", "done", "info")
    : null;
  const executionRecoveredDetail = executionRecovery.recoveredCount > 0
    ? detail(
        `${toolCallId}:execution-recovered`,
        "已自动恢复",
        "失败步骤重试后已成功",
        "done",
        "info",
      )
    : null;
  const details = isDefaultAgentChatInline
    ? []
    : uniqueByKey([
        ...traceDetails(parsed, toolCallId, incidents),
        ...progressDetails(block, toolCallId, incidents, executionRecovery),
        ...(recoveredDetail ? [recoveredDetail] : []),
        ...(executionRecoveredDetail ? [executionRecoveredDetail] : []),
      ]);
  const statusHints = runStatusHints(block, parsed, incidents, executionRecovery);
  const sessionFileArtifactIds = sessionFilesFromRunSkillResult(parsed).map((file) => file.artifactId);
  const hasUsableResult = Boolean(
    panels.length > 0
    || artifacts.length > 0
    || formattedOutput
    || parsed?.inline_artifact
    || (preview && preview.status !== "error" && preview.status !== "cancelled")
  );
  const hasRecognizedPayload = Boolean(parsed || block.runProgress || preview);
  const shouldConsume = isRecognizedTurnTool(block)
    && !block.hiddenPinnedRun
    && (
      hasUsableResult
      || warnings.length > 0
      || details.length > 0
      || statusHints.running
      || statusHints.failed
      || statusHints.blocked
      || statusHints.cancelled
      || (toolName === "default_agent" && hasRecognizedPayload)
    );
  const canAutoOpenPanel = parsed && !isDefaultAgentChatInline
    ? buildRunSkillAutoOpenPanelData(parsed, toolCallId)
    : null;

  return {
    block,
    toolCallId,
    toolName,
    isDefaultAgentChatInline,
    isDefaultAgentCompactTerminal,
    isDefaultAgentCompactEnvelope: isDefaultAgentCompactEnvelopeValue,
    parsed,
    panelData,
    panels,
    artifacts,
    runId,
    formattedOutput,
    formattedOutputType,
    shouldConsume,
    hasUsableResult,
    canAutoOpenPanel,
    warnings,
    details,
    statusHints,
    sessionFileArtifactIds,
    sessionFilesAutoOpen: parsed?.session_files_auto_open !== false && sessionFileArtifactIds.length > 0,
  };
}

function compactTerminalBody(
  blocks: ChatMessageBlock[],
  tools: ToolAnalysis[],
): TurnBody | null {
  const compactTools = tools.filter((tool) => tool.isDefaultAgentCompactTerminal);
  if (compactTools.length !== 1) return null;
  const tool = compactTools[0];
  if (
    tools.length !== 1
    || blocks.some((block) => block.type === "artifact")
    || tool.panels.length > 0
    || tool.artifacts.length > 0
    || tool.canAutoOpenPanel !== null
  ) return null;
  const toolIndex = blocks.findIndex((block) => block.id === tool.block.id);
  if (toolIndex < 0) return null;

  const allText = blocks.filter(
    (block): block is ChatTextBlock => block.type === "text" && Boolean(cleanString(block.text)),
  );
  if (allText.length !== 1) return null;

  const following: ChatTextBlock[] = [];
  for (const block of blocks.slice(toolIndex + 1)) {
    if (block.type === "tool" || block.type === "artifact") break;
    if (block.type === "text" && cleanString(block.text)) following.push(block);
  }
  if (following.length !== 1 || following[0].id !== allText[0].id) return null;

  return {
    key: `${tool.toolCallId}:compact-terminal:${following[0].id}`,
    type: "markdown",
    content: following[0].text,
    charCount: following[0].text.length,
  };
}

function addFileActions(
  actions: TurnAction[],
  runId: string,
  artifact: RunSkillArtifactFile,
): string {
  const path = artifact.path || artifact.name;
  const key = hiddenDownloadKey(runId, path);
  if (!runId || !path) return key;
  if (!actions.some((action) => action.key === `download:${key}`)) {
    actions.push({
      kind: "download",
      key: `download:${key}`,
      label: artifact.name,
      runId,
      path,
      filename: artifact.name,
      sizeBytes: artifact.size_bytes,
    });
  }
  if (!actions.some((action) => action.key === `save:${key}`)) {
    actions.push({
      kind: "save",
      key: `save:${key}`,
      label: "保存到资料库",
      runId,
      path,
      filename: artifact.name,
    });
  }
  return key;
}

function addPanelAction(
  actions: TurnAction[],
  panelData: ArtifactPanelData,
  primary: boolean,
): void {
  const panelKey = panelKeyForPanelData(panelData);
  if (!panelKey) return;
  if (actions.some((action) => action.kind === "open_panel" && action.panelKey === panelKey)) return;
  actions.push({
    kind: "open_panel",
    key: `open:${panelKey}`,
    label: primary ? "查看结果" : panelData.title || "查看",
    panelKey,
    panelData,
    artifactId: panelData.artifactId,
    primary,
  });
}

function textSummaryFromBlocks(blocks: ChatTextBlock[], options: { allowStructured?: boolean } = {}): string {
  const text = blocks.map((block) => block.text).join("\n\n");
  if (!cleanString(text)) return "";
  if (!options.allowStructured && looksLikeStructuredMarkdown(text) && text.length > SUMMARY_MAX_CHARS) return "";
  return summarizeText(text);
}

function panelSummary(panel: ArtifactPanelData | null | undefined): string {
  const storedSummary = summarizeText(cleanString(panel?.storedArtifact?.summary));
  if (storedSummary) return storedSummary;
  const title = cleanString(panel?.title);
  if (title && !isGenericPanelTitle(title)) return `已生成「${title}」，可在右侧查看。`;
  return "已生成结果，可在右侧查看。";
}

function bodyFromTool(tool: ToolAnalysis): TurnBody | null {
  if (tool.toolName !== "run_skill" && !tool.isDefaultAgentChatInline) return null;
  if (!tool.formattedOutput || !tool.formattedOutputType) return null;
  // The report renders from the saved object; its output is the same report as JSON.
  if (checkRunnerReportFromRunSkillResult(tool.parsed)) return null;
  if (tool.panels.length > 0) return null;
  return {
    key: `${tool.toolCallId}:formatted-output`,
    type: tool.formattedOutputType,
    content: tool.formattedOutput,
    title: tool.isDefaultAgentChatInline ? undefined : cleanString(tool.parsed?.skill_name) || "技能输出",
    charCount: tool.formattedOutput.length,
  };
}

function autoOpenForPreview(
  preview: LiveArtifactPreview | undefined,
  panelState: ArtifactPanelState,
): AutoOpenCandidate | undefined {
  if (!preview) return undefined;
  if (preview.status !== "finalized" && preview.canAutoOpen) {
    return {
      kind: "live_preview",
      panelKey: panelKeyForLivePreview(preview.previewId),
      toolCallId: preview.toolCallId,
      livePreviewId: preview.previewId,
      panelData: liveArtifactPanelData(preview),
    };
  }
  if (preview.status === "finalized") {
    const panelData = panelFromFinalizedPreview(preview);
    const panelKey = panelKeyForPanelData(panelData);
    if (!panelData || !panelKey) return undefined;
    const livePanelKey = panelKeyForLivePreview(preview.previewId);
    if (panelState.panelKey === livePanelKey) {
      return {
        kind: "persisted_artifact",
        panelKey,
        toolCallId: preview.toolCallId,
        artifactId: preview.artifactId,
        panelData,
        replacePanelKey: panelState.panelKey === livePanelKey ? livePanelKey : undefined,
      };
    }
  }
  return undefined;
}

function autoOpenForPanel(tool: ToolAnalysis): AutoOpenCandidate | undefined {
  const panel = tool.canAutoOpenPanel || tool.panelData;
  if (!panel) return undefined;
  const panelKey = panelKeyForPanelData(panel);
  if (!panelKey) return undefined;
  const projection = tool.parsed?.answer_projection;
  const producerSelected = projection?.primary_artifact === true
    && projection.auto_open === true
    && (!projection.artifact_id || projection.artifact_id === panel.artifactId);
  if (tool.toolName === "run_skill" && tool.canAutoOpenPanel) {
    return {
      kind: "persisted_artifact",
      panelKey,
      toolCallId: tool.toolCallId,
      artifactId: panel.artifactId,
      panelData: panel,
    };
  }
  if (tool.toolName === "default_agent" && producerSelected) {
    return {
      kind: "persisted_artifact",
      panelKey,
      toolCallId: tool.toolCallId,
      artifactId: panel.artifactId,
      panelData: panel,
    };
  }
  return undefined;
}

function deriveStatus(params: {
  hasUsableResult: boolean;
  warnings: TurnWarning[];
  tools: ToolAnalysis[];
  isActiveTurn: boolean;
  diagnosticTools?: ChatToolBlock[];
}): { status: TurnStatus; flags: AssistantTurnView["flags"] } {
  const { hasUsableResult, warnings, tools, isActiveTurn, diagnosticTools = [] } = params;
  const diagnosticStatuses = diagnosticTools.map((block) => ({
    invocation: cleanString(block.invocation.state).toLowerCase(),
    progress: cleanString(block.runProgress?.status).toLowerCase(),
  }));
  const diagnosticRunning = diagnosticStatuses.some(({ invocation, progress }) => (
    (invocation && invocation !== "result")
    || (progress && !TERMINAL_STATUSES.has(progress))
  ));
  const diagnosticFailed = diagnosticStatuses.some(({ invocation, progress }) => (
    ["failed", "error", "blocked"].includes(invocation)
    || ["failed", "error", "blocked"].includes(progress)
  ));
  const running = isActiveTurn && (tools.some((tool) => tool.statusHints.running) || diagnosticRunning);
  const cancelled = tools.some((tool) => tool.statusHints.cancelled);
  const blocked = tools.some((tool) => tool.statusHints.blocked);
  const failed = tools.some((tool) => tool.statusHints.failed) || diagnosticFailed;
  const postCancelRemnant = tools.some((tool) => tool.statusHints.postCancelRemnant);
  const flags: AssistantTurnView["flags"] = {};

  // The compact Default Agent envelope is the Host-owned terminal verdict for
  // the parent turn. A successful envelope may legitimately follow failed
  // intermediate tool attempts which remain available in the execution rail;
  // those attempts must not create a second, contradictory failed terminal
  // surface beside the separately persisted final answer.
  const authoritativeCompactSuccess = tools.length === 1
    && tools[0].isDefaultAgentCompactTerminal
    && !diagnosticFailed
    && !["failed", "error", "blocked", "cancelled"].includes(
      cleanString(tools[0].block.runProgress?.status).toLowerCase(),
    );

  if (authoritativeCompactSuccess) return { status: "success", flags };

  // Python's activity projection owns the parent lifecycle (also used by the
  // execution rail). Tool/trace errors describe attempts, not parent verdicts.
  // Keep those diagnostics, but do not derive a competing terminal from them.
  const parent = tools.length === 1 && tools[0].toolName === "default_agent" ? tools[0] : undefined;
  const progress = parent?.block.runProgress;
  const activity = parsePiChatActivity(progress?.activity);
  const parentRunId = cleanString(progress?.runId);
  const resultRunId = cleanString(parent?.parsed?.run_id);
  if (parent && activity && parentRunId
    && (!activity.admin || activity.admin.run_id === parentRunId)
    && (!resultRunId || resultRunId === parentRunId)) {
    let parentStatus: string = activity.run_status;
    // A compact terminal can arrive before the next activity snapshot. It is
    // still a parent verdict, unlike an error in an intermediate tool event.
    const terminalStatus = cleanString(asRecord(parent.parsed).status).toLowerCase();
    if (parentStatus === "running" && parent.isDefaultAgentCompactEnvelope
      && cleanString(parent.block.invocation.state).toLowerCase() === "result"
      && resultRunId === parentRunId
      && ["failed", "error", "blocked", "cancelled"].includes(terminalStatus)) {
      parentStatus = terminalStatus;
    }
    if (parentStatus === "running") {
      if (hasUsableResult) flags.runningWithResult = true;
      return { status: "running", flags };
    }
    if (parentStatus === "success") return { status: "success", flags };
    if (parentStatus === "degraded") return { status: "partial_success", flags };
    if (parentStatus === "cancelled" && hasUsableResult) {
      flags.cancelledWithResult = true;
      if (postCancelRemnant) flags.postCancelRemnant = true;
      return { status: "partial_success", flags };
    }
    if (hasUsableResult) return { status: "partial_success", flags };
    return { status: parentStatus === "cancelled" ? "cancelled" : parentStatus === "blocked" ? "blocked" : "failed", flags };
  }

  // General-run progress owns the pinned capability's lifecycle, even after a
  // connection ends. Intermediate tool errors remain diagnostics while it runs.
  const skill = tools.length === 1 && tools[0].toolName === "run_skill" ? tools[0] : undefined;
  const skillProgress = skill?.block.runProgress;
  if (skillProgress?.runId && skillProgress.status === "running"
    && (!skill?.parsed?.run_id || skill.parsed.run_id === skillProgress.runId)) {
    if (hasUsableResult) flags.runningWithResult = true;
    return { status: "running", flags };
  }

  if (cancelled && hasUsableResult) {
    flags.cancelledWithResult = true;
    if (postCancelRemnant) flags.postCancelRemnant = true;
    return { status: "partial_success", flags };
  }
  if (cancelled && !hasUsableResult) return { status: "cancelled", flags };
  if ((failed || blocked) && hasUsableResult) return { status: "partial_success", flags };
  if (blocked) return { status: "blocked", flags };
  if (failed) return { status: "failed", flags };
  if (running && !hasUsableResult) return { status: "running", flags };
  if (running && hasUsableResult) {
    flags.runningWithResult = true;
    return { status: "running", flags };
  }
  if (warnings.some((item) => item.affectsResult) && hasUsableResult) return { status: "partial_success", flags };
  return { status: "success", flags };
}

function statusTitle(status: TurnStatus): string {
  // UI 优化（本地）：运行中不再显示"正在处理你的请求"这行大字（用户口径：去掉）。
  // 运行状态仍由"执行过程"卡片承载，这里只是去掉重复的一行标题。
  if (status === "running") return "";
  if (status === "partial_success") return "已生成结果，部分步骤受限";
  if (status === "blocked") return "需要更多信息";
  if (status === "failed") return "未能完成";
  if (status === "cancelled") return "已停止处理";
  return "已生成结果";
}

export function deriveAssistantTurnView(input: DeriveAssistantTurnViewInput): AssistantTurnView {
  const hiddenDownloads = input.hiddenPinnedRunDownloads ?? [];
  const panelState = input.artifactPanelState ?? { isOpen: false };
  const hasRuntimeContext = Boolean(input.runtimeContext);
  const runtime = input.runtimeContext ?? {};
  const isActiveTurn = runtime.isActiveTurn ?? (
    hasRuntimeContext
      ? Boolean(
        !runtime.isInitialHistoryMessage
        && runtime.isLatestAssistantMessage
        && (
          runtime.isStreaming
          || runtime.chatStatus === "streaming"
          || runtime.chatStatus === "submitted"
        ),
      )
      : true
  );
  const assistantText = textBlocks(input.blocks).filter((block) => cleanString(block.text));
  const assistantArtifacts = artifactBlocks(input.blocks);
  const allToolBlocks = toolBlocks(input.blocks);
  const previews = input.artifactPreviewByToolCallId ?? {};
  const analyses = allToolBlocks
    .filter((block) => isRecognizedTurnTool(block))
    .map((block) => analyzeTool(block, previews[toolCallIdOf(block)]));
  const consumedTools = analyses.filter((tool) => tool.shouldConsume);
  const diagnosticToolBlocks = allToolBlocks.filter((block) => (
    !block.hiddenPinnedRun
    && !isRecognizedTurnTool(block)
  ));
  const hasConsumedTool = consumedTools.length > 0;
  // Pinned runs hide their run_skill part behind the persisted text, so read
  // every run_skill result rather than only the consumed ones.
  const checkRunnerReports = allToolBlocks
    .filter((block) => cleanString(block.invocation.toolName) === "run_skill")
    .flatMap((block) => {
      const report = checkRunnerReportFromRunSkillResult(parseRunSkillResult(block.invocation.result));
      return report ? [{ key: `${toolCallIdOf(block)}:check-runner-report`, report }] : [];
    });

  const skillRunIds = Array.from(new Set(allToolBlocks
    .filter((block) => cleanString(block.invocation.toolName) === "run_skill")
    .map((block) => parseRunSkillResult(block.invocation.result)?.run_id)
    .filter((id): id is string => typeof id === "string" && id.length > 0)));

  const actions: TurnAction[] = [];
  const panels: ArtifactPanelData[] = [];
  const consumedHiddenDownloadKeys: string[] = [];
  const resultUnitMap = new Map<string, ResultUnit>();

  for (const tool of consumedTools) {
    if (tool.sessionFileArtifactIds.length > 0) {
      const artifactIds = Array.from(new Set(tool.sessionFileArtifactIds));
      actions.push({
        kind: "open_session_files",
        key: `session-files:${artifactIds.join(",")}`,
        label: artifactIds.length > 1 ? `会话文件 (${artifactIds.length})` : "会话文件",
        artifactIds,
      });
    }
    for (const panel of tool.panels) {
      addPanelUnique(panels, panel);
      const panelKey = panelKeyForPanelData(panel);
      addResultUnit(resultUnitMap, {
        kind: "panel",
        label: panel.title,
        panelKey,
        artifactId: panel.artifactId,
        runId: panel.storedArtifact?.runId,
        path: panel.storedArtifact?.filename,
        primary: resultUnitMap.size === 0,
        sourceBlockIds: [tool.block.id],
      });
    }
    for (const artifact of tool.artifacts) {
      const key = addFileActions(actions, tool.runId, artifact);
      addResultUnit(resultUnitMap, {
        kind: "run_file",
        label: artifact.name,
        runId: tool.runId,
        path: artifact.path || artifact.name,
        hiddenDownloadKey: key,
        primary: resultUnitMap.size === 0,
        sourceBlockIds: [tool.block.id],
      });
    }
    if (tool.panelData?.storedArtifact) {
      addFileActions(actions, tool.panelData.storedArtifact.runId, {
        name: tool.panelData.storedArtifact.filename,
        path: tool.panelData.storedArtifact.filename,
      });
      addResultUnit(resultUnitMap, {
        kind: "run_file",
        label: tool.panelData.storedArtifact.filename,
        runId: tool.panelData.storedArtifact.runId,
        path: tool.panelData.storedArtifact.filename,
        hiddenDownloadKey: hiddenDownloadKey(tool.panelData.storedArtifact.runId, tool.panelData.storedArtifact.filename),
        primary: resultUnitMap.size === 0,
        sourceBlockIds: [tool.block.id],
      });
    }
  }

  for (const block of assistantArtifacts) {
    addResultUnit(resultUnitMap, {
      kind: "inline_artifact",
      label: block.segment.title || block.meta?.title || "Artifact",
      artifactId: block.meta?.artifact_id || block.artifactId,
      primary: resultUnitMap.size === 0,
      sourceBlockIds: [block.id],
      inlineArtifact: block,
    });
  }

  for (const entry of hiddenDownloads) {
    for (const artifact of entry.artifacts) {
      const key = addFileActions(actions, entry.runId, artifact);
      consumedHiddenDownloadKeys.push(key);
      addResultUnit(resultUnitMap, {
        kind: "hidden_download",
        label: artifact.name,
        runId: entry.runId,
        path: artifact.path || artifact.name,
        hiddenDownloadKey: key,
        primary: resultUnitMap.size === 0,
        sourceBlockIds: allToolBlocks
          .filter((block) => toolCallIdOf(block) === entry.toolCallId)
          .map((block) => block.id),
      });
    }
  }

  const primaryPanel = panels[0] || null;
  if (primaryPanel) {
    addPanelAction(actions, primaryPanel, true);
  }
  for (const panel of panels.slice(1)) {
    addPanelAction(actions, panel, false);
  }

  const warnings = uniqueByKey(consumedTools.flatMap((tool) => tool.warnings));
  const warningSummary = summarizeWarnings(warnings);
  const diagnosticToolDetails = diagnosticToolBlocks.flatMap((block) => {
    const toolCallId = toolCallIdOf(block);
    const toolName = cleanString(block.invocation.toolName) || "unknown";
    const state = cleanString(block.runProgress?.status) || cleanString(block.invocation.state);
    const item = detail(
      `${toolCallId}:diagnostic`,
      `工具：${toolName}`,
      state ? `状态：${state}` : undefined,
      state,
      statusTone(state.toLowerCase()),
    );
    return item ? [item] : [];
  });
  const activityDetails = uniqueByKey([
    ...consumedTools.flatMap((tool) => tool.details),
    ...diagnosticToolDetails,
  ]);
  const resultUnits = Array.from(resultUnitMap.values());
  const compactBody = resultUnits.length === 0
    ? compactTerminalBody(input.blocks, consumedTools)
    : null;
  const bodies = [
    ...consumedTools.map(bodyFromTool).filter((body): body is TurnBody => Boolean(body)),
    ...(compactBody ? [compactBody] : []),
  ];
  const hasDefaultAgentChatInlineBody = consumedTools.some((tool) => (
    tool.isDefaultAgentChatInline
    && bodies.some((body) => body.key === `${tool.toolCallId}:formatted-output`)
  ));
  // chat_inline already renders the model output as the canonical turn body.
  // Its adjacent assistant text is the streaming/persistence copy, not a second
  // user-facing summary.
  const hasCompactTerminalEnvelope = consumedTools.some((tool) => (
    tool.isDefaultAgentCompactEnvelope || tool.isDefaultAgentCompactTerminal
  ));
  // A check report states its own verdict; the adjacent text is only its
  // persisted copy (raw JSON in older turns), never the visible summary.
  const summaryFromText = checkRunnerReports.length > 0
    ? checkRunnerReports.map(({ report }) => checkRunnerReportSummary(report)).join("；")
    : hasDefaultAgentChatInlineBody || compactBody || hasCompactTerminalEnvelope
    ? ""
    : textSummaryFromBlocks(assistantText, { allowStructured: !resultUnits.length && bodies.length === 0 });
  const outputSummary = summarizeText(consumedTools.map((tool) => tool.formattedOutput).filter(Boolean).join("\n\n"));
  const hasArtifactGroup = resultUnits.length > 1;
  const hasArtifactResult = resultUnits.length > 0;
  const reviewFailureSummary = consumedTools
    .filter((tool) => tool.isDefaultAgentCompactEnvelope && cleanString(asRecord(tool.parsed).status) === "failed")
    .map((tool) => chatReviewFailureMessage(asRecord(tool.parsed).error_code, asRecord(tool.parsed).input_capacity_chars)).find(Boolean);
  const summary = hasArtifactGroup
    ? (summaryFromText || `已生成 ${resultUnits.length} 个结果，可在右侧查看。`)
    : hasArtifactResult
      ? (summaryFromText || panelSummary(primaryPanel))
      : (summaryFromText || (bodies.length > 0 ? "" : outputSummary) || undefined);
  const hasUsableResult = Boolean(
    primaryPanel
    || hasArtifactResult
    || summary
    || bodies.length > 0
    || checkRunnerReports.length > 0
    || consumedTools.some((tool) => tool.hasUsableResult)
  );
  const { status, flags } = deriveStatus({
    hasUsableResult,
    warnings,
    tools: consumedTools,
    isActiveTurn,
    diagnosticTools: diagnosticToolBlocks,
  });

  const plainEligible = input.message.role === "assistant"
    && !hasConsumedTool
    && warnings.length === 0
    && panels.length === 0
    && actions.length === 0
    && activityDetails.length === 0
    && hiddenDownloads.length === 0
    && checkRunnerReports.length === 0
    && assistantArtifacts.length === 0;

  const consumedBlockIds = new Set<string>();
  const consumedToolCallIds = new Set<string>();
  if (!plainEligible) {
    for (const tool of consumedTools) {
      consumedBlockIds.add(tool.block.id);
      consumedToolCallIds.add(tool.toolCallId);
    }
    for (const block of diagnosticToolBlocks) {
      consumedBlockIds.add(block.id);
      consumedToolCallIds.add(toolCallIdOf(block));
    }
    for (const unit of resultUnits) {
      for (const sourceBlockId of unit.sourceBlockIds) {
        consumedBlockIds.add(sourceBlockId);
      }
    }
    if (hasConsumedTool || hasUsableResult || warnings.length > 0 || hiddenDownloads.length > 0) {
      for (const block of assistantText) {
        consumedBlockIds.add(block.id);
      }
    }
    for (const block of allToolBlocks) {
      if (block.hiddenPinnedRun && hiddenDownloads.some((entry) => entry.toolCallId === toolCallIdOf(block))) {
        consumedBlockIds.add(block.id);
        consumedToolCallIds.add(toolCallIdOf(block));
      }
    }
  }

  let kind: TurnKind = "plain";
  if (!plainEligible) {
    if ((status === "failed" || status === "blocked" || status === "cancelled") && !hasUsableResult) {
      kind = "error";
    } else if (hasArtifactGroup) {
      kind = "artifact_group";
    } else if (primaryPanel || hasArtifactResult) {
      kind = "artifact_result";
    } else if (hasUsableResult) {
      kind = "text_result";
    } else if (hasConsumedTool || activityDetails.length > 0) {
      kind = "activity";
    }
  }

  const firstPreviewCandidate = consumedTools
    .filter((tool) => !tool.isDefaultAgentChatInline)
    .map((tool) => autoOpenForPreview(previews[tool.toolCallId], panelState))
    .find(Boolean);
  const firstPanelCandidate = panels.length <= 1
    ? consumedTools.map(autoOpenForPanel).find(Boolean)
    : undefined;
  const sessionFilesAutoOpenKey = consumedTools
    .filter((tool) => tool.sessionFilesAutoOpen)
    .map((tool) => `session-files:${Array.from(new Set(tool.sessionFileArtifactIds)).join(",")}`)
    .find(Boolean);
  const headingTitle = firstMarkdownHeading(consumedTools.map((tool) => tool.formattedOutput).find(Boolean) || "");
  const panelTitle = isGenericPanelTitle(primaryPanel?.title) ? "" : cleanString(primaryPanel?.title);
  const nonGenericHeadingTitle = isGenericPanelTitle(headingTitle) ? "" : headingTitle;
  const artifactDisplayTitle = panelTitle
    || nonGenericHeadingTitle
    || (hasArtifactGroup ? `已生成 ${resultUnits.length} 个结果` : undefined);
  const compactSuccessActivityOnly = kind === "activity"
    && status === "success"
    && !hasUsableResult
    && consumedTools.length === 1
    && consumedTools[0].isDefaultAgentCompactTerminal;
  const displayTitle = compactSuccessActivityOnly
    ? undefined
    : kind === "artifact_result" || kind === "artifact_group"
    ? artifactDisplayTitle
    : kind === "activity" || kind === "error"
      ? statusTitle(status)
      : undefined;
  const primaryContentKind: PrimaryContentKind = kind === "error"
    ? "failure"
    : kind === "artifact_result" || kind === "artifact_group"
      ? "result_group"
      : kind === "activity"
        ? "progress"
        : "text";
  const primarySourceBlockIds = Array.from(consumedBlockIds);

  return {
    kind,
    status,
    primaryContent: {
      kind: primaryContentKind,
      sourceBlockIds: primarySourceBlockIds,
    },
    displayTitle,
    summary: status === "failed" ? reviewFailureSummary || summary : summary,
    bodies,
    ...(checkRunnerReports.length > 0 ? { checkRunnerReports } : {}),
    ...(skillRunIds.length > 0 ? { skillRunIds } : {}),
    primaryPanel: primaryPanel || undefined,
    actions,
    activitySummary: activityDetails[activityDetails.length - 1]?.summary || activityDetails[activityDetails.length - 1]?.title,
    activityDetails,
    warnings,
    warningSummary,
    warningDetails: warnings,
    diagnostics: {
      warnings,
      activity: activityDetails,
    },
    resultUnits: resultUnits.map((unit) => ({
      ...unit,
      primary: unit.primary || Boolean(primaryPanel && unit.panelKey && unit.panelKey === panelKeyForPanelData(primaryPanel)),
    })),
    flags,
    autoOpenCandidate: firstPreviewCandidate || firstPanelCandidate,
    sessionFilesAutoOpenKey,
    hiddenDownloads,
    consumedBlockIds: Array.from(consumedBlockIds),
    consumedToolCallIds: Array.from(consumedToolCallIds),
    consumedHiddenDownloadKeys: Array.from(new Set(consumedHiddenDownloadKeys)),
  };
}
