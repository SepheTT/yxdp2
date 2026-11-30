"use client";

/** 任务状态徽章 + 进度条（任务中心通用）。 */
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import {
  TASK_ASSIGNEE_STATUS_LABELS,
  TASK_REVIEW_STATUS_LABELS,
  TASK_STATUS_LABELS,
} from "@/lib/hospital-api";

const STATUS_STYLES: Record<string, string> = {
  pending: "bg-amber-50 text-amber-700 border-amber-200",
  in_progress: "bg-blue-50 text-blue-700 border-blue-200",
  submitted: "bg-purple-50 text-purple-700 border-purple-200",
  completed: "bg-green-50 text-green-700 border-green-200",
  cancelled: "bg-slate-100 text-slate-500 border-slate-200",
};

export function TaskStatusBadge({ status, assignee = false, className }: {
  status: string | null | undefined;
  /** true=执行人状态（我的任务视角），false=任务状态 */
  assignee?: boolean;
  className?: string;
}) {
  const labels = assignee ? TASK_ASSIGNEE_STATUS_LABELS : TASK_STATUS_LABELS;
  const code = status || "pending";
  return (
    <Badge variant="outline" className={cn("shrink-0 font-normal", STATUS_STYLES[code], className)}>
      {labels[code] || code}
    </Badge>
  );
}

export function ReviewStatusBadge({ status }: { status: string | null | undefined }) {
  const code = status || "pending";
  return (
    <Badge variant="outline" className={cn("shrink-0 font-normal", STATUS_STYLES[code] || STATUS_STYLES.submitted)}>
      {TASK_REVIEW_STATUS_LABELS[code] || code}
    </Badge>
  );
}

export function TaskProgressBar({ done, total, className }: {
  done: number; total: number; className?: string;
}) {
  if (!total) return null;
  const percent = Math.min(100, Math.round((done / total) * 100));
  return (
    <div className={cn("flex items-center gap-2", className)}>
      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-100">
        <div
          className={cn("h-full rounded-full transition-all", percent >= 100 ? "bg-green-500" : "bg-primary")}
          style={{ width: `${percent}%` }}
        />
      </div>
      <span className="whitespace-nowrap text-xs text-slate-400">{done}/{total}</span>
    </div>
  );
}
