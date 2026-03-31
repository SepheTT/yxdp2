"use client";

import { ArrowLeftRight, Boxes, Copy, Eraser, GitBranch, Plus, X } from "lucide-react";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { WorkflowAvailableSkill } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";
import { WorkflowStepCard } from "./WorkflowStepCard";
import type { WorkflowReferenceConsumer } from "./workflow-reference-analysis";
import type { WorkflowStepFeedback, WorkflowTemplateReferenceOption } from "./workflow-editor-types";

type WorkflowStepDetailsPanelProps = {
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
  conditionIssues: string[];
  conditionGateMessage: string | null;
  canAddCondition: boolean;
  selectedCanvasNodeId: string | null;
  quickStartSkills: WorkflowAvailableSkill[];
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
  yesBranchErrorCount: number;
  yesBranchWarningCount: number;
  noBranchErrorCount: number;
  noBranchWarningCount: number;
  directNodeConsumersByNodeId: Record<string, WorkflowReferenceConsumer[]>;
  outputKeyConsumersByOutputKey: Record<string, WorkflowReferenceConsumer[]>;
  onSelectCanvasNode: (nodeId: string | null) => void;
  onAddStep: (seed?: Partial<WorkflowStepDraft>) => void;
  onAddCondition: () => void;
  onUpdateStep: (index: number, patch: Partial<WorkflowStepDraft>) => void;
  onInsertStepAfter: (index: number, seed?: Partial<WorkflowStepDraft>) => void;
  onDuplicateStep: (index: number) => void;
  onRequestResetStep: (index: number) => void;
  onRequestMoveStep: (index: number, direction: -1 | 1) => void;
  onRequestRemoveStep: (index: number) => void;
  onRequestMoveMainStepToBranch: (branch: "yes" | "no", stepIndex: number) => void;
  onUpdateCondition: (patch: Partial<WorkflowConditionDraft>) => void;
  onSwapConditionBranches: () => void;
  onRequestRemoveCondition: () => void;
  onCopyBranchToOther: (branch: "yes" | "no") => void;
  onRequestClearBranch: (branch: "yes" | "no") => void;
  onAddBranchStep: (branch: "yes" | "no", seed?: Partial<WorkflowStepDraft>) => void;
  onUpdateBranchStep: (branch: "yes" | "no", index: number, patch: Partial<WorkflowStepDraft>) => void;
  onInsertBranchStepAfter: (branch: "yes" | "no", index: number, seed?: Partial<WorkflowStepDraft>) => void;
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

export function WorkflowStepDetailsPanel({
  steps,
  conditionDraft,
  conditionIssues,
  conditionGateMessage,
  canAddCondition,
  selectedCanvasNodeId,
  quickStartSkills,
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
  yesBranchErrorCount,
  yesBranchWarningCount,
  noBranchErrorCount,
  noBranchWarningCount,
  directNodeConsumersByNodeId,
  outputKeyConsumersByOutputKey,
  onSelectCanvasNode,
  onAddStep,
  onAddCondition,
  onUpdateStep,
  onInsertStepAfter,
  onDuplicateStep,
  onRequestResetStep,
  onRequestMoveStep,
  onRequestRemoveStep,
  onRequestMoveMainStepToBranch,
  onUpdateCondition,
  onSwapConditionBranches,
  onRequestRemoveCondition,
  onCopyBranchToOther,
  onRequestClearBranch,
  onAddBranchStep,
  onUpdateBranchStep,
  onInsertBranchStepAfter,
  onDuplicateBranchStep,
  onRequestResetBranchStep,
  onRequestMoveBranchStep,
  onRequestRemoveBranchStep,
  onRequestMoveBranchStepToMain,
  onRequestMoveBranchStepToOtherBranch,
}: WorkflowStepDetailsPanelProps) {
  return (
    <PageSectionCard
      title="完整编排"
      description="这里保留完整表单、模板编辑和分支结构维护；右侧 quick edit 只承载常用字段。"
      action={(
        <div className="flex flex-col items-end gap-2">
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="outline" size="sm" onClick={() => onAddStep()}>
              <Plus className="h-3.5 w-3.5" />
              添加主流程步骤
            </Button>
            {!conditionDraft ? (
              <Button
                variant="outline"
                size="sm"
                onClick={onAddCondition}
                disabled={!canAddCondition}
              >
                <GitBranch className="h-3.5 w-3.5" />
                添加条件分支
              </Button>
            ) : null}
          </div>
          {conditionGateMessage ? (
            <p className="max-w-[280px] text-right text-xs leading-5 text-muted-foreground">
              {conditionGateMessage}
            </p>
          ) : null}
        </div>
      )}
    >
      <div className="space-y-4 px-6 py-5">
        {steps.length === 0 && !conditionDraft ? (
          <div className="rounded-2xl border border-dashed border-border/80 bg-muted/10 px-5 py-10 text-center">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl border border-border/70 bg-background/80">
              <Boxes className="h-6 w-6 text-muted-foreground" />
            </div>
            <h3 className="mt-4 text-base font-semibold text-foreground">还没有步骤</h3>
            <p className="mt-2 text-sm text-muted-foreground">
              先从右侧目录选一个可编排的子 Skill，或者手动添加主流程步骤与条件分支。
            </p>
            <p className="mt-2 text-xs leading-5 text-muted-foreground">
              条件分支会基于上一主流程节点的输出或执行结果做判断，所以 beta 版需要先有一个主流程步骤，再把 condition 接在末尾。
            </p>
            <div className="mt-5 flex flex-wrap justify-center gap-2">
              <Button variant="outline" size="sm" onClick={() => onAddStep()}>
                <Plus className="h-3.5 w-3.5" />
                添加空白主流程步骤
              </Button>
              {quickStartSkills.length > 0
                ? quickStartSkills.map((item) => (
                  <Button
                    key={item.skill_id}
                    variant="ghost"
                    size="sm"
                    onClick={() => onAddStep({ skillId: item.skill_id, skillName: item.skill_name })}
                  >
                    从 {item.skill_name} 开始
                  </Button>
                ))
                : null}
            </div>
            {quickStartSkills.length > 0 ? (
              <p className="mt-3 text-xs leading-5 text-muted-foreground">
                这些起步按钮会直接把当前目录里的子 Skill 放进主流程第一步，后面你仍然可以继续插入、复制或改成条件分支。
              </p>
            ) : null}
          </div>
        ) : null}

        {steps.map((step, index) => (
          <div
            key={step.nodeId}
            data-workflow-node-id={step.nodeId}
            className={cn(
              "scroll-mt-24 rounded-[28px] transition-all",
              selectedCanvasNodeId === step.nodeId ? "ring-2 ring-info/35 ring-offset-2 ring-offset-background" : "",
            )}
            onClick={() => onSelectCanvasNode(step.nodeId)}
          >
            <WorkflowStepCard
              label={`Step ${index + 1}`}
              step={step}
              index={index}
              total={steps.length}
              skillOptions={skillOptions}
              availableSkills={availableSkills}
              templateReferenceOptions={mainStepTemplateReferenceOptions[index] ?? []}
              errors={mainStepFeedback[index]?.errors ?? []}
              warnings={mainStepFeedback[index]?.warnings ?? []}
              advancedReferenceCount={mainStepAdvancedReferenceCounts[index] ?? 0}
              directReferenceConsumers={directNodeConsumersByNodeId[step.nodeId] ?? []}
              outputKeyConsumers={getOutputKeyConsumers(step, outputKeyConsumersByOutputKey)}
              headerActions={conditionDraft ? (
                <>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onRequestMoveMainStepToBranch("yes", index)}
                    disabled={steps.length <= 1}
                  >
                    送到 YES
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onRequestMoveMainStepToBranch("no", index)}
                    disabled={steps.length <= 1}
                  >
                    送到 NO
                  </Button>
                </>
              ) : null}
              onUpdate={(patch) => onUpdateStep(index, patch)}
              onInsertAfter={() => onInsertStepAfter(index)}
              onDuplicate={() => onDuplicateStep(index)}
              onReset={() => onRequestResetStep(index)}
              onMove={(direction) => onRequestMoveStep(index, direction)}
              onRemove={() => onRequestRemoveStep(index)}
            />
          </div>
        ))}

        {conditionDraft ? (
          <div
            data-workflow-node-id={conditionDraft.nodeId}
            className={cn(
              "scroll-mt-24 rounded-[28px] transition-all",
              selectedCanvasNodeId === conditionDraft.nodeId ? "ring-2 ring-info/35 ring-offset-2 ring-offset-background" : "",
            )}
            onClick={() => onSelectCanvasNode(conditionDraft.nodeId)}
          >
            <Card className="border-info/30 shadow-sm">
              <CardHeader className="pb-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="info">条件分支</Badge>
                  <Badge variant="outline">yes / no</Badge>
                  {conditionIssues.length > 0 ? <Badge variant="danger">待补齐 {conditionIssues.length}</Badge> : null}
                  <div className="ml-auto flex items-center gap-2">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={onSwapConditionBranches}
                    >
                      <ArrowLeftRight className="h-3.5 w-3.5" />
                      交换 YES / NO
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-8 w-8 text-danger-fg hover:text-danger-fg"
                      onClick={onRequestRemoveCondition}
                    >
                      <X className="h-4 w-4" />
                    </Button>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid gap-4 lg:grid-cols-[0.9fr_1.1fr]">
                  <div className="space-y-2">
                    <label className="text-xs font-medium text-muted-foreground">判断方式</label>
                    <Select
                      value={conditionDraft.conditionType}
                      onValueChange={(value) => onUpdateCondition({ conditionType: value as WorkflowConditionDraft["conditionType"] })}
                    >
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="is_success">上一节点是否成功</SelectItem>
                        <SelectItem value="contains">输出包含指定文本</SelectItem>
                        <SelectItem value="not_contains">输出不包含指定文本</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  {conditionDraft.conditionType !== "is_success" ? (
                    <div className="space-y-2">
                      <label className="text-xs font-medium text-muted-foreground">匹配文本</label>
                      <Input
                        value={conditionDraft.conditionValue}
                        onChange={(event) => onUpdateCondition({ conditionValue: event.target.value })}
                        placeholder="例如：需要人工复核"
                      />
                    </div>
                  ) : (
                    <div className="rounded-2xl border border-border/70 bg-muted/20 px-3 py-3 text-sm text-muted-foreground">
                      会根据上一主流程节点的执行结果，在成功时进入 yes 分支，失败时进入 no 分支。
                    </div>
                  )}
                </div>

                {conditionIssues.length > 0 ? (
                  <div className="rounded-2xl border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
                    {conditionIssues.map((message) => (
                      <p key={message}>{message}</p>
                    ))}
                  </div>
                ) : null}

                <div className="grid gap-4 xl:grid-cols-2">
                  {([
                    ["yes", "YES 分支", conditionDraft.yesSteps],
                    ["no", "NO 分支", conditionDraft.noSteps],
                  ] as const).map(([branchKey, branchLabel, branchSteps]) => (
                    <div key={branchKey} className="space-y-3 rounded-2xl border border-border/70 bg-muted/10 px-4 py-4">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <Badge variant={branchKey === "yes" ? "success" : "secondary"}>{branchLabel}</Badge>
                          <span className="text-xs text-muted-foreground">
                            {branchSteps.length > 0 ? `${branchSteps.length} 步` : "可直接结束"}
                          </span>
                        </div>
                        <div className="flex items-center gap-2">
                          {(branchKey === "yes" ? yesBranchErrorCount : noBranchErrorCount) > 0 ? (
                            <Badge variant="danger">
                              待补齐 {branchKey === "yes" ? yesBranchErrorCount : noBranchErrorCount}
                            </Badge>
                          ) : null}
                          {(branchKey === "yes" ? yesBranchWarningCount : noBranchWarningCount) > 0 ? (
                            <Badge variant="warning">
                              提醒 {branchKey === "yes" ? yesBranchWarningCount : noBranchWarningCount}
                            </Badge>
                          ) : null}
                          {branchSteps.length > 0 ? (
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => onCopyBranchToOther(branchKey)}
                            >
                              <Copy className="h-3.5 w-3.5" />
                              追加到{branchKey === "yes" ? "NO" : "YES"}
                            </Button>
                          ) : null}
                          {branchSteps.length > 0 ? (
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => onRequestClearBranch(branchKey)}
                            >
                              <Eraser className="h-3.5 w-3.5" />
                              清空分支
                            </Button>
                          ) : null}
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => onAddBranchStep(branchKey)}
                          >
                            <Plus className="h-3.5 w-3.5" />
                            添加步骤
                          </Button>
                        </div>
                      </div>

                      {branchSteps.length === 0 ? (
                        <div className="rounded-2xl border border-dashed border-border/70 bg-background/70 px-4 py-6 text-center text-sm text-muted-foreground">
                          当前分支为空，命中后会直接流向 end。
                        </div>
                      ) : null}

                      {branchSteps.map((step, branchIndex) => (
                        <div
                          key={step.nodeId}
                          data-workflow-node-id={step.nodeId}
                          className={cn(
                            "scroll-mt-24 rounded-[28px] transition-all",
                            selectedCanvasNodeId === step.nodeId ? "ring-2 ring-info/35 ring-offset-2 ring-offset-background" : "",
                          )}
                          onClick={() => onSelectCanvasNode(step.nodeId)}
                        >
                          <WorkflowStepCard
                            label={`${branchLabel} ${branchIndex + 1}`}
                            step={step}
                            index={branchIndex}
                            total={branchSteps.length}
                            skillOptions={skillOptions}
                            availableSkills={availableSkills}
                            templateReferenceOptions={(branchKey === "yes" ? yesStepTemplateReferenceOptions : noStepTemplateReferenceOptions)[branchIndex] ?? []}
                            errors={(branchKey === "yes" ? yesStepFeedback : noStepFeedback)[branchIndex]?.errors ?? []}
                            warnings={(branchKey === "yes" ? yesStepFeedback : noStepFeedback)[branchIndex]?.warnings ?? []}
                            advancedReferenceCount={(branchKey === "yes" ? yesStepAdvancedReferenceCounts : noStepAdvancedReferenceCounts)[branchIndex] ?? 0}
                            directReferenceConsumers={directNodeConsumersByNodeId[step.nodeId] ?? []}
                            outputKeyConsumers={getOutputKeyConsumers(step, outputKeyConsumersByOutputKey)}
                            headerActions={(
                              <>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => onRequestMoveBranchStepToMain(branchKey, branchIndex)}
                                >
                                  送回主流程
                                </Button>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => onRequestMoveBranchStepToOtherBranch(branchKey, branchIndex)}
                                >
                                  送到{branchKey === "yes" ? "NO" : "YES"}
                                </Button>
                              </>
                            )}
                            onUpdate={(patch) => onUpdateBranchStep(branchKey, branchIndex, patch)}
                            onInsertAfter={() => onInsertBranchStepAfter(branchKey, branchIndex)}
                            onDuplicate={() => onDuplicateBranchStep(branchKey, branchIndex)}
                            onReset={() => onRequestResetBranchStep(branchKey, branchIndex)}
                            onMove={(direction) => onRequestMoveBranchStep(branchKey, branchIndex, direction)}
                            onRemove={() => onRequestRemoveBranchStep(branchKey, branchIndex)}
                          />
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>
          </div>
        ) : null}
      </div>
    </PageSectionCard>
  );
}

export default WorkflowStepDetailsPanel;
