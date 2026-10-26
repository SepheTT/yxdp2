"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { Loader2 } from "lucide-react";
import {
  getChatSession,
  chatRuntimeErrorMessage,
  isResidualLegacyOrdinarySession,
  toInitialMessages,
  listChatModels,
  listSkills,
  createDocumentSetChatSession,
  createLibraryDocumentChatSession,
  listDistilledDocuments,
  type DistilledDocument,
  type ChatModel,
  type ChatSession,
  type SkillItem,
} from "@/lib/api";
// 上游（合并 main 时带入）：加载失败的可读提示。Skeleton 上游虽也新增了 import，
// 但本分支的加载态由本地 UI v2 重写过、页面里已不再使用它，故不保留以避免无用 import。
import { ChatLoadError } from "@/components/chat/ChatLoadError";
import type { RunProgressState } from "@/lib/run-progress";
import { filterActivePublishedSkills } from "@/lib/skills";
import { ChatView, type ChatViewHandle } from "@/components/chat/ChatView";
import { useAuth } from "@/lib/auth-context";
import { RunHistoryDrawer } from "@/components/chat/RunHistoryDrawer";
import { CHAT_SESSION_UPDATED_EVENT } from "@/components/chat/chat-session-events";
import {
  isValidFirstTurnScopeId,
  readPendingFirstTurn,
  type PendingFirstTurn,
} from "@/components/chat/first-turn";
import { DocumentSetPickerDialog } from "@/components/document-distillation/DocumentSetPickerDialog";
import {
  documentInteractionModeForContextType,
  effectiveDocumentContext,
} from "@/lib/document-grounded-chat";

