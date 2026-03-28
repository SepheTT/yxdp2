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
import { useAuth } from "@/lib/auth-context";
import { Skeleton } from "@/components/ui/skeleton";
import type { RunProgressState } from "@/lib/run-progress";
import { ChatView, type ChatViewHandle } from "@/components/chat/ChatView";
import { RunHistoryDrawer } from "@/components/chat/RunHistoryDrawer";

export default function ChatSessionPage() {
  const params = useParams();
  const sessionId = params.sessionId as string;
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const [progressDetailMode, setProgressDetailMode] = useState<string>("rounds");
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

  useEffect(() => {
    let cancelled = false;
    setLoadingSession(true);
    setLoadError(null);

    Promise.all([
      getChatSession(sessionId, { progressDetailMode }),
      listChatModels(),
      listSkills({ status: "published" }).catch(() => [] as SkillItem[]),
    ])
      .then(([data, modelList, skillList]) => {
        if (cancelled) return;
        setSession(data);
        setInitialMessages(toInitialMessages(data.messages));
        setInitialRunProgressByToolCall(data.runProgressByToolCall ?? {});
        setModels(modelList);
        const seen = new Set<string>();
        const uniqueSkills = skillList.filter((s) => {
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
  }, [sessionId, progressDetailMode]);

  // RunHistoryDrawer handlers — close artifact when opening drawer, vice versa
  const handleOpenRunHistory = useCallback(() => {
    chatViewRef.current?.closeArtifact();
    setRunHistoryOpen(true);
  }, []);

  const handleOpenArtifactFromHistory = useCallback((data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => {
    setRunHistoryOpen(false);
    chatViewRef.current?.openArtifact(data);
  }, []);

  const handleScrollToToolCall = useCallback((toolCallId: string) => {
    chatViewRef.current?.scrollToToolCall(toolCallId);
  }, []);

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
      <div className="flex items-center justify-center h-full text-red-600">
        {loadError}
      </div>
    );
  }

  return (
    <>
      {/* Admin progress detail mode toggle */}
      {isAdmin ? (
        <div className="fixed top-2 right-2 z-50 flex items-center gap-1.5 rounded-md border bg-background/80 backdrop-blur px-2 py-1 text-[11px] text-muted-foreground">
          <span>进度</span>
          <button
            type="button"
            className={`rounded px-1.5 py-0.5 ${progressDetailMode === "rounds" ? "bg-primary text-primary-foreground" : "hover:bg-muted"}`}
            onClick={() => setProgressDetailMode("rounds")}
          >
            轮次
          </button>
          <button
            type="button"
            className={`rounded px-1.5 py-0.5 ${progressDetailMode === "detailed" ? "bg-primary text-primary-foreground" : "hover:bg-muted"}`}
            onClick={() => setProgressDetailMode("detailed")}
          >
            详细
          </button>
        </div>
      ) : null}
      <ChatView
        ref={chatViewRef}
        key={`${sessionId}-${progressDetailMode}`}
        sessionId={sessionId}
        session={session!}
        initialMessages={initialMessages}
        initialRunProgressByToolCall={initialRunProgressByToolCall}
        models={models}
        skills={skills}
        onSessionUpdate={setSession}
        onRunHistoryOpen={handleOpenRunHistory}
        onArtifactOpen={() => setRunHistoryOpen(false)}
        progressDetailMode={progressDetailMode}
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
