"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent as ReactDragEvent, type ReactNode } from "react";
import { toast } from "sonner";
import {
  ArrowDown,
  ArrowLeft,
  ArrowLeftRight,
  ArrowUp,
  Boxes,
  Copy,
  Eraser,
  GitBranch,
  Loader2,
  Plus,
  Save,
  Search,
  Upload,
  X,
} from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import {
  createSkill,
  createSkillVersion,
  getGeneralTask,
  getSkillDetail,
  listGeneralTaskAudits,
  listAvailableSkillsForWorkflow,
  listSkillVersions,
  publishSkillVersion,
  setSkillVisibility,
  updateSkillMeta,
  type GeneralTaskAuditItem,
  type GeneralTaskDetail,
  type SkillItem,
  type SkillVersion,
  type WorkflowAvailableSkill,
  type WorkflowTraceStep,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Textarea } from "@/components/ui/textarea";
import {
  buildLinearWorkflowDefinition,
  canonicalizeLinearWorkflowDefinition,
  countWorkflowSkillSteps,
  createWorkflowCondition,
  createWorkflowStep,
  extractWorkflowTemplateReferences,
  flattenWorkflowSteps,
  isValidWorkflowOutputKey,
  parseLinearWorkflowDefinition,
  type WorkflowConditionDraft,
  type WorkflowCatalogScope,
  type WorkflowStepDraft,
} from "./workflow-definition";
import {
  analyzeWorkflowReferenceUsage,
  mergeStepReferenceConsumers,
  type WorkflowReferenceConsumer,
} from "./workflow-reference-analysis";
import { WorkflowCanvas } from "./WorkflowCanvas";
import { WorkflowStructurePreview } from "./WorkflowStructurePreview";
import { cn } from "@/lib/utils";
import { normalizeStudioReturnHref } from "@/lib/skill-studio-navigation";

type WorkflowEditorPageProps = {
  skillId?: string;
  initialCreateScope?: WorkflowCatalogScope;
  entrySource?: string | null;
  returnTo?: string | null;
};

type WorkflowInsertTarget = "main" | "yes" | "no";
type CatalogVisibilityFilter = "all" | "user" | "system";
type CatalogUsageFilter = "all" | "used" | "unused";

type PendingDestructiveAction =
  | {
    kind: "delete-main-step";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
  }
  | {
    kind: "delete-branch-step";
    branch: "yes" | "no";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
  }
  | {
    kind: "delete-condition";
    yesCount: number;
    noCount: number;
  }
  | {
    kind: "reset-main-step";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
  }
  | {
    kind: "reset-branch-step";
    branch: "yes" | "no";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
  }
  | {
    kind: "clear-branch";
    branch: "yes" | "no";
    stepCount: number;
  }
  | {
    kind: "move-main-step";
    stepIndex: number;
    direction: -1 | 1;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
    advancedReferenceCount?: number;
  }
  | {
    kind: "move-main-step-to-branch";
    branch: "yes" | "no";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
    advancedReferenceCount?: number;
  }
  | {
    kind: "move-branch-step";
    branch: "yes" | "no";
    stepIndex: number;
    direction: -1 | 1;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
    advancedReferenceCount?: number;
  }
  | {
    kind: "move-branch-step-to-main";
    branch: "yes" | "no";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
    advancedReferenceCount?: number;
  }
  | {
    kind: "move-branch-step-to-branch";
    fromBranch: "yes" | "no";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
    advancedReferenceCount?: number;
  }
  | {
    kind: "revert-draft";
    versionLabel: string;
  };

type StepFeedback = {
  errors: string[];
  warnings: string[];
};

type WorkflowTemplateReferenceOption = {
  token: string;
  label: string;
  description: string;
};

type WorkflowTemplateContext = {
  allowedNodeIds: Set<string>;
  allowedOutputKeys: Set<string>;
  referenceOptions: WorkflowTemplateReferenceOption[];
};

type WorkflowStepScopeTarget =
  | { kind: "main"; index: number }
  | { kind: "branch"; branch: "yes" | "no"; index: number };

type SelectedCanvasTarget =
  | { kind: "start" }
  | { kind: "end" }
  | { kind: "condition"; condition: WorkflowConditionDraft }
  | { kind: "main-step"; index: number; step: WorkflowStepDraft }
  | { kind: "branch-step"; branch: "yes" | "no"; index: number; step: WorkflowStepDraft };

type InspectableCanvasNode = {
  id: string;
  label: string;
  issueCount: number;
  warningCount: number;
};

type NodeJumpTarget = {
  id: string;
  label: string;
};

type DraggedCatalogSkill = {
  skillId: string;
  skillName: string;
};

function slugifySkillCode(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^\w\s-]/g, "")
    .replace(/[\s_]+/g, "-")
    .slice(0, 40) || "workflow";
}

function visibilityToCatalogScope(visibility: string | null | undefined): WorkflowCatalogScope {
  return visibility === "system" ? "system" : "user";
}

function describeVisibility(visibility: string | null | undefined): string {
  if (visibility === "system") return "系统";
  if (visibility === "shared") return "共享";
  return "个人";
}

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

function isStepConfigured(step: WorkflowStepDraft): boolean {
  return Boolean(step.skillId.trim())
    || Boolean(step.outputKey.trim())
    || step.inputMode === "template"
    || Boolean(step.inputTemplate.trim());
}

function isConditionConfigured(condition: WorkflowConditionDraft): boolean {
  return condition.conditionType !== "is_success"
    || Boolean(condition.conditionValue.trim())
    || condition.yesSteps.length > 0
    || condition.noSteps.length > 0;
}

function appendTemplateToken(template: string, token: string): string {
  if (template.includes(token)) {
    return template;
  }
  if (!template.trim()) {
    return token;
  }
  return template.endsWith("\n")
    ? `${template}${token}`
    : `${template}\n${token}`;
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
  availableSkills: WorkflowAvailableSkill[],
  templateContext: WorkflowTemplateContext,
  duplicateOutputKeys: Set<string>,
): StepFeedback {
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

  if (hasSkillId && !availableSkills.some((item) => item.skill_id === step.skillId)) {
    warnings.push("当前目录中不可用，保存前请确认这个子 Skill 仍然可访问。");
  }

  return { errors, warnings };
}

const DEFAULT_STEP_TEMPLATE = "请基于以下内容继续处理：\n{{prev_output}}";

function resetWorkflowStep(step: WorkflowStepDraft): WorkflowStepDraft {
  return {
    ...step,
    skillId: "",
    skillName: "",
    outputKey: "",
    inputMode: "prev_output",
    inputTemplate: "",
  };
}

function appendPrevOutputToken(template: string): string {
  return appendTemplateToken(template, "{{prev_output}}");
}

function getWorkflowRunStatusVariant(status?: string | null): "success" | "danger" | "info" | "secondary" {
  switch (status) {
    case "success":
      return "success";
    case "failed":
    case "error":
      return "danger";
    case "running":
    case "queued":
      return "info";
    default:
      return "secondary";
  }
}

function getWorkflowRunStatusLabel(status?: string | null): string {
  switch (status) {
    case "success":
      return "成功";
    case "failed":
    case "error":
      return "失败";
    case "running":
      return "执行中";
    case "queued":
      return "排队中";
    default:
      return status || "未知";
  }
}

function formatWorkflowRunDuration(durationMs?: number | null): string | null {
  if (durationMs == null) {
    return null;
  }
  if (durationMs < 1000) {
    return `${durationMs}ms`;
  }
  return `${(durationMs / 1000).toFixed(1)}s`;
}

