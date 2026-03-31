"use client";

import { useState, type ReactNode } from "react";
import { ArrowDown, ArrowUp, Copy, Eraser, Plus, X } from "lucide-react";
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
import { Textarea } from "@/components/ui/textarea";
import type { WorkflowAvailableSkill } from "@/lib/api";
import type { WorkflowStepDraft } from "./workflow-definition";
import type { WorkflowReferenceConsumer } from "./workflow-reference-analysis";
import type { WorkflowTemplateReferenceOption } from "./workflow-editor-types";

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
  detailLevel?: "quick" | "full";
  onOpenFullDetail?: () => void;
  headerActions?: ReactNode;
  onUpdate: (patch: Partial<WorkflowStepDraft>) => void;
  onInsertAfter: () => void;
  onDuplicate: () => void;
  onReset: () => void;
  onMove: (direction: -1 | 1) => void;
  onRemove: () => void;
};

const DEFAULT_STEP_TEMPLATE = "请基于以下内容继续处理：\n{{prev_output}}";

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

function appendPrevOutputToken(template: string): string {
  return appendTemplateToken(template, "{{prev_output}}");
}

function clipTemplatePreview(template: string, limit = 240): string {
  const text = template.trim();
  if (!text) {
    return "";
  }
  if (text.length <= limit) {
    return text;
  }
  return `${text.slice(0, limit)}...`;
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

export function WorkflowStepCard({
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
  detailLevel = "full",
  onOpenFullDetail,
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
              {detailLevel === "quick" && onOpenFullDetail ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={onOpenFullDetail}
                >
                  展开完整编辑
                </Button>
              ) : null}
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

        {step.inputMode === "template" && detailLevel === "full" ? (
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

        {step.inputMode === "template" && detailLevel === "quick" ? (
          <div className="space-y-2 lg:col-span-2">
            <label className="text-xs font-medium text-muted-foreground">输入模板摘要</label>
            <div className="rounded-2xl border border-border/70 bg-muted/15 px-3 py-3">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">模板模式</Badge>
                {advancedReferenceCount > 0 ? (
                  <Badge variant="info">引用 {advancedReferenceCount}</Badge>
                ) : null}
              </div>
              <pre className="mt-3 whitespace-pre-wrap text-xs leading-5 text-foreground">
                {clipTemplatePreview(step.inputTemplate || DEFAULT_STEP_TEMPLATE)}
              </pre>
              <p className="mt-3 text-xs leading-5 text-muted-foreground">
                完整模板编辑、变量引用插入和高级依赖分析已收进完整编辑抽屉，避免右侧 quick edit 过长。
              </p>
            </div>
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

export default WorkflowStepCard;
