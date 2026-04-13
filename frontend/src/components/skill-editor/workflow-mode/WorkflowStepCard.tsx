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
      <SelectTrigger className="h-8 w-full">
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
  const directReferenceSummary = formatReferenceConsumerPreview(directReferenceConsumers);
  const outputKeyReferenceSummary = formatReferenceConsumerPreview(outputKeyConsumers);
  const cardClassName = hasErrors
    ? "border-danger-border bg-danger-bg/20 shadow-sm"
    : hasWarnings
      ? "border-warning-border bg-warning-bg/20 shadow-sm"
      : "border-border-faint shadow-sm";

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
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline">{label}</Badge>
          {step.skillName ? <Badge variant="secondary">{step.skillName}</Badge> : null}
          {step.outputKey.trim() ? <Badge variant="outline">变量 {step.outputKey.trim()}</Badge> : null}
          {missingFromCatalog ? <Badge variant="warning">不可用</Badge> : null}
          {hasErrors ? <Badge variant="danger">{errors.length}</Badge> : null}
          {hasWarnings ? <Badge variant="warning">{warnings.length}</Badge> : null}
          <div className="ml-auto flex items-center gap-1">
            {detailLevel === "quick" && onOpenFullDetail ? (
              <Button variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={onOpenFullDetail}>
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
      <CardContent className="space-y-4">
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
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <span className="truncate">
              {skillOption
                ? `${skillOption.skill_code} · latest ${skillOption.latest_version_label || "-"}`
                : "选择后会显示最新发布版本和用途说明。"}
            </span>
            {skillOption?.clinical_intent ? (
              <Tooltip>
                <TooltipTrigger asChild>
                  <button type="button" className="inline-flex shrink-0 items-center gap-1 rounded-md border border-border-faint bg-secondary px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground transition-colors hover:bg-secondary">
                    <Info className="h-3 w-3" />
                    详情
                  </button>
                </TooltipTrigger>
                <TooltipContent side="bottom" align="start" className="max-w-[360px]">
                  <p className="text-xs leading-5">{skillOption.clinical_intent}</p>
                </TooltipContent>
              </Tooltip>
            ) : null}
          </div>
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
        </div>

        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground">输出变量名（可选）</label>
          <Input
            value={step.outputKey}
            onChange={(event) => onUpdate({ outputKey: event.target.value })}
            placeholder="例如：summary_json"
          />
          <p className="text-xs text-muted-foreground">
            后续步骤可用 <code className="rounded bg-muted px-1 py-0.5 text-[11px]">{"{{vars.summary_json}}"}</code> 引用。
          </p>
          {step.outputKey.trim() && outputKeyConsumers.length > 0 ? (
            <div className="rounded-xl border border-info-border bg-info-bg/25 px-3 py-2 text-xs leading-5 text-info-fg">
              变量 <code className="rounded bg-background px-1 py-0.5 text-[11px]">{step.outputKey.trim()}</code>
              {" "}已被 {outputKeyConsumers.length} 处引用：{outputKeyReferenceSummary}
            </div>
          ) : null}
        </div>

        {step.inputMode === "template" && detailLevel === "full" ? (
          <div className="space-y-2">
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
              <div className="rounded-xl border border-info-border bg-info-bg/25 px-3 py-2 text-xs leading-5 text-info-fg">
                当前模板引用了 {advancedReferenceCount} 个上游变量/字段。
              </div>
            ) : null}
          </div>
        ) : null}

        {step.inputMode === "template" && detailLevel === "quick" ? (
          <div className="space-y-2">
            <label className="text-xs font-medium text-muted-foreground">输入模板摘要</label>
            <div className="rounded-xl border border-border-faint bg-secondary px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">模板模式</Badge>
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
          <div className="rounded-xl border border-info-border bg-info-bg/25 px-3 py-2 text-xs leading-5 text-info-fg">
            后续 {directReferenceConsumers.length} 步依赖当前输出：{directReferenceSummary}
          </div>
        ) : null}

        {hasErrors ? (
          <div className="rounded-xl border border-danger-border bg-danger-bg px-3 py-2 text-xs leading-5 text-danger-fg">
            {errors.map((message) => (
              <p key={message}>{message}</p>
            ))}
          </div>
        ) : null}

        {hasWarnings ? (
          <div className="rounded-xl border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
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
