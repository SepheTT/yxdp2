"use client";

import React from "react";
import {
  BarChart3,
  Copy,
  Download,
  ExternalLink,
  FileDown,
  FileText,
  FolderPlus,
  Loader2,
  PanelRightOpen,
  Save,
  Table2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export type DefaultAgentResultType = "document" | "table" | "chart" | "file";

export type DefaultAgentResultActionState = {
  canOpenPanel?: boolean;
  canDownload?: boolean;
  canSave?: boolean;
  canCopy?: boolean;
  isSaving?: boolean;
  isSaved?: boolean;
};

export type DefaultAgentResultViewModel = {
  artifactId?: string;
  artifactType: DefaultAgentResultType;
  renderer?: string;
  targetPath?: string;
  title: string;
  description: string;
  metadata?: string[];
  primaryAction: "open" | "download";
  downloadLabel?: string;
  openLabel?: string;
  saveLabel?: string;
  copied?: boolean;
  actionState?: DefaultAgentResultActionState;
};

export type DefaultAgentResultCardProps = {
  result: DefaultAgentResultViewModel;
  onOpenPanel?: () => void;
  onDownload?: () => void;
  onSave?: () => void;
  onCopy?: () => void;
  className?: string;
};

const TYPE_LABELS: Record<DefaultAgentResultType, string> = {
  document: "文档",
  table: "表格",
  chart: "图表",
  file: "文件",
};

function resultIcon(type: DefaultAgentResultType) {
  if (type === "table") return <Table2 className="size-4" />;
  if (type === "chart") return <BarChart3 className="size-4" />;
  if (type === "file") return <FileDown className="size-4" />;
  return <FileText className="size-4" />;
}

function primaryActionLabel(result: DefaultAgentResultViewModel): string {
  if (result.primaryAction === "download") {
    return result.downloadLabel || "下载";
  }
  return result.openLabel || "打开";
}

export function DefaultAgentResultCard({
  result,
  onOpenPanel,
  onDownload,
  onSave,
  onCopy,
  className,
}: DefaultAgentResultCardProps) {
  const actionState = result.actionState ?? {};
  const canOpenPanel = Boolean(actionState.canOpenPanel && onOpenPanel);
  const canDownload = Boolean(actionState.canDownload && onDownload);
  const canSave = Boolean(actionState.canSave && onSave);
  const canCopy = Boolean(actionState.canCopy && onCopy);
  const primaryAction = result.primaryAction === "download" ? onDownload : onOpenPanel;
  const primaryEnabled = result.primaryAction === "download" ? canDownload : canOpenPanel;
  const hasSecondaryOpen = result.primaryAction === "download" && canOpenPanel;
  const hasSecondaryDownload = result.primaryAction === "open" && canDownload;

  return (
    <section
      className={cn(
        "mt-3 overflow-hidden rounded-[20px] bg-surface-subtle/80 text-left shadow-[0_1px_0_rgba(255,255,255,0.72)_inset]",
        className,
      )}
      data-testid="rich-artifact-action-chip"
      data-rich-artifact-result-card="true"
      data-rich-artifact-surface={result.artifactType}
      data-rich-artifact-target-renderer={result.renderer}
      data-rich-artifact-path={result.targetPath}
      data-rich-artifact-title={result.title}
      data-rich-artifact-id={result.artifactId}
    >
      <div className="grid gap-3 p-3">
        <button
          type="button"
          className={cn(
            "group min-w-0 rounded-2xl p-1 text-left transition-colors",
            canOpenPanel ? "hover:bg-background/45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[rgba(24,183,200,0.28)]" : "cursor-default",
          )}
          onClick={canOpenPanel ? onOpenPanel : undefined}
          aria-label={canOpenPanel ? `打开${result.title}` : undefined}
          disabled={!canOpenPanel}
        >
          <div className="flex min-w-0 gap-3">
            <div className="flex size-9 shrink-0 items-center justify-center rounded-2xl bg-background/85 text-primary shadow-sm">
              {resultIcon(result.artifactType)}
            </div>
            <div className="min-w-0">
              <div className="mb-1 flex min-w-0 flex-wrap items-center gap-2">
                <span className="truncate text-sm font-semibold leading-5 text-foreground">
                  {result.title}
                </span>
                <span className="rounded-full bg-background/75 px-2 py-0.5 text-[11px] text-muted-foreground">
                  {TYPE_LABELS[result.artifactType]}
                </span>
              </div>
              <p className="text-sm leading-6 text-muted-foreground">{result.description}</p>
              {result.metadata?.length ? (
                <div className="mt-2 flex flex-wrap gap-x-2 gap-y-1 text-[11px] leading-5 text-muted-foreground">
                  {result.metadata.map((item, index) => (
                    <span key={`${item}-${index}`} className="inline-flex items-center gap-1">
                      {index > 0 ? <span className="text-muted-foreground/45">·</span> : null}
                      {item}
                    </span>
                  ))}
                </div>
              ) : null}
            </div>
          </div>
        </button>

        <div className="flex flex-wrap items-center gap-2">
          {primaryEnabled ? (
            <Button
              size="sm"
              className="rounded-full"
              onClick={primaryAction}
              data-testid={result.primaryAction === "download" ? "rich-artifact-primary-download" : "rich-artifact-primary-open"}
            >
              {result.primaryAction === "download" ? (
                <Download className="size-3.5" />
              ) : (
                <PanelRightOpen className="size-3.5" />
              )}
              {primaryActionLabel(result)}
            </Button>
          ) : null}

          {hasSecondaryOpen ? (
            <Button
              variant="ghost"
              size="sm"
              className="rounded-full text-xs"
              onClick={onOpenPanel}
              data-testid="rich-artifact-secondary-open"
            >
              <ExternalLink className="size-3.5" />
              查看详情
            </Button>
          ) : null}

          {hasSecondaryDownload ? (
            <Button
              variant="ghost"
              size="sm"
              className="rounded-full text-xs"
              onClick={onDownload}
              data-testid="rich-artifact-secondary-download"
            >
              <Download className="size-3.5" />
              下载完整内容
            </Button>
          ) : null}

          {canSave ? (
            <Button
              variant="ghost"
              size="sm"
              className="rounded-full text-xs"
              onClick={onSave}
              disabled={actionState.isSaving}
              data-testid="rich-artifact-secondary-save"
            >
              {actionState.isSaving ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : actionState.isSaved ? (
                <Save className="size-3.5" />
              ) : (
                <FolderPlus className="size-3.5" />
              )}
              {actionState.isSaving ? "保存中" : actionState.isSaved ? "已保存" : result.saveLabel || "保存"}
            </Button>
          ) : null}

          {canCopy ? (
            <Button
              variant="ghost"
              size="sm"
              className="rounded-full text-xs"
              onClick={onCopy}
              data-testid="rich-artifact-secondary-copy"
            >
              <Copy className="size-3.5" />
              {result.copied ? "已复制" : "复制"}
            </Button>
          ) : null}
        </div>
      </div>
    </section>
  );
}
