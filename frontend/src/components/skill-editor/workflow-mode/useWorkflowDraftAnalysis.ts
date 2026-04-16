"use client";

import { useMemo } from "react";
import type { WorkflowAvailableSkill } from "@/lib/api";
import {
  extractWorkflowTemplateReferences,
  isValidWorkflowOutputKey,
  type WorkflowConditionDraft,
  type WorkflowStepDraft,
} from "./workflow-definition";
import {
  analyzeWorkflowReferenceUsage,
  type WorkflowReferenceAnalysis,
} from "./workflow-reference-analysis";
import type {
  WorkflowStepFeedback,
  WorkflowTemplateReferenceOption,
} from "./workflow-editor-types";

type WorkflowTemplateContext = {
  allowedNodeIds: Set<string>;
  allowedOutputKeys: Set<string>;
  referenceOptions: WorkflowTemplateReferenceOption[];
};

type WorkflowStepScopeTarget =
  | { kind: "main"; index: number }
  | { kind: "branch"; branch: "yes" | "no"; index: number };

type UseWorkflowDraftAnalysisOptions = {
  allDraftSteps: WorkflowStepDraft[];
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
  availableSkills: WorkflowAvailableSkill[];
  skillName: string;
  totalSkillSteps: number;
  unsupportedReason: string | null;
  rawWorkflowMode: boolean;
  rawWorkflowValidationError: string | null;
  isMetaOnlySave: boolean;
};

type UseWorkflowDraftAnalysisResult = {
  skillOptions: WorkflowAvailableSkill[];
  quickStartSkills: WorkflowAvailableSkill[];
  referenceAnalysis: WorkflowReferenceAnalysis;
  mainStepTemplateReferenceOptions: WorkflowTemplateReferenceOption[][];
  yesStepTemplateReferenceOptions: WorkflowTemplateReferenceOption[][];
  noStepTemplateReferenceOptions: WorkflowTemplateReferenceOption[][];
  mainStepFeedback: WorkflowStepFeedback[];
  yesStepFeedback: WorkflowStepFeedback[];
  noStepFeedback: WorkflowStepFeedback[];
  mainStepAdvancedReferenceCounts: number[];
  yesStepAdvancedReferenceCounts: number[];
  noStepAdvancedReferenceCounts: number[];
  conditionIssues: string[];
  canAddCondition: boolean;
  conditionGateMessage: string | null;
  draftValidationIssues: string[];
  draftWarnings: string[];
  currentValidationError: string | null;
  yesBranchErrorCount: number;
  yesBranchWarningCount: number;
  noBranchErrorCount: number;
  noBranchWarningCount: number;
};

function buildStepOptions(
  steps: WorkflowStepDraft[],
  catalog: WorkflowAvailableSkill[],
): WorkflowAvailableSkill[] {
  const merged = [...catalog];
  const seen = new Set(catalog.map((item) => item.skill_id));

  for (const step of steps) {
    if (!step.skillId || seen.has(step.skillId)) {
      continue;
    }
    merged.push({
      skill_id: step.skillId,
      skill_name: step.skillName || step.skillId,
      skill_code: step.skillId,
      visibility_scope: "user",
      runtime_mode: null,
      latest_published_version_id: "",
      latest_version_label: "当前目录中不可用",
      clinical_intent: "该子技能当前不在可选目录中，可能已卸载、下架或权限发生变化。",
    });
    seen.add(step.skillId);
  }

  return merged;
}

