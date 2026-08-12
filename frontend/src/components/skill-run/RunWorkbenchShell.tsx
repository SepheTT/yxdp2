"use client";

import Link from "next/link";
import { useState, type ComponentProps, type ReactNode } from "react";
import { ArrowLeft, ListChecks, PlayCircle, RotateCcw } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type WorkbenchTab = "workspace" | "records";

export type RunWorkbenchShellProps = {
  title: string;
  description?: string | null;
  abilityLabel?: string;
  versionLabel?: string | null;
  statusLabel: string;
  statusBadge?: ComponentProps<typeof Badge>["variant"];
  statusSummary?: string | null;
  runId?: string | null;
  durationLabel?: string | null;
  backHref?: string;
  backLabel?: string;
  workspace: ReactNode;
  records: ReactNode;
  defaultTab?: WorkbenchTab;
  onRefresh?: () => void;
  refreshing?: boolean;
  onRunAgain?: () => void;
};

export function RunWorkbenchShell({
  title,
  description,
  abilityLabel = "能力",
  versionLabel,
  statusLabel,
  statusBadge = "secondary",
  statusSummary,
  runId,
  durationLabel,
  backHref = "/my-skills",
  backLabel = "返回我的能力",
  workspace,
  records,
  defaultTab = "workspace",
  onRefresh,
  refreshing = false,
  onRunAgain,
}: RunWorkbenchShellProps) {
  const [tab, setTab] = useState<WorkbenchTab>(defaultTab);

  return (
    <section className="space-y-5" data-testid="run-workbench-shell">
      <div className="flex flex-col gap-4 rounded-[12px] border border-faint bg-surface px-5 py-5 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="info">{abilityLabel}</Badge>
            {versionLabel ? <Badge variant="outline">{versionLabel}</Badge> : null}
            <Badge variant={statusBadge}>{statusLabel}</Badge>
          </div>
          <div>
            <h1 className="text-page-title">{title}</h1>
            {description ? (
              <p className="mt-1 max-w-3xl text-sm leading-6 text-muted-foreground">{description}</p>
            ) : null}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {onRunAgain ? (
            <Button onClick={onRunAgain}>
              <RotateCcw className="mr-2 size-4" />
              再次运行
            </Button>
          ) : null}
          {onRefresh ? (
            <Button variant="outline" onClick={onRefresh} disabled={refreshing}>
              {refreshing ? "刷新中…" : "刷新"}
            </Button>
          ) : null}
          <Button asChild variant="outline">
            <Link href={backHref}>
              <ArrowLeft className="mr-2 size-4" />
              {backLabel}
            </Link>
          </Button>
        </div>
      </div>

      <div className="border-b border-faint" role="tablist" aria-label="运行视图">
        <div className="flex gap-7">
          {([
            ["workspace", "工作区", PlayCircle],
            ["records", "执行记录", ListChecks],
          ] as const).map(([value, label, Icon]) => {
            const active = tab === value;
            return (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={active}
                className={cn(
                  "flex items-center gap-2 border-b-2 px-0.5 pb-3 text-sm font-medium transition-colors",
                  active ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground",
                )}
                onClick={() => setTab(value)}
              >
                <Icon className="size-4" />
                {label}
              </button>
            );
          })}
        </div>
      </div>

      <div className="flex flex-col gap-3 rounded-[12px] border border-faint bg-surface px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-center gap-3">
          <span className={cn(
            "size-2.5 shrink-0 rounded-full",
            statusBadge === "success"
              ? "bg-success-fg"
              : statusBadge === "danger"
                ? "bg-danger-fg"
                : statusBadge === "warning"
                  ? "bg-warning-fg"
                  : "bg-primary",
          )} />
          <div className="min-w-0 text-sm">
            <span className="font-medium text-foreground">{statusLabel}</span>
            {statusSummary ? <span className="text-muted-foreground"> · {statusSummary}</span> : null}
          </div>
        </div>
        <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
          {runId ? <span>运行编号 {runId}</span> : null}
          {durationLabel ? <span>耗时 {durationLabel}</span> : null}
        </div>
      </div>

      <div role="tabpanel" data-testid={`run-workbench-${tab}`}>
        {tab === "workspace" ? workspace : records}
      </div>
    </section>
  );
}
