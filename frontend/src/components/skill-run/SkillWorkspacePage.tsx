"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  getChatSession,
  chatRuntimeErrorMessage,
  getSkillRunConfigV2,
  listChatModels,
  listSkills,
  resolvePinnedSession,
  toInitialMessages,
  type ChatModel,
  type ChatSession,
  type SkillItem,
  type SkillRunConfigV2,
} from "@/lib/api";
import { getSkillEntryShellLabel } from "@/lib/skill-launch";
import type { RunProgressState } from "@/lib/run-progress";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ChatView, type ChatViewHandle } from "@/components/chat/ChatView";
import { ChatSessionSidebarNav } from "@/components/chat/ChatSessionSidebarNav";
import { RunHistoryDrawer } from "@/components/chat/RunHistoryDrawer";
import { ArrowRight, FolderOpen, PanelRightOpen } from "lucide-react";
import { SkillRunsMaintenanceNotice, useSkillRunsMaintenanceStatus } from "./SkillRunsMaintenanceNotice";

function workspaceBadgeLabel(config: SkillRunConfigV2 | null): string {
  const shellLabel = getSkillEntryShellLabel(config?.preferred_entry_shell ?? null);
  if (shellLabel) {
    return `入口:${shellLabel}`;
  }
  return "入口:未设置";
}

export function SkillChatShellPage({ skillId }: { skillId: string }) {
  const maintenanceStatus = useSkillRunsMaintenanceStatus();
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [config, setConfig] = useState<SkillRunConfigV2 | null>(null);
  const [session, setSession] = useState<ChatSession | null>(null);
  const [initialMessages, setInitialMessages] = useState<ReturnType<typeof toInitialMessages>>([]);
  const [initialRunProgressByToolCall, setInitialRunProgressByToolCall] = useState<Record<string, RunProgressState>>({});
  const [models, setModels] = useState<ChatModel[]>([]);
  const [modelCatalogNotice, setModelCatalogNotice] = useState<string | null>(null);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [runHistoryOpen, setRunHistoryOpen] = useState(false);
  const chatViewRef = useRef<ChatViewHandle>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(null);

    Promise.all([
      getSkillRunConfigV2(skillId),
      resolvePinnedSession(skillId),
      listSkills({ status: "published" }).catch(() => [] as SkillItem[]),
    ])
      .then(async ([runConfig, pinnedSession, skillList]) => {
        const modelResult = await listChatModels({ sessionId: pinnedSession.session_id })
          .then((catalog) => ({ catalog, error: null as string | null }))
          .catch((error) => ({ catalog: null, error: chatRuntimeErrorMessage(error) }));
        const sessionDetail = await getChatSession(pinnedSession.session_id);
        if (cancelled) return;
        setConfig(runConfig);
        setSession(sessionDetail);
        setInitialMessages(toInitialMessages(sessionDetail.messages));
        setInitialRunProgressByToolCall(sessionDetail.runProgressByToolCall ?? {});
        setModels(modelResult.catalog?.models ?? []);
        setModelCatalogNotice(modelResult.error);
        setSkills(skillList);
      })
      .catch((err) => {
        if (!cancelled) {
          setLoadError(err instanceof Error ? err.message : "加载 Workspace 失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [skillId]);

  if (loading) {
    return (
      <>
        <Header fixed />
        <Main>
          <div className="space-y-4">
            <Skeleton className="h-28 w-full rounded-[12px]" />
            <Skeleton className="h-[680px] w-full rounded-[12px]" />
          </div>
        </Main>
      </>
    );
  }

  if (loadError || !config || !session) {
    return (
      <>
        <Header fixed />
        <Main>
          <Alert variant="destructive">
            <AlertDescription>{loadError || "Workspace 加载失败"}</AlertDescription>
          </Alert>
        </Main>
      </>
    );
  }

  const isChatShell = config.preferred_entry_shell === "chat";

  return (
    <>
      <Header
        fixed
        breadcrumbs={[
          { label: "我的能力", href: "/my-skills" },
          { label: config.skill_name, href: `/skills/${skillId}/run` },
          { label: "Workspace" },
        ]}
      />
      <Main className="gap-5">
        <div className="relative flex min-h-[calc(100vh-8rem)] overflow-hidden rounded-[12px] border border-faint bg-background">
          <ChatSessionSidebarNav
            activeSessionId={session.session_id}
            activeSessionFallbackHref={`/skills/${skillId}/chat`}
          />
          <div className="flex min-w-0 flex-1 flex-col gap-5 overflow-auto p-5">
            <SkillRunsMaintenanceNotice status={maintenanceStatus} />
            <section className="rounded-[12px] border border-faint bg-white px-6 py-6">
              <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="success">Workspace</Badge>
                    <Badge variant="outline">{workspaceBadgeLabel(config)}</Badge>
                    {config.runtime_adapter ? <Badge variant="outline">{config.runtime_adapter}</Badge> : null}
                    {config.capability_family ? <Badge variant="outline">{config.capability_family}</Badge> : null}
                  </div>
                  <div>
                    <h1 className="text-2xl font-semibold tracking-tight">{config.skill_name}</h1>
                    <p className="mt-1 text-caption-light text-muted-foreground">
                      基于 pinned session 保留连续上下文，并使用 ChatView + ArtifactPanel 承载可编辑产物。
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" onClick={() => setRunHistoryOpen(true)}>
                    <PanelRightOpen className="mr-2 h-4 w-4" />
                    打开运行历史
                  </Button>
                  <Link href={`/skills/${skillId}/run`}>
                    <Button variant="outline">
                      <ArrowRight className="mr-2 h-4 w-4" />
                      切到统一运行页
                    </Button>
                  </Link>
                </div>
              </div>

              {!isChatShell ? (
                <Alert className="mt-4">
                  <FolderOpen className="h-4 w-4" />
                  <AlertDescription>
                    当前技能的正式入口不是对话壳，这里提供的是兼容工作台视图；默认入口仍建议走统一运行页。
                  </AlertDescription>
                </Alert>
              ) : null}
            </section>

            <div className="min-h-0 overflow-hidden rounded-[12px] border border-faint bg-card">
              {modelCatalogNotice ? (
                <Alert className="m-3">
                  <AlertDescription>
                    {modelCatalogNotice}；固定 Skill 会话仍使用其专用执行路径。
                  </AlertDescription>
                </Alert>
              ) : null}
              <ChatView
                ref={chatViewRef}
                key={session.session_id}
                sessionId={session.session_id}
                session={session}
                initialMessages={initialMessages}
                initialRunProgressByToolCall={initialRunProgressByToolCall}
                models={models}
                skills={skills}
                onSessionUpdate={setSession}
                onRunHistoryOpen={() => {
                  chatViewRef.current?.closeArtifact();
                  setRunHistoryOpen(true);
                }}
                onArtifactOpen={() => setRunHistoryOpen(false)}
              />
            </div>
          </div>
        </div>
      </Main>

      <RunHistoryDrawer
        sessionId={session.session_id}
        scope="session"
        open={runHistoryOpen}
        onClose={() => setRunHistoryOpen(false)}
        onOpenArtifact={(data) => {
          setRunHistoryOpen(false);
          chatViewRef.current?.openArtifact(data);
        }}
        onScrollToToolCall={(toolCallId) => chatViewRef.current?.scrollToToolCall(toolCallId)}
      />
    </>
  );
}

export const SkillWorkspacePage = SkillChatShellPage;
