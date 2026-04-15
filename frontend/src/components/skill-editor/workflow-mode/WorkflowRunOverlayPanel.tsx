"use client";

import { Loader2, X } from "lucide-react";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { GeneralTaskAuditItem, GeneralTaskDetail } from "@/lib/api";
import {
  formatWorkflowRunDuration,
  formatWorkflowRunTimestamp,
  getWorkflowRunStatusLabel,
  getWorkflowRunStatusVariant,
} from "./workflow-run-presenters";

function getRuntimeModeLabel(mode?: string | null): string | null {
  if (!mode) return null;
  if (mode === "default") return "标准";
  if (mode === "deep_agent") return "深度代理";
  if (mode === "workflow") return "流程";
  return mode;
}

type WorkflowRunOverlayPanelProps = {
  recentWorkflowRuns: GeneralTaskAuditItem[];
  recentRunsLoading: boolean;
  recentRunsError: string | null;
  selectedRunOverlayId: string | null;
  selectedRunOverlaySummary: GeneralTaskAuditItem | null;
  selectedRunOverlayDetail: GeneralTaskDetail | null;
  selectedRunOverlayLoading: boolean;
  selectedRunOverlayError: string | null;
  selectedRunOverlayLabel: string;
  onReload: () => void;
  onClear: () => void;
  onSelectRun: (runId: string) => void;
};

export function WorkflowRunOverlayPanel({
  recentWorkflowRuns,
  recentRunsLoading,
  recentRunsError,
  selectedRunOverlayId,
  selectedRunOverlaySummary,
  selectedRunOverlayDetail,
  selectedRunOverlayLoading,
  selectedRunOverlayError,
  selectedRunOverlayLabel,
  onReload,
  onClear,
  onSelectRun,
}: WorkflowRunOverlayPanelProps) {
  return (
    <PageSectionCard
      title="历史运行"
      description="选一条最近运行，把执行状态同步到画布和右侧面板里。运行中的流程会自动刷新。"
      action={(
        <div className="flex gap-2">
          <Button variant="ghost" size="sm" onClick={onReload}>
            <Loader2 className={cn("h-3.5 w-3.5", recentRunsLoading ? "animate-spin" : "")} />
            刷新
          </Button>
          {selectedRunOverlayId ? (
            <Button variant="ghost" size="sm" onClick={onClear}>
              <X className="h-3.5 w-3.5" />
              清除
            </Button>
          ) : null}
        </div>
      )}
    >
      <div className="space-y-3 px-5 py-4">
        {recentRunsError ? (
          <div className="rounded-lg border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
            {recentRunsError}
          </div>
        ) : null}

        {selectedRunOverlaySummary || selectedRunOverlayDetail ? (
          <div className="space-y-2 rounded-lg border border-info-border bg-info-bg/30 px-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <Badge variant="info">当前回放</Badge>
                <Badge variant={getWorkflowRunStatusVariant(selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status)}>
                  {getWorkflowRunStatusLabel(selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status)}
                </Badge>
                <span className="truncate text-xs text-muted-foreground">{selectedRunOverlayLabel}</span>
              </div>
              {formatWorkflowRunDuration(selectedRunOverlaySummary?.duration_ms ?? selectedRunOverlayDetail?.duration_ms) ? (
                <span className="text-xs text-muted-foreground">
                  {formatWorkflowRunDuration(selectedRunOverlaySummary?.duration_ms ?? selectedRunOverlayDetail?.duration_ms)}
                </span>
              ) : null}
            </div>

            {selectedRunOverlayLoading ? (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" />
                正在加载这次流程运行的详细轨迹...
              </div>
            ) : selectedRunOverlayError ? (
              <div className="rounded-lg border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
                {selectedRunOverlayError}
              </div>
            ) : selectedRunOverlayDetail?.workflow_trace?.length ? (
              <WorkflowTracePanel trace={selectedRunOverlayDetail.workflow_trace} mode="summary" />
            ) : (
              <div className="rounded-lg border border-border-faint bg-background px-3 py-3 text-sm text-muted-foreground">
                这次运行暂时还没有可展示到画布上的执行记录；如果是刚发起的运行，等待一会儿后会自动刷新。
              </div>
            )}
          </div>
        ) : (
          <div className="rounded-lg border border-dashed border-border-faint bg-secondary px-4 py-6 text-sm text-muted-foreground">
            还没有选中要查看的运行记录。可以从下面最近运行里选一条，把执行状态同步到画布节点上。
          </div>
        )}

        {recentRunsLoading && recentWorkflowRuns.length === 0 ? (
          <div className="flex items-center justify-center py-6 text-sm text-muted-foreground">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            正在加载最近运行...
          </div>
        ) : null}

        {!recentRunsLoading && recentWorkflowRuns.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border-faint bg-secondary px-4 py-6 text-sm text-muted-foreground">
            这个流程还没有历史运行。发布并跑过一次后，就可以把运行轨迹覆盖到画布上。
          </div>
        ) : null}

        {recentWorkflowRuns.length > 0 ? (
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <label className="text-xs font-medium text-muted-foreground">最近运行</label>
              <span className="text-xs text-muted-foreground">{recentWorkflowRuns.length} 条</span>
            </div>
            <div className="space-y-1.5">
              {recentWorkflowRuns.map((run) => (
                <button
                  key={run.run_id}
                  type="button"
                  className={cn(
                    "flex w-full items-start gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors",
                    selectedRunOverlayId === run.run_id
                      ? "border-info-border bg-info-bg/30"
                      : "border-border-faint bg-background hover:bg-secondary",
                  )}
                  onClick={() => onSelectRun(run.run_id)}
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant={getWorkflowRunStatusVariant(run.status)}>
                        {getWorkflowRunStatusLabel(run.status)}
                      </Badge>
                      {getRuntimeModeLabel(run.runtime_mode) ? <Badge variant="outline">{getRuntimeModeLabel(run.runtime_mode)}</Badge> : null}
                      <span className="text-xs text-muted-foreground">
                        {formatWorkflowRunTimestamp(run.created_at)}
                      </span>
                    </div>
                    <div className="font-mono text-[11px] text-foreground/80">#{run.run_id.slice(0, 8)}</div>
                    {run.error_text ? (
                      <p className="line-clamp-2 text-xs text-danger-fg">{run.error_text}</p>
                    ) : (
                      <p className="text-xs text-muted-foreground">
                        {formatWorkflowRunDuration(run.duration_ms) || "等待写入时长"}
                      </p>
                    )}
                  </div>
                </button>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    </PageSectionCard>
  );
}

export default WorkflowRunOverlayPanel;
