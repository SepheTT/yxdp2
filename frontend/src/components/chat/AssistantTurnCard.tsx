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
  CollapsibleTrigger,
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
} from "@/lib/assistantTurnView";
import { cn } from "@/lib/utils";
import { MarkdownRenderer } from "./MarkdownRenderer";
import { useSavedArtifacts } from "./useSavedArtifacts";
import type { ArtifactPanelData } from "./ArtifactPanel";

type AssistantTurnCardProps = {
  view: AssistantTurnView;
  artifactPanelState: ArtifactPanelState;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
};

function statusLabel(status: AssistantTurnView["status"], view: AssistantTurnView): string {
  if (view.flags?.cancelledWithResult) return "已停止，有结果";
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
      variant={isOpen ? "secondary" : action.primary ? "default" : "outline"}
      className="rounded-full text-xs"
      disabled={!onOpenArtifact}
      onClick={() => onOpenArtifact?.(action.panelData)}
    >
      {isOpen ? <Check className="size-3.5" /> : <PanelRightOpen className="size-3.5" />}
      {isOpen ? "已在右侧打开" : action.label}
    </Button>
  );
}

function DownloadAction({ action }: { action: Extract<TurnAction, { kind: "download" }> }) {
  return (
    <Button
      size="sm"
      variant="outline"
      className="min-w-0 max-w-full rounded-full text-xs"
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
      variant={isSaved(action.path) ? "secondary" : "outline"}
      className="rounded-full text-xs"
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
      className="rounded-full text-xs"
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

export function AssistantTurnCard({
  view,
  artifactPanelState,
  onOpenArtifact,
}: AssistantTurnCardProps) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  const visibleWarnings = view.warnings.slice(0, 3);
  const hasDetails = view.activityDetails.length > 0;

  return (
    <section
      className="mt-3 overflow-hidden rounded-[18px] bg-surface-subtle/75 text-left shadow-[0_1px_0_rgba(255,255,255,0.68)_inset]"
      data-assistant-turn-card="true"
      data-assistant-turn-kind={view.kind}
      data-assistant-turn-status={view.status}
    >
      <div className="grid gap-3 p-3">
        <div className="flex min-w-0 items-start gap-3">
          <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full bg-background/85">
            {statusIcon(view.status)}
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <h3 className="min-w-0 truncate text-sm font-semibold leading-5 text-foreground">
                {view.title || "助手结果"}
              </h3>
              <Badge variant="outline" className={cn("h-5 px-1.5 text-[10px]", statusClass(view.status))}>
                {statusLabel(view.status, view)}
              </Badge>
            </div>
            {view.summary ? (
              <p className="mt-1 text-sm leading-6 text-muted-foreground">{view.summary}</p>
            ) : null}
          </div>
        </div>

        {visibleWarnings.length > 0 ? (
          <div className="rounded-[12px] bg-warning-bg/70 px-3 py-2">
            <div className="space-y-1">
              {visibleWarnings.map((item) => (
                <div key={item.key} className="flex min-w-0 items-start gap-2 text-xs leading-5 text-warning-fg">
                  <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                  <span className="min-w-0 break-words">{item.text}</span>
                </div>
              ))}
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

        {view.actions.length > 0 ? (
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            {view.actions.map((action) => (
              <TurnActionButton
                key={action.key}
                action={action}
                artifactPanelState={artifactPanelState}
                onOpenArtifact={onOpenArtifact}
              />
            ))}
          </div>
        ) : null}

        <div className="flex min-w-0 flex-wrap items-center gap-2 border-t border-border-faint pt-2 text-xs text-muted-foreground">
          <span>{statusLabel(view.status, view)}</span>
          {view.activitySummary ? (
            <>
              <span className="text-muted-foreground/50">·</span>
              <span className="min-w-0 truncate">{view.activitySummary}</span>
            </>
          ) : null}
          {view.warnings.length > 0 ? (
            <>
              <span className="text-muted-foreground/50">·</span>
              <span>{view.warnings.length} 条提示</span>
            </>
          ) : null}
        </div>
      </div>

      {hasDetails ? (
        <Collapsible open={detailsOpen} onOpenChange={setDetailsOpen}>
          <CollapsibleTrigger className="flex w-full items-center justify-between px-3 py-2 text-xs text-muted-foreground transition-colors hover:bg-background/50 hover:text-foreground">
            <span>查看执行过程</span>
            {detailsOpen ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </CollapsibleTrigger>
          <CollapsibleContent>
            <div className="mx-3 mb-3 space-y-1.5 rounded-[14px] bg-background/55 px-3 py-2">
              {view.activityDetails.map((item, index) => (
                <div key={item.key} className="flex min-w-0 gap-2 text-[11px] leading-5 text-muted-foreground">
                  <span className="shrink-0 text-muted-foreground/70">{index + 1}.</span>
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
