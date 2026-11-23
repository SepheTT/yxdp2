"use client";

import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Loader2,
  ShieldCheck,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { AnswerSourceWorkspace } from "@/components/knowledge-sources/AnswerSourceWorkspace";
import type { KnowledgeGrounding } from "@/lib/knowledge-grounding";
import type { PiChatActivity, PiChatActivityStatus } from "@/lib/pi-chat-activity";
import { completionLabel } from "@/lib/pi-chat-activity";
import { ExecutionProcessCard, ExecutionTimeline } from "./ExecutionTimeline";

type PendingExecutionProgress = {
  stage: string;
  message: string;
};

function statusLabel(status: PiChatActivityStatus): string {
  if (status === "success") return "已完成";
  if (status === "degraded") return "已降级完成";
  if (status === "failed") return "未完成";
  if (status === "cancelled") return "已停止";
  return "进行中";
}

function ExecutionContent({
  activity,
  grounding,
  selectedRef,
  onSelectRef,
  onOpenOriginal,
  pendingKind,
  pendingProgress,
  taskRoute = false,
}: {
  activity?: PiChatActivity;
  grounding?: KnowledgeGrounding | null;
  selectedRef?: string | null;
  onSelectRef: (sourceRef: string) => void;
  onOpenOriginal?: (sourceRef: string) => void;
  pendingKind?: "kb_fast_answer" | "task";
  pendingProgress?: PendingExecutionProgress | null;
  /** The in-flight request carried a capability or files (task handling). */
  taskRoute?: boolean;
}) {
  const [adminOpen, setAdminOpen] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (activity?.run_status !== "running") return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [activity?.run_status]);
  const elapsed = useMemo(() => {
    if (!activity?.started_at) return activity?.duration_ms;
    return activity.run_status === "running"
      ? Math.max(0, now - Date.parse(activity.started_at))
      : activity.duration_ms;
  }, [activity, now]);
  const isKbFastPending = !activity && pendingKind === "kb_fast_answer";

  return (
    <>
    <ExecutionProcessCard
      modeLabel={isKbFastPending ? "资料检索" : taskRoute || pendingKind === "task" || activity?.actions.some(action => action.kind === "skill_call") ? "任务处理" : "回答与核对"}
      status={activity?.run_status || "running"}
      durationMs={elapsed}
      count={activity?.actions.length || 0}
      summary={activity
        ? `${statusLabel(activity.run_status)}${activity.summary.tool_calls ? ` · ${activity.summary.tool_calls} 个实际动作` : ""}`
        : isKbFastPending && pendingProgress ? pendingProgress.message : "已提交，正在开始"}
      testId="pi-execution-rail"
    >
      {activity ? (
        activity.actions.length > 0 ? (
          <ExecutionTimeline rowTestId="pi-activity-action" steps={activity.actions.map(action => ({
            id: action.action_id, title: action.title, summary: action.summary, status: action.status,
            durationMs: action.status === "running" && action.started_at
              ? Math.max(0, now - Date.parse(action.started_at)) : action.duration_ms,
          }))} />
        ) : (
          <div className="flex items-center gap-2 rounded-xl bg-surface-subtle/65 px-3 py-2.5 text-xs text-muted-foreground">
            {activity.run_status === "running" ? <Loader2 className="size-3.5 motion-safe:animate-spin" /> : <Check className="size-3.5" />}
            {activity.run_status === "running" ? "正在处理；尚未执行外部工具" : "本轮无需执行外部工具"}
          </div>
        )
      ) : isKbFastPending && pendingProgress ? (
        <div
          className="h-1.5 overflow-hidden rounded-full bg-surface-subtle"
          data-testid="pi-kb-fast-progress"
          data-stage={pendingProgress.stage}
          aria-hidden="true"
        >
          <div className="h-full w-full animate-pulse rounded-full bg-primary/30 motion-reduce:animate-none" />
        </div>
      ) : (
        <div className="space-y-2" data-testid="pi-activity-skeleton" aria-label="执行正在开始">
          <div className="h-2.5 w-3/4 animate-pulse rounded bg-surface-subtle motion-reduce:animate-none" />
          <div className="h-2.5 w-1/2 animate-pulse rounded bg-surface-subtle motion-reduce:animate-none" />
        </div>
      )}

      {activity?.run_status === "failed" ? (
        <div className="flex items-start gap-2 rounded-xl bg-danger-bg px-3 py-2 text-xs leading-5 text-danger-fg">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          {activity.actions.find(action => action.action_id === "finalization" && action.status === "failed")?.summary || "本轮未能完成，已完成的动作记录仍保留。"}
        </div>
      ) : null}

      {activity?.admin ? (
        <Collapsible open={adminOpen} onOpenChange={setAdminOpen}>
          <CollapsibleTrigger asChild>
            <Button variant="ghost" size="sm" className="h-7 w-full justify-between px-2 text-xs text-muted-foreground">
              <span className="flex items-center gap-1.5"><ShieldCheck className="size-3.5" />技术详情</span>
              {adminOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
            </Button>
          </CollapsibleTrigger>
          <CollapsibleContent>
            <dl className="mt-1 space-y-1 rounded-xl bg-surface-subtle/65 px-3 py-2 font-mono text-[10px] leading-4 text-muted-foreground">
              <div><dt className="inline text-foreground">Run </dt><dd className="inline break-all">{activity.admin.run_id}</dd></div>
              <div><dt className="inline text-foreground">Completion </dt><dd className="inline">{completionLabel(activity.admin.verification)}</dd></div>
              <div><dt className="inline text-foreground">Model calls </dt><dd className="inline">{activity.admin.model_calls}</dd></div>
              {activity.admin.finalization_receipt_id ? <div><dt className="inline text-foreground">Finalization </dt><dd className="inline break-all">{activity.admin.finalization_receipt_id}</dd></div> : null}
              {activity.admin.completion_receipt_id ? <div><dt className="inline text-foreground">Receipt </dt><dd className="inline break-all">{activity.admin.completion_receipt_id}</dd></div> : null}
            </dl>
          </CollapsibleContent>
        </Collapsible>
      ) : null}
    </ExecutionProcessCard>
      <AnswerSourceWorkspace
        grounding={grounding}
        selectedRef={selectedRef}
        onSelectRef={onSelectRef}
        onOpenOriginal={onOpenOriginal}
      />

    </>
  );
}

export function PiChatExecutionRail(props: {
  activity?: PiChatActivity;
  grounding?: KnowledgeGrounding | null;
  selectedRef?: string | null;
  onSelectRef: (sourceRef: string) => void;
  onOpenOriginal?: (sourceRef: string) => void;
  pendingKind?: "kb_fast_answer" | "task";
  pendingProgress?: PendingExecutionProgress | null;
  /** The in-flight request carried a capability or files (task handling). */
  taskRoute?: boolean;
}) {
  return <ExecutionContent {...props} />;
}
