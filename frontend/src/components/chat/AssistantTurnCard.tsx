"use client";

import { useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  FileText,
  FolderPlus,
  Loader2,
  PanelRightOpen,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
} from "@/components/ui/collapsible";
import { downloadChatArtifact } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import {
  formatArtifactSize,
} from "@/lib/run-skill-artifacts";
import {
  type ArtifactPanelState,
  type AssistantTurnView,
  type TurnBody,
  type TurnAction,
  type ResultUnit,
} from "@/lib/assistantTurnView";
import { cn } from "@/lib/utils";
import { MarkdownRenderer } from "./MarkdownRenderer";
import { useSavedArtifacts } from "./useSavedArtifacts";
import type { ArtifactPanelData } from "./ArtifactPanel";

type AssistantTurnCardProps = {
  view: AssistantTurnView;
  artifactPanelState: ArtifactPanelState;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  timestamp?: string;
};

function statusLabel(status: AssistantTurnView["status"], view: AssistantTurnView): string {
  if (view.flags?.cancelledWithResult) return "已停止，但已有结果已保留";
  if (view.flags?.runningWithResult) return "正在处理，已有结果";
  if (status === "running") return "进行中";
  if (status === "partial_success") return "部分完成";
  if (status === "failed") return "未完成";
  if (status === "blocked") return "需要处理";
  if (status === "cancelled") return "已停止";
  return "完成";
}

function statusIcon(status: AssistantTurnView["status"]) {
  if (status === "running") return <Loader2 className="size-4 animate-spin text-primary" />;
  if (status === "success") return <CheckCircle2 className="size-4 text-success-fg" />;
  if (status === "failed" || status === "blocked") return <XCircle className="size-4 text-warning-fg" />;
  return <AlertTriangle className="size-4 text-warning-fg" />;
}

function statusClass(status: AssistantTurnView["status"]): string {
  if (status === "running") return "border-info-border bg-info-bg text-info-fg";
  if (status === "success") return "border-success-border bg-success-bg text-success-fg";
  if (status === "failed" || status === "blocked") return "border-warning-border bg-warning-bg text-warning-fg";
  return "border-warning-border bg-warning-bg text-warning-fg";
}

function OpenPanelAction({
  action,
  artifactPanelState,
  onOpenArtifact,
}: {
  action: Extract<TurnAction, { kind: "open_panel" }>;
  artifactPanelState: ArtifactPanelState;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
}) {
  const isOpen = artifactPanelState.panelKey === action.panelKey;
  return (
    <Button
      size="sm"
      variant="ghost"
      className="h-7 rounded-md px-2 text-xs text-muted-foreground hover:bg-background/70 hover:text-foreground"
      disabled={!onOpenArtifact}
      onClick={() => onOpenArtifact?.(action.panelData)}
    >
      {isOpen ? <Check className="size-3.5" /> : <PanelRightOpen className="size-3.5" />}
      {isOpen ? "右侧已打开" : action.label}
    </Button>
  );
}

function DownloadAction({ action }: { action: Extract<TurnAction, { kind: "download" }> }) {
  return (
    <Button
      size="sm"
      variant="ghost"
      className="h-7 min-w-0 max-w-full rounded-md px-2 text-xs text-muted-foreground hover:bg-background/70 hover:text-foreground"
      onClick={() => {
        downloadChatArtifact(action.runId, action.path, action.filename).catch(
          (err: unknown) => toast.error(err instanceof Error ? err.message : "下载失败，您可能没有权限访问此文件"),
        );
      }}
    >
      <Download className="size-3.5 shrink-0" />
      <span className="min-w-0 truncate">{action.label}</span>
      {action.sizeBytes ? (
        <span className="shrink-0 text-muted-foreground">({formatArtifactSize(action.sizeBytes)})</span>
      ) : null}
    </Button>
  );
}

