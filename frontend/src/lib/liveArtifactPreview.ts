import type { ArtifactPanelData } from "@/components/chat/ArtifactPanel";

export type ArtifactPreviewStatus = "running" | "finalizing" | "finalized" | "error" | "cancelled";

export type ArtifactPreviewEventBase = {
  type: "artifact_preview";
  phase: "start" | "snapshot" | "delta" | "finish" | "error" | "cancelled";
  toolCallId?: string;
  runId?: string;
  previewId?: string;
  source?: string;
  title?: string;
  contentType?: string;
  language?: string;
  artifactPath?: string;
};

export type ArtifactPreviewEvent = ArtifactPreviewEventBase & {
  artifactId?: string;
  canAutoOpen?: boolean;
  renderer?: string;
  seq?: number;
  appendMarkdown?: string;
  content?: string;
  truncated?: boolean;
  lineCount?: number;
  charCount?: number;
  message?: string;
  status?: string;
  projectionMode?: string;
  richPrimaryId?: string;
  richArtifacts?: unknown[];
};

export type LiveArtifactPreview = {
  previewId: string;
  toolCallId: string;
  runId: string;
  title: string;
  contentType: "markdown" | "text";
  language: "markdown" | "text";
  artifactPath: string;
  status: ArtifactPreviewStatus;
  canAutoOpen: boolean;
  lastGoodContent: string;
  lastSeq: number;
  artifactId?: string;
  message?: string;
  projectionMode?: string;
  richPrimaryId?: string;
  richArtifacts?: unknown[];
};

export type LiveArtifactPreviewState = Record<string, LiveArtifactPreview>;

const TERMINAL_PREVIEW_STATUSES: ReadonlySet<ArtifactPreviewStatus> = new Set([
  "finalized",
  "error",
  "cancelled",
]);

function isPreviewContentType(value: unknown): value is "markdown" | "text" {
  return value === "markdown" || value === "text";
}

export function isArtifactPreviewEvent(value: unknown): value is ArtifactPreviewEvent {
  if (!value || typeof value !== "object") return false;
  const event = value as ArtifactPreviewEvent;
  if (event.type !== "artifact_preview") return false;
  if (!event.phase || !["start", "snapshot", "delta", "finish", "error", "cancelled"].includes(event.phase)) return false;
  return event.source === "default_agent";
}

function keyParts(event: ArtifactPreviewEvent): {
  previewId: string;
  toolCallId: string;
  runId: string;
} | null {
  const previewId = typeof event.previewId === "string" ? event.previewId : "";
  const toolCallId = typeof event.toolCallId === "string" ? event.toolCallId : "";
  const runId = typeof event.runId === "string" ? event.runId : "";
  if (!previewId || !toolCallId || !runId) return null;
  return { previewId, toolCallId, runId };
}

