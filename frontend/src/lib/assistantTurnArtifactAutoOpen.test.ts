/**
 * Run with: npx tsx src/lib/assistantTurnArtifactAutoOpen.test.ts
 */
import assert from "node:assert/strict";
import type { AutoOpenCandidate } from "./assistantTurnView";
import { decideAssistantTurnArtifactAutoOpen } from "./assistantTurnArtifactAutoOpen";

const panelData = {
  id: "artifact-1",
  type: "markdown" as const,
  code: "# Result",
  language: "markdown",
  artifactId: "artifact-1",
  title: "Result",
};

const persisted: AutoOpenCandidate = {
  kind: "persisted_artifact",
  panelKey: "artifact:artifact-1",
  toolCallId: "tool-1",
  artifactId: "artifact-1",
  panelData,
};

const live: AutoOpenCandidate = {
  kind: "live_preview",
  panelKey: "live:preview-1",
  toolCallId: "tool-1",
  livePreviewId: "preview-1",
  panelData: {
    ...panelData,
    id: "live-preview-1",
    artifactId: "live-preview-1",
    livePreviewId: "preview-1",
  },
};

function decide(
  overrides: Partial<Parameters<typeof decideAssistantTurnArtifactAutoOpen>[0]> = {},
) {
  return decideAssistantTurnArtifactAutoOpen({
    candidate: persisted,
    isInitialHistoryMessage: false,
    hydrated: true,
    autoOpenBlocked: false,
    artifactPanelState: { isOpen: false },
    chatStatus: "ready",
    blockedLivePreviewIds: new Set(),
    autoOpenedLivePreviewIds: new Set(),
    autoOpenedKeys: new Set(),
    ...overrides,
  });
}

assert.equal(decide({ isInitialHistoryMessage: true }), null);
assert.equal(decide({ hydrated: false }), null);
assert.equal(decide({ autoOpenBlocked: true }), null);
assert.equal(decide({ artifactPanelState: { isOpen: true, panelKey: "artifact:other" } }), null);
assert.equal(decide({ autoOpenedKeys: new Set(["tool-1"]) }), null);

const persistedDecision = decide();
assert.deepEqual(persistedDecision?.markAutoOpenedKeys, ["artifact:artifact-1", "tool-1"]);

assert.equal(decide({ candidate: live, chatStatus: "ready" }), null);
assert.equal(decide({
  candidate: live,
  chatStatus: "streaming",
  blockedLivePreviewIds: new Set(["preview-1"]),
}), null);
assert.equal(decide({
  candidate: live,
  chatStatus: "streaming",
  autoOpenedLivePreviewIds: new Set(["preview-1"]),
}), null);
assert.equal(
  decide({ candidate: live, chatStatus: "streaming" })?.markLivePreviewId,
  "preview-1",
);

const finalizedReplacement: AutoOpenCandidate = {
  ...persisted,
  artifactId: "artifact-final",
  panelKey: "artifact:artifact-final",
  replacePanelKey: "live:preview-1",
};
assert.equal(decide({
  candidate: finalizedReplacement,
  artifactPanelState: { isOpen: true, panelKey: "artifact:other" },
}), null);
assert.equal(
  decide({
    candidate: finalizedReplacement,
    artifactPanelState: { isOpen: true, panelKey: "live:preview-1" },
  })?.candidate.panelKey,
  "artifact:artifact-final",
);

console.log("assistant turn artifact auto-open tests passed");
