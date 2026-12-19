"use client";
import { SkillRecommendationCards } from "./SkillRecommendationCards";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { useCanViewTechnicalDetails } from "@/lib/technical-details-access";
import { isSourceQaResult, prepareSourceQaAnswer, type SourceQaResult } from "./source-qa-presentation";
import { sourceQaRetryOrigin, type SourceQaRetryRequest } from "./source-qa-retry";
import {RuntimeLimitNotice} from '@/components/skill-run/RuntimeLimitNotice';
import {EnhancedVerificationStatus} from './PublicationNotice';
import { skillRunDetailHref } from "@/lib/skill-studio-navigation";

import { isChatSubmitKey } from "@/lib/chat-submit-key";

import React, { useEffect, useState, useRef, useCallback, useMemo, useImperativeHandle, forwardRef } from "react";
import { useChatSearchLocator } from "@/components/search/useChatSearchLocator";
import { useRouter } from "next/navigation";
import { saveEvidenceSearchDraft } from "@/lib/evidence-search-draft";
import { useChat, type Message } from "@ai-sdk/react";
import {
  Bot,
  Brain,
  Check,
  Copy,
  FileText,
  FileSearch,
  FolderOpen,
  FolderPlus,
  Loader2,
  MessageSquare,
  PanelRightOpen,
  RotateCcw,
  SlidersHorizontal,
  UserRound,
} from "lucide-react";
import { ComposerVerificationControl } from "./ComposerVerificationControl";
import { composerCanSend, composerSourceQaMode, menuComposerSkill, type ComposerSkill } from "./composer-state";
import { ChatFailureMessage } from './ChatFailureMessage';
import { SourceQaSources, isSourceQaInvocation, type SourceQaRetryScope } from "@/components/chat/SourceQaSources";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { CodeArtifact } from "@/components/chat/CodeArtifact";
import { ArtifactPanel } from "@/components/chat/ArtifactPanel";
import { AgentActivityCard } from "@/components/chat/AgentActivityCard";
import {
  buildAgentActivityView,
  type AgentActivitySelection,
  type AgentActivitySelectionCandidate,
} from "@/components/chat/agentActivity";
import {
  capabilitySelectionCandidateForOrdinal,
  capabilitySelectionNeedsMaterials,
  dedicatedCapabilityEntryHref,
  canApplyTerminalHistoryHydration,
  createFreshDedicatedSkillTask,
  currentCapabilitySelection,
  dispatchCapabilitySelection,
  dispatchCapabilityNativeSelection,
  guardCapabilitySelectionSubmit,
  shouldIgnoreCapabilitySelectionStop,
  terminalRunIdNeedingHydration,
} from "@/components/chat/capabilitySelection";
import { streamErrorBanner } from "@/components/chat/streamFinish";
import { AssistantTurnCard } from "@/components/chat/AssistantTurnCard";
import { GroundedCitationMarkdown } from "@/components/chat/GroundedCitationMarkdown";
import { PiChatExecutionRail } from "@/components/chat/PiChatExecutionRail";
import { MessageBlockRenderer } from "@/components/chat/MessageBlockRenderer";
import { RunProgressList } from "@/components/chat/RunProgress";
import { useArtifactPanel } from "@/components/chat/useArtifactPanel";
import { PatientRecordChat } from "./PatientRecordChat";
import { patientRecordDisplay } from '@/lib/patient-records';
import { ChatSkillRunCard } from "./ChatSkillRunCard";
import { useChatSkillLaunch } from './useChatSkillLaunch';
import { isDedicatedSkillRunEntry } from '@/lib/skill-launch';
import { MaterialPreparationError, prepareSkillLaunch, validateSkillMaterials } from '@/components/skill-run/skill-run-launch';
import { SkillMaterialChecklist, PendingComposerMaterials, useComposerMaterials } from "./SkillMaterialChecklist";
import { PatientRecordPicker, PatientRecordDraftTag, type PendingRecordSelection } from "./PatientRecordPicker";
import { ChatInputArea } from "@/components/chat/ChatInputArea";
import { Button } from "@/components/ui/button";
import type { AttachedFile } from "@/components/chat/ChatInputArea";
import { ReferencedFilePicker } from "@/components/chat/ReferencedFilePicker";
import type { ReferencedFile } from "@/components/chat/ReferencedFileChips";
import {
  createChatSession,
  downloadChatArtifact,
  listLibraryFilesForChat,
  retryChildArtifactDelivery,
  userHeaders,
} from "@/lib/api";
import type { LibraryFile } from "@/lib/api";
import { toast } from "sonner";
import { SessionFilesPanel } from "@/components/chat/SessionFilesPanel";
import { ChatSessionMenu } from "./ChatSessionMenu";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  getChatSession,
  getSkillRunConfigV2,
  createCurrentDocumentChatSession,
  createDocumentSetChatSession,
  requestChatModelReference,
  toInitialMessages,
  CHAT_API_BASE,
  getUserId,
  getAuthToken,
  updateChatSession,
  clearChatMessages,
  getChatLifecycleOperation,
  uploadChatFiles,
  getChatFileParseStatus,
  cancelChatRun,
  chatRuntimeErrorMessage,
  type ChatModel,
  type ChatSession,
  type SkillItem,
} from "@/lib/api";
import { Skeleton } from "@/components/ui/skeleton";
import { Badge } from "@/components/ui/badge";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";
import { ChatWelcome } from "./ChatWelcome";
import {
  buildDefaultAgentRichPanelData,
  buildRunSkillPanelData,
  collectHiddenPinnedRunDownloads,
  formatArtifactSize,
  getRunSkillOutputDisplayType,
  isStoredHtmlArtifact,
  openRunSkillArtifact,
  parseRunSkillResult,
  type HiddenPinnedRunDownload,
  type RunSkillArtifactFile,
  type RunSkillPanelData,
  type RunSkillResultPayload,
} from "@/lib/run-skill-artifacts";
import {
  normalizeRichArtifactPath,
  richArtifactChipSuffix,
  richArtifactPathsMatch,
  richArtifactPrimaryPath,
} from "@/lib/rich-artifact-ui";
import {
  deriveMessageBlocks,
  type ChatToolBlock,
  type MessageLike,
} from "@/lib/messageBlocks";
import {
  isArtifactPreviewEvent,
  liveArtifactPanelData,
  reduceLiveArtifactPreviewEvent,
  type LiveArtifactPreview,
  type LiveArtifactPreviewState,
} from "@/lib/liveArtifactPreview";
import {
  deriveAssistantTurnView,
  hiddenDownloadKey,
  panelKeyForPanelData,
  type ArtifactPanelState,
} from "@/lib/assistantTurnView";
import { decideAssistantTurnArtifactAutoOpen } from "@/lib/assistantTurnArtifactAutoOpen";
import {
  isToolInvocationComplete,
  mergeRunProgressByToolCall,
  pickLatestActiveRunProgress,
  type RunProgressEvent,
  type RunProgressState,
  normalizeRunProgressByToolCall,
} from "@/lib/run-progress";
import { useAuth } from "@/lib/auth-context";
import { useSavedArtifacts } from "@/components/chat/useSavedArtifacts";
import {
  beginFirstTurnHandoff,
  completeAcceptedFirstTurn,
  PENDING_FIRST_TURN_CONTRACT_VERSION,
  persistFirstTurnAndNavigate,
  pendingFastAnswerRequestBody,
  pendingFirstTurnRequestBody,
  removePendingFirstTurn,
  resolvePendingFirstTurnTransport,
  stableUniqueScopeIds,
  writePendingFirstTurn,
  type FirstTurnHandoff,
  type PendingFirstTurn,
  type SubmissionLock,
} from "@/components/chat/first-turn";
import { dispatchChatSessionListInvalidated } from "@/components/chat/chat-session-events";
import { ComposableEvidenceActions, DocumentGroundedAnswerCard, reviewedComposableAnswerBody } from "@/components/chat/DocumentGroundedAnswer";
import {
  composableEvidenceActionsEnvelopeFromMessage,
  documentAnswerEnvelopeFromMessage,
  documentAnswerEnvelopeFromDataPart,
  type DocumentAnswerEnvelope,
  type DocumentInteractionMode,
  effectiveDocumentContext,
} from "@/lib/document-grounded-chat";
import { CitationOriginalImages, knowledgeVisualRequests, type CitationVisualRequest } from "./CitationOriginalImages";
import { checkRunnerVisualRows } from "@/components/skill-run/CheckRunnerReport";
import { AnswerSourcesWithPreview } from "@/components/knowledge-sources/AnswerSourcesWithPreview";
import { KnowledgeSourcePreviewDialog } from "@/components/knowledge-sources/KnowledgeSourcePreviewDialog";
import { chatKnowledgeSourceOwner, runSkillResultKnowledgeSourceOwner, type KnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import {
  bindLiveKnowledgeGrounding,
  boundKnowledgeGroundingFromMessage,
  knowledgeSourceForRef,
  knowledgeSourcesInCitationOrder,
  type BoundKnowledgeGrounding,
  type KnowledgeGrounding,
} from "@/lib/knowledge-grounding";
import {
  answerModeForQuestion,
  DEEP_HANDOFF_MAX_DOCUMENTS,
  evaluateDeepHandoffScope,
  evaluateFastReferencedFileEligibility,
  fastReferencedFileBlockingMessage,
  kbAnswerActionsForStatus,
  kbFastAnswerFromDataPart,
  kbFastAnswerFromMessage,
  latestKbFastAnswerScope,
  questionForAssistantAtIndex,
  requestScopeForFastAnswer,
  type BoundKbFastAnswer,
  type KbAnswerAction,
  type KbAnswerMode,
  type KbFastAnswerMeta,
  type KbRequestScope,
} from "@/components/chat/kb-answer-routing";

export type { KbAnswerMode } from "@/components/chat/kb-answer-routing";

type EnhancedRetryScope = KbRequestScope & { referencedFileIds: string[] };

const RETRY_REFERENCE_MISMATCH = "当前引用的资料和原回答用的不同。请移除不同的引用，或清空当前引用后再试。";

function referencesMatchRetryScope(files: ReferencedFile[], scope: EnhancedRetryScope): boolean {
  if (!files.length) return true;
  // Older answers may only record the document IDs.
  const matchByFile = scope.referencedFileIds.length > 0;
  const expected = matchByFile ? scope.referencedFileIds : scope.selectedDocumentIds;
  const current = new Set(files.map((file) => matchByFile ? file.file_id : file.doc_id));
  return current.size === expected.length && expected.every((id) => current.has(id));
}

type PendingDeepAnalysis = KbRequestScope & {
  question: string;
};

type ResolvedDocumentScope = {
  files: LibraryFile[];
  unavailableIds: string[];
};

type PendingScopeSelection = {
  kind: "deep_analysis" | "source_conflict";
  question: string;
  originalScope: KbRequestScope;
  initialFiles: LibraryFile[];
  unavailableIds: string[];
};

async function resolveDocumentScopeFiles(
  selectedDocumentIds: readonly string[],
): Promise<ResolvedDocumentScope> {
  const orderedIds = stableUniqueScopeIds([...selectedDocumentIds]);
  if (orderedIds.length === 0) return { files: [], unavailableIds: [] };

  const byDocumentId = new Map<string, LibraryFile>();
  for (const category of [undefined, "system_knowledge_base"] as const) {
    if (byDocumentId.size === orderedIds.length) break;
    let page = 1;
    let pageCount = 1;
    do {
      const result = await listLibraryFilesForChat({
        ...(category ? { category } : {}),
        page,
        page_size: 100,
      });
      for (const file of result.items) {
        const documentId = String(file.doc_id || "").trim();
        if (
          orderedIds.includes(documentId)
          && file.is_searchable
          && file.storage_status !== "missing"
          && !byDocumentId.has(documentId)
        ) {
          byDocumentId.set(documentId, file);
        }
      }
      pageCount = Math.max(1, Math.ceil(result.total / Math.max(1, result.page_size)));
      page += 1;
    } while (page <= pageCount && byDocumentId.size < orderedIds.length);
  }

  return {
    files: orderedIds.flatMap((documentId) => {
      const file = byDocumentId.get(documentId);
      return file ? [file] : [];
    }),
    unavailableIds: orderedIds.filter((documentId) => !byDocumentId.has(documentId)),
  };
}

function normalizeMessageCreatedAt(value: unknown): Date | null {
  if (value instanceof Date && !Number.isNaN(value.getTime())) return value;
  if (typeof value === "string" || typeof value === "number") {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  }
  return null;
}

function formatMessageTime(date: Date): string {
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const startOfDate = new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  const time = date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  if (startOfDate === startOfToday) return time;
  if (startOfDate === startOfToday - 24 * 60 * 60 * 1000) return `昨天 ${time}`;
  const sameYear = date.getFullYear() === now.getFullYear();
  const dateLabel = sameYear
    ? date.toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" })
    : date.toLocaleDateString("zh-CN", { year: "numeric", month: "numeric", day: "numeric" });
  return `${dateLabel} ${time}`;
}

const ignoreKnowledgeSourceSelection = () => undefined;

export function PendingChatTurnStatus({
  runtimeKind,
  status,
  lastMessage,
  pendingUserMessage,
  assistantHasDefaultAgentTool = false,
  requestUsesDirectEndpoint = false,
  requestIsTask = false,
  requestIsSourceQa = false,
  kbFastProgress,
  runProgressByToolCall,
}: {
  runtimeKind?: string | null;
  status: string;
  lastMessage?: Pick<Message, "id" | "role"> | null;
  pendingUserMessage?: Pick<Message, "id" | "role"> | null;
  assistantHasDefaultAgentTool?: boolean;
  requestUsesDirectEndpoint?: boolean;
  requestIsTask?: boolean;
  requestIsSourceQa?: boolean;
  kbFastProgress?: KbAnswerProgress | null;
  runProgressByToolCall: Record<string, RunProgressState>;
}) {
  if (status !== "submitted" && status !== "streaming") {
    return null;
  }
  if (runtimeKind !== "pi_v1") {
    const activeUserMessage = lastMessage?.role === "user" ? lastMessage : pendingUserMessage;
    if (requestUsesDirectEndpoint) {
      if (!activeUserMessage || activeUserMessage.role !== "user") return null;
    } else if (lastMessage?.role !== "user") {
      return null;
    }
    const statusMessage = requestUsesDirectEndpoint && kbFastProgress
      ? kbFastProgress.message
      : status === "submitted" ? "正在思考..." : "正在生成回复...";
    return (
      <div
        className="mt-6 inline-flex items-center gap-2 rounded-sm border border-border bg-surface px-4 py-2 text-sm text-muted-foreground shadow-sm"
        data-testid={requestUsesDirectEndpoint ? "kb-answer-progress" : undefined}
        data-stage={requestUsesDirectEndpoint ? kbFastProgress?.stage : undefined}
        aria-live="polite"
      >
        <span className="animate-pulse text-primary">●</span>
        {statusMessage}
      </div>
    );
  }

  if (assistantHasDefaultAgentTool) return null;
  const activeUserMessage = lastMessage?.role === "user" ? lastMessage : pendingUserMessage;
  if (!activeUserMessage || activeUserMessage.role !== "user") return null;
  // The backend Default Agent tool call uses the submitted user message id as
  // client_message_id, so this provisional id is the same id the stream will use.
  const toolCallId = `default-agent:${activeUserMessage.id}`;
  return (
    <div
      className="mt-6 min-w-0"
      data-testid="pi-provisional-turn"
      data-tool-call-id={toolCallId}
    >
      {requestIsSourceQa ? <div role="status" className="my-2 rounded-lg border border-faint bg-surface-raised px-3 py-2 text-sm text-muted-foreground">
        进行中 · 等待开始
      </div> : <PiChatExecutionRail
        activity={runProgressByToolCall[toolCallId]?.activity}
        pendingKind={requestUsesDirectEndpoint ? "kb_fast_answer" : requestIsTask ? "task" : undefined}
        pendingProgress={requestUsesDirectEndpoint ? kbFastProgress : undefined}
        onSelectRef={ignoreKnowledgeSourceSelection}
      />}
    </div>
  );
}

// ─── File attachment state ──────────────────────────────────────────

let _batchCounter = 0;
function nextBatchId() {
  return `batch-${++_batchCounter}-${Date.now()}`;
}

function nextChatMessageId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `message-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

const CHAT_AUTO_SCROLL_BOTTOM_THRESHOLD_PX = 96;

function isNearScrollBottom(el: HTMLDivElement, slack = CHAT_AUTO_SCROLL_BOTTOM_THRESHOLD_PX): boolean {
  return el.scrollTop + el.clientHeight + slack >= el.scrollHeight;
}

// ─── ChatView ───────────────────────────────────────────────────────

export function requestedSkillIdForCurrentRequest(requestBody: unknown): string | null {
  if (!requestBody || typeof requestBody !== "object") return null;
  const value = (requestBody as Record<string, unknown>).requested_skill_id;
  if (typeof value !== "string") return null;
  return value.trim() || null;
}

export function documentAnswerModeForCurrentRequest(requestBody: unknown): "model_general" | null {
  if (!requestBody || typeof requestBody !== "object") return null;
  return (requestBody as Record<string, unknown>).document_answer_mode === "model_general"
    ? "model_general"
    : null;
}

export const KB_FAST_BETA_SOURCE_ENTRY_LABEL = "按原文重新查";

export type ChatRequestTransport = "fast_answer" | "messages";

export function effectiveChatRequestTransport(
  active: ChatRequestTransport | null,
  configured: ChatRequestTransport,
): ChatRequestTransport {
  return active ?? configured;
}

export function shouldCancelAgentRunForTransport(transport: ChatRequestTransport): boolean {
  return transport === "messages";
}

export function isOneShotEvidenceRequest(
  transport: ChatRequestTransport,
  answerMode?: KbAnswerMode | null,
): boolean {
  return transport === "fast_answer" && answerMode === "evidence_first";
}

export type ChatRequestTerminal = "success" | "error" | "stop";

export function finishChatRequestLifecycle({
  evidenceFirstRequestActiveRef,
  activeRequestTransportRef,
  setActiveRequestTransport,
  setKbAnswerMode,
  setKbAnswerProgress,
}: {
  terminal: ChatRequestTerminal;
  evidenceFirstRequestActiveRef: { current: boolean };
  activeRequestTransportRef: { current: ChatRequestTransport | null };
  setActiveRequestTransport: (transport: ChatRequestTransport | null) => void;
  setKbAnswerMode: (mode: KbAnswerMode) => void;
  setKbAnswerProgress: (progress: KbAnswerProgress | null) => void;
}): void {
  if (evidenceFirstRequestActiveRef.current) {
    setKbAnswerMode("fast_answer");
  }
  evidenceFirstRequestActiveRef.current = false;
  activeRequestTransportRef.current = null;
  setActiveRequestTransport(null);
  setKbAnswerProgress(null);
}

type PendingCancelIntent =
  | { kind: "any-running" }
  | { kind: "specific"; runId: string };

export async function executeChatStop({
  transport,
  currentRunId,
  updatePendingCancel,
  cancelAgentRun,
  clearPendingCancelIfMatches,
  stopLocalStream,
  finishRequest,
  clearAttachments,
  warn,
}: {
  transport: ChatRequestTransport;
  currentRunId: string | null;
  updatePendingCancel: (intent: PendingCancelIntent) => void;
  cancelAgentRun: (runId: string) => Promise<unknown>;
  clearPendingCancelIfMatches: (runId: string) => void;
  stopLocalStream: () => void;
  finishRequest: (terminal: ChatRequestTerminal) => void;
  clearAttachments: () => void;
  warn?: (message: string, error: unknown) => void;
}): Promise<void> {
  if (shouldCancelAgentRunForTransport(transport) && currentRunId) {
    updatePendingCancel({ kind: "specific", runId: currentRunId });
    try {
      await cancelAgentRun(currentRunId);
      clearPendingCancelIfMatches(currentRunId);
    } catch (error) {
      warn?.("cancelChatRun failed (will retry)", error);
    }
  } else if (shouldCancelAgentRunForTransport(transport)) {
    updatePendingCancel({ kind: "any-running" });
  }
  stopLocalStream();
  finishRequest("stop");
  clearAttachments();
}

export function kbFastBetaSourceEntryMode(): KbAnswerMode {
  return "evidence_first";
}

export function isKbFastAnswerEnabled(
  raw = process.env.NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED,
): boolean {
  return raw?.trim().toLowerCase() === "true";
}

export function initialKbAnswerMode(
  fastEnabled: boolean,
  sessionType?: ChatSession["session_type"],
): KbAnswerMode {
  if (sessionType === "chat") return "deep_agent";
  if (sessionType === "knowledge_query") return "fast_answer";
  return fastEnabled ? "fast_answer" : "deep_agent";
}

export function kbAnswerModeUsesDirectEndpoint(
  mode: KbAnswerMode,
  fastEnabled: boolean,
): boolean {
  return mode === "evidence_first" || (mode === "fast_answer" && fastEnabled);
}

export type KbAnswerProgress = {
  stage: "retrieving" | "generating" | "validating" | "fallback";
  message: string;
};

export function latestKbAnswerProgress(data: unknown): KbAnswerProgress | null {
  if (!Array.isArray(data)) return null;
  const parts = data.flatMap((item) => Array.isArray(item) ? item : [item]);
  for (let index = parts.length - 1; index >= 0; index -= 1) {
    const part = parts[index];
    if (!part || typeof part !== "object") continue;
    const value = part as Record<string, unknown>;
    if (value.type !== "kb_answer_progress") continue;
    const stage = String(value.stage || "") as KbAnswerProgress["stage"];
    const message = String(value.message || "").trim();
    if (["retrieving", "generating", "validating", "fallback"].includes(stage) && message) {
      return { stage, message };
    }
  }
  return null;
}

export function freshKbAnswerProgress(
  data: unknown,
  previousCursor: number,
): { cursor: number; progress: KbAnswerProgress | null } {
  if (!Array.isArray(data)) return { cursor: 0, progress: null };
  const cursor = previousCursor > data.length ? 0 : Math.max(0, previousCursor);
  return {
    cursor: data.length,
    progress: latestKbAnswerProgress(data.slice(cursor)),
  };
}

export function fastAnswerRecentContext(
  messages: Message[],
  currentUserMessageId?: string,
): Array<{ role: "user" | "assistant"; content: string }> {
  const selected: Array<{ role: "user" | "assistant"; content: string }> = [];
  const counts = { user: 0, assistant: 0 };
  for (const message of [...messages].reverse()) {
    if (
      ['skill_run_request', 'skill_run_card'].includes((message as unknown as import('@/lib/api').ApiChatMessage).messageType || '')
      || message.id === currentUserMessageId
      || (message.role !== "user" && message.role !== "assistant")
    ) continue;
    const role = message.role;
    if (counts[role] >= 2) continue;
    const content = String(message.content || "").trim();
    if (!content) continue;
    counts[role] += 1;
    selected.push({
      role,
      content: content.slice(0, role === "assistant" ? 1000 : 800),
    });
  }
  selected.reverse();
  let remaining = 4000;
  return selected.flatMap((item) => {
    if (remaining <= 0) return [];
    const content = item.content.slice(0, remaining);
    remaining -= content.length;
    return content ? [{ ...item, content }] : [];
  });
}

export interface ChatViewHandle {
  openArtifact: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void;
  closeArtifact: () => void;
  closeFiles: () => void;
  scrollToToolCall: (toolCallId: string) => void;
}

interface ChatViewProps {
  sessionId: string;
  session: ChatSession;
  initialMessages: ReturnType<typeof toInitialMessages>;
  initialRunProgressByToolCall: Record<string, RunProgressState>;
  models: ChatModel[];
  modelSelectionLocked?: boolean;
  skills: SkillItem[];
  skillsLoading?: boolean;
  skillsError?: string | null;
  onRetrySkills?: () => void;
  onSessionUpdate: (s: ChatSession) => void;
  pinnedInputs?: Record<string, string>;
  submitBlockedReason?: string | null;
  readOnly?: boolean;
  readOnlyNotice?: string;
  onRunHistoryOpen?: () => void;
  onArtifactOpen?: () => void;
  /** Called whenever SessionFilesPanel open-state changes; parent uses it to
   *  close sibling panels (RunHistoryDrawer) so the two never overlap. */
  onFilesPanelOpenChange?: (open: boolean) => void;
  documentInteractionMode?: DocumentInteractionMode;
  allowDocumentPicker?: boolean;
  onOpenDocumentPicker?: () => void;
  initialDraft?: string;
  documentFeedbackHrefBase?: string;
  initialSubmission?: PendingFirstTurn | null;
  initialKnowledgeDocumentIds?: string[];
  onInitialSubmissionAccepted?: () => void;
  controlledEvidence?: boolean;
}

export const ChatView = forwardRef<ChatViewHandle, ChatViewProps>(function ChatView(props, ref) {
  return props.session.session_type === "patient_record"
    ? <PatientRecordChat key={props.sessionId} sessionId={props.sessionId} />
    : <OrdinaryChatView {...props} ref={ref} />;
});

const OrdinaryChatView = forwardRef<ChatViewHandle, ChatViewProps>(function ChatView({
  sessionId,
  session,
  initialMessages,
  initialRunProgressByToolCall,
  models,
  modelSelectionLocked = false,
  skills,
  skillsLoading = false,
  skillsError = null,
  onRetrySkills,
  onSessionUpdate,
  pinnedInputs,
  submitBlockedReason,
  readOnly,
  readOnlyNotice,
  onRunHistoryOpen,
  onArtifactOpen,
  onFilesPanelOpenChange,
  documentInteractionMode = "none",
  allowDocumentPicker = false,
  onOpenDocumentPicker,
  initialDraft,
  documentFeedbackHrefBase,
  initialSubmission = null,
  initialKnowledgeDocumentIds = [],
  onInitialSubmissionAccepted,
  controlledEvidence = false,
}, ref) {
  const router = useRouter();
  const { user: recordUser } = useAuth();
  const canChooseModel = useCanViewTechnicalDetails();
  const [patientPicker, setPatientPicker] = useState(false);
  const [pendingRecord, setPendingRecord] = useState<PendingRecordSelection | null>(initialSubmission?.materialRecord || null);
  const policyAllowsSend = composerCanSend(session, readOnly);
  const policyAllowsSendRef = useRef(policyAllowsSend);
  policyAllowsSendRef.current = policyAllowsSend;
  const [openingLatest, setOpeningLatest] = useState(false);
  const fixedContext = effectiveDocumentContext(session.document_context_json, session.controlled_publication_contract_json);
  const scopeEntries = Array.isArray(fixedContext?.documents) ? fixedContext.documents as Record<string, unknown>[] : fixedContext ? [fixedContext] : [];
  const scopeLabel = scopeEntries.map(entry => `${String(entry.document_title || entry.source_title || '当前资料')}${entry.version_number ? ` · v${entry.version_number}` : ''}`).join('；');
  const openLatest = async () => {
    const target = session.composer_policy?.latest_target;
    if (!target || openingLatest) return;
    setOpeningLatest(true);
    try {
      const next = target.kind === 'distilled_document'
        ? await createCurrentDocumentChatSession(target.document_id)
        : await createDocumentSetChatSession(target.document_ids, {controlledExcerptExperiment: Boolean(fixedContext?.controlled_excerpt_publication) && target.document_ids.length >= 2 && target.document_ids.length <= 3});
      router.push(`/chat/${next.session_id}`);
    } catch { toast.error('无法打开最新版本，请稍后重试'); }
    finally { setOpeningLatest(false); }
  };
  const documentMode = documentInteractionMode !== "none";
  const isKnowledgeQuery = session.session_type === "knowledge_query";
  const kbFastAnswerEnabled = isKbFastAnswerEnabled();
  const scrollRef = useRef<HTMLDivElement>(null);
  const shouldFollowScrollRef = useRef(true);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [kbAnswerMode, setKbAnswerMode] = useState<KbAnswerMode>(
    session.session_type === "chat"
      ? "deep_agent"
      : session.session_type === "knowledge_query"
        ? initialSubmission?.answerMode === "evidence_first" ? "evidence_first" : "fast_answer"
        : initialSubmission?.answerMode ?? initialKbAnswerMode(kbFastAnswerEnabled, session.session_type),
  );
  const [sourceQaMode, setSourceQaMode] = useState<"source_qa" | "enhanced">(() => {
    try { if (initialSubmission?.sourceQaMode) return initialSubmission.sourceQaMode; return ["source-qa/v1", "source-qa/v2"].includes(session.source_qa_preferences?.default || "") ? "source_qa" : "enhanced"; }
    catch { return "enhanced"; }
  });
  useEffect(() => {
    setSourceQaMode(initialSubmission?.sourceQaMode || (["source-qa/v1", "source-qa/v2"].includes(session.source_qa_preferences?.default || "") ? "source_qa" : "enhanced"));
  }, [sessionId, session.source_qa_preferences?.default]);
  const [enhancedRetry, setEnhancedRetry] = useState<{ messageId: string; scope: EnhancedRetryScope } | null>(null);
  const [sourceQaPrefill, setSourceQaPrefill] = useState<{messageId: string; scope: EnhancedRetryScope | null} | null>(null);
  const [retryWithCurrentSources, setRetryWithCurrentSources] = useState<ReadonlySet<string>>(() => new Set());
  const [handledSourceQaRetryError, setHandledSourceQaRetryError] = useState<Error | null>(null);
  const [kbFastProgress, setKbAnswerProgress] = useState<KbAnswerProgress | null>(null);
  const [controlledOutputMode, setControlledOutputMode] = useState<"excerpt" | "explanation">(
    process.env.NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED === "true"
      ? "explanation"
      : "excerpt",
  );
  const [activeRequestTransport, setActiveRequestTransport] = useState<ChatRequestTransport | null>(null);
  // A request carrying a capability or files goes through task handling, not answer verification.
  const [activeRequestTaskRoute, setActiveRequestTaskRoute] = useState(false);
  const [activeRequestSourceQa, setActiveRequestSourceQa] = useState(false);
  const activeRequestTransportRef = useRef<ChatRequestTransport | null>(null);
  const evidenceFirstRequestActiveRef = useRef(false);
  const chatDataLengthRef = useRef(0);
  const kbFastProgressDataCursorRef = useRef(0);
  const beginActiveRequest = useCallback((
    transport: ChatRequestTransport,
    answerMode?: KbAnswerMode | null,
    taskRoute = false,
    sourceQa = false,
  ) => {
    setActiveRequestSourceQa(sourceQa);
    activeRequestTransportRef.current = transport;
    setActiveRequestTransport(transport);
    setActiveRequestTaskRoute(taskRoute);
    evidenceFirstRequestActiveRef.current = isOneShotEvidenceRequest(transport, answerMode);
    if (transport === "fast_answer") {
      kbFastProgressDataCursorRef.current = chatDataLengthRef.current;
      setKbAnswerProgress(null);
    }
  }, []);
  const finishActiveRequest = useCallback((terminal: ChatRequestTerminal) => {
    setActiveRequestSourceQa(false);
    finishChatRequestLifecycle({
      terminal,
      evidenceFirstRequestActiveRef,
      activeRequestTransportRef,
      setActiveRequestTransport,
      setKbAnswerMode,
      setKbAnswerProgress,
    });
  }, []);
  const [liveKbFastAnswers, setLiveKbFastAnswers] = useState<Record<string, BoundKbFastAnswer>>({});
  const boundKbFastAnswerIdsRef = useRef<Set<string>>(new Set());
  const [pendingDeepAnalysis, setPendingDeepAnalysis] = useState<PendingDeepAnalysis | null>(null);
  const [pendingScopeSelection, setPendingScopeSelection] = useState<PendingScopeSelection | null>(null);
  const [deepAnalysisLaunching, setDeepAnalysisLaunching] = useState(false);
  const deepAnalysisPreparationRef = useRef(false);
  const deepAnalysisSubmissionLockRef = useRef<SubmissionLock>({ current: false });
  const deepAnalysisHandoffRef = useRef<FirstTurnHandoff | null>(null);
  const [queuedFastRegeneration, setQueuedFastRegeneration] = useState<string | null>(null);
  const [pendingInitialSubmission, setPendingInitialSubmission] = useState<PendingFirstTurn | null>(
    initialSubmission,
  );
  const [liveDocumentAnswers, setLiveDocumentAnswers] = useState<Record<string, DocumentAnswerEnvelope>>({});
  // Live KB sources, keyed by the client-side assistant message id and holding
  // the backend row id that owns each payload. The ref mirrors the state so the
  // data-part effect always reduces from the newest value;
  // boundKnowledgeGroundingIdsRef holds the backend message ids already
  // consumed, so a part can never re-bind to a later turn's message.
  const [liveKnowledgeGrounding, setLiveKnowledgeGrounding] = useState<Record<string, BoundKnowledgeGrounding>>({});
  const liveKnowledgeGroundingRef = useRef<Record<string, BoundKnowledgeGrounding>>({});
  const boundKnowledgeGroundingIdsRef = useRef<Set<string>>(new Set());
  const [attachedFiles, setAttachedFiles] = useState<AttachedFile[]>([]);
  const submittedFileIdsRef = useRef<Set<string>>(new Set());
  const [activeKbScope, setActiveKbScope] = useState<KbRequestScope>(() => {
    if (initialSubmission) {
      return {
        selectedDocumentIds: stableUniqueScopeIds(initialSubmission.selectedDocumentIds ?? []),
        selectedCollectionIds: stableUniqueScopeIds(initialSubmission.selectedCollectionIds ?? []),
      };
    }
    const hasPersistedFastAnswer = initialMessages.some((message) => (
      kbFastAnswerFromMessage(message) !== null
    ));
    if (hasPersistedFastAnswer) return latestKbFastAnswerScope(initialMessages);
    if (isKnowledgeQuery) {
      return {
        selectedDocumentIds: stableUniqueScopeIds(initialKnowledgeDocumentIds),
        selectedCollectionIds: [],
      };
    }
    return latestKbFastAnswerScope(initialMessages);
  });
  // Referenced library files — persist across messages until user removes them
  const [referencedFiles, setReferencedFiles] = useState<ReferencedFile[]>(() => (
    initialSubmission?.referencedFiles.map((file) => ({
      file_id: file.fileId,
      doc_id: file.documentId,
      original_name: file.displayName,
      is_searchable: true,
      visibility_scope: "current_user",
      storage_status: "available",
    })) ?? []
  ));
  const [refPickerOpen, setRefPickerOpen] = useState(false);
  const { artifactData, isLargeScreen, isOpen: artifactOpen, openArtifact: _rawOpenArtifact, closeArtifact } = useArtifactPanel();
  const [filesPanelOpen, _setFilesPanelOpenRaw] = useState(false);
  // Wrap setFilesPanelOpen to notify parent (mutex with RunHistoryDrawer)
  const setFilesPanelOpen = useCallback((next: boolean | ((prev: boolean) => boolean)) => {
    _setFilesPanelOpenRaw((prev) => {
      const resolved = typeof next === "function" ? (next as (p: boolean) => boolean)(prev) : next;
      if (resolved !== prev) onFilesPanelOpenChange?.(resolved);
      return resolved;
    });
  }, [onFilesPanelOpenChange]);
  const closeFiles = useCallback(() => { setFilesPanelOpen(false); }, [setFilesPanelOpen]);
  const openFiles = useCallback(() => {
    closeArtifact();
    setFilesPanelOpen(true);
  }, [closeArtifact, setFilesPanelOpen]);
  // Wrap openArtifact to notify parent (so it can close RunHistoryDrawer)
  const openArtifact = useCallback((data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => {
    _rawOpenArtifact(data);
    onArtifactOpen?.();
  }, [_rawOpenArtifact, onArtifactOpen]);
  const primaryArtifactAutoOpenBlockedRef = useRef(false);
  const blockedLivePreviewIdsRef = useRef<Set<string>>(new Set());
  const autoOpenedLivePreviewIdsRef = useRef<Set<string>>(new Set());
  const [liveArtifactPreviews, setLiveArtifactPreviews] = useState<LiveArtifactPreviewState>({});
  const liveArtifactPreviewsRef = useRef<LiveArtifactPreviewState>({});
  const closeArtifactFromUser = useCallback(() => {
    primaryArtifactAutoOpenBlockedRef.current = true;
    if (artifactData?.livePreviewId) {
      blockedLivePreviewIdsRef.current.add(artifactData.livePreviewId);
    }
    closeArtifact();
  }, [artifactData?.livePreviewId, closeArtifact]);
  // Artifact feature flag — from session response (no extra /features fetch)
  const chatArtifactsEnabled = session.artifactsEnabled ?? false;
  const sourceQaHistory = useRef<unknown>(initialRunProgressByToolCall);
  useEffect(() => { sourceQaHistory.current = initialRunProgressByToolCall; }, [initialRunProgressByToolCall]);
  const normalizedInitialRunProgress = useMemo(
    () => normalizeRunProgressByToolCall(initialRunProgressByToolCall),
    [initialRunProgressByToolCall],
  );
  const [runProgressByToolCall, setRunProgressByToolCall] = useState<Record<string, RunProgressState>>(normalizedInitialRunProgress);
  const [lifecycleBusy, setLifecycleBusy] = useState(false);
  const [modelLocked, setModelLocked] = useState(modelSelectionLocked);
  const [changingModel, setChangingModel] = useState(false);

  useEffect(() => setModelLocked(modelSelectionLocked), [modelSelectionLocked]);
  const effectiveArtifactData = useMemo(() => {
    if (!artifactData?.livePreviewId) return artifactData;
    const preview = liveArtifactPreviews[artifactData.livePreviewId];
    if (!preview || preview.status === "finalized") return artifactData;
    return liveArtifactPanelData(preview);
  }, [artifactData, liveArtifactPreviews]);
  const artifactPanelState = useMemo<ArtifactPanelState>(() => ({
    isOpen: artifactOpen,
    panelKey: panelKeyForPanelData(effectiveArtifactData),
    artifactId: effectiveArtifactData?.artifactId,
    livePreviewId: effectiveArtifactData?.livePreviewId,
    sourceRunId: effectiveArtifactData?.storedArtifact?.runId,
  }), [artifactOpen, effectiveArtifactData]);
  const artifactPreviewByToolCallId = useMemo<Record<string, LiveArtifactPreview>>(() => {
    const byToolCall: Record<string, LiveArtifactPreview> = {};
    for (const preview of Object.values(liveArtifactPreviews)) {
      const previous = byToolCall[preview.toolCallId];
      if (!previous || preview.lastSeq >= previous.lastSeq) {
        byToolCall[preview.toolCallId] = preview;
      }
    }
    return byToolCall;
  }, [liveArtifactPreviews]);
  // run_ids that have been flagged as stuck by the heartbeat watchdog
  // (server_now - last_heartbeat_at > 45s while status is still running).
  // Frontend-only — we do NOT write this back to the DB.
  const [stuckRunIds, setStuckRunIds] = useState<Set<string>>(() => new Set());
  // Pending-cancel state machine. A boolean was insufficient: it could
  // (a) get cleared before cancel succeeded, and (b) leak across runs
  // (cancelling whichever run happened to be running when polling tried
  // again). Track an explicit kind:
  //   { kind: "none" }                    no Stop pending
  //   { kind: "any-running" }             Stop fired before any runId known
  //   { kind: "specific", runId: "..." }  Stop targets a specific run
  // Cleared on cancel success, on the targeted run reaching terminal state,
  // or on a fresh submit (so a leftover intent never bleeds into the next run).
  //
  // Maintained as both a ref (for stale-closure-free reads inside async
  // callbacks) AND a state (so changes can drive shouldPoll — without this
  // mirror, a Stop fired before any progress event arrived would never
  // start polling and the cancel could never be retried).
  type PendingCancel =
    | { kind: "none" }
    | { kind: "any-running" }
    | { kind: "specific"; runId: string };
  const pendingCancelRef = useRef<PendingCancel>({ kind: "none" });
  const [pendingCancelKind, setPendingCancelKind] = useState<PendingCancel["kind"]>("none");
  const updatePendingCancel = useCallback((next: PendingCancel) => {
    pendingCancelRef.current = next;
    setPendingCancelKind(next.kind);
  }, []);
  // A slow cancelChatRun(A) can resolve AFTER the user has submitted run B
  // and Stop'd it. The naive `.then(() => clear)` would wipe B's intent.
  // This helper only clears the intent when it still refers to the same
  // run the cancel call was issued against.
  const clearPendingCancelIfMatches = useCallback((runId: string) => {
    const cur = pendingCancelRef.current;
    if (cur.kind === "specific" && cur.runId === runId) {
      updatePendingCancel({ kind: "none" });
    }
  }, [updatePendingCancel]);
  const autoOpenedRef = useRef<Set<string>>(new Set());
  const autoOpenedSessionFilesRef = useRef<Set<string>>(new Set());
  const canManageDefaultSkill = session.session_type !== "pinned_skill" && !isKnowledgeQuery;

  // Expose imperative handle for external panels (RunHistoryDrawer)
  useImperativeHandle(ref, () => ({
    openArtifact,
    closeArtifact,
    closeFiles,
    scrollToToolCall: (toolCallId: string) => {
      const el = scrollRef.current?.querySelector(`[data-tool-call-id="${toolCallId}"]`);
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        // Brief highlight
        el.classList.add("ring-2", "ring-primary");
        setTimeout(() => el.classList.remove("ring-2", "ring-primary"), 2000);
      }
    },
  }), [openArtifact, closeArtifact, closeFiles]);

  // Track user-initiated stop to prevent polling from restoring pending tool calls
  const userStoppedRef = useRef(false);
  // Hydration gate: hold live auto-open until history replay has been scanned once.
  const hydratedRef = useRef(false);
  const historyReplayHandledRef = useRef(false);
  const initialMessageIdsRef = useRef<Set<string>>(new Set(initialMessages.map((m) => m.id)));
  const initialSubmissionRef = useRef<PendingFirstTurn | null>(initialSubmission);
  const initialSubmissionStartedRef = useRef<string | null>(null);
  const initialSubmissionAcceptedRef = useRef(false);
  const composerInputRef = useRef("");
  const composerSubmissionRef = useRef<{
    id: string;
    content: string;
    /** The composer text as typed; it can differ from content (capability picker prompt). */
    draft: string;
    requestedSkillId?: string;
    materialTask?: boolean;
    accepted: boolean;
    failed: boolean;
  } | null>(null);
  const composerRetryMessageRef = useRef<{ id: string; content: string } | null>(null);
  const sourceQaRetry = useRef<{turnId: string; body: SourceQaRetryRequest; pending: boolean; accepted: boolean} | null>(null);
  const sourceQaRetryRejected = useRef(false);

  useEffect(() => {
    setRunProgressByToolCall(normalizedInitialRunProgress);
  }, [normalizedInitialRunProgress]);

  const currentModel = session.model_name
    || models.find((m) => m.default)?.id
    || models[0]?.id
    || "";

  const pendingFirstTurnTransport = pendingInitialSubmission
    ? resolvePendingFirstTurnTransport({
      pending: pendingInitialSubmission,
      sessionId,
      fastEnabled: kbFastAnswerEnabled,
      documentInteractionMode,
      selectedDocumentIds: pendingInitialSubmission.selectedDocumentIds ?? [],
      selectedCollectionIds: pendingInitialSubmission.selectedCollectionIds ?? [],
    })
    : null;
  const [menuSkill, setMenuSkill] = useState<ComposerSkill | null>(null);
  const materials = useComposerMaterials(menuSkill, attachedFiles, referencedFiles, pendingRecord, () => setPendingRecord(null));
  const configuredRequestTransport: ChatRequestTransport = session.session_type === "knowledge_query"
    ? "fast_answer"
    : session.session_type === "chat"
      ? "messages"
      : pendingFirstTurnTransport
        ? pendingFirstTurnTransport.transport
        : !menuSkill && !documentMode && kbAnswerModeUsesDirectEndpoint(kbAnswerMode, kbFastAnswerEnabled)
          ? "fast_answer"
          : "messages";
  const requestTransport = effectiveChatRequestTransport(activeRequestTransport, configuredRequestTransport);
  const requestUsesDirectEndpoint = requestTransport === "fast_answer";

  const {
    messages,
    input,
    setInput,
    data,
    setMessages,
    handleInputChange,
    status,
    reload,
    append,
    stop,
    error,
  } = useChat({
    api: `${CHAT_API_BASE}/chat/sessions/${sessionId}/${requestUsesDirectEndpoint ? "fast-answer" : "messages"}`,
    headers: userHeaders(),
    initialMessages: initialMessages as unknown as Message[],
    experimental_prepareRequestBody: ({ messages: msgs, requestBody }) => {
      submittedFileIdsRef.current = new Set();
      const pendingFirstTurn = initialSubmissionRef.current;
      if (pendingFirstTurn && !initialSubmissionAcceptedRef.current) {
        if (session.session_type === "chat") {
          return {
            ...pendingFirstTurnRequestBody(pendingFirstTurn),
            ...(controlledEvidence ? { controlled_output_mode: controlledOutputMode } : {}),
          };
        }
        if (session.session_type === "pinned_skill") {
          const body = pendingFirstTurnRequestBody(pendingFirstTurn);
          const selectedDocumentIds = stableUniqueScopeIds(
            pendingFirstTurn.selectedDocumentIds ?? [],
          );
          if (selectedDocumentIds.length > 0) {
            (body as typeof body & { selected_document_ids?: string[] }).selected_document_ids = (
              selectedDocumentIds
            );
          }
          return {
            ...body,
            ...(controlledEvidence ? { controlled_output_mode: controlledOutputMode } : {}),
          };
        }
        if (session.session_type === "knowledge_query") {
          const pendingMode = answerModeForQuestion(
            pendingFirstTurn.answerMode === "evidence_first" ? "evidence_first" : "fast_answer",
            pendingFirstTurn.content,
          );
          return pendingFastAnswerRequestBody({
            pending: pendingFirstTurn,
            sessionId,
            answerMode: pendingMode === "evidence_first" ? "evidence_first" : "fast_answer",
            selectedDocumentIds: stableUniqueScopeIds(
              pendingFirstTurn.selectedDocumentIds ?? activeKbScope.selectedDocumentIds,
            ),
            selectedCollectionIds: stableUniqueScopeIds(
              pendingFirstTurn.selectedCollectionIds ?? activeKbScope.selectedCollectionIds,
            ),
          });
        }
        return resolvePendingFirstTurnTransport({
          pending: pendingFirstTurn,
          sessionId,
          fastEnabled: kbFastAnswerEnabled,
          documentInteractionMode,
          selectedDocumentIds: pendingFirstTurn.selectedDocumentIds ?? [],
          selectedCollectionIds: pendingFirstTurn.selectedCollectionIds ?? [],
        }).requestBody;
      }
      const retry = sourceQaRetry.current;
      const retryOptions = requestBody as Partial<SourceQaRetryRequest> | undefined;
      if (retry && retryOptions?.client_message_id === retry.body.client_message_id
        && retryOptions?.retry_source_message_id === retry.body.retry_source_message_id) {
        return retry.body;
      }
      const lastMsg = [...msgs].reverse().find((message) => message.role === "user");
      const requestAnswerMode = answerModeForQuestion(
        kbAnswerMode,
        String(lastMsg?.content || ""),
      );
      if (!documentMode && configuredRequestTransport === "fast_answer") {
        return {
          question: lastMsg?.content ?? "",
          client_message_id: lastMsg?.id,
          session_id: sessionId,
          selected_document_ids: activeKbScope.selectedDocumentIds,
          selected_collection_ids: activeKbScope.selectedCollectionIds,
          recent_context: fastAnswerRecentContext(msgs, lastMsg?.id),
          answer_mode: requestAnswerMode,
        };
      }
      const body: Record<string, unknown> = {
        ...(!documentMode && session.session_type === 'chat' ? { composer_skill_mode: 'prepare' } : {}),
        content: lastMsg?.content ?? "",
        ...(!documentMode && session.source_qa_enabled && session.session_type === "chat" ? { source_qa_mode: sourceQaMode } : {}),
        client_message_id: lastMsg?.id,
        ...(controlledEvidence ? { controlled_output_mode: controlledOutputMode } : {}),
      };
      // Attach uploaded file_ids (new uploads)
      const uploadedIds = attachedFiles
        .filter((f) => f.fileId && !f.error)
        .map((f) => f.fileId!);
      if (uploadedIds.length > 0) {
        body.file_ids = uploadedIds;
        submittedFileIdsRef.current = new Set(uploadedIds);
      }
      // Referenced library file_ids — dedup against uploads
      const uploadSet = new Set(uploadedIds);
      const refIds = referencedFiles
        .map((f) => f.file_id)
        .filter((id) => !uploadSet.has(id));
      if (refIds.length > 0) {
        body.referenced_file_ids = refIds;
      }
      // Attach pinned inputs for skill workbench
      if (pinnedInputs && Object.keys(pinnedInputs).length > 0) {
        body.pinned_inputs = pinnedInputs;
      }
      const selectionBody = requestBody && typeof requestBody === "object"
        ? requestBody as Record<string, unknown>
        : {};
      if (selectionBody.composer_intent === 'material_task') body.composer_intent = 'material_task';
      if (selectionBody.composer_record) body.composer_record = selectionBody.composer_record;
      if (typeof selectionBody.retry_source_message_id === "string") {
        body.retry_source_message_id = selectionBody.retry_source_message_id;
        body.client_message_id = selectionBody.client_message_id;
      }
      if (selectionBody.capability_selection_decision === "native"
        && typeof selectionBody.selection_source_turn_id === "string") {
        body.selection_source_turn_id = selectionBody.selection_source_turn_id;
        body.capability_selection_decision = "native";
      }
      if (selectionBody.composer_skill_mode === null && selectionBody.selection_source_turn_id) {
        // Existing answer/artifact conversions keep their own confirmed execution chain.
        delete body.composer_skill_mode;
      }
      const requestedSkillId = requestedSkillIdForCurrentRequest(requestBody);
      if (requestedSkillId) {
        body.requested_skill_id = requestedSkillId;
        if (typeof selectionBody.requested_skill_version_id === "string") {
          body.requested_skill_version_id = selectionBody.requested_skill_version_id;
        }
        if (typeof selectionBody.selection_source_turn_id === "string") {
          body.selection_source_turn_id = selectionBody.selection_source_turn_id;
        }
      }
      const requestedDocumentMode = documentAnswerModeForCurrentRequest(requestBody);
      if (requestedDocumentMode) {
        body.document_answer_mode = requestedDocumentMode;
      }
      const requestQaMode = composerSourceQaMode(body.source_qa_mode as 'source_qa' | 'enhanced' | undefined,
        Boolean(body.composer_intent === 'material_task' || requestedSkillId || body.selection_source_turn_id
          || body.retry_source_message_id || uploadedIds.length || session.default_skill_id || controlledEvidence));
      if (requestQaMode) body.source_qa_mode = requestQaMode;
      else delete body.source_qa_mode;
      if (body.source_qa_mode === "source_qa") {
        if (Array.isArray(selectionBody.selected_document_ids) && Array.isArray(selectionBody.selected_collection_ids)) {
          body.selected_document_ids = selectionBody.selected_document_ids;
          body.selected_collection_ids = selectionBody.selected_collection_ids;
          if (Array.isArray(selectionBody.referenced_file_ids) && selectionBody.referenced_file_ids.length) {
            body.referenced_file_ids = selectionBody.referenced_file_ids;
          }
          return body;
        }
        body.selected_document_ids = activeKbScope.selectedDocumentIds;
        body.selected_collection_ids = activeKbScope.selectedCollectionIds;
      } else if (requestQaMode === "enhanced" && Array.isArray(selectionBody.selected_document_ids)
        && Array.isArray(selectionBody.selected_collection_ids)) {
        body.selected_document_ids = selectionBody.selected_document_ids;
        body.selected_collection_ids = selectionBody.selected_collection_ids;
        if (Array.isArray(selectionBody.referenced_file_ids) && selectionBody.referenced_file_ids.length) {
          body.referenced_file_ids = selectionBody.referenced_file_ids;
        } else {
          delete body.referenced_file_ids;
        }
      }
      return body;
    },
    onFinish: (message, options) => {
      sourceQaRetry.current = null;
      if (options.finishReason === "error") {
        setStreamError(streamErrorBanner(message));
      }
      finishActiveRequest(options.finishReason === "error" ? "error" : "success");
    },
    onResponse: async (response) => {
      const retry = sourceQaRetry.current;
      if (!response.ok) {
        if (retry && [403, 404, 409, 422].includes(response.status)) {
          setRetryWithCurrentSources(current => new Set(current).add(retry.turnId));
          sourceQaRetry.current = null;
          sourceQaRetryRejected.current = true;
          if (!retry.accepted) setMessages(current => current.filter(message => message.id !== retry.body.client_message_id));
          toast.error("原请求无法按原资料重试，请回到该条回答重新提问。");
        }
        try {
          const payload = await response.clone().json();
          if (payload.detail?.composer_policy) onSessionUpdate({ ...session, composer_policy: payload.detail.composer_policy });
        } catch { /* Non-JSON transport failures keep the existing error path. */ }
      }
      if (response.ok) {
        if (retry) retry.accepted = true;
        composerRetryMessageRef.current = null;
        const submission = composerSubmissionRef.current;
        if (submission) {
          submission.accepted = true;
          setEnhancedRetry(null);
          setSourceQaPrefill(null);
          if (!submission.materialTask && composerInputRef.current === submission.draft) setInput("");
          setMenuSkill((selected) => selected?.skillId === submission.requestedSkillId ? null : selected);
        }
        const sent = submittedFileIdsRef.current;
        setAttachedFiles((files) => files.filter((file) => !file.fileId || !sent.has(file.fileId)));
        submittedFileIdsRef.current = new Set();
      }
      initialSubmissionRef.current = completeAcceptedFirstTurn(
        response,
        initialSubmissionRef.current,
        () => {
          removePendingFirstTurn(window.sessionStorage, sessionId);
          initialSubmissionAcceptedRef.current = true;
          setPendingInitialSubmission(null);
          onInitialSubmissionAccepted?.();
          dispatchChatSessionListInvalidated();
        },
      );
    },
    onError: (err) => {
      if (sourceQaRetryRejected.current) {
        sourceQaRetryRejected.current = false;
        setHandledSourceQaRetryError(err);
        finishActiveRequest("error");
        return;
      }
      if (composerSubmissionRef.current) composerSubmissionRef.current.failed = true;
      setStreamError(err.message || "网络错误，请重试");
      finishActiveRequest("error");
    },
  });
  composerInputRef.current = input;
  chatDataLengthRef.current = Array.isArray(data) ? data.length : 0;

  const abandonSourceQaRetry = useCallback(() => {
    const retry = sourceQaRetry.current;
    if (!retry || retry.pending) return;
    sourceQaRetry.current = null;
    if (!retry.accepted) setMessages(current => current.filter(message => message.id !== retry.body.client_message_id));
    setStreamError(null);
    setHandledSourceQaRetryError(error ?? null);
  }, [error, setMessages]);

  const startInitialSubmission = useCallback(() => {
    const pending = initialSubmissionRef.current;
    if (!policyAllowsSendRef.current || submitBlockedReason || !pending || initialSubmissionStartedRef.current === pending.submissionId) {
      return;
    }

    initialSubmissionStartedRef.current = pending.submissionId;
    setStreamError(null);
    shouldFollowScrollRef.current = true;
    beginActiveRequest(configuredRequestTransport, pending.answerMode,
      Boolean(pending.requestedSkillId || pending.files.length || pending.referencedFiles.length),
      !documentMode && session.session_type === "chat" && pendingFirstTurnRequestBody(pending).source_qa_mode === "source_qa");
    void append(
      {
        id: pending.submissionId,
        role: "user",
        content: pending.content,
      },
      {
        body: pending.requestedSkillId
          ? { requested_skill_id: pending.requestedSkillId }
          : undefined,
      },
    );
  }, [append, beginActiveRequest, configuredRequestTransport, policyAllowsSend, submitBlockedReason, documentMode, session.session_type]);

  useEffect(() => {
    startInitialSubmission();
  }, [startInitialSubmission]);

  const initialDraftAppliedRef = useRef(false);
  useEffect(() => {
    if (initialDraftAppliedRef.current || !initialDraft?.trim()) return;
    initialDraftAppliedRef.current = true;
    setInput(initialDraft);
  }, [initialDraft, setInput]);

  // Track chat status via ref to avoid stale closure in polling
  const statusRef = useRef(status);
  statusRef.current = status;
  const capabilitySelectionSubmittingRef = useRef(false);
  const [capabilitySelectionSubmitting, setCapabilitySelectionSubmitting] = useState(false);
  const modelGeneralSubmittingRef = useRef(false);
  const [modelGeneralSubmitting, setModelGeneralSubmitting] = useState(false);

  useEffect(() => {
    if (status !== "ready") return;
    modelGeneralSubmittingRef.current = false;
    setModelGeneralSubmitting(false);
  }, [status]);

  const selectCapability = useCallback((
    candidate: AgentActivitySelectionCandidate,
    visibleUserMessage: string,
  ) => {
    if (!policyAllowsSendRef.current || statusRef.current !== 'ready' || capabilitySelectionSubmittingRef.current) return;
    if (!documentMode && session.session_type === 'chat' &&
        (capabilitySelectionNeedsMaterials(candidate) || candidate.materialRequirements)) {
      capabilitySelectionSubmittingRef.current = true;
      setCapabilitySelectionSubmitting(true);
      void getSkillRunConfigV2(candidate.skillId, candidate.skillVersionId).then(config => {
        if (!policyAllowsSendRef.current) return;
        if (config.skill_id !== candidate.skillId || config.selected_version_id !== candidate.skillVersionId ||
            !config.selected_version_published || !config.can_run) throw Error('所选能力版本已失效或无运行权限，请从能力菜单重新选择');
        if (candidate.materialRequirements?.chat_prepare_supported === false) {
          const href = dedicatedCapabilityEntryHref(candidate);
          if (!href) throw Error('能力运行入口不可用，请从能力菜单重新选择');
          router.push(href);
        } else {
          // An explicit current draft wins; otherwise use only this recommendation's accepted user turn.
          const hasDraftRecord = pendingRecord || materials.pendingRecords.length || Object.values(materials.draft.recordsByField).some(rows => rows.length);
          if (!hasDraftRecord && candidate.selectionSourceTurnId) {
            const record = (messages as unknown as ReturnType<typeof toInitialMessages>)
              .find(message => message.role === 'user' && message.composerRecord?.source_turn_id === candidate.selectionSourceTurnId)?.composerRecord;
            if (record) setPendingRecord({ encounterId: record.encounter_id, versionId: record.version_id, label: record.label });
          }
          setMenuSkill({ skillId: candidate.skillId, versionId: candidate.skillVersionId, name: candidate.name,
            source: 'recommendation', selectionSourceTurnId: candidate.selectionSourceTurnId });
        }
      }).catch(reason => { setStreamError(reason instanceof Error ? reason.message : '无法读取所需材料，请重试'); })
        .finally(() => { capabilitySelectionSubmittingRef.current = false; setCapabilitySelectionSubmitting(false); });
      return true;
    }
    return dispatchCapabilitySelection(candidate, visibleUserMessage, {
      status: statusRef.current,
      lock: capabilitySelectionSubmittingRef,
      setSubmitting: setCapabilitySelectionSubmitting,
      clearInput: () => setInput(""),
      append: (message, options) => {
        beginActiveRequest(configuredRequestTransport, kbAnswerMode, true);
        return append(message, options);
      },
      confirmDedicated: (message) => window.confirm(message),
      createDedicatedTask: createFreshDedicatedSkillTask,
      persistFirstTurn: (createdSessionId, pending) => {
        writePendingFirstTurn(window.sessionStorage, createdSessionId, pending);
      },
      navigate: (href) => router.push(href),
      onError: () => {
        setStreamError("无法继续所选能力，请重试");
      },
    });
  }, [append, beginActiveRequest, configuredRequestTransport, kbAnswerMode, router, setInput, documentMode, session.session_type,
    messages, pendingRecord, materials]);

  const declineCapability = useCallback((selectionSourceTurnId: string) => {
    if (!policyAllowsSendRef.current) return;
    return dispatchCapabilityNativeSelection(selectionSourceTurnId, {
      status: statusRef.current,
      lock: capabilitySelectionSubmittingRef,
      setSubmitting: setCapabilitySelectionSubmitting,
      clearInput: () => setInput(""),
      append: (message, options) => {
        beginActiveRequest(configuredRequestTransport, kbAnswerMode, true);
        return append(message, options);
      },
      onError: () => setStreamError("无法继续直接处理，请重试"),
    });
  }, [append, beginActiveRequest, configuredRequestTransport, kbAnswerMode, setInput]);

  const requestModelGeneral = useCallback((question: string) => {
    const normalized = question.trim();
    if (
      !policyAllowsSendRef.current || !normalized
      || statusRef.current !== "ready"
      || modelGeneralSubmittingRef.current
    ) return;
    modelGeneralSubmittingRef.current = true;
    setModelGeneralSubmitting(true);
    const id = typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `model-general-${Date.now()}`;
    beginActiveRequest(configuredRequestTransport, kbAnswerMode);
    void append(
      { id, role: "user", content: normalized },
      { body: { document_answer_mode: "model_general" } },
    ).catch(() => {
      modelGeneralSubmittingRef.current = false;
      setModelGeneralSubmitting(false);
    });
  }, [append, beginActiveRequest, configuredRequestTransport, kbAnswerMode]);

  const requestQfoModelReference = useCallback(async (sourceMessageId: string) => {
    if (!policyAllowsSendRef.current || statusRef.current !== "ready" || modelGeneralSubmittingRef.current) return;
    modelGeneralSubmittingRef.current = true;
    setModelGeneralSubmitting(true);
    try {
      const result = await requestChatModelReference(sessionId, sourceMessageId);
      const full = await getChatSession(sessionId);
      if (statusRef.current === "ready") setMessages(toInitialMessages(full.messages) as unknown as Message[]);
      if (result.state === "failed") toast.error("模型参考回答生成失败，未自动重试。");
      if (result.state === "pending") toast.info("请求已登记或连接曾中断；不会重复生成，请刷新查看结果。");
    } catch {
      toast.error("无法取得模型参考回答。请刷新核对结果；不会自动重复生成。");
    } finally {
      modelGeneralSubmittingRef.current = false;
      setModelGeneralSubmitting(false);
    }
  }, [sessionId, setMessages]);

  useEffect(() => {
    liveArtifactPreviewsRef.current = liveArtifactPreviews;
  }, [liveArtifactPreviews]);

  useEffect(() => {
    if (historyReplayHandledRef.current) return;

    const initialMessageIds = initialMessageIdsRef.current;
    if (initialMessageIds.size === 0) {
      historyReplayHandledRef.current = true;
      hydratedRef.current = true;
      return;
    }
    if (!messages.length) return;

    const currentMessageIds = new Set(messages.map((message) => message.id));
    if (Array.from(initialMessageIds).some((id) => !currentMessageIds.has(id))) {
      return;
    }

    historyReplayHandledRef.current = true;
    hydratedRef.current = true;
  }, [messages]);

  // Check data parts for error and run-progress events from backend.
  useEffect(() => {
    if (!data) return;
    const freshFastProgress = freshKbAnswerProgress(data, kbFastProgressDataCursorRef.current);
    kbFastProgressDataCursorRef.current = freshFastProgress.cursor;
    if (activeRequestTransportRef.current === "fast_answer") {
      if (freshFastProgress.progress) setKbAnswerProgress(freshFastProgress.progress);
    }
    if (data.length === 0) return;
    const parts = (data as unknown[]).flatMap((item) => Array.isArray(item) ? item : [item]);
    let nextLivePreviewState = liveArtifactPreviewsRef.current;
    let livePreviewStateChanged = false;
    for (const part of parts) {
      if (!part || typeof part !== "object") continue;
      const errPart = (part as Record<string, unknown>)?.type === "error"
        ? part as Record<string, unknown>
        : null;
      if (errPart && typeof errPart === "object" && "message" in errPart) {
        const msg = String((errPart as { message: string }).message);
        setStreamError((prev) => (prev === msg ? prev : msg));
      }
      const progressPart = (part as Record<string, unknown>)?.type === "run_progress"
        ? part
        : null;
      if (progressPart && typeof progressPart === "object") {
        const toolCallId = String((progressPart as { toolCallId?: string }).toolCallId || "");
        const runId = String((progressPart as { runId?: string }).runId || "");
        const events = Array.isArray((progressPart as { events?: unknown[] }).events)
          ? ((progressPart as { events: unknown[] }).events as RunProgressEvent[])
          : [];
        const activity = (progressPart as { activity?: unknown }).activity;
        if (toolCallId && runId && (events.length > 0 || activity !== undefined)) {
          setRunProgressByToolCall((prev) => {
            return mergeRunProgressByToolCall(prev, toolCallId, {
              runId,
              events,
              activity,
            });
          });
        }
      }
      if (isArtifactPreviewEvent(part)) {
        const previous = nextLivePreviewState;
        nextLivePreviewState = reduceLiveArtifactPreviewEvent(nextLivePreviewState, part);
        if (nextLivePreviewState !== previous) {
          livePreviewStateChanged = true;
        }
      }
    }
    if (livePreviewStateChanged) {
      liveArtifactPreviewsRef.current = nextLivePreviewState;
      setLiveArtifactPreviews(nextLivePreviewState);
    }
  }, [data]);

  useEffect(() => {
    if (status === "ready" || status === "error") setKbAnswerProgress(null);
  }, [status]);

  useEffect(() => {
    if (!documentMode || !data || data.length === 0 || messages[messages.length - 1]?.role !== "assistant") return;
    const parts = (data as unknown[]).flatMap((item) => Array.isArray(item) ? item : [item]);
    const answerPart = [...parts].reverse().map(documentAnswerEnvelopeFromDataPart).find(Boolean);
    if (!answerPart) return;
    setLiveDocumentAnswers((previous) => {
      if (Object.values(previous).some((entry) => entry.messageId === answerPart.messageId)) return previous;
      const target = [...messages].reverse().find((message) => (
        message.role === "assistant"
        && !documentAnswerEnvelopeFromMessage(message)
        && !previous[message.id]
      ));
      if (!target) return previous;
      return {
        ...previous,
        [target.id]: answerPart,
      };
    });
  }, [data, documentMode, messages]);

  // Generic Chat KB sources: bind each `knowledge_grounding` data part to the
  // assistant message it belongs to. Separate from the document-grounded path
  // above — that protocol is untouched.
  useEffect(() => {
    if (!data || data.length === 0) return;
    const parts = (data as unknown[]).flatMap((item) => (Array.isArray(item) ? item : [item]));
    const next = bindLiveKnowledgeGrounding({
      state: liveKnowledgeGroundingRef.current,
      dataParts: parts,
      messages: messages as unknown as Array<{ id: string; role: string }>,
      boundMessageIds: boundKnowledgeGroundingIdsRef.current,
    });
    for (const messageId of next.consumedMessageIds) {
      boundKnowledgeGroundingIdsRef.current.add(messageId);
    }
    if (next.state !== liveKnowledgeGroundingRef.current) {
      liveKnowledgeGroundingRef.current = next.state;
      setLiveKnowledgeGrounding(next.state);
    }
  }, [data, messages]);

  // The live stream carries only a safe Fast terminal status. Bind it to the
  // assistant bubble once, using the persisted backend message id as the
  // consumed identity so a later turn can never inherit an older status part.
  useEffect(() => {
    if (!data || data.length === 0) return;
    const parts = (data as unknown[]).flatMap((item) => (Array.isArray(item) ? item : [item]));
    const pending = parts
      .map(kbFastAnswerFromDataPart)
      .filter((item): item is BoundKbFastAnswer => Boolean(
        item && !boundKbFastAnswerIdsRef.current.has(item.messageId),
      ));
    if (pending.length === 0) return;
    setLiveKbFastAnswers((previous) => {
      let next = previous;
      for (const answer of pending) {
        const target = [...messages].reverse().find((message) => (
          message.role === "assistant"
          && !kbFastAnswerFromMessage(message)
          && !next[message.id]
        ));
        if (!target) continue;
        if (next === previous) next = { ...previous };
        next[target.id] = answer;
        boundKbFastAnswerIdsRef.current.add(answer.messageId);
      }
      return next;
    });
  }, [data, messages]);

  const scrollToBottom = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    shouldFollowScrollRef.current = true;
  }, []);

  const handleMessageScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    shouldFollowScrollRef.current = isNearScrollBottom(el);
  }, []);

  // Auto-scroll only while the user is following the latest message. Polling a
  // running run_skill message refreshes `messages`; do not steal scroll when the
  // user has intentionally moved upward.
  useEffect(() => {
    if (!shouldFollowScrollRef.current) return;
    scrollToBottom();
  }, [messages, scrollToBottom]);

  const stopFollowingSearch = useCallback(() => { shouldFollowScrollRef.current = false; }, []);
  useChatSearchLocator(scrollRef, messages, stopFollowingSearch);

  const referencedFileIds = useMemo(
    () => new Set(referencedFiles.map((f) => f.file_id)),
    [referencedFiles]
  );
  const [dismissDefault, setDismissDefault] = useState(false);
  useEffect(() => {
    if (!dismissDefault && !menuSkill && session.default_skill_id && !documentMode && session.session_type === 'chat') {
      setMenuSkill({ skillId: session.default_skill_id, name: session.default_skill_name || '默认能力', source: 'menu' });
    }
  }, [session.default_skill_id, dismissDefault, menuSkill, documentMode, session.session_type, session.default_skill_name]);
  const skillLaunch = useChatSkillLaunch(getUserId(), sessionId, async () => {
    const full = await getChatSession(sessionId);
    setMessages(toInitialMessages(full.messages) as unknown as Message[]);
    setInput(''); setAttachedFiles([]); setReferencedFiles([]); setMenuSkill(null); setDismissDefault(true);
  });
  const skillReady = session.chat_skill_launch_supported === true && Boolean(materials.config && !isDedicatedSkillRunEntry(materials.config)
    && validateSkillMaterials(materials.config, materials.draft).ready);
  const canPrefillEnhanced = policyAllowsSend && !documentMode && session.session_type === "chat"
    && session.source_qa_enabled && !session.default_skill_id && !controlledEvidence
    && !submitBlockedReason && !lifecycleBusy && !menuSkill && !skillLaunch.busy && !skillLaunch.pending
    && !pendingRecord && !materials.pendingRecords.length && !materials.extraFiles.length
    && !attachedFiles.length && !modelGeneralSubmitting && !capabilitySelectionSubmitting
    && status !== "submitted" && status !== "streaming"
    && (!initialSubmissionRef.current || initialSubmissionAcceptedRef.current);
  const prefillEnhanced = useCallback((messageId: string, question: string, scope: SourceQaRetryScope) => {
    if (!canPrefillEnhanced || composerSubmissionRef.current || !question.trim()) return;
    const retryScope = {
      selectedDocumentIds: stableUniqueScopeIds(scope.doc_ids ?? []),
      selectedCollectionIds: stableUniqueScopeIds(scope.collection_ids ?? []),
      referencedFileIds: stableUniqueScopeIds(scope.file_ids ?? []),
    };
    if (!referencesMatchRetryScope(referencedFiles, retryScope)) {
      toast.error(RETRY_REFERENCE_MISMATCH);
      return;
    }
    setSourceQaMode("enhanced");
    setSourceQaPrefill(null);
    setEnhancedRetry({ messageId, scope: retryScope });
    setInput(question);
    requestAnimationFrame(() => scrollRef.current?.parentElement?.querySelector("textarea")?.focus());
  }, [canPrefillEnhanced, referencedFiles, setInput]);
  const canSubmit = !skillLaunch.busy && policyAllowsSend && !lifecycleBusy && (skillLaunch.pending ? true : menuSkill ? skillReady && !materials.pendingRecords.length : !menuSkill && policyAllowsSend && !lifecycleBusy && !modelGeneralSubmitting && !submitBlockedReason && !!(input.trim() || attachedFiles.some((f) => f.fileId) || referencedFiles.length > 0));
  const hasUploadingFiles = attachedFiles.some((f) => f.uploading);
  // Block send while any file is still being parsed by KB worker
  const hasParsingFiles = attachedFiles.some((f) => f.fileId && !f.parseReady && !f.error);
  const activeRunProgress = useMemo(
    () => pickLatestActiveRunProgress(runProgressByToolCall),
    [runProgressByToolCall],
  );
  // currentRunId: derived from runProgressByToolCall. Used by Stop to hit
  // the cancel endpoint. We pick the first non-terminal entry, since there
  // should only ever be one in-flight run_skill at a time in chat.
  const currentRunId = useMemo<string | null>(() => {
    const running = Object.values(runProgressByToolCall).find(
      (rp) => rp && rp.status === "running",
    );
    return running?.runId ?? null;
  }, [runProgressByToolCall]);
  // When a runId first arrives after a Stop-before-runId, promote intent
  // to "specific" and try cancel. Don't clear the flag until cancel
  // actually succeeds — a 404 here means the row hasn't been INSERTed
  // yet, polling will retry.
  useEffect(() => {
    const pending = pendingCancelRef.current;
    if (pending.kind === "any-running" && currentRunId) {
      const targetRunId = currentRunId;
      updatePendingCancel({ kind: "specific", runId: targetRunId });
      cancelChatRun(targetRunId)
        .then(() => clearPendingCancelIfMatches(targetRunId))
        .catch((err) => {
          console.warn("retry cancelChatRun failed (polling will retry)", err);
          // Intent stays as specific; polling-tick retry handles it.
        });
    }
  }, [currentRunId]);
  const hasPendingAgentToolCall = useMemo(() => {
    return messages.some((message) =>
      message.role === "assistant"
      && Array.isArray(message.parts)
      && message.parts.some((part) =>
        part.type === "tool-invocation"
        && "toolInvocation" in part
        && (part.toolInvocation?.toolName === "run_skill" || part.toolInvocation?.toolName === "default_agent")
        && part.toolInvocation?.state !== "result"
      )
    );
  }, [messages]);
  const lastAssistantIdx = useMemo(
    () => messages.reduce((acc, message, index) => (message.role === "assistant" ? index : acc), -1),
    [messages],
  );
  const currentSelection = useMemo(
    () => currentCapabilitySelection(messages, runProgressByToolCall),
    [messages, runProgressByToolCall],
  );
  const terminalHydratedRunIdsRef = useRef<Set<string>>(new Set());
  const terminalRunIdToHydrate = terminalRunIdNeedingHydration(
    runProgressByToolCall,
    terminalHydratedRunIdsRef.current,
  );

  // A capability-selection event is derived from the terminal tool receipt and
  // can become visible just after the stream reports the run as successful.
  // The normal poll stops at that terminal transition, so perform one bounded
  // authoritative re-hydration for each terminal run. Without this tail read,
  // the selection card can require a manual page refresh before it appears.
  useEffect(() => {
    if (
      !terminalRunIdToHydrate
      || !canApplyTerminalHistoryHydration(status, userStoppedRef.current)
    ) return;

    let cancelled = false;
    let retryTimer: number | null = null;
    const hydrate = async (attempt: number) => {
      try {
        const full = await getChatSession(sessionId);
        if (cancelled) return;
        sourceQaHistory.current = full.runProgressByToolCall;
        const progressMap = normalizeRunProgressByToolCall(full.runProgressByToolCall ?? {});
        setRunProgressByToolCall((current) => {
          let merged = current;
          for (const [toolCallId, progress] of Object.entries(progressMap)) {
            merged = mergeRunProgressByToolCall(merged, toolCallId, {
              runId: progress.runId,
              status: progress.status,
              events: progress.events,
              activity: progress.activity,
              last_heartbeat_at: progress.last_heartbeat_at,
            });
          }
          return merged;
        });
        if (!canApplyTerminalHistoryHydration(statusRef.current, userStoppedRef.current)) return;
        setMessages(toInitialMessages(full.messages) as unknown as Message[]);
        // Mark only after the authoritative snapshot was actually applied. A
        // terminal progress event can arrive while useChat is still streaming;
        // marking before this point permanently skipped the committed DTO.
        terminalHydratedRunIdsRef.current.add(terminalRunIdToHydrate);
      } catch {
        if (!cancelled && attempt < 2) {
          retryTimer = window.setTimeout(() => {
            void hydrate(attempt + 1);
          }, 500);
        }
      }
    };

    const timer = window.setTimeout(() => {
      void hydrate(0);
    }, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      if (retryTimer !== null) window.clearTimeout(retryTimer);
    };
  }, [sessionId, status, terminalRunIdToHydrate]);

  // Coarse boolean: should we poll? Avoids effect re-running on every
  // progress object change. pendingCancelKind keeps polling alive when a
  // Stop click landed before any run_progress signal arrived — otherwise
  // shouldPoll would be false and the polling-tick retry would never run.
  const shouldPoll = !!activeRunProgress
    || hasPendingAgentToolCall
    || pendingCancelKind !== "none";
  useEffect(() => {
    if (!shouldPoll) {
      return;
    }

    let cancelled = false;
    let inFlight = false;
    const poll = async () => {
      if (cancelled || inFlight) {
        return;
      }
      inFlight = true;
      try {
        const full = await getChatSession(sessionId);
        if (cancelled) {
          return;
        }
        sourceQaHistory.current = full.runProgressByToolCall;
        const progressMap = normalizeRunProgressByToolCall(full.runProgressByToolCall ?? {});
        setRunProgressByToolCall((current) => {
          let merged = current;
          for (const [toolCallId, progress] of Object.entries(progressMap)) {
            merged = mergeRunProgressByToolCall(merged, toolCallId, {
              runId: progress.runId,
              status: progress.status,
              events: progress.events,
              activity: progress.activity,
              last_heartbeat_at: progress.last_heartbeat_at,
            });
          }
          return merged;
        });

        // Pending-cancel retry on each poll tick.
        //
        // For a "specific" intent we retry only the originally-targeted runId
        // — never the run that happens to be running right now. That prevents
        // a stale intent from cancelling a later run the user did NOT Stop.
        // If the target run has already reached a terminal state (worker
        // finished before retry succeeded) the intent is satisfied and gets
        // cleared. If the target row isn't in the map yet (still pre-INSERT)
        // we leave the intent alone for the next tick.
        //
        // For an "any-running" intent (Stop happened before the runId was
        // known and the [currentRunId] effect hasn't promoted it yet — rare
        // race) we capture the first running runId as the target and retry.
        const pending = pendingCancelRef.current;
        if (pending.kind === "specific") {
          const target = Object.values(progressMap).find(
            (rp) => rp && rp.runId === pending.runId,
          );
          if (target) {
            if (target.status !== "running") {
              // Already terminal (success/failed/cancelled) — intent satisfied.
              // Use the matches-helper so a stale "any-running" or different
              // specific intent doesn't get wiped here.
              clearPendingCancelIfMatches(pending.runId);
            } else {
              const targetRunId = pending.runId;
              cancelChatRun(targetRunId)
                .then(() => clearPendingCancelIfMatches(targetRunId))
                .catch((err) => {
                  console.warn("polling-retry cancelChatRun failed", err);
                });
            }
          }
          // target absent → row not yet inserted; wait for next tick.
        } else if (pending.kind === "any-running") {
          const target = Object.values(progressMap).find(
            (rp) => rp && rp.runId && rp.status === "running",
          );
          if (target?.runId) {
            const targetRunId = target.runId;
            updatePendingCancel({ kind: "specific", runId: targetRunId });
            cancelChatRun(targetRunId)
              .then(() => clearPendingCancelIfMatches(targetRunId))
              .catch((err) => {
                console.warn("polling-retry cancelChatRun failed", err);
              });
          }
        }

        // Heartbeat watchdog: if a running run has not been beaten in >45s,
        // flag it locally. We rely on server_now so we don't trust the
        // client clock (timezone/skew). Absent server_now or
        // last_heartbeat_at is treated as "no signal available" — safest
        // default is to leave state as-is rather than fire a false alarm.
        const serverNowRaw = full.server_now;
        if (serverNowRaw) {
          const serverNowMs = Date.parse(serverNowRaw);
          if (!Number.isNaN(serverNowMs)) {
            const stuck = new Set<string>();
            for (const rp of Object.values(progressMap)) {
              if (!rp || rp.status !== "running" || !rp.last_heartbeat_at) {
                continue;
              }
              const beatMs = Date.parse(rp.last_heartbeat_at);
              if (Number.isNaN(beatMs)) continue;
              if (serverNowMs - beatMs > 45_000) {
                stuck.add(rp.runId);
              }
            }
            setStuckRunIds(stuck);
          }
        }
        // Only sync messages from DB when NOT actively streaming and NOT user-stopped.
        // Use statusRef to avoid stale closure values.
        const s = statusRef.current;
        if (s !== "submitted" && s !== "streaming" && !userStoppedRef.current) {
          setMessages(toInitialMessages(full.messages) as unknown as Message[]);
        }
      } catch {
        // Ignore polling errors and retry on next interval.
      } finally {
        inFlight = false;
      }
    };

    void poll();
    const timer = window.setInterval(() => {
      void poll();
    }, 3000);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shouldPoll, sessionId]);

  // ─── Handlers ──────────────────────────────────────────────────

  const wrappedHandleSubmit = useCallback(
    (e: React.FormEvent, retryMessageId?: string) => {
      e.preventDefault();
      if (!policyAllowsSendRef.current || lifecycleBusy || skillLaunch.busy || sourceQaRetry.current?.pending) return;
      if (menuSkill || skillLaunch.pending) {
        if (statusRef.current === 'submitted' || statusRef.current === 'streaming') return;
        if (!skillLaunch.pending && (!skillReady || materials.pendingRecords.length)) return;
        abandonSourceQaRetry();
        void skillLaunch.submit(async () => {
          if (!materials.config || !skillReady || materials.pendingRecords.length) throw Error('请先补齐并核对所需材料');
          return prepareSkillLaunch(materials.config, materials.draft);
        }, input, { title: materials.config?.skill_name || menuSkill?.name || '能力任务',
          selectionSourceTurnId: menuSkill?.selectionSourceTurnId }).catch(reason => {
          if (reason instanceof MaterialPreparationError) materials.setDraft(d => ({ ...(reason.materialDraft || d), refreshResults: reason.refreshResults }));
          toast.error(reason instanceof Error ? reason.message : '启动未确认，请重试原请求');
        });
        return;
      }
      const materialTask = Boolean(pendingRecord || materials.pendingRecords.length || materials.extraFiles.length);
      if (composerSubmissionRef.current || statusRef.current === "submitted" || statusRef.current === "streaming") {
        return;
      }
      if (initialSubmissionRef.current && !initialSubmissionAcceptedRef.current) {
        setStreamError("首条消息尚未被接收，请重试首条消息；当前输入和附件已保留。");
        return;
      }
      if (modelGeneralSubmittingRef.current) {
        e.preventDefault();
        return;
      }
      if (guardCapabilitySelectionSubmit(
        capabilitySelectionSubmittingRef.current,
        () => e.preventDefault(),
      )) {
        return;
      }
      if (submitBlockedReason) {
        e.preventDefault();
        toast.error(submitBlockedReason);
        return;
      }
      if (hasUploadingFiles || hasParsingFiles) {
        e.preventDefault();
        toast.error("附件仍在处理，请等待附件已可用后发送；输入已保留。");
        return;
      }
      if (
        kbAnswerMode !== "deep_agent"
        && attachedFiles.length > 0
      ) {
        e.preventDefault();
        toast.error("知识库快速查证只检索资料库文档；请先移除临时附件，或在普通 AI 助手中处理");
        return;
      }
      const requestAnswerMode = answerModeForQuestion(kbAnswerMode, input);
      const fastEligibility = evaluateFastReferencedFileEligibility(
        referencedFiles.map((file) => ({
          fileId: file.file_id,
          documentId: file.doc_id,
          displayName: file.original_name,
          isSearchable: file.is_searchable,
          storageStatus: file.storage_status,
        })),
      );
      if (requestAnswerMode !== "deep_agent" && !fastEligibility.eligible) {
        e.preventDefault();
        toast.error(
          fastReferencedFileBlockingMessage(fastEligibility)
          || "所选资料当前不可用于知识库问答。",
        );
        return;
      }
      if (sourceQaPrefill && (sourceQaMode !== "source_qa" || materialTask || attachedFiles.length || !canPrefillEnhanced)) {
        toast.error("请先核对这次要查的资料，再发送。");
        return;
      }
      const sourceQaScope = sourceQaPrefill?.scope;
      if (sourceQaPrefill && !sourceQaScope && !referencedFiles.length && !activeKbScope.selectedDocumentIds.length && !activeKbScope.selectedCollectionIds.length) {
        setRefPickerOpen(true);
        return;
      }
      if (sourceQaScope && !referencesMatchRetryScope(referencedFiles, sourceQaScope)) {
        toast.error(RETRY_REFERENCE_MISMATCH);
        return;
      }
      const retryScope = sourceQaScope ?? (canPrefillEnhanced && sourceQaMode === "enhanced" ? enhancedRetry?.scope : undefined);
      if (retryScope && !referencesMatchRetryScope(referencedFiles, retryScope)) {
        toast.error(RETRY_REFERENCE_MISMATCH);
        return;
      }
      setStreamError(null);
      userStoppedRef.current = false;
      primaryArtifactAutoOpenBlockedRef.current = false;
      blockedLivePreviewIdsRef.current.clear();
      autoOpenedLivePreviewIdsRef.current.clear();
      liveArtifactPreviewsRef.current = {};
      setLiveArtifactPreviews({});
      shouldFollowScrollRef.current = true;
      // Drop any leftover Stop intent — a new submit should NEVER inherit
      // a pending cancel from a prior run that we couldn't reach in time.
      updatePendingCancel({ kind: "none" });
      const selectedMenuSkillId: string | undefined = undefined;
      const ordinalCandidate = selectedMenuSkillId || retryScope ? null : capabilitySelectionCandidateForOrdinal(input, currentSelection);
      if (ordinalCandidate) {
        e.preventDefault();
        abandonSourceQaRetry();
        selectCapability(ordinalCandidate, input);
        return;
      }
      const hasAttachments = attachedFiles.some((f) => f.fileId && !f.error);
      const hasReferences = referencedFiles.length > 0;
      if (!input.trim() && !hasAttachments && !hasReferences) return;
      abandonSourceQaRetry();
      beginActiveRequest(configuredRequestTransport, requestAnswerMode,
        Boolean(selectedMenuSkillId || session.default_skill_id || hasAttachments || hasReferences),
        !documentMode && !controlledEvidence && session.session_type === "chat" && session.source_qa_enabled
          && !materialTask && !session.default_skill_id && !hasAttachments && sourceQaMode === "source_qa");
      // SDK handleSubmit clears input before HTTP acceptance and hides AbortError.
      // Own the draft until acceptance, including pre-request failures.
      const submission = {
        id: retryMessageId || (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
          ? crypto.randomUUID()
          : `composer-${Date.now()}-${Math.random().toString(16).slice(2)}`),
        content: input,
        draft: input,
        requestedSkillId: selectedMenuSkillId,
        materialTask,
        accepted: false,
        failed: false,
      };
      composerSubmissionRef.current = submission;
      composerRetryMessageRef.current = { id: submission.id, content: submission.draft };
      const record = pendingRecord || (materials.pendingRecords.length === 1 ? {
        encounterId: materials.pendingRecords[0].encounter_id, versionId: materials.pendingRecords[0].version_id,
        label: patientRecordDisplay(materials.pendingRecords[0].record).title,
      } : null);
      void append({ id: submission.id, role: "user", content: submission.content }, {
        ...(materialTask ? { body: { composer_intent: 'material_task', ...(record ? { composer_record: {
          encounter_id: record.encounterId, version_id: record.versionId, label: record.label,
        } } : {}) } } : retryScope ? { body: {
          selected_document_ids: retryScope.selectedDocumentIds,
          selected_collection_ids: retryScope.selectedCollectionIds,
          referenced_file_ids: retryScope.referencedFileIds,
        } } : {}),
      }).then(() => {
        if (!submission.accepted && !submission.failed && !userStoppedRef.current) {
          setStreamError("消息未发送，输入和附件已保留，请重试。");
          finishActiveRequest("error");
        }
      }).catch((err) => {
        setStreamError(err instanceof Error ? err.message : "消息未发送，输入和附件已保留，请重试。");
        finishActiveRequest("error");
      }).finally(() => {
        if (!submission.accepted) {
          setMessages((current) => current.filter((message) => message.id !== submission.id));
        }
        if (composerSubmissionRef.current === submission) composerSubmissionRef.current = null;
      });
    },
    [
      abandonSourceQaRetry,
      attachedFiles,
      append,
      beginActiveRequest,
      configuredRequestTransport,
      currentSelection,
      canPrefillEnhanced,
      enhancedRetry,
      sourceQaPrefill,
      activeKbScope,
      controlledEvidence,
      session.source_qa_enabled,
      sourceQaMode,
      finishActiveRequest,
      hasParsingFiles,
      hasUploadingFiles,
      input,
      menuSkill,
      lifecycleBusy, pendingRecord, materials.pendingRecords.length, materials.extraFiles.length, skillReady, skillLaunch, materials,
      kbAnswerMode,
      referencedFiles,
      selectCapability,
      session.default_skill_id,
      setMessages,
      submitBlockedReason,
    ]
  );

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (isChatSubmitKey(e)) {
        e.preventDefault();
        if (submitBlockedReason) {
          toast.error(submitBlockedReason);
          return;
        }
        if (hasUploadingFiles || hasParsingFiles) {
          toast.error("附件仍在处理，请等待附件已可用后发送；输入已保留。");
          return;
        }
        if (menuSkill || skillLaunch.pending || input.trim() || attachedFiles.some((f) => f.fileId) || referencedFiles.length > 0) {
          wrappedHandleSubmit(e as unknown as React.FormEvent);
        }
      }
    },
    [wrappedHandleSubmit, input, attachedFiles, referencedFiles, hasParsingFiles, hasUploadingFiles, submitBlockedReason, menuSkill, skillLaunch.pending]
  );

  const handleFileSelect = useCallback(
    async (e: React.ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(e.target.files || []);
      if (!files.length) return;
      if (menuSkill) { materials.addLocalFiles(files); e.target.value = ''; return; }

      // Tag this batch so concurrent uploads don't cross-contaminate
      const bid = nextBatchId();
      const newAttached: AttachedFile[] = files.map((f) => ({
        file: f,
        batchId: bid,
        uploading: true,
      }));
      setAttachedFiles((prev) => [...prev, ...newAttached]);

      // Upload all files, then only update entries from THIS batch
      try {
        const uploadResults = await uploadChatFiles(files);
        setAttachedFiles((prev) =>
          prev.map((af) => {
            if (af.batchId !== bid) return af;
            const idx = files.indexOf(af.file);
            const uploadResult = idx >= 0 ? uploadResults[idx] : undefined;
            if (uploadResult?.file_id) {
              return {
                ...af,
                fileId: uploadResult.file_id,
                uploading: false,
                parseReady: uploadResult.is_ready ?? false,
                parseProgress: uploadResult.progress,
                sourceKind: uploadResult.source_kind ?? undefined,
                parseQuality: uploadResult.parse_quality ?? undefined,
                readinessReason: uploadResult.readiness_reason ?? undefined,
              };
            }
            return { ...af, uploading: false, error: uploadResult?.error || "上传失败" };
          })
        );
      } catch {
        setAttachedFiles((prev) =>
          prev.map((af) =>
            af.batchId === bid
              ? { ...af, uploading: false, error: "上传失败" }
              : af
          )
        );
      }

      // Reset file input
      if (fileInputRef.current) fileInputRef.current.value = "";
    },
    [menuSkill, materials.addLocalFiles]
  );

  const removeFile = useCallback((index: number) => {
    setAttachedFiles((prev) => prev.filter((_, i) => i !== index));
  }, []);

  // Poll parse status for uploaded files until all are ready
  useEffect(() => {
    const pending = attachedFiles.filter((af) => af.fileId && !af.parseReady && !af.error);
    if (!pending.length) return;

    const interval = setInterval(async () => {
      for (const af of pending) {
        if (!af.fileId) continue;
        try {
          const status = await getChatFileParseStatus(af.fileId);
          const isTerminal =
            status.is_ready ||
            status.parse_status === "failed" ||
            status.parse_status === "fast_text_unavailable";
          setAttachedFiles((prev) =>
            prev.map((f) => {
              if (f.fileId !== af.fileId) return f;
              return {
                ...f,
                parseProgress: status.progress,
                parseReady: isTerminal,
                sourceKind: status.source_kind ?? f.sourceKind,
                parseQuality: status.parse_quality ?? f.parseQuality,
                readinessReason: status.readiness_reason ?? f.readinessReason,
              };
            })
          );
        } catch {
          // ignore polling errors
        }
      }
    }, 2000);
    return () => clearInterval(interval);
  }, [attachedFiles]);

  const handleAddReferences = useCallback((files: LibraryFile[]) => {
    setRefPickerOpen(false);
    const addedDocumentIds = files
      .map((file) => String(file.doc_id || "").trim())
      .filter(Boolean);
    setActiveKbScope((previous) => ({
      ...previous,
      selectedDocumentIds: stableUniqueScopeIds([
        ...previous.selectedDocumentIds,
        ...addedDocumentIds,
      ]),
    }));
    setReferencedFiles((prev) => {
      const seen = new Set(prev.map((file) => file.file_id));
      const next = [...prev];
      for (const file of files) {
        if (seen.has(file.file_id)) continue;
        seen.add(file.file_id);
        next.push({
          file_id: file.file_id,
          doc_id: file.doc_id,
          original_name: file.original_name,
          is_searchable: file.is_searchable,
          visibility_scope: file.visibility_scope,
          storage_status: file.storage_status,
        });
      }
      return next;
    });
  }, []);

  const handleBoundScopeSelection = useCallback((files: LibraryFile[]) => {
    const selection = pendingScopeSelection;
    if (!selection) return;
    const selectedDocumentIds = stableUniqueScopeIds(
      files.flatMap((file) => {
        const documentId = String(file.doc_id || "").trim();
        return documentId ? [documentId] : [];
      }),
    );
    const evaluation = evaluateDeepHandoffScope({
      selectedDocumentIds,
      selectedCollectionIds: [],
    });
    const maxDocuments = selection.kind === "deep_analysis"
      ? DEEP_HANDOFF_MAX_DOCUMENTS
      : 1;
    if (
      selectedDocumentIds.length === 0
      || selectedDocumentIds.length > maxDocuments
      || !evaluation.eligible
    ) {
      toast.error(`请选择1至${maxDocuments}份当前可检索的文档。`);
      return;
    }

    const nextScope = { selectedDocumentIds, selectedCollectionIds: [] };
    setActiveKbScope(nextScope);
    setReferencedFiles(files.map((file) => ({
      file_id: file.file_id,
      doc_id: file.doc_id,
      original_name: file.original_name,
      is_searchable: file.is_searchable,
      visibility_scope: file.visibility_scope,
      storage_status: file.storage_status,
    })));
    setRefPickerOpen(false);
    setPendingScopeSelection(null);

    if (selection.kind === "deep_analysis") {
      deepAnalysisSubmissionLockRef.current.current = false;
      deepAnalysisHandoffRef.current = null;
      setPendingDeepAnalysis({
        question: selection.question,
        ...nextScope,
      });
      return;
    }

    setKbAnswerMode("fast_answer");
    toast.info("已恢复该回答的范围并选择具体文档；请确认问题后主动发送。");
  }, [pendingScopeSelection]);

  const handleRemoveReference = useCallback((fileId: string) => {
    const removedDocumentId = String(
      referencedFiles.find((file) => file.file_id === fileId)?.doc_id || "",
    ).trim();
    setReferencedFiles((prev) => prev.filter((file) => file.file_id !== fileId));
    if (removedDocumentId) {
      setActiveKbScope((scope) => ({
        ...scope,
        selectedDocumentIds: scope.selectedDocumentIds.filter(
          (documentId) => documentId !== removedDocumentId,
        ),
      }));
    }
  }, [referencedFiles]);

  const clearActiveKbScope = useCallback(() => {
    setActiveKbScope({ selectedDocumentIds: [], selectedCollectionIds: [] });
    setReferencedFiles([]);
  }, []);

  const handleModelChange = useCallback(
    async (modelId: string) => {
      if (!canChooseModel || modelLocked || changingModel || modelId === currentModel) return;
      setChangingModel(true);
      try {
        const updated = await updateChatSession(sessionId, { model_name: modelId });
        onSessionUpdate(updated);
      } catch {
        toast.error("切换模型失败，仍使用当前模型，请重试");
      } finally {
        setChangingModel(false);
      }
    },
    [sessionId, currentModel, modelLocked, canChooseModel, changingModel, onSessionUpdate]
  );

  const handleClearContext = useCallback(async () => {
    try {
      setLifecycleBusy(true);
      const operation = await clearChatMessages(sessionId);
      if (operation) {
        for (let attempt = 0; attempt < 120; attempt += 1) {
          const current = await getChatLifecycleOperation(sessionId, operation.operation_id);
          if (current.state === "succeeded") break;
          if (current.state === "lifecycle_failed") {
            throw new Error(current.error_code || "清空上下文失败，请联系管理员");
          }
          await new Promise((resolve) => window.setTimeout(resolve, 500));
          if (attempt === 119) throw new Error("清空仍在进行，请稍后刷新");
        }
      }
      setMessages([]);
      if (session.runtime_kind === "pi_v1") setModelLocked(false);
      shouldFollowScrollRef.current = true;
      primaryArtifactAutoOpenBlockedRef.current = false;
      blockedLivePreviewIdsRef.current.clear();
      autoOpenedLivePreviewIdsRef.current.clear();
      liveArtifactPreviewsRef.current = {};
      setLiveArtifactPreviews({});
      boundKbFastAnswerIdsRef.current.clear();
      setLiveKbFastAnswers({});
      closeArtifact();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "清空上下文失败");
    } finally {
      setLifecycleBusy(false);
    }
  }, [sessionId, session.runtime_kind, setMessages, closeArtifact]);

  const handleSkillSelect = useCallback(
    (skillId: string) => {
      if (!policyAllowsSendRef.current || session.session_type === "pinned_skill") return;
      setMenuSkill(menuComposerSkill(skillId, skills));
    },
    [skills, session.session_type]
  );

  const submitSourceQaRetry = useCallback((retry: NonNullable<typeof sourceQaRetry.current>, replay = false) => {
    if (retry.pending) return;
    retry.pending = true;
    sourceQaRetryRejected.current = false;
    sourceQaRetry.current = retry;
    setStreamError(null);
    userStoppedRef.current = false;
    shouldFollowScrollRef.current = true;
    beginActiveRequest(configuredRequestTransport, undefined, false, true);
    const request = replay
      ? reload({body: retry.body})
      : append({id: retry.body.client_message_id, role: "user", content: retry.body.content}, {body: retry.body});
    void request.catch(() => {
      if (sourceQaRetry.current === retry) setStreamError("暂未确认是否收到重试，可继续原请求。");
      finishActiveRequest("error");
    }).finally(() => { retry.pending = false; });
  }, [append, beginActiveRequest, configuredRequestTransport, finishActiveRequest, reload]);

  const retrySourceQa = useCallback((result: SourceQaResult, message: Message) => {
    if (!canPrefillEnhanced || sourceQaRetry.current?.pending || composerSubmissionRef.current
      || statusRef.current === "submitted" || statusRef.current === "streaming") return;
    if (input.trim()) {
      toast.error("请先处理输入框里的草稿，再重试。");
      return;
    }
    const unsettled = sourceQaRetry.current;
    if (unsettled?.turnId === result.turn_id) {
      submitSourceQaRetry(unsettled, true);
      return;
    }
    const origin = sourceQaRetryOrigin(result, message, sourceQaHistory.current);
    if (origin && !retryWithCurrentSources.has(result.turn_id)
      && result.failure?.kind !== "reading_consistency" && result.failure?.kind !== "verification" && result.question) {
      abandonSourceQaRetry();
      submitSourceQaRetry({turnId: result.turn_id, body: {
        content: result.question, retry_source_message_id: origin, client_message_id: nextChatMessageId(),
      }, pending: false, accepted: false});
      return;
    }
    if (!result.question?.trim()) {
      toast.error("原问题没有记录，请在输入框重新提问。");
      return;
    }
    const scope = result.scope;
    // The host sends an explicit empty object for the default authorized scope.
    // An absent or malformed historical scope still requires a new selection.
    const knownScope = scope && typeof scope === "object" && !Array.isArray(scope)
      && Object.entries(scope).every(([key, ids]) => ["doc_ids", "collection_ids", "file_ids"].includes(key)
        && Array.isArray(ids) && ids.every(id => typeof id === "string"));
    if (!knownScope && (referencedFiles.length || activeKbScope.selectedDocumentIds.length || activeKbScope.selectedCollectionIds.length)) {
      toast.error("原资料范围没有记录。请先处理当前引用，再选择这次要查的资料。");
      return;
    }
    abandonSourceQaRetry();
    setEnhancedRetry(null);
    setSourceQaMode("source_qa");
    setSourceQaPrefill({messageId: message.id, scope: knownScope ? {
      selectedDocumentIds: stableUniqueScopeIds(scope.doc_ids ?? []),
      selectedCollectionIds: stableUniqueScopeIds(scope.collection_ids ?? []),
      referencedFileIds: stableUniqueScopeIds(scope.file_ids ?? []),
    } : null});
    setInput(result.question);
    requestAnimationFrame(() => scrollRef.current?.parentElement?.querySelector("textarea")?.focus());
  }, [abandonSourceQaRetry, activeKbScope, canPrefillEnhanced, input, referencedFiles.length, retryWithCurrentSources, setInput, submitSourceQaRetry]);

  const handleRetry = useCallback(() => {
    if (!policyAllowsSendRef.current) return;
    if (sourceQaRetry.current) {
      submitSourceQaRetry(sourceQaRetry.current, true);
      return;
    }
    setStreamError(null);
    if (initialSubmissionRef.current && !initialSubmissionStartedRef.current) {
      startInitialSubmission();
      return;
    }
    const pending = initialSubmissionRef.current;
    if (pending && !initialSubmissionAcceptedRef.current) {
      beginActiveRequest(configuredRequestTransport, pending.answerMode,
        Boolean(pending.requestedSkillId || pending.files.length || pending.referencedFiles.length),
        !documentMode && session.session_type === "chat" && pendingFirstTurnRequestBody(pending).source_qa_mode === "source_qa");
      void reload({
        body: pending.requestedSkillId
          ? { requested_skill_id: pending.requestedSkillId }
          : undefined,
      });
      return;
    }
    const previous = composerRetryMessageRef.current;
    if (previous) {
      wrappedHandleSubmit(
        { preventDefault() {} } as React.FormEvent,
        previous.content === input ? previous.id : undefined,
      );
      return;
    }
    beginActiveRequest(configuredRequestTransport, kbAnswerMode);
    const lastUser = [...messages].reverse().find((message) => message.role === "user");
    void reload(lastUser && session.runtime_kind === "pi_v1" ? {
      body: { retry_source_message_id: lastUser.id, client_message_id: crypto.randomUUID() },
    } : undefined);
  }, [beginActiveRequest, configuredRequestTransport, input, kbAnswerMode, messages, session.runtime_kind, session.session_type, documentMode, reload, startInitialSubmission, submitSourceQaRetry, wrappedHandleSubmit]);

  useEffect(() => {
    if (!policyAllowsSendRef.current || !queuedFastRegeneration || kbAnswerMode !== "fast_answer" || status !== "ready") {
      return;
    }
    const question = queuedFastRegeneration;
    setQueuedFastRegeneration(null);
    setStreamError(null);
    shouldFollowScrollRef.current = true;
    beginActiveRequest(configuredRequestTransport, "fast_answer");
    void append({
      id: nextChatMessageId(),
      role: "user",
      content: question,
    });
  }, [append, beginActiveRequest, configuredRequestTransport, kbAnswerMode, queuedFastRegeneration, status]);

  const openBoundScopeSelection = useCallback(async (
    kind: PendingScopeSelection["kind"],
    question: string,
    answerScope: KbRequestScope,
  ) => {
    const cleanScope = {
      selectedDocumentIds: stableUniqueScopeIds(answerScope.selectedDocumentIds),
      selectedCollectionIds: stableUniqueScopeIds(answerScope.selectedCollectionIds),
    };
    const resolved = await resolveDocumentScopeFiles(cleanScope.selectedDocumentIds);
    const availableDocumentIds = resolved.files.flatMap((file) => {
      const documentId = String(file.doc_id || "").trim();
      return documentId ? [documentId] : [];
    });
    const evaluation = evaluateDeepHandoffScope(cleanScope, availableDocumentIds);
    if (kind === "deep_analysis" && evaluation.overLimitCount > 0) {
      toast.error(
        `AI 助手任务当前最多使用${DEEP_HANDOFF_MAX_DOCUMENTS}份文档。本问题的知识库范围包含${evaluation.selectedDocumentIds.length}份文档，请先选择最多${DEEP_HANDOFF_MAX_DOCUMENTS}份。`,
      );
    }
    if (evaluation.unavailableIds.length > 0) {
      toast.error("部分原始文档当前不可用，请重新选择分析范围。");
    }
    setPendingScopeSelection({
      kind,
      question,
      originalScope: cleanScope,
      initialFiles: resolved.files,
      unavailableIds: evaluation.unavailableIds,
    });
    setRefPickerOpen(true);
  }, []);

  const handleKbAnswerAction = useCallback((
    action: KbAnswerAction,
    question: string,
    answer: KbFastAnswerMeta,
  ) => {
    const cleanQuestion = question.trim();
    if (!cleanQuestion) return;
    const answerScope = requestScopeForFastAnswer(answer);
    const restoreAnswerScope = () => {
      const selected = new Set(answerScope.selectedDocumentIds);
      setActiveKbScope(answerScope);
      setReferencedFiles((files) => files.filter((file) => (
        selected.has(String(file.doc_id || "").trim())
      )));
    };
    if (action === "deep_analysis") {
      deepAnalysisSubmissionLockRef.current.current = false;
      deepAnalysisHandoffRef.current = null;
      const evaluation = evaluateDeepHandoffScope(answerScope);
      if (evaluation.requiresSelection) {
        void openBoundScopeSelection("deep_analysis", cleanQuestion, answerScope);
        return;
      }
      if (answerScope.selectedDocumentIds.length > 0) {
        void resolveDocumentScopeFiles(answerScope.selectedDocumentIds).then((resolved) => {
          const resolvedDocumentIds = resolved.files.flatMap((file) => {
            const documentId = String(file.doc_id || "").trim();
            return documentId ? [documentId] : [];
          });
          const resolvedEvaluation = evaluateDeepHandoffScope(answerScope, resolvedDocumentIds);
          if (resolvedEvaluation.requiresSelection) {
            void openBoundScopeSelection("deep_analysis", cleanQuestion, answerScope);
            return;
          }
          setPendingDeepAnalysis({ question: cleanQuestion, ...answerScope });
        }).catch(() => {
          toast.error("部分原始文档当前不可用，请重新选择分析范围。");
        });
        return;
      }
      setPendingDeepAnalysis({ question: cleanQuestion, ...answerScope });
      return;
    }
    if (action === "view_sources") {
      restoreAnswerScope();
      setKbAnswerMode("evidence_first");
      setInput(cleanQuestion);
      toast.info("已准备按原文重新查询，确认问题后发送即可。");
      return;
    }
    if (action === "regenerate") {
      restoreAnswerScope();
      setKbAnswerMode("fast_answer");
      setQueuedFastRegeneration(cleanQuestion);
      return;
    }
    if (action === "narrow_question") {
      restoreAnswerScope();
      setKbAnswerMode("fast_answer");
      setInput(cleanQuestion);
      toast.info("请缩小到一个明确事实或一个文档范围后再发送。");
      return;
    }
    restoreAnswerScope();
    void openBoundScopeSelection("source_conflict", cleanQuestion, answerScope);
    toast.info("请选择一份具体文档后重新提问。");
  }, [openBoundScopeSelection, setInput]);

  const confirmDeepAnalysis = useCallback(async () => {
    const question = pendingDeepAnalysis?.question.trim();
    if (!question) return;
    if (deepAnalysisPreparationRef.current) return;
    if (
      deepAnalysisSubmissionLockRef.current.current
      && !deepAnalysisHandoffRef.current
    ) {
      return;
    }
    deepAnalysisPreparationRef.current = true;
    setDeepAnalysisLaunching(true);
    try {
      const existingHandoff = deepAnalysisHandoffRef.current;
      const selectedDocumentIds = stableUniqueScopeIds(
        pendingDeepAnalysis?.selectedDocumentIds ?? [],
      );
      const selectedCollectionIds = stableUniqueScopeIds(
        pendingDeepAnalysis?.selectedCollectionIds ?? [],
      );
      const initialEvaluation = evaluateDeepHandoffScope({
        selectedDocumentIds,
        selectedCollectionIds,
      });
      if (initialEvaluation.requiresSelection) {
        throw new Error("deep_analysis_scope_selection_required");
      }
      const resolvedScope = existingHandoff
        ? { files: [], unavailableIds: [] }
        : await resolveDocumentScopeFiles(selectedDocumentIds);
      if (!existingHandoff) {
        const availableDocumentIds = resolvedScope.files.flatMap((file) => {
          const documentId = String(file.doc_id || "").trim();
          return documentId ? [documentId] : [];
        });
        const resolvedEvaluation = evaluateDeepHandoffScope(
          { selectedDocumentIds, selectedCollectionIds },
          availableDocumentIds,
        );
        if (resolvedEvaluation.requiresSelection) {
          throw new Error("deep_analysis_document_scope_unavailable");
        }
      }
      const pending: PendingFirstTurn = existingHandoff?.pending ?? {
        contractVersion: PENDING_FIRST_TURN_CONTRACT_VERSION,
        submissionId: nextChatMessageId(),
        content: question,
        answerMode: "deep_agent",
        selectedDocumentIds,
        selectedCollectionIds,
        files: [],
        referencedFiles: resolvedScope.files.map((file) => ({
          fileId: file.file_id,
          displayName: file.original_name,
          ...(file.doc_id ? { documentId: file.doc_id } : {}),
        })),
      };
      const handoff = await beginFirstTurnHandoff({
        lock: deepAnalysisSubmissionLockRef.current,
        existingHandoff,
        pending,
        title: `基于来源创建任务：${question.replace(/\s+/g, " ").slice(0, 24)}`,
        modelName: canChooseModel ? currentModel || undefined : undefined,
        createSession: createChatSession,
      });
      if (!handoff) return;
      deepAnalysisHandoffRef.current = handoff;
      persistFirstTurnAndNavigate({
        handoff,
        storage: window.sessionStorage,
        navigate: (href) => router.push(href),
      });
      dispatchChatSessionListInvalidated();
      setPendingDeepAnalysis(null);
    } catch (error) {
      const code = error instanceof Error ? error.message : "";
      if (code === "deep_analysis_document_scope_unavailable") {
        toast.error("部分原始文档当前不可用，请重新选择分析范围。");
      } else if (code === "deep_analysis_scope_selection_required") {
        toast.error(`AI 助手任务当前最多使用${DEEP_HANDOFF_MAX_DOCUMENTS}份文档，请先重新选择范围。`);
      } else {
        toast.error(chatRuntimeErrorMessage(error, "无法创建 AI 助手任务"));
      }
    } finally {
      deepAnalysisPreparationRef.current = false;
      setDeepAnalysisLaunching(false);
    }
  }, [canChooseModel, currentModel, pendingDeepAnalysis, router]);

  return (
    <TooltipProvider delayDuration={300}>
      {patientPicker && policyAllowsSend ? <PatientRecordPicker open mode="select_material" onClose={() => setPatientPicker(false)} onSelect={record => { setPendingRecord(record); if (!input.trim()) setInput('请推荐能处理所选病历的能力'); }} /> : null}
      <div className="flex h-full bg-background">
        <div
          className={`flex h-full min-w-0 flex-col transition-all duration-200 ${
            artifactOpen && isLargeScreen ? "w-[46%]" : "w-full"
          }`}
        >
          <div className="border-b border-faint bg-surface px-4 py-2.5 md:px-6">
            <div className="mx-auto flex max-w-3xl items-center justify-between gap-3">
              <h1 className="min-w-0 flex-1 truncate text-sm font-semibold text-foreground md:text-base">
                {session.title || "新对话"}
              </h1>

              <div className="flex shrink-0 items-center gap-1.5">
                {!documentMode && !isKnowledgeQuery && chatArtifactsEnabled ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-8 rounded-full px-2.5 text-xs text-muted-foreground"
                    onClick={openFiles}
                  >
                    <FolderOpen className="mr-1.5 size-4" aria-hidden="true" />
                    会话文件
                  </Button>
                ) : null}
                <ChatSessionMenu session={session} skills={skills} canManageDefaultSkill={canManageDefaultSkill && !documentMode}
                  onSessionUpdate={onSessionUpdate} onRunHistoryOpen={onRunHistoryOpen} onClearContext={handleClearContext}
                  disabled={lifecycleBusy || status === 'submitted' || status === 'streaming'} hasMessages={messages.length > 0} />
              </div>
            </div>
            {!documentMode && isKnowledgeQuery ? (
              <div
                className="mx-auto mt-2 flex max-w-3xl flex-wrap items-center gap-1.5"
                data-testid="kb-answer-mode-selector"
                data-fast-answer-enabled="true"
                data-primary-entry-count="1"
              >
                <div className="flex items-center gap-x-3 text-xs text-muted-foreground"
                  data-testid={kbAnswerMode === "evidence_first" ? "kb-evidence-first-notice" : "kb-fast-beta-scope"}>
                  <span data-testid={activeKbScope.selectedDocumentIds.length ? "kb-active-document-scope" : undefined}>
                    {kbAnswerMode === "evidence_first" ? "只查原文" : "查询范围"} · {[
                      activeKbScope.selectedDocumentIds.length ? `${activeKbScope.selectedDocumentIds.length} 份资料` : "",
                      activeKbScope.selectedCollectionIds.length ? `${activeKbScope.selectedCollectionIds.length} 个资料集` : "",
                    ].filter(Boolean).join("、") || "全部资料"}
                  </span>
                  {(activeKbScope.selectedDocumentIds.length > 0 || activeKbScope.selectedCollectionIds.length > 0) && <Button type="button" variant="link" size="sm"
                    className="h-auto p-0 text-xs" disabled={status === "submitted" || status === "streaming"} onClick={clearActiveKbScope}>清除范围</Button>}
                  <Button type="button" variant="link" size="sm" className="h-auto p-0 text-xs"
                    disabled={status === "submitted" || status === "streaming"}
                    onClick={() => setKbAnswerMode(kbAnswerMode === "evidence_first" ? "fast_answer" : "evidence_first")}>
                    {kbAnswerMode === "evidence_first" ? "返回快速回答" : "只查原文"}
                  </Button>
                </div>
              </div>
            ) : null}
          </div>
          <div ref={scrollRef} onScroll={handleMessageScroll} className="flex-1 overflow-auto px-4 py-6 md:px-6">
            <div className={cn(
              "mx-auto",
              session.runtime_kind === "pi_v1" ? "max-w-[80rem]" : "max-w-3xl",
            )}>
              {messages.length === 0 ? (
                <ChatWelcome session={session} />
              ) : (
                <div className="space-y-6">
                  {messages.map((message, idx) => {
                    const formalCard = (message as unknown as import('@/lib/api').ApiChatMessage).skillRunCard;
                    if (formalCard) return <ChatSkillRunCard key={message.id} sessionId={sessionId} initialCard={formalCard} />;
                    const isStreaming = status === "streaming" && message.role === "assistant" && idx === messages.length - 1;
                    // Only pass progress for messages that have tool invocations, to avoid re-rendering all messages on progress update
                    const msgToolCallIds = message.parts
                      ?.filter((p: any) => p.type === "tool-invocation" && p.toolInvocation?.toolCallId)
                      .map((p: any) => String(p.toolInvocation.toolCallId)) ?? [];
                    const msgProgress = msgToolCallIds.length > 0
                      ? Object.fromEntries(msgToolCallIds.filter((id: string) => runProgressByToolCall[id]).map((id: string) => [id, runProgressByToolCall[id]]))
                      : undefined;
                    const msgArtifactPreviews = msgToolCallIds.length > 0
                      ? Object.fromEntries(msgToolCallIds.filter((id: string) => artifactPreviewByToolCallId[id]).map((id: string) => [id, artifactPreviewByToolCallId[id]]))
                      : undefined;
                    const persistedDocumentAnswer = documentAnswerEnvelopeFromMessage(message);
                    const documentAnswerEnvelope = persistedDocumentAnswer || liveDocumentAnswers[message.id] || null;
                    const composableEvidenceActionsEnvelope = composableEvidenceActionsEnvelopeFromMessage(message);
                    // Persisted history wins over the live data part: after a
                    // refresh both describe the same row, and the DB copy is the
                    // audited one. Either way the bound value carries the backend
                    // row id that owns the payload; only the payload renders today.
                    const boundKnowledgeGrounding = boundKnowledgeGroundingFromMessage(message)
                      || liveKnowledgeGrounding[message.id]
                      || null;
                    const knowledgeGrounding = boundKnowledgeGrounding?.grounding ?? null;
                    const knowledgeSourceOwner = boundKnowledgeGrounding
                      ? chatKnowledgeSourceOwner(sessionId, boundKnowledgeGrounding.messageId)
                      : null;
                    const assistantQuestion = questionForAssistantAtIndex(messages, idx);
                    const referenceAction = (message as unknown as import("@/lib/api").ApiChatMessage).modelReferenceAction;
                    const kbFastAnswer = kbFastAnswerFromMessage(message)
                      || liveKbFastAnswers[message.id]
                      || null;
                    return (
                      <div key={message.id} id={`message-${message.id}`}>
                      <MessageBubble
                        key={message.id}
                        message={message}
                        chatStatus={status}
                        onOpenArtifact={openArtifact}
                        onOpenSessionFiles={openFiles}
                        autoOpenedRef={autoOpenedRef}
                        autoOpenedSessionFilesRef={autoOpenedSessionFilesRef}
                        hydratedRef={hydratedRef}
                        primaryArtifactAutoOpenBlockedRef={primaryArtifactAutoOpenBlockedRef}
                        blockedLivePreviewIdsRef={blockedLivePreviewIdsRef}
                        autoOpenedLivePreviewIdsRef={autoOpenedLivePreviewIdsRef}
                        artifactPanelOpen={artifactOpen}
                        artifactPanelState={artifactPanelState}
                        artifactPreviewByToolCallId={msgArtifactPreviews}
                        isStreaming={isStreaming}
                        suppressStreamingBadge={requestUsesDirectEndpoint}
                        chatArtifactsEnabled={chatArtifactsEnabled}
                        isLatestAssistantMessage={idx === lastAssistantIdx}
                        activeTaskRoute={idx === lastAssistantIdx && isStreaming && activeRequestTaskRoute}
                        isInitialHistoryMessage={initialMessageIdsRef.current.has(message.id)}
                        runProgressByToolCall={msgProgress}
                        documentMode={documentMode}
                        documentFeedbackEnabled={
                          documentInteractionMode === "single_document_validation"
                          || controlledEvidence
                        }
                        documentAnswerEnvelope={documentAnswerEnvelope}
                        composableEvidenceActionsEnvelope={composableEvidenceActionsEnvelope}
                        knowledgeGrounding={knowledgeGrounding}
                        documentFeedbackHrefBase={documentFeedbackHrefBase}
                        sessionId={sessionId}
                        onPrefillEnhanced={canPrefillEnhanced ? prefillEnhanced : undefined}
                        onRetrySourceQa={canPrefillEnhanced ? retrySourceQa : undefined}
                        sourceQaRetryPrefilled={sourceQaPrefill?.messageId === message.id ? sourceQaPrefill.scope ? "scope" : "question" : undefined}
                        retryWithCurrentSources={retryWithCurrentSources}
                        enhancedRetryPrefilled={enhancedRetry?.messageId === message.id && sourceQaMode === "enhanced" && Boolean(input.trim())}
                        onSelectCapability={selectCapability}
                        onDeclineCapability={declineCapability}
                        capabilitySelectionSubmitting={capabilitySelectionSubmitting}
                        modelGeneralQuestion={assistantQuestion}
                        onRequestModelGeneral={requestModelGeneral}
                        modelGeneralSubmitting={modelGeneralSubmitting || status === "submitted" || status === "streaming"}
                        knowledgeSourceOwner={knowledgeSourceOwner}
                        kbFastAnswer={kbFastAnswer}
                        kbFastAnswerQuestion={assistantQuestion}
                        onKbAnswerAction={
                          session.session_type === "knowledge_query" || session.session_type == null
                            ? handleKbAnswerAction
                            : undefined
                        }
                        kbAnswerActionDisabled={status === "submitted" || status === "streaming" || deepAnalysisLaunching}
                      />
                      {referenceAction ? (
                        <div className="ml-11 mt-2 space-y-1" data-testid="qfo-model-reference-action">
                          {documentMode && assistantQuestion?.trim() ? (
                            <Button variant="outline" size="sm" disabled={status !== "ready"}
                              data-testid="search-other-documents"
                              onClick={() => {
                                try {
                                  router.push(saveEvidenceSearchDraft(window.sessionStorage, crypto.randomUUID(), assistantQuestion));
                                } catch {
                                  toast.error("未能带入问题，请复制原问题后打开普通 Chat。");
                                }
                              }}>
                              到普通 Chat 检索其他资料
                            </Button>
                          ) : null}
                          <Button variant="outline" size="sm" disabled={modelGeneralSubmitting || status !== "ready"}
                            onClick={() => void requestQfoModelReference(referenceAction.sourceMessageId)}>
                            {modelGeneralSubmitting ? "正在生成模型参考…" : "查看模型参考回答"}
                          </Button>
                          <p className="text-xs text-muted-foreground">将单独回答原问题，未经知识库文献验证，不替代上方资料结论。</p>
                        </div>
                      ) : null}
                      </div>
                    );
                  })}
                </div>
              )}

              <PendingChatTurnStatus
                runtimeKind={session.runtime_kind}
                status={status}
                lastMessage={messages[messages.length - 1]}
                pendingUserMessage={[...messages].reverse().find((message) => message.role === "user")}
                assistantHasDefaultAgentTool={Boolean(
                  messages[messages.length - 1]?.role === "assistant"
                  && messages[messages.length - 1]?.parts?.some((part: any) => (
                    part.type === "tool-invocation"
                    && part.toolInvocation?.toolName === "default_agent"
                  )),
                )}
                requestUsesDirectEndpoint={requestUsesDirectEndpoint}
                requestIsTask={activeRequestTaskRoute}
                requestIsSourceQa={activeRequestSourceQa}
                kbFastProgress={kbFastProgress}
                runProgressByToolCall={runProgressByToolCall}
              />

              {(streamError || (error && error !== handledSourceQaRetryError)) && (
                <div role="alert" className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-md border border-danger-border bg-danger-bg px-4 py-3 text-sm text-danger-fg">
                  <ChatFailureMessage status="failed" error={streamError || error?.message || "发生错误"} />
                  <Button
                    variant="outline"
                    size="sm"
                    className="border-danger-border bg-surface text-danger-fg hover:bg-surface-raised"
                    disabled={!policyAllowsSend}
                    onClick={handleRetry}
                  >
                    重试
                  </Button>
                </div>
              )}

              {stuckRunIds.size > 0 && (
                <div className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning-border bg-warning-bg px-4 py-3 text-sm text-warning-fg">
                  <span>后端无响应，能力执行可能已中断（超过 45 秒未更新）。请刷新页面或新建对话。</span>
                  <Button
                    variant="outline"
                    size="sm"
                    className="border-warning-border bg-surface text-warning-fg hover:bg-surface-raised"
                    onClick={() => { window.location.reload(); }}
                  >
                    刷新
                  </Button>
                </div>
              )}
            </div>
          </div>

          {controlledEvidence && policyAllowsSend ? (
            <div className="border-t border-faint bg-surface px-4 py-2">
              <div className="mx-auto flex max-w-3xl items-center gap-2 text-xs" data-testid="controlled-output-mode-selector">
                <span className="text-muted-foreground">本轮交付</span>
                <Button
                  type="button"
                  size="sm"
                  variant={controlledOutputMode === "excerpt" ? "default" : "outline"}
                  className="h-7 px-3 text-xs"
                  disabled={status === "submitted" || status === "streaming"}
                  onClick={() => setControlledOutputMode("excerpt")}
                >
                  原文摘录
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={controlledOutputMode === "explanation" ? "default" : "outline"}
                  className="h-7 px-3 text-xs"
                  disabled={status === "submitted" || status === "streaming"}
                  onClick={() => setControlledOutputMode("explanation")}
                >
                  有限资料解释
                </Button>
              </div>
            </div>
          ) : null}

          {!policyAllowsSend ? (
            <div className="border-t border-faint bg-surface-raised px-4 py-3 text-center text-sm text-muted-foreground" data-testid="composer-blocked">
              <p>{readOnly ? readOnlyNotice || '当前为只读模式' : session.composer_policy?.reason || '会话正在清理或状态异常，暂时不能发送。'}</p>
              {!readOnly && documentMode && <Button type="button" variant="outline" size="sm" className="mt-2" disabled={!session.composer_policy?.latest_target || openingLatest} onClick={() => void openLatest()}>{openingLatest ? '正在创建…' : '用最新版本新开对话'}</Button>}
            </div>
          ) : (
            <ChatInputArea
              onOpenPatientRecordPicker={!documentMode && recordUser?.access_profile !== "chat_first" && session.session_type === "chat" ? () => setPatientPicker(true) : undefined}
              input={input}
              onInputChange={(event) => {
                if (!event.target.value.trim()) { setEnhancedRetry(null); setSourceQaPrefill(null); }
                handleInputChange(event);
              }}
              onSubmit={wrappedHandleSubmit}
              onKeyDown={handleKeyDown}
              onStop={async (event) => {
                if (shouldIgnoreCapabilitySelectionStop(
                  event.detail,
                  capabilitySelectionSubmittingRef.current,
                )) {
                  return;
                }
                userStoppedRef.current = true;
                const stoppedTransport = activeRequestTransportRef.current ?? configuredRequestTransport;
                await executeChatStop({
                  transport: stoppedTransport,
                  currentRunId,
                  updatePendingCancel,
                  cancelAgentRun: cancelChatRun,
                  clearPendingCancelIfMatches,
                  stopLocalStream: stop,
                  finishRequest: finishActiveRequest,
                  clearAttachments: () => setAttachedFiles([]),
                  warn: (message, error) => console.warn(message, error),
                });
              }}
              status={status}
              disabled={lifecycleBusy || skillLaunch.busy || Boolean(skillLaunch.pending)}
              materialChecklist={<>{skillLaunch.error ? <p role="alert" className="text-sm text-destructive">{skillLaunch.error}</p> : null}{skillLaunch.pending ? <Button type="button" disabled={skillLaunch.busy || lifecycleBusy} onClick={() => wrappedHandleSubmit({ preventDefault() {} } as React.FormEvent)}>重试原任务</Button> : null}{menuSkill ? <SkillMaterialChecklist key={menuSkill.skillId} skill={menuSkill} {...materials} onChange={materials.setDraft} onRetry={materials.retry} onCancel={() => { setMenuSkill(null); setDismissDefault(true); }} disabled={lifecycleBusy || skillLaunch.busy || Boolean(skillLaunch.pending) || status === 'submitted' || status === 'streaming'} text={input} onRemovePending={() => materials.setPendingRecords([])} /> : null}</>}
              selectedSkill={menuSkill}
              onClearSkill={() => { setMenuSkill(null); setDismissDefault(true); }}
              verificationControl={!documentMode && session.source_qa_enabled && session.session_type === 'chat' ? <ComposerVerificationControl mode={sourceQaMode} onChange={(mode) => { setEnhancedRetry(null); setSourceQaPrefill(null); setSourceQaMode(mode); }} disabled={lifecycleBusy || status === 'submitted' || status === 'streaming'} taskReason={menuSkill || session.default_skill_id || controlledEvidence ? 'skill' : pendingRecord || attachedFiles.length || materials.pendingRecords.length || materials.extraFiles.length ? 'material' : undefined} /> : null}
              scopeTags={documentMode ? <span className="rounded-sm border border-faint bg-surface-raised px-2 py-1 text-xs text-muted-foreground">范围：{scopeLabel || '当前资料'}（固定版本）</span> : !menuSkill ? <><PendingComposerMaterials records={materials.pendingRecords} files={materials.extraFiles} disabled={lifecycleBusy} onClearRecords={() => materials.setPendingRecords([])} onRemoveFile={file => materials.setDraft(d => ({ ...d, files: d.files.filter(f => f !== file) }))} />{pendingRecord ? <PatientRecordDraftTag record={pendingRecord} onRemove={() => setPendingRecord(null)} disabled={lifecycleBusy || status === 'submitted' || status === 'streaming'} /> : null}</> : null}
              skills={isKnowledgeQuery || session.session_type === "pinned_skill" ? [] : skills}
              skillsLoading={!isKnowledgeQuery && session.session_type !== "pinned_skill" && skillsLoading}
              skillsError={isKnowledgeQuery || session.session_type === "pinned_skill" ? null : skillsError}
              onRetrySkills={isKnowledgeQuery || session.session_type === "pinned_skill" ? undefined : onRetrySkills}
              onSkillSelect={handleSkillSelect}
              attachedFiles={attachedFiles}
              onFileSelect={handleFileSelect}
              onRemoveFile={removeFile}
              fileInputRef={fileInputRef}
              referencedFiles={referencedFiles}
              onOpenReferencePicker={() => setRefPickerOpen(true)}
              onRemoveReference={handleRemoveReference}
              canSubmit={canSubmit}
              hasUploadingFiles={hasUploadingFiles || hasParsingFiles}
              documentMode={documentMode}
              documentInputPlaceholder={documentInteractionMode === "multi_document_qa" ? "询问所选文档中的内容..." : "询问这份文档中的内容..."}
              allowDocumentPicker={allowDocumentPicker}
              onOpenDocumentPicker={onOpenDocumentPicker}
              allowTemporaryAttachments={!isKnowledgeQuery}
              inputPlaceholder={isKnowledgeQuery ? "输入要快速查证的问题…" : "输入消息"}
            />
          )}
          {!isKnowledgeQuery && models.length > 0 && (
            <AdminTechnicalDetails className="mx-auto w-full max-w-[760px] px-6 pb-3">
              {() => modelLocked || models.length === 1 ? <p>对话模型 · {models.find(model => model.id === currentModel)?.name || currentModel}{modelLocked ? "（本会话已锁定）" : ""}</p>
                : <label className="flex items-center gap-2">对话模型
                  <select aria-label="对话模型" className="rounded border bg-surface px-2 py-1" value={currentModel}
                    disabled={changingModel || !policyAllowsSend || lifecycleBusy || status === "submitted" || status === "streaming"}
                    onChange={event => void handleModelChange(event.target.value)}>
                    {models.map(model => <option key={model.id} value={model.id}>{model.name}</option>)}
                  </select>
                </label>}
            </AdminTechnicalDetails>
          )}

        </div>

        {artifactOpen && isLargeScreen && effectiveArtifactData && (
          <div className="w-[54%] overflow-hidden border-l border-faint bg-surface">
            <ArtifactPanel data={effectiveArtifactData} onClose={closeArtifactFromUser} />
          </div>
        )}

        {artifactOpen && !isLargeScreen && effectiveArtifactData && (
          <Dialog open onOpenChange={(open) => { if (!open) closeArtifactFromUser(); }}>
            <DialogContent className="max-w-[95vw] h-[90vh] p-0">
              <ArtifactPanel data={effectiveArtifactData} onClose={closeArtifactFromUser} />
            </DialogContent>
          </Dialog>
        )}

        {filesPanelOpen && !artifactOpen && isLargeScreen && (
          <div className="w-[30%] min-w-[280px] overflow-hidden border-l border-faint bg-surface">
            <SessionFilesPanel
              sessionId={sessionId}
              onClose={() => setFilesPanelOpen(false)}
              onOpenArtifact={(data) => {
                setFilesPanelOpen(false);
                openArtifact(data);
              }}
            />
          </div>
        )}

        {filesPanelOpen && !artifactOpen && !isLargeScreen && (
          <Dialog open onOpenChange={(open) => { if (!open) setFilesPanelOpen(false); }}>
            <DialogContent className="max-w-[95vw] h-[90vh] p-0">
              <SessionFilesPanel
                sessionId={sessionId}
                onClose={() => setFilesPanelOpen(false)}
                onOpenArtifact={(data) => {
                  setFilesPanelOpen(false);
                  openArtifact(data);
                }}
              />
            </DialogContent>
          </Dialog>
        )}
      </div>

      <Dialog
        open={Boolean(pendingDeepAnalysis)}
        onOpenChange={(open) => {
          if (!open && !deepAnalysisLaunching) setPendingDeepAnalysis(null);
        }}
      >
        <DialogContent
          data-testid="kb-deep-analysis-confirmation"
          showCloseButton={false}
          aria-describedby={undefined}
        >
          <div className="flex flex-col gap-2 text-center sm:text-start">
            <DialogTitle className="text-lg">基于这些来源创建任务？</DialogTitle>
            <DialogDescription id="kb-deep-analysis-confirmation-description">
              将在新的 AI 助手会话中复用原问题和当前所选文档、集合范围。AI 助手会重新检索知识库，不会把当前快速回答、旧引用或旧 Receipt 当作证据。
              {pendingDeepAnalysis?.selectedDocumentIds.length
                || pendingDeepAnalysis?.selectedCollectionIds.length
                ? ` 已限定${pendingDeepAnalysis?.selectedDocumentIds.length ?? 0}份文档、${pendingDeepAnalysis?.selectedCollectionIds.length ?? 0}个集合。`
                : " 当前未限定具体文档或集合。"}
            </DialogDescription>
          </div>
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <Button
              variant="outline"
              disabled={deepAnalysisLaunching}
              onClick={() => setPendingDeepAnalysis(null)}
            >
              取消
            </Button>
            <Button
              disabled={deepAnalysisLaunching}
              onClick={() => void confirmDeepAnalysis()}
            >
              {deepAnalysisLaunching ? <Loader2 className="mr-2 size-4 animate-spin" aria-hidden="true" /> : null}
              确认并开始
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      {/* Referenced file picker */}
      <ReferencedFilePicker
        open={refPickerOpen}
        onClose={() => {
          setRefPickerOpen(false);
          setPendingScopeSelection(null);
        }}
        onConfirm={pendingScopeSelection ? handleBoundScopeSelection : handleAddReferences}
        alreadyReferencedIds={pendingScopeSelection ? new Set<string>() : referencedFileIds}
        initialSelectedFiles={pendingScopeSelection?.initialFiles}
        selectableFileIds={
          pendingScopeSelection
          && pendingScopeSelection.originalScope.selectedDocumentIds.length > 0
          && pendingScopeSelection.unavailableIds.length === 0
            ? new Set(pendingScopeSelection.initialFiles.map((file) => file.file_id))
            : undefined
        }
        maxSelected={
          pendingScopeSelection?.kind === "deep_analysis"
            ? DEEP_HANDOFF_MAX_DOCUMENTS
            : pendingScopeSelection?.kind === "source_conflict"
              ? 1
              : undefined
        }
        selectionNotice={
          pendingScopeSelection?.kind === "deep_analysis"
            ? `AI 助手任务当前最多使用${DEEP_HANDOFF_MAX_DOCUMENTS}份文档，请主动确认最终范围。`
            : pendingScopeSelection?.kind === "source_conflict"
              ? "已恢复点击回答的原始范围，请选择1份具体文档；系统不会自动重新发送。"
              : undefined
        }
        unavailableSelectionCount={pendingScopeSelection?.unavailableIds.length ?? 0}
        requireSearchableDocument={Boolean(pendingScopeSelection)}
        title={pendingScopeSelection ? "选择知识库范围" : undefined}
        description={
          pendingScopeSelection
            ? "选择只会更新当前输入区范围；确认前不会创建 AI 助手会话或发送问题。"
            : undefined
        }
        confirmLabel={pendingScopeSelection ? "确认范围" : undefined}
      />
    </TooltipProvider>
  );
});

// ─── Message Bubble ─────────────────────────────────────────────────

type GeneratedFileDownloadEntry = HiddenPinnedRunDownload & {
  cancelled?: boolean;
};

const KB_ANSWER_ACTION_LABELS: Record<KbAnswerAction, string> = {
  view_sources: KB_FAST_BETA_SOURCE_ENTRY_LABEL,
  deep_analysis: "基于这些来源创建任务",
  narrow_question: "缩小问题范围",
  regenerate: "重新生成",
  select_document: "选择具体文档",
};

function KbFastAnswerActions({
  status,
  disabled,
  onAction,
}: {
  status: KbFastAnswerMeta["status"];
  disabled: boolean;
  onAction: (action: KbAnswerAction) => void;
}) {
  const actions = kbAnswerActionsForStatus(status);
  if (actions.length === 0) return null;
  return (
    <div
      className="mt-4 flex flex-wrap gap-2 border-t border-faint pt-3"
      data-testid="kb-answer-actions"
      data-fast-status={status}
    >
      {actions.map((action) => {
        const Icon = action === "view_sources"
          ? FileSearch
          : action === "deep_analysis"
            ? Brain
            : action === "regenerate"
              ? RotateCcw
              : action === "select_document"
                ? FolderPlus
                : SlidersHorizontal;
        return (
          <Button
            key={action}
            type="button"
            size="sm"
            variant={action === "deep_analysis" ? "secondary" : "outline"}
            className="h-8 rounded-full px-3 text-xs"
            disabled={disabled}
            data-kb-answer-action={action}
            onClick={() => onAction(action)}
          >
            <Icon className="mr-1.5 size-3.5" aria-hidden="true" />
            {KB_ANSWER_ACTION_LABELS[action]}
          </Button>
        );
      })}
    </div>
  );
}

function GeneratedFileDownloadStrip({ entries }: { entries: GeneratedFileDownloadEntry[] }) {
  if (entries.length === 0) return null;

  return (
    <div className="mt-3 flex flex-col gap-2 border-t border-faint pt-3">
      {entries.map((entry) => (
        <GeneratedFileDownloadEntryStrip key={entry.toolCallId} entry={entry} />
      ))}
    </div>
  );
}

function GeneratedFileDownloadEntryStrip({ entry }: { entry: GeneratedFileDownloadEntry }) {
  const { user } = useAuth();
  const canSaveArtifacts = user?.role === "admin" || user?.role === "member";
  const { isSaved, isSaving, saveArtifact } = useSavedArtifacts(canSaveArtifacts ? entry.runId : null);

  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2">
      {entry.cancelled ? (
        <Badge
          variant="outline"
          className="h-6 shrink-0 border-faint px-2 text-[11px] text-muted-foreground"
          title="该结果在用户取消执行后返回;底层工具继续运行至完成,结果仍被保留"
        >
          已取消后返回
        </Badge>
      ) : null}
      {entry.artifacts.map((artifact, i) => {
        const filePath = artifact.path || artifact.name;
        return (
          <React.Fragment key={`${filePath}-${i}`}>
            <Button
              variant="outline"
              size="sm"
              className="min-w-0 max-w-full text-xs"
              onClick={() => {
                downloadChatArtifact(entry.runId, filePath, artifact.name).catch(
                  (err: unknown) => toast.error(err instanceof Error ? err.message : "下载失败，您可能没有权限访问此文件"),
                );
              }}
            >
              <FileText className="mr-1.5 h-3.5 w-3.5 shrink-0" />
              <span className="min-w-0 truncate">{artifact.name}</span>
              {artifact.size_bytes ? (
                <span className="ml-1 shrink-0">({formatArtifactSize(artifact.size_bytes)})</span>
              ) : null}
            </Button>
            {canSaveArtifacts ? (
              <Button
                variant={isSaved(filePath) ? "secondary" : "outline"}
                size="sm"
                className="text-xs"
                disabled={isSaving(filePath)}
                onClick={() => {
                  void saveArtifact(filePath, artifact.name)
                    .then((result) => {
                      toast.success(result.already_saved ? "已在资料库中" : "已保存到资料库");
                    })
                    .catch((err: unknown) => {
                      toast.error(err instanceof Error ? err.message : "保存失败");
                    });
                }}
              >
                {isSaving(filePath) ? (
                  <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                ) : isSaved(filePath) ? (
                  <Check className="mr-1.5 h-3.5 w-3.5" />
                ) : (
                  <FolderPlus className="mr-1.5 h-3.5 w-3.5" />
                )}
                {isSaving(filePath)
                  ? "保存中"
                  : isSaved(filePath)
                    ? "已保存"
                    : "保存到资料库"}
              </Button>
            ) : null}
          </React.Fragment>
        );
      })}
    </div>
  );
}

function isCompleteToolBlock(block: ChatToolBlock): boolean {
  return isToolInvocationComplete({
    invocationState: String(block.invocation.state || ""),
    chatStopped: false,
    wasRunning: false,
    runProgress: block.runProgress,
  });
}

function runProgressRenderSignature(progress?: RunProgressState): string {
  if (!progress) return "";
  const events = (progress.events || []).slice(-8).map((event) => {
    const payload = event.payload && typeof event.payload === "object" && !Array.isArray(event.payload)
      ? event.payload as Record<string, unknown>
      : {};
    return [
      event.seq,
      event.event_type,
      event.status,
      event.label,
      event.detail,
      typeof payload.display_title === "string" ? payload.display_title : "",
      typeof payload.display_summary === "string" ? payload.display_summary : "",
      payload.selection ? JSON.stringify(payload.selection) : "",
      payload.entry_shell ? JSON.stringify(payload.entry_shell) : "",
    ].join("\u0001");
  });
  return [
    progress.runId || "",
    progress.status || "",
    progress.events?.length ?? 0,
    progress.activity?.snapshot_seq ?? -1,
    progress.activity?.revision ?? "",
    events.join("\u0002"),
  ].join("\u0003");
}

export function shouldShowMessageCopyButton(params: {
  isUser: boolean;
  content?: string;
  hasAssistantTurnCard: boolean;
}): boolean {
  return !params.isUser && Boolean(params.content) && !params.hasAssistantTurnCard;
}

type CapabilitySelectionHandler = (
  candidate: AgentActivitySelectionCandidate,
  visibleUserMessage: string,
) => void;

export const MessageBubble = React.memo(function MessageBubble({
  message,
  chatStatus = "ready",
  onOpenArtifact,
  onOpenSessionFiles,
  autoOpenedRef,
  autoOpenedSessionFilesRef,
  hydratedRef,
  primaryArtifactAutoOpenBlockedRef,
  blockedLivePreviewIdsRef,
  autoOpenedLivePreviewIdsRef,
  artifactPanelOpen = false,
  artifactPanelState,
  artifactPreviewByToolCallId = {},
  isStreaming = false,
  suppressStreamingBadge = false,
  chatArtifactsEnabled = false,
  isLatestAssistantMessage = false,
  activeTaskRoute = false,
  isInitialHistoryMessage = false,
  runProgressByToolCall = {},
  documentMode = false,
  documentFeedbackEnabled = false,
  documentAnswerEnvelope = null,
  composableEvidenceActionsEnvelope = null,
  knowledgeGrounding = null,
  knowledgeSourceOwner = null,
  documentFeedbackHrefBase,
  sessionId,
  onPrefillEnhanced,
  enhancedRetryPrefilled,
  onRetrySourceQa,
  sourceQaRetryPrefilled,
  retryWithCurrentSources,
  onSelectCapability,
  onDeclineCapability,
  capabilitySelectionSubmitting = false,
  modelGeneralQuestion = "",
  onRequestModelGeneral,
  modelGeneralSubmitting = false,
  kbFastAnswer = null,
  kbFastAnswerQuestion = "",
  onKbAnswerAction,
  kbAnswerActionDisabled = false,
}: {
  message: Message;
  chatStatus?: string;
  onOpenArtifact?: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void;
  onOpenSessionFiles?: () => void;
  autoOpenedRef?: React.RefObject<Set<string>>;
  autoOpenedSessionFilesRef?: React.RefObject<Set<string>>;
  hydratedRef?: React.RefObject<boolean>;
  primaryArtifactAutoOpenBlockedRef?: React.RefObject<boolean>;
  blockedLivePreviewIdsRef?: React.RefObject<Set<string>>;
  autoOpenedLivePreviewIdsRef?: React.RefObject<Set<string>>;
  artifactPanelOpen?: boolean;
  artifactPanelState: ArtifactPanelState;
  artifactPreviewByToolCallId?: Record<string, LiveArtifactPreview>;
  isStreaming?: boolean;
  suppressStreamingBadge?: boolean;
  chatArtifactsEnabled?: boolean;
  isLatestAssistantMessage?: boolean;
  /** The in-flight request carried a capability or files (task handling). */
  activeTaskRoute?: boolean;
  isInitialHistoryMessage?: boolean;
  runProgressByToolCall?: Record<string, RunProgressState>;
  documentMode?: boolean;
  documentFeedbackEnabled?: boolean;
  documentAnswerEnvelope?: DocumentAnswerEnvelope | null;
  composableEvidenceActionsEnvelope?: DocumentAnswerEnvelope | null;
  knowledgeGrounding?: KnowledgeGrounding | null;
  knowledgeSourceOwner?: KnowledgeSourceOwner | null;
  documentFeedbackHrefBase?: string;
  sessionId: string;
  onPrefillEnhanced?: (messageId: string, question: string, scope: SourceQaRetryScope) => void;
  enhancedRetryPrefilled?: boolean;
  onRetrySourceQa?: (result: SourceQaResult, message: Message) => void;
  sourceQaRetryPrefilled?: "scope" | "question";
  retryWithCurrentSources?: ReadonlySet<string>;
  onSelectCapability?: CapabilitySelectionHandler;
  onDeclineCapability?: (selectionSourceTurnId: string) => void;
  capabilitySelectionSubmitting?: boolean;
  modelGeneralQuestion?: string;
  onRequestModelGeneral?: (question: string) => void;
  modelGeneralSubmitting?: boolean;
  kbFastAnswer?: KbFastAnswerMeta | null;
  kbFastAnswerQuestion?: string;
  onKbAnswerAction?: (
    action: KbAnswerAction,
    question: string,
    answer: KbFastAnswerMeta,
  ) => void;
  kbAnswerActionDisabled?: boolean;
}) {
  const isUser = message.role === "user";
  const canViewTechnical = useCanViewTechnicalDetails();
  const rawSourceQa = (message as any).sourceQa || (message.parts || []).map((p: any) => {
    let r = p.toolInvocation?.result;
    if (typeof r === "string") { try { r = JSON.parse(r); } catch { return null; } }
    return r?.sourceQa;
  }).find(Boolean);
  const sourceQa = isSourceQaResult(rawSourceQa) ? rawSourceQa : null;
  const sourceQaFailed = sourceQa?.status === "failed" || sourceQa?.status === "cancelled";
  const sourceQaPresentation = useMemo(() => sourceQa && !sourceQaFailed
    ? prepareSourceQaAnswer(sourceQa, message.content || "") : undefined, [sourceQa, sourceQaFailed, message.content]);
  const answerDisplay = (message as any).answerDisplay || (message.parts || []).map((p: any) => {
    let r = p.toolInvocation?.result;
    if (typeof r === "string") { try { r = JSON.parse(r); } catch { return null; } }
    return r?.answer_display;
  }).find(Boolean);
  const localCreatedAtRef = useRef<Date>(new Date());
  const messageCreatedAt = normalizeMessageCreatedAt((message as unknown as { createdAt?: unknown }).createdAt)
    || localCreatedAtRef.current;
  const messageTimeLabel = formatMessageTime(messageCreatedAt);
  const messageTimeTitle = messageCreatedAt.toLocaleString("zh-CN", { hour12: false });
  const hiddenPinnedRunDownloads = useMemo<GeneratedFileDownloadEntry[]>(() => {
    if (isUser) return [];
    return collectHiddenPinnedRunDownloads(message.parts).map((entry) => ({
      ...entry,
      cancelled: runProgressByToolCall[entry.toolCallId]?.status === "cancelled",
    }));
  }, [isUser, message.parts, runProgressByToolCall]);
  const messageBlocks = useMemo(() => deriveMessageBlocks({
    message: message as unknown as MessageLike,
    isStreaming,
    chatArtifactsEnabled,
    isLatestAssistantMessage,
    isInitialHistoryMessage,
    runProgressByToolCall,
  }), [
    message,
    isStreaming,
    chatArtifactsEnabled,
    isLatestAssistantMessage,
    isInitialHistoryMessage,
    runProgressByToolCall,
  ]);
  const piDefaultAgentBlock = useMemo(() => messageBlocks.find((block) => (
    block.type === "tool" && block.invocation.toolName === "default_agent"
  )) as ChatToolBlock | undefined, [messageBlocks]);
  const isSourceQaTurn = Boolean(sourceQa) || Boolean(piDefaultAgentBlock && isSourceQaInvocation(piDefaultAgentBlock.invocation));
  const isPiDefaultAgentTurn = !isUser && Boolean(piDefaultAgentBlock) && !isSourceQaTurn;
  // Host finalization references child files at message level. They need not
  // appear in candidate prose or the compact default_agent tool envelope.
  const finalizedFiles = useMemo(() => {
    if (isUser) return [];
    const representedIds = new Set(messageBlocks.flatMap((block) => {
      if (block.type === "artifact") return [block.meta?.artifact_id || block.artifactId];
      if (block.type !== "tool") return [];
      return (parseRunSkillResult(block.invocation.result)?.artifact_metas || []).map((meta) => meta.artifact_id);
    }));
    const seen = new Set<string>();
    return ((message as unknown as MessageLike).artifact_metas || []).filter((meta) => {
      if (
        meta.source_type !== "job_run" || !meta.artifact_id
        || representedIds.has(meta.artifact_id) || seen.has(meta.artifact_id)
      ) return false;
      seen.add(meta.artifact_id);
      return true;
    });
  }, [isUser, message, messageBlocks]);
  // CompletionReceipt can qualify the run before Chat has delivered its
  // terminal selection/text. Use the same delivery boundary as the composer
  // Stop button; an early success snapshot must not announce an empty result.
  const piDeliveryPending = isPiDefaultAgentTurn && isStreaming;
  const rawPiActivity = piDefaultAgentBlock?.runProgress?.activity;
  const piActivity = piDeliveryPending && rawPiActivity?.run_status === "success"
    ? { ...rawPiActivity, run_status: "running" as const }
    : rawPiActivity;
  const [selectedKnowledgeSourceRef, setSelectedKnowledgeSourceRef] = useState<string | null>(null);
  const [previewKnowledgeSourceRef, setPreviewKnowledgeSourceRef] = useState<string | null>(null);
  const previewKnowledgeSource = previewKnowledgeSourceRef
    ? knowledgeSourceForRef(knowledgeGrounding, previewKnowledgeSourceRef)
    : null;
  const turnView = useMemo(() => deriveAssistantTurnView({
    message: message as unknown as MessageLike,
    blocks: messageBlocks,
    hiddenPinnedRunDownloads: documentAnswerEnvelope ? [] : hiddenPinnedRunDownloads,
    artifactPreviewByToolCallId,
    artifactPanelState,
    runtimeContext: {
      isLatestAssistantMessage,
      isInitialHistoryMessage,
      chatStatus,
      isStreaming,
    },
  }), [
    message,
    messageBlocks,
    documentAnswerEnvelope,
    hiddenPinnedRunDownloads,
    artifactPreviewByToolCallId,
    artifactPanelState,
    chatStatus,
    isInitialHistoryMessage,
    isLatestAssistantMessage,
    isStreaming,
  ]);
  const lastPartIndex = (message.parts?.length ?? 0) - 1;
  const consumedBlockIds = useMemo(() => new Set(turnView.consumedBlockIds), [turnView.consumedBlockIds]);
  const consumedHiddenDownloadKeys = useMemo(() => new Set(turnView.consumedHiddenDownloadKeys), [turnView.consumedHiddenDownloadKeys]);
  const fallbackHiddenPinnedRunDownloads = useMemo<GeneratedFileDownloadEntry[]>(() => {
    return hiddenPinnedRunDownloads
      .map((entry) => ({
        ...entry,
        artifacts: entry.artifacts.filter((artifact) => {
          const key = hiddenDownloadKey(entry.runId, artifact.path || artifact.name);
          return !consumedHiddenDownloadKeys.has(key);
        }),
      }))
      .filter((entry) => entry.artifacts.length > 0);
  }, [consumedHiddenDownloadKeys, hiddenPinnedRunDownloads]);

  const renderToolBlock = useCallback((block: ChatToolBlock) => {
    if (block.hiddenPinnedRun) {
      return null;
    }
    const invocation = block.invocation;
    const inv = {
      toolCallId: String(invocation.toolCallId || ""),
      toolName: String(invocation.toolName || "unknown"),
      args: invocation.args && typeof invocation.args === "object"
        ? invocation.args as Record<string, unknown>
        : {},
      state: String(invocation.state || ""),
      result: invocation.result,
    };

    return (
      <ToolInvocationCard
        inv={inv}
        chatStopped={chatStatus !== "streaming" && chatStatus !== "submitted"}
        onOpenArtifact={onOpenArtifact}
        autoOpenedRef={autoOpenedRef}
        hydratedRef={hydratedRef}
        runProgress={block.runProgress}
        taskRoute={activeTaskRoute}
        defaultAgentResultPromoted={false}
        defaultAgentActivityCompact={false}
        onSelectCapability={onSelectCapability}
        onDeclineCapability={onDeclineCapability}
        chatStatus={chatStatus}
        capabilitySelectionSubmitting={capabilitySelectionSubmitting}
        sessionId={sessionId}
      />
    );
  }, [autoOpenedRef, capabilitySelectionSubmitting, chatStatus, hydratedRef, onOpenArtifact, onSelectCapability, onDeclineCapability, sessionId]);
  const renderBlockNode = (block: (typeof messageBlocks)[number]) => (
    <MessageBlockRenderer
      key={block.id}
      block={block}
      chatArtifactsEnabled={chatArtifactsEnabled}
      onOpenArtifact={onOpenArtifact}
      renderToolBlock={renderToolBlock}
      showStreamingCursor={
        block.type === "text"
        && isStreaming
        && (block.renderAsPre || block.partIndex === undefined || block.partIndex === lastPartIndex)
      }
    />
  );

  const promotedCapabilitySelection = (() => {
    for (const block of messageBlocks) {
      if (
        block.type !== "tool"
        || !consumedBlockIds.has(block.id)
        || block.invocation.toolName !== "default_agent"
      ) {
        continue;
      }
      const activity = buildAgentActivityView(block.runProgress, {
        isComplete: isCompleteToolBlock(block),
      });
      if (activity.awaitingUserSelection && activity.selection) return activity.selection;
    }
    return undefined;
  })();

  // The turn card may consume a run_skill block, including pinned history.
  // Its adopted references still belong to the saved run, not the message.
  const runVisualsByReport = new Map<string, Map<string, CitationVisualRequest>>();
  const runVisuals: CitationVisualRequest[] = [];
  const boundRunPaths = new Set<string>();
  const showTurnCard = !isUser && !isSourceQaTurn && !documentAnswerEnvelope && turnView.kind !== "plain";
  for (const block of messageBlocks) {
    if (isUser || block.type !== "tool" || block.invocation.toolName !== "run_skill" || !isCompleteToolBlock(block)) continue;
    const result = parseRunSkillResult(block.invocation.result);
    const owner = runSkillResultKnowledgeSourceOwner(result);
    const byRef = new Map(knowledgeSourcesInCitationOrder(result?.knowledge_grounding).flatMap((source, index) =>
      source ? knowledgeVisualRequests(owner, [source], [index + 1]).map(request => [source.source_ref, request] as const) : []));
    runVisuals.push(...byRef.values());
    const key = `${block.invocation.toolCallId}:check-runner-report`;
    const report = showTurnCard && !promotedCapabilitySelection && !composableEvidenceActionsEnvelope
      && turnView.primaryContent.kind !== "failure" && turnView.checkRunnerReports?.find(item => item.key === key);
    if (report) {
      runVisualsByReport.set(key, byRef);
      for (const row of checkRunnerVisualRows(report.report, byRef).values()) {
        for (const request of row) boundRunPaths.add(request.path);
      }
    }
  }

  const turnCardNode = showTurnCard ? (
    <AssistantTurnCard
      key={`${message.id}:assistant-turn`}
      view={piDeliveryPending && turnView.status === "success" ? {
        ...turnView,
        status: "running",
        displayTitle: turnView.displayTitle === "已生成结果" ? "正在处理你的请求" : turnView.displayTitle,
      } : turnView}
      artifactPanelState={artifactPanelState}
      onOpenArtifact={onOpenArtifact}
      onOpenSessionFiles={onOpenSessionFiles}
      timestamp={messageTimeLabel}
      selection={promotedCapabilitySelection}
      chatStatus={chatStatus}
      selectionSubmitting={capabilitySelectionSubmitting}
      onSelectCapability={onSelectCapability}
      onDeclineCapability={onDeclineCapability}
      chatArtifactsEnabled={chatArtifactsEnabled}
      piExperience={isPiDefaultAgentTurn}
      knowledgeGrounding={isPiDefaultAgentTurn ? knowledgeGrounding : null}
      sourceOwner={knowledgeSourceOwner}
      runVisualsByReport={runVisualsByReport}
      onSelectKnowledgeSource={setSelectedKnowledgeSourceRef}
    />
  ) : null;

  const reviewedComposableBody = composableEvidenceActionsEnvelope
    ? reviewedComposableAnswerBody(composableEvidenceActionsEnvelope) : null;
  const usesGroundedMarkdown = !reviewedComposableBody && !turnCardNode && !isUser
    && !isPiDefaultAgentTurn && knowledgeGrounding?.status === "used" && knowledgeGrounding.sources.length > 0;
  const renderedMessageBlocks = (() => {
    if (usesGroundedMarkdown) {
      return [
        <GroundedCitationMarkdown
          key={`${message.id}:grounded-markdown`}
          content={message.content}
          grounding={knowledgeGrounding}
          sourceOwner={knowledgeSourceOwner}
          onSelectSource={knowledgeSourceOwner ? setPreviewKnowledgeSourceRef : undefined}
          showExcerpts
          showUncitedSources
        />,
      ];
    }
    if (!turnCardNode) return messageBlocks.map(renderBlockNode);
    const nodes: React.ReactNode[] = [];
    let insertedTurnCard = false;
    for (const block of messageBlocks) {
      if (consumedBlockIds.has(block.id)) {
        if (!insertedTurnCard) {
          nodes.push(turnCardNode);
          insertedTurnCard = true;
        }
        continue;
      }
      nodes.push(renderBlockNode(block));
    }
    if (!insertedTurnCard) {
      nodes.push(turnCardNode);
    }
    return nodes;
  })();

  useEffect(() => {
    if (!onOpenArtifact) return;
    const decision = decideAssistantTurnArtifactAutoOpen({
      candidate: turnView.autoOpenCandidate,
      isInitialHistoryMessage,
      hydrated: hydratedRef?.current === true,
      autoOpenBlocked: primaryArtifactAutoOpenBlockedRef?.current === true,
      artifactPanelState,
      chatStatus,
      blockedLivePreviewIds: blockedLivePreviewIdsRef?.current || new Set<string>(),
      autoOpenedLivePreviewIds: autoOpenedLivePreviewIdsRef?.current || new Set<string>(),
      autoOpenedKeys: autoOpenedRef?.current || new Set<string>(),
    });
    if (!decision) return;
    if (decision.markLivePreviewId) {
      autoOpenedLivePreviewIdsRef?.current?.add(decision.markLivePreviewId);
    }
    for (const key of decision.markAutoOpenedKeys) {
      autoOpenedRef?.current?.add(key);
    }
    onOpenArtifact(decision.candidate.panelData);
  }, [
    artifactPanelState.isOpen,
    artifactPanelState.panelKey,
    autoOpenedRef,
    autoOpenedLivePreviewIdsRef,
    blockedLivePreviewIdsRef,
    chatStatus,
    hydratedRef,
    isInitialHistoryMessage,
    onOpenArtifact,
    primaryArtifactAutoOpenBlockedRef,
    turnView.autoOpenCandidate,
  ]);

  useEffect(() => {
    const key = turnView.sessionFilesAutoOpenKey;
    if (!key || !onOpenSessionFiles) return;
    if (isInitialHistoryMessage || !isLatestAssistantMessage || !hydratedRef?.current) return;
    if (chatStatus === "submitted" || chatStatus === "streaming") return;
    if (autoOpenedSessionFilesRef?.current?.has(key)) return;
    autoOpenedSessionFilesRef?.current?.add(key);
    onOpenSessionFiles();
  }, [
    autoOpenedSessionFilesRef,
    chatStatus,
    hydratedRef,
    isInitialHistoryMessage,
    isLatestAssistantMessage,
    onOpenSessionFiles,
    turnView.sessionFilesAutoOpenKey,
  ]);

  return (
    <div
      className={cn("flex w-full gap-3", isUser ? "justify-end" : "justify-start")}
      data-assistant-turn-root={isUser ? undefined : "true"}
      data-assistant-message-id={isUser ? undefined : message.id}
    >
      <div className={cn(
        "flex gap-3",
        (isPiDefaultAgentTurn || isSourceQaTurn) ? "w-full max-w-[min(100%,80rem)]" : "max-w-[min(100%,48rem)]",
        isUser ? "flex-row-reverse" : "flex-row",
      )}>
        <Avatar className={cn("mt-1 size-8 shadow-sm", isUser ? "bg-surface-subtle" : "bg-transparent")}>
          <AvatarFallback className={cn(isUser ? "bg-surface-subtle text-primary" : "bg-transparent text-muted-foreground")}>
            {isUser ? <UserRound className="size-4" /> : <Bot className="size-4" />}
          </AvatarFallback>
        </Avatar>

        <div className={cn("min-w-0", !isUser && "flex-1", isUser ? "items-end text-right" : "items-start text-left")}>
          {!isUser && isStreaming && !suppressStreamingBadge && !turnCardNode ? (
            <div className={cn("mb-2 flex items-center gap-2", "justify-start")}>
              <Badge variant="info">生成中</Badge>
            </div>
          ) : null}

      <div
            className={cn(
              "text-sm leading-7 text-foreground",
              isUser
                ? "rounded-[20px] bg-surface-subtle px-4 py-3"
                : "px-1 py-1",
            )}
      >
        <div className="min-w-0">
          {isPiDefaultAgentTurn ? (
            <PiChatExecutionRail
              activity={piActivity}
              taskRoute={activeTaskRoute}
              grounding={knowledgeGrounding}
              selectedRef={selectedKnowledgeSourceRef}
              onSelectRef={setSelectedKnowledgeSourceRef}
              onOpenOriginal={knowledgeSourceOwner ? setPreviewKnowledgeSourceRef : undefined}
            />
          ) : null}
          <div className="min-w-0">
            {!isUser && <RuntimeLimitNotice value={answerDisplay?.runtime_limits} technical={canViewTechnical} />}
            {!isUser && sourceQa ? <>
              {piDefaultAgentBlock && isSourceQaInvocation(piDefaultAgentBlock.invocation) ? renderToolBlock(piDefaultAgentBlock) : null}
              <SourceQaSources value={sourceQa} sessionId={sessionId} body={message.content || ""}
              onPrefillEnhanced={onPrefillEnhanced && ((question, scope) => onPrefillEnhanced(message.id, question, scope))}
              retryPrefilled={enhancedRetryPrefilled}
              presentation={sourceQaPresentation}
              onRetry={onRetrySourceQa ? () => onRetrySourceQa(sourceQa, message) : undefined}
              retryLabel={retryWithCurrentSources?.has(sourceQa.turn_id) ? "重新提问" : undefined}
              sourceQaRetryPrefilled={sourceQaRetryPrefilled} /></> : !isUser && documentAnswerEnvelope ? (
              <div
                data-assistant-primary-surface="true"
                data-assistant-primary-kind="grounded_answer"
              >
                <DocumentGroundedAnswerCard
                  sessionId={sessionId}
                  envelope={documentAnswerEnvelope}
                  feedbackEnabled={documentFeedbackEnabled && documentAnswerEnvelope.answer.contract_version !== "grounded_fact_set/v1"}
                  allowFullSource={documentFeedbackEnabled || documentAnswerEnvelope.answer.contract_version === "grounded_fact_set/v1"}
                  feedbackCaseHrefBase={documentFeedbackHrefBase}
                  onRequestModelGeneral={
                    modelGeneralQuestion && onRequestModelGeneral
                      ? () => onRequestModelGeneral(modelGeneralQuestion)
                      : undefined
                  }
                  modelGeneralSubmitting={modelGeneralSubmitting}
                />
                {fallbackHiddenPinnedRunDownloads.length > 0 ? (
                  <GeneratedFileDownloadStrip entries={fallbackHiddenPinnedRunDownloads} />
                ) : null}
              </div>
            ) : (
              <>
                {reviewedComposableBody ?? renderedMessageBlocks}
                {!isUser && !isPiDefaultAgentTurn && !usesGroundedMarkdown ? (
                  <>
                    <AnswerSourcesWithPreview grounding={knowledgeGrounding} owner={knowledgeSourceOwner} />
                    <CitationOriginalImages requests={knowledgeGrounding?.status === "used" ? knowledgeVisualRequests(knowledgeSourceOwner, knowledgeGrounding.sources) : []} />
                  </>
                ) : null}
              </>
            )}
            <CitationOriginalImages requests={runVisuals.filter(request => !boundRunPaths.has(request.path))} />
            {!isUser && !sourceQa && !documentAnswerEnvelope && !composableEvidenceActionsEnvelope
              && ((message as any).answerMode === "enhanced" || answerDisplay?.mode === "enhanced") && !!message.content
              && <EnhancedVerificationStatus verification={answerDisplay?.verification} />}
            {!isUser && !documentAnswerEnvelope && fallbackHiddenPinnedRunDownloads.length > 0 ? (
              <GeneratedFileDownloadStrip entries={fallbackHiddenPinnedRunDownloads} />
            ) : null}
            {finalizedFiles.length > 0 && onOpenSessionFiles ? (
              <div className="mt-3 flex flex-wrap gap-2" data-finalized-capability-files="true">
                {finalizedFiles.map((meta) => (
                  <Button key={meta.artifact_id} variant="outline" size="sm" className="min-w-0 max-w-full" onClick={onOpenSessionFiles}>
                    <FileText className="mr-1.5 h-3.5 w-3.5 shrink-0" />
                    <span className="min-w-0 truncate">{meta.title || "生成文件"}</span>
                    <span className="ml-2 text-muted-foreground">查看 / 下载</span>
                  </Button>
                ))}
              </div>
            ) : null}
            {!isUser && !documentAnswerEnvelope && composableEvidenceActionsEnvelope ? (
              <ComposableEvidenceActions
                sessionId={sessionId}
                envelope={composableEvidenceActionsEnvelope}
                feedbackCaseHrefBase={documentFeedbackHrefBase}
              />
            ) : null}
            {!isUser && kbFastAnswer && kbFastAnswer.answerMode === "fast_answer" && onKbAnswerAction ? (
              <KbFastAnswerActions
                status={kbFastAnswer.status}
                disabled={kbAnswerActionDisabled}
                onAction={(action) => onKbAnswerAction?.(
                  action,
                  kbFastAnswerQuestion,
                  kbFastAnswer,
                )}
              />
            ) : null}
          </div>
        </div>
      </div>

      {!isUser && knowledgeSourceOwner ? (
        <KnowledgeSourcePreviewDialog
          open={Boolean(previewKnowledgeSourceRef)}
          onOpenChange={(open) => { if (!open) setPreviewKnowledgeSourceRef(null); }}
          owner={knowledgeSourceOwner}
          sourceRef={previewKnowledgeSourceRef}
          initialPage={previewKnowledgeSource?.page_no}
          docTitle={previewKnowledgeSource?.document_name}
        />
      ) : null}

      {isUser || !turnCardNode ? (
        <div
          className={cn("mt-1 text-[11px] leading-none text-muted-foreground", isUser ? "text-right" : "text-left")}
          title={messageTimeTitle}
        >
          {messageTimeLabel}
        </div>
      ) : null}

      {/* Message action bar (copy) */}
      {!documentAnswerEnvelope && !sourceQaFailed && shouldShowMessageCopyButton({ isUser, content: message.content, hasAssistantTurnCard: Boolean(turnCardNode) }) ? (
        <div className="mt-2 flex">
          <CopyButton text={sourceQaPresentation?.copy ?? message.content} />
        </div>
      ) : null}
        </div>
      </div>
    </div>
  );
}, (prev, next) => {
  // These prop changes must always trigger re-render (before identity fast-path)
  if (prev.chatStatus !== next.chatStatus) return false;
  if (prev.chatArtifactsEnabled !== next.chatArtifactsEnabled) return false;
  if (prev.isLatestAssistantMessage !== next.isLatestAssistantMessage) return false;
  if (prev.activeTaskRoute !== next.activeTaskRoute) return false;
  if (prev.isInitialHistoryMessage !== next.isInitialHistoryMessage) return false;
  if (prev.isStreaming !== next.isStreaming) return false; // streaming→complete must re-render for artifact parsing
  if (prev.suppressStreamingBadge !== next.suppressStreamingBadge) return false;
  if (prev.documentMode !== next.documentMode) return false;
  if (prev.documentFeedbackEnabled !== next.documentFeedbackEnabled) return false;
  if (prev.sessionId !== next.sessionId) return false;
  if (prev.onRetrySourceQa !== next.onRetrySourceQa || prev.sourceQaRetryPrefilled !== next.sourceQaRetryPrefilled
    || prev.retryWithCurrentSources !== next.retryWithCurrentSources || prev.enhancedRetryPrefilled !== next.enhancedRetryPrefilled
    || prev.onPrefillEnhanced !== next.onPrefillEnhanced) return false;
  if (prev.onSelectCapability !== next.onSelectCapability) return false;
  if (prev.onDeclineCapability !== next.onDeclineCapability) return false;
  if (prev.capabilitySelectionSubmitting !== next.capabilitySelectionSubmitting) return false;
  if (prev.modelGeneralQuestion !== next.modelGeneralQuestion) return false;
  if (prev.onRequestModelGeneral !== next.onRequestModelGeneral) return false;
  if (prev.modelGeneralSubmitting !== next.modelGeneralSubmitting) return false;
  if (prev.kbFastAnswer?.status !== next.kbFastAnswer?.status) return false;
  if (prev.kbFastAnswer?.answerMode !== next.kbFastAnswer?.answerMode) return false;
  if (
    prev.kbFastAnswer?.selectedDocumentIds.join("\u0000")
    !== next.kbFastAnswer?.selectedDocumentIds.join("\u0000")
  ) return false;
  if (
    prev.kbFastAnswer?.selectedCollectionIds.join("\u0000")
    !== next.kbFastAnswer?.selectedCollectionIds.join("\u0000")
  ) return false;
  if (prev.kbFastAnswerQuestion !== next.kbFastAnswerQuestion) return false;
  if (prev.onKbAnswerAction !== next.onKbAnswerAction) return false;
  if (prev.kbAnswerActionDisabled !== next.kbAnswerActionDisabled) return false;
  if (prev.documentAnswerEnvelope !== next.documentAnswerEnvelope) return false;
  if (prev.composableEvidenceActionsEnvelope !== next.composableEvidenceActionsEnvelope) return false;
  if (prev.knowledgeGrounding !== next.knowledgeGrounding) return false;
  if (prev.artifactPanelOpen !== next.artifactPanelOpen) return false;
  if (prev.artifactPanelState.isOpen !== next.artifactPanelState.isOpen) return false;
  if (prev.artifactPanelState.panelKey !== next.artifactPanelState.panelKey) return false;
  if (prev.artifactPanelState.artifactId !== next.artifactPanelState.artifactId) return false;
  if (prev.artifactPanelState.livePreviewId !== next.artifactPanelState.livePreviewId) return false;
  if (prev.artifactPanelState.sourceRunId !== next.artifactPanelState.sourceRunId) return false;
  const prevPreview = prev.artifactPreviewByToolCallId || {};
  const nextPreview = next.artifactPreviewByToolCallId || {};
  if (prevPreview !== nextPreview) {
    const prevKeys = Object.keys(prevPreview);
    const nextKeys = Object.keys(nextPreview);
    if (prevKeys.length !== nextKeys.length) return false;
    for (const key of prevKeys) {
      const left = prevPreview[key];
      const right = nextPreview[key];
      if (!right) return false;
      if (left.previewId !== right.previewId) return false;
      if (left.status !== right.status) return false;
      if (left.canAutoOpen !== right.canAutoOpen) return false;
      if (left.artifactId !== right.artifactId) return false;
      if (left.lastSeq !== right.lastSeq) return false;
      if (left.lastGoodContent !== right.lastGoodContent) return false;
    }
  }
  // runProgressByToolCall: compare render-relevant event fields so warning/detail text updates rerender.
  const prevRP = prev.runProgressByToolCall;
  const nextRP = next.runProgressByToolCall;
  if (prevRP !== nextRP) {
    const prevKeys = Object.keys(prevRP || {});
    const nextKeys = Object.keys(nextRP || {});
    if (prevKeys.length !== nextKeys.length) return false;
    for (const k of prevKeys) {
      if (!nextRP || !(k in nextRP)) return false;
      if (runProgressRenderSignature(prevRP?.[k]) !== runProgressRenderSignature(nextRP?.[k])) return false;
    }
  }
  // Other props are stable refs (useCallback / useRef), only compare message
  const prevCreatedAt = normalizeMessageCreatedAt((prev.message as unknown as { createdAt?: unknown }).createdAt);
  const nextCreatedAt = normalizeMessageCreatedAt((next.message as unknown as { createdAt?: unknown }).createdAt);
  if ((prevCreatedAt?.getTime() ?? null) !== (nextCreatedAt?.getTime() ?? null)) return false;
  if (prev.message === next.message) return true;
  if (prev.message.id !== next.message.id) return false;

  const prevParts = prev.message.parts || [];
  const nextParts = next.message.parts || [];
  if (prevParts.length !== nextParts.length) return false;

  // Compare all parts for render-critical changes
  for (let i = 0; i < prevParts.length; i++) {
    const pp = prevParts[i];
    const np = nextParts[i];
    if (pp.type !== np.type) return false;
    if (pp.type === "text" && np.type === "text") {
      if (pp.text !== np.text) return false;
    }
    if (pp.type === "tool-invocation" && np.type === "tool-invocation"
        && "toolInvocation" in pp && "toolInvocation" in np) {
      const prevInv = pp.toolInvocation as {
        state?: string;
        toolCallId?: string;
        toolName?: string;
        result?: unknown;
      } | undefined;
      const nextInv = np.toolInvocation as {
        state?: string;
        toolCallId?: string;
        toolName?: string;
        result?: unknown;
      } | undefined;
      if (prevInv?.state !== nextInv?.state) return false;
      if (prevInv?.toolCallId !== nextInv?.toolCallId) return false;
      if (prevInv?.toolName !== nextInv?.toolName) return false;
      if (prevInv?.result !== nextInv?.result) return false;
    }
  }

  // Fallback content field
  if (prev.message.content !== next.message.content) return false;

  // Streaming cursor state
  if (prev.isStreaming !== next.isStreaming) return false;

  return true;
});

// ─── Tool Invocation Card ───────────────────────────────────────────

export const ToolInvocationCard = React.memo(function ToolInvocationCard({
  inv,
  chatStopped,
  onOpenArtifact,
  autoOpenedRef,
  hydratedRef,
  runProgress,
  defaultAgentResultPromoted = false,
  defaultAgentActivityCompact = false,
  onSelectCapability,
  onDeclineCapability,
  chatStatus = "ready",
  capabilitySelectionSubmitting = false,
  sessionId,
  taskRoute = false,
}: {
  inv: {
    toolCallId: string;
    toolName: string;
    args: Record<string, unknown>;
    state: string;
    result?: unknown;
  };
  chatStopped?: boolean;
  onOpenArtifact?: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void;
  autoOpenedRef?: React.RefObject<Set<string>>;
  hydratedRef?: React.RefObject<boolean>;
  runProgress?: RunProgressState;
  taskRoute?: boolean;
  defaultAgentResultPromoted?: boolean;
  defaultAgentActivityCompact?: boolean;
  onSelectCapability?: CapabilitySelectionHandler;
  onDeclineCapability?: (selectionSourceTurnId: string) => void;
  chatStatus?: string;
  capabilitySelectionSubmitting?: boolean;
  sessionId: string;
}) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  // Track if this tool was ever in a "running" state (not result)
  // so we can detect user-initiated stop (chatStopped becomes true after streaming)
  const wasRunningRef = React.useRef(false);
  if (inv.state !== "result" && !chatStopped) {
    wasRunningRef.current = true;
  }
  // Keep derivation behind a pure helper so run-progress.test.ts can cover
  // the refresh-with-terminal-run case without booting a DOM.
  const isComplete = isToolInvocationComplete({
    invocationState: inv.state,
    chatStopped: !!chatStopped,
    wasRunning: wasRunningRef.current,
    runProgress,
  });
  const resultText = useMemo(() => {
    if (!inv.result) return "";
    if (typeof inv.result === "string") return inv.result;
    return JSON.stringify(inv.result, null, 2);
  }, [inv.result]);

  // Parse result to check if it's structured data
  const parsedResult = useMemo(() => parseRunSkillResult(inv.result), [inv.result]);
  const storedHtmlArtifact = isStoredHtmlArtifact(parsedResult?.inline_artifact)
    ? parsedResult.inline_artifact
    : null;
  const formattedOutput = typeof parsedResult?.output === "string" ? parsedResult.output : null;
  const formattedOutputType = getRunSkillOutputDisplayType(parsedResult);
  const resultWarnings = parsedResult?.warnings ?? [];
  const resultArtifacts = parsedResult?.artifacts ?? [];
  const resultRunId = parsedResult?.run_id ?? null;
  const runSkillKnowledgeGrounding = parsedResult?.knowledge_grounding;
  const runSkillKnowledgeSourceOwner = inv.toolName === "run_skill"
    ? runSkillResultKnowledgeSourceOwner(parsedResult)
    : null;
  const canSaveArtifacts = user?.role === "admin" || user?.role === "member";
  const panelData = useMemo(
    () => buildRunSkillPanelData(parsedResult, inv.toolCallId),
    [parsedResult, inv.toolCallId],
  );
  const defaultAgentRichPanelData = useMemo(
    () => inv.toolName === "default_agent" ? buildDefaultAgentRichPanelData(parsedResult, inv.toolCallId) : null,
    [inv.toolName, parsedResult, inv.toolCallId],
  );
  const defaultAgentPanelData = defaultAgentRichPanelData || panelData;
  const actionRunId = resultRunId || panelData?.storedArtifact?.runId || null;
  const { isSaved, isSaving, saveArtifact } = useSavedArtifacts(canSaveArtifacts ? actionRunId : null);
  const progressEvents = runProgress?.events ?? [];
  const capabilitySelection = useMemo(
    () => {
      const activity = buildAgentActivityView(runProgress, { isComplete });
      return activity.awaitingUserSelection ? activity.selection : undefined;
    },
    [isComplete, runProgress],
  );
  const lastProgress = progressEvents.length > 0 ? progressEvents[progressEvents.length - 1] : null;
  const defaultAgentArtifacts = useMemo(() => {
    if (resultArtifacts.length > 0) return resultArtifacts;
    if (!panelData?.storedArtifact) return [];
    return [{
      name: panelData.storedArtifact.filename,
      path: panelData.storedArtifact.filename,
      size_bytes: parsedResult?.inline_artifact?.size_bytes,
    }];
  }, [panelData, parsedResult?.inline_artifact?.size_bytes, resultArtifacts]);
  const richPanelArtifactPath = richArtifactPrimaryPath(defaultAgentRichPanelData?.richArtifact);
  const defaultAgentActionSlot = inv.toolName === "default_agent"
    && isComplete
    && ((actionRunId && defaultAgentArtifacts.length > 0) || (defaultAgentPanelData && onOpenArtifact))
    ? (
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        {actionRunId && defaultAgentArtifacts.length > 0 ? (
          defaultAgentArtifacts.map((artifact, i) => {
            const filePath = artifact.path || artifact.name;
            const opensRichPanel = !!defaultAgentRichPanelData?.richArtifact
              && !!onOpenArtifact
              && !!richPanelArtifactPath
              && richArtifactPathsMatch(filePath, richPanelArtifactPath);
            const normalizedFilePath = normalizeRichArtifactPath(filePath);
            const actionFilePath = normalizedFilePath || filePath;
            return (
              <React.Fragment key={`${filePath}-${i}`}>
                <Button
                  variant="secondary"
                  size="sm"
                  className="min-w-0 max-w-full rounded-full bg-surface-subtle/80 text-xs shadow-none hover:bg-surface-subtle"
                  data-testid={opensRichPanel ? "rich-artifact-action-chip" : "chat-artifact-file-chip"}
                  data-rich-artifact-surface={opensRichPanel ? defaultAgentRichPanelData?.richArtifact?.artifactType : undefined}
                  data-rich-artifact-target-renderer={opensRichPanel ? defaultAgentRichPanelData?.richArtifact?.renderer : undefined}
                  data-rich-artifact-path={opensRichPanel ? normalizedFilePath : undefined}
                  data-rich-artifact-title={opensRichPanel ? defaultAgentRichPanelData?.richArtifact?.title : undefined}
                  onClick={() => {
                    if (opensRichPanel && defaultAgentRichPanelData && onOpenArtifact) {
                      onOpenArtifact(defaultAgentRichPanelData);
                      return;
                    }
                    downloadChatArtifact(actionRunId, actionFilePath, artifact.name).catch(
                      (err: unknown) => toast.error(err instanceof Error ? err.message : "下载失败，您可能没有权限访问此文件"),
                    );
                  }}
                >
                  {opensRichPanel ? (
                    <PanelRightOpen className="mr-1.5 h-3.5 w-3.5 shrink-0" />
                  ) : (
                    <FileText className="mr-1.5 h-3.5 w-3.5 shrink-0" />
                  )}
                  <span className="min-w-0 truncate">{opensRichPanel ? defaultAgentRichPanelData?.richArtifact?.title || artifact.name : artifact.name}</span>
                  {artifact.size_bytes ? (
                    <span className="ml-1 shrink-0">{opensRichPanel ? richArtifactChipSuffix(defaultAgentRichPanelData?.richArtifact) : `(${formatArtifactSize(artifact.size_bytes)})`}</span>
                  ) : null}
                </Button>
                {canSaveArtifacts ? (
                  <Button
                    variant="secondary"
                    size="sm"
                    className="rounded-full bg-surface-subtle/80 text-xs shadow-none hover:bg-surface-subtle"
                    disabled={isSaving(actionFilePath)}
                    onClick={() => {
                      void saveArtifact(actionFilePath, artifact.name)
                        .then((result) => {
                          toast.success(result.already_saved ? "已在资料库中" : "已保存到资料库");
                        })
                        .catch((err: unknown) => {
                          toast.error(err instanceof Error ? err.message : "保存失败");
                        });
                    }}
                  >
                    {isSaving(actionFilePath) ? (
                      <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                    ) : isSaved(actionFilePath) ? (
                      <Check className="mr-1.5 h-3.5 w-3.5" />
                    ) : (
                      <FolderPlus className="mr-1.5 h-3.5 w-3.5" />
                    )}
                    {isSaving(actionFilePath)
                      ? "保存中"
                      : isSaved(actionFilePath)
                        ? "已保存"
                        : "保存到资料库"}
                  </Button>
                ) : null}
              </React.Fragment>
            );
          })
        ) : null}
        {defaultAgentPanelData && onOpenArtifact ? (
          <Button
            variant="link"
            size="sm"
            className="h-auto p-0 text-xs text-primary hover:text-primary"
            onClick={() => onOpenArtifact(defaultAgentPanelData)}
          >
            在面板中打开
          </Button>
        ) : null}
      </div>
    ) : null;
  const capabilitySelectionActionSlot = inv.toolName === "default_agent" && capabilitySelection ? (
    <SkillRecommendationCards
      selection={capabilitySelection}
      chatStatus={chatStatus}
      submitting={capabilitySelectionSubmitting}
      onSelectCapability={onSelectCapability}
      onDeclineCapability={onDeclineCapability}
    />
  ) : null;

  // Auto-open artifact panel for run_skill result
  // Skip during initial hydration (history replay) to avoid panel hijacking
  useEffect(() => {
    if (!hydratedRef?.current) return; // still in initial render — history replay
    if (inv.toolName !== "run_skill" || inv.state !== "result" || !onOpenArtifact) return;
    if (autoOpenedRef?.current?.has(inv.toolCallId)) return;
    if (openRunSkillArtifact(parsedResult, inv.toolCallId, onOpenArtifact)) {
      autoOpenedRef?.current?.add(inv.toolCallId);
    }
  }, [inv.state, inv.toolName, inv.toolCallId, parsedResult, onOpenArtifact, autoOpenedRef, hydratedRef]);

  if (inv.toolName === "default_agent" && isSourceQaInvocation(inv)) {
    let sourceResult: any = inv.result;
    if (typeof sourceResult === "string") {try {sourceResult = JSON.parse(sourceResult);} catch {sourceResult = null;}}
    return <AgentActivityCard mode="source_qa" toolCallId={inv.toolCallId} isComplete={isComplete}
      sourceQaHasSources={Boolean(sourceResult?.source_ids?.length || Object.keys(sourceResult?.sourceQa?.sources ?? {}).length)}
      runProgress={{runId: runProgress?.runId || sourceResult?.run_id || inv.toolCallId,
        events: runProgress?.events?.length ? runProgress.events : sourceResult?.events || [],
        status: sourceResult?.status || runProgress?.status || "running"}} />;
  }
  if (inv.toolName === "default_agent") {
    return (
      <AgentActivityCard
        runProgress={runProgress}
        taskRoute={taskRoute}
        isComplete={isComplete}
        toolCallId={inv.toolCallId}
        actionSlot={defaultAgentResultPromoted ? null : capabilitySelectionActionSlot || defaultAgentActionSlot}
        onRetryDelivery={(childRunId) => retryChildArtifactDelivery(sessionId, childRunId)
          .then((result) => {
            toast.success(result.already_delivered ? "文件已在当前会话中" : "文件交付已恢复");
            // The historical ToolReceipt remains immutable. Reload the same
            // Chat so its server-side message/artifact association and
            // recovery event become the new authoritative UI projection.
            window.location.reload();
            return result;
          })
          .catch((error: unknown) => {
            toast.error(error instanceof Error ? error.message : "文件交付重试失败");
            throw error;
          })}
      />
    );
  }

  const toolLabel = TOOL_DISPLAY_NAMES[inv.toolName] || "处理请求";
  // "Post-cancel remnant" badge: a tool_result that arrived after the
  // user Stop'd the run. Worker kept executing (we don't interrupt —
  // see plan §4.3) so the result is technically valid data, but the
  // run's terminal state is cancelled. We show everything, just tagged.
  const isPostCancelRemnant = inv.toolName === "run_skill"
    && runProgress?.status === "cancelled";

  // Determine if this is a run_skill result with formatted output
  const isRunSkillFormatted = inv.toolName === "run_skill" && isComplete && !!formattedOutput && !!formattedOutputType;
  const isRunSkillStoredHtml = inv.toolName === "run_skill" && isComplete && !!storedHtmlArtifact;
  const showActionStrip = inv.toolName === "run_skill"
    && isComplete
    && ((resultArtifacts.length > 0 && !!resultRunId) || !!panelData);

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <div className="mt-3 overflow-hidden rounded-[18px] bg-surface-subtle/60" data-tool-call-id={inv.toolCallId}>
        <CollapsibleTrigger className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-muted-foreground transition-colors hover:bg-background/50">
          {isComplete ? (
            <span className="text-success-fg">&#10003;</span>
          ) : (
            <span className="animate-spin">&#9696;</span>
          )}
          <span className="font-medium text-foreground">{toolLabel}</span>
          {isPostCancelRemnant ? (
            <Badge
              variant="outline"
              className="text-[10px] h-4 px-1 border-faint text-muted-foreground"
              title="该结果在用户取消执行后返回;底层工具继续运行至完成,结果仍被保留"
            >
              已取消后返回
            </Badge>
          ) : null}
          {isRunSkillStoredHtml || isRunSkillFormatted ? (
            <Badge variant="secondary" className="text-[10px] h-4 px-1">
              {parsedResult?.skill_name}
            </Badge>
          ) : !isComplete && <span>进行中</span>}
          <span className="ml-auto text-muted-foreground">
            {open ? "▾" : "▸"}
          </span>
        </CollapsibleTrigger>
        {showActionStrip ? (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-3 pb-2">
            {resultRunId && resultArtifacts.length > 0 ? (
              resultArtifacts.map((artifact, i) => (
                <React.Fragment key={`${artifact.path || artifact.name}-${i}`}>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="rounded-full bg-surface-subtle/80 text-xs shadow-none hover:bg-surface-subtle"
                    onClick={() => {
                      const filePath = artifact.path || artifact.name;
                      downloadChatArtifact(resultRunId, filePath, artifact.name).catch(
                        (err: unknown) => toast.error(err instanceof Error ? err.message : "下载失败，您可能没有权限访问此文件"),
                      );
                    }}
                  >
                    <FileText className="mr-1.5 h-3.5 w-3.5" />
                    {artifact.name}
                    {artifact.size_bytes ? ` (${formatArtifactSize(artifact.size_bytes)})` : ""}
                  </Button>
                  {canSaveArtifacts ? (
                    <Button
                      variant="secondary"
                      size="sm"
                      className="rounded-full bg-surface-subtle/80 text-xs shadow-none hover:bg-surface-subtle"
                      disabled={isSaving(artifact.path || artifact.name)}
                      onClick={() => {
                        const filePath = artifact.path || artifact.name;
                        void saveArtifact(filePath, artifact.name)
                          .then((result) => {
                            toast.success(result.already_saved ? "已在资料库中" : "已保存到资料库");
                          })
                          .catch((err: unknown) => {
                            toast.error(err instanceof Error ? err.message : "保存失败");
                          });
                      }}
                    >
                      {isSaving(artifact.path || artifact.name) ? (
                        <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                      ) : isSaved(artifact.path || artifact.name) ? (
                        <Check className="mr-1.5 h-3.5 w-3.5" />
                      ) : (
                        <FolderPlus className="mr-1.5 h-3.5 w-3.5" />
                      )}
                      {isSaving(artifact.path || artifact.name)
                        ? "保存中"
                        : isSaved(artifact.path || artifact.name)
                          ? "已保存"
                          : "保存到资料库"}
                    </Button>
                  ) : null}
                </React.Fragment>
              ))
            ) : null}
            {panelData && onOpenArtifact ? (
              <Button
                variant="link"
                size="sm"
                className="h-auto p-0 text-xs text-primary hover:text-primary"
                onClick={() => onOpenArtifact(panelData)}
              >
                在面板中打开
              </Button>
            ) : null}
          </div>
        ) : null}
        {isComplete && inv.toolName === "run_skill" && resultRunId ? (
          <div className="mx-3 mb-3 text-xs"><a className="text-primary underline" href={skillRunDetailHref(resultRunId, window.location.pathname + window.location.search)}>查看运行详情</a></div>
        ) : null}
        {isComplete && isRunSkillFormatted ? (
          <div className="mx-3 mb-3 rounded-[14px] bg-background/55 px-3 py-3">
            {formattedOutputType === "markdown" ? (
              <MarkdownRenderer content={formattedOutput ?? ""} />
            ) : formattedOutputType === "text" ? (
              <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words text-sm leading-6 text-foreground">
                {formattedOutput ?? ""}
              </pre>
            ) : (
              <p className="text-xs text-muted-foreground">HTML 文档，共 {formattedOutput?.length ?? 0} 字符</p>
            )}
            {resultWarnings.length > 0 ? (
              <div className="mt-2 text-[11px] text-warning-fg">
                {resultWarnings.map((w: string, i: number) => (
                  <div key={i}>⚠ {w}</div>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}
        {isComplete && isRunSkillStoredHtml ? (
          <div className="mx-3 mb-3 rounded-[14px] bg-background/55 px-3 py-3">
            <p className="whitespace-pre-wrap text-xs text-muted-foreground">
              {storedHtmlArtifact?.summary || parsedResult?.output || "已生成网页文件"}
            </p>
            {resultWarnings.length > 0 ? (
              <div className="mt-2 text-[11px] text-warning-fg">
                {resultWarnings.map((w: string, i: number) => (
                  <div key={i}>⚠ {w}</div>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}
        {isComplete && (isRunSkillFormatted || isRunSkillStoredHtml) && runSkillKnowledgeGrounding && runSkillKnowledgeSourceOwner ? (
          <div className="mx-3 mb-3 pt-3 border-t border-border/50">
            <AnswerSourcesWithPreview grounding={runSkillKnowledgeGrounding} owner={runSkillKnowledgeSourceOwner} />
          </div>
        ) : null}
        <CollapsibleContent>
          <div className="mx-3 mb-3 max-h-60 overflow-auto rounded-[14px] bg-background/55 px-3 py-2 text-xs">
            {isComplete && parsedResult && Array.isArray(parsedResult.results) && <KBSearchResults results={parsedResult.results} />}
            {!isComplete && <span className="text-muted-foreground">进行中</span>}
            <AdminTechnicalDetails>{() => <div className="space-y-2">
              <p>{inv.toolName}</p>
              {lastProgress?.event_type && <p>{lastProgress.event_type}</p>}
              {inv.args && Object.keys(inv.args).length > 0 && <CodeArtifact code={JSON.stringify(inv.args, null, 2)} language="json" />}
              {progressEvents.length > 0 && <RunProgressList events={progressEvents} />}
              {isComplete && !isRunSkillStoredHtml && !isRunSkillFormatted && !Array.isArray(parsedResult?.results)
                && <CodeArtifact code={resultText} language="json" showOpenInPanel={!!onOpenArtifact} onOpenInPanel={onOpenArtifact} />}
            </div>}</AdminTechnicalDetails>
          </div>
        </CollapsibleContent>
      </div>
    </Collapsible>
  );
}, (prev, next) => {
  return (
    prev.inv.toolCallId === next.inv.toolCallId &&
    prev.inv.state === next.inv.state &&
    prev.inv.result === next.inv.result &&
    prev.inv.args === next.inv.args &&
    prev.onOpenArtifact === next.onOpenArtifact &&
    prev.runProgress === next.runProgress &&
    prev.taskRoute === next.taskRoute &&
    prev.defaultAgentResultPromoted === next.defaultAgentResultPromoted &&
    prev.defaultAgentActivityCompact === next.defaultAgentActivityCompact
  );
});

const TOOL_DISPLAY_NAMES: Record<string, string> = {
  search_knowledge_base: "搜索知识库",
  list_review_skills: "查找能力",
  run_skill: "使用能力",
  default_agent: "AI 助手",
};

// ─── KB Search Results Display ──────────────────────────────────────

function KBSearchResults({
  results,
}: {
  results: Array<{
    doc_title?: string;
    page_no?: number;
    content?: string;
    score?: number;
  }>;
}) {
  return (
    <div className="space-y-2">
      {results.map((r, i) => (
        <div
          key={i}
          className="rounded-[14px] bg-surface-subtle/80 p-2.5"
        >
          <div className="flex items-center gap-2 mb-1">
            <span className="font-medium text-foreground">
              {r.doc_title || "文档"}
            </span>
            {r.page_no != null && (
              <Badge variant="outline" className="text-[10px] h-4 px-1">
                P{r.page_no}
              </Badge>
            )}
            {r.score != null && (
              <span className="ml-auto text-[10px] text-muted-foreground">
                {(r.score * 100).toFixed(0)}%
              </span>
            )}
          </div>
          <p className="line-clamp-3 text-muted-foreground">{r.content}</p>
        </div>
      ))}
    </div>
  );
}

// ─── Copy button ────────────────────────────────────────────────────

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
      toast.error("复制回复失败，请重试或手动选中文字复制");
    }
  }, [text]);

  return (
    <Button
      variant="ghost"
      size="sm"
      className="h-7 w-7 rounded-full p-0 text-muted-foreground hover:bg-surface-subtle hover:text-foreground"
      onClick={handleCopy}
      title="复制"
      aria-label={copied ? "已复制回复" : "复制回复"}
    >
      {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
    </Button>
  );
}