function formatWorkflowRunTimestamp(value?: string | null): string {
  if (!value) {
    return "时间未知";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function clipWorkflowRuntimeText(value?: string | null, limit = 220): string {
  const text = (value || "").trim();
  if (!text) {
    return "";
  }
  if (text.length <= limit) {
    return text;
  }
  return `${text.slice(0, limit)}...`;
}

function getPreferredRuntimeNodeId(trace: WorkflowTraceStep[]): string | null {
  for (const step of trace) {
    if ((step.status === "running" || step.status === "queued") && step.node_id) {
      return step.node_id;
    }
  }
  for (let index = trace.length - 1; index >= 0; index -= 1) {
    const step = trace[index];
    if (step?.node_id) {
      return step.node_id;
    }
  }
  return null;
}

function getRuntimeBranchTaken(
  condition: WorkflowConditionDraft | null,
  trace: WorkflowTraceStep[],
): "yes" | "no" | null {
  if (!condition) {
    return null;
  }
  const executedNodeIds = new Set(trace.map((step) => step.node_id).filter(Boolean));
  if (condition.yesSteps.some((step) => executedNodeIds.has(step.nodeId))) {
    return "yes";
  }
  if (condition.noSteps.some((step) => executedNodeIds.has(step.nodeId))) {
    return "no";
  }
  return null;
}

function formatReferenceConsumerPreview(consumers: WorkflowReferenceConsumer[], max = 3): string {
  if (consumers.length === 0) {
    return "";
  }
  const labels = consumers.map((item) => item.consumerLabel);
  if (labels.length <= max) {
    return labels.join("、");
  }
  return `${labels.slice(0, max).join("、")} 等 ${labels.length} 处`;
}

function describeReferenceImpact(consumers: WorkflowReferenceConsumer[]): string | null {
  if (consumers.length === 0) {
    return null;
  }
  return `这会让后续 ${consumers.length} 个步骤里的模板引用失效：${formatReferenceConsumerPreview(consumers, 4)}`;
}

function describeSelfReferenceRisk(advancedReferenceCount?: number): string | null {
  if (!advancedReferenceCount) {
    return null;
  }
  return `当前步骤模板显式引用了 ${advancedReferenceCount} 个上游变量或字段，移动后请重新确认这些引用仍然可用。`;
}

type WorkflowStepCardProps = {
  label: string;
  step: WorkflowStepDraft;
  index: number;
  total: number;
  skillOptions: WorkflowAvailableSkill[];
  availableSkills: WorkflowAvailableSkill[];
  templateReferenceOptions: WorkflowTemplateReferenceOption[];
  errors: string[];
  warnings: string[];
  advancedReferenceCount?: number;
  directReferenceConsumers?: WorkflowReferenceConsumer[];
  outputKeyConsumers?: WorkflowReferenceConsumer[];
  headerActions?: ReactNode;
  onUpdate: (patch: Partial<WorkflowStepDraft>) => void;
  onInsertAfter: () => void;
  onDuplicate: () => void;
  onReset: () => void;
  onMove: (direction: -1 | 1) => void;
  onRemove: () => void;
};

function TemplateReferenceInsertMenu({
  options,
  onInsert,
}: {
  options: WorkflowTemplateReferenceOption[];
  onInsert: (token: string) => void;
}) {
  const [resetKey, setResetKey] = useState(0);

  if (options.length === 0) {
    return null;
  }

  return (
    <Select
      key={resetKey}
      onValueChange={(token) => {
        onInsert(token);
        setResetKey((current) => current + 1);
      }}
    >
      <SelectTrigger className="h-8 w-[240px]">
        <SelectValue placeholder="插入上游变量或字段" />
      </SelectTrigger>
      <SelectContent>
        {options.map((option) => (
          <SelectItem key={option.token} value={option.token}>
            <div className="flex flex-col">
              <span>{option.label}</span>
              <span className="text-xs text-muted-foreground">{option.description}</span>
            </div>
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function WorkflowStepCard({
  label,
  step,
  index,
  total,
  skillOptions,
  availableSkills,
  templateReferenceOptions,
  errors,
  warnings,
  advancedReferenceCount = 0,
  directReferenceConsumers = [],
  outputKeyConsumers = [],
  headerActions,
  onUpdate,
  onInsertAfter,
  onDuplicate,
  onReset,
  onMove,
  onRemove,
}: WorkflowStepCardProps) {
  const skillOption = skillOptions.find((item) => item.skill_id === step.skillId) ?? null;
  const missingFromCatalog = Boolean(step.skillId && !availableSkills.some((item) => item.skill_id === step.skillId));
  const hasErrors = errors.length > 0;
  const hasWarnings = warnings.length > 0;
  const directReferenceSummary = formatReferenceConsumerPreview(directReferenceConsumers);
  const outputKeyReferenceSummary = formatReferenceConsumerPreview(outputKeyConsumers);
  const cardClassName = hasErrors
    ? "border-danger-border bg-danger-bg/20 shadow-sm"
    : hasWarnings
      ? "border-warning-border bg-warning-bg/20 shadow-sm"
      : "border-border/70 shadow-sm";

  return (
    <Card className={cardClassName}>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline">{label}</Badge>
          {step.skillName ? <Badge variant="secondary">{step.skillName}</Badge> : null}
          {step.outputKey.trim() ? <Badge variant="outline">变量 {step.outputKey.trim()}</Badge> : null}
          {missingFromCatalog ? <Badge variant="warning">当前目录中不可用</Badge> : null}
          {hasErrors ? <Badge variant="danger">待补齐 {errors.length}</Badge> : null}
          {hasWarnings ? <Badge variant="warning">提醒 {warnings.length}</Badge> : null}
          <div className="ml-auto flex items-center gap-2">
            {headerActions}
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              onClick={onInsertAfter}
              title="在后面插入空步骤"
              aria-label="在后面插入空步骤"
            >
              <Plus className="h-4 w-4" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              onClick={onDuplicate}
              title="复制步骤"
              aria-label="复制步骤"
            >
              <Copy className="h-4 w-4" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              onClick={onReset}
              title="清空当前步骤配置"
              aria-label="清空当前步骤配置"
            >
              <Eraser className="h-4 w-4" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              onClick={() => onMove(-1)}
              disabled={index === 0}
              title="上移一步"
              aria-label="上移一步"
            >
              <ArrowUp className="h-4 w-4" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              onClick={() => onMove(1)}
              disabled={index === total - 1}
              title="下移一步"
              aria-label="下移一步"
            >
              <ArrowDown className="h-4 w-4" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8 text-danger-fg hover:text-danger-fg"
              onClick={onRemove}
              title="删除步骤"
              aria-label="删除步骤"
            >
              <X className="h-4 w-4" />
            </Button>
          </div>
        </div>
      </CardHeader>
      <CardContent className="grid gap-4 lg:grid-cols-[1.1fr_0.9fr]">
        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground">子 Skill</label>
          <Select
            value={step.skillId || undefined}
            onValueChange={(value) => {
              const selected = skillOptions.find((item) => item.skill_id === value);
              onUpdate({
                skillId: value,
                skillName: selected?.skill_name ?? value,
              });
            }}
          >
            <SelectTrigger>
              <SelectValue placeholder="选择一个可编排的 Skill" />
            </SelectTrigger>
            <SelectContent>
              {skillOptions.map((item) => (
                <SelectItem key={item.skill_id} value={item.skill_id}>
                  {item.skill_name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <p className="text-xs text-muted-foreground">
            {skillOption
              ? `${skillOption.skill_code} · latest ${skillOption.latest_version_label || "-"}`
              : "选择后会显示最新发布版本和用途说明。"}
          </p>
        </div>

        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground">输入模式</label>
          <Select
            value={step.inputMode}
            onValueChange={(value) => {
              const nextMode = value as WorkflowStepDraft["inputMode"];
              if (nextMode === "template") {
                onUpdate({
                  inputMode: nextMode,
                  inputTemplate: step.inputTemplate.trim()
                    ? step.inputTemplate
                    : DEFAULT_STEP_TEMPLATE,
                });
                return;
              }
              onUpdate({ inputMode: nextMode });
            }}
          >
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="prev_output">直接传递上一步全文输出</SelectItem>
              <SelectItem value="template">模板拼接输入</SelectItem>
            </SelectContent>
          </Select>
          <p className="text-xs text-muted-foreground">
            默认可直接传递上一步全文输出，也支持模板里引用上游节点输出、运行状态和 JSON 字段。
          </p>
          <div className="space-y-2 pt-1">
            <label className="text-xs font-medium text-muted-foreground">输出变量名（可选）</label>
            <Input
              value={step.outputKey}
              onChange={(event) => onUpdate({ outputKey: event.target.value })}
              placeholder="例如：summary_json"
            />
            <p className="text-xs text-muted-foreground">
              保存后可在后续步骤模板里使用 <code className="rounded bg-muted px-1.5 py-0.5 text-[11px]">{"{{vars.summary_json}}"}</code> 或
              <code className="ml-1 rounded bg-muted px-1.5 py-0.5 text-[11px]">{"{{vars.summary_json.json.field}}"}</code>
              引用这个节点输出。
            </p>
            {step.outputKey.trim() && outputKeyConsumers.length > 0 ? (
              <div className="rounded-2xl border border-info-border bg-info-bg/25 px-3 py-3 text-xs leading-5 text-info-fg">
                变量 <code className="rounded bg-background/70 px-1.5 py-0.5 text-[11px]">{step.outputKey.trim()}</code>
                已被后续 {outputKeyConsumers.length} 个步骤引用：{outputKeyReferenceSummary}
              </div>
            ) : null}
          </div>
        </div>

        {step.inputMode === "template" ? (
          <div className="space-y-2 lg:col-span-2">
            <label className="text-xs font-medium text-muted-foreground">输入模板</label>
            <Textarea
              rows={4}
              value={step.inputTemplate}
              onChange={(event) => onUpdate({ inputTemplate: event.target.value })}
              placeholder={"请基于以下内容继续分析：\n{{prev_output}}"}
            />
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => onUpdate({ inputTemplate: appendPrevOutputToken(step.inputTemplate) })}
              >
                <Plus className="h-3.5 w-3.5" />
                插入 {"{{prev_output}}"}
              </Button>
              <TemplateReferenceInsertMenu
                options={templateReferenceOptions}
                onInsert={(token) => onUpdate({ inputTemplate: appendTemplateToken(step.inputTemplate, token) })}
              />
              {!step.inputTemplate.trim() ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => onUpdate({ inputTemplate: DEFAULT_STEP_TEMPLATE })}
                >
                  <Copy className="h-3.5 w-3.5" />
                  使用推荐模板
                </Button>
              ) : null}
            </div>
            <p className="text-xs text-muted-foreground">
              使用 <code className="rounded bg-muted px-1.5 py-0.5 text-[11px]">{"{{prev_output}}"}</code> 引用上一节点输出。
              也支持 <code className="mx-1 rounded bg-muted px-1.5 py-0.5 text-[11px]">{"{{steps.skill_1.output}}"}</code>、
              <code className="mx-1 rounded bg-muted px-1.5 py-0.5 text-[11px]">{"{{steps.skill_1.status}}"}</code>、
              <code className="mx-1 rounded bg-muted px-1.5 py-0.5 text-[11px]">{"{{vars.summary_json.json.field}}"}</code> 这类上游变量与字段引用。
            </p>
            {advancedReferenceCount > 0 ? (
              <div className="rounded-2xl border border-info-border bg-info-bg/25 px-3 py-3 text-xs leading-5 text-info-fg">
                <p>当前模板显式引用了 {advancedReferenceCount} 个上游变量或字段。</p>
              </div>
            ) : null}
          </div>
        ) : null}

        {skillOption?.clinical_intent ? (
          <div className="rounded-2xl border border-border/70 bg-muted/20 px-3 py-3 text-sm text-muted-foreground lg:col-span-2">
            {skillOption.clinical_intent}
          </div>
        ) : null}

        {directReferenceConsumers.length > 0 ? (
          <div className="rounded-2xl border border-info-border bg-info-bg/25 px-3 py-3 text-xs leading-5 text-info-fg lg:col-span-2">
            后续 {directReferenceConsumers.length} 个步骤仍在依赖当前节点输出：{directReferenceSummary}
          </div>
        ) : null}

        {hasErrors ? (
          <div className="rounded-2xl border border-danger-border bg-danger-bg px-3 py-3 text-xs leading-5 text-danger-fg lg:col-span-2">
            {errors.map((message) => (
              <p key={message}>{message}</p>
            ))}
          </div>
        ) : null}

        {hasWarnings ? (
          <div className="rounded-2xl border border-warning-border bg-warning-bg px-3 py-3 text-xs leading-5 text-warning-fg lg:col-span-2">
            {warnings.map((message) => (
              <p key={message}>{message}</p>
            ))}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

export function WorkflowEditorPage({ skillId, initialCreateScope = "user", entrySource = null, returnTo = null }: WorkflowEditorPageProps) {
  const router = useRouter();
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const isEditMode = Boolean(skillId);
  const leaveIntentRef = useRef<"studio" | "history" | null>(null);
  const suppressNextPopStateRef = useRef(false);
  const allowHistoryLeaveRef = useRef(false);

  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [loading, setLoading] = useState(isEditMode);
  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [skillName, setSkillName] = useState("");
  const [workflowIntent, setWorkflowIntent] = useState("");
  const [createScope, setCreateScope] = useState<WorkflowCatalogScope>(initialCreateScope);
  const [steps, setSteps] = useState<WorkflowStepDraft[]>([]);
  const [conditionDraft, setConditionDraft] = useState<WorkflowConditionDraft | null>(null);
  const [selectedCanvasNodeId, setSelectedCanvasNodeId] = useState<string | null>(null);
  const [draggedCatalogSkill, setDraggedCatalogSkill] = useState<DraggedCatalogSkill | null>(null);
  const [unsupportedReason, setUnsupportedReason] = useState<string | null>(null);
  const [rawWorkflowPreview, setRawWorkflowPreview] = useState("{}");
  const [catalogQuery, setCatalogQuery] = useState("");
  const [catalogVisibilityFilter, setCatalogVisibilityFilter] = useState<CatalogVisibilityFilter>("all");
  const [catalogUsageFilter, setCatalogUsageFilter] = useState<CatalogUsageFilter>("all");
  const [availableSkills, setAvailableSkills] = useState<WorkflowAvailableSkill[]>([]);
  const [catalogInsertTarget, setCatalogInsertTarget] = useState<WorkflowInsertTarget>("main");
  const [versionSwitchConfirmOpen, setVersionSwitchConfirmOpen] = useState(false);
  const [pendingVersionId, setPendingVersionId] = useState<string | null>(null);
  const [leaveConfirmOpen, setLeaveConfirmOpen] = useState(false);
  const [destructiveConfirmOpen, setDestructiveConfirmOpen] = useState(false);
  const [pendingDestructiveAction, setPendingDestructiveAction] = useState<PendingDestructiveAction | null>(null);
  const [recentWorkflowRuns, setRecentWorkflowRuns] = useState<GeneralTaskAuditItem[]>([]);
  const [recentRunsLoading, setRecentRunsLoading] = useState(false);
  const [recentRunsError, setRecentRunsError] = useState<string | null>(null);
  const [selectedRunOverlayId, setSelectedRunOverlayId] = useState<string | null>(null);
  const [selectedRunOverlayDetail, setSelectedRunOverlayDetail] = useState<GeneralTaskDetail | null>(null);
  const [selectedRunOverlayLoading, setSelectedRunOverlayLoading] = useState(false);
  const [selectedRunOverlayError, setSelectedRunOverlayError] = useState<string | null>(null);

  const selectedVersion = versions.find((item) => item.skill_version_id === selectedVersionId) ?? null;
  const hasInitializedRunOverlayRef = useRef(false);
  const shouldAutoFocusRuntimeNodeRef = useRef(false);
  const catalogScope = isEditMode
    ? visibilityToCatalogScope(skill?.visibility_scope)
    : createScope;
  const allDraftSteps = flattenWorkflowSteps(steps, conditionDraft);
  const totalSkillSteps = countWorkflowSkillSteps(steps, conditionDraft);
  const skillOptions = buildStepOptions(allDraftSteps, availableSkills);
  const usedSkillCounts = allDraftSteps.reduce<Record<string, number>>((acc, step) => {
    const skillId = step.skillId.trim();
    if (!skillId) {
      return acc;
    }
    acc[skillId] = (acc[skillId] ?? 0) + 1;
    return acc;
  }, {});
  const catalogCounts = {
    all: availableSkills.length,
    user: availableSkills.filter((item) => item.visibility_scope !== "system").length,
    system: availableSkills.filter((item) => item.visibility_scope === "system").length,
  };
  const catalogUsageCounts = {
    all: availableSkills.length,
    used: availableSkills.filter((item) => Boolean(usedSkillCounts[item.skill_id])).length,
    unused: availableSkills.filter((item) => !usedSkillCounts[item.skill_id]).length,
  };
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
  const referenceAnalysis = useMemo(
    () => analyzeWorkflowReferenceUsage(steps, conditionDraft),
    [conditionDraft, steps],
  );
  const mainStepTemplateContexts = steps.map((_, index) => buildWorkflowTemplateContext(steps, conditionDraft, { kind: "main", index }));
  const yesStepTemplateContexts = conditionDraft?.yesSteps.map((_, index) => buildWorkflowTemplateContext(steps, conditionDraft, { kind: "branch", branch: "yes", index })) ?? [];
  const noStepTemplateContexts = conditionDraft?.noSteps.map((_, index) => buildWorkflowTemplateContext(steps, conditionDraft, { kind: "branch", branch: "no", index })) ?? [];
  const mainStepFeedback = steps.map((step, index) => getStepFeedback(
    step,
    availableSkills,
    mainStepTemplateContexts[index] ?? buildWorkflowTemplateContext(steps, conditionDraft, { kind: "main", index }),
    duplicateOutputKeys,
  ));
  const yesStepFeedback = conditionDraft?.yesSteps.map((step, index) => getStepFeedback(
    step,
    availableSkills,
    yesStepTemplateContexts[index] ?? buildWorkflowTemplateContext(steps, conditionDraft, { kind: "branch", branch: "yes", index }),
    duplicateOutputKeys,
  )) ?? [];
  const noStepFeedback = conditionDraft?.noSteps.map((step, index) => getStepFeedback(
    step,
    availableSkills,
    noStepTemplateContexts[index] ?? buildWorkflowTemplateContext(steps, conditionDraft, { kind: "branch", branch: "no", index }),
    duplicateOutputKeys,
  )) ?? [];
  const mainStepAdvancedReferenceCounts = steps.map((step) => referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0);
  const yesStepAdvancedReferenceCounts = conditionDraft?.yesSteps.map((step) => referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0) ?? [];
  const noStepAdvancedReferenceCounts = conditionDraft?.noSteps.map((step) => referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0) ?? [];
  const filteredCatalog = availableSkills.filter((item) => {
    const query = catalogQuery.trim().toLowerCase();
    const matchesVisibility = catalogVisibilityFilter === "all"
      ? true
      : catalogVisibilityFilter === "system"
        ? item.visibility_scope === "system"
        : item.visibility_scope !== "system";
    if (!matchesVisibility) return false;
    const matchesUsage = catalogUsageFilter === "all"
      ? true
      : catalogUsageFilter === "used"
        ? Boolean(usedSkillCounts[item.skill_id])
        : !usedSkillCounts[item.skill_id];
    if (!matchesUsage) return false;
    if (!query) return true;
    return (
      item.skill_name.toLowerCase().includes(query) ||
      item.skill_code.toLowerCase().includes(query) ||
      (item.clinical_intent ?? "").toLowerCase().includes(query)
    );
  });
  const quickStartSkills = availableSkills.slice(0, 4);
  const draftWorkflowDefinition = unsupportedReason ? null : buildLinearWorkflowDefinition(steps, conditionDraft);
  const canAddCondition = steps.length > 0;
  const conditionGateMessage = !conditionDraft && !canAddCondition
    ? "Beta 版的条件节点会读取上一主流程节点的输出或状态，因此请先添加至少一个主流程步骤。"
    : null;
  const effectiveCatalogInsertTarget: WorkflowInsertTarget = conditionDraft ? catalogInsertTarget : "main";
  const catalogTargetLabel = effectiveCatalogInsertTarget === "main"
    ? "主流程"
    : effectiveCatalogInsertTarget === "yes"
      ? "YES 分支"
      : "NO 分支";
  const normalizedSelectedWorkflowDefinition = selectedVersion?.runtime_mode === "workflow"
    ? canonicalizeLinearWorkflowDefinition(selectedVersion.compiled_dsl)
    : null;
  const hasSkillNameChange = Boolean(
    isEditMode &&
    skill &&
    skillName.trim() !== skill.skill_name,
  );
  const hasVersionChanges = Boolean(
    !isEditMode
      || (
        selectedVersion?.runtime_mode === "workflow"
          ? (
            workflowIntent.trim() !== (selectedVersion?.clinical_intent ?? "").trim()
            || JSON.stringify(draftWorkflowDefinition) !== JSON.stringify(normalizedSelectedWorkflowDefinition)
          )
          : totalSkillSteps > 0 || Boolean(conditionDraft)
      ),
  );
  const editingNonWorkflowSeed = Boolean(
    isEditMode &&
    selectedVersion &&
    selectedVersion.runtime_mode !== "workflow" &&
    totalSkillSteps === 0 &&
    !conditionDraft,
  );
  const isMetaOnlySave = Boolean(isEditMode && hasSkillNameChange && !hasVersionChanges);
  const conditionIssues: string[] = [];
  if (conditionDraft) {
    if (steps.length === 0) {
      conditionIssues.push("条件分支前至少需要一个主流程步骤。");
    }
    if ((conditionDraft.conditionType === "contains" || conditionDraft.conditionType === "not_contains") && !conditionDraft.conditionValue.trim()) {
      conditionIssues.push("条件分支使用文本匹配时，必须填写匹配内容。");
    }
  }
  const draftValidationIssues: string[] = [];
  const draftWarnings: string[] = [];
  if (!isMetaOnlySave) {
    if (!skillName.trim()) {
      draftValidationIssues.push("请输入 workflow 名称。");
    }
    if (totalSkillSteps === 0) {
      draftValidationIssues.push("至少添加一个子 Skill 步骤。");
    }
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
  const currentValidationError = draftValidationIssues[0] ?? null;
  const hasUnsavedDraftChanges = Boolean(isEditMode && (hasSkillNameChange || hasVersionChanges));
  const saveDisabled = saving || Boolean(currentValidationError) || (editingNonWorkflowSeed && !hasSkillNameChange);
  const publishBlockedByUnsavedChanges = Boolean(isEditMode && hasUnsavedDraftChanges);
  const publishDisabled = (
    publishing
    || !selectedVersionId
    || Boolean(unsupportedReason)
    || publishBlockedByUnsavedChanges
    || selectedVersion?.runtime_mode !== "workflow"
  );
  const pendingVersion = pendingVersionId
    ? versions.find((item) => item.skill_version_id === pendingVersionId) ?? null
    : null;
  const yesBranchErrorCount = yesStepFeedback.reduce((count, feedback) => count + feedback.errors.length, 0);
  const yesBranchWarningCount = yesStepFeedback.reduce((count, feedback) => count + feedback.warnings.length, 0);
  const noBranchErrorCount = noStepFeedback.reduce((count, feedback) => count + feedback.errors.length, 0);
  const noBranchWarningCount = noStepFeedback.reduce((count, feedback) => count + feedback.warnings.length, 0);
  const selectedCanvasTarget = useMemo<SelectedCanvasTarget | null>(() => {
    if (!selectedCanvasNodeId) {
      return null;
    }
    if (selectedCanvasNodeId === "start_1") {
      return { kind: "start" };
    }
    if (selectedCanvasNodeId === "end_1") {
      return { kind: "end" };
    }
    const mainIndex = steps.findIndex((step) => step.nodeId === selectedCanvasNodeId);
    if (mainIndex >= 0) {
      return { kind: "main-step", index: mainIndex, step: steps[mainIndex]! };
    }
    if (conditionDraft?.nodeId === selectedCanvasNodeId) {
      return { kind: "condition", condition: conditionDraft };
    }
    const yesIndex = conditionDraft?.yesSteps.findIndex((step) => step.nodeId === selectedCanvasNodeId) ?? -1;
    if (conditionDraft && yesIndex >= 0) {
      return { kind: "branch-step", branch: "yes", index: yesIndex, step: conditionDraft.yesSteps[yesIndex]! };
    }
    const noIndex = conditionDraft?.noSteps.findIndex((step) => step.nodeId === selectedCanvasNodeId) ?? -1;
    if (conditionDraft && noIndex >= 0) {
      return { kind: "branch-step", branch: "no", index: noIndex, step: conditionDraft.noSteps[noIndex]! };
    }
    return null;
  }, [conditionDraft, selectedCanvasNodeId, steps]);
  const canvasNodeFeedback = useMemo(() => {
    const feedbackMap: Record<string, { issueCount: number; warningCount: number }> = {};

    steps.forEach((step, index) => {
      const feedback = mainStepFeedback[index];
      feedbackMap[step.nodeId] = {
        issueCount: feedback?.errors.length ?? 0,
        warningCount: feedback?.warnings.length ?? 0,
      };
    });

    if (conditionDraft) {
      feedbackMap[conditionDraft.nodeId] = {
        issueCount: conditionIssues.length,
        warningCount: 0,
      };

      conditionDraft.yesSteps.forEach((step, index) => {
        const feedback = yesStepFeedback[index];
        feedbackMap[step.nodeId] = {
          issueCount: feedback?.errors.length ?? 0,
          warningCount: feedback?.warnings.length ?? 0,
        };
      });

      conditionDraft.noSteps.forEach((step, index) => {
        const feedback = noStepFeedback[index];
        feedbackMap[step.nodeId] = {
          issueCount: feedback?.errors.length ?? 0,
          warningCount: feedback?.warnings.length ?? 0,
        };
      });
    }

    return feedbackMap;
  }, [
    conditionDraft,
    conditionIssues.length,
    mainStepFeedback,
    noStepFeedback,
    steps,
    yesStepFeedback,
  ]);
  const inspectableCanvasNodes = useMemo<InspectableCanvasNode[]>(() => {
    const nodes: InspectableCanvasNode[] = [
      {
        id: "start_1",
        label: "Start",
        issueCount: 0,
        warningCount: 0,
      },
      ...steps.map((step, index) => ({
        id: step.nodeId,
        label: `主流程 Step ${index + 1}`,
        issueCount: canvasNodeFeedback[step.nodeId]?.issueCount ?? 0,
        warningCount: canvasNodeFeedback[step.nodeId]?.warningCount ?? 0,
      })),
    ];

    if (conditionDraft) {
      nodes.push({
        id: conditionDraft.nodeId,
        label: "条件节点",
        issueCount: canvasNodeFeedback[conditionDraft.nodeId]?.issueCount ?? 0,
        warningCount: canvasNodeFeedback[conditionDraft.nodeId]?.warningCount ?? 0,
      });
      nodes.push(
        ...conditionDraft.yesSteps.map((step, index) => ({
          id: step.nodeId,
          label: `YES ${index + 1}`,
          issueCount: canvasNodeFeedback[step.nodeId]?.issueCount ?? 0,
          warningCount: canvasNodeFeedback[step.nodeId]?.warningCount ?? 0,
        })),
      );
      nodes.push(
        ...conditionDraft.noSteps.map((step, index) => ({
          id: step.nodeId,
          label: `NO ${index + 1}`,
          issueCount: canvasNodeFeedback[step.nodeId]?.issueCount ?? 0,
          warningCount: canvasNodeFeedback[step.nodeId]?.warningCount ?? 0,
        })),
      );
    }

    nodes.push({
      id: "end_1",
      label: "End",
      issueCount: 0,
      warningCount: 0,
    });
    return nodes;
  }, [canvasNodeFeedback, conditionDraft, steps]);
  const inspectableNodeLabelMap = useMemo(
    () => new Map(inspectableCanvasNodes.map((node) => [node.id, node.label])),
    [inspectableCanvasNodes],
  );
  const issueNodeIds = useMemo(
    () => inspectableCanvasNodes.filter((node) => node.issueCount > 0).map((node) => node.id),
    [inspectableCanvasNodes],
  );
  const warningNodeIds = useMemo(
    () => inspectableCanvasNodes.filter((node) => node.issueCount === 0 && node.warningCount > 0).map((node) => node.id),
    [inspectableCanvasNodes],
  );
  const selectedInspectableNode = selectedCanvasNodeId
    ? inspectableCanvasNodes.find((node) => node.id === selectedCanvasNodeId) ?? null
    : null;
  const selectedIssueIndex = selectedCanvasNodeId ? issueNodeIds.indexOf(selectedCanvasNodeId) : -1;
  const selectedWarningIndex = selectedCanvasNodeId ? warningNodeIds.indexOf(selectedCanvasNodeId) : -1;
  const selectedRunOverlaySummary = selectedRunOverlayId
    ? recentWorkflowRuns.find((item) => item.run_id === selectedRunOverlayId) ?? null
    : null;
  const selectedRunOverlayTrace = selectedRunOverlayDetail?.workflow_trace ?? [];
  const selectedRunOverlayLabel = selectedRunOverlaySummary
    ? `${formatWorkflowRunTimestamp(selectedRunOverlaySummary.created_at)} · ${selectedRunOverlaySummary.run_id.slice(0, 8)}`
    : selectedRunOverlayDetail
      ? `${formatWorkflowRunTimestamp(selectedRunOverlayDetail.created_at)} · ${selectedRunOverlayDetail.run_id.slice(0, 8)}`
      : "";
  const runtimeTraceByNodeId = useMemo(
    () => new Map(
      selectedRunOverlayTrace
        .filter((step): step is WorkflowTraceStep & { node_id: string } => Boolean(step.node_id))
        .map((step) => [step.node_id, step] as const),
    ),
    [selectedRunOverlayTrace],
  );
  const runtimeBranchTaken = useMemo(
    () => getRuntimeBranchTaken(conditionDraft, selectedRunOverlayTrace),
    [conditionDraft, selectedRunOverlayTrace],
  );
  const selectedRuntimeStep = selectedCanvasNodeId
    ? runtimeTraceByNodeId.get(selectedCanvasNodeId) ?? null
    : null;
  const selectedRuntimeSummary = useMemo(() => {
    if (!selectedCanvasTarget || !selectedRunOverlayDetail) {
      return null;
    }
    if (selectedCanvasTarget.kind === "start") {
      return `当前覆盖的是一次 ${getWorkflowRunStatusLabel(selectedRunOverlayDetail.status)} workflow 运行。`;
    }
    if (selectedCanvasTarget.kind === "end") {
      return selectedRunOverlayDetail.status === "success"
        ? "这次运行已经到达 End。"
        : "这次运行还没有到达 End。";
    }
    if (selectedCanvasTarget.kind === "condition") {
      if (runtimeBranchTaken === "yes") {
        return "这次运行命中了 YES 分支。";
      }
      if (runtimeBranchTaken === "no") {
        return "这次运行命中了 NO 分支。";
      }
      if (selectedRunOverlayDetail.status === "running" || selectedRunOverlayDetail.status === "queued") {
        return "当前运行还没有留下可判断条件节点走向的分支轨迹。";
      }
      return "这次运行没有留下可判断条件节点分支走向的轨迹。";
    }
    return null;
  }, [runtimeBranchTaken, selectedCanvasTarget, selectedRunOverlayDetail]);
  const selectedCanvasContext = useMemo<{ previous: NodeJumpTarget[]; next: NodeJumpTarget[] }>(() => {
    const asJump = (id: string | null | undefined): NodeJumpTarget[] => {
      if (!id) return [];
      const label = inspectableNodeLabelMap.get(id);
      return label ? [{ id, label }] : [];
    };

    if (!selectedCanvasTarget) {
      return { previous: [], next: [] };
    }

    if (selectedCanvasTarget.kind === "start") {
      return {
        previous: [],
        next: asJump(steps[0]?.nodeId ?? conditionDraft?.nodeId ?? "end_1"),
      };
    }

    if (selectedCanvasTarget.kind === "end") {
      if (!conditionDraft) {
        return {
          previous: asJump(steps[steps.length - 1]?.nodeId ?? "start_1"),
          next: [],
        };
      }

      const previous: NodeJumpTarget[] = [];
      const yesTailId = conditionDraft.yesSteps[conditionDraft.yesSteps.length - 1]?.nodeId ?? conditionDraft.nodeId;
      const noTailId = conditionDraft.noSteps[conditionDraft.noSteps.length - 1]?.nodeId ?? conditionDraft.nodeId;
      const seen = new Set<string>();
      for (const id of [yesTailId, noTailId]) {
        if (!id || seen.has(id)) continue;
        const label = inspectableNodeLabelMap.get(id);
        if (label) {
          previous.push({ id, label });
          seen.add(id);
        }
      }
      return { previous, next: [] };
    }

    if (selectedCanvasTarget.kind === "main-step") {
      return {
        previous: asJump(selectedCanvasTarget.index > 0 ? steps[selectedCanvasTarget.index - 1]?.nodeId ?? null : "start_1"),
        next: asJump(
          selectedCanvasTarget.index < steps.length - 1
            ? steps[selectedCanvasTarget.index + 1]?.nodeId ?? null
            : conditionDraft?.nodeId ?? "end_1",
        ),
      };
    }

    if (selectedCanvasTarget.kind === "condition") {
      const next: NodeJumpTarget[] = [];
      for (const id of [
        conditionDraft?.yesSteps[0]?.nodeId ?? "end_1",
        conditionDraft?.noSteps[0]?.nodeId ?? "end_1",
      ]) {
        const label = inspectableNodeLabelMap.get(id);
        if (label && !next.some((item) => item.id === id)) {
          next.push({ id, label });
        }
      }
      return {
        previous: asJump(steps[steps.length - 1]?.nodeId ?? "start_1"),
        next,
      };
    }

    const branchSteps = selectedCanvasTarget.branch === "yes"
      ? conditionDraft?.yesSteps ?? []
      : conditionDraft?.noSteps ?? [];
    return {
      previous: asJump(
        selectedCanvasTarget.index > 0
          ? branchSteps[selectedCanvasTarget.index - 1]?.nodeId ?? null
          : conditionDraft?.nodeId ?? null,
      ),
      next: asJump(branchSteps[selectedCanvasTarget.index + 1]?.nodeId ?? "end_1"),
    };
  }, [conditionDraft, inspectableNodeLabelMap, selectedCanvasTarget, steps]);
  const studioReturnHref = normalizeStudioReturnHref(returnTo);
  const createEntryTitle = !isEditMode
    ? createScope === "system"
      ? "当前按系统 workflow 起草"
      : "当前按个人 workflow 起草"
    : null;
  const createEntryDescription = !isEditMode
    ? createScope === "system"
      ? "系统 workflow 会直接使用 system 子 Skill 目录，适合沉淀给全体成员复用的流程。"
      : "个人 workflow 可以引用自己、已安装和 system 技能，适合先快速试做一版再逐步发布。"
    : null;
  const createEntryHint = !isEditMode
    ? entrySource === "studio"
      ? "这次是从 Skill Studio 入口进入的，下面的创建范围和子 Skill 目录已经按当前入口预设好了。"
      : entrySource === "studio-empty"
        ? "当前从空状态快捷入口进入，可以直接起草第一条 workflow。"
        : null
    : null;

  async function loadCatalog(scope: WorkflowCatalogScope) {
    setCatalogLoading(true);
    try {
      setAvailableSkills(await listAvailableSkillsForWorkflow(scope));
    } catch (err) {
      setAvailableSkills([]);
      setError(err instanceof Error ? err.message : "加载可编排技能失败");
    } finally {
      setCatalogLoading(false);
    }
  }

  const loadRecentWorkflowRuns = useCallback(async () => {
    if (!isEditMode || !skillId) {
      setRecentWorkflowRuns([]);
      setRecentRunsError(null);
      return;
    }

    setRecentRunsLoading(true);
    try {
      const result = await listGeneralTaskAudits({
        skill_id: skillId,
        page_size: 8,
      });
      const runs = result.items.filter((item) => (item.runtime_mode ?? "workflow") === "workflow");
      setRecentWorkflowRuns(runs);
      setRecentRunsError(null);
      if (!hasInitializedRunOverlayRef.current && runs[0]) {
        hasInitializedRunOverlayRef.current = true;
        shouldAutoFocusRuntimeNodeRef.current = true;
        setSelectedRunOverlayId(runs[0].run_id);
      } else if (selectedRunOverlayId && !runs.some((item) => item.run_id === selectedRunOverlayId)) {
        setSelectedRunOverlayId(runs[0]?.run_id ?? null);
      }
    } catch (err) {
      setRecentWorkflowRuns([]);
      setRecentRunsError(err instanceof Error ? err.message : "加载最近运行失败");
    } finally {
      setRecentRunsLoading(false);
    }
  }, [isEditMode, selectedRunOverlayId, skillId]);

  const loadRunOverlay = useCallback(async (runId: string, silent = false) => {
    if (!runId) {
      return;
    }

    if (!silent) {
      setSelectedRunOverlayLoading(true);
    }
    try {
      const detail = await getGeneralTask(runId);
      setSelectedRunOverlayDetail(detail);
      setSelectedRunOverlayError(null);

      if (shouldAutoFocusRuntimeNodeRef.current) {
        const preferredNodeId = getPreferredRuntimeNodeId(detail.workflow_trace ?? []);
        if (preferredNodeId) {
          setSelectedCanvasNodeId(preferredNodeId);
        }
        shouldAutoFocusRuntimeNodeRef.current = false;
      }
    } catch (err) {
      setSelectedRunOverlayDetail(null);
      setSelectedRunOverlayError(err instanceof Error ? err.message : "加载运行覆盖层失败");
      shouldAutoFocusRuntimeNodeRef.current = false;
    } finally {
      if (!silent) {
        setSelectedRunOverlayLoading(false);
      }
    }
  }, []);

  function selectRunOverlay(runId: string) {
    if (runId === selectedRunOverlayId) {
      shouldAutoFocusRuntimeNodeRef.current = true;
      void loadRunOverlay(runId);
      return;
    }
    shouldAutoFocusRuntimeNodeRef.current = true;
    setSelectedRunOverlayId(runId);
  }

  function clearRunOverlay() {
    shouldAutoFocusRuntimeNodeRef.current = false;
    setSelectedRunOverlayId(null);
    setSelectedRunOverlayDetail(null);
    setSelectedRunOverlayError(null);
  }

  function applyVersion(version: SkillVersion) {
    setSelectedVersionId(version.skill_version_id);
    setWorkflowIntent(version.clinical_intent ?? "");
    setSelectedCanvasNodeId(null);

    if (version.runtime_mode !== "workflow") {
      setSteps([]);
      setConditionDraft(null);
      setUnsupportedReason(null);
      setRawWorkflowPreview("{}");
      return;
    }

    const parsed = parseLinearWorkflowDefinition(version.compiled_dsl);
    if (parsed.supported) {
      setSteps(parsed.steps);
      setConditionDraft(parsed.condition);
      setUnsupportedReason(null);
    } else {
      setSteps([]);
      setConditionDraft(null);
      setUnsupportedReason(parsed.reason ?? "当前 workflow 无法在 beta 编辑器中修改");
    }
    setRawWorkflowPreview(JSON.stringify(version.compiled_dsl ?? {}, null, 2));
  }

  function requestVersionSwitch(nextVersionId: string) {
    if (nextVersionId === selectedVersionId) {
      return;
    }
    const next = versions.find((item) => item.skill_version_id === nextVersionId);
    if (!next) {
      return;
    }
    if (hasUnsavedDraftChanges) {
      setPendingVersionId(nextVersionId);
      setVersionSwitchConfirmOpen(true);
      return;
    }
    applyVersion(next);
  }

  function confirmVersionSwitch() {
    if (!pendingVersionId) {
      setVersionSwitchConfirmOpen(false);
      return;
    }
    const next = versions.find((item) => item.skill_version_id === pendingVersionId);
    setVersionSwitchConfirmOpen(false);
    setPendingVersionId(null);
    if (next) {
      applyVersion(next);
    }
  }

  function requestLeaveEditor() {
    if (hasUnsavedDraftChanges) {
      leaveIntentRef.current = "studio";
      setLeaveConfirmOpen(true);
      return;
    }
    leaveIntentRef.current = null;
    router.push(studioReturnHref);
  }

  function focusCatalogForTarget(target: WorkflowInsertTarget) {
    if (target !== "main" && !conditionDraft) {
      return;
    }
    setCatalogInsertTarget(target);
    const section = document.querySelector<HTMLElement>("[data-workflow-section-id='catalog']");
    section?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function scrollToWorkflowNode(nodeId: string | null) {
    if (!nodeId) {
      return;
    }
    const target = document.querySelector<HTMLElement>(`[data-workflow-node-id="${nodeId}"]`);
    target?.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function selectCanvasNode(nodeId: string | null) {
    if (!nodeId) {
      return;
    }
    setSelectedCanvasNodeId(nodeId);
  }

  function cycleInspectableNodes(nodeIds: string[], direction: -1 | 1) {
    if (nodeIds.length === 0) {
      return;
    }
    if (!selectedCanvasNodeId) {
      setSelectedCanvasNodeId(direction === 1 ? nodeIds[0]! : nodeIds[nodeIds.length - 1]!);
      return;
    }

    const currentIndex = nodeIds.indexOf(selectedCanvasNodeId);
    if (currentIndex === -1) {
      setSelectedCanvasNodeId(direction === 1 ? nodeIds[0]! : nodeIds[nodeIds.length - 1]!);
      return;
    }

    const nextIndex = (currentIndex + direction + nodeIds.length) % nodeIds.length;
    setSelectedCanvasNodeId(nodeIds[nextIndex]!);
  }

  function confirmLeaveEditor() {
    setLeaveConfirmOpen(false);
    if (leaveIntentRef.current === "history") {
      allowHistoryLeaveRef.current = true;
      window.history.back();
      leaveIntentRef.current = null;
      return;
    }
    leaveIntentRef.current = null;
    router.push(studioReturnHref);
  }

  function revertDraftToSelectedVersion() {
    if (!selectedVersion) {
      return;
    }
    setError(null);
    applyVersion(selectedVersion);
  }

  async function loadEditorData(nextVersionId?: string) {
    if (!skillId) {
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const [skillData, versionList] = await Promise.all([
        getSkillDetail(skillId),
        listSkillVersions(skillId),
      ]);

      setSkill(skillData);
      setSkillName(skillData.skill_name);
      setVersions(versionList);

      const targetVersion = nextVersionId
        ? versionList.find((item) => item.skill_version_id === nextVersionId)
        : versionList.find((item) => item.runtime_mode === "workflow")
          ?? versionList.find((item) => item.is_published)
          ?? versionList[0];

      if (targetVersion) {
        applyVersion(targetVersion);
      } else {
        setSelectedVersionId("");
        setWorkflowIntent("");
        setSteps([]);
        setConditionDraft(null);
        setUnsupportedReason(null);
        setRawWorkflowPreview("{}");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载 workflow 失败");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (isEditMode) {
      void loadEditorData();
      return;
    }

    setLoading(false);
    setSkill(null);
    setVersions([]);
    setSelectedVersionId("");
    setConditionDraft(null);
    setUnsupportedReason(null);
    setRawWorkflowPreview(JSON.stringify(buildLinearWorkflowDefinition([], null), null, 2));
    setRecentWorkflowRuns([]);
    setRecentRunsError(null);
    setSelectedRunOverlayId(null);
    setSelectedRunOverlayDetail(null);
    setSelectedRunOverlayError(null);
    hasInitializedRunOverlayRef.current = false;
  }, [isEditMode, skillId]);

  useEffect(() => {
    hasInitializedRunOverlayRef.current = false;
    setSelectedRunOverlayId(null);
    setSelectedRunOverlayDetail(null);
    setSelectedRunOverlayError(null);
  }, [skillId]);

  useEffect(() => {
    if (!isEditMode && !isAdmin && createScope === "system") {
      setCreateScope("user");
    }
  }, [createScope, isAdmin, isEditMode]);

  useEffect(() => {
    if (isEditMode) {
      return;
    }
    if (hasUnsavedDraftChanges) {
      return;
    }
    if (skillName.trim() || workflowIntent.trim() || totalSkillSteps > 0 || conditionDraft) {
      return;
    }
    const nextScope = initialCreateScope === "system" && !isAdmin ? "user" : initialCreateScope;
    if (createScope !== nextScope) {
      setCreateScope(nextScope);
    }
  }, [
    conditionDraft,
    createScope,
    hasUnsavedDraftChanges,
    initialCreateScope,
    isAdmin,
    isEditMode,
    skillName,
    totalSkillSteps,
    workflowIntent,
  ]);

  useEffect(() => {
    void loadCatalog(catalogScope);
  }, [catalogScope]);

  useEffect(() => {
    if (!isEditMode || !skillId) {
      return;
    }
    void loadRecentWorkflowRuns();
  }, [isEditMode, loadRecentWorkflowRuns, skillId]);

  useEffect(() => {
    if (!selectedRunOverlayId) {
      setSelectedRunOverlayDetail(null);
      setSelectedRunOverlayError(null);
      return;
    }
    void loadRunOverlay(selectedRunOverlayId);
  }, [loadRunOverlay, selectedRunOverlayId]);

  useEffect(() => {
    const overlayStatus = selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status;
    if (!selectedRunOverlayId || (overlayStatus !== "running" && overlayStatus !== "queued")) {
      return;
    }

    const timer = window.setTimeout(() => {
      void loadRecentWorkflowRuns();
      void loadRunOverlay(selectedRunOverlayId, true);
    }, 2500);

    return () => window.clearTimeout(timer);
  }, [loadRecentWorkflowRuns, loadRunOverlay, selectedRunOverlayDetail?.status, selectedRunOverlayId, selectedRunOverlaySummary?.status]);

  useEffect(() => {
    if (unsupportedReason) {
      return;
    }
    setRawWorkflowPreview(JSON.stringify(draftWorkflowDefinition, null, 2));
  }, [draftWorkflowDefinition, unsupportedReason]);

  useEffect(() => {
    if (!conditionDraft && catalogInsertTarget !== "main") {
      setCatalogInsertTarget("main");
    }
  }, [catalogInsertTarget, conditionDraft]);

  useEffect(() => {
    if (!selectedCanvasNodeId) {
      return;
    }

    const supportedNodeIds = new Set<string>([
      ...steps.map((step) => step.nodeId),
      ...(conditionDraft ? [conditionDraft.nodeId, ...conditionDraft.yesSteps.map((step) => step.nodeId), ...conditionDraft.noSteps.map((step) => step.nodeId)] : []),
    ]);

    if (
      selectedCanvasNodeId !== "start_1"
      && selectedCanvasNodeId !== "end_1"
      && !supportedNodeIds.has(selectedCanvasNodeId)
    ) {
      setSelectedCanvasNodeId(null);
    }
  }, [conditionDraft, selectedCanvasNodeId, steps]);

  useEffect(() => {
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!hasUnsavedDraftChanges) {
        return;
      }
      event.preventDefault();
      event.returnValue = "";
    };

    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [hasUnsavedDraftChanges]);

  useEffect(() => {
    const handlePopState = () => {
      if (allowHistoryLeaveRef.current) {
        allowHistoryLeaveRef.current = false;
        return;
      }

      if (suppressNextPopStateRef.current) {
        suppressNextPopStateRef.current = false;
        return;
      }

      if (!hasUnsavedDraftChanges) {
        return;
      }

      leaveIntentRef.current = "history";
      setLeaveConfirmOpen(true);
      suppressNextPopStateRef.current = true;
      window.history.go(1);
    };

    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, [hasUnsavedDraftChanges]);

  function updateStep(stepIndex: number, patch: Partial<WorkflowStepDraft>) {
    setSteps((current) =>
      current.map((step, index) => {
        if (index !== stepIndex) {
          return step;
        }
        return {
          ...step,
          ...patch,
        };
      }),
    );
  }

  const addStep = useCallback((seed?: Partial<WorkflowStepDraft>) => {
    const nextStep = createWorkflowStep(seed, allDraftSteps);
    setSteps((current) => [...current, nextStep]);
    setSelectedCanvasNodeId(nextStep.nodeId);
  }, [allDraftSteps]);

  const duplicateStep = useCallback((stepIndex: number) => {
    const source = steps[stepIndex];
    if (!source) {
      return;
    }
    const duplicate = createWorkflowStep({
      skillId: source.skillId,
      skillName: source.skillName,
      outputKey: "",
      inputMode: source.inputMode,
      inputTemplate: source.inputTemplate,
    }, allDraftSteps);
    setSteps((current) => {
      const next = [...current];
      next.splice(stepIndex + 1, 0, duplicate);
      return next;
    });
    setSelectedCanvasNodeId(duplicate.nodeId);
  }, [allDraftSteps, steps]);

  const moveMainStepToBranch = useCallback((branch: "yes" | "no", stepIndex: number) => {
    if (!conditionDraft || steps.length <= 1) {
      return;
    }
    const source = steps[stepIndex];
    if (!source) {
      return;
    }

    setSteps((current) => current.filter((_, index) => index !== stepIndex));
    setConditionDraft((current) => {
      if (!current) return current;
      return branch === "yes"
        ? { ...current, yesSteps: [...current.yesSteps, source] }
        : { ...current, noSteps: [...current.noSteps, source] };
    });
    setSelectedCanvasNodeId(source.nodeId);
  }, [conditionDraft, steps]);

  const requestMoveMainStepToBranch = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const step = steps[stepIndex];
    if (!step) {
      return;
    }
    const impactedConsumers = mergeStepReferenceConsumers(step, referenceAnalysis);
    const advancedReferenceCount = referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0;
    if (impactedConsumers.length === 0 && advancedReferenceCount === 0) {
      moveMainStepToBranch(branch, stepIndex);
      return;
    }
    setPendingDestructiveAction({
      kind: "move-main-step-to-branch",
      branch,
      stepIndex,
      label: `Step ${stepIndex + 1}${step.skillName ? ` · ${step.skillName}` : ""}`,
      impactedConsumers,
      advancedReferenceCount,
    });
    setDestructiveConfirmOpen(true);
  }, [moveMainStepToBranch, referenceAnalysis, steps]);

  const insertStepAfter = useCallback((stepIndex: number, seed?: Partial<WorkflowStepDraft>) => {
    if (!steps[stepIndex]) {
      return;
    }
    const nextStep = createWorkflowStep(seed, allDraftSteps);
    setSteps((current) => {
      const next = [...current];
      next.splice(stepIndex + 1, 0, nextStep);
      return next;
    });
    setSelectedCanvasNodeId(nextStep.nodeId);
  }, [allDraftSteps, steps]);

  function addCatalogSkill(item: WorkflowAvailableSkill) {
    const seed = {
      skillId: item.skill_id,
      skillName: item.skill_name,
    };

    if (effectiveCatalogInsertTarget === "yes" || effectiveCatalogInsertTarget === "no") {
      addBranchStep(effectiveCatalogInsertTarget, seed);
      return;
    }

    addStep(seed);
  }

  function beginCatalogDrag(event: ReactDragEvent<HTMLElement>, item: WorkflowAvailableSkill) {
    event.dataTransfer.effectAllowed = "copy";
    event.dataTransfer.setData("text/plain", item.skill_id);
    setDraggedCatalogSkill({
      skillId: item.skill_id,
      skillName: item.skill_name,
    });
  }

  function endCatalogDrag() {
    setDraggedCatalogSkill(null);
  }

  const addCondition = useCallback(() => {
    if (!canAddCondition) {
      return;
    }
    const nextCondition = conditionDraft ?? createWorkflowCondition();
    setConditionDraft((current) => current ?? nextCondition);
    setSelectedCanvasNodeId(nextCondition.nodeId);
  }, [canAddCondition, conditionDraft]);

  function updateCondition(patch: Partial<WorkflowConditionDraft>) {
    setConditionDraft((current) => (current ? { ...current, ...patch } : current));
  }

  function removeCondition() {
    setConditionDraft(null);
  }

  const requestRemoveCondition = useCallback(() => {
    if (!conditionDraft) {
      return;
    }
    if (!isConditionConfigured(conditionDraft)) {
      removeCondition();
      return;
    }
    setPendingDestructiveAction({
      kind: "delete-condition",
      yesCount: conditionDraft.yesSteps.length,
      noCount: conditionDraft.noSteps.length,
    });
    setDestructiveConfirmOpen(true);
  }, [conditionDraft]);

  function updateBranchStep(branch: "yes" | "no", stepIndex: number, patch: Partial<WorkflowStepDraft>) {
    setConditionDraft((current) => {
      if (!current) return current;
      const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      const nextBranch = branchSteps.map((step, index) => (
        index === stepIndex ? { ...step, ...patch } : step
      ));
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
  }

  const addBranchStep = useCallback((branch: "yes" | "no", seed?: Partial<WorkflowStepDraft>) => {
    if (!conditionDraft) {
      return;
    }
    const nextStep = createWorkflowStep(seed, allDraftSteps);
    setConditionDraft((current) => {
      if (!current) return current;
      const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      return branch === "yes"
        ? { ...current, yesSteps: [...branchSteps, nextStep] }
        : { ...current, noSteps: [...branchSteps, nextStep] };
    });
    setSelectedCanvasNodeId(nextStep.nodeId);
  }, [allDraftSteps, conditionDraft]);

  const insertBranchStepAfter = useCallback((branch: "yes" | "no", stepIndex: number, seed?: Partial<WorkflowStepDraft>) => {
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    if (!branchSteps?.[stepIndex]) {
      return;
    }
    const nextStep = createWorkflowStep(seed, allDraftSteps);
    setConditionDraft((current) => {
      if (!current) return current;
      const nextBranch = [...(branch === "yes" ? current.yesSteps : current.noSteps)];
      nextBranch.splice(stepIndex + 1, 0, nextStep);
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
    setSelectedCanvasNodeId(nextStep.nodeId);
  }, [allDraftSteps, conditionDraft]);

  const duplicateBranchStep = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const source = branchSteps?.[stepIndex];
    if (!source) {
      return;
    }
    const duplicate = createWorkflowStep({
      skillId: source.skillId,
      skillName: source.skillName,
      outputKey: "",
      inputMode: source.inputMode,
      inputTemplate: source.inputTemplate,
    }, allDraftSteps);
    setConditionDraft((current) => {
      if (!current) return current;
      const nextBranch = [...(branch === "yes" ? current.yesSteps : current.noSteps)];
      nextBranch.splice(stepIndex + 1, 0, duplicate);
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
    setSelectedCanvasNodeId(duplicate.nodeId);
  }, [allDraftSteps, conditionDraft]);

  const copyBranchToOther = useCallback((branch: "yes" | "no") => {
    let lastCopiedNodeId: string | null = null;
    setConditionDraft((current) => {
      if (!current) return current;
      const sourceSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      if (sourceSteps.length === 0) {
        return current;
      }

      let usedSteps = flattenWorkflowSteps(steps, current);
      const copiedSteps = sourceSteps.map((source) => {
        const copied = createWorkflowStep({
          skillId: source.skillId,
          skillName: source.skillName,
          outputKey: "",
          inputMode: source.inputMode,
          inputTemplate: source.inputTemplate,
        }, usedSteps);
        usedSteps = [...usedSteps, copied];
        lastCopiedNodeId = copied.nodeId;
        return copied;
      });

      return branch === "yes"
        ? { ...current, noSteps: [...current.noSteps, ...copiedSteps] }
        : { ...current, yesSteps: [...current.yesSteps, ...copiedSteps] };
    });
    if (lastCopiedNodeId) {
      setSelectedCanvasNodeId(lastCopiedNodeId);
    }
  }, [steps]);

  const moveBranchStepToMain = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const source = branchSteps?.[stepIndex];
    if (!source) {
      return;
    }

    setConditionDraft((current) => {
      if (!current) return current;
      const nextBranch = (branch === "yes" ? current.yesSteps : current.noSteps).filter((_, index) => index !== stepIndex);
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
    setSteps((current) => [...current, source]);
    setSelectedCanvasNodeId(source.nodeId);
  }, [conditionDraft]);

  const moveBranchStepToOtherBranch = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const sourceBranch = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const source = sourceBranch?.[stepIndex];
    if (!source) {
      return;
    }
    setConditionDraft((current) => {
      if (!current) return current;
      const nextSourceBranch = (branch === "yes" ? current.yesSteps : current.noSteps).filter((_, index) => index !== stepIndex);
      const targetBranch = branch === "yes" ? current.noSteps : current.yesSteps;
      const nextTargetBranch = [...targetBranch, source];
      return branch === "yes"
        ? { ...current, yesSteps: nextSourceBranch, noSteps: nextTargetBranch }
        : { ...current, noSteps: nextSourceBranch, yesSteps: nextTargetBranch };
    });
    setSelectedCanvasNodeId(source.nodeId);
  }, [conditionDraft]);

  const requestMoveBranchStepToMain = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const sourceBranch = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const step = sourceBranch?.[stepIndex];
    if (!step) {
      return;
    }
    const impactedConsumers = mergeStepReferenceConsumers(step, referenceAnalysis);
    const advancedReferenceCount = referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0;
    if (impactedConsumers.length === 0 && advancedReferenceCount === 0) {
      moveBranchStepToMain(branch, stepIndex);
      return;
    }
    setPendingDestructiveAction({
      kind: "move-branch-step-to-main",
      branch,
      stepIndex,
      label: `${branch === "yes" ? "YES" : "NO"} ${stepIndex + 1}${step.skillName ? ` · ${step.skillName}` : ""}`,
      impactedConsumers,
      advancedReferenceCount,
    });
    setDestructiveConfirmOpen(true);
  }, [conditionDraft, moveBranchStepToMain, referenceAnalysis]);

  const requestMoveBranchStepToOtherBranch = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const sourceBranch = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const step = sourceBranch?.[stepIndex];
    if (!step) {
      return;
    }
    const impactedConsumers = mergeStepReferenceConsumers(step, referenceAnalysis);
    const advancedReferenceCount = referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0;
    if (impactedConsumers.length === 0 && advancedReferenceCount === 0) {
      moveBranchStepToOtherBranch(branch, stepIndex);
      return;
    }
    setPendingDestructiveAction({
      kind: "move-branch-step-to-branch",
      fromBranch: branch,
      stepIndex,
      label: `${branch === "yes" ? "YES" : "NO"} ${stepIndex + 1}${step.skillName ? ` · ${step.skillName}` : ""}`,
      impactedConsumers,
      advancedReferenceCount,
    });
    setDestructiveConfirmOpen(true);
  }, [conditionDraft, moveBranchStepToOtherBranch, referenceAnalysis]);

  const swapConditionBranches = useCallback(() => {
    setConditionDraft((current) => {
      if (!current) return current;
      return {
        ...current,
        yesSteps: current.noSteps,
        noSteps: current.yesSteps,
      };
    });
  }, []);

  const moveBranchStep = useCallback((branch: "yes" | "no", stepIndex: number, direction: -1 | 1) => {
    setConditionDraft((current) => {
      if (!current) return current;
      const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      const nextIndex = stepIndex + direction;
      if (nextIndex < 0 || nextIndex >= branchSteps.length) {
        return current;
      }
      const nextBranch = [...branchSteps];
      const [step] = nextBranch.splice(stepIndex, 1);
      nextBranch.splice(nextIndex, 0, step);
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
  }, []);

  const requestMoveBranchStep = useCallback((branch: "yes" | "no", stepIndex: number, direction: -1 | 1) => {
    const sourceBranch = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const step = sourceBranch?.[stepIndex];
    if (!step) {
      return;
    }
    const impactedConsumers = mergeStepReferenceConsumers(step, referenceAnalysis);
    const advancedReferenceCount = referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0;
    if (impactedConsumers.length === 0 && advancedReferenceCount === 0) {
      moveBranchStep(branch, stepIndex, direction);
      return;
    }
    setPendingDestructiveAction({
      kind: "move-branch-step",
      branch,
      stepIndex,
      direction,
      label: `${branch === "yes" ? "YES" : "NO"} ${stepIndex + 1}${step.skillName ? ` · ${step.skillName}` : ""}`,
      impactedConsumers,
      advancedReferenceCount,
    });
    setDestructiveConfirmOpen(true);
  }, [conditionDraft, moveBranchStep, referenceAnalysis]);

  function removeBranchStep(branch: "yes" | "no", stepIndex: number) {
    setConditionDraft((current) => {
      if (!current) return current;
      const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      const nextBranch = branchSteps.filter((_, index) => index !== stepIndex);
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
  }

  function resetBranchStep(branch: "yes" | "no", stepIndex: number) {
    setConditionDraft((current) => {
      if (!current) return current;
      const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      const step = branchSteps[stepIndex];
      if (!step) {
        return current;
      }
      const nextBranch = branchSteps.map((item, index) => (
        index === stepIndex ? resetWorkflowStep(item) : item
      ));
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
  }

  const requestRemoveBranchStep = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const step = branchSteps?.[stepIndex];
    if (!step) {
      return;
    }
    if (!isStepConfigured(step)) {
      removeBranchStep(branch, stepIndex);
      return;
    }
    setPendingDestructiveAction({
      kind: "delete-branch-step",
      branch,
      stepIndex,
      label: `${branch === "yes" ? "YES" : "NO"} ${stepIndex + 1}${step.skillName ? ` · ${step.skillName}` : ""}`,
      impactedConsumers: mergeStepReferenceConsumers(step, referenceAnalysis),
    });
    setDestructiveConfirmOpen(true);
  }, [conditionDraft, referenceAnalysis]);

  const moveStep = useCallback((stepIndex: number, direction: -1 | 1) => {
    setSteps((current) => {
      const nextIndex = stepIndex + direction;
      if (nextIndex < 0 || nextIndex >= current.length) {
        return current;
      }
      const next = [...current];
      const [step] = next.splice(stepIndex, 1);
      next.splice(nextIndex, 0, step);
      return next;
    });
  }, []);

  const requestMoveStep = useCallback((stepIndex: number, direction: -1 | 1) => {
    const step = steps[stepIndex];
    if (!step) {
      return;
    }
    const impactedConsumers = mergeStepReferenceConsumers(step, referenceAnalysis);
    const advancedReferenceCount = referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0;
    if (impactedConsumers.length === 0 && advancedReferenceCount === 0) {
      moveStep(stepIndex, direction);
      return;
    }
    setPendingDestructiveAction({
      kind: "move-main-step",
      stepIndex,
      direction,
      label: `Step ${stepIndex + 1}${step.skillName ? ` · ${step.skillName}` : ""}`,
      impactedConsumers,
      advancedReferenceCount,
    });
    setDestructiveConfirmOpen(true);
  }, [moveStep, referenceAnalysis, steps]);

  function removeStep(stepIndex: number) {
    setSteps((current) => current.filter((_, index) => index !== stepIndex));
  }

  function resetStep(stepIndex: number) {
    setSteps((current) => current.map((step, index) => (
      index === stepIndex ? resetWorkflowStep(step) : step
    )));
  }

  const requestRemoveStep = useCallback((stepIndex: number) => {
    const step = steps[stepIndex];
    if (!step) {
      return;
    }
    if (!isStepConfigured(step)) {
      removeStep(stepIndex);
      return;
    }
    setPendingDestructiveAction({
      kind: "delete-main-step",
      stepIndex,
      label: `Step ${stepIndex + 1}${step.skillName ? ` · ${step.skillName}` : ""}`,
      impactedConsumers: mergeStepReferenceConsumers(step, referenceAnalysis),
    });
    setDestructiveConfirmOpen(true);
  }, [referenceAnalysis, steps]);

  function requestResetStep(stepIndex: number) {
    const step = steps[stepIndex];
    if (!step) {
      return;
    }
    if (!isStepConfigured(step)) {
      resetStep(stepIndex);
      return;
    }
    setPendingDestructiveAction({
      kind: "reset-main-step",
      stepIndex,
      label: `Step ${stepIndex + 1}${step.skillName ? ` · ${step.skillName}` : ""}`,
      impactedConsumers: mergeStepReferenceConsumers(step, referenceAnalysis),
    });
    setDestructiveConfirmOpen(true);
  }

  function requestResetBranchStep(branch: "yes" | "no", stepIndex: number) {
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const step = branchSteps?.[stepIndex];
    if (!step) {
      return;
    }
    if (!isStepConfigured(step)) {
      resetBranchStep(branch, stepIndex);
      return;
    }
    setPendingDestructiveAction({
      kind: "reset-branch-step",
      branch,
      stepIndex,
      label: `${branch === "yes" ? "YES" : "NO"} ${stepIndex + 1}${step.skillName ? ` · ${step.skillName}` : ""}`,
      impactedConsumers: mergeStepReferenceConsumers(step, referenceAnalysis),
    });
    setDestructiveConfirmOpen(true);
  }

  function clearBranch(branch: "yes" | "no") {
    setConditionDraft((current) => {
      if (!current) return current;
      return branch === "yes"
        ? { ...current, yesSteps: [] }
        : { ...current, noSteps: [] };
    });
  }

  const requestClearBranch = useCallback((branch: "yes" | "no") => {
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps ?? [] : conditionDraft?.noSteps ?? [];
    if (branchSteps.length === 0) {
      return;
    }
    if (!branchSteps.some((step) => isStepConfigured(step))) {
      clearBranch(branch);
      return;
    }
    setPendingDestructiveAction({
      kind: "clear-branch",
      branch,
      stepCount: branchSteps.length,
    });
    setDestructiveConfirmOpen(true);
  }, [conditionDraft]);

  function requestRevertDraft() {
    if (!selectedVersion || !hasUnsavedDraftChanges) {
      return;
    }
    setPendingDestructiveAction({
      kind: "revert-draft",
      versionLabel: selectedVersion.version_label,
    });
    setDestructiveConfirmOpen(true);
  }

  function confirmDestructiveAction() {
    if (!pendingDestructiveAction) {
      setDestructiveConfirmOpen(false);
      return;
    }

    if (pendingDestructiveAction.kind === "delete-main-step") {
      removeStep(pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "move-main-step") {
      moveStep(pendingDestructiveAction.stepIndex, pendingDestructiveAction.direction);
    } else if (pendingDestructiveAction.kind === "delete-branch-step") {
      removeBranchStep(pendingDestructiveAction.branch, pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "move-main-step-to-branch") {
      moveMainStepToBranch(pendingDestructiveAction.branch, pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "move-branch-step") {
      moveBranchStep(pendingDestructiveAction.branch, pendingDestructiveAction.stepIndex, pendingDestructiveAction.direction);
    } else if (pendingDestructiveAction.kind === "move-branch-step-to-main") {
      moveBranchStepToMain(pendingDestructiveAction.branch, pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "move-branch-step-to-branch") {
      moveBranchStepToOtherBranch(pendingDestructiveAction.fromBranch, pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "delete-condition") {
      removeCondition();
    } else if (pendingDestructiveAction.kind === "reset-main-step") {
      resetStep(pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "reset-branch-step") {
      resetBranchStep(pendingDestructiveAction.branch, pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "revert-draft") {
      revertDraftToSelectedVersion();
    } else {
      clearBranch(pendingDestructiveAction.branch);
    }

    setDestructiveConfirmOpen(false);
    setPendingDestructiveAction(null);
  }

  async function handleSave() {
    const validationError = currentValidationError;
    if (validationError) {
      setError(validationError);
      toast.error(validationError);
      return;
    }

    setSaving(true);
    setError(null);

    try {
      if (isEditMode && hasSkillNameChange && !hasVersionChanges && skillId) {
        await updateSkillMeta(skillId, { skill_name: skillName.trim() });
        toast.success("技能名称已更新，无需新建版本");
        await loadEditorData(selectedVersionId || undefined);
        return;
      }

      if (isEditMode && !hasSkillNameChange && !hasVersionChanges) {
        toast.success("当前没有修改");
        return;
      }

      let nextSkillId = skillId;

      if (!nextSkillId) {
        const code = `${slugifySkillCode(skillName)}-${Date.now().toString(36)}`;
        const created = await createSkill({
          skill_name: skillName.trim(),
          skill_code: code,
          skill_category: "workflow",
          applicable_review_type: "general_task",
          execution_profile: "general_flexible",
        });
        nextSkillId = created.skill_id;

        if (createScope === "system" && isAdmin) {
          await setSkillVisibility(nextSkillId, "system");
        }
      } else if (skill && skillName.trim() !== skill.skill_name) {
        await updateSkillMeta(nextSkillId, { skill_name: skillName.trim() });
      }

      if (!nextSkillId) {
        throw new Error("workflow skill id is missing after create");
      }

      const result = await createSkillVersion(nextSkillId, {
        runtime_mode: "workflow",
        clinical_intent: workflowIntent.trim() || undefined,
        workflow_definition: draftWorkflowDefinition,
      });

      if (!skillId) {
        toast.success("workflow 已创建，继续进入版本编辑");
        router.replace(`/skill-studio/flow/${nextSkillId}`);
        return;
      }

      toast.success(`workflow 版本已保存: ${result.version_id.slice(0, 8)}`);
      await loadEditorData(result.version_id);
    } catch (err) {
      const message = err instanceof Error ? err.message : "保存失败";
      setError(message);
      toast.error(message);
    } finally {
      setSaving(false);
    }
  }

  async function handlePublish() {
    if (!skillId || !selectedVersionId) {
      return;
    }

    setPublishing(true);
    setError(null);

    try {
      const result = await publishSkillVersion(skillId, selectedVersionId);
      if (result.warnings?.length) {
        toast.error(`发布成功，但有警告: ${result.warnings.join("; ")}`);
      } else {
        toast.success("workflow 已发布");
      }
      await loadEditorData(selectedVersionId);
    } catch (err) {
      const message = err instanceof Error ? err.message : "发布失败";
      setError(message);
      toast.error(message);
    } finally {
      setPublishing(false);
    }
  }

  const destructiveReferenceImpact = (
    pendingDestructiveAction?.kind === "delete-main-step"
      || pendingDestructiveAction?.kind === "move-main-step"
      || pendingDestructiveAction?.kind === "delete-branch-step"
      || pendingDestructiveAction?.kind === "move-main-step-to-branch"
      || pendingDestructiveAction?.kind === "move-branch-step"
      || pendingDestructiveAction?.kind === "move-branch-step-to-main"
      || pendingDestructiveAction?.kind === "move-branch-step-to-branch"
      || pendingDestructiveAction?.kind === "reset-main-step"
      || pendingDestructiveAction?.kind === "reset-branch-step"
  )
    ? describeReferenceImpact(pendingDestructiveAction.impactedConsumers ?? [])
    : null;
  const destructiveSelfReferenceRisk = (
    pendingDestructiveAction?.kind === "move-main-step"
      || pendingDestructiveAction?.kind === "move-main-step-to-branch"
      || pendingDestructiveAction?.kind === "move-branch-step"
      || pendingDestructiveAction?.kind === "move-branch-step-to-main"
      || pendingDestructiveAction?.kind === "move-branch-step-to-branch"
  )
    ? describeSelfReferenceRisk(pendingDestructiveAction.advancedReferenceCount)
    : null;

  if (loading) {
    return (
      <>
        <Header breadcrumbs={[{ label: "Skill Studio", href: studioReturnHref }, { label: "流程编辑器" }]} />
        <Main className="flex min-h-[40vh] items-center justify-center">
          <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
        </Main>
      </>
    );
  }

  if (isEditMode && !skill) {
    return (
      <>
        <Header breadcrumbs={[{ label: "Skill Studio", href: studioReturnHref }, { label: "流程编辑器" }]} />
        <Main className="flex min-h-[40vh] items-center justify-center">
          <div className="space-y-3 text-center">
            <p className="text-lg font-medium text-foreground">{error || "Skill 不存在或无权访问"}</p>
            <Link href={studioReturnHref}>
              <Button variant="outline">返回 Skill Studio</Button>
            </Link>
          </div>
        </Main>
      </>
    );
  }

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "Skill Studio", href: hasUnsavedDraftChanges ? undefined : studioReturnHref },
          { label: "流程编辑器", href: hasUnsavedDraftChanges ? undefined : "/skill-studio/flow" },
          ...(isEditMode && skill ? [{ label: skill.skill_name }] : []),
        ]}
      >
        <div className="ml-auto">
          <Badge variant={hasUnsavedDraftChanges ? "warning" : "secondary"}>
            {hasUnsavedDraftChanges ? "有未保存修改" : "已同步"}
          </Badge>
        </div>
      </Header>
      <Main className="space-y-6">
        <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(16,185,129,0.14),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 xl:grid-cols-[1.2fr_0.8fr] xl:items-end">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline" className="bg-background/70">Flow Beta</Badge>
                <Badge variant="secondary" className="bg-background/80">
                  {isEditMode ? "Workflow 版本编辑" : "新建 Workflow"}
                </Badge>
                <Badge variant="secondary" className="bg-background/80">
                  {conditionDraft ? "条件分支 beta" : "线性串联"}
                </Badge>
              </div>

              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">
                  {isEditMode ? "Workflow 编辑器" : "新建 Workflow Skill"}
                </h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  当前 beta 支持主流程线性串联，并可在末尾追加一个 yes / no 条件分支。子 Skill 之间默认传递上一步全文输出，也支持用
                  <code className="mx-1 rounded bg-background/80 px-1.5 py-0.5 text-xs">{"{{prev_output}}"}</code>
                  、命名输出变量和上游 JSON 字段引用，自定义下一步输入。
                </p>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl border border-border/70 bg-background/85 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">步骤数</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{totalSkillSteps}</div>
                <div className="mt-1 text-xs text-muted-foreground">发布时会冻结每个子 Skill 的版本。</div>
              </div>
              <div className="rounded-2xl border border-border/70 bg-background/85 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">子 Skill 目录</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">
                  {catalogScope === "system" ? "系统范围" : "个人范围"}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {catalogScope === "system" ? "仅可引用 system 技能。" : "可引用自己、已安装和 system 技能。"}
                </div>
              </div>
              <div className="rounded-2xl border border-border/70 bg-background/85 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">当前可见性</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">
                  {isEditMode ? describeVisibility(skill?.visibility_scope) : createScope === "system" ? "系统" : "个人"}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {isEditMode
                    ? "共享与系统可见性继续沿用现有 Skill 生命周期设置。"
                    : isAdmin
                      ? "管理员可直接起一个 system workflow。"
                      : "成员创建的 workflow 默认是个人技能。"}
                </div>
              </div>
            </div>
          </div>
        </section>

        {unsupportedReason ? (
          <Alert variant="destructive">
            <GitBranch className="h-4 w-4" />
            <AlertTitle>当前版本超出 beta 编辑器能力</AlertTitle>
            <AlertDescription>
              <p>{unsupportedReason}</p>
              <p>你仍然可以切换到别的版本查看，或者在后续版本里继续扩展这一版编辑器。</p>
            </AlertDescription>
          </Alert>
        ) : null}

        {selectedVersion && selectedVersion.runtime_mode !== "workflow" ? (
          <Alert>
            <Boxes className="h-4 w-4" />
            <AlertTitle>当前选中版本不是 workflow</AlertTitle>
            <AlertDescription>
              <p>
                现在选中的是
                <code className="mx-1 rounded bg-muted px-1.5 py-0.5 text-xs">{selectedVersion.runtime_mode ?? "default"}</code>
                版本。先添加至少一个 workflow 步骤后，才会以新版本形式保存，不会直接覆盖当前非 workflow 版本。
              </p>
            </AlertDescription>
          </Alert>
        ) : null}

        {!isEditMode && createEntryTitle && createEntryDescription ? (
          <Alert>
            <Boxes className="h-4 w-4" />
            <AlertTitle>{createEntryTitle}</AlertTitle>
            <AlertDescription>
              <p>{createEntryDescription}</p>
              {createEntryHint ? <p>{createEntryHint}</p> : null}
            </AlertDescription>
          </Alert>
        ) : null}

        <section className="flex min-h-0 gap-6 xl:flex-row xl:items-start">
          <div className="min-w-0 flex-1 space-y-6">
            <PageSectionCard
              title="基础信息"
              description="先定义 workflow 名称、用途和创建范围，再开始搭积木。"
              action={(
                <Button variant="ghost" size="sm" onClick={requestLeaveEditor}>
                  <ArrowLeft className="h-3.5 w-3.5" />
                  返回 Studio
                </Button>
              )}
            >
              <div className="grid gap-4 px-6 py-5 lg:grid-cols-[1fr_1fr]">
                <div className="space-y-2">
                  <label className="text-xs font-medium text-muted-foreground">Workflow 名称</label>
                  <Input
                    value={skillName}
                    onChange={(event) => setSkillName(event.target.value)}
                    placeholder="例如：门诊病例结构化摘要 + 复核"
                  />
                </div>
                {!isEditMode ? (
                  <div className="space-y-2">
                    <label className="text-xs font-medium text-muted-foreground">创建范围</label>
                    <Select value={createScope} onValueChange={(value) => setCreateScope(value as WorkflowCatalogScope)}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="user">个人 workflow</SelectItem>
                        {isAdmin ? <SelectItem value="system">系统 workflow</SelectItem> : null}
                      </SelectContent>
                    </Select>
                  </div>
                ) : (
                  <div className="space-y-2">
                    <label className="text-xs font-medium text-muted-foreground">当前 Skill</label>
                    <div className="rounded-xl border border-border/70 bg-muted/20 px-3 py-2 text-sm text-muted-foreground">
                      {skill?.skill_code || "-"}
                    </div>
                  </div>
                )}
                <div className="space-y-2 lg:col-span-2">
                  <label className="text-xs font-medium text-muted-foreground">用途说明</label>
                  <Textarea
                    rows={3}
                    value={workflowIntent}
                    onChange={(event) => setWorkflowIntent(event.target.value)}
                    placeholder="说明这个 workflow 负责串起哪些子 Skill、适合什么输入场景。"
                  />
                </div>
              </div>
            </PageSectionCard>

            <PageSectionCard
              title="流程画布 Beta"
              description="用节点和连线快速看主流程、条件节点和 yes / no 分支；点击节点会同步到下面的节点检查器，必要时再跳到详细表单。"
              action={selectedCanvasNodeId ? (
                <Button variant="ghost" size="sm" onClick={() => setSelectedCanvasNodeId(null)}>
                  <X className="h-3.5 w-3.5" />
                  清除选中
                </Button>
              ) : null}
            >
              <div className="px-6 py-5">
                <WorkflowCanvas
                  steps={steps}
                  condition={conditionDraft}
                  nodeFeedback={canvasNodeFeedback}
                  selectedNodeId={selectedCanvasNodeId}
                  draggedCatalogSkill={draggedCatalogSkill}
                  runtimeOverlay={selectedRunOverlaySummary || selectedRunOverlayDetail ? {
                    runId: selectedRunOverlayId || selectedRunOverlayDetail?.run_id || "runtime-overlay",
                    label: selectedRunOverlayLabel || "最近运行",
                    status: selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status ?? "success",
                    trace: selectedRunOverlayTrace,
                  } : null}
                  onClearRuntimeOverlay={clearRunOverlay}
                  onSelectNode={setSelectedCanvasNodeId}
                  onAddMainStep={addStep}
                  onInsertMainStepAfter={insertStepAfter}
                  onAddCondition={addCondition}
                  onAddBranchStep={addBranchStep}
                  onInsertBranchStepAfter={insertBranchStepAfter}
                  onDuplicateMainStep={duplicateStep}
                  onRemoveMainStep={requestRemoveStep}
                  onMoveMainStep={requestMoveStep}
                  onMoveMainStepToBranch={requestMoveMainStepToBranch}
                  onDuplicateBranchStep={duplicateBranchStep}
                  onRemoveBranchStep={requestRemoveBranchStep}
                  onMoveBranchStep={requestMoveBranchStep}
                  onMoveBranchStepToMain={requestMoveBranchStepToMain}
                  onMoveBranchStepToOtherBranch={requestMoveBranchStepToOtherBranch}
                  onCopyBranchToOther={copyBranchToOther}
                  onClearBranch={requestClearBranch}
                  onSwapConditionBranches={swapConditionBranches}
                  onRemoveCondition={requestRemoveCondition}
                />
              </div>
            </PageSectionCard>

            <PageSectionCard
              title="节点检查器"
              description="选中画布节点后，可以直接在这里编辑 step / condition 配置，并配合最常见的快捷动作，不必每次都滚回下面的详细表单。"
              action={selectedCanvasNodeId && selectedCanvasNodeId !== "start_1" && selectedCanvasNodeId !== "end_1" ? (
                <Button variant="ghost" size="sm" onClick={() => scrollToWorkflowNode(selectedCanvasNodeId)}>
                  <ArrowDown className="h-3.5 w-3.5" />
                  定位到详细表单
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
                        onClick={() => cycleInspectableNodes(issueNodeIds, -1)}
                      >
                        <ArrowUp className="h-3.5 w-3.5" />
                        上一个待补齐
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => cycleInspectableNodes(issueNodeIds, 1)}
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
                        onClick={() => cycleInspectableNodes(warningNodeIds, -1)}
                      >
                        <ArrowUp className="h-3.5 w-3.5" />
                        上一个提醒
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => cycleInspectableNodes(warningNodeIds, 1)}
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
                        onClick={() => selectCanvasNode(node.id)}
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
                                onClick={() => selectCanvasNode(node.id)}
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
                                onClick={() => selectCanvasNode(node.id)}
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
                            onClick={() => selectCanvasNode(steps[0]?.nodeId ?? conditionDraft?.nodeId ?? "end_1")}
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
                      <Button type="button" variant="outline" size="sm" onClick={() => addStep()}>
                        <Plus className="h-3.5 w-3.5" />
                        追加主流程步骤
                      </Button>
                      <Button type="button" variant="ghost" size="sm" onClick={() => focusCatalogForTarget("main")}>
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
                          <Button type="button" variant="outline" size="sm" onClick={() => addStep()}>
                            <Plus className="h-3.5 w-3.5" />
                            追加主流程步骤
                          </Button>
                          <Button type="button" variant="ghost" size="sm" onClick={() => focusCatalogForTarget("main")}>
                            <Boxes className="h-3.5 w-3.5" />
                            去目录补主流程
                          </Button>
                          <Button type="button" variant="outline" size="sm" onClick={addCondition} disabled={!canAddCondition}>
                            <GitBranch className="h-3.5 w-3.5" />
                            在末尾追加条件分支
                          </Button>
                        </>
                      ) : (
                        <>
                          <Button type="button" variant="outline" size="sm" onClick={() => addBranchStep("yes")}>
                            <Plus className="h-3.5 w-3.5" />
                            YES 分支加一步
                          </Button>
                          <Button type="button" variant="ghost" size="sm" onClick={() => focusCatalogForTarget("yes")}>
                            <Boxes className="h-3.5 w-3.5" />
                            去目录补 YES
                          </Button>
                          <Button type="button" variant="outline" size="sm" onClick={() => addBranchStep("no")}>
                            <Plus className="h-3.5 w-3.5" />
                            NO 分支加一步
                          </Button>
                          <Button type="button" variant="ghost" size="sm" onClick={() => focusCatalogForTarget("no")}>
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
                            onClick={() => selectCanvasNode(selectedCanvasTarget.index > 0 ? steps[selectedCanvasTarget.index - 1]?.nodeId ?? null : "start_1")}
                          >
                            <ArrowUp className="h-3.5 w-3.5" />
                            上一节点
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => selectCanvasNode(
                              selectedCanvasTarget.index < steps.length - 1
                                ? steps[selectedCanvasTarget.index + 1]?.nodeId ?? null
                                : conditionDraft?.nodeId ?? "end_1",
                            )}
                          >
                            <ArrowDown className="h-3.5 w-3.5" />
                            下一节点
                          </Button>
                        <Button type="button" variant="ghost" size="sm" className="ml-auto" onClick={() => focusCatalogForTarget("main")}>
                          <Boxes className="h-3.5 w-3.5" />
                          去目录补主流程
                        </Button>
                        </div>
                      </div>
                      <p className="text-sm text-muted-foreground">
                        这个节点位于主流程上。这里会直接复用详细表单的编辑能力，你可以在不滚动页面的情况下改子 Skill、输入模式和模板内容。
                      </p>
                    </div>
                    <WorkflowStepCard
                      label={`主流程 Step ${selectedCanvasTarget.index + 1}`}
                      step={selectedCanvasTarget.step}
                      index={selectedCanvasTarget.index}
                      total={steps.length}
                      skillOptions={skillOptions}
                      availableSkills={availableSkills}
                      templateReferenceOptions={mainStepTemplateContexts[selectedCanvasTarget.index]?.referenceOptions ?? []}
                      errors={mainStepFeedback[selectedCanvasTarget.index]?.errors ?? []}
                      warnings={mainStepFeedback[selectedCanvasTarget.index]?.warnings ?? []}
                      advancedReferenceCount={mainStepAdvancedReferenceCounts[selectedCanvasTarget.index] ?? 0}
                      directReferenceConsumers={referenceAnalysis.directNodeConsumersByNodeId[selectedCanvasTarget.step.nodeId] ?? []}
                      outputKeyConsumers={selectedCanvasTarget.step.outputKey.trim()
                        ? referenceAnalysis.outputKeyConsumersByOutputKey[selectedCanvasTarget.step.outputKey.trim()] ?? []
                        : []}
                      headerActions={conditionDraft ? (
                        <>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => requestMoveMainStepToBranch("yes", selectedCanvasTarget.index)}
                            disabled={steps.length <= 1}
                          >
                            送到 YES
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => requestMoveMainStepToBranch("no", selectedCanvasTarget.index)}
                            disabled={steps.length <= 1}
                          >
                            送到 NO
                          </Button>
                        </>
                      ) : null}
                      onUpdate={(patch) => updateStep(selectedCanvasTarget.index, patch)}
                      onInsertAfter={() => insertStepAfter(selectedCanvasTarget.index)}
                      onDuplicate={() => duplicateStep(selectedCanvasTarget.index)}
                      onReset={() => requestResetStep(selectedCanvasTarget.index)}
                      onMove={(direction) => requestMoveStep(selectedCanvasTarget.index, direction)}
                      onRemove={() => requestRemoveStep(selectedCanvasTarget.index)}
                    />
                  </div>
                ) : null}

                {selectedCanvasTarget?.kind === "condition" ? (
                  <div className="space-y-4 rounded-2xl border border-info/30 bg-info-bg/30 px-4 py-4">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="info">条件节点</Badge>
                        <Badge variant="outline">{selectedCanvasTarget.condition.conditionType}</Badge>
                        <div className="ml-auto flex flex-wrap items-center gap-2">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => selectCanvasNode(steps[steps.length - 1]?.nodeId ?? "start_1")}
                          >
                            <ArrowUp className="h-3.5 w-3.5" />
                            上一节点
                          </Button>
                          {selectedCanvasTarget.condition.yesSteps[0] ? (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => selectCanvasNode(selectedCanvasTarget.condition.yesSteps[0]?.nodeId ?? null)}
                            >
                              选中 YES 头部
                            </Button>
                          ) : null}
                          {selectedCanvasTarget.condition.noSteps[0] ? (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => selectCanvasNode(selectedCanvasTarget.condition.noSteps[0]?.nodeId ?? null)}
                            >
                              选中 NO 头部
                            </Button>
                          ) : null}
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => scrollToWorkflowNode(selectedCanvasTarget.condition.nodeId)}
                          >
                            <ArrowDown className="h-3.5 w-3.5" />
                            详细表单
                          </Button>
                        </div>
                      </div>
                      <p className="text-sm text-muted-foreground">
                        当前条件节点位于主流程末尾。这里可以直接改判断方式和匹配文本，再配合 YES / NO 的分支动作继续扩展。
                      </p>
                    </div>
                    <div className="grid gap-4 lg:grid-cols-[0.9fr_1.1fr]">
                      <div className="space-y-2">
                        <label className="text-xs font-medium text-muted-foreground">判断方式</label>
                        <Select
                          value={selectedCanvasTarget.condition.conditionType}
                          onValueChange={(value) => updateCondition({ conditionType: value as WorkflowConditionDraft["conditionType"] })}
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

                      {selectedCanvasTarget.condition.conditionType !== "is_success" ? (
                        <div className="space-y-2">
                          <label className="text-xs font-medium text-muted-foreground">匹配文本</label>
                          <Input
                            value={selectedCanvasTarget.condition.conditionValue}
                            onChange={(event) => updateCondition({ conditionValue: event.target.value })}
                            placeholder="例如：需要人工复核"
                          />
                        </div>
                      ) : (
                        <div className="rounded-2xl border border-border/70 bg-background/70 px-3 py-3 text-sm text-muted-foreground">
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

                    <div className="flex flex-wrap gap-2">
                      <Button type="button" variant="outline" size="sm" onClick={() => addBranchStep("yes")}>
                        <Plus className="h-3.5 w-3.5" />
                        YES 分支加一步
                      </Button>
                      <Button type="button" variant="ghost" size="sm" onClick={() => focusCatalogForTarget("yes")}>
                        <Boxes className="h-3.5 w-3.5" />
                        去目录补 YES
                      </Button>
                      <Button type="button" variant="outline" size="sm" onClick={() => addBranchStep("no")}>
                        <Plus className="h-3.5 w-3.5" />
                        NO 分支加一步
                      </Button>
                      <Button type="button" variant="ghost" size="sm" onClick={() => focusCatalogForTarget("no")}>
                        <Boxes className="h-3.5 w-3.5" />
                        去目录补 NO
                      </Button>
                      <Button type="button" variant="outline" size="sm" onClick={swapConditionBranches}>
                        <ArrowLeftRight className="h-3.5 w-3.5" />
                        交换 YES / NO
                      </Button>
                      <Button type="button" variant="outline" size="sm" onClick={() => copyBranchToOther("yes")}>
                        <Copy className="h-3.5 w-3.5" />
                        YES 复制到 NO
                      </Button>
                      <Button type="button" variant="outline" size="sm" onClick={() => copyBranchToOther("no")}>
                        <Copy className="h-3.5 w-3.5" />
                        NO 复制到 YES
                      </Button>
                      <Button type="button" variant="ghost" size="sm" onClick={() => requestClearBranch("yes")}>
                        <Eraser className="h-3.5 w-3.5" />
                        清空 YES
                      </Button>
                      <Button type="button" variant="ghost" size="sm" onClick={() => requestClearBranch("no")}>
                        <Eraser className="h-3.5 w-3.5" />
                        清空 NO
                      </Button>
                      <Button type="button" variant="ghost" size="sm" className="text-danger-fg hover:text-danger-fg" onClick={requestRemoveCondition}>
                        <X className="h-3.5 w-3.5" />
                        删除条件
                      </Button>
                    </div>
                  </div>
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
                            onClick={() => selectCanvasNode(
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
                            onClick={() => selectCanvasNode(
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
                            onClick={() => focusCatalogForTarget(selectedCanvasTarget.branch)}
                          >
                            <Boxes className="h-3.5 w-3.5" />
                            去目录补当前分支
                          </Button>
                        </div>
                      </div>
                      <p className="text-sm text-muted-foreground">
                        这个节点位于 {selectedCanvasTarget.branch === "yes" ? "YES" : "NO"} 分支上。这里会复用相同的 step 编辑器，并保留分支间移动与复制能力。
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
                          ? yesStepTemplateContexts
                          : noStepTemplateContexts
                      )[selectedCanvasTarget.index]?.referenceOptions ?? []}
                      errors={(selectedCanvasTarget.branch === "yes" ? yesStepFeedback : noStepFeedback)[selectedCanvasTarget.index]?.errors ?? []}
                      warnings={(selectedCanvasTarget.branch === "yes" ? yesStepFeedback : noStepFeedback)[selectedCanvasTarget.index]?.warnings ?? []}
                      advancedReferenceCount={(
                        selectedCanvasTarget.branch === "yes"
                          ? yesStepAdvancedReferenceCounts
                          : noStepAdvancedReferenceCounts
                      )[selectedCanvasTarget.index] ?? 0}
                      directReferenceConsumers={referenceAnalysis.directNodeConsumersByNodeId[selectedCanvasTarget.step.nodeId] ?? []}
                      outputKeyConsumers={selectedCanvasTarget.step.outputKey.trim()
                        ? referenceAnalysis.outputKeyConsumersByOutputKey[selectedCanvasTarget.step.outputKey.trim()] ?? []
                        : []}
                      headerActions={(
                        <>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => requestMoveBranchStepToMain(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
                          >
                            送回主流程
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => requestMoveBranchStepToOtherBranch(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
                          >
                            送到{selectedCanvasTarget.branch === "yes" ? "NO" : "YES"}
                          </Button>
                        </>
                      )}
                      onUpdate={(patch) => updateBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index, patch)}
                      onInsertAfter={() => insertBranchStepAfter(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
                      onDuplicate={() => duplicateBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
                      onReset={() => requestResetBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
                      onMove={(direction) => requestMoveBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index, direction)}
                      onRemove={() => requestRemoveBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index)}
                    />
                  </div>
                ) : null}
              </div>
            </PageSectionCard>

            <PageSectionCard
              title="步骤编排"
              description="当前 beta 支持主流程线性 skill 串联，并在末尾追加一个 yes / no 条件块。"
              action={(
                <div className="flex flex-col items-end gap-2">
                  <div className="flex flex-wrap justify-end gap-2">
                    <Button variant="outline" size="sm" onClick={() => addStep()}>
                      <Plus className="h-3.5 w-3.5" />
                      添加主流程步骤
                    </Button>
                    {!conditionDraft ? (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={addCondition}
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
                      <Button variant="outline" size="sm" onClick={() => addStep()}>
                        <Plus className="h-3.5 w-3.5" />
                        添加空白主流程步骤
                      </Button>
                      {quickStartSkills.length > 0
                        ? quickStartSkills.map((item) => (
                          <Button
                            key={item.skill_id}
                            variant="ghost"
                            size="sm"
                            onClick={() => addStep({ skillId: item.skill_id, skillName: item.skill_name })}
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

                {steps.map((step, index) => {
                  return (
                    <div
                      key={step.nodeId}
                      data-workflow-node-id={step.nodeId}
                      className={cn(
                        "scroll-mt-24 rounded-[28px] transition-all",
                        selectedCanvasNodeId === step.nodeId ? "ring-2 ring-info/35 ring-offset-2 ring-offset-background" : "",
                      )}
                      onClick={() => setSelectedCanvasNodeId(step.nodeId)}
                    >
                      <WorkflowStepCard
                        label={`Step ${index + 1}`}
                        step={step}
                        index={index}
                        total={steps.length}
                        skillOptions={skillOptions}
                        availableSkills={availableSkills}
                        templateReferenceOptions={mainStepTemplateContexts[index]?.referenceOptions ?? []}
                        errors={mainStepFeedback[index]?.errors ?? []}
                        warnings={mainStepFeedback[index]?.warnings ?? []}
                        advancedReferenceCount={mainStepAdvancedReferenceCounts[index] ?? 0}
                        directReferenceConsumers={referenceAnalysis.directNodeConsumersByNodeId[step.nodeId] ?? []}
                        outputKeyConsumers={step.outputKey.trim()
                          ? referenceAnalysis.outputKeyConsumersByOutputKey[step.outputKey.trim()] ?? []
                          : []}
                        headerActions={conditionDraft ? (
                          <>
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => requestMoveMainStepToBranch("yes", index)}
                              disabled={steps.length <= 1}
                            >
                              送到 YES
                            </Button>
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => requestMoveMainStepToBranch("no", index)}
                              disabled={steps.length <= 1}
                            >
                              送到 NO
                            </Button>
                          </>
                        ) : null}
                        onUpdate={(patch) => updateStep(index, patch)}
                        onInsertAfter={() => insertStepAfter(index)}
                        onDuplicate={() => duplicateStep(index)}
                        onReset={() => requestResetStep(index)}
                        onMove={(direction) => requestMoveStep(index, direction)}
                        onRemove={() => requestRemoveStep(index)}
                      />
                    </div>
                  );
                })}

                {conditionDraft ? (
                  <div
                    data-workflow-node-id={conditionDraft.nodeId}
                    className={cn(
                      "scroll-mt-24 rounded-[28px] transition-all",
                      selectedCanvasNodeId === conditionDraft.nodeId ? "ring-2 ring-info/35 ring-offset-2 ring-offset-background" : "",
                    )}
                    onClick={() => setSelectedCanvasNodeId(conditionDraft.nodeId)}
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
                            onClick={swapConditionBranches}
                          >
                            <ArrowLeftRight className="h-3.5 w-3.5" />
                            交换 YES / NO
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-8 w-8 text-danger-fg hover:text-danger-fg"
                            onClick={requestRemoveCondition}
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
                            onValueChange={(value) => updateCondition({ conditionType: value as WorkflowConditionDraft["conditionType"] })}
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
                              onChange={(event) => updateCondition({ conditionValue: event.target.value })}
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
                                    onClick={() => copyBranchToOther(branchKey)}
                                  >
                                    <Copy className="h-3.5 w-3.5" />
                                    追加到{branchKey === "yes" ? "NO" : "YES"}
                                  </Button>
                                ) : null}
                                {branchSteps.length > 0 ? (
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => requestClearBranch(branchKey)}
                                  >
                                    <Eraser className="h-3.5 w-3.5" />
                                    清空分支
                                  </Button>
                                ) : null}
                                <Button
                                  variant="outline"
                                  size="sm"
                                  onClick={() => addBranchStep(branchKey)}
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
                                onClick={() => setSelectedCanvasNodeId(step.nodeId)}
                              >
                                <WorkflowStepCard
                                  label={`${branchLabel} ${branchIndex + 1}`}
                                  step={step}
                                  index={branchIndex}
                                  total={branchSteps.length}
                                  skillOptions={skillOptions}
                                  availableSkills={availableSkills}
                                  templateReferenceOptions={(branchKey === "yes" ? yesStepTemplateContexts : noStepTemplateContexts)[branchIndex]?.referenceOptions ?? []}
                                  errors={(branchKey === "yes" ? yesStepFeedback : noStepFeedback)[branchIndex]?.errors ?? []}
                                  warnings={(branchKey === "yes" ? yesStepFeedback : noStepFeedback)[branchIndex]?.warnings ?? []}
                                  advancedReferenceCount={(branchKey === "yes" ? yesStepAdvancedReferenceCounts : noStepAdvancedReferenceCounts)[branchIndex] ?? 0}
                                  directReferenceConsumers={referenceAnalysis.directNodeConsumersByNodeId[step.nodeId] ?? []}
                                  outputKeyConsumers={step.outputKey.trim()
                                    ? referenceAnalysis.outputKeyConsumersByOutputKey[step.outputKey.trim()] ?? []
                                    : []}
                                  headerActions={(
                                    <>
                                      <Button
                                        variant="ghost"
                                        size="sm"
                                        onClick={() => requestMoveBranchStepToMain(branchKey, branchIndex)}
                                      >
                                        送回主流程
                                      </Button>
                                      <Button
                                        variant="ghost"
                                        size="sm"
                                        onClick={() => requestMoveBranchStepToOtherBranch(branchKey, branchIndex)}
                                      >
                                        送到{branchKey === "yes" ? "NO" : "YES"}
                                      </Button>
                                    </>
                                  )}
                                  onUpdate={(patch) => updateBranchStep(branchKey, branchIndex, patch)}
                                  onInsertAfter={() => insertBranchStepAfter(branchKey, branchIndex)}
                                  onDuplicate={() => duplicateBranchStep(branchKey, branchIndex)}
                                  onReset={() => requestResetBranchStep(branchKey, branchIndex)}
                                  onMove={(direction) => requestMoveBranchStep(branchKey, branchIndex, direction)}
                                  onRemove={() => requestRemoveBranchStep(branchKey, branchIndex)}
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
          </div>

          <div className="w-full shrink-0 space-y-6 xl:sticky xl:top-6 xl:w-[360px]">
            {isEditMode ? (
              <PageSectionCard
                title="运行覆盖层"
                description="选一条最近运行，把执行状态直接投到画布和节点检查器里。运行中的 workflow 会自动刷新。"
                action={(
                  <div className="flex gap-2">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        void loadRecentWorkflowRuns();
                        if (selectedRunOverlayId) {
                          void loadRunOverlay(selectedRunOverlayId);
                        }
                      }}
                    >
                      <Loader2 className={cn("h-3.5 w-3.5", recentRunsLoading ? "animate-spin" : "")} />
                      刷新
                    </Button>
                    {selectedRunOverlayId ? (
                      <Button variant="ghost" size="sm" onClick={clearRunOverlay}>
                        <X className="h-3.5 w-3.5" />
                        清除
                      </Button>
                    ) : null}
                  </div>
                )}
              >
                <div className="space-y-4 px-6 py-5">
                  {recentRunsError ? (
                    <div className="rounded-2xl border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
                      {recentRunsError}
                    </div>
                  ) : null}

                  {selectedRunOverlaySummary || selectedRunOverlayDetail ? (
                    <div className="space-y-3 rounded-2xl border border-info-border bg-info-bg/30 px-4 py-4">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="info">当前覆盖层</Badge>
                        <Badge variant={getWorkflowRunStatusVariant(selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status)}>
                          {getWorkflowRunStatusLabel(selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status)}
                        </Badge>
                        <span className="text-xs text-muted-foreground">{selectedRunOverlayLabel}</span>
                        {formatWorkflowRunDuration(selectedRunOverlaySummary?.duration_ms ?? selectedRunOverlayDetail?.duration_ms) ? (
                          <span className="text-xs text-muted-foreground">
                            {formatWorkflowRunDuration(selectedRunOverlaySummary?.duration_ms ?? selectedRunOverlayDetail?.duration_ms)}
                          </span>
                        ) : null}
                      </div>

                      {selectedRunOverlayLoading ? (
                        <div className="flex items-center gap-2 text-sm text-muted-foreground">
                          <Loader2 className="h-4 w-4 animate-spin" />
                          正在加载这次 workflow 运行的详细轨迹...
                        </div>
                      ) : selectedRunOverlayError ? (
                        <div className="rounded-2xl border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
                          {selectedRunOverlayError}
                        </div>
                      ) : selectedRunOverlayDetail?.workflow_trace?.length ? (
                        <WorkflowTracePanel trace={selectedRunOverlayDetail.workflow_trace} mode="summary" />
                      ) : (
                        <div className="rounded-2xl border border-border/70 bg-background/70 px-3 py-3 text-sm text-muted-foreground">
                          这次运行暂时没有可投到画布上的逐步轨迹；如果是刚发起的运行，等待一会儿后会自动刷新。
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="rounded-2xl border border-dashed border-border/80 bg-muted/10 px-4 py-6 text-sm text-muted-foreground">
                      还没有选中运行覆盖层。可以从下面最近运行里选一条，把执行状态投到画布节点上。
                    </div>
                  )}

                  {recentRunsLoading && recentWorkflowRuns.length === 0 ? (
                    <div className="flex items-center justify-center py-6 text-sm text-muted-foreground">
                      <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                      正在加载最近运行...
                    </div>
                  ) : null}

                  {!recentRunsLoading && recentWorkflowRuns.length === 0 ? (
                    <div className="rounded-2xl border border-dashed border-border/80 bg-muted/10 px-4 py-6 text-sm text-muted-foreground">
                      这个 workflow 还没有历史运行。发布并跑过一次后，就可以把运行轨迹覆盖到画布上。
                    </div>
                  ) : null}

                  {recentWorkflowRuns.length > 0 ? (
                    <div className="space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <label className="text-xs font-medium text-muted-foreground">最近运行</label>
                        <span className="text-xs text-muted-foreground">{recentWorkflowRuns.length} 条</span>
                      </div>
                      <div className="space-y-2">
                        {recentWorkflowRuns.map((run) => (
                          <button
                            key={run.run_id}
                            type="button"
                            className={cn(
                              "flex w-full items-start gap-3 rounded-2xl border px-3 py-3 text-left transition-colors",
                              selectedRunOverlayId === run.run_id
                                ? "border-info-border bg-info-bg/30"
                                : "border-border/70 bg-background/70 hover:bg-muted/30",
                            )}
                            onClick={() => selectRunOverlay(run.run_id)}
                          >
                            <div className="min-w-0 flex-1 space-y-1">
                              <div className="flex flex-wrap items-center gap-2">
                                <Badge variant={getWorkflowRunStatusVariant(run.status)}>
                                  {getWorkflowRunStatusLabel(run.status)}
                                </Badge>
                                {run.runtime_mode ? <Badge variant="outline">{run.runtime_mode}</Badge> : null}
                                <span className="text-xs text-muted-foreground">
                                  {formatWorkflowRunTimestamp(run.created_at)}
                                </span>
                              </div>
                              <div className="font-mono text-xs text-foreground">{run.run_id.slice(0, 8)}</div>
                              {run.error_text ? (
                                <p className="line-clamp-2 text-xs text-danger-fg">{run.error_text}</p>
                              ) : (
                                <p className="text-xs text-muted-foreground">
                                  {formatWorkflowRunDuration(run.duration_ms) || "等待写入时长"}
                                </p>
                              )}
                            </div>
                          </button>
                        ))}
                      </div>
                    </div>
                  ) : null}
                </div>
              </PageSectionCard>
            ) : null}

            <PageSectionCard
              title="版本与发布"
              description="先保存 workflow 版本，再按需发布。"
            >
              <div className="space-y-4 px-6 py-5">
                {isEditMode ? (
                  <>
                    <div className="space-y-2">
                      <label className="text-xs font-medium text-muted-foreground">选中版本</label>
                      <Select
                        value={selectedVersionId || undefined}
                        onValueChange={requestVersionSwitch}
                      >
                        <SelectTrigger>
                          <SelectValue placeholder="选择版本" />
                        </SelectTrigger>
                        <SelectContent>
                          {versions.map((item) => (
                            <SelectItem key={item.skill_version_id} value={item.skill_version_id}>
                              {item.version_label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>

                    <div className="flex flex-wrap gap-2">
                      <Badge variant={skill?.status === "published" ? "success" : "outline"}>
                        skill {skill?.status ?? "draft"}
                      </Badge>
                      {selectedVersion?.is_published ? <Badge variant="success">version published</Badge> : null}
                      {selectedVersion?.runtime_mode ? (
                        <Badge variant="secondary">{selectedVersion.runtime_mode}</Badge>
                      ) : null}
                    </div>
                  </>
                ) : (
                  <div className="rounded-2xl border border-border/70 bg-muted/20 px-3 py-3 text-sm text-muted-foreground">
                    第一次保存会自动创建 Skill 和初始 workflow 版本，然后跳转到完整的版本编辑页。
                  </div>
                )}

                {selectedVersion?.validation_messages?.length ? (
                  <div className="rounded-2xl border border-warning-border bg-warning-bg px-3 py-3 text-sm text-warning-fg">
                    {selectedVersion.validation_messages.join("；")}
                  </div>
                ) : null}

                {isMetaOnlySave ? (
                  <div className="rounded-2xl border border-info-border bg-info-bg px-3 py-3 text-sm text-info-fg">
                    当前只改了 workflow 名称。保存时会直接更新技能信息，不会新建 workflow 版本。
                  </div>
                ) : draftValidationIssues.length > 0 ? (
                  <div className="rounded-2xl border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
                    <p className="font-medium">当前草稿还不能保存，还需要补齐这些内容：</p>
                    <div className="mt-2 space-y-1">
                      {draftValidationIssues.slice(0, 6).map((message) => (
                        <p key={message}>{message}</p>
                      ))}
                      {draftValidationIssues.length > 6 ? (
                        <p>还有 {draftValidationIssues.length - 6} 项未展示。</p>
                      ) : null}
                    </div>
                  </div>
                ) : (
                  <div className="rounded-2xl border border-success-border bg-success-bg px-3 py-3 text-sm text-success-fg">
                    当前草稿结构完整，可以保存为新版本。
                  </div>
                )}

                {draftWarnings.length > 0 ? (
                  <div className="rounded-2xl border border-warning-border bg-warning-bg px-3 py-3 text-sm text-warning-fg">
                    <p className="font-medium">保存前建议再确认这些风险：</p>
                    <div className="mt-2 space-y-1">
                      {draftWarnings.slice(0, 4).map((message) => (
                        <p key={message}>{message}</p>
                      ))}
                      {draftWarnings.length > 4 ? (
                        <p>还有 {draftWarnings.length - 4} 项未展示。</p>
                      ) : null}
                    </div>
                  </div>
                ) : null}

                {error ? (
                  <div className="rounded-2xl border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
                    {error}
                  </div>
                ) : null}

                <div className="flex gap-2">
                  <Button className="flex-1" onClick={handleSave} disabled={saveDisabled}>
                    {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
                    {isEditMode ? "保存版本" : "保存并创建"}
                  </Button>
                  {isEditMode ? (
                    <Button
                      variant="outline"
                      className="flex-1"
                      onClick={handlePublish}
                      disabled={publishDisabled}
                    >
                      {publishing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
                      发布
                    </Button>
                  ) : null}
                </div>

                {isEditMode && hasUnsavedDraftChanges && selectedVersion ? (
                  <Button
                    variant="ghost"
                    className="w-full"
                    onClick={requestRevertDraft}
                  >
                    <Eraser className="h-4 w-4" />
                    还原到 {selectedVersion.version_label}
                  </Button>
                ) : null}

                {isEditMode && publishBlockedByUnsavedChanges ? (
                  <div className="rounded-2xl border border-warning-border bg-warning-bg px-3 py-3 text-sm text-warning-fg">
                    当前编辑区还有未保存的 workflow 修改。请先保存成新版本，再发布你刚保存的版本，避免误把旧版本当成当前草稿发布出去。
                  </div>
                ) : null}
              </div>
            </PageSectionCard>

            <div data-workflow-section-id="catalog">
              <PageSectionCard
              title="可编排子 Skill"
              description="目录由后端 available-for-workflow 接口提供，和运行时 eligibility 保持一致。既可以直接添加，也可以拖到上面的画布插入点。"
            >
              <div className="space-y-4 px-6 py-5">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    className="pl-9"
                    value={catalogQuery}
                    onChange={(event) => setCatalogQuery(event.target.value)}
                    placeholder="搜索子 Skill 名称、code 或用途"
                  />
                  {catalogQuery ? (
                    <Button
                      variant="ghost"
                      size="icon"
                      className="absolute right-1 top-1/2 h-7 w-7 -translate-y-1/2"
                      onClick={() => setCatalogQuery("")}
                      title="清空搜索"
                      aria-label="清空搜索"
                    >
                      <X className="h-3.5 w-3.5" />
                    </Button>
                  ) : null}
                </div>

                {catalogScope === "user" ? (
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <label className="text-xs font-medium text-muted-foreground">目录过滤</label>
                      <div className="flex items-center gap-2">
                        <span className="text-xs text-muted-foreground">
                          当前结果 {filteredCatalog.length} 项
                        </span>
                        {(catalogQuery || catalogVisibilityFilter !== "all" || catalogUsageFilter !== "all") ? (
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => {
                              setCatalogQuery("");
                              setCatalogVisibilityFilter("all");
                              setCatalogUsageFilter("all");
                            }}
                          >
                            重置筛选
                          </Button>
                        ) : null}
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {([
                        ["all", `全部 ${catalogCounts.all}`],
                        ["user", `个人 ${catalogCounts.user}`],
                        ["system", `系统 ${catalogCounts.system}`],
                      ] as const).map(([value, label]) => (
                        <Button
                          key={value}
                          type="button"
                          variant={catalogVisibilityFilter === value ? "secondary" : "outline"}
                          size="sm"
                          onClick={() => setCatalogVisibilityFilter(value)}
                        >
                          {label}
                        </Button>
                      ))}
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {([
                        ["all", `全部 ${catalogUsageCounts.all}`],
                        ["used", `已使用 ${catalogUsageCounts.used}`],
                        ["unused", `未使用 ${catalogUsageCounts.unused}`],
                      ] as const).map(([value, label]) => (
                        <Button
                          key={value}
                          type="button"
                          variant={catalogUsageFilter === value ? "secondary" : "outline"}
                          size="sm"
                          onClick={() => setCatalogUsageFilter(value)}
                        >
                          {label}
                        </Button>
                      ))}
                    </div>
                  </div>
                ) : (
                  <div className="flex items-center justify-between text-xs text-muted-foreground">
                    <span>当前结果 {filteredCatalog.length} 项</span>
                    <span>系统目录</span>
                  </div>
                )}

                <div className="space-y-2">
                  <label className="text-xs font-medium text-muted-foreground">添加位置</label>
                  <Select
                    value={effectiveCatalogInsertTarget}
                    onValueChange={(value) => setCatalogInsertTarget(value as WorkflowInsertTarget)}
                    disabled={!conditionDraft}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="main">主流程</SelectItem>
                      {conditionDraft ? <SelectItem value="yes">YES 分支</SelectItem> : null}
                      {conditionDraft ? <SelectItem value="no">NO 分支</SelectItem> : null}
                    </SelectContent>
                  </Select>
                  <p className="text-xs leading-5 text-muted-foreground">
                    {conditionDraft
                      ? "当前目录会把选中的子 Skill 直接追加到所选分支的末尾。"
                      : "还没有条件分支时，目录里的子 Skill 会默认追加到主流程。"}
                  </p>
                </div>

                {catalogLoading ? (
                  <div className="flex items-center justify-center py-8 text-sm text-muted-foreground">
                    <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                    正在加载可编排技能...
                  </div>
                ) : null}

                {!catalogLoading && filteredCatalog.length === 0 ? (
                  <div className="rounded-2xl border border-dashed border-border/80 bg-muted/10 px-4 py-8 text-center text-sm text-muted-foreground">
                    当前范围内没有可编排的子 Skill。
                  </div>
                ) : null}

                <div className="space-y-3">
                  {filteredCatalog.map((item) => (
                    <Card
                      key={item.skill_id}
                      className="cursor-grab border-border/70 active:cursor-grabbing"
                      draggable
                      onDragStart={(event) => beginCatalogDrag(event, item)}
                      onDragEnd={endCatalogDrag}
                    >
                      <CardHeader className="pb-3">
                        <div className="flex items-start gap-3">
                          <div className="min-w-0 flex-1">
                            <CardTitle className="truncate text-sm">{item.skill_name}</CardTitle>
                            <p className="mt-1 truncate text-xs text-muted-foreground">
                              {item.skill_code} · latest {item.latest_version_label}
                            </p>
                          </div>
                          <div className="flex flex-col items-end gap-2">
                            <Badge variant={item.visibility_scope === "system" ? "info" : "secondary"}>
                              {item.visibility_scope === "system" ? "系统" : "个人"}
                            </Badge>
                            {usedSkillCounts[item.skill_id] ? (
                              <Badge variant="outline">已用 {usedSkillCounts[item.skill_id]} 次</Badge>
                            ) : null}
                            <Badge variant="outline">可拖到画布</Badge>
                          </div>
                        </div>
                      </CardHeader>
                      <CardContent className="space-y-3 pt-0">
                        <p className="line-clamp-3 text-sm text-muted-foreground">
                          {item.clinical_intent || "未填写用途说明"}
                        </p>
                        <Button
                          variant="outline"
                          size="sm"
                          className="w-full"
                          onClick={() => addCatalogSkill(item)}
                        >
                          <Plus className="h-3.5 w-3.5" />
                          添加到{catalogTargetLabel}
                        </Button>
                      </CardContent>
                    </Card>
                  ))}
                </div>
              </div>
              </PageSectionCard>
            </div>

            <PageSectionCard
              title="结构预览"
              description="先看可读的流程走向，再对照底层 DSL，方便核对主流程与条件分支。"
            >
              <div className="space-y-4 px-6 py-5">
                <WorkflowStructurePreview steps={steps} condition={conditionDraft} />
                <Separator />
                <Textarea
                  className="min-h-[260px] font-mono text-xs"
                  value={rawWorkflowPreview}
                  readOnly
                />
              </div>
            </PageSectionCard>
          </div>
        </section>
      </Main>
      <AlertDialog
        open={versionSwitchConfirmOpen}
        onOpenChange={(open) => {
          setVersionSwitchConfirmOpen(open);
          if (!open) {
            setPendingVersionId(null);
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>切换版本会丢失当前未保存的编排修改</AlertDialogTitle>
            <AlertDialogDescription>
              {pendingVersion
                ? `当前草稿里还有未保存的 workflow 改动。继续切到 ${pendingVersion.version_label} 后，当前编辑区的修改会被放弃。`
                : "当前草稿里还有未保存的 workflow 改动，继续切换会放弃这些修改。"}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>继续留在当前版本</AlertDialogCancel>
            <AlertDialogAction onClick={confirmVersionSwitch}>放弃修改并切换</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog
        open={leaveConfirmOpen}
        onOpenChange={(open) => {
          setLeaveConfirmOpen(open);
          if (!open) {
            leaveIntentRef.current = null;
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>离开编辑器会丢失当前未保存的 workflow 修改</AlertDialogTitle>
            <AlertDialogDescription>
              当前草稿里还有未保存的改动。如果现在返回 Skill Studio，这些修改不会自动保留。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>继续留在这里</AlertDialogCancel>
            <AlertDialogAction onClick={confirmLeaveEditor}>放弃修改并离开</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog
        open={destructiveConfirmOpen}
        onOpenChange={(open) => {
          setDestructiveConfirmOpen(open);
          if (!open) {
            setPendingDestructiveAction(null);
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {pendingDestructiveAction?.kind === "reset-main-step" || pendingDestructiveAction?.kind === "reset-branch-step"
                ? "确认清空当前步骤配置"
                : pendingDestructiveAction?.kind === "move-main-step"
                  || pendingDestructiveAction?.kind === "move-main-step-to-branch"
                  || pendingDestructiveAction?.kind === "move-branch-step"
                  || pendingDestructiveAction?.kind === "move-branch-step-to-main"
                  || pendingDestructiveAction?.kind === "move-branch-step-to-branch"
                  ? "确认移动当前步骤"
                : pendingDestructiveAction?.kind === "clear-branch"
                  ? "确认清空当前分支"
                  : pendingDestructiveAction?.kind === "revert-draft"
                    ? "确认还原到已保存版本"
                  : "确认删除当前编排内容"}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {pendingDestructiveAction?.kind === "delete-main-step"
                ? `${`即将删除 ${pendingDestructiveAction.label}。这个步骤里已经有已选子 Skill 或输入配置，删除后不会自动恢复。`}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                : pendingDestructiveAction?.kind === "move-main-step"
                  ? `${`即将调整 ${pendingDestructiveAction.label} 在主流程里的顺序。`}${destructiveSelfReferenceRisk ? ` ${destructiveSelfReferenceRisk}` : ""}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                : pendingDestructiveAction?.kind === "delete-branch-step"
                  ? `${`即将删除 ${pendingDestructiveAction.label}。这个分支步骤里的子 Skill 和输入配置会一起被移除。`}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                  : pendingDestructiveAction?.kind === "delete-condition"
                    ? `即将删除当前条件分支，YES 分支 ${pendingDestructiveAction.yesCount} 步、NO 分支 ${pendingDestructiveAction.noCount} 步都会一起被移除。`
                    : pendingDestructiveAction?.kind === "move-main-step-to-branch"
                      ? `${`即将把 ${pendingDestructiveAction.label} 移到 ${pendingDestructiveAction.branch === "yes" ? "YES" : "NO"} 分支末尾。`}${destructiveSelfReferenceRisk ? ` ${destructiveSelfReferenceRisk}` : ""}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                      : pendingDestructiveAction?.kind === "move-branch-step"
                        ? `${`即将调整 ${pendingDestructiveAction.label} 在当前分支里的顺序。`}${destructiveSelfReferenceRisk ? ` ${destructiveSelfReferenceRisk}` : ""}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                        : pendingDestructiveAction?.kind === "move-branch-step-to-main"
                          ? `${`即将把 ${pendingDestructiveAction.label} 送回主流程末尾。`}${destructiveSelfReferenceRisk ? ` ${destructiveSelfReferenceRisk}` : ""}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                      : pendingDestructiveAction?.kind === "move-branch-step-to-branch"
                        ? `${`即将把 ${pendingDestructiveAction.label} 移到 ${pendingDestructiveAction.fromBranch === "yes" ? "NO" : "YES"} 分支末尾。`}${destructiveSelfReferenceRisk ? ` ${destructiveSelfReferenceRisk}` : ""}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                    : pendingDestructiveAction?.kind === "reset-main-step" || pendingDestructiveAction?.kind === "reset-branch-step"
                      ? `${`即将清空 ${pendingDestructiveAction.label} 的子 Skill 和输入配置，但会保留这个步骤位置，方便你继续重配。`}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                      : pendingDestructiveAction?.kind === "clear-branch"
                        ? `即将清空 ${pendingDestructiveAction.branch === "yes" ? "YES" : "NO"} 分支，分支里的 ${pendingDestructiveAction.stepCount} 个步骤都会被移除。`
                        : pendingDestructiveAction?.kind === "revert-draft"
                          ? `即将放弃当前未保存的 workflow 草稿修改，并恢复到 ${pendingDestructiveAction.versionLabel} 的已保存内容。`
                        : "即将删除当前编排内容，删除后不会自动恢复。"}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={confirmDestructiveAction}>
              {pendingDestructiveAction?.kind === "reset-main-step" || pendingDestructiveAction?.kind === "reset-branch-step"
                ? "确认清空"
                : pendingDestructiveAction?.kind === "move-main-step"
                  || pendingDestructiveAction?.kind === "move-main-step-to-branch"
                  || pendingDestructiveAction?.kind === "move-branch-step"
                  || pendingDestructiveAction?.kind === "move-branch-step-to-main"
                  || pendingDestructiveAction?.kind === "move-branch-step-to-branch"
                  ? "确认移动"
                : pendingDestructiveAction?.kind === "clear-branch"
                  ? "确认清空分支"
                  : pendingDestructiveAction?.kind === "revert-draft"
                    ? "确认还原"
                  : "确认删除"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

export default WorkflowEditorPage;