export function reduceLiveArtifactPreviewEvent(
  state: LiveArtifactPreviewState,
  event: ArtifactPreviewEvent,
): LiveArtifactPreviewState {
  const key = keyParts(event);
  if (!key) return state;

  if (event.phase === "snapshot") {
    const previous = state[key.previewId];
    if (previous && TERMINAL_PREVIEW_STATUSES.has(previous.status)) return state;
    // C3-lite does not implement content snapshots. Ignore defensively.
    return state;
  }

  if (event.phase === "delta") {
    const previous = state[key.previewId];
    if (!previous) return state;
    if (TERMINAL_PREVIEW_STATUSES.has(previous.status)) return state;
    const seq = typeof event.seq === "number" && Number.isFinite(event.seq) ? event.seq : 0;
    if (seq <= previous.lastSeq) return state;
    const delta = typeof event.appendMarkdown === "string" ? event.appendMarkdown : "";
    if (!delta) return state;
    return {
      ...state,
      [key.previewId]: {
        ...previous,
        status: previous.status === "finalized" ? previous.status : "running",
        lastSeq: seq,
        lastGoodContent: `${previous.lastGoodContent}${delta}`.slice(0, 256 * 1024),
      },
    };
  }

  const previous = state[key.previewId];
  if (previous && TERMINAL_PREVIEW_STATUSES.has(previous.status)) return state;
  const contentType = isPreviewContentType(event.contentType)
    ? event.contentType
    : previous?.contentType;
  const language = isPreviewContentType(event.language)
    ? event.language
    : previous?.language || contentType;
  const artifactPath = typeof event.artifactPath === "string" && event.artifactPath
    ? event.artifactPath
    : previous?.artifactPath;
  if (!contentType || !language || !artifactPath) return state;

  const title = typeof event.title === "string" && event.title
    ? event.title
    : previous?.title || artifactPath.split("/").pop() || "生成结果";

  const base: LiveArtifactPreview = {
    previewId: key.previewId,
    toolCallId: key.toolCallId,
    runId: key.runId,
    title,
    contentType,
    language,
    artifactPath,
    status: previous?.status || "running",
    canAutoOpen: previous?.canAutoOpen || false,
    lastGoodContent: previous?.lastGoodContent || "",
    lastSeq: previous?.lastSeq || 0,
    artifactId: previous?.artifactId,
    message: previous?.message,
    projectionMode: previous?.projectionMode,
    richPrimaryId: previous?.richPrimaryId,
    richArtifacts: previous?.richArtifacts,
  };

  let next: LiveArtifactPreview;
  if (event.phase === "start") {
    next = {
      ...base,
      status: event.canAutoOpen ? "running" : "finalizing",
      canAutoOpen: event.canAutoOpen === true,
      message: undefined,
    };
  } else if (event.phase === "finish") {
    if (typeof event.artifactId !== "string" || !event.artifactId) {
      next = {
        ...base,
        status: "error",
        canAutoOpen: false,
        message: "未能保存最终 Artifact，已保留当前预览内容。",
      };
    } else {
    next = {
      ...base,
      status: "finalized",
      canAutoOpen: false,
      artifactId: event.artifactId,
      message: undefined,
      projectionMode: typeof event.projectionMode === "string" ? event.projectionMode : previous?.projectionMode,
      richPrimaryId: typeof event.richPrimaryId === "string" ? event.richPrimaryId : previous?.richPrimaryId,
      richArtifacts: Array.isArray(event.richArtifacts) ? event.richArtifacts : previous?.richArtifacts,
    };
    }
  } else {
    next = {
      ...base,
      status: event.phase,
      canAutoOpen: false,
      message: typeof event.message === "string" ? event.message : undefined,
    };
  }

  if (
    previous
    && previous.status === next.status
    && previous.canAutoOpen === next.canAutoOpen
    && previous.artifactId === next.artifactId
    && previous.message === next.message
    && previous.title === next.title
    && previous.artifactPath === next.artifactPath
    && previous.lastGoodContent === next.lastGoodContent
    && previous.lastSeq === next.lastSeq
    && previous.projectionMode === next.projectionMode
    && previous.richPrimaryId === next.richPrimaryId
    && previous.richArtifacts === next.richArtifacts
  ) {
    return state;
  }

  return {
    ...state,
    [key.previewId]: next,
  };
}

export function liveArtifactPanelData(preview: LiveArtifactPreview): ArtifactPanelData {
  return {
    id: `live-artifact-${preview.previewId}`,
    type: preview.contentType,
    code: preview.lastGoodContent,
    language: preview.language,
    title: preview.title,
    artifactId: `live-${preview.previewId}`,
    livePreviewId: preview.previewId,
    liveStatus: preview.status,
    liveArtifactPath: preview.artifactPath,
  };
}

export function persistedPanelDataFromPreview(preview: LiveArtifactPreview): ArtifactPanelData | null {
  if (!preview.artifactId) return null;
  return {
    id: `artifact-${preview.artifactId}`,
    type: preview.contentType,
    code: preview.lastGoodContent,
    language: preview.language,
    title: preview.title,
    artifactId: preview.artifactId,
  };
}
