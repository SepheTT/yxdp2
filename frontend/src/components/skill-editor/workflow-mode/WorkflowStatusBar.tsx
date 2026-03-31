"use client";

import type { ReactNode } from "react";
import { Activity, AlertTriangle, CheckCircle2, GitBranch, Layers3 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import {
  getWorkflowRunStatusLabel,
  getWorkflowRunStatusVariant,
} from "./workflow-run-presenters";

type WorkflowStatusBarProps = {
  totalSteps: number;
  issueCount: number;
  warningCount: number;
  selectedVersionLabel?: string | null;
  latestPublishedLabel?: string | null;
  lastRunStatus?: string | null;
  lastRunLabel?: string | null;
  className?: string;
};

function StatusItem({
  icon,
  label,
  children,
}: {
  icon: ReactNode;
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="flex items-center gap-2 rounded-2xl border border-border/70 bg-background/70 px-3 py-2">
      <span className="text-muted-foreground">{icon}</span>
      <span className="text-xs text-muted-foreground">{label}</span>
      <div className="flex items-center gap-2">{children}</div>
    </div>
  );
}

export function WorkflowStatusBar({
  totalSteps,
  issueCount,
  warningCount,
  selectedVersionLabel,
  latestPublishedLabel,
  lastRunStatus,
  lastRunLabel,
  className,
}: WorkflowStatusBarProps) {
  return (
    <div className={cn("shrink-0 rounded-[24px] border border-border/70 bg-card/90 px-4 py-3 shadow-sm", className)}>
      <div className="flex flex-wrap items-center gap-2">
        <StatusItem icon={<Layers3 className="h-4 w-4" />} label="步骤">
          <Badge variant="outline">{totalSteps}</Badge>
        </StatusItem>

        <StatusItem icon={<AlertTriangle className="h-4 w-4" />} label="就绪度">
          {issueCount > 0 ? <Badge variant="danger">待补齐 {issueCount}</Badge> : <Badge variant="success">结构完整</Badge>}
          {warningCount > 0 ? <Badge variant="warning">提醒 {warningCount}</Badge> : null}
        </StatusItem>

        {selectedVersionLabel ? (
          <StatusItem icon={<GitBranch className="h-4 w-4" />} label="当前版本">
            <Badge variant="secondary">{selectedVersionLabel}</Badge>
            {latestPublishedLabel && latestPublishedLabel !== selectedVersionLabel ? (
              <Badge variant="success">已发布 {latestPublishedLabel}</Badge>
            ) : null}
          </StatusItem>
        ) : null}

        <StatusItem icon={<Activity className="h-4 w-4" />} label="最近运行">
          {lastRunStatus ? (
            <Badge variant={getWorkflowRunStatusVariant(lastRunStatus)}>
              {getWorkflowRunStatusLabel(lastRunStatus)}
            </Badge>
          ) : (
            <Badge variant="outline">暂无运行</Badge>
          )}
          {lastRunLabel ? (
            <span className="text-xs text-muted-foreground">{lastRunLabel}</span>
          ) : null}
        </StatusItem>

        {issueCount === 0 && warningCount === 0 ? (
          <div className="ml-auto flex items-center gap-2 text-xs text-success-fg">
            <CheckCircle2 className="h-4 w-4" />
            可以继续保存、发布或回看历史运行。
          </div>
        ) : null}
      </div>
    </div>
  );
}

export default WorkflowStatusBar;