export default function ChatSessionPage() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user } = useAuth();
  const sessionId = params.sessionId as string;
  const [loadingSession, setLoadingSession] = useState(true);
  // 用户口径（2026-09-26）："转跳到对话页面……能不能加载丝滑一点儿"。
  // loadingSession 是在 effect 里置 true 的，换会话时会出现"一帧旧会话内容"再转圈。
  // 用"已加载的 sessionId"做渲染期判断，切会话立刻回到加载态，不再闪旧内容；
  // 加载完成后这一层重新挂载，正文整体渐显（animate-session-enter）。
  const [loadedSessionId, setLoadedSessionId] = useState<string | null>(null);
  const [session, setSession] = useState<ChatSession | null>(null);
  const [initialMessages, setInitialMessages] = useState<
    ReturnType<typeof toInitialMessages>
  >([]);
  const [initialRunProgressByToolCall, setInitialRunProgressByToolCall] = useState<Record<string, RunProgressState>>({});
  const [loadError, setLoadError] = useState<string | null>(null);
  const [models, setModels] = useState<ChatModel[]>([]);
  const [modelSelectionLocked, setModelSelectionLocked] = useState(false);
  const [modelCatalogError, setModelCatalogError] = useState<string | null>(null);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(true);
  const [skillsError, setSkillsError] = useState<string | null>(null);
  const [skillsReload, setSkillsReload] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setSkillsLoading(true);
    setSkillsError(null);
    listSkills({ active_published: true })
      .then((items) => {
        if (!cancelled) setSkills(filterActivePublishedSkills(items));
      })
      .catch(() => {
        if (!cancelled) setSkillsError("加载能力列表失败，请重试");
      })
      .finally(() => {
        if (!cancelled) setSkillsLoading(false);
      });
    return () => { cancelled = true; };
  }, [skillsReload]);
  const [runHistoryOpen, setRunHistoryOpen] = useState(false);
  const [documents, setDocuments] = useState<DistilledDocument[]>([]);
  const [documentPickerOpen, setDocumentPickerOpen] = useState(false);
  const [openingSource, setOpeningSource] = useState(false);
  const [initialDraft, setInitialDraft] = useState("");
  const [initialSubmission, setInitialSubmission] = useState<PendingFirstTurn | null>(null);
  const [pendingFirstTurnLoaded, setPendingFirstTurnLoaded] = useState(false);
  const chatViewRef = useRef<ChatViewHandle>(null);

  const handleSessionUpdate = useCallback((next: ChatSession) => {
    setSession((prev) => (prev ? { ...prev, ...next } : next));
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoadingSession(true);
    setLoadError(null);

    Promise.all([
      getChatSession(sessionId),
      listChatModels({ sessionId })
        .then((catalog) => ({ catalog, error: null as string | null }))
        .catch((error) => ({ catalog: null, error: chatRuntimeErrorMessage(error) })),
      listDistilledDocuments(true).catch(() => ({ documents: [] as DistilledDocument[] })),
    ])
      .then(([data, modelResult, documentList]) => {
        if (cancelled) return;
        setSession(data);
        setInitialMessages(toInitialMessages(data.messages));
        setInitialRunProgressByToolCall(data.runProgressByToolCall ?? {});
        setModels(modelResult.catalog?.models ?? []);
        setModelSelectionLocked(modelResult.catalog?.selection_locked ?? false);
        setModelCatalogError(modelResult.error);
        setDocuments(documentList.documents);
      })
      .catch((err) => {
        if (!cancelled) {
          setInitialMessages([]);
          setLoadError(err?.message || "加载会话失败");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingSession(false);
          setLoadedSessionId(sessionId);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  useEffect(() => {
    try {
      setInitialSubmission(readPendingFirstTurn(window.sessionStorage, sessionId));
    } finally {
      setPendingFirstTurnLoaded(true);
    }
  }, [sessionId]);

  useEffect(() => {
    const key = `document-retest-draft:${sessionId}`;
    const value = sessionStorage.getItem(key) || "";
    if (value) {
      setInitialDraft(value);
      sessionStorage.removeItem(key);
    }
  }, [sessionId]);

  // RunHistoryDrawer handlers — close sibling panels (artifact + files) when opening drawer
  const handleOpenRunHistory = useCallback(() => {
    chatViewRef.current?.closeArtifact();
    chatViewRef.current?.closeFiles();
    setRunHistoryOpen(true);
  }, []);

  // Files panel open → close run history drawer (keep the two mutually exclusive)
  const handleFilesPanelOpenChange = useCallback((open: boolean) => {
    if (open) setRunHistoryOpen(false);
  }, []);

  const handleOpenArtifactFromHistory = useCallback((data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => {
    setRunHistoryOpen(false);
    chatViewRef.current?.openArtifact(data);
  }, []);

  const handleScrollToToolCall = useCallback((toolCallId: string) => {
    chatViewRef.current?.scrollToToolCall(toolCallId);
  }, []);

  useEffect(() => {
    function handleExternalSessionUpdate(event: Event) {
      const detail = (event as CustomEvent<ChatSession>).detail;
      if (!detail || detail.session_id !== sessionId) {
        return;
      }
      handleSessionUpdate(detail);
    }

    window.addEventListener(CHAT_SESSION_UPDATED_EVENT, handleExternalSessionUpdate as EventListener);
    return () => {
      window.removeEventListener(CHAT_SESSION_UPDATED_EVENT, handleExternalSessionUpdate as EventListener);
    };
  }, [handleSessionUpdate, sessionId]);

  if (loadingSession || !pendingFirstTurnLoaded || loadedSessionId !== sessionId) {
    // 用户口径（2026-09-25）：先去掉脉冲骨架 → 加蓝色转圈 → 又"复原上一步，复原蓝圈位置，
    // 把点点点恢复"：所以现在是 蓝圈在前、文字在后、文字带省略号。
    return (
      <div className="flex h-full items-center justify-center gap-2 p-8">
        <Loader2 className="size-4 shrink-0 text-primary motion-safe:animate-spin" aria-hidden="true" />
        <p className="text-sm text-muted-foreground">正在加载会话…</p>
      </div>
    );
  }

  if (loadError) {
    return (
      <ChatLoadError message={loadError} />
    );
  }

  const documentContext = effectiveDocumentContext(
    session?.document_context_json,
    session?.controlled_publication_contract_json,
  );
  const contextType = String(documentContext?.context_type || "");
  const documentInteractionMode = documentInteractionModeForContextType(contextType);
  const controlledPublication = documentContext?.controlled_excerpt_publication;
  const controlledPublicationActive = Boolean(
    controlledPublication
    && typeof controlledPublication === "object"
    && String((controlledPublication as Record<string, unknown>).mode || "")
      === "controlled_full_unit_excerpt",
  );
  // 原「普通对话已接入知识库阅读：需要资料依据时…」顶部横幅已按用户口径删除（"这啥呀，你删掉吧"），
  // 它的唯一用途就是那条横幅，所以连同 composableQfoEnabled 变量一起移除。
  // 需要恢复：从 git 历史取回这段 + 下面那段 <div data-testid="composable-qfo-instructions">。
  const pinnedDocument = documentInteractionMode === "single_document_validation"
    ? documents.find((item) => item.document_id === documentContext?.document_id)
    : null;
  const versionSuperseded = documentInteractionMode === "single_document_validation"
    && (!pinnedDocument || pinnedDocument.current_version_id !== documentContext?.version_id);
  const selectedDocuments = documentInteractionMode === "multi_document_qa" && Array.isArray(documentContext?.documents)
    ? documentContext.documents.filter((value): value is Record<string, unknown> => Boolean(value) && typeof value === "object")
    : [];
  const allowDocumentPicker = documentInteractionMode === "none"
    && session?.session_type !== "pinned_skill"
    && session?.session_type !== "knowledge_query"
    && !session?.pinned_skill_id;
  const requestedKnowledgeDocumentId = String(searchParams.get("document_id") || "").trim();
  const initialKnowledgeDocumentIds = session?.session_type === "knowledge_query"
    && isValidFirstTurnScopeId(requestedKnowledgeDocumentId)
    ? [requestedKnowledgeDocumentId]
    : [];
  const residualLegacyOrdinary = session ? isResidualLegacyOrdinarySession(session) : false;

  async function createDocumentSet(documentIds: string[]) {
    const next = await createDocumentSetChatSession(documentIds, {
      controlledExcerptExperiment:
        process.env.NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED === "true",
    });
    router.push(`/chat/${next.session_id}`);
  }

  return (
    <>
      {/* 用户口径（2026-09-26）："转跳到对话页面……转一圈之后，内容渐显出来" →
          再说"有点太快了，看不太清，参考新建会话那个动效"。
          进场动画现在统一放在 chat-hero.css 里（.ch-session-header / .ch-session-thread /
          .ch-session-composer，复用新建会话页那条 ch-rise 并三步错开），
          所以这一层不再挂动画，只留 data-testid 供验证用。
          这里的 loadedSessionId 判断保证换会话时不会先闪一帧旧会话内容。 */}
      <div className="flex h-full min-h-0 flex-col" data-testid="chat-session-content">
        {process.env.NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED === "true" ? (
          <div className="border-b border-primary/20 bg-primary/5 px-4 py-2 text-sm leading-6 text-foreground" data-testid="doctor-test-instructions">
            医生测试版：默认使用医学知识库作有限资料解释。可切换为原文摘录；回答后可展开原文、导出并标记正确、部分正确、错误或没回答。当前结果用于医生评价，不用于直接诊疗决策。
          </div>
        ) : null}
        {versionSuperseded ? <div className="border-b border-warning-border bg-warning-bg px-4 py-2 text-sm text-warning-fg">此会话使用的是历史版本，不能继续提问。请从当前版本新建会话。</div> : null}
        {documentInteractionMode === "single_document_validation" ? (
          <div className="flex flex-wrap items-center gap-2 border-b bg-surface-subtle px-4 py-2 text-xs">
            <span className="font-medium">正在验收：{String(documentContext?.source_title || "蒸馏文档")} · v{String(documentContext?.version_number || "-")}</span>
            <span className="text-muted-foreground">当前检索可能漏掉不同措辞的问题</span>
            <Link href={user?.role === "admin" && documentContext?.document_id ? `/document-distillation/documents/${encodeURIComponent(String(documentContext.document_id))}` : "/document-distillation"} className="ml-auto font-medium text-primary hover:underline">返回蒸馏工作台</Link>
          </div>
        ) : null}
        {documentInteractionMode === "single_document_source" ? (
          <div
            className="flex flex-wrap items-center gap-2 border-b bg-surface-subtle px-4 py-2 text-xs"
            data-testid="document-source-qa-mode"
          >
            <span className="font-medium">正在读取：{String(documentContext?.document_title || "当前文档")}</span>
            <span className="text-muted-foreground">
              {documentContext?.composable_document_binding
                ? "原生资料问答 · QFO 阅读与审核"
                : controlledPublicationActive
                ? "受控原文摘录与有限资料解释；仅发布已核验内容"
                : "原文问答"}
            </span>
            <span className="ml-auto text-muted-foreground" title={String(documentContext?.parse_run_id || "")}>仅当前文档 · 固定资料版本</span>
            {!documentContext?.composable_document_binding && documentContext?.source_owner_type === "library_document" ? (
              <button className="text-primary hover:underline disabled:opacity-50" disabled={openingSource} onClick={async () => {
                setOpeningSource(true);
                try {
                  const next = await createLibraryDocumentChatSession(String(documentContext.library_file_id));
                  router.push(`/chat/${next.session_id}`);
                } catch (error) {
                  setLoadError(error instanceof Error ? error.message : "无法创建原生资料会话");
                  setOpeningSource(false);
                }
              }}>{openingSource ? "正在创建…" : "用新路径问此文档（保留本页历史）"}</button>
            ) : null}
          </div>
        ) : null}
        {documentInteractionMode === "multi_document_qa" ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b bg-surface-subtle px-4 py-2 text-xs">
            <span className="font-medium">本会话资料：{selectedDocuments.length} 份已审核文档</span>
            <span className="text-muted-foreground">{selectedDocuments.map((value) => `${String(value.document_title || "未命名文档")} · v${String(value.version_number || "-")}`).join("；")}</span>
            <span className="ml-auto text-muted-foreground">固定版本，不自动切换</span>
          </div>
        ) : null}
        <div className="min-h-0 flex-1">
          <ChatView
            ref={chatViewRef}
            key={sessionId}
            sessionId={sessionId}
            session={session!}
            initialMessages={initialMessages}
            initialRunProgressByToolCall={initialRunProgressByToolCall}
            models={models}
            modelSelectionLocked={modelSelectionLocked}
            skills={skills}
            skillsLoading={skillsLoading}
            skillsError={skillsError}
            onRetrySkills={() => setSkillsReload((value) => value + 1)}
            readOnly={residualLegacyOrdinary}
            readOnlyNotice="这是本地旧测试会话，现为只读；历史内容仍可查看、清理或删除。"
            submitBlockedReason={session?.runtime_kind === "pi_v1" ? modelCatalogError : null}
            onSessionUpdate={handleSessionUpdate}
            onRunHistoryOpen={handleOpenRunHistory}
            onArtifactOpen={() => setRunHistoryOpen(false)}
            onFilesPanelOpenChange={handleFilesPanelOpenChange}
            documentInteractionMode={documentInteractionMode}
            allowDocumentPicker={allowDocumentPicker}
            onOpenDocumentPicker={() => setDocumentPickerOpen(true)}
            initialDraft={initialDraft}
            documentFeedbackHrefBase={documentInteractionMode === "single_document_validation" && user?.role === "admin" && documentContext?.document_id ? `/document-distillation/documents/${encodeURIComponent(String(documentContext.document_id))}?tab=feedback&case=` : undefined}
            initialSubmission={initialMessages.length === 0 ? initialSubmission : null}
            initialKnowledgeDocumentIds={initialKnowledgeDocumentIds}
            onInitialSubmissionAccepted={() => setInitialSubmission(null)}
            controlledEvidence={controlledPublicationActive}
          />
        </div>
      </div>
      <RunHistoryDrawer
        sessionId={sessionId}
        scope="session"
        open={runHistoryOpen}
        onClose={() => setRunHistoryOpen(false)}
        onOpenArtifact={handleOpenArtifactFromHistory}
        onScrollToToolCall={handleScrollToToolCall}
      />
      <DocumentSetPickerDialog
        open={documentPickerOpen}
        documents={documents}
        onOpenChange={setDocumentPickerOpen}
        onCreate={createDocumentSet}
        controlledEvidence={
          process.env.NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED === "true"
        }
      />
    </>
  );
}
