"use client";

import { ArrowDown, ArrowUp, Boxes, GitBranch, Loader2, Plus } from "lucide-react";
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
      description="右侧面板只保留最常用的节点操作；完整编排和模板细节会放到更宽的抽屉里。"
      action={selectedCanvasTarget && selectedCanvasTarget.kind !== "start" && selectedCanvasTarget.kind !== "end" && selectedCanvasNodeId ? (
        <Button variant="ghost" size="sm" onClick={() => onOpenFullDetail(selectedCanvasNodeId)}>
          <ArrowDown className="h-3.5 w-3.5" />
          展开完整编辑
        </Button>
      ) : null}
    >
      <div className="space-y-4 px-6 py-5">
        <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border/70 bg-muted/10 px-4 py-3">
          <Badge variant="outline">
            {selectedInspectableNode ? `当前选中：${selectedInspectableNode.label}` : "当前未选中节点"}
          </Badge>
          {selectedInspectableNode?.issueCount ? (
            <Badge variant="danger">待补齐 {selectedInspectableNode.issueCount}</Badge>
          ) : null}
          {selectedInspectableNode?.warningCount ? (
            <Badge variant="warning">提醒 {selectedInspectableNode.warningCount}</Badge>
          ) : null}
          {issueNodeIds.length > 0 ? (
            <>
              <Badge variant="secondary">待补齐节点 {issueNodeIds.length}</Badge>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="ml-auto"
                onClick={() => onCycleInspectableNodes(issueNodeIds, -1)}
              >
                <ArrowUp className="h-3.5 w-3.5" />
                上一个待补齐
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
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
                className="ml-auto"
                onClick={() => onCycleInspectableNodes(warningNodeIds, -1)}
              >
                <ArrowUp className="h-3.5 w-3.5" />
                上一个提醒
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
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
              当前草稿没有待补齐节点，检查器可直接用于微调结构。
            </span>
          )}
        </div>

        <div className="rounded-2xl border border-border/70 bg-background/70 px-4 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="secondary">节点索引</Badge>
            <span className="text-xs text-muted-foreground">
              可以从这里直接跳到主流程、条件节点或任一分支步骤。
            </span>
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            {inspectableCanvasNodes.map((node) => (
              <Button
                key={node.id}
                type="button"
                size="sm"
                variant={selectedCanvasNodeId === node.id ? "default" : "outline"}
                className="gap-2"
                onClick={() => onSelectCanvasNode(node.id)}
              >
                <span>{node.label}</span>
                {node.issueCount > 0 ? <Badge variant="danger">待补齐 {node.issueCount}</Badge> : null}
                {node.issueCount === 0 && node.warningCount > 0 ? <Badge variant="warning">提醒 {node.warningCount}</Badge> : null}
              </Button>
            ))}
          </div>
        </div>

        {selectedCanvasTarget ? (
          <div className="rounded-2xl border border-border/70 bg-background/70 px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="outline">上下文路径</Badge>
              <span className="text-xs text-muted-foreground">
                这里展示当前节点前后接着谁，方便沿着流程连续巡检。
              </span>
            </div>
            <div className="mt-3 grid gap-3 lg:grid-cols-2">
              <div className="space-y-2">
                <div className="text-xs font-medium text-muted-foreground">前序节点</div>
                {selectedCanvasContext.previous.length > 0 ? (
                  <div className="flex flex-wrap gap-2">
                    {selectedCanvasContext.previous.map((node) => (
                      <Button
                        key={`prev-${node.id}`}
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => onSelectCanvasNode(node.id)}
                      >
                        <ArrowUp className="h-3.5 w-3.5" />
                        {node.label}
                      </Button>
                    ))}
                  </div>
                ) : (
                  <div className="text-xs text-muted-foreground">当前节点已经是这条路径的起点。</div>
                )}
              </div>
              <div className="space-y-2">
                <div className="text-xs font-medium text-muted-foreground">后续节点</div>
                {selectedCanvasContext.next.length > 0 ? (
                  <div className="flex flex-wrap gap-2">
                    {selectedCanvasContext.next.map((node) => (
                      <Button
                        key={`next-${node.id}`}
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => onSelectCanvasNode(node.id)}
                      >
                        <ArrowDown className="h-3.5 w-3.5" />
                        {node.label}
                      </Button>
                    ))}
                  </div>
                ) : (
                  <div className="text-xs text-muted-foreground">当前节点已经是这条路径的终点。</div>
                )}
              </div>
            </div>
          </div>
        ) : null}

        {selectedRunOverlayId && selectedCanvasTarget ? (
          <div className="rounded-2xl border border-info-border bg-info-bg/25 px-4 py-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="info">运行覆盖层</Badge>
              {selectedRunOverlaySummary || selectedRunOverlayDetail ? (
                <Badge variant={getWorkflowRunStatusVariant(selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status)}>
                  {getWorkflowRunStatusLabel(selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status)}
                </Badge>
              ) : null}
              <span className="text-xs text-muted-foreground">
                {selectedRunOverlayLabel || "当前选中运行"}
              </span>
            </div>

            {selectedRunOverlayLoading ? (
              <div className="mt-3 flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" />
                正在同步这个节点对应的运行结果...
              </div>
            ) : selectedRunOverlayError ? (
              <div className="mt-3 rounded-2xl border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
                {selectedRunOverlayError}
              </div>
            ) : selectedRuntimeStep ? (
              <div className="mt-3 space-y-3">
                <div className="flex flex-wrap items-center gap-2">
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
                      child run: <code>{selectedRuntimeStep.child_run_id}</code>
                    </span>
                  ) : null}
                </div>
                {clipWorkflowRuntimeText(selectedRuntimeStep.output) ? (
                  <div className="rounded-2xl border border-border/70 bg-background/70 px-3 py-3">
                    <div className="text-xs font-medium text-muted-foreground">输出预览</div>
                    <pre className="mt-2 whitespace-pre-wrap text-xs leading-5 text-foreground">
                      {clipWorkflowRuntimeText(selectedRuntimeStep.output)}
                    </pre>
                  </div>
                ) : null}
                {clipWorkflowRuntimeText(selectedRuntimeStep.error) ? (
                  <div className="rounded-2xl border border-danger-border bg-danger-bg px-3 py-3">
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
                当前选中的节点在这次运行里还没有对应的 step 轨迹，可能这次运行还没走到这里，或这个节点本身不是可执行 step。
              </p>
            )}
          </div>
        ) : null}

        {!selectedCanvasTarget ? (
          <div className="rounded-2xl border border-dashed border-border/80 bg-muted/10 px-4 py-8 text-sm text-muted-foreground">
            先在上面的画布里选中一个节点。选中后，这里会显示对应节点的可编辑配置和最常见的快捷动作。
          </div>
        ) : null}

        {selectedCanvasTarget?.kind === "start" ? (
          <div className="space-y-4 rounded-2xl border border-border/70 bg-muted/10 px-4 py-4">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">Start</Badge>
                <Badge variant="secondary">工作流入口</Badge>
                {(steps[0]?.nodeId || conditionDraft?.nodeId || "end_1") ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="ml-auto"
                    onClick={() => onSelectCanvasNode(steps[0]?.nodeId ?? conditionDraft?.nodeId ?? "end_1")}
                  >
                    <ArrowDown className="h-3.5 w-3.5" />
                    选中下一节点
                  </Button>
                ) : null}
              </div>
              <p className="text-sm text-muted-foreground">
                Start 节点代表 workflow 的原始输入。当前 beta 里，主流程必须从这里开始串起至少一个子 Skill。
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="outline" size="sm" onClick={onAddStep}>
                <Plus className="h-3.5 w-3.5" />
                追加主流程步骤
              </Button>
              <Button type="button" variant="ghost" size="sm" onClick={() => onFocusCatalogForTarget("main")}>
                <Boxes className="h-3.5 w-3.5" />
                去目录补主流程
              </Button>
            </div>
          </div>
        ) : null}

        {selectedCanvasTarget?.kind === "end" ? (
          <div className="space-y-4 rounded-2xl border border-border/70 bg-muted/10 px-4 py-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2">
                <Badge variant="warning">End</Badge>
                {conditionDraft ? <Badge variant="info">分支汇总出口</Badge> : <Badge variant="secondary">主流程出口</Badge>}
              </div>
              <p className="text-sm text-muted-foreground">
                End 节点表示当前流程的出口。你可以从这里继续补主流程末尾，或者在已有条件节点下继续扩展分支步骤。
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              {!conditionDraft ? (
                <>
                  <Button type="button" variant="outline" size="sm" onClick={onAddStep}>
                    <Plus className="h-3.5 w-3.5" />
                    追加主流程步骤
                  </Button>
                  <Button type="button" variant="ghost" size="sm" onClick={() => onFocusCatalogForTarget("main")}>
                    <Boxes className="h-3.5 w-3.5" />
                    去目录补主流程
                  </Button>
                  <Button type="button" variant="outline" size="sm" onClick={onAddCondition} disabled={!canAddCondition}>
                    <GitBranch className="h-3.5 w-3.5" />
                    在末尾追加条件分支
                  </Button>
                </>
              ) : (
                <>
                  <Button type="button" variant="outline" size="sm" onClick={() => onAddBranchStep("yes")}>
                    <Plus className="h-3.5 w-3.5" />
                    YES 分支加一步
                  </Button>
                  <Button type="button" variant="ghost" size="sm" onClick={() => onFocusCatalogForTarget("yes")}>
                    <Boxes className="h-3.5 w-3.5" />
                    去目录补 YES
                  </Button>
                  <Button type="button" variant="outline" size="sm" onClick={() => onAddBranchStep("no")}>
                    <Plus className="h-3.5 w-3.5" />
                    NO 分支加一步
                  </Button>
                  <Button type="button" variant="ghost" size="sm" onClick={() => onFocusCatalogForTarget("no")}>
                    <Boxes className="h-3.5 w-3.5" />
                    去目录补 NO
                  </Button>
                </>
              )}
            </div>
          </div>
        ) : null}

        {selectedCanvasTarget?.kind === "main-step" ? (
          <div className="space-y-4 rounded-2xl border border-border/70 bg-muted/10 px-4 py-4">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">主流程 Step {selectedCanvasTarget.index + 1}</Badge>
                {selectedCanvasTarget.step.skillName ? <Badge variant="secondary">{selectedCanvasTarget.step.skillName}</Badge> : null}
                <div className="ml-auto flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => onSelectCanvasNode(selectedCanvasTarget.index > 0 ? steps[selectedCanvasTarget.index - 1]?.nodeId ?? null : "start_1")}
                  >
                    <ArrowUp className="h-3.5 w-3.5" />
                    上一节点
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => onSelectCanvasNode(
                      selectedCanvasTarget.index < steps.length - 1
                        ? steps[selectedCanvasTarget.index + 1]?.nodeId ?? null
                        : conditionDraft?.nodeId ?? "end_1",
                    )}
                  >
                    <ArrowDown className="h-3.5 w-3.5" />
                    下一节点
                  </Button>
                  <Button type="button" variant="ghost" size="sm" onClick={() => onFocusCatalogForTarget("main")}>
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
              label={`主流程 Step ${selectedCanvasTarget.index + 1}`}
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
              headerActions={conditionDraft ? (
                <>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onRequestMoveMainStepToBranch("yes", selectedCanvasTarget.index)}
                    disabled={steps.length <= 1}
                  >
                    送到 YES
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onRequestMoveMainStepToBranch("no", selectedCanvasTarget.index)}
                    disabled={steps.length <= 1}
                  >
                    送到 NO
                  </Button>
                </>
              ) : null}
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
          <div className="space-y-4 rounded-2xl border border-border/70 bg-muted/10 px-4 py-4">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={selectedCanvasTarget.branch === "yes" ? "success" : "secondary"}>
                  {selectedCanvasTarget.branch === "yes" ? "YES" : "NO"} {selectedCanvasTarget.index + 1}
                </Badge>
                {selectedCanvasTarget.step.skillName ? <Badge variant="secondary">{selectedCanvasTarget.step.skillName}</Badge> : null}
                <div className="ml-auto flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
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
                    onClick={() => onFocusCatalogForTarget(selectedCanvasTarget.branch)}
                  >
                    <Boxes className="h-3.5 w-3.5" />
                    去目录补当前分支
                  </Button>
                </div>
              </div>
              <p className="text-sm text-muted-foreground">
                这个节点位于 {selectedCanvasTarget.branch === "yes" ? "YES" : "NO"} 分支上。这里保留分支常用动作；完整模板和依赖详情可在抽屉里继续编辑。
              </p>
            </div>
            <WorkflowStepCard
              label={`${selectedCanvasTarget.branch === "yes" ? "YES" : "NO"} ${selectedCanvasTarget.index + 1}`}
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
              headerActions={(
                <>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onRequestMoveBranchStepToMain(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
                  >
                    送回主流程
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onRequestMoveBranchStepToOtherBranch(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
                  >
                    送到{selectedCanvasTarget.branch === "yes" ? "NO" : "YES"}
                  </Button>
                </>
              )}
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
