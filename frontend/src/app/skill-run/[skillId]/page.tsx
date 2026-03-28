"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { toast } from "sonner";
import {
  type ChatSession,
  type SkillRunConfig,
  getChatSession,
  getSkillRunConfig,
  resolvePinnedSession,
  newPinnedSession,
  toInitialMessages,
} from "@/lib/api";
import type { FieldSchema } from "@/components/skill-editor/types";
import type { RunProgressState } from "@/lib/run-progress";
import { ChatView, type ChatViewHandle } from "@/components/chat/ChatView";
import { SkillRunBar } from "@/components/skill-run/SkillRunBar";
import { StructuredInputBar } from "@/components/skill-run/StructuredInputBar";
import { Skeleton } from "@/components/ui/skeleton";
import { RunHistoryDrawer } from "@/components/chat/RunHistoryDrawer";

// ─── Helpers ────────────────────────────────────────────────────

function parseInputFields(config: SkillRunConfig): FieldSchema[] {
  const schema = config.input_schema;
  if (!schema) return [];
  if (Array.isArray(schema)) return schema as FieldSchema[];
  if (Array.isArray(schema.fields)) return schema.fields as FieldSchema[];
  return [];
}

function buildDefaults(fields: FieldSchema[]): Record<string, string> {
  const defaults: Record<string, string> = {};
  for (const f of fields) defaults[f.key] = (f.defaultValue as string) || "";
  return defaults;
}

// ─── Page ───────────────────────────────────────────────────────

export default function SkillRunWorkspacePage() {
  const params = useParams<{ skillId: string }>();
  const skillId = params.skillId;

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [config, setConfig] = useState<SkillRunConfig | null>(null);
  const [session, setSession] = useState<ChatSession | null>(null);
  const [initialMessages, setInitialMessages] = useState<ReturnType<typeof toInitialMessages>>([]);
  const [initialRunProgress, setInitialRunProgress] = useState<Record<string, RunProgressState>>({});
  const [formValues, setFormValues] = useState<Record<string, string>>({});

  const [runHistoryOpen, setRunHistoryOpen] = useState(false);
  const chatViewRef = useRef<ChatViewHandle>(null);

  const fields = useMemo(() => (config ? parseInputFields(config) : []), [config]);

  // ── Load config + resolve session + load messages ──

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const cfg = await getSkillRunConfig(skillId);
      setConfig(cfg);

      const flds = parseInputFields(cfg);
      const defaults = buildDefaults(flds);
      setFormValues(defaults);

      // Resolve pinned session (may fail 409 for archived skill with no session)
      let sess: ChatSession | null = null;
      try {
        sess = await resolvePinnedSession(skillId);
      } catch (resolveErr: any) {
        // Archived skill with no existing session — show read-only without messages
        if (resolveErr?.status === 409 || cfg.block_reason === "archived") {
          setSession(null);
          setLoading(false);
          return;
        }
        throw resolveErr;
      }
      setSession(sess);

      // Restore form from pinned_inputs_json
      if (sess.pinned_inputs_json) {
        try {
          const saved = JSON.parse(sess.pinned_inputs_json);
          if (saved && typeof saved === "object") {
            setFormValues({ ...defaults, ...saved });
          }
        } catch { /* ignore bad JSON */ }
      }

      // Load messages
      const full = await getChatSession(sess.session_id);
      setInitialMessages(toInitialMessages(full.messages || []));
      setInitialRunProgress(full.runProgressByToolCall ?? {});
    } catch (err: any) {
      setError(err?.message || "加载失败");
    } finally {
      setLoading(false);
    }
  }, [skillId]);

  useEffect(() => { void loadAll(); }, [loadAll]);

  // ── Submit blocked reason (structured input validation) ──

  const submitBlockedReason = useMemo(() => {
    if (fields.length === 0) return null;
    const missing = fields.filter((f) => f.required && !(formValues[f.key] || "").trim());
    if (missing.length === 0) return null;
    return `请先填写必填项：${missing.map((f) => f.label || f.key).join("、")}`;
  }, [fields, formValues]);

  // ── "重新开始" ──

  const handleNewChat = useCallback(async () => {
    if (!session) return;
    try {
      const newSess = await newPinnedSession(session.session_id);
      setSession(newSess);
      setInitialMessages([]);
      setInitialRunProgress({});
      // Reset form to defaults
      if (config) {
        setFormValues(buildDefaults(parseInputFields(config)));
      }
    } catch (err: any) {
      toast.error(err?.message || "新建对话失败");
    }
  }, [session, config]);

  // ── RunHistoryDrawer handlers ──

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

  // ── Render ──

  if (loading) {
    return (
      <div className="flex flex-col h-full">
        <div className="border-b border-border/70 px-4 py-3">
          <Skeleton className="h-5 w-40" />
          <Skeleton className="h-3 w-60 mt-1" />
        </div>
        <div className="flex-1 p-8">
          <Skeleton className="h-20 w-full" />
          <Skeleton className="h-20 w-3/4 mt-4" />
        </div>
      </div>
    );
  }

  if (error || !config) {
    return (
      <div className="flex items-center justify-center h-full text-destructive">
        {error || "加载失败"}
      </div>
    );
  }

  const isArchived = config.block_reason === "archived" || config.status === "archived";

  // Archived skill with no existing session — show notice without ChatView
  if (!session && isArchived) {
    return (
      <div className="flex flex-col h-full overflow-hidden">
        <SkillRunBar
          skillName={config.skill_name}
          clinicalIntent={config.clinical_intent}
          runtimeMode={config.runtime_mode}
          onOpenRunHistory={() => {}}
          onNewChat={() => {}}
        />
        <div className="flex-1 flex items-center justify-center text-muted-foreground">
          该技能已下线，没有历史对话记录
        </div>
      </div>
    );
  }

  if (!session) {
    return (
      <div className="flex items-center justify-center h-full text-destructive">
        加载失败
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <SkillRunBar
        skillName={config.skill_name}
        clinicalIntent={config.clinical_intent}
        runtimeMode={config.runtime_mode}
        onOpenRunHistory={handleOpenRunHistory}
        onNewChat={handleNewChat}
      />

      <StructuredInputBar
        fields={fields}
        values={formValues}
        onChange={setFormValues}
      />

      <div className="flex-1 overflow-hidden">
        <ChatView
          ref={chatViewRef}
          key={session.session_id}
          sessionId={session.session_id}
          session={session}
          initialMessages={initialMessages}
          initialRunProgressByToolCall={initialRunProgress}
          models={[]}
          skills={[]}
          onSessionUpdate={setSession}
          pinnedInputs={!isArchived && fields.length > 0 ? formValues : undefined}
          submitBlockedReason={!isArchived ? submitBlockedReason : undefined}
          readOnly={isArchived}
          readOnlyNotice={isArchived ? "该技能已下线，请联系管理员" : undefined}
          onRunHistoryOpen={handleOpenRunHistory}
          onArtifactOpen={() => setRunHistoryOpen(false)}
        />
      </div>

      <RunHistoryDrawer
        sessionId={session.session_id}
        activeSessionId={session.session_id}
        scope="skill"
        open={runHistoryOpen}
        onClose={() => setRunHistoryOpen(false)}
        onOpenArtifact={handleOpenArtifactFromHistory}
        onScrollToToolCall={handleScrollToToolCall}
      />
    </div>
  );
}