function buildWorkflowTemplateContext(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
  target: WorkflowStepScopeTarget,
): WorkflowTemplateContext {
  const allowedNodeIds = new Set<string>(["start_1"]);
  const allowedOutputKeys = new Set<string>();
  const seenTokens = new Set<string>();
  const referenceOptions: WorkflowTemplateReferenceOption[] = [];

  const pushOption = (token: string, label: string, description: string) => {
    if (seenTokens.has(token)) {
      return;
    }
    seenTokens.add(token);
    referenceOptions.push({ token, label, description });
  };

  const registerNode = (nodeId: string, label: string, outputKey?: string) => {
    allowedNodeIds.add(nodeId);

    if (nodeId === "start_1") {
      pushOption("{{steps.start_1.output}}", "原始输入", "引用 workflow 的原始输入文本。");
      pushOption("{{steps.start_1.json.field}}", "原始输入字段", "如果原始输入是 JSON，可继续填写字段路径。");
      return;
    }

    pushOption(`{{steps.${nodeId}.output}}`, `${label} 输出`, "引用这个上游节点的完整输出。");
    pushOption(`{{steps.${nodeId}.json.field}}`, `${label} 字段`, "如果这个节点输出 JSON，可继续填写字段路径。");
    pushOption(`{{steps.${nodeId}.status}}`, `${label} 状态`, "引用 success / failed / running 等运行状态。");
    pushOption(`{{steps.${nodeId}.error}}`, `${label} 错误`, "引用这个节点的错误文本。");

    const normalizedOutputKey = outputKey?.trim() || "";
    if (normalizedOutputKey) {
      allowedOutputKeys.add(normalizedOutputKey);
      pushOption(`{{vars.${normalizedOutputKey}}}`, `变量 ${normalizedOutputKey}`, "引用这个节点命名后的完整输出。");
      pushOption(`{{vars.${normalizedOutputKey}.json.field}}`, `变量 ${normalizedOutputKey} 字段`, "如果变量内容是 JSON，可继续填写字段路径。");
    }
  };

  pushOption("{{prev_output}}", "上一步输出", "直接引用当前节点前一个上游节点的完整输出。");
  registerNode("start_1", "原始输入");

  steps.slice(0, target.kind === "main" ? target.index : steps.length).forEach((step, index) => {
    registerNode(step.nodeId, `主流程 Step ${index + 1}`, step.outputKey);
  });

  if (target.kind === "branch" && condition) {
    registerNode(condition.nodeId, "条件节点");
    const branchSteps = target.branch === "yes" ? condition.yesSteps : condition.noSteps;
    branchSteps.slice(0, target.index).forEach((step, index) => {
      registerNode(step.nodeId, `${target.branch === "yes" ? "YES" : "NO"} ${index + 1}`, step.outputKey);
    });
  }

  return {
    allowedNodeIds,
    allowedOutputKeys,
    referenceOptions,
  };
}

function getStepFeedback(
  step: WorkflowStepDraft,
  availableSkillIds: Set<string>,
  templateContext: WorkflowTemplateContext,
  duplicateOutputKeys: Set<string>,
): WorkflowStepFeedback {
  const errors: string[] = [];
  const warnings: string[] = [];
  const hasSkillId = Boolean(step.skillId.trim());
  const normalizedOutputKey = step.outputKey.trim();

  if (!hasSkillId) {
    errors.push("还没有选择子 Skill。");
  }

  if (normalizedOutputKey && !isValidWorkflowOutputKey(normalizedOutputKey)) {
    errors.push("输出变量名必须以字母开头，且只能包含字母、数字、下划线。");
  }

  if (normalizedOutputKey && duplicateOutputKeys.has(normalizedOutputKey)) {
    errors.push(`输出变量名 ${normalizedOutputKey} 已被其他步骤占用。`);
  }

  if (step.inputMode === "template" && !step.inputTemplate.trim()) {
    errors.push("启用了模板输入，但模板内容为空。");
  }

  if (step.inputMode === "template" && step.inputTemplate.trim()) {
    for (const reference of extractWorkflowTemplateReferences(step.inputTemplate)) {
      if (reference.kind === "invalid") {
        errors.push(`模板变量 ${reference.token} 不受支持：${reference.reason}`);
        continue;
      }
      if ((reference.kind === "step" || reference.kind === "step_json") && !templateContext.allowedNodeIds.has(reference.nodeId)) {
        errors.push(`模板引用了当前节点之前不可用的上游节点：${reference.nodeId}`);
        continue;
      }
      if ((reference.kind === "var" || reference.kind === "var_json") && !templateContext.allowedOutputKeys.has(reference.outputKey)) {
        errors.push(`模板引用了当前节点之前不可用的变量：${reference.outputKey}`);
      }
    }
  }

  if (hasSkillId && !availableSkillIds.has(step.skillId)) {
    warnings.push("当前目录中不可用，保存前请确认这个子 Skill 仍然可访问。");
  }

  return { errors, warnings };
}

