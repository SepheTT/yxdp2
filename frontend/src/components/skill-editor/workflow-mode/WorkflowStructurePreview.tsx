"use client";

import { ArrowDown, ArrowRight, GitBranch } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";

type WorkflowStructurePreviewProps = {
  steps: WorkflowStepDraft[];
  condition: WorkflowConditionDraft | null;
};

type PreviewTone = "neutral" | "accent" | "success";

function getConditionSummary(condition: WorkflowConditionDraft): string {
  if (condition.conditionType === "is_success") {
    return "按上一主流程节点的成功/失败分流";
  }
  if (condition.conditionType === "contains") {
    return condition.conditionValue.trim()
      ? `输出包含 “${condition.conditionValue.trim()}”`
      : "输出包含指定文本";
  }
  return condition.conditionValue.trim()
    ? `输出不包含 “${condition.conditionValue.trim()}”`
    : "输出不包含指定文本";
}

function getInputModeLabel(step: WorkflowStepDraft): string {
  return step.inputMode === "template" ? "模板输入" : "沿用上一步全文输出";
}

function PreviewNode({
  title,
  subtitle,
  tone = "neutral",
}: {
  title: string;
  subtitle?: string;
  tone?: PreviewTone;
}) {
  const toneClass = tone === "accent"
    ? "border-info/40 bg-info/5"
    : tone === "success"
      ? "border-success-border/60 bg-success-bg/60"
      : "border-border-faint bg-background";

  return (
    <div className={`min-w-[152px] rounded-lg border px-4 py-3 shadow-sm ${toneClass}`}>
      <div className="text-sm font-semibold text-foreground">{title}</div>
      {subtitle ? <div className="mt-1 text-xs leading-5 text-muted-foreground">{subtitle}</div> : null}
    </div>
  );
}

function FlowArrow() {
  return <ArrowRight className="h-4 w-4 shrink-0 text-muted-foreground" />;
}

function BranchLane({
  label,
  steps,
  tone,
}: {
  label: "YES" | "NO";
  steps: WorkflowStepDraft[];
  tone: PreviewTone;
}) {
  return (
    <div className="rounded-xl border border-border-faint bg-secondary px-4 py-4">
      <div className="flex items-center gap-2">
        <Badge variant={label === "YES" ? "success" : "secondary"}>{label} 分支</Badge>
        <span className="text-xs text-muted-foreground">
          {steps.length > 0 ? `${steps.length} 步` : "命中后直接结束"}
        </span>
      </div>

      <div className="mt-4 space-y-3">
        {steps.length === 0 ? (
          <PreviewNode title="End" subtitle="当前分支为空，命中后直接结束" tone={tone} />
        ) : (
          steps.map((step, index) => (
            <div key={step.nodeId} className="space-y-3">
              {index > 0 ? <ArrowDown className="mx-auto h-4 w-4 text-muted-foreground" /> : null}
              <PreviewNode
                title={`${label}.${index + 1} ${step.skillName || "未选择子 Skill"}`}
                subtitle={getInputModeLabel(step)}
                tone={tone}
              />
            </div>
          ))
        )}

        {steps.length > 0 ? (
          <>
            <ArrowDown className="mx-auto h-4 w-4 text-muted-foreground" />
            <PreviewNode title="End" subtitle="该分支执行完成后结束" tone={tone} />
          </>
        ) : null}
      </div>
    </div>
  );
}

export function WorkflowStructurePreview({
  steps,
  condition,
}: WorkflowStructurePreviewProps) {
  const hasAnyContent = steps.length > 0 || Boolean(condition);

  if (!hasAnyContent) {
    return (
      <div className="rounded-xl border border-dashed border-border-faint bg-secondary px-5 py-8 text-center">
        <div className="text-sm font-medium text-foreground">预览会随着编排实时更新</div>
        <div className="mt-2 text-sm leading-6 text-muted-foreground">
          先添加主流程步骤，后面就能在这里看到完整的 workflow 走向。
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="overflow-x-auto rounded-xl border border-border-faint bg-secondary px-4 py-4">
        <div className="flex min-w-max flex-wrap items-center gap-3">
          <PreviewNode title="Start" subtitle="用户输入从这里进入 workflow" />
          <FlowArrow />
          {steps.length > 0 ? (
            steps.map((step, index) => (
              <div key={step.nodeId} className="flex items-center gap-3">
                <PreviewNode
                  title={`${index + 1}. ${step.skillName || "未选择子 Skill"}`}
                  subtitle={getInputModeLabel(step)}
                />
                <FlowArrow />
              </div>
            ))
          ) : (
            <>
              <PreviewNode title="主流程待补充" subtitle="先添加至少一个主流程步骤" />
              <FlowArrow />
            </>
          )}
          {condition ? (
            <PreviewNode
              title="Condition"
              subtitle={getConditionSummary(condition)}
              tone="accent"
            />
          ) : (
            <PreviewNode title="End" subtitle="当前主流程执行完成后结束" />
          )}
        </div>
      </div>

      {condition ? (
        <div className="rounded-xl border border-info/30 bg-info/5 px-4 py-4">
          <div className="mb-4 flex items-center gap-2 text-sm font-medium text-foreground">
            <GitBranch className="h-4 w-4 text-info" />
            条件分支预览
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            <BranchLane label="YES" steps={condition.yesSteps} tone="success" />
            <BranchLane label="NO" steps={condition.noSteps} tone="accent" />
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default WorkflowStructurePreview;
