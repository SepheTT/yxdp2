"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import {
  getChatSession,
  toInitialMessages,
  listChatModels,
  listSkills,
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
    ])
      .then(([data, modelList, skillList]) => {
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

  return (
    <>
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
      />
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
