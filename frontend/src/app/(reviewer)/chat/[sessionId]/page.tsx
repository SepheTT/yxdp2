"use client";

import { useEffect, useState } from "react";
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
import { ChatView } from "@/components/chat/ChatView";
import { RunHistoryDrawer } from "@/components/chat/RunHistoryDrawer";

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

  // Load session + history + models + skills
  useEffect(() => {
    let cancelled = false;
    setLoadingSession(true);
    setLoadError(null);

    Promise.all([
      getChatSession(sessionId),
      listChatModels(),
      listSkills({ status: "published" }).catch(() => [] as SkillItem[]),
    ])
      .then(([data, modelList, skillList]) => {
        if (cancelled) return;
        setSession(data);
        setInitialMessages(toInitialMessages(data.messages));
        setInitialRunProgressByToolCall(data.runProgressByToolCall ?? {});
        setModels(modelList);
        // Deduplicate skills by skill_name, keep the latest (first in desc-order list)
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
  }, [sessionId]);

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
      <ChatView
        key={sessionId}
        sessionId={sessionId}
        session={session!}
        initialMessages={initialMessages}
        initialRunProgressByToolCall={initialRunProgressByToolCall}
        models={models}
        skills={skills}
        onSessionUpdate={setSession}
        onRunHistoryOpen={() => setRunHistoryOpen(true)}
      />
      <RunHistoryDrawer
        sessionId={sessionId}
        scope="session"
        open={runHistoryOpen}
        onClose={() => setRunHistoryOpen(false)}
      />
    </>
  );
}
