"use client";

import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock3,
  Loader2,
  ShieldCheck,
  Square,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { AnswerSourceWorkspace } from "@/components/knowledge-sources/AnswerSourceWorkspace";
import type { KnowledgeGrounding } from "@/lib/knowledge-grounding";
import type { PiChatActivity, PiChatActivityAction, PiChatActivityStatus } from "@/lib/pi-chat-activity";
import { completionLabel } from "@/lib/pi-chat-activity";
import { cn } from "@/lib/utils";

type PendingExecutionProgress = {
  stage: string;
  message: string;
};

function durationLabel(ms: number | undefined): string {
  if (ms === undefined || !Number.isFinite(ms)) return "";
  if (ms < 1000) return "<1 秒";
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) return `${seconds} 秒`;
  return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}

function statusLabel(status: PiChatActivityStatus): string {
  if (status === "success") return "已完成";
  if (status === "degraded") return "已降级完成";
  if (status === "failed") return "未完成";
  if (status === "cancelled") return "已停止";
  return "进行中";
}

function StatusIcon({ status, small = false }: { status: PiChatActivityStatus; small?: boolean }) {
  const cls = small ? "size-3.5" : "size-4";
  if (status === "success") return <CheckCircle2 className={cn(cls, "text-success-fg")} aria-hidden="true" />;
  if (status === "degraded") return <AlertTriangle className={cn(cls, "text-warning-fg")} aria-hidden="true" />;
  if (status === "failed") return <XCircle className={cn(cls, "text-danger-fg")} aria-hidden="true" />;
  if (status === "cancelled") return <Square className={cn(cls, "text-muted-foreground")} aria-hidden="true" />;
  return <Loader2 className={cn(cls, "motion-safe:animate-spin text-primary")} aria-hidden="true" />;
}

function ActionRow({ action, now }: { action: PiChatActivityAction; now: number }) {
  const liveDuration = action.status === "running" && action.started_at
    ? Math.max(0, now - Date.parse(action.started_at))
    : action.duration_ms;
  return (
    <li className="relative flex gap-2.5 pb-4 last:pb-0" data-testid="pi-activity-action">
      <span className="relative z-10 mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-background">
        <StatusIcon status={action.status} small />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-start justify-between gap-2">
          <p className="min-w-0 break-words text-xs font-medium leading-5 text-foreground">{action.title}</p>
          <span className="shrink-0 text-[10px] leading-5 text-muted-foreground">
            {statusLabel(action.status)}
            {liveDuration !== undefined ? ` · ${durationLabel(liveDuration)}` : ""}
          </span>
        </div>
        {action.summary ? <p className="mt-0.5 break-words text-[11px] leading-4 text-muted-foreground">{action.summary}</p> : null}
      </div>
    </li>
  );
}

function ExecutionContent({
  activity,
  grounding,
  selectedRef,
  onSelectRef,
  onOpenOriginal,
  pendingKind,
  pendingProgress,
}: {
  activity?: PiChatActivity;
  grounding?: KnowledgeGrounding | null;
  selectedRef?: string | null;
  onSelectRef: (sourceRef: string) => void;
  onOpenOriginal?: (sourceRef: string) => void;
  pendingKind?: "kb_fast_answer";
  pendingProgress?: PendingExecutionProgress | null;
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
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <StatusIcon status={activity?.run_status || "running"} />
            <h2 className="text-sm font-semibold text-foreground">
              {isKbFastPending ? "本次检索" : "本次执行"}
            </h2>
          </div>
          <p className="mt-1 text-[11px] text-muted-foreground" aria-live="polite">
            {activity
              ? statusLabel(activity.run_status)
              : isKbFastPending && pendingProgress
                ? pendingProgress.message
                : "已提交，正在开始"}
            {activity?.summary.tool_calls ? ` · ${activity.summary.tool_calls} 个实际动作` : ""}
          </p>
        </div>
        {elapsed !== undefined ? (
          <Badge variant="outline" className="gap-1 text-[10px] font-normal">
            <Clock3 className="size-3" aria-hidden="true" />
            {durationLabel(elapsed)}
          </Badge>
        ) : null}
      </div>

      {activity ? (
        activity.actions.length > 0 ? (
          <ol className="relative before:absolute before:bottom-2 before:left-[9px] before:top-2 before:w-px before:bg-border">
            {activity.actions.map((action) => <ActionRow key={action.action_id} action={action} now={now} />)}
          </ol>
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
          本轮未能完成，已完成的动作记录仍保留。
        </div>
      ) : null}

      <AnswerSourceWorkspace
        grounding={grounding}
        selectedRef={selectedRef}
        onSelectRef={onSelectRef}
        onOpenOriginal={onOpenOriginal}
      />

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
    </div>
  );
}

export function PiChatExecutionRail(props: {
  activity?: PiChatActivity;
  grounding?: KnowledgeGrounding | null;
  selectedRef?: string | null;
  onSelectRef: (sourceRef: string) => void;
  onOpenOriginal?: (sourceRef: string) => void;
  pendingKind?: "kb_fast_answer";
  pendingProgress?: PendingExecutionProgress | null;
}) {
  const [mobileOpen, setMobileOpen] = useState(true);
  const label = props.activity
    ? `${statusLabel(props.activity.run_status)}${props.activity.summary.tool_calls ? ` · ${props.activity.summary.tool_calls} 个动作` : ""}`
    : props.pendingKind === "kb_fast_answer" && props.pendingProgress
      ? props.pendingProgress.message
      : "已提交，正在开始";
  return (
    <>
      <aside className="hidden self-start rounded-2xl border border-faint bg-surface-raised/85 p-4 shadow-sm xl:sticky xl:top-4 xl:block" data-testid="pi-execution-rail">
        <ExecutionContent {...props} />
      </aside>
      <Collapsible open={mobileOpen} onOpenChange={setMobileOpen} className="mt-4 rounded-2xl border border-faint bg-surface-raised/85 xl:hidden" data-testid="pi-execution-mobile">
        <CollapsibleTrigger className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left">
          <span>
            <span className="block text-sm font-semibold text-foreground">本次执行与引用</span>
            <span className="block text-[11px] text-muted-foreground">{label}</span>
          </span>
          {mobileOpen ? <ChevronDown className="size-4 text-muted-foreground" /> : <ChevronRight className="size-4 text-muted-foreground" />}
        </CollapsibleTrigger>
        <CollapsibleContent className="border-t border-faint px-4 py-4">
          <ExecutionContent {...props} />
        </CollapsibleContent>
      </Collapsible>
    </>
  );
}
