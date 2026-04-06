"use client";

import React from "react";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import type { ReasoningUnit, CompletionPolicy } from "./types";

type Props = {
  unit: ReasoningUnit;
  onChange: (updates: Partial<ReasoningUnit>) => void;
};

export function ReasoningCompletionTab({ unit, onChange }: Props) {
  const policy = unit.completion_policy;

  const updatePolicy = (updates: Partial<CompletionPolicy>) => {
    onChange({ completion_policy: { ...policy, ...updates } });
  };

  if (unit.unit_type === "review") {
    return (
      <div className="p-3 space-y-4">
        <div className="flex items-center justify-between">
          <div>
            <Label className="text-xs">所有检查点必须回答</Label>
            <p className="text-[10px] text-muted-foreground">每个检查点都必须给出 pass/fail/na 判定</p>
          </div>
          <Switch checked={policy.all_checkpoints_required}
            onCheckedChange={(v) => updatePolicy({ all_checkpoints_required: v })} />
        </div>

        <div className="flex items-center justify-between">
          <div>
            <Label className="text-xs">允许"信息不足"判定</Label>
            <p className="text-[10px] text-muted-foreground">当病历信息不够时，允许标记为信息不足而非强制判断</p>
          </div>
          <Switch checked={policy.allow_insufficient_info}
            onCheckedChange={(v) => updatePolicy({ allow_insufficient_info: v })} />
        </div>

        <div className="space-y-1.5">
          <Label className="text-xs">缺失证据时的处理</Label>
          <select className="h-8 w-full rounded-md border bg-background px-2 text-xs"
            value={policy.missing_evidence_action}
            onChange={(e) => updatePolicy({ missing_evidence_action: e.target.value as "block" | "downgrade_to_insufficient" })}>
            <option value="block">阻断 — 标记为 blocked，要求补充证据</option>
            <option value="downgrade_to_insufficient">降级 — 自动降级为"信息不足"</option>
          </select>
        </div>
      </div>
    );
  }

  // summary / education
  return (
    <div className="p-3 space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <Label className="text-xs">必须引用病历原文</Label>
          <p className="text-[10px] text-muted-foreground">生成内容时必须引用病历中的实际记录</p>
        </div>
        <Switch checked={policy.all_checkpoints_required}
          onCheckedChange={(v) => updatePolicy({ all_checkpoints_required: v })} />
      </div>

      <div className="space-y-1.5">
        <Label className="text-xs">最少输出章节数</Label>
        <select className="h-8 w-full rounded-md border bg-background px-2 text-xs"
          value={String(policy.min_output_sections || 1)}
          onChange={(e) => updatePolicy({ min_output_sections: parseInt(e.target.value) })}>
          <option value="1">至少 1 个章节</option>
          <option value="2">至少 2 个章节</option>
          <option value="3">至少 3 个章节</option>
        </select>
      </div>
    </div>
  );
}