export function useWorkflowDraftAnalysis({
  allDraftSteps,
  steps,
  conditionDraft,
  availableSkills,
  skillName,
  totalSkillSteps,
  unsupportedReason,
  rawWorkflowMode,
  rawWorkflowValidationError,
  isMetaOnlySave,
}: UseWorkflowDraftAnalysisOptions): UseWorkflowDraftAnalysisResult {
  return useMemo(() => {
    const availableSkillIds = new Set(availableSkills.map((item) => item.skill_id));
    const skillOptions = buildStepOptions(allDraftSteps, availableSkills);
    const quickStartSkills = availableSkills.slice(0, 4);

    const outputKeyUsageCounts = allDraftSteps.reduce<Record<string, number>>((acc, step) => {
      const outputKey = step.outputKey.trim();
      if (!outputKey) {
        return acc;
      }
      acc[outputKey] = (acc[outputKey] ?? 0) + 1;
      return acc;
    }, {});
    const duplicateOutputKeys = new Set(
      Object.entries(outputKeyUsageCounts)
        .filter(([, count]) => count > 1)
        .map(([outputKey]) => outputKey),
    );

    const referenceAnalysis = analyzeWorkflowReferenceUsage(steps, conditionDraft);

    const mainStepTemplateContexts = steps.map((_, index) => (
      buildWorkflowTemplateContext(steps, conditionDraft, { kind: "main", index })
    ));
    const yesStepTemplateContexts = conditionDraft?.yesSteps.map((_, index) => (
      buildWorkflowTemplateContext(steps, conditionDraft, { kind: "branch", branch: "yes", index })
    )) ?? [];
    const noStepTemplateContexts = conditionDraft?.noSteps.map((_, index) => (
      buildWorkflowTemplateContext(steps, conditionDraft, { kind: "branch", branch: "no", index })
    )) ?? [];

    const mainStepFeedback = steps.map((step, index) => getStepFeedback(
      step,
      availableSkillIds,
      mainStepTemplateContexts[index] ?? buildWorkflowTemplateContext(steps, conditionDraft, { kind: "main", index }),
      duplicateOutputKeys,
    ));
    const yesStepFeedback = conditionDraft?.yesSteps.map((step, index) => getStepFeedback(
      step,
      availableSkillIds,
      yesStepTemplateContexts[index] ?? buildWorkflowTemplateContext(steps, conditionDraft, { kind: "branch", branch: "yes", index }),
      duplicateOutputKeys,
    )) ?? [];
    const noStepFeedback = conditionDraft?.noSteps.map((step, index) => getStepFeedback(
      step,
      availableSkillIds,
      noStepTemplateContexts[index] ?? buildWorkflowTemplateContext(steps, conditionDraft, { kind: "branch", branch: "no", index }),
      duplicateOutputKeys,
    )) ?? [];

    const mainStepAdvancedReferenceCounts = steps.map((step) => referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0);
    const yesStepAdvancedReferenceCounts = conditionDraft?.yesSteps.map((step) => referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0) ?? [];
    const noStepAdvancedReferenceCounts = conditionDraft?.noSteps.map((step) => referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0) ?? [];

    const conditionIssues: string[] = [];
    if (conditionDraft) {
      if (steps.length === 0) {
        conditionIssues.push("条件分支前至少需要一个主流程步骤。");
      }
      if ((conditionDraft.conditionType === "contains" || conditionDraft.conditionType === "not_contains") && !conditionDraft.conditionValue.trim()) {
        conditionIssues.push("条件分支使用文本匹配时，必须填写匹配内容。");
      }
    }

    const canAddCondition = steps.length > 0;
    const conditionGateMessage = !conditionDraft && !canAddCondition
      ? "Beta 版的条件节点会读取上一主流程节点的输出或状态，因此请先添加至少一个主流程步骤。"
      : null;

    const draftValidationIssues: string[] = [];
    const draftWarnings: string[] = [];
    if (!isMetaOnlySave) {
      if (!skillName.trim()) {
        draftValidationIssues.push("请输入 workflow 名称。");
      }
      if (!rawWorkflowMode && totalSkillSteps === 0) {
        draftValidationIssues.push("至少添加一个子 Skill 步骤。");
      }
      if (rawWorkflowMode) {
        if (rawWorkflowValidationError) {
          draftValidationIssues.push(rawWorkflowValidationError);
        } else if (unsupportedReason) {
          draftWarnings.push(`当前 workflow 处于 Raw DSL 模式：${unsupportedReason}`);
        }
      } else {
        mainStepFeedback.forEach((feedback, index) => {
          feedback.errors.forEach((message) => draftValidationIssues.push(`主流程 Step ${index + 1}：${message}`));
          feedback.warnings.forEach((message) => draftWarnings.push(`主流程 Step ${index + 1}：${message}`));
        });
        conditionIssues.forEach((message) => draftValidationIssues.push(`条件分支：${message}`));
        yesStepFeedback.forEach((feedback, index) => {
          feedback.errors.forEach((message) => draftValidationIssues.push(`YES 分支第 ${index + 1} 步：${message}`));
          feedback.warnings.forEach((message) => draftWarnings.push(`YES 分支第 ${index + 1} 步：${message}`));
        });
        noStepFeedback.forEach((feedback, index) => {
          feedback.errors.forEach((message) => draftValidationIssues.push(`NO 分支第 ${index + 1} 步：${message}`));
          feedback.warnings.forEach((message) => draftWarnings.push(`NO 分支第 ${index + 1} 步：${message}`));
        });
        if (unsupportedReason) {
          draftValidationIssues.push(unsupportedReason);
        }
      }
    }

    const currentValidationError = draftValidationIssues[0] ?? null;
    const yesBranchErrorCount = yesStepFeedback.reduce((count, feedback) => count + feedback.errors.length, 0);
    const yesBranchWarningCount = yesStepFeedback.reduce((count, feedback) => count + feedback.warnings.length, 0);
    const noBranchErrorCount = noStepFeedback.reduce((count, feedback) => count + feedback.errors.length, 0);
    const noBranchWarningCount = noStepFeedback.reduce((count, feedback) => count + feedback.warnings.length, 0);

    return {
      skillOptions,
      quickStartSkills,
      referenceAnalysis,
      mainStepTemplateReferenceOptions: mainStepTemplateContexts.map((context) => context.referenceOptions),
      yesStepTemplateReferenceOptions: yesStepTemplateContexts.map((context) => context.referenceOptions),
      noStepTemplateReferenceOptions: noStepTemplateContexts.map((context) => context.referenceOptions),
      mainStepFeedback,
      yesStepFeedback,
      noStepFeedback,
      mainStepAdvancedReferenceCounts,
      yesStepAdvancedReferenceCounts,
      noStepAdvancedReferenceCounts,
      conditionIssues,
      canAddCondition,
      conditionGateMessage,
      draftValidationIssues,
      draftWarnings,
      currentValidationError,
      yesBranchErrorCount,
      yesBranchWarningCount,
      noBranchErrorCount,
      noBranchWarningCount,
    };
  }, [
    allDraftSteps,
    availableSkills,
    conditionDraft,
    isMetaOnlySave,
    rawWorkflowMode,
    rawWorkflowValidationError,
    skillName,
    steps,
    totalSkillSteps,
    unsupportedReason,
  ]);
}
