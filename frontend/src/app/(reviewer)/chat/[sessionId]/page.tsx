"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import {
  getChatSession,
  toInitialMessages,
  listChatModels,
  listSkills,
  submitDocumentChatFeedback,
  createCurrentDocumentChatSession,
  listDistilledDocuments,
  type DistilledDocument,
  type ChatModel,
  type ChatSession,
  type SkillItem,
} from "@/lib/api";
import { Skeleton } from "@/components/ui/skeleton";
import type { RunProgressState } from "@/lib/run-progress";
import { filterActivePublishedSkills } from "@/lib/skills";
import { ChatView, type ChatViewHandle } from "@/components/chat/ChatView";
import { RunHistoryDrawer } from "@/components/chat/RunHistoryDrawer";
import { CHAT_SESSION_UPDATED_EVENT } from "@/components/chat/chat-session-events";

export default function ChatSessionPage() {
  const params = useParams();
  const router = useRouter();
  const sessionId = params.sessionId as string;
  const [loadingSession, setLoadingSession] = useState(true);
  const [session, setSession] = useState<ChatSession | null>(null);
  const [initialMessages, setInitialMessages] = useState<
    ReturnType<typeof toInitialMessages>
  >([]);
  const [initialRunProgressByToolCall, setInitialRunProgressByToolCall] = useState<Record<string, RunProgressState>>({});
  const [loadError, setLoadError] = useState<string | null>(null);
  const [models, setModels] = useState<ChatModel[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [runHistoryOpen, setRunHistoryOpen] = useState(false);
  const [feedbackType, setFeedbackType] = useState("missing_knowledge");
  const [feedbackStatus, setFeedbackStatus] = useState("");
  const [documents, setDocuments] = useState<DistilledDocument[]>([]);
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
      listChatModels(),
      listSkills({ active_published: true }).catch(() => [] as SkillItem[]),
      listDistilledDocuments(true).catch(() => ({ documents: [] as DistilledDocument[] })),
    ])
      .then(([data, modelList, skillList, documentList]) => {
        if (cancelled) return;
        setSession(data);
        setInitialMessages(toInitialMessages(data.messages));
        setInitialRunProgressByToolCall(data.runProgressByToolCall ?? {});
        setModels(modelList);
        const seen = new Set<string>();
        const uniqueSkills = filterActivePublishedSkills(skillList).filter((s) => {
          if (seen.has(s.skill_name)) return false;
          seen.add(s.skill_name);
          return true;
        });
        setSkills(uniqueSkills);
        setDocuments(documentList.documents);
      })
      .catch((err) => {
        if (!cancelled) {
          setInitialMessages([]);
          setLoadError(err?.message || "加载会话失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingSession(false);
      });
    return () => {
      cancelled = true;
    };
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

  if (loadingSession) {
    return (
      <div className="p-8 flex flex-col gap-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-20 w-3/4" />
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="flex items-center justify-center h-full text-danger-fg">
        {loadError}
      </div>
    );
  }

  let documentContext: Record<string, unknown> | null = null;
  if (session?.document_context_json) {
    try { documentContext = JSON.parse(session.document_context_json) as Record<string, unknown>; } catch { documentContext = null; }
  }
  const pinnedDocument = documentContext ? documents.find((item) => item.document_id === documentContext?.document_id) : null;
  const versionSuperseded = Boolean(documentContext && pinnedDocument && pinnedDocument.current_version_id !== documentContext.version_id);

  async function submitFeedback(caseType: string) {
    try {
      await submitDocumentChatFeedback(sessionId, "latest", { case_type: caseType });
      setFeedbackStatus("已记录，知识不会被自动修改");
    } catch (error) {
      setFeedbackStatus(error instanceof Error ? error.message : "反馈提交失败");
    }
  }

  return (
    <>
      <div className="flex h-full min-h-0 flex-col">
        {versionSuperseded ? <div className="border-b border-warning-border bg-warning-bg px-4 py-2 text-sm text-warning-fg">此会话使用的是历史版本，不能继续提问。请从当前版本新建会话。</div> : null}
        {documentContext ? <div className="flex flex-wrap items-center gap-2 border-b bg-surface-subtle px-4 py-2 text-xs"><span className="font-medium">正在验证：{String(documentContext.source_title || "蒸馏文档")} · v{String(documentContext.version_number || "-")}</span><span className="text-muted-foreground">当前检索可能漏掉不同措辞的问题</span><span className="ml-auto text-muted-foreground">回答仅限该文档，不替代临床判断</span></div> : <div className="flex items-center gap-2 border-b px-4 py-2 text-xs"><span className="text-muted-foreground">问已审核文档</span><select className="h-8 min-w-52 rounded border bg-background px-2" defaultValue="" onChange={async (event) => { const id = event.target.value; if (!id) return; const next = await createCurrentDocumentChatSession(id); router.push(`/chat/${next.session_id}`); }}><option value="">选择文档</option>{documents.map((doc) => <option key={doc.document_id} value={doc.document_id}>{doc.title} · v{doc.current_version_number}</option>)}</select></div>}
        <div className="min-h-0 flex-1">
          <ChatView
            ref={chatViewRef}
            key={sessionId}
            sessionId={sessionId}
            session={session!}
            initialMessages={initialMessages}
            initialRunProgressByToolCall={initialRunProgressByToolCall}
            models={models}
            skills={skills}
            onSessionUpdate={handleSessionUpdate}
            onRunHistoryOpen={handleOpenRunHistory}
            onArtifactOpen={() => setRunHistoryOpen(false)}
            onFilesPanelOpenChange={handleFilesPanelOpenChange}
            documentMode={Boolean(documentContext)}
          />
        </div>
        {documentContext ? <div className="flex flex-wrap items-center gap-2 border-t px-4 py-2 text-xs"><button type="button" className="rounded border px-2 py-1 hover:bg-surface-subtle" onClick={() => setFeedbackStatus("谢谢，已确认当前回答")}>正确</button><label className="flex items-center gap-2"><span className="text-muted-foreground">报告问题</span><select className="h-7 rounded border bg-background px-2" value={feedbackType} onChange={(event) => setFeedbackType(event.target.value)}><option value="knowledge_claim_incorrect">知识有误</option><option value="citation_mismatch">引用不符</option><option value="missing_knowledge">内容遗漏</option><option value="answer_synthesis_error">回答组织错误</option><option value="outside_document">超出文档</option></select></label><button type="button" className="rounded border px-2 py-1 hover:bg-surface-subtle" onClick={() => void submitFeedback(feedbackType)}>提交</button>{feedbackStatus ? <span className="text-muted-foreground">{feedbackStatus}</span> : null}</div> : null}
      </div>
      <RunHistoryDrawer
        sessionId={sessionId}
        scope="session"
        open={runHistoryOpen}
        onClose={() => setRunHistoryOpen(false)}
        onOpenArtifact={handleOpenArtifactFromHistory}
        onScrollToToolCall={handleScrollToToolCall}
      />
    </>
  );
}
