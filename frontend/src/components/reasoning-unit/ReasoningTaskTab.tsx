"use client";

import React from "react";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import type { ReasoningUnit } from "./types";

type Props = {
  unit: ReasoningUnit;
  onChange: (updates: Partial<ReasoningUnit>) => void;
};

const DEFAULT_SYSTEM_TEMPLATES: Record<string, string> = {
  review: "你是一名资深临床药师，具备循证药学评价能力。你需要基于病历资料和参考文献，对指定的检查点逐项进行专业判断。每项判断必须引用病历原文作为依据，不得编造病历中不存在的信息。",
  summary: "你是一名资深临床药师。你需要基于病历资料，按照指定结构生成药学相关总结文档。内容必须基于病历实际记录，不得编造。",
  education: "你是一名资深临床药师，擅长患者用药教育。你需要基于患者的实际用药情况，生成通俗易懂的用药指导内容。",
};

export function ReasoningTaskTab({ unit, onChange }: Props) {
  const defaultTemplate = DEFAULT_SYSTEM_TEMPLATES[unit.unit_type] || DEFAULT_SYSTEM_TEMPLATES.review;

  return (
    <div className="space-y-4 p-3">
      {/* System template — read-only */}
      <div className="space-y-1.5">
        <div className="flex items-center gap-2">
          <Label className="text-xs">系统默认模板</Label>
          <Badge variant="secondary" className="text-[10px]">只读</Badge>
        </div>
        <div className="rounded-md border border-faint bg-secondary px-3 py-2 text-xs text-muted-foreground leading-relaxed">
          {unit.system_template || defaultTemplate}
        </div>
      </div>

      {/* Task template — editable */}
      <div className="space-y-1.5">
        <Label htmlFor={`task-${unit.unit_id}`} className="text-xs">任务说明</Label>
        <p className="text-[10px] text-muted-foreground">描述这个审查单元的具体目标和要求</p>
        <Textarea
          id={`task-${unit.unit_id}`}
          value={unit.task_template}
          onChange={(e) => onChange({ task_template: e.target.value })}
          placeholder={unit.unit_type === "review"
            ? "例：评估患者的抗栓治疗方案是否符合指南推荐，对每个检查点逐项判断..."
            : unit.unit_type === "summary"
              ? "例：汇总患者住院期间的用药调整记录，按时间线整理..."
              : "例：为患者生成个性化的出院用药指导..."}
          rows={4}
          className="text-sm resize-y"
        />
      </div>

      {/* Policy notes — editable */}
      <div className="space-y-1.5">
        <Label htmlFor={`policy-${unit.unit_id}`} className="text-xs">补充规则</Label>
        <p className="text-[10px] text-muted-foreground">本院、本科室或个人的特殊判断规则（可选）</p>
        <Textarea
          id={`policy-${unit.unit_id}`}
          value={unit.policy_notes}
          onChange={(e) => onChange({ policy_notes: e.target.value })}
          placeholder="例：我院对80岁以上患者使用华法林，INR目标放宽到1.8-2.5..."
          rows={3}
          className="text-sm resize-y"
        />
      </div>
    </div>
  );
}
