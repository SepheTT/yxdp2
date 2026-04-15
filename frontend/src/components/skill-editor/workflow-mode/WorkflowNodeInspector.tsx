"use client";

import { ArrowDown, ArrowUp, Boxes, ChevronDown, GitBranch, Loader2, Plus } from "lucide-react";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type {
  GeneralTaskAuditItem,
  GeneralTaskDetail,
  WorkflowAvailableSkill,
  WorkflowTraceStep,
} from "@/lib/api";
import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";
import type { WorkflowReferenceConsumer } from "./workflow-reference-analysis";
import { WorkflowConditionEditor } from "./WorkflowConditionEditor";
import { WorkflowStepCard } from "./WorkflowStepCard";
import type {
  InspectableCanvasNode,
  SelectedCanvasContext,
  SelectedCanvasTarget,
  WorkflowStepFeedback,
  WorkflowTemplateReferenceOption,
} from "./workflow-editor-types";
import {
  clipWorkflowRuntimeText,
  formatWorkflowRunDuration,
  getWorkflowRunStatusLabel,
  getWorkflowRunStatusVariant,
} from "./workflow-run-presenters";

type WorkflowNodeInspectorProps = {
  selectedCanvasNodeId: string | null;
  selectedInspectableNode: InspectableCanvasNode | null;
  issueNodeIds: string[];
  warningNodeIds: string[];
  selectedIssueIndex: number;
  selectedWarningIndex: number;
  inspectableCanvasNodes: InspectableCanvasNode[];
  selectedCanvasContext: SelectedCanvasContext;
  selectedCanvasTarget: SelectedCanvasTarget | null;
  selectedRunOverlayId: string | null;
  selectedRunOverlaySummary: GeneralTaskAuditItem | null;
  selectedRunOverlayDetail: GeneralTaskDetail | null;
  selectedRunOverlayLabel: string;
  selectedRunOverlayLoading: boolean;
  selectedRunOverlayError: string | null;
  selectedRuntimeStep: WorkflowTraceStep | null;
  selectedRuntimeSummary: string | null;
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
  canAddCondition: boolean;
  conditionIssues: string[];
  skillOptions: WorkflowAvailableSkill[];
  availableSkills: WorkflowAvailableSkill[];
  mainStepTemplateReferenceOptions: WorkflowTemplateReferenceOption[][];
  yesStepTemplateReferenceOptions: WorkflowTemplateReferenceOption[][];
  noStepTemplateReferenceOptions: WorkflowTemplateReferenceOption[][];
  mainStepFeedback: WorkflowStepFeedback[];
  yesStepFeedback: WorkflowStepFeedback[];
  noStepFeedback: WorkflowStepFeedback[];
  mainStepAdvancedReferenceCounts: number[];
  yesStepAdvancedReferenceCounts: number[];
  noStepAdvancedReferenceCounts: number[];
  directNodeConsumersByNodeId: Record<string, WorkflowReferenceConsumer[]>;
  outputKeyConsumersByOutputKey: Record<string, WorkflowReferenceConsumer[]>;
  onOpenFullDetail: (nodeId: string) => void;
  onCycleInspectableNodes: (nodeIds: string[], direction: -1 | 1) => void;
  onSelectCanvasNode: (nodeId: string | null) => void;
  onFocusCatalogForTarget: (target: "main" | "yes" | "no") => void;
  onAddStep: () => void;
  onAddCondition: () => void;
  onAddBranchStep: (branch: "yes" | "no") => void;
  onUpdateStep: (index: number, patch: Partial<WorkflowStepDraft>) => void;
  onInsertStepAfter: (index: number) => void;
  onDuplicateStep: (index: number) => void;
  onRequestResetStep: (index: number) => void;
  onRequestMoveStep: (index: number, direction: -1 | 1) => void;
  onRequestRemoveStep: (index: number) => void;
  onRequestMoveMainStepToBranch: (branch: "yes" | "no", stepIndex: number) => void;
  onUpdateCondition: (patch: Partial<WorkflowConditionDraft>) => void;
  onSwapConditionBranches: () => void;
  onCopyBranchToOther: (branch: "yes" | "no") => void;
  onRequestClearBranch: (branch: "yes" | "no") => void;
  onRequestRemoveCondition: () => void;
  onUpdateBranchStep: (
    branch: "yes" | "no",
    index: number,
    patch: Partial<WorkflowStepDraft>,
  ) => void;
  onInsertBranchStepAfter: (branch: "yes" | "no", index: number) => void;
  onDuplicateBranchStep: (branch: "yes" | "no", index: number) => void;
  onRequestResetBranchStep: (branch: "yes" | "no", index: number) => void;
  onRequestMoveBranchStep: (branch: "yes" | "no", index: number, direction: -1 | 1) => void;
  onRequestRemoveBranchStep: (branch: "yes" | "no", index: number) => void;
  onRequestMoveBranchStepToMain: (branch: "yes" | "no", index: number) => void;
  onRequestMoveBranchStepToOtherBranch: (branch: "yes" | "no", index: number) => void;
};

