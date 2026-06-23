"use client";

import {
  AlertTriangle,
  Brain,
  CheckCircle2,
  Clock3,
  FileText,
  ListChecks,
  Loader2,
  Wrench,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import type { SkillRunEvent } from "@/lib/api";
import { cn } from "@/lib/utils";
import { getSkillRunStatusMeta, isTerminalSkillRunStatus } from "./skillRunStatus";
import {
  mapSkillRunEventsToTimeline,
  pickCurrentTimelineItem,
  type ExecutionTimelineCategory,
  type ExecutionTimelineItem,
} from "./runExecutionTimeline";

function formatEventTime(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);
}

function statusIcon(item: ExecutionTimelineItem | null, runStatus?: string | null) {
  const status = String(item?.status || runStatus || "").toLowerCase();
  if (["failed", "error", "blocked", "cancelled"].includes(status)) {
    return <AlertTriangle className="size-4 text-rose-600" />;
  }
  if (["success", "done", "completed"].includes(status) || item?.eventType === "completed") {
    return <CheckCircle2 className="size-4 text-emerald-600" />;
  }
  if (item) {
    return <Loader2 className="size-4 animate-spin text-primary" />;
  }
  return <Clock3 className="size-4 text-muted-foreground" />;
}

function categoryIcon(category: ExecutionTimelineCategory) {
  switch (category) {
    case "llm":
      return <Brain className="size-3.5" />;
    case "tool":
      return <Wrench className="size-3.5" />;
    case "artifact":
      return <FileText className="size-3.5" />;
    case "validation":
      return <ListChecks className="size-3.5" />;
    case "workflow":
    case "system":
    case "unknown":
    default:
      return <Clock3 className="size-3.5" />;
  }
}

function categoryLabel(category: ExecutionTimelineCategory): string {
  switch (category) {
    case "llm":
      return "模型";
    case "tool":
      return "工具";
    case "artifact":
      return "产物";
    case "validation":
      return "校验";
    case "workflow":
      return "流程";
    case "system":
      return "系统";
    case "unknown":
    default:
      return "事件";
  }
}

function TimelineRow({ item }: { item: ExecutionTimelineItem }) {
  const time = formatEventTime(item.time);
  return (
    <div className="flex gap-3 rounded-[10px] border border-border-faint bg-background px-3 py-3">
      <div className="mt-0.5 flex size-7 items-center justify-center rounded-full bg-secondary text-muted-foreground">
        {categoryIcon(item.category)}
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-medium text-foreground">{item.title}</span>
          <Badge variant="outline" className="text-[10px]">{categoryLabel(item.category)}</Badge>
          <span className="text-xs text-muted-foreground">#{item.seq}</span>
        </div>
        {item.subtitle ? (
          <div className="mt-1 text-xs text-muted-foreground">{item.subtitle}</div>
        ) : null}
      </div>
      {time ? <div className="whitespace-nowrap text-xs text-muted-foreground">{time}</div> : null}
    </div>
  );
}

export function RunExecutionTimelinePanel({
  events,
  runStatus,
  className,
}: {
  events: SkillRunEvent[];
  runStatus?: string | null;
  className?: string;
}) {
  const timelineItems = mapSkillRunEventsToTimeline(events);
  const currentItem = pickCurrentTimelineItem(timelineItems, runStatus);
  const runStatusMeta = getSkillRunStatusMeta(runStatus);
  const isTerminal = isTerminalSkillRunStatus(runStatus);
  const visibleItems = timelineItems.length > 12 ? timelineItems.slice(-12) : timelineItems;

  const currentTitle = currentItem
    ? currentItem.title
    : isTerminal
      ? "运行已结束"
      : "等待执行事件";
  const currentSubtitle = currentItem?.subtitle
    || (timelineItems.length > 12 ? `显示最近 12 条，共 ${timelineItems.length} 条` : undefined)
    || (!currentItem && !isTerminal ? "任务创建后会在这里显示规划、工具调用和产物生成进度。" : undefined);

  return (
    <div
      className={cn("space-y-4 rounded-[12px] border border-border-faint bg-secondary px-4 py-4", className)}
      data-testid="run-execution-timeline-panel"
    >
      <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
        <div className="space-y-1">
          <div className="text-sm font-medium text-foreground">执行过程</div>
          <div className="text-xs text-muted-foreground">
            展示可确认的步骤、工具调用、校验和产物生成；原始事件在高级调试中查看。
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={runStatusMeta.badge}>{runStatusMeta.label}</Badge>
          <Badge variant="outline">{timelineItems.length} 条事件</Badge>
        </div>
      </div>

      <div className="flex gap-3 rounded-[12px] border border-border-faint bg-background px-4 py-4">
        <div className="mt-0.5 flex size-8 items-center justify-center rounded-full bg-secondary">
          {statusIcon(currentItem, runStatus)}
        </div>
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium text-foreground">{currentTitle}</div>
          {currentSubtitle ? (
            <div className="mt-1 text-sm text-muted-foreground">{currentSubtitle}</div>
          ) : null}
        </div>
      </div>

      {visibleItems.length > 0 ? (
        <div className="space-y-2">
          {visibleItems.map((item) => (
            <TimelineRow key={item.id} item={item} />
          ))}
        </div>
      ) : (
        <div className="rounded-[12px] border border-dashed border-border-faint bg-background px-4 py-6 text-sm text-muted-foreground">
          暂无执行事件；如果任务仍在运行，可以点击“刷新”或等待自动更新。
        </div>
      )}
    </div>
  );
}
