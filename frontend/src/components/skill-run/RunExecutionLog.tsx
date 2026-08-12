"use client";

import { useState } from "react";
import { AlertCircle, CheckCircle2, Clock3, FileText, Loader2, Search, Settings2 } from "lucide-react";
import type { SkillRunProgressEvent, SkillRunEvent } from "@/lib/api";
import { getUnifiedSkillRunEvents } from "@/lib/api";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { getSkillRunEventStatusMeta, getSkillRunStatusMeta, isTerminalSkillRunStatus } from "./skillRunStatus";

function formatTime(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("zh-CN", { hour12: false });
}

function eventIcon(event: SkillRunProgressEvent) {
  const status = String(event.status || "").toLowerCase();
  if (["failed", "error", "blocked", "cancelled"].includes(status)) return <AlertCircle className="size-4" />;
  if (["success", "succeeded", "done", "completed"].includes(status)) return <CheckCircle2 className="size-4" />;
  if (event.category === "artifact") return <FileText className="size-4" />;
  if (event.category === "tool" || event.category === "validation") return <Search className="size-4" />;
  if (status === "running" || status === "progress") return <Loader2 className="size-4 animate-spin" />;
  return <Clock3 className="size-4" />;
}

export function groupBusinessProgressEvents(events: SkillRunProgressEvent[]): SkillRunProgressEvent[] {
  const projected: SkillRunProgressEvent[] = [];
  const workflowGroupIndex = new Map<string, number>();
  for (const event of [...events].sort((left, right) => left.seq - right.seq)) {
    const mergeable = event.category === "workflow" && event.group.startsWith("workflow_step:");
    const existingIndex = mergeable ? workflowGroupIndex.get(event.group) : undefined;
    if (existingIndex === undefined) {
      projected.push(event);
      if (mergeable) workflowGroupIndex.set(event.group, projected.length - 1);
      continue;
    }
    const first = projected[existingIndex];
    projected[existingIndex] = {
      ...event,
      event_id: first.event_id || event.event_id,
      seq: first.seq,
      created_at: first.created_at || event.created_at,
    };
  }
  return projected;
}

function TechnicalEventDetails({ runId }: { runId: string }) {
  const [open, setOpen] = useState(false);
  const [events, setEvents] = useState<SkillRunEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleOpen = async (next: boolean) => {
    setOpen(next);
    if (!next || events.length > 0 || loading) return;
    setLoading(true);
    setError(null);
    try {
      const response = await getUnifiedSkillRunEvents(runId);
      setEvents(response.items || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "技术记录加载失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Collapsible open={open} onOpenChange={(next) => void handleOpen(next)}>
      <div className="rounded-[10px] border border-dashed border-faint bg-secondary">
        <CollapsibleTrigger asChild>
          <Button variant="ghost" className="h-auto w-full justify-between px-4 py-3">
            <span className="flex items-center gap-2 text-sm">
              <Settings2 className="size-4" />
              技术信息（仅能力作者与管理员）
            </span>
            <span className="text-xs text-muted-foreground">{open ? "收起" : "展开"}</span>
          </Button>
        </CollapsibleTrigger>
        <CollapsibleContent>
          <div className="space-y-2 border-t border-faint px-4 py-4">
            {loading ? <div className="text-sm text-muted-foreground">正在加载技术记录…</div> : null}
            {error ? <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert> : null}
            {events.map((event) => (
              <div key={event.event_id} className="rounded-[8px] border border-faint bg-surface px-3 py-3 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline">#{event.seq}</Badge>
                  <code>{event.event_type}</code>
                  <span className="text-muted-foreground">{event.label}</span>
                </div>
                {event.detail ? <p className="mt-2 whitespace-pre-wrap text-muted-foreground">{event.detail}</p> : null}
              </div>
            ))}
          </div>
        </CollapsibleContent>
      </div>
    </Collapsible>
  );
}

export function RunExecutionLog({
  runId,
  events,
  runStatus,
  eventCount,
  technicalAccess = false,
}: {
  runId: string;
  events: SkillRunProgressEvent[];
  runStatus?: string | null;
  eventCount?: number;
  technicalAccess?: boolean;
}) {
  const statusMeta = getSkillRunStatusMeta(runStatus);
  const terminal = isTerminalSkillRunStatus(runStatus);
  const displayedEvents = groupBusinessProgressEvents(events);

  return (
    <div className="space-y-4" data-testid="run-execution-log">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h2 className="text-base font-semibold">执行记录</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            像对话一样按时间说明执行到哪一步、得到了什么结果。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant={statusMeta.badge}>{statusMeta.label}</Badge>
          <Badge variant="outline">{eventCount ?? events.length} 条</Badge>
        </div>
      </div>

      <div className="max-h-[680px] space-y-3 overflow-y-auto pr-1" aria-label="业务执行记录">
        {displayedEvents.length > 0 ? displayedEvents.map((event) => {
          const eventStatus = getSkillRunEventStatusMeta(event.status);
          return (
            <article key={event.event_id || `${runId}-${event.seq}`} className="flex gap-4 rounded-[12px] border border-faint bg-surface px-4 py-4">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-full border border-faint bg-secondary text-primary">
                {eventIcon(event)}
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  {event.created_at ? <time className="text-xs tabular-nums text-muted-foreground">{formatTime(event.created_at)}</time> : null}
                  <h3 className="text-sm font-medium text-foreground">{event.title}</h3>
                  <Badge variant={eventStatus.badge} className="text-[10px]">{eventStatus.label}</Badge>
                </div>
                {event.summary ? <p className="mt-1.5 text-sm leading-6 text-muted-foreground">{event.summary}</p> : null}
              </div>
            </article>
          );
        }) : (
          <div className="rounded-[12px] border border-dashed border-faint px-4 py-10 text-center text-sm text-muted-foreground">
            {terminal ? "本次运行没有可展示的业务记录。" : "运行开始后，执行进度会逐段显示在这里。"}
          </div>
        )}
      </div>

      {technicalAccess ? <TechnicalEventDetails runId={runId} /> : null}
    </div>
  );
}
