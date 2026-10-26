"use client";

import { useState } from "react";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  FileText,
  FolderPlus,
  FolderOpen,
  Loader2,
  PanelRightOpen,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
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
import { GroundedCitationMarkdown } from "./GroundedCitationMarkdown";
import { useRevealedSegments } from "./reveal-text";
import type { KnowledgeGrounding } from "@/lib/knowledge-grounding";
import { useSavedArtifacts } from "./useSavedArtifacts";
import type { ArtifactPanelData } from "./ArtifactPanel";
import ArtifactCard from "./ArtifactCard";
import type {
  AgentActivitySelection,
  AgentActivitySelectionCandidate,
} from "./agentActivity";
import { capabilitySelectionCandidateLabel } from "./capabilitySelection";
import { CheckRunnerReport } from "@/components/skill-run/CheckRunnerReport";
import { RunAuthorCard } from "@/components/result-view/RunAuthorCard";

type AssistantTurnCardProps = {
  view: AssistantTurnView;
  artifactPanelState: ArtifactPanelState;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  timestamp?: string;
  selection?: AgentActivitySelection;
  chatStatus?: string;
  selectionSubmitting?: boolean;
  onDeclineCapability?: (selectionSourceTurnId: string) => void;
  onSelectCapability?: (
    candidate: AgentActivitySelectionCandidate,
    visibleUserMessage: string,
  ) => void;
  chatArtifactsEnabled?: boolean;
  onOpenSessionFiles?: () => void;
  piExperience?: boolean;
  knowledgeGrounding?: KnowledgeGrounding | null;
  onSelectKnowledgeSource?: (sourceRef: string) => void;
  // 假流式起播时刻（毫秒时间戳，由 ChatView 统一持有）。null = 整段直接显示。
  answerRevealStartedAt?: number | null;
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

function DownloadAction({
  action,
  compactLabel = false,
}: {
  action: Extract<TurnAction, { kind: "download" }>;
  compactLabel?: boolean;
}) {
  return (
    <Button
      size="sm"
      variant="ghost"
      className="h-7 min-w-0 max-w-full rounded-md px-2 text-xs text-muted-foreground hover:bg-background/70 hover:text-foreground"
      aria-label={compactLabel ? `下载 ${action.filename}` : undefined}
      onClick={() => {
        downloadChatArtifact(action.runId, action.path, action.filename).catch(
          (err: unknown) => toast.error(err instanceof Error ? err.message : "下载失败，您可能没有权限访问此文件"),
        );
      }}
    >
      <Download className="size-3.5 shrink-0" />
      <span className="min-w-0 truncate">{compactLabel ? "下载" : action.label}</span>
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
      aria-label={copied ? "已复制本条回答" : "复制本条回答"}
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
  onOpenSessionFiles,
  compactFileAction = false,
}: {
  action: TurnAction;
  artifactPanelState: ArtifactPanelState;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  onOpenSessionFiles?: () => void;
  compactFileAction?: boolean;
}) {
  // 用户口径（2026-09-26）："回复完有两个复制……我希望统一用一个就行了" ——
  // 卡片里这个复制按钮不再渲染，复制统一由消息层的 CopyButton 提供（两种模式都只有一个）。
  if (action.kind === "copy") return null;
  if (action.kind === "open_panel") {
    return <OpenPanelAction action={action} artifactPanelState={artifactPanelState} onOpenArtifact={onOpenArtifact} />;
  }
  if (action.kind === "download") {
    return <DownloadAction action={action} compactLabel={compactFileAction} />;
  }
  if (action.kind === "save") return <SaveAction action={action} />;
  if (action.kind === "open_session_files") {
    return (
      <Button
        size="sm"
        variant="ghost"
        className="h-7 rounded-md px-2 text-xs text-muted-foreground hover:bg-background/70 hover:text-foreground"
        disabled={!onOpenSessionFiles}
        onClick={onOpenSessionFiles}
      >
        <FolderOpen className="size-3.5" />
        {action.label}
      </Button>
    );
  }
  return <CopyAction action={action} />;
}

function TurnBodyBlock({
  body,
  showTitle,
  knowledgeGrounding,
  onSelectKnowledgeSource,
  revealStartedAt = null,
}: {
  body: TurnBody;
  showTitle: boolean;
  knowledgeGrounding?: KnowledgeGrounding | null;
  onSelectKnowledgeSource?: (sourceRef: string) => void;
  revealStartedAt?: number | null;
}) {
  // 假流式只影响显示：body.content 始终是完整正文，复制、导出、检索都不受影响。
  // revealStartedAt 为 null（历史、刷新、失败、非最新一条）时整段直接显示。
  // 逐块渲染 + 逐块淡入（用户口径"渐隐式、一行一行出来"）：已显示的块保持不动，
  // 只有新块挂载并淡入，所以不会整段回流、不会一跳一跳。
  const revealed = useRevealedSegments(
    body.content,
    body.type === "markdown" ? revealStartedAt : null,
  );
  const markdownClassName = "prose max-w-none overflow-x-hidden prose-table:w-full prose-table:table-fixed prose-table:text-[13px] prose-th:px-3 prose-th:py-2.5 prose-td:px-3 prose-td:py-2.5 prose-th:break-words prose-td:break-words prose-pre:whitespace-pre-wrap prose-pre:break-words prose-code:break-words";
  return (
    <div className={cn(showTitle && "rounded-xl border border-faint bg-background/55 px-3 py-3")}>
      {showTitle ? (
        <div className="mb-2 flex min-w-0 items-center gap-2 text-xs font-medium text-muted-foreground">
          <FileText className="size-3.5 shrink-0" />
          <span className="min-w-0 truncate">{body.title || "技能输出"}</span>
        </div>
      ) : null}
      {body.type === "markdown" ? (
        <div>
          {revealed.segments.map((segment, index) => (
            <div
              key={index}
              className={
                revealed.revealing && index === revealed.newestIndex
                  ? "animate-reveal-line"
                  : undefined
              }
            >
              {knowledgeGrounding ? (
                <GroundedCitationMarkdown
                  content={segment}
                  grounding={knowledgeGrounding}
                  onSelectSource={onSelectKnowledgeSource}
                />
              ) : (
                <MarkdownRenderer content={segment} className={markdownClassName} />
              )}
            </div>
          ))}
        </div>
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
  onOpenSessionFiles,
  chatArtifactsEnabled,
}: {
  view: AssistantTurnView;
  artifactPanelState: ArtifactPanelState;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  onOpenSessionFiles?: () => void;
  chatArtifactsEnabled: boolean;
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
            onOpenSessionFiles={onOpenSessionFiles}
          />
        ))}
      </div>
    );
  }
  const globalActions = view.actions.filter((action) => action.kind === "open_session_files");

  return (
    <div className="space-y-1.5" data-testid="assistant-turn-result-list">
      {units.map((unit) => {
        if (unit.inlineArtifact) {
          return (
            <ArtifactCard
              key={unit.key}
              segment={unit.inlineArtifact.segment}
              artifactId={unit.inlineArtifact.artifactId}
              isLatestAssistantMessage={unit.inlineArtifact.isLatestAssistantMessage}
              onOpenPanel={onOpenArtifact}
              interactiveEnabled={chatArtifactsEnabled}
              meta={unit.inlineArtifact.meta}
            />
          );
        }
        const actions = view.actions.filter((action) => unitActionMatches(unit, action));
        const isOpen = Boolean(unit.panelKey && artifactPanelState.panelKey === unit.panelKey);
        return (
          <div
            key={unit.key}
            className="flex min-w-0 items-center gap-3 rounded-xl border border-border bg-background px-3 py-2.5 shadow-sm"
          >
            <FileText className="size-4 shrink-0 text-primary" />
            <span className="min-w-0 flex-1 truncate text-sm font-medium text-foreground">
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
                  onOpenSessionFiles={onOpenSessionFiles}
                  compactFileAction
                />
              ))}
            </div>
          </div>
        );
      })}
      {globalActions.length > 0 ? (
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          {globalActions.map((action) => (
            <TurnActionButton
              key={action.key}
              action={action}
              artifactPanelState={artifactPanelState}
              onOpenArtifact={onOpenArtifact}
              onOpenSessionFiles={onOpenSessionFiles}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
}

function CapabilitySelectionContent({
  selection,
  chatStatus,
  submitting,
  onSelectCapability,
  onDeclineCapability,
}: {
  selection: AgentActivitySelection;
  chatStatus: string;
  submitting: boolean;
  onDeclineCapability?: (selectionSourceTurnId: string) => void;
  onSelectCapability?: (
    candidate: AgentActivitySelectionCandidate,
    visibleUserMessage: string,
  ) => void;
}) {
  const question = selection.reason === "ambiguous"
    ? "请选择一个能力继续"
    : "确认使用此能力继续";
  return (
    <div className="space-y-3" data-testid="assistant-turn-capability-selection">
      <p className="text-sm font-medium leading-6 text-foreground">{question}</p>
      <div className="flex flex-wrap gap-2">
        {selection.candidates.map((candidate, index) => (
          <Button
            key={candidate.skillId}
            type="button"
            variant="secondary"
            size="sm"
            className="rounded-full px-3 text-xs"
            disabled={chatStatus !== "ready" || submitting || !onSelectCapability}
            title={candidate.description}
            aria-label={`选择能力 ${index + 1}：${candidate.name}`}
            onClick={() => onSelectCapability?.(candidate, `使用能力：${candidate.name}`)}
          >
            {capabilitySelectionCandidateLabel(candidate, index)}
          </Button>
        ))}
        <Button
          type="button"
          variant="secondary"
          size="sm"
          className="rounded-full px-3 text-xs"
          disabled={chatStatus !== "ready" || submitting || !onDeclineCapability || !selection.candidates[0]?.selectionSourceTurnId}
          onClick={() => onDeclineCapability?.(selection.candidates[0].selectionSourceTurnId!)}
        >
          都不用，直接处理
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">点击候选、回复编号，或选择‘都不用，直接处理’。</p>
    </div>
  );
}

export function AssistantTurnCard({
  view,
  artifactPanelState,
  onOpenArtifact,
  onOpenSessionFiles,
  timestamp,
  selection,
  chatStatus = "ready",
  selectionSubmitting = false,
  onSelectCapability,
  onDeclineCapability,
  chatArtifactsEnabled = false,
  piExperience = false,
  knowledgeGrounding = null,
  onSelectKnowledgeSource,
  answerRevealStartedAt = null,
}: AssistantTurnCardProps) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  const hasDetails = view.activityDetails.length > 0 || view.warningDetails.length > 0;
  const primaryContentKind = selection ? "selection_prompt" : view.primaryContent.kind;
  const isFailure = primaryContentKind === "failure";
  const isResultGroup = primaryContentKind === "result_group";
  const activitySummary = visibleActivitySummary(view.activitySummary);
  const genericSummaries = new Set([
    "已生成结果，可在右侧查看。",
    "已生成结果",
    "处理完成",
    "执行完成",
  ]);
  const normalizedSummary = view.summary?.trim();
  const visibleSummary = normalizedSummary
    && !genericSummaries.has(normalizedSummary)
    && !/^已生成 \d+ 个结果，可在右侧查看。?$/.test(normalizedSummary)
    ? normalizedSummary
    : undefined;
  const onlyResultTitle = view.resultUnits.length === 1
    ? resultUnitTitle(view.resultUnits[0], view.actions)
    : "";
  const visibleTitle = isResultGroup && onlyResultTitle === view.displayTitle
    ? undefined
    : view.displayTitle;
  const decisionNotice = view.status === "partial_success" || view.flags?.cancelledWithResult
    ? view.warningSummary?.text || statusLabel(view.status, view)
    : undefined;

  return (
    <section
      className={cn(
        "mt-2 min-w-0 text-left",
        isFailure && "rounded-2xl border border-danger-border bg-danger-bg px-4 py-3",
      )}
      data-assistant-turn-card="true"
      data-assistant-primary-surface="true"
      data-assistant-primary-kind={primaryContentKind}
      data-assistant-turn-kind={view.kind}
      data-assistant-turn-status={view.status}
    >
      <div className="grid gap-3" data-testid="assistant-turn-chrome">
        {selection ? (
          <CapabilitySelectionContent
            selection={selection}
            chatStatus={chatStatus}
            submitting={selectionSubmitting}
            onSelectCapability={onSelectCapability}
            onDeclineCapability={onDeclineCapability}
          />
        ) : isFailure ? (
          <div className="flex min-w-0 items-start gap-3">
            <XCircle className="mt-0.5 size-5 shrink-0 text-danger-fg" />
            <div className="min-w-0">
              <h3 className="text-sm font-semibold text-danger-fg">
                {visibleTitle || "暂时无法完成"}
              </h3>
              <p className="mt-1 text-sm leading-6 text-muted-foreground">
                {visibleSummary || "请稍后重试，或调整请求后重新发送。"}
              </p>
            </div>
          </div>
        ) : null}

        {!selection && !isFailure && visibleTitle ? (
          <h3 className="text-sm font-semibold leading-6 text-foreground">{visibleTitle}</h3>
        ) : null}

        {!selection && !isFailure && visibleSummary ? (
          <p className="text-sm leading-6 text-muted-foreground">{visibleSummary}</p>
        ) : null}

        {!selection && !isFailure && view.bodies.length > 0 ? (
          <div className="space-y-2">
            {view.bodies.map((body) => (
              <TurnBodyBlock
                key={body.key}
                body={body}
                showTitle={view.bodies.length > 1}
                knowledgeGrounding={knowledgeGrounding}
                onSelectKnowledgeSource={onSelectKnowledgeSource}
                revealStartedAt={answerRevealStartedAt}
              />
            ))}
          </div>
        ) : null}

        {!selection && !isFailure && view.skillRunIds?.length ? (
          <div className="space-y-3" data-assistant-author-results="true">
            {view.skillRunIds.map((runId) => <RunAuthorCard key={runId} runId={runId} />)}
          </div>
        ) : null}

        {!selection && !isFailure && view.checkRunnerReports?.length ? (
          <div className="space-y-3" data-assistant-check-reports="true">
            {view.checkRunnerReports.map((item) => (
              <CheckRunnerReport key={item.key} report={item.report} />
            ))}
          </div>
        ) : null}

        {!selection && !isFailure && (view.actions.length > 0 || view.resultUnits.length > 0) ? (
          <ResultList
            view={view}
            artifactPanelState={artifactPanelState}
            onOpenArtifact={onOpenArtifact}
            onOpenSessionFiles={onOpenSessionFiles}
            chatArtifactsEnabled={chatArtifactsEnabled}
          />
        ) : null}

        {!selection && view.status === "running" && !piExperience ? (
          <div className="flex items-center gap-2 text-xs leading-5 text-muted-foreground">
            <Loader2 className="size-3.5 animate-spin text-primary" />
            <span>{view.flags?.runningWithResult ? "仍在继续处理" : activitySummary || "正在处理你的请求"}</span>
          </div>
        ) : null}

        {!selection && decisionNotice ? (
          <div className="flex min-w-0 items-start gap-2 text-xs leading-5 text-warning-fg">
            <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
            <span className="min-w-0 break-words">{decisionNotice}</span>
          </div>
        ) : null}

        {hasDetails && !piExperience ? (
          <button
            type="button"
            className="inline-flex w-fit items-center gap-1 rounded-md px-1 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-surface-subtle hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            aria-expanded={detailsOpen}
            data-assistant-diagnostics-trigger="true"
            onClick={() => setDetailsOpen((open) => !open)}
          >
            <span>查看执行详情</span>
            {detailsOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
          </button>
        ) : null}
      </div>

      {hasDetails && !piExperience ? (
        <Collapsible open={detailsOpen} onOpenChange={setDetailsOpen}>
          <CollapsibleContent>
            <div className="mt-2 space-y-1.5 rounded-xl bg-surface-subtle/70 px-3 py-2">
              {view.warningDetails.map((item, index) => (
                <div key={item.key} className="flex min-w-0 gap-2 text-[11px] leading-5 text-warning-fg">
                  <span className="shrink-0 text-warning-fg">{index + 1}.</span>
                  <span className="min-w-0 flex-1 break-words">
                    {item.title}
                    {item.text ? <span className="text-warning-fg"> · {item.text}</span> : null}
                    {item.source ? <span className="text-warning-fg"> · {item.source}</span> : null}
                    {item.rawUrl && !item.text.includes(item.rawUrl) ? (
                      <span className="text-warning-fg"> · {item.rawUrl}</span>
                    ) : null}
                  </span>
                </div>
              ))}
              {view.activityDetails.map((item, index) => (
                <div key={item.key} className="flex min-w-0 gap-2 text-[11px] leading-5 text-muted-foreground">
                  <span className="shrink-0 text-muted-foreground">{view.warningDetails.length + index + 1}.</span>
                  <span className="min-w-0 flex-1 break-words">
                    {item.title}
                    {item.summary ? <span className="text-muted-foreground"> · {item.summary}</span> : null}
                  </span>
                </div>
              ))}
              {timestamp ? (
                <div className="pt-1 text-[11px] text-muted-foreground">{timestamp}</div>
              ) : null}
            </div>
          </CollapsibleContent>
        </Collapsible>
      ) : null}
    </section>
  );
}