function getOutputKeyConsumers(
  step: WorkflowStepDraft,
  outputKeyConsumersByOutputKey: Record<string, WorkflowReferenceConsumer[]>,
): WorkflowReferenceConsumer[] {
  const outputKey = step.outputKey.trim();
  return outputKey ? outputKeyConsumersByOutputKey[outputKey] ?? [] : [];
}

export function WorkflowNodeInspector({
  selectedCanvasNodeId,
  selectedInspectableNode,
  issueNodeIds,
  warningNodeIds,
  selectedIssueIndex,
  selectedWarningIndex,
  inspectableCanvasNodes,
  selectedCanvasContext,
  selectedCanvasTarget,
  selectedRunOverlayId,
  selectedRunOverlaySummary,
  selectedRunOverlayDetail,
  selectedRunOverlayLabel,
  selectedRunOverlayLoading,
  selectedRunOverlayError,
  selectedRuntimeStep,
  selectedRuntimeSummary,
  steps,
  conditionDraft,
  canAddCondition,
  conditionIssues,
  skillOptions,
  availableSkills,
  mainStepTemplateReferenceOptions,
  yesStepTemplateReferenceOptions,
  noStepTemplateReferenceOptions,
  mainStepFeedback,
  yesStepFeedback,
  noStepFeedback,
  mainStepAdvancedReferenceCounts,
  yesStepAdvancedReferenceCounts,
  noStepAdvancedReferenceCounts,
  directNodeConsumersByNodeId,
  outputKeyConsumersByOutputKey,
  onOpenFullDetail,
  onCycleInspectableNodes,
  onSelectCanvasNode,
  onFocusCatalogForTarget,
  onAddStep,
  onAddCondition,
  onAddBranchStep,
  onUpdateStep,
  onInsertStepAfter,
  onDuplicateStep,
  onRequestResetStep,
  onRequestMoveStep,
  onRequestRemoveStep,
  onRequestMoveMainStepToBranch,
  onUpdateCondition,
  onSwapConditionBranches,
  onCopyBranchToOther,
  onRequestClearBranch,
  onRequestRemoveCondition,
  onUpdateBranchStep,
  onInsertBranchStepAfter,
  onDuplicateBranchStep,
  onRequestResetBranchStep,
  onRequestMoveBranchStep,
  onRequestRemoveBranchStep,
  onRequestMoveBranchStepToMain,
  onRequestMoveBranchStepToOtherBranch,
}: WorkflowNodeInspectorProps) {
  return (
    <PageSectionCard
      title="快速编辑"
      description="右侧只保留最常用的节点操作；更完整的模板、引用和分支设置会放到展开抽屉里。"
      headerClassName="px-4 py-3"
      action={selectedCanvasTarget && selectedCanvasTarget.kind !== "start" && selectedCanvasTarget.kind !== "end" && selectedCanvasNodeId ? (
        <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => onOpenFullDetail(selectedCanvasNodeId)}>
          <ArrowDown className="h-3.5 w-3.5" />
          展开完整编辑
        </Button>
      ) : null}
    >
      <div className="space-y-3 px-4 py-4">
        <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-border-faint bg-secondary px-3 py-2.5">
          <Badge variant="outline">
            {selectedInspectableNode ? `正在查看：${selectedInspectableNode.label}` : "当前还没选中节点"}
          </Badge>
          {selectedInspectableNode?.issueCount ? (
            <Badge variant="danger">待补齐 {selectedInspectableNode.issueCount}</Badge>
          ) : null}
          {selectedInspectableNode?.warningCount ? (
            <Badge variant="warning">提醒 {selectedInspectableNode.warningCount}</Badge>
          ) : null}
          {issueNodeIds.length > 0 ? (
            <>
              <Badge variant="secondary">待处理节点 {issueNodeIds.length}</Badge>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="ml-auto h-7 px-2 text-xs"
                onClick={() => onCycleInspectableNodes(issueNodeIds, -1)}
              >
                <ArrowUp className="h-3.5 w-3.5" />
                上一个待补齐
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => onCycleInspectableNodes(issueNodeIds, 1)}
              >
                <ArrowDown className="h-3.5 w-3.5" />
                下一个待补齐
              </Button>
              {selectedIssueIndex >= 0 ? (
                <span className="text-xs text-muted-foreground">
                  第 {selectedIssueIndex + 1} / {issueNodeIds.length} 个
                </span>
              ) : null}
            </>
          ) : warningNodeIds.length > 0 ? (
            <>
              <Badge variant="secondary">提醒节点 {warningNodeIds.length}</Badge>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="ml-auto h-7 px-2 text-xs"
                onClick={() => onCycleInspectableNodes(warningNodeIds, -1)}
              >
                <ArrowUp className="h-3.5 w-3.5" />
                上一个提醒
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => onCycleInspectableNodes(warningNodeIds, 1)}
              >
                <ArrowDown className="h-3.5 w-3.5" />
                下一个提醒
              </Button>
              {selectedWarningIndex >= 0 ? (
                <span className="text-xs text-muted-foreground">
                  第 {selectedWarningIndex + 1} / {warningNodeIds.length} 个
                </span>
              ) : null}
            </>
          ) : (
            <span className="ml-auto text-xs text-muted-foreground">
              当前没有待补齐项，可以直接在这里微调流程。
            </span>
          )}
        </div>

        <Collapsible defaultOpen={false}>
            <div className="rounded-lg border border-border-faint bg-background px-3 py-2.5">
              <CollapsibleTrigger asChild>
                <button type="button" className="flex w-full items-center gap-1.5 text-left">
                <Badge variant="secondary">节点列表</Badge>
                <span className="text-xs text-muted-foreground">快速跳转到任一节点</span>
                <ChevronDown className="ml-auto h-3.5 w-3.5 text-muted-foreground transition-transform [[data-state=open]_&]:rotate-180" />
                </button>
              </CollapsibleTrigger>
            <CollapsibleContent>
              <div className="mt-3 flex flex-wrap gap-2">
                {inspectableCanvasNodes.map((node) => (
                  <Button
                    key={node.id}
                    type="button"
                    size="sm"
                    variant={selectedCanvasNodeId === node.id ? "default" : "outline"}
                    className="h-7 gap-1.5 px-2 text-xs"
                    onClick={() => onSelectCanvasNode(node.id)}
                  >
                    <span>{node.label}</span>
                    {node.issueCount > 0 ? <Badge variant="danger">{node.issueCount}</Badge> : null}
                    {node.issueCount === 0 && node.warningCount > 0 ? <Badge variant="warning">{node.warningCount}</Badge> : null}
                  </Button>
                ))}
              </div>
            </CollapsibleContent>
          </div>
        </Collapsible>

        {selectedCanvasTarget ? (
          <Collapsible defaultOpen={false}>
            <div className="rounded-lg border border-border-faint bg-background px-3 py-2.5">
              <CollapsibleTrigger asChild>
                <button type="button" className="flex w-full items-center gap-1.5 text-left">
                  <Badge variant="outline">前后关系</Badge>
                  <span className="text-xs text-muted-foreground">查看前后相邻节点</span>
                  <ChevronDown className="ml-auto h-3.5 w-3.5 text-muted-foreground transition-transform [[data-state=open]_&]:rotate-180" />
                </button>
              </CollapsibleTrigger>
              <CollapsibleContent>
                <div className="mt-3 space-y-3">
                  <div className="space-y-2">
                    <div className="text-xs font-medium text-muted-foreground">前序</div>
                    {selectedCanvasContext.previous.length > 0 ? (
                      <div className="flex flex-wrap gap-1">
                        {selectedCanvasContext.previous.map((node) => (
                          <Button key={`prev-${node.id}`} type="button" size="sm" variant="outline" className="h-7 px-2 text-xs" onClick={() => onSelectCanvasNode(node.id)}>
                            {node.label}
                          </Button>
                        ))}
                      </div>
                    ) : (
                      <p className="text-xs text-muted-foreground">起点</p>
                    )}
                  </div>
                  <div className="space-y-2">
                    <div className="text-xs font-medium text-muted-foreground">后续</div>
                    {selectedCanvasContext.next.length > 0 ? (
                      <div className="flex flex-wrap gap-1">
                        {selectedCanvasContext.next.map((node) => (
                          <Button key={`next-${node.id}`} type="button" size="sm" variant="outline" className="h-7 px-2 text-xs" onClick={() => onSelectCanvasNode(node.id)}>
                            {node.label}
                          </Button>
                        ))}
                      </div>
                    ) : (
                      <p className="text-xs text-muted-foreground">终点</p>
                    )}
                  </div>
                </div>
              </CollapsibleContent>
            </div>
          </Collapsible>
        ) : null}

        {selectedRunOverlayId && selectedCanvasTarget ? (
          <div className="rounded-lg border border-info-border bg-info-bg/25 px-3 py-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant="info">运行回放</Badge>
              {selectedRunOverlaySummary || selectedRunOverlayDetail ? (
                <Badge variant={getWorkflowRunStatusVariant(selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status)}>
                  {getWorkflowRunStatusLabel(selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status)}
                </Badge>
              ) : null}
              <span className="text-xs text-muted-foreground">
                {selectedRunOverlayLabel || "当前查看运行"}
              </span>
            </div>

            {selectedRunOverlayLoading ? (
              <div className="mt-2.5 flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" />
                正在读取这个节点的运行结果...
              </div>
            ) : selectedRunOverlayError ? (
              <div className="mt-2.5 rounded-lg border border-danger-border bg-danger-bg px-2.5 py-2.5 text-sm text-danger-fg">
                {selectedRunOverlayError}
              </div>
            ) : selectedRuntimeStep ? (
              <div className="mt-2.5 space-y-2.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge variant={getWorkflowRunStatusVariant(selectedRuntimeStep.status)}>
                    {getWorkflowRunStatusLabel(selectedRuntimeStep.status)}
                  </Badge>
                  {selectedRuntimeStep.output_key ? (
                    <Badge variant="outline">变量 {selectedRuntimeStep.output_key}</Badge>
                  ) : null}
                  {formatWorkflowRunDuration(selectedRuntimeStep.duration_ms) ? (
                    <span className="text-xs text-muted-foreground">
                      {formatWorkflowRunDuration(selectedRuntimeStep.duration_ms)}
                    </span>
                  ) : null}
                  {selectedRuntimeStep.child_run_id ? (
                    <span className="text-xs text-muted-foreground">
                      子运行: <code>{selectedRuntimeStep.child_run_id}</code>
                    </span>
                  ) : null}
                </div>
                {clipWorkflowRuntimeText(selectedRuntimeStep.output) ? (
                  <div className="rounded-lg border border-border-faint bg-background px-2.5 py-2.5">
                    <div className="text-xs font-medium text-muted-foreground">输出预览</div>
                    <pre className="mt-2 whitespace-pre-wrap text-xs leading-5 text-foreground">
                      {clipWorkflowRuntimeText(selectedRuntimeStep.output)}
                    </pre>
                  </div>
                ) : null}
                {clipWorkflowRuntimeText(selectedRuntimeStep.error) ? (
                  <div className="rounded-lg border border-danger-border bg-danger-bg px-2.5 py-2.5">
                    <div className="text-xs font-medium text-danger-fg">错误信息</div>
                    <pre className="mt-2 whitespace-pre-wrap text-xs leading-5 text-danger-fg">
                      {clipWorkflowRuntimeText(selectedRuntimeStep.error)}
                    </pre>
                  </div>
                ) : null}
              </div>
            ) : selectedRuntimeSummary ? (
              <p className="mt-3 text-sm leading-6 text-muted-foreground">
                {selectedRuntimeSummary}
              </p>
            ) : (
              <p className="mt-3 text-sm leading-6 text-muted-foreground">
                当前选中的节点在这次运行里还没有对应的执行记录，可能这次运行还没走到这里，或者这个节点本身不参与执行。
              </p>
            )}
          </div>
        ) : null}

        {!selectedCanvasTarget ? (
          <div className="rounded-lg border border-dashed border-border-faint bg-secondary px-3 py-6 text-sm text-muted-foreground">
            先在上面的画布里选中一个节点。选中后，这里会显示对应节点的可编辑配置和最常见的快捷动作。
          </div>
        ) : null}

        {selectedCanvasTarget?.kind === "start" ? (
          <div className="space-y-3 rounded-lg border border-border-faint bg-secondary px-3 py-3">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">开始</Badge>
                <Badge variant="secondary">流程入口</Badge>
                {(steps[0]?.nodeId || conditionDraft?.nodeId || "end_1") ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="ml-auto h-7 px-2 text-xs"
                    onClick={() => onSelectCanvasNode(steps[0]?.nodeId ?? conditionDraft?.nodeId ?? "end_1")}
                  >
                    <ArrowDown className="h-3.5 w-3.5" />
                    选中下一节点
                  </Button>
                ) : null}
              </div>
              <p className="text-sm text-muted-foreground">
                开始节点代表流程的原始输入。当前画布里，主流程必须从这里开始串起至少一个子技能。
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={onAddStep}>
                <Plus className="h-3.5 w-3.5" />
                追加主流程步骤
              </Button>
              <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => onFocusCatalogForTarget("main")}>
                <Boxes className="h-3.5 w-3.5" />
                去目录补主流程
              </Button>
            </div>
          </div>
        ) : null}

        {selectedCanvasTarget?.kind === "end" ? (
          <div className="space-y-3 rounded-lg border border-border-faint bg-secondary px-3 py-3">
            <div className="space-y-1">
              <div className="flex items-center gap-2">
                <Badge variant="warning">结束</Badge>
                {conditionDraft ? <Badge variant="info">分支汇总出口</Badge> : <Badge variant="secondary">主流程出口</Badge>}
              </div>
              <p className="text-sm text-muted-foreground">
                结束节点表示当前流程的出口。你可以从这里继续补主流程末尾，或者在已有条件节点下继续扩展分支步骤。
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              {!conditionDraft ? (
                <>
                  <Button type="button" variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={onAddStep}>
                    <Plus className="h-3.5 w-3.5" />
                    追加主流程步骤
                  </Button>
                  <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => onFocusCatalogForTarget("main")}>
                    <Boxes className="h-3.5 w-3.5" />
                    去目录补主流程
                  </Button>
                  <Button type="button" variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={onAddCondition} disabled={!canAddCondition}>
                    <GitBranch className="h-3.5 w-3.5" />
                    在末尾追加条件分支
                  </Button>
                </>
              ) : (
                <>
                  <Button type="button" variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={() => onAddBranchStep("yes")}>
                    <Plus className="h-3.5 w-3.5" />
                    是分支加一步
                  </Button>
                  <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => onFocusCatalogForTarget("yes")}>
                    <Boxes className="h-3.5 w-3.5" />
                    去目录补是分支
                  </Button>
                  <Button type="button" variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={() => onAddBranchStep("no")}>
                    <Plus className="h-3.5 w-3.5" />
                    否分支加一步
                  </Button>
                  <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => onFocusCatalogForTarget("no")}>
                    <Boxes className="h-3.5 w-3.5" />
                    去目录补否分支
                  </Button>
                </>
              )}
            </div>
          </div>
        ) : null}

        {selectedCanvasTarget?.kind === "main-step" ? (
          <div className="space-y-3 rounded-lg border border-border-faint bg-secondary px-3 py-3">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">主流程步骤 {selectedCanvasTarget.index + 1}</Badge>
                {selectedCanvasTarget.step.skillName ? <Badge variant="secondary">{selectedCanvasTarget.step.skillName}</Badge> : null}
                <div className="ml-auto flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => onSelectCanvasNode(selectedCanvasTarget.index > 0 ? steps[selectedCanvasTarget.index - 1]?.nodeId ?? null : "start_1")}
                  >
                    <ArrowUp className="h-3.5 w-3.5" />
                    上一节点
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => onSelectCanvasNode(
                      selectedCanvasTarget.index < steps.length - 1
                        ? steps[selectedCanvasTarget.index + 1]?.nodeId ?? null
                        : conditionDraft?.nodeId ?? "end_1",
                    )}
                  >
                    <ArrowDown className="h-3.5 w-3.5" />
                    下一节点
                  </Button>
                  <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => onFocusCatalogForTarget("main")}>
                    <Boxes className="h-3.5 w-3.5" />
                    去目录补主流程
                  </Button>
                </div>
              </div>
              <p className="text-sm text-muted-foreground">
                这个节点位于主流程上。这里保留常用字段和快捷动作；更宽的模板编辑与引用分析已经收进完整编辑抽屉。
              </p>
            </div>
            <WorkflowStepCard
              label={`主流程步骤 ${selectedCanvasTarget.index + 1}`}
              step={selectedCanvasTarget.step}
              index={selectedCanvasTarget.index}
              total={steps.length}
              skillOptions={skillOptions}
              availableSkills={availableSkills}
              templateReferenceOptions={mainStepTemplateReferenceOptions[selectedCanvasTarget.index] ?? []}
              errors={mainStepFeedback[selectedCanvasTarget.index]?.errors ?? []}
              warnings={mainStepFeedback[selectedCanvasTarget.index]?.warnings ?? []}
              advancedReferenceCount={mainStepAdvancedReferenceCounts[selectedCanvasTarget.index] ?? 0}
              directReferenceConsumers={directNodeConsumersByNodeId[selectedCanvasTarget.step.nodeId] ?? []}
              outputKeyConsumers={getOutputKeyConsumers(selectedCanvasTarget.step, outputKeyConsumersByOutputKey)}
              detailLevel="quick"
              onOpenFullDetail={() => onOpenFullDetail(selectedCanvasTarget.step.nodeId)}
              overflowActions={conditionDraft ? [
                { key: "to-yes", label: "送到是分支", onClick: () => onRequestMoveMainStepToBranch("yes", selectedCanvasTarget.index), disabled: steps.length <= 1 },
                { key: "to-no", label: "送到否分支", onClick: () => onRequestMoveMainStepToBranch("no", selectedCanvasTarget.index), disabled: steps.length <= 1 },
              ] : undefined}
              onUpdate={(patch) => onUpdateStep(selectedCanvasTarget.index, patch)}
              onInsertAfter={() => onInsertStepAfter(selectedCanvasTarget.index)}
              onDuplicate={() => onDuplicateStep(selectedCanvasTarget.index)}
              onReset={() => onRequestResetStep(selectedCanvasTarget.index)}
              onMove={(direction) => onRequestMoveStep(selectedCanvasTarget.index, direction)}
              onRemove={() => onRequestRemoveStep(selectedCanvasTarget.index)}
            />
          </div>
        ) : null}

        {selectedCanvasTarget?.kind === "condition" ? (
          <WorkflowConditionEditor
            condition={selectedCanvasTarget.condition}
            steps={steps}
            conditionIssues={conditionIssues}
            onSelectCanvasNode={onSelectCanvasNode}
            onOpenFullDetail={onOpenFullDetail}
            onUpdateCondition={onUpdateCondition}
            onAddBranchStep={onAddBranchStep}
            onFocusCatalogForTarget={(target) => onFocusCatalogForTarget(target)}
            onSwapConditionBranches={onSwapConditionBranches}
            onCopyBranchToOther={onCopyBranchToOther}
            onRequestClearBranch={onRequestClearBranch}
            onRequestRemoveCondition={onRequestRemoveCondition}
          />
        ) : null}

        {selectedCanvasTarget?.kind === "branch-step" ? (
          <div className="space-y-3 rounded-lg border border-border-faint bg-secondary px-3 py-3">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={selectedCanvasTarget.branch === "yes" ? "success" : "secondary"}>
                  {selectedCanvasTarget.branch === "yes" ? "是分支" : "否分支"} {selectedCanvasTarget.index + 1}
                </Badge>
                {selectedCanvasTarget.step.skillName ? <Badge variant="secondary">{selectedCanvasTarget.step.skillName}</Badge> : null}
                <div className="ml-auto flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => onSelectCanvasNode(
                      selectedCanvasTarget.index > 0
                        ? (
                          selectedCanvasTarget.branch === "yes"
                            ? conditionDraft?.yesSteps[selectedCanvasTarget.index - 1]?.nodeId
                            : conditionDraft?.noSteps[selectedCanvasTarget.index - 1]?.nodeId
                        ) ?? null
                        : conditionDraft?.nodeId ?? null,
                    )}
                  >
                    <ArrowUp className="h-3.5 w-3.5" />
                    上一节点
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => onSelectCanvasNode(
                      selectedCanvasTarget.branch === "yes"
                        ? conditionDraft?.yesSteps[selectedCanvasTarget.index + 1]?.nodeId ?? "end_1"
                        : conditionDraft?.noSteps[selectedCanvasTarget.index + 1]?.nodeId ?? "end_1",
                    )}
                  >
                    <ArrowDown className="h-3.5 w-3.5" />
                    下一节点
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => onFocusCatalogForTarget(selectedCanvasTarget.branch)}
                  >
                    <Boxes className="h-3.5 w-3.5" />
                    去目录补当前分支
                  </Button>
                </div>
              </div>
              <p className="text-sm text-muted-foreground">
                这个节点位于 {selectedCanvasTarget.branch === "yes" ? "是分支" : "否分支"} 上。这里保留分支常用动作；完整模板和依赖详情可在抽屉里继续编辑。
              </p>
            </div>
            <WorkflowStepCard
              label={`${selectedCanvasTarget.branch === "yes" ? "是分支" : "否分支"} ${selectedCanvasTarget.index + 1}`}
              step={selectedCanvasTarget.step}
              index={selectedCanvasTarget.index}
              total={(selectedCanvasTarget.branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps)?.length ?? 0}
              skillOptions={skillOptions}
              availableSkills={availableSkills}
              templateReferenceOptions={(
                selectedCanvasTarget.branch === "yes"
                  ? yesStepTemplateReferenceOptions
                  : noStepTemplateReferenceOptions
              )[selectedCanvasTarget.index] ?? []}
              errors={(selectedCanvasTarget.branch === "yes" ? yesStepFeedback : noStepFeedback)[selectedCanvasTarget.index]?.errors ?? []}
              warnings={(selectedCanvasTarget.branch === "yes" ? yesStepFeedback : noStepFeedback)[selectedCanvasTarget.index]?.warnings ?? []}
              advancedReferenceCount={(
                selectedCanvasTarget.branch === "yes"
                  ? yesStepAdvancedReferenceCounts
                  : noStepAdvancedReferenceCounts
              )[selectedCanvasTarget.index] ?? 0}
              directReferenceConsumers={directNodeConsumersByNodeId[selectedCanvasTarget.step.nodeId] ?? []}
              outputKeyConsumers={getOutputKeyConsumers(selectedCanvasTarget.step, outputKeyConsumersByOutputKey)}
              detailLevel="quick"
              onOpenFullDetail={() => onOpenFullDetail(selectedCanvasTarget.step.nodeId)}
              overflowActions={[
                { key: "to-main", label: "送回主流程", onClick: () => onRequestMoveBranchStepToMain(selectedCanvasTarget.branch, selectedCanvasTarget.index) },
                { key: "to-other", label: `送到${selectedCanvasTarget.branch === "yes" ? "否分支" : "是分支"}`, onClick: () => onRequestMoveBranchStepToOtherBranch(selectedCanvasTarget.branch, selectedCanvasTarget.index) },
              ]}
              onUpdate={(patch) => onUpdateBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index, patch)}
              onInsertAfter={() => onInsertBranchStepAfter(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
              onDuplicate={() => onDuplicateBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
              onReset={() => onRequestResetBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
              onMove={(direction) => onRequestMoveBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index, direction)}
              onRemove={() => onRequestRemoveBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
            />
          </div>
        ) : null}
      </div>
    </PageSectionCard>
  );
}

export default WorkflowNodeInspector;
