"use client";

import { useState } from "react";
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";
import {
  getLatestRunProgressEvent,
  isTerminalRunProgressState,
  type RunProgressEvent,
  type RunProgressState,
} from "@/lib/run-progress";

function RunProgressStatusIcon({ runProgress }: { runProgress: RunProgressState }) {
  const latest = getLatestRunProgressEvent(runProgress);
  const status = runProgress.status || latest?.status || "";
  if (status === "error" || status === "failed") {
    return <AlertTriangle className="size-4 text-amber-600" />;
  }
  if (status === "done" || status === "success") {
    return <CheckCircle2 className="size-4 text-green-600" />;
  }
  return <Loader2 className="size-4 animate-spin text-primary" />;
}

function RunProgressStatusLabel({ runProgress }: { runProgress: RunProgressState }) {
  const latest = getLatestRunProgressEvent(runProgress);
  const status = runProgress.status || latest?.status || "";
  if (status === "error" || status === "failed") {
    return <Badge variant="outline" className="border-amber-300 bg-amber-50 text-amber-700">失败</Badge>;
  }
  if (status === "done" || status === "success") {
    return <Badge variant="outline" className="border-green-300 bg-green-50 text-green-700">完成</Badge>;
  }
  return <Badge variant="outline" className="border-blue-300 bg-blue-50 text-blue-700">进行中</Badge>;
}

export function RunProgressList({
  events,
  className,
}: {
  events: RunProgressEvent[];
  className?: string;
}) {
  return (
    <div className={cn("rounded-md border border-border/70 bg-muted/30 p-2 text-[11px] text-muted-foreground", className)}>
      {events.map((event) => (
        <div key={event.seq} className="truncate">
          {event.status === "error" ? "!" : event.status === "done" ? "✓" : "·"} {event.label || event.event_type}
          {event.detail ? <span className="font-mono opacity-80"> - {event.detail}</span> : ""}
        </div>
      ))}
    </div>
  );
}

export function RunStatusStrip({
  runProgress,
  title = "当前运行",
  toolLabel,
  className,
  defaultOpen = false,
}: {
  runProgress: RunProgressState;
  title?: string;
  toolLabel?: string;
  className?: string;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const latest = getLatestRunProgressEvent(runProgress);

  if (!latest && runProgress.events.length === 0) {
    return null;
  }

  const isTerminal = isTerminalRunProgressState(runProgress);
  const summary = latest?.label || latest?.event_type || (isTerminal ? "已结束" : "执行中");

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <div className={cn("rounded-2xl border border-border/70 bg-card/90 shadow-sm", className)}>
        <div className="flex items-start gap-3 px-4 py-3">
          <div className="mt-0.5">
            <RunProgressStatusIcon runProgress={runProgress} />
          </div>
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <div className="text-sm font-medium text-foreground">{title}</div>
              {toolLabel ? (
                <Badge variant="secondary" className="bg-background text-[10px]">
                  {toolLabel}
                </Badge>
              ) : null}
              <RunProgressStatusLabel runProgress={runProgress} />
            </div>
            <div className="text-sm text-foreground">{summary}</div>
            {latest?.detail ? (
              <div className="line-clamp-2 text-xs text-muted-foreground">{latest.detail}</div>
            ) : null}
          </div>
          <CollapsibleTrigger className="inline-flex items-center gap-1 text-xs text-muted-foreground transition-colors hover:text-foreground">
            {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
            时间线
          </CollapsibleTrigger>
        </div>
        <CollapsibleContent>
          <div className="border-t border-border/70 px-4 py-3">
            <RunProgressList events={runProgress.events} />
          </div>
        </CollapsibleContent>
      </div>
    </Collapsible>
  );
}
