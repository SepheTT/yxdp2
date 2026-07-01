import type { ArtifactPanelData } from "@/components/chat/ArtifactPanel";

export type ArtifactPreviewStatus = "running" | "finalizing" | "finalized" | "error" | "cancelled";

export type ArtifactPreviewEventBase = {
  type: "artifact_preview";
  phase: "start" | "snapshot" | "finish" | "error" | "cancelled";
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
  content?: string;
  truncated?: boolean;
  lineCount?: number;
  charCount?: number;
  message?: string;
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
  artifactId?: string;
  message?: string;
};

export type LiveArtifactPreviewState = Record<string, LiveArtifactPreview>;

function isPreviewContentType(value: unknown): value is "markdown" | "text" {
  return value === "markdown" || value === "text";
}

export function isArtifactPreviewEvent(value: unknown): value is ArtifactPreviewEvent {
  if (!value || typeof value !== "object") return false;
  const event = value as ArtifactPreviewEvent;
  if (event.type !== "artifact_preview") return false;
  if (!event.phase || !["start", "snapshot", "finish", "error", "cancelled"].includes(event.phase)) return false;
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
    // C3-lite does not implement content snapshots. Ignore defensively.
    return state;
  }

  const previous = state[key.previewId];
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
    artifactId: previous?.artifactId,
    message: previous?.message,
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
    if (typeof event.artifactId !== "string" || !event.artifactId) return state;
    next = {
      ...base,
      status: "finalized",
      canAutoOpen: false,
      artifactId: event.artifactId,
      message: undefined,
    };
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
