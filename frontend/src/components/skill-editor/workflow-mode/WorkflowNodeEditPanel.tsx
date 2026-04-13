"use client";

import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { WorkflowAvailableSkill } from "@/lib/api";
import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";
import type { WorkflowReferenceConsumer } from "./workflow-reference-analysis";
import type {
  SelectedCanvasTarget,
  WorkflowStepFeedback,
  WorkflowTemplateReferenceOption,
} from "./workflow-editor-types";
import { WorkflowStepCard } from "./WorkflowStepCard";
import { WorkflowConditionEditor } from "./WorkflowConditionEditor";

function getOutputKeyConsumers(
  step: WorkflowStepDraft,
  outputKeyConsumersByOutputKey: Record<string, WorkflowReferenceConsumer[]>,
): WorkflowReferenceConsumer[] {
  const outputKey = step.outputKey.trim();
  return outputKey ? outputKeyConsumersByOutputKey[outputKey] ?? [] : [];
}

type WorkflowNodeEditPanelProps = {
  open: boolean;
  selectedCanvasTarget: SelectedCanvasTarget | null;
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
  conditionIssues: string[];
  canAddCondition: boolean;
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
  onClose: () => void;
  onOpenFullDetail: (nodeId: string) => void;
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
  onUpdateBranchStep: (branch: "yes" | "no", index: number, patch: Partial<WorkflowStepDraft>) => void;
  onInsertBranchStepAfter: (branch: "yes" | "no", index: number) => void;
  onDuplicateBranchStep: (branch: "yes" | "no", index: number) => void;
  onRequestResetBranchStep: (branch: "yes" | "no", index: number) => void;
  onRequestMoveBranchStep: (branch: "yes" | "no", index: number, direction: -1 | 1) => void;
  onRequestRemoveBranchStep: (branch: "yes" | "no", index: number) => void;
  onRequestMoveBranchStepToMain: (branch: "yes" | "no", index: number) => void;
  onRequestMoveBranchStepToOtherBranch: (branch: "yes" | "no", index: number) => void;
  onAddBranchStep: (branch: "yes" | "no") => void;
  onFocusCatalogForTarget: (target: "yes" | "no") => void;
  onSelectCanvasNode: (nodeId: string | null) => void;
};