function SaveAction({ action }: { action: Extract<TurnAction, { kind: "save" }> }) {
  const { user } = useAuth();
  const canSaveArtifacts = user?.role === "admin" || user?.role === "member";
  const { isSaved, isSaving, saveArtifact } = useSavedArtifacts(canSaveArtifacts ? action.runId : null);
  if (!canSaveArtifacts) return null;
  return (
    <Button
      size="sm"
      variant="ghost"
      className="h-7 rounded-md px-2 text-xs text-muted-foreground hover:bg-background/70 hover:text-foreground"
      disabled={isSaving(action.path)}
      onClick={() => {
        void saveArtifact(action.path, action.filename)
          .then((result) => {
            toast.success(result.already_saved ? "已在资料库中" : "已保存到资料库");
          })
          .catch((err: unknown) => {
            toast.error(err instanceof Error ? err.message : "保存失败");
          });
      }}
    >
      {isSaving(action.path) ? (
        <Loader2 className="size-3.5 animate-spin" />
      ) : isSaved(action.path) ? (
        <Check className="size-3.5" />
      ) : (
        <FolderPlus className="size-3.5" />
      )}
      {isSaving(action.path) ? "保存中" : isSaved(action.path) ? "已保存" : action.label}
    </Button>
  );
}

function CopyAction({ action }: { action: Extract<TurnAction, { kind: "copy" }> }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      size="sm"
      variant="ghost"
      className="h-7 rounded-md px-2 text-xs text-muted-foreground hover:bg-background/70 hover:text-foreground"
      aria-label={copied ? "已复制回复" : "复制回复"}
      onClick={() => {
        navigator.clipboard.writeText(action.text).then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        }).catch(() => toast.error("复制失败"));
      }}
    >
      <Copy className="size-3.5" />
      {copied ? "已复制" : action.label}
    </Button>
  );
}

function TurnActionButton({
  action,
  artifactPanelState,
  onOpenArtifact,
}: {
  action: TurnAction;
  artifactPanelState: ArtifactPanelState;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
}) {
  if (action.kind === "open_panel") {
    return <OpenPanelAction action={action} artifactPanelState={artifactPanelState} onOpenArtifact={onOpenArtifact} />;
  }
  if (action.kind === "download") return <DownloadAction action={action} />;
  if (action.kind === "save") return <SaveAction action={action} />;
  return <CopyAction action={action} />;
}

function TurnBodyBlock({ body, showTitle }: { body: TurnBody; showTitle: boolean }) {
  return (
    <div className="rounded-[14px] bg-background/55 px-3 py-3">
      {showTitle ? (
        <div className="mb-2 flex min-w-0 items-center gap-2 text-xs font-medium text-muted-foreground">
          <FileText className="size-3.5 shrink-0" />
          <span className="min-w-0 truncate">{body.title || "技能输出"}</span>
        </div>
      ) : null}
      {body.type === "markdown" ? (
        <MarkdownRenderer
          content={body.content}
          className="prose prose-sm max-w-none overflow-x-hidden prose-table:w-full prose-table:table-fixed prose-th:break-words prose-td:break-words prose-pre:whitespace-pre-wrap prose-pre:break-words prose-code:break-words"
        />
      ) : body.type === "text" ? (
        <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words text-sm leading-6 text-foreground">
          {body.content}
        </pre>
      ) : (
        <p className="text-xs text-muted-foreground">HTML 文档，共 {body.charCount ?? body.content.length} 字符</p>
      )}
    </div>
  );
}

function unitActionMatches(unit: ResultUnit, action: TurnAction): boolean {
  if (action.kind === "open_panel") {
    return Boolean(unit.panelKey && action.panelKey === unit.panelKey);
  }
  if (action.kind === "download" || action.kind === "save") {
    return Boolean(unit.runId && unit.path && action.runId === unit.runId && action.path === unit.path);
  }
  return false;
}

function isGenericResultTitle(value: string | undefined): boolean {
  const title = value?.trim();
  if (!title) return true;
  return ["助手", "助手结果", "Default Agent 输出", "生成结果", "已生成结果", "技能输出"].includes(title)
    || title.toLowerCase() === "artifact";
}

