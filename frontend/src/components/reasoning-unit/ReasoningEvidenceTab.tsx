"use client";

import React, { useCallback } from "react";
import { Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { ReasoningUnit, EvidencePlan } from "./types";

type Props = {
  unit: ReasoningUnit;
  onChange: (updates: Partial<ReasoningUnit>) => void;
};

export function ReasoningEvidenceTab({ unit, onChange }: Props) {
  const plan = unit.evidence_plan;

  const updatePlan = useCallback((updates: Partial<EvidencePlan>) => {
    onChange({ evidence_plan: { ...plan, ...updates } });
  }, [plan, onChange]);

  const addIntent = useCallback((value: string) => {
    if (!value.trim()) return;
    updatePlan({ intents: [...plan.intents, value.trim()] });
  }, [plan.intents, updatePlan]);

  const removeIntent = useCallback((idx: number) => {
    updatePlan({ intents: plan.intents.filter((_, i) => i !== idx) });
  }, [plan.intents, updatePlan]);

  return (
    <div className="p-3 space-y-4">
      {/* Search intents — basic mode */}
      <div className="space-y-1.5">
        <Label className="text-xs">检索意图</Label>
        <p className="text-[10px] text-muted-foreground">
          系统运行时会根据这些意图从知识库中检索相关文献段落，注入给 LLM 作为参考依据
        </p>
        <div className="flex flex-wrap gap-1.5 mb-2">
          {plan.intents.map((intent, idx) => (
            <span key={idx}
              className="inline-flex items-center gap-1 rounded-full bg-background border px-2.5 py-1 text-xs">
              {intent}
              <button onClick={() => removeIntent(idx)}
                className="text-muted-foreground hover:text-destructive ml-0.5">
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
          {plan.intents.length === 0 && (
            <span className="text-xs text-muted-foreground italic">暂无检索意图</span>
          )}
        </div>
        <div className="flex gap-1.5">
          <Input className="h-7 text-xs flex-1" placeholder="输入检索意图，如「抗血小板治疗方案选择」..."
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                addIntent((e.target as HTMLInputElement).value);
                (e.target as HTMLInputElement).value = "";
              }
            }} />
          <Button size="sm" variant="outline" className="h-7 text-xs"
            onClick={(e) => {
              const input = (e.target as HTMLElement).parentElement?.querySelector("input");
              if (input) { addIntent(input.value); input.value = ""; }
            }}>
            <Plus className="h-3 w-3 mr-1" />添加
          </Button>
        </div>
      </div>

      {/* Max chunks */}
      <div className="space-y-1.5">
        <Label className="text-xs">最大检索段落数</Label>
        <Input type="number" className="h-7 text-xs w-24"
          value={plan.max_chunks}
          onChange={(e) => updatePlan({ max_chunks: Math.max(1, parseInt(e.target.value) || 8) })}
          min={1} max={20} />
        <p className="text-[10px] text-muted-foreground">每个意图最多检索的文献段落数</p>
      </div>
    </div>
  );
}
