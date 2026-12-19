"use client";

import { useState } from "react";
import {
  AlertTriangle,
  Check,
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
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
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
import type { KnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { GroundedCitationMarkdown } from "./GroundedCitationMarkdown";
import { CitationOriginalImages, knowledgeVisualRequests, type CitationVisualRequest } from "./CitationOriginalImages";
import type { KnowledgeGrounding } from "@/lib/knowledge-grounding";
import { useSavedArtifacts } from "./useSavedArtifacts";
import type { ArtifactPanelData } from "./ArtifactPanel";
import ArtifactCard from "./ArtifactCard";
import type {
  AgentActivitySelection,
  AgentActivitySelectionCandidate,
} from "./agentActivity";
import { SkillRecommendationCards } from "./SkillRecommendationCards";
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
  sourceOwner?: KnowledgeSourceOwner | null;
  runVisualsByReport?: Map<string, Map<string, CitationVisualRequest>>;
  onSelectKnowledgeSource?: (sourceRef: string) => void;
};

const resultWarningCopy: Record<NonNullable<AssistantTurnView["warningSummary"]>["category"], string> = {
  network_restricted: "有些网页没能打开，结果可能缺少相关内容。",
  timeout: "有些内容没能在规定时间内查完。",
  tool_failed: "有些内容未能处理，请核对已给出的结果。",
  blocked: "有些内容未能读取，结果可能不全。",
  cancelled: "处理已停止，已给出的结果仍可查看。",
  source_quality: "有些出处未能核对，请对照原文。",
  unknown: "这次只完成了一部分，请核对已给出的结果。",
};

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
  onOpenSessionFiles,
  compactFileAction = false,
}: {
  action: TurnAction;
  artifactPanelState: ArtifactPanelState;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  onOpenSessionFiles?: () => void;
  compactFileAction?: boolean;
}) {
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
  sourceOwner,
  onSelectKnowledgeSource,
  showUncitedSources,
}: {
  body: TurnBody;
  showTitle: boolean;
  showUncitedSources?: boolean;
  knowledgeGrounding?: KnowledgeGrounding | null;
  sourceOwner?: KnowledgeSourceOwner | null;
  onSelectKnowledgeSource?: (sourceRef: string) => void;
}) {
  return (
    <div className={cn(showTitle && "rounded-xl border border-faint bg-background/55 px-3 py-3")}>
      {showTitle ? (
        <div className="mb-2 flex min-w-0 items-center gap-2 text-xs font-medium text-muted-foreground">
          <FileText className="size-3.5 shrink-0" />
          <span className="min-w-0 truncate">{body.title || "能力输出"}</span>
        </div>
      ) : null}
      {body.type === "markdown" ? (
        knowledgeGrounding ? (
          <GroundedCitationMarkdown
            content={body.content}
            grounding={knowledgeGrounding}
            sourceOwner={sourceOwner}
            showUncitedSources={showUncitedSources}
            onSelectSource={onSelectKnowledgeSource}
          />
        ) : (
          <MarkdownRenderer
            content={body.content}
            className="prose prose-sm max-w-none overflow-x-hidden prose-table:w-full prose-table:table-fixed prose-th:break-words prose-td:break-words prose-pre:whitespace-pre-wrap prose-pre:break-words prose-code:break-words"
          />
        )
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
  sourceOwner,
  runVisualsByReport,
  onSelectKnowledgeSource,
}: AssistantTurnCardProps) {
  const hasDetails = view.activityDetails.length > 0 || view.warningDetails.length > 0;
  const primaryContentKind = selection ? "selection_prompt" : view.primaryContent.kind;
  const isFailure = primaryContentKind === "failure";
  const isResultGroup = primaryContentKind === "result_group";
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
  const publicWarnings = new Set(view.warningDetails.filter(item => item.affectsResult).map(item => resultWarningCopy[item.category]));
  if (view.warningSummary?.affectsResult) publicWarnings.add(resultWarningCopy[view.warningSummary.category]);
  if (view.flags?.cancelledWithResult) publicWarnings.add(resultWarningCopy.cancelled);
  if (view.status === "partial_success" && !publicWarnings.size) publicWarnings.add(resultWarningCopy.unknown);
  const decisionNotice = [...publicWarnings].filter(Boolean).join(" ");
  const singleMarkdown = view.bodies.filter(item => item.type === "markdown").length === 1;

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
          <SkillRecommendationCards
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
                sourceOwner={singleMarkdown ? sourceOwner : undefined}
                showUncitedSources={singleMarkdown}
                onSelectKnowledgeSource={onSelectKnowledgeSource}
              />
            ))}
          </div>
        ) : null}
        {(!singleMarkdown || selection || isFailure) && knowledgeGrounding?.status === "used" ? (
          <CitationOriginalImages requests={knowledgeVisualRequests(sourceOwner, knowledgeGrounding.sources)} />
        ) : null}

        {!selection && !isFailure && view.skillRunIds?.length ? (
          <div className="space-y-3" data-assistant-author-results="true">
            {view.skillRunIds.map((runId) => <RunAuthorCard key={runId} runId={runId} />)}
          </div>
        ) : null}

        {!selection && !isFailure && view.checkRunnerReports?.length ? (
          <div className="space-y-3" data-assistant-check-reports="true">
            {view.checkRunnerReports.map((item) => (
              <CheckRunnerReport key={item.key} report={item.report} visualsByRef={runVisualsByReport?.get(item.key)} />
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
            <span>{view.flags?.runningWithResult ? "仍在继续处理" : "正在处理你的请求"}</span>
          </div>
        ) : null}

        {!selection && !isFailure && decisionNotice ? (
          <div className="flex min-w-0 items-start gap-2 text-xs leading-5 text-warning-fg">
            <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
            <span className="min-w-0 break-words">{decisionNotice}</span>
          </div>
        ) : null}
      </div>

      {hasDetails && !piExperience ? (
        <AdminTechnicalDetails className="mt-2">
          {() => (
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
          )}
        </AdminTechnicalDetails>
      ) : null}
    </section>
  );
}