export function WorkflowNodeEditPanel({
  open,
  selectedCanvasTarget,
  steps,
  conditionDraft,
  conditionIssues,
  canAddCondition,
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
  onClose,
  onOpenFullDetail,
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
  onAddBranchStep,
  onFocusCatalogForTarget,
  onSelectCanvasNode,
}: WorkflowNodeEditPanelProps) {
  return (
    <div
      className={cn(
        "absolute right-0 top-0 bottom-0 z-20 w-[380px] border-l border-border-faint bg-card shadow-lg transition-transform duration-200",
        open ? "translate-x-0" : "translate-x-full",
      )}
      data-testid="workflow-node-edit-panel"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onClose();
          // Move focus back to the canvas so subsequent keyboard shortcuts work
          const canvas = document.querySelector<HTMLElement>("[data-testid='workflow-canvas-region']");
          canvas?.focus();
        }
      }}
    >
      <div className="flex h-full flex-col">
        <div className="flex shrink-0 items-center justify-between border-b border-border-faint px-4 py-3">
          <span className="text-sm font-medium text-foreground">
            {selectedCanvasTarget?.kind === "main-step" ? `Step ${selectedCanvasTarget.index + 1}` : null}
            {selectedCanvasTarget?.kind === "branch-step" ? `${selectedCanvasTarget.branch === "yes" ? "YES" : "NO"} ${selectedCanvasTarget.index + 1}` : null}
            {selectedCanvasTarget?.kind === "condition" ? "条件节点" : null}
            {selectedCanvasTarget?.kind === "start" ? "Start" : null}
            {selectedCanvasTarget?.kind === "end" ? "End" : null}
            {!selectedCanvasTarget ? "节点编辑" : null}
          </span>
          <Button variant="ghost" size="icon" className="h-7 w-7" onClick={onClose}>
            <X className="h-4 w-4" />
          </Button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-4">
          {selectedCanvasTarget?.kind === "main-step" ? (
            <WorkflowStepCard
              label={`Step ${selectedCanvasTarget.index + 1}`}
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
                { key: "to-yes", label: "送到 YES", onClick: () => onRequestMoveMainStepToBranch("yes", selectedCanvasTarget.index), disabled: steps.length <= 1 },
                { key: "to-no", label: "送到 NO", onClick: () => onRequestMoveMainStepToBranch("no", selectedCanvasTarget.index), disabled: steps.length <= 1 },
              ] : undefined}
              onUpdate={(patch) => onUpdateStep(selectedCanvasTarget.index, patch)}
              onInsertAfter={() => onInsertStepAfter(selectedCanvasTarget.index)}
              onDuplicate={() => onDuplicateStep(selectedCanvasTarget.index)}
              onReset={() => onRequestResetStep(selectedCanvasTarget.index)}
              onMove={(direction) => onRequestMoveStep(selectedCanvasTarget.index, direction)}
              onRemove={() => onRequestRemoveStep(selectedCanvasTarget.index)}
            />
          ) : null}

          {selectedCanvasTarget?.kind === "branch-step" ? (
            <WorkflowStepCard
              label={`${selectedCanvasTarget.branch === "yes" ? "YES" : "NO"} ${selectedCanvasTarget.index + 1}`}
              step={selectedCanvasTarget.step}
              index={selectedCanvasTarget.index}
              total={(selectedCanvasTarget.branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps)?.length ?? 0}
              skillOptions={skillOptions}
              availableSkills={availableSkills}
              templateReferenceOptions={(selectedCanvasTarget.branch === "yes" ? yesStepTemplateReferenceOptions : noStepTemplateReferenceOptions)[selectedCanvasTarget.index] ?? []}
              errors={(selectedCanvasTarget.branch === "yes" ? yesStepFeedback : noStepFeedback)[selectedCanvasTarget.index]?.errors ?? []}
              warnings={(selectedCanvasTarget.branch === "yes" ? yesStepFeedback : noStepFeedback)[selectedCanvasTarget.index]?.warnings ?? []}
              advancedReferenceCount={(selectedCanvasTarget.branch === "yes" ? yesStepAdvancedReferenceCounts : noStepAdvancedReferenceCounts)[selectedCanvasTarget.index] ?? 0}
              directReferenceConsumers={directNodeConsumersByNodeId[selectedCanvasTarget.step.nodeId] ?? []}
              outputKeyConsumers={getOutputKeyConsumers(selectedCanvasTarget.step, outputKeyConsumersByOutputKey)}
              detailLevel="quick"
              onOpenFullDetail={() => onOpenFullDetail(selectedCanvasTarget.step.nodeId)}
              overflowActions={[
                { key: "to-main", label: "送回主流程", onClick: () => onRequestMoveBranchStepToMain(selectedCanvasTarget.branch, selectedCanvasTarget.index) },
                { key: "to-other", label: `送到${selectedCanvasTarget.branch === "yes" ? "NO" : "YES"}`, onClick: () => onRequestMoveBranchStepToOtherBranch(selectedCanvasTarget.branch, selectedCanvasTarget.index) },
              ]}
              onUpdate={(patch) => onUpdateBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index, patch)}
              onInsertAfter={() => onInsertBranchStepAfter(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
              onDuplicate={() => onDuplicateBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
              onReset={() => onRequestResetBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
              onMove={(direction) => onRequestMoveBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index, direction)}
              onRemove={() => onRequestRemoveBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
            />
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
              onFocusCatalogForTarget={onFocusCatalogForTarget}
              onSwapConditionBranches={onSwapConditionBranches}
              onCopyBranchToOther={onCopyBranchToOther}
              onRequestClearBranch={onRequestClearBranch}
              onRequestRemoveCondition={onRequestRemoveCondition}
            />
          ) : null}

          {selectedCanvasTarget?.kind === "start" ? (
            <div className="rounded-xl border border-border-faint bg-secondary px-4 py-4 text-sm text-muted-foreground">
              <p className="font-medium text-foreground">Start 节点</p>
              <p className="mt-2">代表 workflow 的原始输入。主流程从这里开始。</p>
            </div>
          ) : null}

          {selectedCanvasTarget?.kind === "end" ? (
            <div className="rounded-xl border border-border-faint bg-secondary px-4 py-4 text-sm text-muted-foreground">
              <p className="font-medium text-foreground">End 节点</p>
              <p className="mt-2">当前流程的出口。</p>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