function resultUnitTitle(unit: ResultUnit, actions: TurnAction[]): string {
  const openAction = actions.find((action) => action.kind === "open_panel" && unitActionMatches(unit, action));
  const fileAction = actions.find((action) => (action.kind === "download" || action.kind === "save") && unitActionMatches(unit, action));
  if (!isGenericResultTitle(unit.label)) return unit.label!;
  if (fileAction && "filename" in fileAction) return fileAction.filename;
  if (openAction?.kind === "open_panel" && !isGenericResultTitle(openAction.panelData.title)) {
    return openAction.panelData.title!;
  }
  return "结果";
}

function visibleActivitySummary(value: string | undefined): string | undefined {
  const summary = value?.trim();
  if (!summary) return undefined;
  const normalized = summary.toLowerCase();
  if (["执行完成", "处理完成", "完成", "done", "completed", "success", "succeeded"].includes(normalized)) {
    return undefined;
  }
  return summary;
}

function ResultList({
  view,
  artifactPanelState,
  onOpenArtifact,
}: {
  view: AssistantTurnView;
  artifactPanelState: ArtifactPanelState;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
}) {
  const units = view.resultUnits;
  if (units.length === 0) {
    return (
      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
        {view.actions.map((action) => (
          <TurnActionButton
            key={action.key}
            action={action}
            artifactPanelState={artifactPanelState}
            onOpenArtifact={onOpenArtifact}
          />
        ))}
      </div>
    );
  }

  return (
    <div className="space-y-1.5" data-testid="assistant-turn-result-list">
      {units.map((unit) => {
        const actions = view.actions.filter((action) => unitActionMatches(unit, action));
        const isOpen = Boolean(unit.panelKey && artifactPanelState.panelKey === unit.panelKey);
        return (
          <div
            key={unit.key}
            className="flex min-w-0 items-center gap-2 rounded-md border border-border-faint bg-background/45 px-2 py-1.5"
          >
            <FileText className="size-3.5 shrink-0 text-muted-foreground" />
            <span className="min-w-0 flex-1 truncate text-xs font-medium text-foreground">
              {resultUnitTitle(unit, view.actions)}
            </span>
            {isOpen ? (
              <span className="shrink-0 text-[11px] text-muted-foreground">右侧已打开</span>
            ) : null}
            <div className="flex shrink-0 items-center gap-1">
              {actions.map((action) => (
                <TurnActionButton
                  key={action.key}
                  action={action}
                  artifactPanelState={artifactPanelState}
                  onOpenArtifact={onOpenArtifact}
                />
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function AssistantTurnCard({
  view,
  artifactPanelState,
  onOpenArtifact,
  timestamp,
}: AssistantTurnCardProps) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  const hasDetails = view.activityDetails.length > 0 || view.warningDetails.length > 0;
  const showStatusBadge = (view.status !== "success" && view.status !== "running") || Boolean(view.flags?.cancelledWithResult);
  const showHeader = Boolean(view.displayTitle || showStatusBadge);
  const footerStatus = showStatusBadge ? statusLabel(view.status, view) : "";
  const activitySummary = visibleActivitySummary(view.activitySummary);
  const showFooter = Boolean(footerStatus || activitySummary || view.warningSummary || hasDetails || timestamp);

  return (
    <section
      className="mt-3 overflow-hidden rounded-[18px] bg-surface-subtle/75 text-left shadow-[0_1px_0_rgba(255,255,255,0.68)_inset]"
      data-assistant-turn-card="true"
      data-assistant-turn-kind={view.kind}
      data-assistant-turn-status={view.status}
    >
      <div className="grid gap-3 p-3" data-testid="assistant-turn-chrome">
        {showHeader ? (
          <div className="flex min-w-0 items-start gap-3">
            <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full bg-background/85">
              {statusIcon(view.status)}
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                {view.displayTitle ? (
                  <h3 className="min-w-0 truncate text-sm font-semibold leading-5 text-foreground">
                    {view.displayTitle}
                  </h3>
                ) : null}
                {showStatusBadge ? (
                  <Badge variant="outline" className={cn("h-5 px-1.5 text-[10px]", statusClass(view.status))}>
                    {statusLabel(view.status, view)}
                  </Badge>
                ) : null}
              </div>
              {view.summary ? (
                <p className="mt-1 text-sm leading-6 text-muted-foreground">{view.summary}</p>
              ) : null}
            </div>
          </div>
        ) : view.summary ? (
          <p className="text-sm leading-6 text-muted-foreground">{view.summary}</p>
        ) : null}

        {view.warningSummary ? (
          <div className="rounded-[12px] bg-warning-bg/70 px-3 py-2">
            <div className="flex min-w-0 items-start gap-2 text-xs leading-5 text-warning-fg">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
              <span className="min-w-0 break-words">{view.warningSummary.text}</span>
            </div>
          </div>
        ) : null}

        {view.bodies.length > 0 ? (
          <div className="space-y-2">
            {view.bodies.map((body) => (
              <TurnBodyBlock key={body.key} body={body} showTitle={view.bodies.length > 1} />
            ))}
          </div>
        ) : null}

        {view.actions.length > 0 || view.resultUnits.length > 0 ? (
          <ResultList view={view} artifactPanelState={artifactPanelState} onOpenArtifact={onOpenArtifact} />
        ) : null}

        {showFooter ? (
          <div className="flex min-w-0 flex-wrap items-center gap-2 border-t border-border-faint pt-2 text-xs text-muted-foreground">
            {footerStatus ? <span>{footerStatus}</span> : null}
            {activitySummary ? (
              <>
                {footerStatus ? <span className="text-muted-foreground/50">·</span> : null}
                <span className="min-w-0 truncate">{activitySummary}</span>
              </>
            ) : null}
            {view.warningSummary ? (
              <>
                {(footerStatus || activitySummary) ? <span className="text-muted-foreground/50">·</span> : null}
                <span>{view.warningSummary.count} 条提示</span>
              </>
            ) : null}
            {hasDetails ? (
              <>
                {(footerStatus || activitySummary || view.warningSummary) ? <span className="text-muted-foreground/50">·</span> : null}
                <button
                  type="button"
                  className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-background/60 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  aria-expanded={detailsOpen}
                  onClick={() => setDetailsOpen((open) => !open)}
                >
                  <span>执行过程</span>
                  {detailsOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
                </button>
              </>
            ) : null}
            {timestamp ? (
              <>
                {(footerStatus || activitySummary || view.warningSummary || hasDetails) ? <span className="text-muted-foreground/50">·</span> : null}
                <span>{timestamp}</span>
              </>
            ) : null}
          </div>
        ) : null}
      </div>

      {hasDetails ? (
        <Collapsible open={detailsOpen} onOpenChange={setDetailsOpen}>
          <CollapsibleContent>
            <div className="mx-3 mb-3 space-y-1.5 rounded-[14px] bg-background/55 px-3 py-2">
              {view.warningDetails.map((item, index) => (
                <div key={item.key} className="flex min-w-0 gap-2 text-[11px] leading-5 text-warning-fg">
                  <span className="shrink-0 text-warning-fg/70">{index + 1}.</span>
                  <span className="min-w-0 flex-1 break-words">
                    {item.title}
                    {item.text ? <span className="text-warning-fg/80"> · {item.text}</span> : null}
                    {item.source ? <span className="text-warning-fg/75"> · {item.source}</span> : null}
                    {item.rawUrl && !item.text.includes(item.rawUrl) ? (
                      <span className="text-warning-fg/75"> · {item.rawUrl}</span>
                    ) : null}
                  </span>
                </div>
              ))}
              {view.activityDetails.map((item, index) => (
                <div key={item.key} className="flex min-w-0 gap-2 text-[11px] leading-5 text-muted-foreground">
                  <span className="shrink-0 text-muted-foreground/70">{view.warningDetails.length + index + 1}.</span>
                  <span className="min-w-0 flex-1 break-words">
                    {item.title}
                    {item.summary ? <span className="text-muted-foreground/80"> · {item.summary}</span> : null}
                  </span>
                </div>
              ))}
            </div>
          </CollapsibleContent>
        </Collapsible>
      ) : null}
    </section>
  );
}
