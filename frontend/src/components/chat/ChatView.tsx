"use client";
import { skillRunDetailHref } from "@/lib/skill-studio-navigation";

import { isChatSubmitKey } from "@/lib/chat-submit-key";

import React, { useEffect, useState, useRef, useCallback, useMemo, useImperativeHandle, forwardRef } from "react";
import { useChatSearchLocator } from "@/components/search/useChatSearchLocator";
import { useRouter } from "next/navigation";
import { saveEvidenceSearchDraft } from "@/lib/evidence-search-draft";
import { useChat, type Message } from "@ai-sdk/react";
import {
  Brain,
  Check,
  Copy,
  FileText,
  FileSearch,
  FolderPlus,
  Loader2,
  MessageSquare,
  PanelRightOpen,
  Pencil,
  RotateCcw,
  SlidersHorizontal,
} from "lucide-react";
import { SourceQaModeControl } from "@/components/chat/SourceQaModeControl";
import { ControlledOutputModeControl } from "@/components/chat/ControlledOutputModeControl";
import { SourceQaSources, isSourceQaInvocation } from "@/components/chat/SourceQaSources";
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
  capabilitySelectionCandidateLabel,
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
import { KnowledgeSourceDrawer } from "@/components/chat/KnowledgeSourceDrawer";
import {
  ANSWER_REVEAL_HOLD_MS,
  REVEAL_DURATION_MS,
  revealDurationMsFor,
  splitRevealSegments,
} from "@/components/chat/reveal-text";
import { PiChatExecutionRail } from "@/components/chat/PiChatExecutionRail";
import { MessageBlockRenderer } from "@/components/chat/MessageBlockRenderer";
import { RunProgressList } from "@/components/chat/RunProgress";
import { useArtifactPanel } from "@/components/chat/useArtifactPanel";
import { PatientRecordChat } from "./PatientRecordChat";
import { PatientRecordPicker } from "./PatientRecordPicker";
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
import { SkillContextBadge } from "@/components/chat/SkillContextBadge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  getChatSession,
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
import { dispatchChatSessionListInvalidated, dispatchChatSessionUpdated } from "@/components/chat/chat-session-events";
import { ComposableEvidenceActions, DocumentGroundedAnswerCard, reviewedComposableAnswerBody } from "@/components/chat/DocumentGroundedAnswer";
import {
  composableEvidenceActionsEnvelopeFromMessage,
  documentAnswerEnvelopeFromMessage,
  documentAnswerEnvelopeFromDataPart,
  type DocumentAnswerEnvelope,
  type DocumentInteractionMode,
} from "@/lib/document-grounded-chat";
import { AnswerSourcesWithPreview } from "@/components/knowledge-sources/AnswerSourcesWithPreview";
import { AnswerSourceWorkspace } from "@/components/knowledge-sources/AnswerSourceWorkspace";
import { KnowledgeSourcePreviewDialog } from "@/components/knowledge-sources/KnowledgeSourcePreviewDialog";
import { chatKnowledgeSourceOwner, runSkillResultKnowledgeSourceOwner, type KnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import {
  bindLiveKnowledgeGrounding,
  boundKnowledgeGroundingFromMessage,
  knowledgeSourceForRef,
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
      <PiChatExecutionRail
        activity={runProgressByToolCall[toolCallId]?.activity}
        pendingKind={requestUsesDirectEndpoint ? "kb_fast_answer" : requestIsTask ? "task" : undefined}
        pendingProgress={requestUsesDirectEndpoint ? kbFastProgress : undefined}
        onSelectRef={ignoreKnowledgeSourceSelection}
      />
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

/** 「最后一轮的开头」= 最后一条**用户消息**所在的那一行（没有用户消息时退回助手行）。
    用户口径（2026-09-26）：
      ① 打开历史会话时"它会自动往上滚到答案开始的地方，我希望他再往上滚一下，就是把用户发的消息也展示出来"；
      ② 发消息时"这一轮的跟随目标从底部改成这一轮的开头"（好让收起的思考标题留在视口里）。
    两件事是同一个锚点，所以共用这一处。 */
function lastTurnStartAnchor(el: HTMLElement): HTMLElement | null {
  const userRows = el.querySelectorAll<HTMLElement>('[data-user-turn-root="true"]');
  const lastUser = userRows[userRows.length - 1];
  if (lastUser) return lastUser;
  const turnRoots = el.querySelectorAll<HTMLElement>('[data-assistant-turn-root="true"]');
  return turnRoots[turnRoots.length - 1] || null;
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

export const KB_FAST_BETA_SCOPE_NOTICE =
  "适合正文类知识查询；复杂表格、完整目录、孤立脚注和多阶段研究可能只能提供部分结果。";

export const KB_FAST_BETA_SOURCE_ENTRY_LABEL = "查看相关原文";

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
      message.id === currentUserMessageId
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
  const [patientPicker, setPatientPicker] = useState(false);
  const documentMode = documentInteractionMode !== "none";
  const isKnowledgeQuery = session.session_type === "knowledge_query";
  const kbFastAnswerEnabled = isKbFastAnswerEnabled();
  const scrollRef = useRef<HTMLDivElement>(null);
  const shouldFollowScrollRef = useRef(true);
  // 标记"这次滚动是我们自己钉底造成的"，用来把它和用户滚动区分开：
  // 否则内容一变大、我们钉底前一瞬间的间距超过阈值，scroll 处理函数就会误判成"用户离开了底部"，
  // 跟随随即永久失效（实测表现为页面停在离底部 171px 处不动）。
  const programmaticScrollRef = useRef(false);
  // UI 优化：进入已有会话时先落一次"最后一轮的开头"（见下面的自动滚动 effect），只做一次。
  const initialLandingDoneRef = useRef(false);
  // 历史落位的"跟住"开关：懒加载的「引用文献」摘要块会在落位之后继续长高，把落位点推下去。
  // 开着的时候，内容一变高就重新落一次；用户自己滚过、或这一轮开始实时生成，就关掉。
  const historyLandingArmedRef = useRef(false);
  // 用户"自己滚过"的标记（区别于我们程序化滚动）：落位跟随时看到它就停手，绝不跟用户抢。
  const userScrolledRef = useRef(false);
  // "最后一条消息的身份"（id:role）。用户口径（2026-09-26）：生成期间不要自动往下滚 ——
  // 用它把"新消息出现（要落底）"和"同一条消息在流式增长（不要动屏幕）"分开。
  const lastScrollStampRef = useRef("");
  // 「回复跟随」的窗口截止时间（毫秒时间戳）。用户口径（2026-09-29）："模型发消息回复屏幕追随，
  // 屏幕跟随回复往下滚动"。生成中窗口=无限；跑完之后正文是假流式显现，窗口延长到显现真正结束。
  // 窗口之外的"长高"（用户自己展开思考卡、历史懒加载的引用文献）一律不动滚动条。
  const followUntilRef = useRef(0);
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
  const [kbFastProgress, setKbAnswerProgress] = useState<KbAnswerProgress | null>(null);
  const [controlledOutputMode, setControlledOutputMode] = useState<"excerpt" | "explanation">(
    process.env.NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED === "true"
      ? "explanation"
      : "excerpt",
  );
  const [activeRequestTransport, setActiveRequestTransport] = useState<ChatRequestTransport | null>(null);
  // A request carrying a capability or files goes through task handling, not answer verification.
  const [activeRequestTaskRoute, setActiveRequestTaskRoute] = useState(false);
  const activeRequestTransportRef = useRef<ChatRequestTransport | null>(null);
  const evidenceFirstRequestActiveRef = useRef(false);
  const chatDataLengthRef = useRef(0);
  const kbFastProgressDataCursorRef = useRef(0);
  const beginActiveRequest = useCallback((
    transport: ChatRequestTransport,
    answerMode?: KbAnswerMode | null,
    taskRoute = false,
  ) => {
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
  // UI 优化（本地·假流式）：Python 侧过闸后正文是整段到达的，这里只记录"这一轮什么时候
  // 结束"，由展示层按时间把已到手的完整正文分块显示。放在 ChatView 而不是每条消息内部，
  // 是因为流式消息随后会被落库消息替换（id 变化、组件重挂载），起点必须跨这次替换保持一致，
  // 否则动画会从头重播。刷新、历史加载、失败一律保持 null（整段直接显示）。
  // 实现说明（2026-09-29）：起点本身用 ref 在**渲染期**算（见下面 deriveAnswerRevealStartedAt 处），
  // 不用 state —— 起点必须在"正文到位的那一帧"就定下来，走 state + effect 会先按全文画一帧
  // 再被空档盖掉，肉眼就是"闪一下全文"。 `messageId` 用来保证一条消息只定一次起点。
  const answerRevealAnchorRef = useRef<{ messageId: string; startedAt: number } | null>(null);
  // 本次挂载里是否真的跑过一轮：只有跑过的会话才播"假流式"，历史加载/刷新一律不播
  // （原来这个判断是 `answerRevealStartedAt === null`，状态改 ref 后由它兜底）。
  const sawLiveTurnRef = useRef(false);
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
  const [includeLabelLibrary, setIncludeLabelLibrary] = useState<boolean | undefined>(initialSubmission?.includeLabelLibrary);
  useEffect(() => { setIncludeLabelLibrary(initialSubmission?.includeLabelLibrary); }, [sessionId]);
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
  const normalizedInitialRunProgress = useMemo(
    () => normalizeRunProgressByToolCall(initialRunProgressByToolCall),
    [initialRunProgressByToolCall],
  );
  const [runProgressByToolCall, setRunProgressByToolCall] = useState<Record<string, RunProgressState>>(normalizedInitialRunProgress);
  const [lifecycleBusy, setLifecycleBusy] = useState(false);
  const [modelLocked, setModelLocked] = useState(modelSelectionLocked);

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
    accepted: boolean;
    failed: boolean;
  } | null>(null);
  const composerRetryMessageRef = useRef<{ id: string; content: string } | null>(null);

  useEffect(() => {
    setRunProgressByToolCall(normalizedInitialRunProgress);
  }, [normalizedInitialRunProgress]);

  const currentModel = session.model_name
    || models.find((m) => m.default)?.id
    || models[0]?.id
    || "";
  const groundedExtractionSkill = useMemo(
    () => skills.find((skill) => (
      skill.status === "published"
      && (
        skill.capability_family === "grounded_structure_extract"
        || skill.output_object_types?.includes("grounded_fact_set/v1")
        || skill.tags?.some((tag) => ["grounded-structure-extract", "结构化事实抽取"].includes(String(tag)))
      )
    )) || null,
    [skills],
  );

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
  const [menuSkill, setMenuSkill] = useState<{ id: string; prefix: string } | null>(null);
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
      if (typeof selectionBody.retry_source_message_id === "string") {
        body.retry_source_message_id = selectionBody.retry_source_message_id;
        body.client_message_id = selectionBody.client_message_id;
      }
      if (selectionBody.capability_selection_decision === "native"
        && typeof selectionBody.selection_source_turn_id === "string") {
        body.selection_source_turn_id = selectionBody.selection_source_turn_id;
        body.capability_selection_decision = "native";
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
      if (requestedSkillId || body.capability_selection_decision === "native" || uploadedIds.length || session.default_skill_id || controlledEvidence) {
        if (body.source_qa_mode !== undefined) body.source_qa_mode = "enhanced";
      }
      if (body.source_qa_mode === "source_qa") {
        body.selected_document_ids = activeKbScope.selectedDocumentIds;
        body.selected_collection_ids = activeKbScope.selectedCollectionIds;
        if (includeLabelLibrary !== undefined) body.include_label_library = includeLabelLibrary;
      }
      return body;
    },
    onFinish: (message, options) => {
      if (options.finishReason === "error") {
        setStreamError(streamErrorBanner(message));
      }
      finishActiveRequest(options.finishReason === "error" ? "error" : "success");
    },
    onResponse: (response) => {
      if (response.ok) {
        composerRetryMessageRef.current = null;
        const submission = composerSubmissionRef.current;
        if (submission) {
          submission.accepted = true;
          if (composerInputRef.current === submission.draft) setInput("");
          setMenuSkill((selected) => selected?.id === submission.requestedSkillId ? null : selected);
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
      if (composerSubmissionRef.current) composerSubmissionRef.current.failed = true;
      setStreamError(chatRuntimeErrorMessage(err, "网络错误，请重试"));
      finishActiveRequest("error");
    },
  });
  composerInputRef.current = input;
  chatDataLengthRef.current = Array.isArray(data) ? data.length : 0;

  const startInitialSubmission = useCallback(() => {
    const pending = initialSubmissionRef.current;
    if (!pending || initialSubmissionStartedRef.current === pending.submissionId) {
      return;
    }

    initialSubmissionStartedRef.current = pending.submissionId;
    setStreamError(null);
    shouldFollowScrollRef.current = true;
    beginActiveRequest(configuredRequestTransport, pending.answerMode,
      Boolean(pending.requestedSkillId || pending.files.length || pending.referencedFiles.length));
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
  }, [append, beginActiveRequest, configuredRequestTransport]);

  useEffect(() => {
    startInitialSubmission();
  }, [startInitialSubmission]);

  const initialDraftAppliedRef = useRef(false);
  useEffect(() => {
    if (initialDraftAppliedRef.current || !initialDraft?.trim()) return;
    initialDraftAppliedRef.current = true;
    setInput(initialDraft);
  }, [initialDraft, setInput]);

  // 「不满意？换增强模式重试」（原「用增强核验重新回答」）：用户口径（2026-09-26）"不手动发送啊，自动给他发送呗，那正好，
  // 这句提示也不需要了"。事件只带原问题 + 原资料范围；这里先切到增强核验并写入范围，
  // 等这次 state 落地后由下面的 effect 直接发起请求（不再预填输入框、不再需要用户确认）。
  const [pendingEnhance, setPendingEnhance] = useState<{id: string; question: string} | null>(null);
  useEffect(() => {
    const enhance = (event: Event) => {
      const detail = (event as CustomEvent).detail;
      if (detail?.sessionId !== sessionId || status === "submitted" || status === "streaming" || readOnly) return;
      if (typeof detail.question !== "string" || !detail.scope) return;
      setSourceQaMode("enhanced");
      setActiveKbScope({selectedDocumentIds: stableUniqueScopeIds(detail.scope.doc_ids || []), selectedCollectionIds: stableUniqueScopeIds(detail.scope.collection_ids || [])});
      setPendingEnhance({id: `enhance-${Date.now()}-${Math.random().toString(16).slice(2)}`, question: detail.question});
    };
    window.addEventListener("source-qa-enhance", enhance);
    return () => window.removeEventListener("source-qa-enhance", enhance);
  }, [sessionId, status, readOnly, setInput]);

  useEffect(() => {
    if (!pendingEnhance) return;
    if (status === "submitted" || status === "streaming" || readOnly) return;
    setPendingEnhance(null);
    setStreamError(null);
    shouldFollowScrollRef.current = true;
    // 第二个参数是 KbAnswerMode（"fast_answer" | "deep_agent" | "evidence_first"）；
    // 原来写的是 "enhanced" —— 那是**另一套枚举** sourceQaMode（"source_qa" | "enhanced"）的值，
    // 从上一行 setSourceQaMode("enhanced") 抄错了，next build 的类型检查会直接失败
    // （2026-09-27 重建 3000 镜像时暴露）。这里按"增强核验 = 证据优先"取 evidence_first。
    beginActiveRequest(configuredRequestTransport, "evidence_first");
    void append({id: pendingEnhance.id, role: "user", content: pendingEnhance.question});
  }, [pendingEnhance, status, readOnly, append, beginActiveRequest, configuredRequestTransport]);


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
  }, [append, beginActiveRequest, configuredRequestTransport, kbAnswerMode, router, setInput]);

  const declineCapability = useCallback((selectionSourceTurnId: string) => {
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
      !normalized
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
    if (statusRef.current !== "ready" || modelGeneralSubmittingRef.current) return;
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
    // 标明"这次是我们钉的"，免得被 handleMessageScroll 误判成用户意图（见上面 ref 的说明）。
    programmaticScrollRef.current = true;
    el.scrollTop = el.scrollHeight;
    shouldFollowScrollRef.current = true;
  }, []);

  /** 把「最后一轮的开头」（最后一条用户消息那行）落到线程顶部、留 8px。
      用户口径（2026-09-26）："把这一轮的跟随目标从底部改成这一轮的开头" ——
      原来新消息一律钉底，思考卡一收起（753px → 28px）就被顶出视口，看不到标题了；
      落到这一轮开头后，用户自己发的那条 + 下面的思考卡都留在视口里。
      拿不到锚点（空会话）时才退回钉底。 */
  const scrollToTurnStart = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    programmaticScrollRef.current = true;
    const anchor = lastTurnStartAnchor(el);
    if (!anchor) {
      scrollToBottom();
      return;
    }
    el.scrollTop = el.scrollTop + (anchor.getBoundingClientRect().top - el.getBoundingClientRect().top) - 8;
    shouldFollowScrollRef.current = true;
  }, [scrollToBottom]);

  const handleMessageScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (programmaticScrollRef.current) {
      // 我们刚把视图钉到底部造成的滚动，不代表用户意图，不能拿它覆盖跟随状态。
      programmaticScrollRef.current = false;
      return;
    }
    // 用户自己滚了：历史落位的"跟住"立刻停手（不跟用户抢滚动条）。
    userScrolledRef.current = true;
    // 用户滚到底部（8px 内）就恢复"新消息落位"，离开就不再跟随。生成期间没有任何自动跟随，
    // 所以这里只需要管"新消息要不要落位"这一件事。
    shouldFollowScrollRef.current = isNearScrollBottom(el, 8);
  }, []);

  // Auto-scroll only while the user is following the latest message. Polling a
  // running run_skill message refreshes `messages`; do not steal scroll when the
  // user has intentionally moved upward.
  //
  // UI 优化：进入一个已有会话时，原来会一路滚到最底部 —— 长答案进来先看到结尾，
  // 得自己往上翻。现在首次渲染改为落到**最后一条答案的开头**，并把"跟随"关掉：
  // 用户不动，视图就不动；一旦自己滚到底部（handleMessageScroll）或发了新消息，
  // 跟随照旧生效。正在流式生成的会话不走这条路，仍然是跟随最新输出。
  // 用户口径（2026-09-26）："大模型生成消息的时候，它不是屏幕会一直更到最新吗？你不要让它动了，
  // 就是他在发消息的时候，你屏幕就不要自动地往下滚动了" —— 所以：
  //   · **生成期间不跟随**：原来这里有个 ResizeObserver，内容一变高就把线程钉到底
  //     （"执行过程"卡片长高、正文分块长出来都会触发）→ 已删除；
  //   · 上面那个 effect 也只在**出现新消息**时落底一次（用"消息身份"挡掉流式内容更新），
  //     于是"发消息 / 新一轮开始"仍然会把视图带到新内容，之后的增长屏幕不动，用户自己滚。
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (!initialLandingDoneRef.current) {
      const isLive = status === "submitted" || status === "streaming";
      // 落位锚点 = 「最后一轮的开头」（最后一条用户消息那行）——
      // 用户口径（2026-09-26）："我重新点开一个历史会话，它会自动往上滚到答案开始的地方，
      // 我希望他再往上滚一下，就是把用户发的消息也展示出来"。
      const anchor = lastTurnStartAnchor(el);
      if (!isLive && anchor) {
        initialLandingDoneRef.current = true;
        programmaticScrollRef.current = true;
        el.scrollTop = el.scrollTop + (anchor.getBoundingClientRect().top - el.getBoundingClientRect().top) - 8;
        shouldFollowScrollRef.current = false;
        // 落位之后页面还会长高（上面的「引用文献」摘要是懒加载的，实测同一会话里把落位点
        // 又推下去 292 / 396 / 1135px，最坏那个会话用户消息被推到视口外），
        // 所以打开"跟住"开关，由下面的 ResizeObserver 在内容变高时重新落一次。
        userScrolledRef.current = false;
        historyLandingArmedRef.current = true;
        return;
      }
      // 消息还没到（首帧空列表）：不消费这个标志，等历史加载完再落位
      if (messages.length === 0) return;
      initialLandingDoneRef.current = true;
    }
    // 只有"最后一条消息换了"（新消息/新回合）才落位；同一条消息的内容在流式增长时不动屏幕。
    const last = messages[messages.length - 1];
    const stamp = last ? `${last.id}:${last.role}` : "";
    if (stamp === lastScrollStampRef.current) return;
    lastScrollStampRef.current = stamp;
    if (!shouldFollowScrollRef.current) return;
    // 用户口径（2026-09-26）：落到「这一轮的开头」（用户消息那行），不再一律钉底 ——
    // 否则思考卡一收起就被顶出视口，标题看不见。
    scrollToTurnStart();
  }, [messages, scrollToTurnStart, status]);

  // 假流式的起播时刻（用户口径 2026-09-29："思考过程收起后，回复延时出现"）。
  // 锚点是"正文到位的那一帧"：实测正文到位与思考卡收起是同一瞬间（差 ~80ms），而 onFinish
  // 在这之前，所以起点只能在这里算 —— 按 onFinish 起算的空档会被这段延迟吃掉。
  // 渲染期算（不用 state）是为了同一帧就进入空档：走 state+effect 会先按全文画一帧再被盖掉，
  // 肉眼就是"闪一下全文"。历史加载 / 刷新：本次挂载没跑过一轮 → 恒为 null → 整段直接显示。
  const revealLive = status === "submitted" || status === "streaming";
  const revealLatest = messages[messages.length - 1];
  if (revealLive) sawLiveTurnRef.current = true;
  if (
    sawLiveTurnRef.current
    && revealLatest
    && revealLatest.role === "assistant"
    && String(revealLatest.content ?? "").trim()
    && answerRevealAnchorRef.current?.messageId !== revealLatest.id
  ) {
    answerRevealAnchorRef.current = {
      messageId: revealLatest.id,
      startedAt: Date.now() + ANSWER_REVEAL_HOLD_MS,
    };
  }
  const answerRevealStartedAt = sawLiveTurnRef.current
    ? answerRevealAnchorRef.current?.startedAt ?? null
    : null;

  // 假流式显现的真实时长：段数与正文长度有关，可能超过 REVEAL_DURATION_MS 这个"声明上限"
  // （长答案按 40ms/段走，100 段 ≈ 3.9s）。跟随窗口按真实时长给，否则长回复会跟到一半就停。
  const revealDurationMs = useMemo(() => {
    if (answerRevealStartedAt === null) return REVEAL_DURATION_MS;
    const last = messages[messages.length - 1];
    const text = last && last.role === "assistant" ? String(last.content ?? "") : "";
    return Math.max(REVEAL_DURATION_MS, revealDurationMsFor(splitRevealSegments(text).length));
  }, [answerRevealStartedAt, messages]);

  useEffect(() => {
    if (status === "submitted" || status === "streaming") {
      followUntilRef.current = Number.POSITIVE_INFINITY;
      return;
    }
    followUntilRef.current = answerRevealStartedAt === null
      ? 0
      : answerRevealStartedAt + revealDurationMs + 250;
  }, [status, answerRevealStartedAt, revealDurationMs]);

  // 回复跟随（用户口径 2026-09-29）："模型发消息回复，屏幕追随，跟随回复往下滚动"。
  // 与 09-26 那次相反（那次是"生成期间不要自动往下滚"，于是把 ResizeObserver 删了），
  // 这里按新口径恢复，但加两道闸，免得重新变成跟用户抢滚动条：
  //   ① shouldFollowScrollRef：用户自己往上滚就停手，滚回底部自动恢复（handleMessageScroll 维护）；
  //   ② followUntilRef：只在"生成中／正文显现中"这个窗口里跟随；窗口外的长高
  //      （用户自己展开思考卡、历史懒加载的引用文献块）一律不碰滚动条。
  // ②必须覆盖显现阶段：正文是整轮跑完之后才整段到达的（那时 status 已经是 ready），
  // 用户看到的"回复往下滚"其实发生在假流式阶段 —— 只按 status 判断会正好在思考过程结束后停住。
  useEffect(() => {
    const el = scrollRef.current;
    const content = el?.firstElementChild;
    if (!el || !content || typeof ResizeObserver === "undefined") return undefined;
    const follow = () => {
      if (Date.now() > followUntilRef.current) return;
      if (!shouldFollowScrollRef.current) return;
      const next = el.scrollHeight - el.clientHeight;
      // 已经贴底就不动：少一次写入，也避免 programmaticScrollRef 一直挂着，
      // 反过来把用户"我要停止跟随"的那次滚动误当成程序化滚动吃掉。
      if (next - el.scrollTop < 1) return;
      programmaticScrollRef.current = true;
      el.scrollTop = next;
    };
    const observer = new ResizeObserver(follow);
    observer.observe(content);
    return () => observer.disconnect();
  }, [sessionId]);

  // 历史落位的"跟住"：打开已有会话落位之后，上方懒加载的内容（引用文献摘要块、表格、图片）
  // 还会继续长高，把落位点一路推下去。这里只在"已经落位且用户还没自己滚过"时，跟着重新落一次；
  // 一旦开始实时生成（提交/流式）就脱离，绝不跟生成抢滚动条。
  // 注：这不是上面那个"生成/显现期间跟随最新输出"的 ResizeObserver —— 它只在打开历史会话的这几秒里、
  // 且只把"最后一轮的开头"对准线程顶部，不做任何"跟随最新输出"。
  useEffect(() => {
    const el = scrollRef.current;
    const content = el?.firstElementChild;
    if (!el || !content || typeof ResizeObserver === "undefined") return undefined;
    if (status === "submitted" || status === "streaming") {
      historyLandingArmedRef.current = false;
      return undefined;
    }
    const observer = new ResizeObserver(() => {
      if (!historyLandingArmedRef.current || userScrolledRef.current) return;
      const anchor = lastTurnStartAnchor(el);
      if (!anchor) return;
      programmaticScrollRef.current = true;
      el.scrollTop = el.scrollTop + (anchor.getBoundingClientRect().top - el.getBoundingClientRect().top) - 8;
    });
    observer.observe(content);
    // 兜底：最多跟 8 秒，之后不管有没有长高都停手（避免一直跟用户抢滚动条）。
    const stop = window.setTimeout(() => { historyLandingArmedRef.current = false; }, 8000);
    return () => {
      observer.disconnect();
      window.clearTimeout(stop);
    };
  }, [status]);

  const stopFollowingSearch = useCallback(() => { shouldFollowScrollRef.current = false; }, []);
  useChatSearchLocator(scrollRef, messages, stopFollowingSearch);

  const referencedFileIds = useMemo(
    () => new Set(referencedFiles.map((f) => f.file_id)),
    [referencedFiles]
  );
  const canSubmit = !lifecycleBusy && !modelGeneralSubmitting && !submitBlockedReason && !!(input.trim() || attachedFiles.some((f) => f.fileId) || referencedFiles.length > 0);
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
      const selectedMenuSkillId = menuSkill && input.startsWith(menuSkill.prefix) ? menuSkill.id : undefined;
      const ordinalCandidate = selectedMenuSkillId ? null : capabilitySelectionCandidateForOrdinal(input, currentSelection);
      if (ordinalCandidate) {
        e.preventDefault();
        selectCapability(ordinalCandidate, input);
        return;
      }
      const hasAttachments = attachedFiles.some((f) => f.fileId && !f.error);
      const hasReferences = referencedFiles.length > 0;
      if (!input.trim() && !hasAttachments && !hasReferences) return;
      beginActiveRequest(configuredRequestTransport, requestAnswerMode,
        Boolean(selectedMenuSkillId || session.default_skill_id || hasAttachments || hasReferences));
      // SDK handleSubmit clears input before HTTP acceptance and hides AbortError.
      // Own the draft until acceptance, including pre-request failures.
      const submission = {
        id: retryMessageId || (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
          ? crypto.randomUUID()
          : `composer-${Date.now()}-${Math.random().toString(16).slice(2)}`),
        // The prefilled "use capability X" prompt is a picker hint; the capability itself
        // travels as requested_skill_id, so the capability receives only the instruction.
        content: selectedMenuSkillId && menuSkill
          ? input.slice(menuSkill.prefix.length).trim() || input
          : input,
        draft: input,
        requestedSkillId: selectedMenuSkillId,
        accepted: false,
        failed: false,
      };
      composerSubmissionRef.current = submission;
      composerRetryMessageRef.current = { id: submission.id, content: submission.draft };
      void append({ id: submission.id, role: "user", content: submission.content }, {
        ...(selectedMenuSkillId ? { body: { requested_skill_id: selectedMenuSkillId } } : {}),
      }).then(() => {
        if (!submission.accepted && !submission.failed && !userStoppedRef.current) {
          setStreamError("消息未发送，输入和附件已保留，请重试。");
          finishActiveRequest("error");
        }
      }).catch((err) => {
        setStreamError(chatRuntimeErrorMessage(err, "消息未发送，输入和附件已保留，请重试。"));
        finishActiveRequest("error");
      }).finally(() => {
        if (!submission.accepted) {
          setMessages((current) => current.filter((message) => message.id !== submission.id));
        }
        if (composerSubmissionRef.current === submission) composerSubmissionRef.current = null;
      });
    },
    [
      attachedFiles,
      append,
      beginActiveRequest,
      configuredRequestTransport,
      currentSelection,
      finishActiveRequest,
      hasParsingFiles,
      hasUploadingFiles,
      input,
      menuSkill,
      kbAnswerMode,
      referencedFiles,
      selectCapability,
      session.default_skill_id,
      setMessages,
      submitBlockedReason,
    ]
  );

  // 键盘规则与 /portal 参考页一致（原来这里是反的：Shift+Enter 发送、Ctrl+Enter 被浏览器吞掉）：
  //   带修饰键的 Enter ＝ 手动插入换行；只按 Enter ＝ 发送（沿用原来的几道守卫）。
  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key !== "Enter") return;

      // 带修饰键的 Enter（Shift / Ctrl / Cmd / Alt）＝ 手动插入换行
      // —— 用户口径："Ctrl+回车换不了行"（部分浏览器/输入法下不插换行，所以自己插并把光标移到换行后）。
      if (e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) {
        e.preventDefault();
        if (status === "submitted" || status === "streaming" || readOnly) return;
        const el = e.currentTarget;
        const start = el.selectionStart ?? input.length;
        const end = el.selectionEnd ?? start;
        const atEnd = end >= input.length;
        setInput(`${input.slice(0, start)}\n${input.slice(end)}`);
        requestAnimationFrame(() => {
          el.selectionStart = start + 1;
          el.selectionEnd = start + 1;
          if (atEnd) el.scrollTop = el.scrollHeight;
        });
        return;
      }

      // 只按 Enter ＝ 发送；判据用上游的 `isChatSubmitKey`（输入法组合中的 Enter 不算）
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
        if (input.trim() || attachedFiles.some((f) => f.fileId) || referencedFiles.length > 0) {
          wrappedHandleSubmit(e as unknown as React.FormEvent);
        }
      }
    },
    [wrappedHandleSubmit, input, attachedFiles, referencedFiles, hasParsingFiles, hasUploadingFiles, submitBlockedReason, readOnly, setInput, status]
  );

  const handleFileSelect = useCallback(
    async (e: React.ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(e.target.files || []);
      if (!files.length) return;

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
    []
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
      if (modelLocked || modelId === currentModel) return;
      const updated = await updateChatSession(sessionId, {
        model_name: modelId,
      });
      onSessionUpdate(updated);
    },
    [sessionId, currentModel, modelLocked, onSessionUpdate]
  );

  // 头部标题就地编辑（用户口径："加个编辑图标，可以编辑头部导航的标题"）。
  // 与侧栏重命名走同一个接口 updateChatSession(sessionId, { title })，成功后用
  // onSessionUpdate 把新会话对象交回上层（侧栏/头部一起刷新）。
  const [titleDraft, setTitleDraft] = useState<string | null>(null);
  const [savingTitle, setSavingTitle] = useState(false);
  const saveSessionTitle = useCallback(async () => {
    if (titleDraft === null) return;
    const next = titleDraft.trim();
    setTitleDraft(null);
    if (!next || next === (session.title || "")) return;
    setSavingTitle(true);
    try {
      const updated = await updateChatSession(sessionId, { title: next });
      onSessionUpdate(updated);
      // 用户口径（2026-09-26）："保存之后左侧菜单栏的历史会话那里不跟着刷新" ——
      // 广播一条会话更新事件，左侧栏按这一条**局部**更新（不全量重拉，避免把翻页位置收回去）。
      dispatchChatSessionUpdated(updated);
      // 用户口径（2026-09-26）："会话标题已更新的弹窗就不要出了" —— 成功不再弹 toast（标题本身即时可见）。
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "会话标题更新失败");
    } finally {
      setSavingTitle(false);
    }
  }, [titleDraft, session.title, sessionId, onSessionUpdate]);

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
    (prompt: string, skillId: string) => {
      if (session.session_type === "pinned_skill") return;
      setMenuSkill({ id: skillId, prefix: prompt });
      setInput(prompt);
    },
    [setInput, session.session_type]
  );

  const handleRetry = useCallback(() => {
    setStreamError(null);
    if (initialSubmissionRef.current && !initialSubmissionStartedRef.current) {
      startInitialSubmission();
      return;
    }
    const pending = initialSubmissionRef.current;
    if (pending && !initialSubmissionAcceptedRef.current) {
      beginActiveRequest(configuredRequestTransport, pending.answerMode,
        Boolean(pending.requestedSkillId || pending.files.length || pending.referencedFiles.length));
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
  }, [beginActiveRequest, configuredRequestTransport, input, kbAnswerMode, messages, session.runtime_kind, reload, startInitialSubmission, wrappedHandleSubmit]);

  useEffect(() => {
    if (!queuedFastRegeneration || kbAnswerMode !== "fast_answer" || status !== "ready") {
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
        modelName: currentModel || undefined,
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
  }, [currentModel, pendingDeepAnalysis, router]);

  return (
    <TooltipProvider delayDuration={300}>
      {/* ch-session-page = 会话页 v2 作用域（正文节奏/气泡/输入框见 chat-hero.css） */}
      {patientPicker ? <PatientRecordPicker open onClose={() => setPatientPicker(false)}
        sessionId={messages.length === 0 ? sessionId : undefined} onBound={() => onSessionUpdate({ ...session, session_type: "patient_record" })} /> : null}
      <div className="ch-session-page flex h-full bg-background">
        <div
          className={`flex h-full min-w-0 flex-col transition-all duration-200 ${
            artifactOpen && isLargeScreen ? "w-[46%]" : "w-full"
          }`}
        >
          {/* UI 优化：标题栏按氢离子（参考页）的排法重做 ——
              标题贴**主区左上**（不是内容列左侧），会话级动作放右上；无分隔线，
              所以它读起来是"页面标题"而不是一条"栏"。（用户给的问答页稿里这条栏也带
              一条极浅的底线 #f0f3f7，这里按稿补上，读起来更像一条顶栏。） */}
          {/* 用户口径（2026-09-26）："头部导航栏这个东西不垂直居中啊" ——
              原来是外层 pt-3(10.5px) + 内层又 pt-3(10.5px)，上下不对称（上 21px / 下 8.75px），
              内容被压到底线上。现在：外层 py-4（上下各 14px），内层去掉多余的 pt-3，靠 items-center 居中。 */}
          <div className="ch-session-header border-b border-[#f0f3f7] px-4 py-4 md:px-6">
            <div className="flex items-center justify-between gap-3">
              <div className="flex min-w-0 items-center gap-0.5 pl-[44px] md:pl-0">
                {/* 用户口径（2026-09-26）：手机端"那个标题被开关按钮压住了" ——
                    实测（430×768，verify-trigger-pos.js）：按钮占 x 12→52 / y 10→50，
                    而标题盒子从 x 14 开始（header 的 px-4 = 14px），前 38px 被带白底的按钮盖住
                    （"与标题重叠: true"）。所以手机端只给**标题这一块**加 44px 左内边距
                    （14 + 44 = 58，按钮右缘 52 之后留 6px），右侧那组会话级动作不动；
                    md 起按钮本来就不显示（md:hidden），改回 0。桌面端布局完全不变。 */}
                {/* 用户口径（2026-09-26）："头顶部的导航栏儿，那个标题呀，别加粗了，
                    然后字号再小一些" —— 原 text-[15px] font-semibold leading-7
                    → text-[14px] font-normal leading-6（去粗、缩一号、行高同步收）。 */}
                {titleDraft === null ? (
                  <h1 className="min-w-0 truncate text-[14px] font-normal leading-6 text-foreground">
                    {session.title || "新对话"}
                  </h1>
                ) : (
                  /* 编辑形态照抄左侧会话历史的编辑框（.ps-history-input：蓝边 45%、圆角 10px、
                     白底、13px/450、内边距 0 13px）——用户口径："怎么是个圆的边儿，参考左侧
                     历史绘画编辑形态的编辑框"。 */
                  <input
                    autoFocus
                    value={titleDraft}
                    aria-label="编辑会话标题"
                    placeholder="会话标题"
                    className="h-8 min-w-0 max-w-[420px] flex-1 rounded-[10px] border border-[rgba(25,120,243,0.45)] bg-white px-[13px] text-[13px] font-[450] text-[#13244a] outline-none"
                    onChange={(event) => setTitleDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") { event.preventDefault(); void saveSessionTitle(); }
                      if (event.key === "Escape") { event.preventDefault(); setTitleDraft(null); }
                    }}
                    onBlur={() => void saveSessionTitle()}
                  />
                )}
                {/* 用户口径（2026-09-25）："加个编辑图标，可以编辑头部导航的标题"。
                    2026-09-26：再加点左间距（ml-1.5）。 */}
                {readOnly || titleDraft !== null ? null : (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="ml-1.5 size-6 shrink-0 rounded-full text-muted-foreground opacity-70 hover:opacity-100"
                    aria-label="编辑会话标题"
                    title="编辑会话标题"
                    disabled={savingTitle}
                    onClick={() => setTitleDraft(session.title || "")}
                  >
                    <Pencil className="size-3.5" aria-hidden="true" />
                  </Button>
                )}
                {/* 用户口径（2026-09-26）："编辑按钮右边的那个图标……说了八百遍，让你删了他" ——
                    就是原来那个「⌄」（会话操作 → 执行记录）下拉触发器。整块删掉。
                    影响：会话页不再有"执行记录"入口（RunHistoryDrawer 组件仍在，随时可加回来）。 */}
              </div>

              <div className="flex shrink-0 items-center gap-1">
                {canManageDefaultSkill && !documentMode ? (
                  <SkillContextBadge
                    sessionId={sessionId}
                    session={session}
                    skills={skills}
                    onSessionUpdate={onSessionUpdate}
                    className="h-8 border-transparent bg-transparent px-2 text-[13px] font-normal text-muted-foreground shadow-none hover:bg-transparent hover:text-foreground"
                  />
                ) : null}
              </div>
            </div>
            {!documentMode && isKnowledgeQuery ? (
              <div
                /* 与消息列/输入框同宽：`max-w-3xl` 编译出来是 `max-width:48rem`，
                   本项目根字号 14px → 672px，比正文列（768）窄 96px。
                   这里写成显式 px，别再用 rem 版的 3xl。 */
                className="mx-auto mt-2 flex max-w-[768px] flex-wrap items-center gap-1.5"
                data-testid="kb-answer-mode-selector"
                data-fast-answer-enabled="true"
                data-primary-entry-count="1"
              >
                <Badge variant="secondary" className="h-7 rounded-full px-3 text-xs font-medium">
                  知识库快速查证
                </Badge>
                <Badge variant="outline" className="ml-1 text-[10px]">
                  EXPERIMENTAL · NOT PRODUCTION QUALIFIED
                </Badge>
                {kbAnswerMode === "fast_answer" ? (
                  <>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 rounded-full px-3 text-xs"
                      disabled={status === "submitted" || status === "streaming"}
                      onClick={() => setKbAnswerMode("evidence_first")}
                    >
                      只看原文
                    </Button>
                    {activeKbScope.selectedDocumentIds.length > 0 ? (
                      <div className="flex items-center gap-1.5" data-testid="kb-active-document-scope">
                        <Badge variant="outline" className="text-[10px]">
                          已限定{activeKbScope.selectedDocumentIds.length}份文档
                        </Badge>
                        <Button
                          type="button"
                          variant="link"
                          size="sm"
                          className="h-auto p-0 text-xs"
                          disabled={status === "submitted" || status === "streaming"}
                          onClick={clearActiveKbScope}
                        >
                          清除范围
                        </Button>
                      </div>
                    ) : null}
                    <div
                      className="flex basis-full flex-wrap items-center gap-x-2 gap-y-1 text-xs leading-5 text-muted-foreground"
                      data-testid="kb-fast-beta-scope"
                    >
                      <span>快速查询当前知识库，并显示可核验来源。</span>
                      <span>{KB_FAST_BETA_SCOPE_NOTICE}</span>
                    </div>
                  </>
                ) : null}
                {kbAnswerMode === "evidence_first" ? (
                  <div className="flex basis-full flex-wrap items-center gap-2 text-xs leading-5 text-muted-foreground" data-testid="kb-evidence-first-notice">
                    <span>下一条问题将只返回可核验原文，不生成总结。</span>
                    <Button type="button" variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => setKbAnswerMode("fast_answer")}>返回快速回答</Button>
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
          {/* [overflow-anchor:none]：本地·假流式需要。正文分块长出来时，Chrome 的滚动锚定
              会为了"保持你看的那一行不动"而反向调整 scrollTop，跟下面的跟随循环互相打架，
              表现为"页面一会儿贴底、一会儿被顶上去"。关掉锚定后跟随才是稳定的。 */}
          <div ref={scrollRef} onScroll={handleMessageScroll} className="ch-session-thread flex-1 overflow-auto px-4 py-6 [overflow-anchor:none] md:px-6">
            <div className={cn(
              "mx-auto",
              // UI v2（国际通用标准，用户口径）：消息列宽 768px = ChatGPT 的默认
              // （社区 CSS 第一条就是"把 768px 改宽"）；输入框同宽。
              "max-w-[768px]",
            )}>
              {messages.length === 0 ? (
                <ChatWelcome session={session} />
              ) : (
                <div className="space-y-6">
                  {messages.map((message, idx) => {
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
                        answerRevealStartedAt={answerRevealStartedAt}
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
                        /* 去掉 ml-11（38.5px）：那是"有 32px 头像"时代的缩进，UI v2 已经
                           把头像去掉、正文左边距归零（见本文件上方的头像注释），这个块却还
                           多缩了 38.5px —— 用户口径（2026-10-09）："查看模型参考回答左间距与
                           正文不对齐"。现在它与上方正文左边缘对齐。 */
                        <div className="mt-2 space-y-1" data-testid="qfo-model-reference-action">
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
                kbFastProgress={kbFastProgress}
                runProgressByToolCall={runProgressByToolCall}
              />

              {(streamError || error) && (
                <div className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-md border border-danger-border bg-danger-bg px-4 py-3 text-sm text-danger-fg">
                  <span>{streamError || error?.message || "发生错误"}</span>
                  <Button
                    variant="outline"
                    size="sm"
                    className="border-danger-border bg-surface text-danger-fg hover:bg-surface-raised"
                    onClick={handleRetry}
                  >
                    重试
                  </Button>
                </div>
              )}

              {stuckRunIds.size > 0 && (
                <div className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning-border bg-warning-bg px-4 py-3 text-sm text-warning-fg">
                  <span>后端无响应，能力执行可能已中断（超过 45 秒未更新）。请刷新页面或新建会话。</span>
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

          {/* 「本轮交付」原文摘录 / 有限资料解释：按用户口径改成胶囊选择框，
              和「回答模式」同款外观、放在它左边（见下面 InputArea 的 modeControl）。
              上游这轮把 taskReason 补了 `menuSkill ||`（"选中的技能在每种回答模式都要生效"），
              那一处已随控件一起搬到下面 modeControl 里，见本文件 3067 行附近。
              上游这轮在这里另加了一份 SourceQaModeControl 与「本轮交付」按钮组 ——
              本地都并进了下面同一个 modeControl（控件只留一份，否则页面会出现两个「增强核验」）；
              上游新加的「药品说明书库」开关也一并传给了那个实例。 */}

          {readOnly ? (
            <div className="border-t border-faint bg-surface-raised px-4 py-3 text-center text-sm text-muted-foreground">
              {readOnlyNotice || "当前为只读模式"}
            </div>
          ) : (
            /* UI 优化：给会话页输入区套一层专属包装类（.ch-session-composer），
               CSS 里把新建会话页那套玻璃盒子搬过来；hero 没有这个类、完全不受影响。 */
            <div className="ch-session-composer">
            <ChatInputArea
              onOpenPatientRecordPicker={!documentMode && recordUser?.access_profile !== "chat_first" && session.session_type === "chat" && !attachedFiles.length && !referencedFiles.length && !session.default_skill_id ? () => setPatientPicker(true) : undefined}
              input={input}
              onInputChange={(event) => {
                if (menuSkill && !event.target.value.startsWith(menuSkill.prefix)) setMenuSkill(null);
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
              models={isKnowledgeQuery ? [] : models}
              modelSelectionLocked={modelLocked}
              currentModel={currentModel}
              onModelChange={handleModelChange}
              skills={isKnowledgeQuery || session.session_type === "pinned_skill" ? [] : skills}
              skillsLoading={!isKnowledgeQuery && session.session_type !== "pinned_skill" && skillsLoading}
              skillsError={isKnowledgeQuery || session.session_type === "pinned_skill" ? null : skillsError}
              onRetrySkills={isKnowledgeQuery || session.session_type === "pinned_skill" ? undefined : onRetrySkills}
              currentUserId={recordUser?.user_id}
              onSkillSelect={handleSkillSelect}
              attachedFiles={attachedFiles}
              onFileSelect={handleFileSelect}
              onRemoveFile={removeFile}
              fileInputRef={fileInputRef}
              referencedFiles={referencedFiles}
              onOpenReferencePicker={() => setRefPickerOpen(true)}
              onRemoveReference={handleRemoveReference}
              onClearContext={handleClearContext}
              messagesLength={messages.length}
              canSubmit={canSubmit}
              hasUploadingFiles={hasUploadingFiles || hasParsingFiles}
              documentMode={documentMode}
              documentModeLabel={documentInteractionMode === "multi_document_qa" ? "仅查询本会话选择的文档与其已审核知识" : documentInteractionMode === "single_document_source" ? "仅查询当前文档的固定原文版本" : "仅查询当前文档与其已审核知识"}
              documentInputPlaceholder={documentInteractionMode === "multi_document_qa" ? "询问所选文档中的内容..." : "询问这份文档中的内容..."}
              allowDocumentPicker={allowDocumentPicker}
              onOpenDocumentPicker={onOpenDocumentPicker}
              allowTemporaryAttachments={!isKnowledgeQuery}
              inputPlaceholder={isKnowledgeQuery ? "输入要快速查证的问题…" : "输入消息"}
              groundedExtractionSkill={
                /* 上游 2026-10-13（入口审计）：固定能力会话（pinned_skill）里不露出"跨能力"的
                   抽取入口 —— 那种会话只能跑被钉住的那一个能力。本地的条件里补上这一项。 */
                isKnowledgeQuery || session.session_type === "pinned_skill" ? null : groundedExtractionSkill
              }
              modeControl={
                !documentMode && session.session_type === "chat" && !readOnly
                && (controlledEvidence || session.source_qa_enabled) ? (
                <>
                  {/* 交付模式胶囊在左、回答模式在右（用户口径："放在问答模式的左边"）。
                      只有受控资料会话才有「本轮交付」，普通会话这里只有回答模式。 */}
                  {controlledEvidence ? (
                    <ControlledOutputModeControl
                      mode={controlledOutputMode}
                      onChange={setControlledOutputMode}
                      disabled={status === "submitted" || status === "streaming"}
                    />
                  ) : null}
                  {/* 用户口径（2026-09-25）："直接隐藏"。受控会话里回答模式被强制成 enhanced
                      且不可点（SourceQaModeControl 的 forced 分支），是个死开关——留着只会让人
                      以为能切。这里的真实选择权在左边「本轮交付」胶囊上，所以整块不渲染。
                      想恢复：把下面这行的条件去掉即可（原行为＝显示但禁用）。
                      taskReason 里的 `menuSkill ||` 是上游本轮补的（2026-10-12 同步）：
                      "选中的技能在每种回答模式都要生效"。 */}
                  {controlledEvidence ? null : (
                    <SourceQaModeControl
                      mode={sourceQaMode}
                      onChange={setSourceQaMode}
                      disabled={status === "submitted" || status === "streaming"}
                      libraryAvailable={session.label_library_qa_available}
                      includeLibrary={includeLabelLibrary ?? !(activeKbScope.selectedDocumentIds.length || activeKbScope.selectedCollectionIds.length)}
                      onLibraryChange={setIncludeLabelLibrary}
                      taskReason={menuSkill || session.default_skill_id || attachedFiles.some(f => f.fileId && !f.error) ? "已选择专用能力或附加文件，需要任务处理" : undefined}
                    />
                  )}
                </>
              ) : null}
            />
            {/* 输入框下方的一行提示（用户口径："竖框的底下也可以加上文字，就是类似于 AI 说的话、
                仅供参考之类的"）。文案保持中性、不承诺准确性，指向"核对原文"。 */}
            <p className="ch-composer-note">内容由 AI 生成，仅供参考，请核对原始资料。</p>
            </div>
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
  selectedDocumentCount,
  disabled,
  onAction,
}: {
  status: KbFastAnswerMeta["status"];
  selectedDocumentCount: number;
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
      {selectedDocumentCount > 0 ? (
        <span className="self-center text-xs text-muted-foreground" data-testid="kb-answer-document-scope">
          已限定{selectedDocumentCount}份文档
        </span>
      ) : null}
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
  // 增强核验那条的复制按钮在「医生评价」同一行（DocumentGroundedAnswerCard 的反馈条），
  // 所以这里对有思考卡片/文档答案卡的消息**不再**渲染第二个；资料问答这条没有反馈条，
  // 由这里提供那一个复制按钮 —— 也就是用户口径说的"统一用一个，但资料问答下要显示出来"。
  return !params.isUser && Boolean(params.content) && !params.hasAssistantTurnCard;
}

type CapabilitySelectionHandler = (
  candidate: AgentActivitySelectionCandidate,
  visibleUserMessage: string,
) => void;

function CapabilitySelectionActions({
  selection,
  chatStatus,
  submitting,
  onSelectCapability,
  onDeclineCapability,
}: {
  selection: AgentActivitySelection;
  chatStatus: string;
  submitting: boolean;
  onSelectCapability?: CapabilitySelectionHandler;
  onDeclineCapability?: (selectionSourceTurnId: string) => void;
}) {
  return (
    <div className="space-y-2">
      <div className="text-xs font-medium text-foreground">
        {selection.reason === "ambiguous" ? "请选择最合适的能力" : "请确认是否使用此能力"}
      </div>
      <div className="text-xs text-muted-foreground">点击候选、回复编号，或选择‘都不用，直接处理’</div>
      <div className="grid gap-2">
        {selection.candidates.map((candidate, index) => (
          <div key={`${candidate.skillId}:${candidate.action}`} className="space-y-1">
            <Button
              variant="secondary"
              size="sm"
              className="h-auto justify-start rounded-lg px-3 py-2 text-left text-xs"
              disabled={
                chatStatus !== "ready"
                || submitting
                || !onSelectCapability
                || (candidate.action !== "dedicated" && !candidate.selectionSourceTurnId)
              }
              title={candidate.description}
              onClick={() => onSelectCapability?.(candidate, `使用能力：${candidate.name}`)}
            >
              {capabilitySelectionCandidateLabel(candidate, index)}
            </Button>
          </div>
        ))}
        <Button
          type="button"
          variant="secondary"
          size="sm"
          disabled={chatStatus !== "ready" || submitting || !onDeclineCapability || !selection.candidates[0]?.selectionSourceTurnId}
          onClick={() => onDeclineCapability?.(selection.candidates[0].selectionSourceTurnId!)}
        >
          都不用，直接处理
        </Button>
      </div>
    </div>
  );
}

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
  answerRevealStartedAt = null,
  runProgressByToolCall = {},
  documentMode = false,
  documentFeedbackEnabled = false,
  documentAnswerEnvelope = null,
  composableEvidenceActionsEnvelope = null,
  knowledgeGrounding = null,
  knowledgeSourceOwner = null,
  documentFeedbackHrefBase,
  sessionId,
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
  answerRevealStartedAt?: number | null;
  runProgressByToolCall?: Record<string, RunProgressState>;
  documentMode?: boolean;
  documentFeedbackEnabled?: boolean;
  documentAnswerEnvelope?: DocumentAnswerEnvelope | null;
  composableEvidenceActionsEnvelope?: DocumentAnswerEnvelope | null;
  knowledgeGrounding?: KnowledgeGrounding | null;
  knowledgeSourceOwner?: KnowledgeSourceOwner | null;
  documentFeedbackHrefBase?: string;
  sessionId: string;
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
  const sourceQa = (message as any).sourceQa || (message.parts || []).map((p: any) => {
    let r = p.toolInvocation?.result;
    if (typeof r === "string") { try { r = JSON.parse(r); } catch { return null; } }
    return r?.sourceQa;
  }).find(Boolean);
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
  // 假流式：只播最新一条 assistant 消息，且只播 pi 默认 Agent 的正文卡片。
  // 历史消息与刷新重挂载（answerRevealStartedAt 为 null）不播，避免"翻旧账也在打字"。
  const answerRevealArmed = isLatestAssistantMessage && !isInitialHistoryMessage;
  const answerRevealAt = answerRevealArmed
    ? answerRevealStartedAt
    : null;
  // 用户口径："引用文献应该在假流式完事之后再出"。所以分块显现期间既不画正文里的引用角标，
  // 也不画底部「引用文献」块 —— 等正文长完，角标和引用块一起出现。历史/刷新时恒为 false。
  const [answerRevealSettled, setAnswerRevealSettled] = useState(true);
  useEffect(() => {
    if (answerRevealAt === null) return;
    const remaining = answerRevealAt + REVEAL_DURATION_MS - Date.now();
    if (remaining <= 0) {
      setAnswerRevealSettled(true);
      return;
    }
    setAnswerRevealSettled(false);
    const timer = window.setTimeout(() => setAnswerRevealSettled(true), remaining + 60);
    return () => window.clearTimeout(timer);
  }, [answerRevealAt]);
  const answerRevealPending = isPiDefaultAgentTurn && answerRevealAt !== null && !answerRevealSettled;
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
  const piActivity = piDefaultAgentBlock?.runProgress?.activity;
  const [selectedKnowledgeSourceRef, setSelectedKnowledgeSourceRef] = useState<string | null>(null);
  const [previewKnowledgeSourceRef, setPreviewKnowledgeSourceRef] = useState<string | null>(null);
  // 右侧「引用来源」抽屉：正文里点引用标签 / 点下方引用块里的条目都会打开它。
  // （用户口径："可以换成抽屉吧" —— 原来点标签只是设了个选中态，界面没有任何可见反馈。）
  const [sourceDrawerRef, setSourceDrawerRef] = useState<string | null>(null);
  const openKnowledgeSourceDrawer = useCallback((sourceRef: string) => {
    setSelectedKnowledgeSourceRef(sourceRef);
    setSourceDrawerRef(sourceRef);
  }, []);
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

  const turnCardNode = !isUser && !isSourceQaTurn && !documentAnswerEnvelope && turnView.kind !== "plain" ? (
    <AssistantTurnCard
      key={`${message.id}:assistant-turn`}
      view={turnView}
      artifactPanelState={artifactPanelState}
      onOpenArtifact={onOpenArtifact}
      onOpenSessionFiles={onOpenSessionFiles}
      timestamp={undefined}
      selection={promotedCapabilitySelection}
      chatStatus={chatStatus}
      selectionSubmitting={capabilitySelectionSubmitting}
      onSelectCapability={onSelectCapability}
      onDeclineCapability={onDeclineCapability}
      chatArtifactsEnabled={chatArtifactsEnabled}
      piExperience={isPiDefaultAgentTurn}
      knowledgeGrounding={isPiDefaultAgentTurn && !answerRevealPending ? knowledgeGrounding : null}
      onSelectKnowledgeSource={openKnowledgeSourceDrawer}
      answerRevealStartedAt={isPiDefaultAgentTurn ? answerRevealAt : null}
    />
  ) : null;

  const renderedMessageBlocks = (() => {
    if (
      !turnCardNode
      && !isUser
      && !isPiDefaultAgentTurn
      && knowledgeGrounding?.status === "used"
      && knowledgeGrounding.sources.length > 0
    ) {
      return [
        <GroundedCitationMarkdown
          key={`${message.id}:grounded-markdown`}
          content={message.content}
          grounding={knowledgeGrounding}
          onSelectSource={openKnowledgeSourceDrawer}
        />,
      ];
    }
    if (!turnCardNode) {
      // 资料问答这一轮：思考卡固定画在正文分支之外的插槽里（见 sourceQaThinkingCard），
      // 这里要把它排除掉，否则同一个工具块会画两次。
      return messageBlocks
        .filter((block) => !(isSourceQaTurn && block === piDefaultAgentBlock))
        .map(renderBlockNode);
    }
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

  // 用户口径（2026-09-26）："是整个思考模块收起来了，但是收起来之后，连这个收起来的思考的标题都隐藏了，
  // 就是白了一下；下面的回复内容出完了之后，这个白的部分才显示出来。" ——
  // 根因：这一轮只要 sourceQa 到了，下面那条分支就**只画 SourceQaSources**（正文+引用），
  // 把同一个 message 里的「思考已完成」卡一起丢掉了。
  // 实测（1440×950，资料问答）：正文到达那一帧 DOM 里 [data-execution-process] 由 1 → **0**，
  // 卡片区域整块空白、页面高度塌了 725px，约 0.5s 后（提交后服务端把这一轮拆成"卡一条、正文一条"
  // 两条消息）卡片才重新挂载 —— 观感就是"白了一下，正文出完才又出现"。
  // 所以这张卡固定渲染在正文分支**之外**的插槽里（下面 JSX 中 rail 的后面），
  // 并且在 renderedMessageBlocks 里把这个工具块排除掉，避免画两次。
  const sourceQaThinkingCard = isSourceQaTurn && piDefaultAgentBlock
    ? renderBlockNode(piDefaultAgentBlock)
    : null;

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
      /* 用户消息这一行的锚点：历史会话落位 / 新消息落位都以"最后一条用户消息"为起点
         （见 lastTurnStartAnchor 与 scrollToTurnStart）。 */
      data-user-turn-root={isUser ? "true" : undefined}
    >
      <div className={cn(
        "flex gap-3",
        /* 普通轮次这里原来写的是 `max-w-[min(100%,48rem)]` —— 本项目根字号 14px，
           48rem = **672px**，比消息列/输入框的 768px 窄 96px，于是"气泡比输入框窄一截"
           （用户口径 2026-10-12："增强模式回复气泡整体宽度和输入框不一致"，实测同一会话里
           走这条分支的那一轮 = 672、输入框 = 768）。改成显式 768px。
           另一半的 80rem 是"更宽的一列"（PI/资料问答），父级 768 会收住，保持原样。 */
        (isPiDefaultAgentTurn || isSourceQaTurn) ? "w-full max-w-[min(100%,80rem)]" : "max-w-[min(100%,768px)]",
        isUser ? "flex-row-reverse" : "flex-row",
      )}>
        {/* UI v2（用户口径："GPT 什么的都没有头像，头像可以去掉了"）：
            去掉了用户/助手的 32px 头像 —— ChatGPT / DeepSeek / Claude 的消息区都没有头像，
            会话页的左边距也随之统一（不再为头像留那 44px）。 */}

        <div className={cn("min-w-0", !isUser && "flex-1", isUser ? "items-end text-right" : "items-start text-left")}>
          {/* 用户口径（2026-09-26）："怎么多了个生成中？" —— 这个「生成中」徽标是流式期间的通用提示：
              增强核验那条因为有自己的思考过程卡（turnCardNode 非空）被抑制，资料问答这条
              turnCardNode 恒为空所以一直露着。这里一并抑制掉（资料问答的进度已经在「思考过程」里）。 */}
          {!isUser && isStreaming && !suppressStreamingBadge && !turnCardNode && !isSourceQaTurn ? (
            <div className={cn("mb-2 flex items-center gap-2", "justify-start")}>
              <Badge variant="info">生成中</Badge>
            </div>
          ) : null}

          <div
            className={cn(
              "text-sm leading-7 text-foreground",
              isUser
                // UI v2：气泡正文 14px（用户口径"聊天气泡里的字号小一点"）——
                // #eef5ff 底 + 17px 圆角 + 10/17 内边距，最宽 560px。
                // text-left 是必需的：外层那一列对用户消息带 text-right（用来把时间/操作
                // 那一行靠右），气泡不自己声明就会被继承成右对齐 —— 用户口径（2026-10-09）：
                // "对话详情页，发送方的聊天气泡文字要居左"。气泡仍靠右（外层 justify-end 不动）。
                ? "max-w-[560px] rounded-[17px] bg-[#eef5ff] px-[17px] py-[10px] text-left text-[14px] leading-[1.65] text-[#23385c]"
                : "py-0.5",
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
              verificationSuffix={answerDisplay?.verification === "performed" ? "已执行额外模型核查" : answerDisplay?.verification === "incomplete" ? "核查未完成" : "核查状态未知"}
            />
          ) : null}
          {/* 资料问答这一轮的思考卡固定画在**这里**（正文分支之外），不要把位置放进下面那条
              if/else 里面 —— 用户口径（2026-09-26）："思考完成后收起的时候，并不是一个动画收上去的，
              而是直接就没了，直接是蹦上去了"。
              实测（25ms 采样，资料问答）：收起那一帧卡片元素 `同前帧=false`（被卸载后重新挂载了一个
              已收起的卡，卡高 753 → 28 一帧到底、内容高 714 → 0），所以收起动画根本没机会播；
              同一时刻"助手回合"那一行没变（消息 id 不变）。对照组：增强核验走 rail，元素不变，
              收起是 247 → 211 → 171 → 100 → 39 → 28（0.22s 平滑）。
              修法：让卡片在"正文到达前后"占同一个插槽，元素不重挂，终态时由 ExecutionProcessCard
              的 setOpen(false) 播收起动画。 */}
          {sourceQaThinkingCard}
          <div className="min-w-0">
            {/* 用户口径（2026-09-26）："增强核验 · 已执行额外模型核查，并没有合并到上面思考最开始的地方" ——
                这行不再在正文开头单独渲染，已并进「思考过程」卡首行（见 PiChatExecutionRail 的 verificationSuffix）。 */}
            {!isUser && sourceQa ? (
              /* 思考卡不在这里画：它在上面那个固定插槽里（见 sourceQaThinkingCard 的说明），
                 否则"正文到达"一换分支就会重挂卡片，收起动画变成"蹦一下"。 */
              <SourceQaSources value={sourceQa} sessionId={sessionId} body={message.content || ""} revealArmed={answerRevealArmed} autoLoadExcerpts copySlot={message.content ? <CopyButton text={message.content} /> : null} />
            ) : !isUser && documentAnswerEnvelope ? (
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
                {composableEvidenceActionsEnvelope
                  ? reviewedComposableAnswerBody(composableEvidenceActionsEnvelope) ?? renderedMessageBlocks
                  : renderedMessageBlocks}
                {/* 引用文献：**永远放在答案正文之后**（用户口径"引用不应该是在最下面吗？"）。
                    pi 运行时这条路原先把它画在执行过程卡里面（也就是答案**上面**），
                    现在改成和其它轮次一样，统一落在最下面。 */}
                {!isUser && !answerRevealPending ? (
                  isPiDefaultAgentTurn ? (
                    <AnswerSourceWorkspace
                      grounding={knowledgeGrounding}
                      selectedRef={selectedKnowledgeSourceRef}
                      onSelectRef={openKnowledgeSourceDrawer}
                      onOpenOriginal={knowledgeSourceOwner ? setPreviewKnowledgeSourceRef : undefined}
                    />
                  ) : (
                    <AnswerSourcesWithPreview grounding={knowledgeGrounding} owner={knowledgeSourceOwner} />
                  )
                ) : null}
              </>
            )}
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
                selectedDocumentCount={kbFastAnswer.selectedDocumentIds.length}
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

      {/* 右侧「引用来源」抽屉：正文里点引用标签、或点下方引用块里的条目都会打开 */}
      {!isUser ? (
        <KnowledgeSourceDrawer
          open={Boolean(sourceDrawerRef)}
          onOpenChange={(open) => { if (!open) setSourceDrawerRef(null); }}
          grounding={knowledgeGrounding}
          sourceRef={sourceDrawerRef}
          onSelectRef={setSelectedKnowledgeSourceRef}
          onOpenOriginal={knowledgeSourceOwner ? setPreviewKnowledgeSourceRef : undefined}
        />
      ) : null}

      {/* 助手回复的时间行已按用户口径去掉（"思考完/回复完下面那俩时间都去掉，用户消息下面有时间就足够了"），
          只保留用户消息的时间。 */}
      {isUser ? (
        <div
          // 时间行：原来 mt-1（≈3.5px）+ 11px，紧贴气泡（用户口径"气泡下面的时间都和气泡贴着"）。
          // 现在 7px 间距 + 12px 字号（问答页稿里就是 12px）。
          className={cn("mt-2 text-[12px] leading-none text-muted-foreground", "text-right")}
          title={messageTimeTitle}
        >
          {messageTimeLabel}
        </div>
      ) : null}

      {/* Message action bar (copy)：资料问答这一条的复制入口；样式与增强核验反馈条里那个保持一致。
          有反馈条的消息（两条渲染路径都要算：documentAnswerEnvelope 与 composableEvidenceActionsEnvelope）
          以及有思考卡片的消息，由卡片那边提供那一个，这里不再出第二个。 */}
      {shouldShowMessageCopyButton({
        isUser,
        content: message.content,
        hasAssistantTurnCard: Boolean(turnCardNode) || Boolean(documentAnswerEnvelope) || Boolean(composableEvidenceActionsEnvelope) || isSourceQaTurn,
      }) ? (
        <div className="mt-2 flex">
          <CopyButton text={message.content} />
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

const ToolInvocationCard = React.memo(function ToolInvocationCard({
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
    <CapabilitySelectionActions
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

  const toolLabel = TOOL_DISPLAY_NAMES[inv.toolName] || inv.toolName;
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
          ) : lastProgress ? (
            <span className="truncate text-muted-foreground">
              {lastProgress.label || lastProgress.event_type}
            </span>
          ) : inv.args && Object.keys(inv.args).length > 0 ? (
            <span className="truncate text-muted-foreground">
              {Object.entries(inv.args)
                .map(([k, v]) => `${k}: ${JSON.stringify(v)}`)
                .join(", ")
                .slice(0, 60)}
            </span>
          ) : null}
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
              {storedHtmlArtifact?.summary || parsedResult?.output || "已生成 HTML artifact"}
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
            {isComplete ? (
              isRunSkillStoredHtml || isRunSkillFormatted ? (
                progressEvents.length > 0 ? (
                  <RunProgressList events={progressEvents} />
                ) : (
                  <span className="text-muted-foreground">无执行步骤记录</span>
                )
              ) : parsedResult && Array.isArray(parsedResult.results) ? (
                <KBSearchResults results={parsedResult.results} />
              ) : (
                <div className="space-y-2">
                  {progressEvents.length > 0 ? (
                    <RunProgressList events={progressEvents} />
                  ) : null}
                  <CodeArtifact code={resultText} language="json" showOpenInPanel={!!onOpenArtifact} onOpenInPanel={onOpenArtifact} />
                </div>
              )
            ) : (
              progressEvents.length > 0 ? (
                <RunProgressList events={progressEvents} />
              ) : (
                <span className="text-muted-foreground">执行中...</span>
              )
            )}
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
      toast.error("复制本条回答失败，请重试或手动选中文字复制");
    }
  }, [text]);

  return (
    <button
      type="button"
      // 与增强核验反馈条里的复制按钮同款（size-8 方形、Copy size-4、同样的 hover），
      // 这样两种模式看到的复制按钮是同一个东西。
      className="inline-flex size-8 items-center justify-center rounded-sm text-muted-foreground hover:bg-surface-subtle hover:text-foreground"
      onClick={handleCopy}
      title="复制本条回答"
      aria-label={copied ? "已复制本条回答" : "复制本条回答"}
    >
      {copied ? <Check className="size-4" /> : <Copy className="size-4" />}
    </button>
  );
}
