"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { toast } from "sonner";
import {
  type ChatSession,
  type ApiChatMessage,
  type GeneralTaskDetail,
  type SkillRunConfig,
  downloadChatArtifact,
  getGeneralTask,
  getSkillRunConfig,
  getChatSession,
  resolvePinnedSession,
  newPinnedSession,
  userHeaders,
} from "@/lib/api";
import type { FieldSchema } from "@/components/skill-editor/types";
import FormPreview from "@/components/skill-editor/FormPreview";
import PinnedSkillInputPanel from "@/components/skill-run/PinnedSkillInputPanel";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import ArtifactCard from "@/components/chat/ArtifactCard";
import { RunProgressList, RunStatusStrip } from "@/components/chat/RunProgress";
import { parseMessageSegments } from "@/components/chat/parseArtifacts";
import { useArtifactPanel } from "@/components/chat/useArtifactPanel";
import { ArtifactPanel } from "@/components/chat/ArtifactPanel";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { AlertTriangle, FileText, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import {
  buildRunSkillPanelData,
  formatArtifactSize,
  parseRunSkillResult,
} from "@/lib/run-skill-artifacts";
import {
  mergeRunProgressByToolCall,
  pickLatestActiveRunProgress,
  type RunProgressState,
} from "@/lib/run-progress";

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1").replace(/\/$/, "");

// ─── Helpers ─────────────────────────────────────────────────────────

function parseInputFields(config: SkillRunConfig): FieldSchema[] {
  const schema = config.input_schema;
  if (!schema) return [];
  if (Array.isArray(schema)) return schema as FieldSchema[];
  if (Array.isArray(schema.fields)) return schema.fields as FieldSchema[];
  return [];
}

function getMissingRequiredFields(
  fields: FieldSchema[],
  values: Record<string, string>,
): FieldSchema[] {
  return fields.filter((field) => field.required && !(values[field.key] || "").trim());
}

const BLOCK_REASON_LABELS: Record<string, string> = {
  install_required: "请先安装该技能后再运行",
  no_published_version: "该技能没有已发布的版本",
  runtime_not_ready: "Deep Agent 运行时未就绪，请联系管理员",
  no_bound_files: "该技能未绑定任何文件，无法执行",
  not_published: "该技能尚未发布",
};

function getRuntimeModeLabel(runtimeMode?: string | null): string {
  if (runtimeMode === "workflow") return "Workflow";
  if (runtimeMode === "deep_agent") return "Deep Agent";
  return runtimeMode || "default";
}

// ─── Page ────────────────────────────────────────────────────────────

export default function SkillRunPage(): JSX.Element {
  const params = useParams<{ skillId: string }>();
  const skillId = params.skillId;

  // Config state
  const [config, setConfig] = useState<SkillRunConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [accessDenied, setAccessDenied] = useState(false);

  // Pinned session state
  const [session, setSession] = useState<ChatSession | null>(null);
  const [messages, setMessages] = useState<ApiChatMessage[]>([]);
  const [running, setRunning] = useState(false);
  const [formValues, setFormValues] = useState<Record<string, string>>({});
  const [runProgressByToolCall, setRunProgressByToolCall] = useState<Record<string, RunProgressState>>({});

  // Artifact panel
  const { artifactData, isLargeScreen, isOpen: artifactOpen, openArtifact, closeArtifact } = useArtifactPanel();

  // Message scroll ref
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  const fields = useMemo(() => (config ? parseInputFields(config) : []), [config]);
  const missingRequiredFields = useMemo(
    () => getMissingRequiredFields(fields, formValues),
    [fields, formValues],
  );
  const sendBlockedReason = useMemo(() => {
    if (missingRequiredFields.length === 0) return null;
    return `请先填写左侧必填项：${missingRequiredFields.map((field) => field.label || field.key).join("、")}`;
  }, [missingRequiredFields]);

  // ── Load config + resolve session ──────────────────────────────

  useEffect(() => {
    if (!skillId) return;
    setLoading(true);
    setNotFound(false);
    setAccessDenied(false);

    (async () => {
      try {
        const cfg = await getSkillRunConfig(skillId);
        setConfig(cfg);

        // Init form defaults
        const flds = parseInputFields(cfg);
        const defaults: Record<string, string> = {};
        for (const f of flds) defaults[f.key] = (f.defaultValue as string) || "";
        setFormValues(defaults);

        // Don't resolve pinned session if blocked (non-flexible profiles)
        if (!cfg.can_run && cfg.execution_profile !== "general_flexible") {
          setLoading(false);
          return;
        }

        // Archived skill: try to get existing session, don't create new
        if (cfg.block_reason === "archived") {
          try {
            const sess = await resolvePinnedSession(skillId);
            setSession(sess);
            const full = await getChatSession(sess.session_id);
            setMessages(full.messages || []);
            setRunProgressByToolCall(full.runProgressByToolCall ?? {});
          } catch {
            // 409 = no existing session for archived skill — that's fine
          }
          setLoading(false);
          return;
        }

        // Resolve pinned session
        const sess = await resolvePinnedSession(skillId);
        setSession(sess);

        // Load existing messages
        const full = await getChatSession(sess.session_id);
        setMessages(full.messages || []);
        setRunProgressByToolCall(full.runProgressByToolCall ?? {});

        // Restore form from pinned_inputs_json
        if (sess.pinned_inputs_json) {
          try {
            const saved = JSON.parse(sess.pinned_inputs_json);
            if (saved && typeof saved === "object") setFormValues(saved);
          } catch { /* ignore */ }
        }
      } catch (err: any) {
        if (err?.status === 404) setNotFound(true);
        else if (err?.status === 403) setAccessDenied(true);
        else toast.error(err?.message || "加载失败");
      } finally {
        setLoading(false);
      }
    })();
  }, [skillId]);

  // Auto-scroll on new messages
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const activeRunProgress = useMemo(
    () => pickLatestActiveRunProgress(runProgressByToolCall),
    [runProgressByToolCall],
  );

  useEffect(() => {
    if (!session || (!running && !activeRunProgress)) {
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
        const full = await getChatSession(session.session_id);
        if (cancelled) {
          return;
        }
        setRunProgressByToolCall(full.runProgressByToolCall ?? {});
        if (!running) {
          setMessages(full.messages || []);
        }
      } catch {
        // Ignore transient polling errors and retry on the next tick.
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
  }, [activeRunProgress, running, session]);

  // ── Send message ──────────────────────────────────────────────

  const handleSend = useCallback(async (message: string) => {
    if (!session || running) return;
    if (missingRequiredFields.length > 0) {
      toast.error(sendBlockedReason || "请先填写必填项");
      return;
    }
    setRunning(true);

    // Optimistic: add user message to UI
    const userMsg: ApiChatMessage = {
      id: `temp-${Date.now()}`,
      role: "user",
      content: message,
      parts: [{ type: "text", text: message }],
    };
    setMessages(prev => [...prev, userMsg]);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const body: any = {
        content: message,
        pinned_inputs: fields.length > 0 ? formValues : undefined,
      };

      const resp = await fetch(`${API_BASE}/chat/sessions/${session.session_id}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...userHeaders() },
        body: JSON.stringify(body),
        signal: controller.signal,
      });

      if (!resp.ok) {
        const errBody = await resp.json().catch(() => ({}));
        throw new Error(errBody?.detail || `请求失败 (${resp.status})`);
      }

      // Consume SSE stream (we don't need to parse every delta — just wait for completion)
      const reader = resp.body?.getReader();
      if (reader) {
        const decoder = new TextDecoder();
        let streamBuffer = "";

        const flushRunProgress = (buffer: string): string => {
          const lines = buffer.split("\n");
          const remainder = lines.pop() ?? "";

          for (const rawLine of lines) {
            const line = rawLine.trim();
            if (!line.startsWith("2:")) {
              continue;
            }
            try {
              const dataParts = JSON.parse(line.slice(2));
              if (!Array.isArray(dataParts)) {
                continue;
              }
              for (const part of dataParts) {
                if (!part || typeof part !== "object") {
                  continue;
                }
                const toolCallId = typeof (part as { toolCallId?: unknown }).toolCallId === "string"
                  ? String((part as { toolCallId: string }).toolCallId)
                  : "";
                const runId = typeof (part as { runId?: unknown }).runId === "string"
                  ? String((part as { runId: string }).runId)
                  : "";
                const events = Array.isArray((part as { events?: unknown[] }).events)
                  ? ((part as { events: unknown[] }).events.filter((event): event is {
                      seq: number;
                      event_type: string;
                      status: string;
                      label: string;
                      detail?: string;
                      created_at?: string;
                      payload?: Record<string, unknown>;
                    } => typeof event === "object" && event !== null) as RunProgressState["events"])
                  : [];
                if ((part as { type?: unknown }).type !== "run_progress" || !toolCallId || !runId || events.length === 0) {
                  continue;
                }
                setRunProgressByToolCall((prev) => mergeRunProgressByToolCall(prev, toolCallId, {
                  runId,
                  events,
                }));
              }
            } catch {
              // Ignore partial/incompatible lines — final state is still reloaded from session.
            }
          }

          return remainder;
        };

        while (true) {
          const { done, value } = await reader.read();
          if (done) {
            streamBuffer += decoder.decode();
            streamBuffer = flushRunProgress(streamBuffer);
            break;
          }
          streamBuffer += decoder.decode(value, { stream: true });
          streamBuffer = flushRunProgress(streamBuffer);
        }
      }

      // Reload full messages from server
      const full = await getChatSession(session.session_id);
      setMessages(full.messages || []);
      setRunProgressByToolCall(full.runProgressByToolCall ?? {});
    } catch (err: any) {
      if (err?.name !== "AbortError") {
        toast.error(err?.message || "发送失败");
        // Reload to get consistent state
        try {
          const full = await getChatSession(session.session_id);
          setMessages(full.messages || []);
          setRunProgressByToolCall(full.runProgressByToolCall ?? {});
        } catch { /* ignore */ }
      }
    } finally {
      setRunning(false);
      abortRef.current = null;
    }
  }, [session, running, fields, formValues, missingRequiredFields, sendBlockedReason]);

  const handleStop = useCallback(() => {
    abortRef.current?.abort();
    setRunning(false);
  }, []);

  const handleNewChat = useCallback(async () => {
    if (!session) return;
    try {
      const newSess = await newPinnedSession(session.session_id);
      setSession(newSess);
      setMessages([]);
      setRunProgressByToolCall({});
      // Reset form to defaults
      if (config) {
        const flds = parseInputFields(config);
        const defaults: Record<string, string> = {};
        for (const f of flds) defaults[f.key] = (f.defaultValue as string) || "";
        setFormValues(defaults);
      }
    } catch (err: any) {
      toast.error(err?.message || "新建对话失败");
    }
  }, [session, config]);

  // ── Render states ─────────────────────────────────────────────

  if (loading) {
    return (
      <>
        <Header breadcrumbs={[{ label: "技能", href: "/skills" }, { label: "运行" }]} />
        <Main className="space-y-6">
          <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(59,130,246,0.14),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
            <div className="h-6 w-24 rounded bg-muted" />
            <div className="mt-4 h-12 w-full max-w-xl rounded bg-muted" />
            <div className="mt-4 grid gap-3 sm:grid-cols-3">
              <div className="h-24 rounded-2xl border border-border/70 bg-background/80" />
              <div className="h-24 rounded-2xl border border-border/70 bg-background/80" />
              <div className="h-24 rounded-2xl border border-border/70 bg-background/80" />
            </div>
          </section>
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-[360px_1fr]">
            <Skeleton className="h-64" />
            <Skeleton className="h-96" />
          </div>
        </Main>
      </>
    );
  }

  if (accessDenied || notFound || !config) {
    return (
      <>
        <Header breadcrumbs={[{ label: "技能", href: "/skills" }, { label: "运行" }]} />
        <Main>
          <EmptyState
            icon={<AlertTriangle className="h-10 w-10" />}
            title="当前无法运行该技能"
            description={accessDenied ? "需要 member 权限才能运行技能" : "技能不存在或无权限访问"}
          />
        </Main>
      </>
    );
  }

  if (config.execution_profile === "medical_strict") {
    return (
      <>
        <Header breadcrumbs={[{ label: "技能", href: "/skills" }, { label: config.skill_name || "技能" }, { label: "运行" }]} />
        <Main>
          <Card className="max-w-lg mx-auto">
            <CardHeader><CardTitle>{config.skill_name}</CardTitle></CardHeader>
            <CardContent>
              <EmptyState
                icon={<FileText className="h-10 w-10" />}
                title="该技能需要进入分析任务流程"
                description="它属于结构化分析技能，需要上传文档并进入任务流程执行。"
              />
            </CardContent>
          </Card>
        </Main>
      </>
    );
  }

  const isArchived = config.block_reason === "archived";

  if (!config.can_run && !isArchived) {
    const reason = config.block_reason || "unknown";
    const message = config.block_message || BLOCK_REASON_LABELS[reason] || "无法运行";
    return (
      <>
        <Header breadcrumbs={[{ label: "技能", href: "/skills" }, { label: config.skill_name || "技能" }, { label: "运行" }]} />
        <Main>
          <Card className="max-w-lg mx-auto">
            <CardHeader><CardTitle>{config.skill_name}</CardTitle></CardHeader>
            <CardContent>
              <EmptyState
                icon={<AlertTriangle className="h-10 w-10" />}
                title="当前运行被阻断"
                description={message}
              />
            </CardContent>
          </Card>
        </Main>
      </>
    );
  }

  // ── Main render: left (info + input) | right (messages) ───────

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "技能", href: "/skills" },
          { label: config.skill_name || "技能" },
          { label: "运行" },
        ]}
      />
      <Main className="space-y-6">
        <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(59,130,246,0.14),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <div className="flex flex-wrap gap-2">
                <Badge variant="outline" className="bg-background/70">Skill Run</Badge>
                {config.runtime_mode === "workflow" ? (
                  <Badge variant="info" className="bg-background/80">Workflow</Badge>
                ) : null}
                {config.runtime_mode === "deep_agent" ? (
                  <Badge variant="secondary" className="bg-background/80">Deep Agent</Badge>
                ) : null}
                {session ? <Badge variant="success" className="bg-background/80">会话已就绪</Badge> : null}
              </div>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">{config.skill_name}</h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  在固定会话面板中运行技能，查看输出、artifact 结果和下载入口。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">代码 {config.skill_code}</Badge>
                <Badge variant="secondary" className="bg-background/80">结构化字段 {fields.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">当前消息 {messages.length} 条</Badge>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl border border-border/70 bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">运行模式</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">{getRuntimeModeLabel(config.runtime_mode)}</div>
                <div className="mt-1 text-xs text-muted-foreground">由 skill 运行时配置决定。</div>
              </div>
              <div className="rounded-2xl border border-border/70 bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">上下文字段</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{fields.length}</div>
                <div className="mt-1 text-xs text-muted-foreground">填写后会作为 pinned inputs 发送。</div>
              </div>
              <div className="rounded-2xl border border-success-border/60 bg-success-bg/60 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">运行状态</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">{running ? "执行中" : "待命"}</div>
                <div className="mt-1 text-xs text-muted-foreground">支持停止当前运行、重开会话和查看 artifact 面板。</div>
              </div>
            </div>
          </div>
        </section>

        <div className={`grid h-full grid-cols-1 gap-6 lg:grid-cols-[360px_1fr] ${artifactOpen && isLargeScreen ? "xl:grid-cols-[360px_1fr_45%]" : ""}`}>
          {/* ── Left column: skill info + form + input ── */}
          <div className="space-y-4 flex flex-col">
            {/* Skill info */}
            <Card className="gap-0 overflow-hidden border-border/70 shadow-md bg-card/95 backdrop-blur">
              <CardHeader className="pb-3">
                <CardTitle className="text-base flex items-center gap-2">
                  {config.skill_name}
                  {config.runtime_mode === "workflow" && (
                    <Badge variant="info" className="text-[10px]">Workflow</Badge>
                  )}
                  {config.runtime_mode === "deep_agent" && (
                    <Badge variant="secondary" className="text-[10px]">Deep Agent</Badge>
                  )}
                </CardTitle>
                <p className="text-xs text-muted-foreground">{config.skill_code}</p>
              </CardHeader>
              {config.clinical_intent && (
                <CardContent className="pt-0 border-t border-border/50">
                  <p className="text-xs leading-relaxed text-muted-foreground pt-3">{config.clinical_intent}</p>
                </CardContent>
              )}
            </Card>

            {/* Structured form (if skill has input_schema) */}
            {fields.length > 0 && (
              <Card className="gap-0 overflow-hidden border-border/70 shadow-sm">
                <CardHeader className="border-b border-border/70 bg-muted/20">
                  <CardTitle className="text-sm font-medium">运行上下文</CardTitle>
                </CardHeader>
                <CardContent>
                  <FormPreview fields={fields} values={formValues} onChange={setFormValues} />
                </CardContent>
              </Card>
            )}

            {/* Input panel */}
            <div className="mt-auto">
              {isArchived ? (
                <div className="rounded-xl border border-orange-200 bg-orange-50 px-4 py-3 text-sm text-orange-700 text-center">
                  该技能已下线，请联系管理员
                </div>
              ) : (
                <PinnedSkillInputPanel
                  onSend={handleSend}
                  onStop={handleStop}
                  onNewChat={handleNewChat}
                  running={running}
                  disabled={!session}
                  sendBlockedReason={sendBlockedReason}
                />
              )}
            </div>
          </div>

          {/* ── Right column: message flow ── */}
          <div className="flex flex-col overflow-hidden rounded-2xl border border-border/70 bg-card shadow-sm">
            {activeRunProgress ? (
              <div className="border-b border-border/70 p-4">
                <RunStatusStrip
                  title="技能执行进度"
                  toolLabel={config.skill_name}
                  runProgress={activeRunProgress.runProgress}
                />
              </div>
            ) : null}
            <div className="flex-1 overflow-y-auto p-4 space-y-4">
              {messages.length === 0 ? (
                <EmptyState
                  icon={<FileText className="h-10 w-10" />}
                  title="还没有消息"
                  description="填写左侧上下文后输入消息，就可以开始和这个技能的固定会话交互。"
                />
              ) : (
                messages.map((msg, idx) => (
                  <MessageItem
                    key={msg.id}
                    message={msg}
                    isLast={idx === messages.length - 1}
                    onOpenArtifact={openArtifact}
                    runProgressByToolCall={runProgressByToolCall}
                  />
                ))
              )}
              {running && !activeRunProgress && (
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  技能执行中...
                </div>
              )}
              <div ref={messagesEndRef} />
            </div>
          </div>

          {/* ── Artifact panel ── */}
          {artifactOpen && isLargeScreen && artifactData && (
            <div className="overflow-hidden rounded-2xl border border-border/70 shadow-sm">
              <ArtifactPanel data={artifactData} onClose={closeArtifact} />
            </div>
          )}
        </div>
      </Main>
    </>
  );
}

// ─── Message rendering ──────────────────────────────────────────────

function MessageItem({
  message,
  isLast,
  onOpenArtifact,
  runProgressByToolCall = {},
}: {
  message: ApiChatMessage;
  isLast: boolean;
  onOpenArtifact?: (data: any) => void;
  runProgressByToolCall?: Record<string, RunProgressState>;
}) {
  const isUser = message.role === "user";

  return (
    <div className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
      <div className={`max-w-[85%] rounded-lg px-4 py-2.5 ${
        isUser
          ? "bg-primary text-primary-foreground"
          : "bg-muted"
      }`}>
        {message.parts?.map((part, i) => {
          if (part.type === "text" && part.text) {
            if (isUser) {
              return <span key={i} className="text-sm whitespace-pre-wrap">{part.text}</span>;
            }
            // Try artifact parsing for assistant text
            const segments = parseMessageSegments(part.text);
            if (segments.some(s => s.type === "artifact")) {
              return (
                <div key={i}>
                  {segments.map((seg, si) =>
                    seg.type === "text" ? (
                      <MarkdownRenderer key={si} content={seg.content} />
                    ) : (
                      <ArtifactCard
                        key={si}
                        segment={seg}
                        artifactId={`${message.id}-art-${si}`}
                        isLatestAssistantMessage={isLast}
                        onOpenPanel={onOpenArtifact}
                        interactiveEnabled={true}
                      />
                    )
                  )}
                </div>
              );
            }
            return <MarkdownRenderer key={i} content={part.text} />;
          }
          if (part.type === "tool-invocation" && part.toolInvocation) {
            return (
              <ToolResultCard
                key={i}
                inv={part.toolInvocation}
                onOpenArtifact={onOpenArtifact}
                runProgress={runProgressByToolCall[String(part.toolInvocation.toolCallId || "")]}
              />
            );
          }
          return null;
        })}
      </div>
    </div>
  );
}

function ToolResultCard({
  inv,
  onOpenArtifact,
  runProgress,
}: {
  inv: { toolCallId: string; toolName: string; args: object; state: string; result?: string };
  onOpenArtifact?: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void;
  runProgress?: RunProgressState;
}) {
  const [open, setOpen] = useState(false);
  const parsedResult = inv.state === "result" ? parseRunSkillResult(inv.result) : null;

  const isRunSkill = inv.toolName === "run_skill";
  const outputText = typeof parsedResult?.output === "string" ? parsedResult.output : null;
  const hasOutput = !!outputText;
  const downloadArtifacts = parsedResult?.artifacts ?? [];
  const resultRunId = parsedResult?.run_id ?? null;
  const [detailState, setDetailState] = useState<{
    loaded: boolean;
    loading: boolean;
    error: string | null;
    detail: GeneralTaskDetail | null;
  }>({
    loaded: false,
    loading: false,
    error: null,
    detail: null,
  });
  const detailRequestRef = useRef<string | null>(null);
  const hasDownloadArtifacts = downloadArtifacts.length > 0 && !!resultRunId;
  const panelData = buildRunSkillPanelData(parsedResult, inv.toolCallId);
  const progressEvents = runProgress?.events ?? [];
  const lastProgress = progressEvents.length > 0 ? progressEvents[progressEvents.length - 1] : null;
  const showActionStrip = isRunSkill
    && inv.state === "result"
    && (hasDownloadArtifacts || !!panelData);
  const workflowTrace = detailState.detail?.workflow_trace ?? null;
  const isWorkflowRun = detailState.detail?.runtime_mode === "workflow";

  useEffect(() => {
    detailRequestRef.current = null;
    setDetailState({
      loaded: false,
      loading: false,
      error: null,
      detail: null,
    });
  }, [resultRunId]);

  useEffect(() => {
    if (
      !open
      || !isRunSkill
      || !resultRunId
      || detailState.loaded
      || detailState.loading
      || detailState.error
      || detailRequestRef.current === resultRunId
    ) {
      return;
    }

    let cancelled = false;
    detailRequestRef.current = resultRunId;
    setDetailState((current) => ({ ...current, loading: true, error: null }));

    void getGeneralTask(resultRunId)
      .then((detail) => {
        if (cancelled) return;
        setDetailState({
          loaded: true,
          loading: false,
          error: null,
          detail,
        });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setDetailState({
          loaded: false,
          loading: false,
          error: err instanceof Error ? err.message : "加载运行详情失败",
          detail: null,
        });
      });

    return () => {
      cancelled = true;
    };
  }, [detailState.error, detailState.loaded, detailState.loading, isRunSkill, open, resultRunId]);

  return (
    <div className="my-2">
      {showActionStrip ? (
        <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1">
          {hasDownloadArtifacts ? (
            downloadArtifacts.map((artifact, i: number) => (
              <Button
                key={`${artifact.path || artifact.name}-${i}`}
                variant="outline"
                size="sm"
                className="text-xs"
                onClick={() => {
                  if (!resultRunId) return;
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
            ))
          ) : null}
          {panelData && onOpenArtifact ? (
            <Button
              variant="link"
              size="sm"
              className="mt-0 h-auto p-0 text-xs"
              onClick={() => onOpenArtifact(panelData)}
            >
              在面板中打开
            </Button>
          ) : null}
        </div>
      ) : null}
      <Collapsible open={open} onOpenChange={setOpen}>
        <CollapsibleTrigger className="flex items-center gap-2 text-xs text-muted-foreground hover:text-foreground">
          {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
          {inv.state === "result" ? (
            <span className="text-green-600">✓</span>
          ) : (
            <Loader2 className="h-3 w-3 animate-spin" />
          )}
          <span>{isRunSkill ? parsedResult?.skill_name || "run_skill" : inv.toolName}</span>
          {isRunSkill && lastProgress ? (
            <span className="truncate text-muted-foreground/80">
              {lastProgress.label || lastProgress.event_type}
            </span>
          ) : null}
        </CollapsibleTrigger>
        <CollapsibleContent className="mt-2">
          {hasOutput ? (
            <div className="space-y-2 text-sm">
              {progressEvents.length > 0 ? <RunProgressList events={progressEvents} /> : null}
              <MarkdownRenderer content={outputText ?? ""} />
            </div>
          ) : (
            <div className="space-y-2">
              {progressEvents.length > 0 ? <RunProgressList events={progressEvents} /> : null}
              <pre className="text-xs bg-muted/50 p-2 rounded overflow-auto max-h-[200px] whitespace-pre-wrap">
                {inv.result || JSON.stringify(inv.args, null, 2)}
              </pre>
            </div>
          )}

          {resultRunId ? (
            <div className="mt-3 space-y-3 border-t border-border/60 pt-3">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Badge variant="outline">Run {resultRunId.slice(0, 8)}</Badge>
                {detailState.detail?.runtime_mode === "workflow" ? <Badge variant="info">Workflow</Badge> : null}
                {detailState.detail?.runtime_mode === "deep_agent" ? <Badge variant="secondary">Deep Agent</Badge> : null}
                {detailState.loading ? (
                  <span className="inline-flex items-center gap-1 text-muted-foreground">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    正在加载运行详情...
                  </span>
                ) : null}
              </div>

              {detailState.error ? (
                <div className="rounded-lg border border-danger-border bg-danger-bg px-3 py-3 text-xs text-danger-fg">
                  <div>{detailState.error}</div>
                  <Button
                    variant="link"
                    size="sm"
                    className="mt-1 h-auto p-0 text-xs text-danger-fg"
                    onClick={() => {
                      detailRequestRef.current = null;
                      setDetailState({
                        loaded: false,
                        loading: false,
                        error: null,
                        detail: null,
                      });
                    }}
                  >
                    重试加载运行详情
                  </Button>
                </div>
              ) : null}

              {detailState.detail?.error && detailState.detail.error !== outputText ? (
                <div className="rounded-lg border border-danger-border/70 bg-danger-bg px-3 py-3 text-xs text-danger-fg">
                  {detailState.detail.error}
                </div>
              ) : null}

              {isWorkflowRun && workflowTrace && workflowTrace.length > 0 ? (
                <WorkflowTracePanel trace={workflowTrace} mode="detail" defaultOpen />
              ) : null}

              {isWorkflowRun && detailState.loaded && (!workflowTrace || workflowTrace.length === 0) ? (
                <div className="rounded-lg border border-border/70 bg-muted/30 px-3 py-3 text-xs text-muted-foreground">
                  当前没有可展示的完整 workflow 轨迹。
                </div>
              ) : null}
            </div>
          ) : null}
        </CollapsibleContent>
      </Collapsible>
    </div>
  );
}
