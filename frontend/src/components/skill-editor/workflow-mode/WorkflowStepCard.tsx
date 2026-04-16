"use client";

import { useState } from "react";
import { Copy, Info, MoreHorizontal, Plus, Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { WorkflowAvailableSkill } from "@/lib/api";
import type { WorkflowStepDraft } from "./workflow-definition";
import type { WorkflowReferenceConsumer } from "./workflow-reference-analysis";
import type { WorkflowTemplateReferenceOption } from "./workflow-editor-types";

export type WorkflowCardActionItem = {
  key: string;
  label: string;
  onClick: () => void;
  disabled?: boolean;
  tone?: "default" | "danger";
};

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
  overflowActions?: WorkflowCardActionItem[];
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

function getInputModeLabel(mode: WorkflowStepDraft["inputMode"]): string {
  if (mode === "template") {
    return "按模板组织内容";
  }
  return "直接使用上一步结果";
}

function getStepStatusSummary(options: {
  hasErrors: boolean;
  errors: string[];
  hasWarnings: boolean;
  warnings: string[];
  missingFromCatalog: boolean;
}): { label: string; variant: "danger" | "warning" } | null {
  const { hasErrors, errors, hasWarnings, warnings, missingFromCatalog } = options;
  if (hasErrors) {
    return { label: `待补齐 ${errors.length}`, variant: "danger" };
  }
  if (hasWarnings) {
    return { label: `提醒 ${warnings.length}`, variant: "warning" };
  }
  if (missingFromCatalog) {
    return { label: "不可用", variant: "warning" };
  }
  return null;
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
      <SelectTrigger className="h-8 w-full text-xs">
        <SelectValue placeholder="插入上一步结果或字段" />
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
  overflowActions,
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
  const statusSummary = getStepStatusSummary({
    hasErrors,
    errors,
    hasWarnings,
    warnings,
    missingFromCatalog,
  });
  const directReferenceSummary = formatReferenceConsumerPreview(directReferenceConsumers);
  const outputKeyReferenceSummary = formatReferenceConsumerPreview(outputKeyConsumers);
  const cardClassName = hasErrors
    ? "border-danger-border/70 bg-card shadow-sm"
    : hasWarnings
      ? "border-warning-border/70 bg-card shadow-sm"
      : "border-border-faint bg-card shadow-sm";

  const defaultOverflowItems: WorkflowCardActionItem[] = [
    { key: "reset", label: "清空配置", onClick: onReset },
    { key: "move-up", label: "上移", onClick: () => onMove(-1), disabled: index === 0 },
    { key: "move-down", label: "下移", onClick: () => onMove(1), disabled: index === total - 1 },
  ];
  const allOverflowItems = overflowActions
    ? [...defaultOverflowItems, ...overflowActions]
    : defaultOverflowItems;

  return (
    <Card className={cardClassName}>
      <CardHeader className="pb-1.5">
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="outline" className="h-5 rounded-md border-border-faint px-2 text-[10px] text-muted-foreground">
                {label}
              </Badge>
              {step.outputKey.trim() ? (
                <Badge variant="outline" className="h-5 rounded-md border-border-faint px-2 text-[10px] text-muted-foreground">
                  结果 {step.outputKey.trim()}
                </Badge>
              ) : null}
              {statusSummary ? (
                <Badge variant={statusSummary.variant} className="h-5 rounded-md px-2 text-[10px]">
                  {statusSummary.label}
                </Badge>
              ) : null}
            </div>

            <div className="min-w-0 space-y-1">
              <div className="truncate text-sm font-semibold leading-5 text-foreground">
                {step.skillName || "未选择子技能"}
              </div>
              <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                <span className="truncate leading-5">
                  {skillOption
                    ? `${skillOption.skill_code} · 最新 ${skillOption.latest_version_label || "-"}`
                    : "选择后会显示技能代码、版本和用途说明。"}
                </span>
                {skillOption?.clinical_intent ? (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <button type="button" className="inline-flex shrink-0 items-center gap-1 rounded-md border border-border-faint bg-secondary/80 px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground transition-colors hover:bg-secondary">
                        <Info className="h-3 w-3" />
                        用途
                      </button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom" align="start" className="max-w-[360px]">
                      <p className="text-xs leading-5">{skillOption.clinical_intent}</p>
                    </TooltipContent>
                  </Tooltip>
                ) : null}
              </div>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1 rounded-lg border border-border-faint bg-secondary/70 p-0.5">
            {detailLevel === "quick" && onOpenFullDetail ? (
              <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={onOpenFullDetail}>
                完整编辑
              </Button>
            ) : null}
            <Button variant="ghost" size="icon" className="h-7 w-7" onClick={onInsertAfter} title="插入">
              <Plus className="h-3.5 w-3.5" />
            </Button>
            <Button variant="ghost" size="icon" className="h-7 w-7" onClick={onDuplicate} title="复制">
              <Copy className="h-3.5 w-3.5" />
            </Button>
            <Button variant="ghost" size="icon" className="h-7 w-7 text-danger-fg hover:text-danger-fg" onClick={onRemove} title="删除">
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" className="h-7 w-7">
                  <MoreHorizontal className="h-3.5 w-3.5" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                {allOverflowItems.map((item, i) => (
                  <DropdownMenuItem
                    key={item.key}
                    disabled={item.disabled}
                    className={item.tone === "danger" ? "text-danger-fg focus:text-danger-fg" : ""}
                    onSelect={item.onClick}
                  >
                    {item.label}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground">子技能</label>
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
            <SelectTrigger className="h-9 text-sm">
              <SelectValue placeholder="选择一个可编排的技能" />
            </SelectTrigger>
            <SelectContent>
              {skillOptions.map((item) => (
                <SelectItem key={item.skill_id} value={item.skill_id}>
                  {item.skill_name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground">内容来源</label>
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
            <SelectTrigger className="h-9 text-sm">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="prev_output">直接使用上一步结果</SelectItem>
              <SelectItem value="template">按模板组织内容</SelectItem>
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground">结果标识（可选）</label>
          <Input
            className="h-9 text-sm"
            value={step.outputKey}
            onChange={(event) => onUpdate({ outputKey: event.target.value })}
            placeholder="例如：case_summary"
          />
          <p className="text-xs text-muted-foreground">
            后续步骤可以用 <code className="rounded bg-muted px-1 py-0.5 text-[11px]">{"{{vars.case_summary}}"}</code> 引用这一步的结果。
          </p>
        {step.outputKey.trim() && outputKeyConsumers.length > 0 ? (
            <div className="rounded-lg border border-info-border bg-info-bg/20 px-3 py-2 text-xs leading-5 text-info-fg">
              结果标识 <code className="rounded bg-background px-1 py-0.5 text-[11px]">{step.outputKey.trim()}</code>
              {" "}已被 {outputKeyConsumers.length} 处引用：{outputKeyReferenceSummary}
            </div>
          ) : null}
        </div>

        {step.inputMode === "template" && detailLevel === "full" ? (
          <div className="space-y-2">
            <label className="text-xs font-medium text-muted-foreground">内容模板</label>
            <Textarea
              className="text-sm"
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
                className="h-7 text-xs"
                onClick={() => onUpdate({ inputTemplate: appendPrevOutputToken(step.inputTemplate) })}
              >
                <Plus className="h-3 w-3" />
                {"{{prev_output}}"}
              </Button>
              {!step.inputTemplate.trim() ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-7 text-xs"
                  onClick={() => onUpdate({ inputTemplate: DEFAULT_STEP_TEMPLATE })}
                >
                  <Copy className="h-3 w-3" />
                  推荐模板
                </Button>
              ) : null}
            </div>
            <TemplateReferenceInsertMenu
              options={templateReferenceOptions}
              onInsert={(token) => onUpdate({ inputTemplate: appendTemplateToken(step.inputTemplate, token) })}
            />
            {advancedReferenceCount > 0 ? (
              <div className="rounded-lg border border-info-border bg-info-bg/20 px-3 py-2 text-xs leading-5 text-info-fg">
                当前模板使用了 {advancedReferenceCount} 个上游结果或字段。
              </div>
            ) : null}
          </div>
        ) : null}

        {step.inputMode === "template" && detailLevel === "quick" ? (
          <div className="space-y-2">
            <label className="text-xs font-medium text-muted-foreground">模板摘要</label>
            <div className="rounded-xl border border-border-faint bg-secondary px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">{getInputModeLabel(step.inputMode)}</Badge>
                {advancedReferenceCount > 0 ? (
                  <Badge variant="info">引用 {advancedReferenceCount}</Badge>
                ) : null}
              </div>
              <pre className="mt-2 whitespace-pre-wrap text-xs leading-5 text-foreground">
                {clipTemplatePreview(step.inputTemplate || DEFAULT_STEP_TEMPLATE)}
              </pre>
            </div>
          </div>
        ) : null}

        {directReferenceConsumers.length > 0 ? (
          <div className="rounded-lg border border-info-border bg-info-bg/20 px-3 py-2 text-xs leading-5 text-info-fg">
            后续 {directReferenceConsumers.length} 步依赖当前结果：{directReferenceSummary}
          </div>
        ) : null}

        {hasErrors ? (
          <div className="rounded-lg border border-danger-border bg-danger-bg/80 px-3 py-2 text-xs leading-5 text-danger-fg">
            {errors.map((message) => (
              <p key={message}>{message}</p>
            ))}
          </div>
        ) : null}

        {hasWarnings ? (
          <div className="rounded-lg border border-warning-border bg-warning-bg/80 px-3 py-2 text-xs leading-5 text-warning-fg">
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
