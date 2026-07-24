import type {
  ArtifactPanelState,
  AutoOpenCandidate,
} from "./assistantTurnView";

export type AssistantTurnArtifactAutoOpenInput = {
  candidate?: AutoOpenCandidate;
  isInitialHistoryMessage: boolean;
  hydrated: boolean;
  autoOpenBlocked: boolean;
  artifactPanelState: ArtifactPanelState;
  chatStatus: string;
  blockedLivePreviewIds: ReadonlySet<string>;
  autoOpenedLivePreviewIds: ReadonlySet<string>;
  autoOpenedKeys: ReadonlySet<string>;
};

export type AssistantTurnArtifactAutoOpenDecision = {
  candidate: AutoOpenCandidate;
  markAutoOpenedKeys: string[];
  markLivePreviewId?: string;
};

export function decideAssistantTurnArtifactAutoOpen(
  input: AssistantTurnArtifactAutoOpenInput,
): AssistantTurnArtifactAutoOpenDecision | null {
  const candidate = input.candidate;
  if (!candidate) return null;
  if (input.isInitialHistoryMessage || !input.hydrated || input.autoOpenBlocked) return null;

  const replacingOpenPanel = candidate.kind === "persisted_artifact"
    && Boolean(candidate.replacePanelKey)
    && input.artifactPanelState.panelKey === candidate.replacePanelKey;
  if (candidate.kind === "persisted_artifact" && candidate.replacePanelKey && !replacingOpenPanel) {
    return null;
  }
  if (!replacingOpenPanel && input.artifactPanelState.isOpen) return null;

  if (candidate.kind === "live_preview") {
    if (input.chatStatus !== "streaming" && input.chatStatus !== "submitted") return null;
    if (input.blockedLivePreviewIds.has(candidate.livePreviewId)) return null;
    if (input.autoOpenedLivePreviewIds.has(candidate.livePreviewId)) return null;
    return {
      candidate,
      markAutoOpenedKeys: [],
      markLivePreviewId: candidate.livePreviewId,
    };
  }

  if (
    input.autoOpenedKeys.has(candidate.panelKey)
    || input.autoOpenedKeys.has(candidate.toolCallId)
  ) {
    return null;
  }
  return {
    candidate,
    markAutoOpenedKeys: [candidate.panelKey, candidate.toolCallId],
  };
}
