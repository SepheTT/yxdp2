"use client";

import React, { useCallback, useState } from "react";
import { Plus, Trash2, Pencil, Save, AlertTriangle, FileInput } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { ReasoningUnit, Checkpoint } from "./types";

type Props = {
  unit: ReasoningUnit;
  severityOptions: string[];
  onChange: (updates: Partial<ReasoningUnit>) => void;
};

export function ReasoningCheckpointTab({ unit, severityOptions, onChange }: Props) {
  const [editingIdx, setEditingIdx] = useState<number | null>(null);

  const updateCheckpoint = useCallback((idx: number, updates: Partial<Checkpoint>) => {
    const next = [...unit.checkpoints];
    next[idx] = { ...next[idx], ...updates };
    onChange({ checkpoints: next });
  }, [unit.checkpoints, onChange]);

  const removeCheckpoint = useCallback((idx: number) => {
    const cp = unit.checkpoints[idx];
    if (!window.confirm(`确定删除检查点「${cp?.id || ""}」吗？`)) return;
    onChange({ checkpoints: unit.checkpoints.filter((_, i) => i !== idx) });
    setEditingIdx(null);
  }, [unit.checkpoints, onChange]);

  const addCheckpoint = useCallback(() => {
    const maxNum = unit.checkpoints.reduce((max, cp) => {
      const m = cp.id.match(/(\d+)$/);
      return m ? Math.max(max, parseInt(m[1])) : max;
    }, 0);
    const prefix = unit.checkpoints[0]?.id?.replace(/\d+$/, "") || "CK-";
    const newCp: Checkpoint = {
      id: `${prefix}${String(maxNum + 1).padStart(2, "0")}`,
      check: "",
      severity: severityOptions[1] || "不合理",
      source: "inline",
      rule_ref: "",
    };
    onChange({ checkpoints: [...unit.checkpoints, newCp] });
    setEditingIdx(unit.checkpoints.length);
  }, [unit.checkpoints, severityOptions, onChange]);

  if (unit.unit_type !== "review") {
    return (
      <div className="p-3">
        <div className="flex items-center gap-2 text-xs text-muted-foreground py-4">
          <AlertTriangle className="h-3.5 w-3.5" />
          <span>{unit.unit_type === "summary" ? "汇总" : "教育"}类型的单元不需要检查点</span>
        </div>
      </div>
    );
  }

  return (
    <div className="p-3 space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs text-muted-foreground">{unit.checkpoints.length} 个检查点</span>
        <Button size="sm" variant="outline" className="h-7 text-xs" onClick={addCheckpoint}>
          <Plus className="h-3 w-3 mr-1" />新增
        </Button>
      </div>

      {unit.checkpoints.length === 0 ? (
        <p className="text-xs text-muted-foreground py-4 text-center">暂无检查点，点击"新增"添加</p>
      ) : (
        <div className="space-y-1">
          {unit.checkpoints.map((cp, idx) => {
            const isEditing = editingIdx === idx;
            return (
              <div key={cp.id} className="rounded-md border">
                {isEditing ? (
                  <div className="p-2 space-y-2 bg-secondary">
                    <div className="grid grid-cols-3 gap-2">
                      <div>
                        <label className="text-[10px] text-muted-foreground">编号</label>
                        <Input className="h-7 text-xs" value={cp.id}
                          onChange={(e) => updateCheckpoint(idx, { id: e.target.value })} />
                      </div>
                      <div>
                        <label className="text-[10px] text-muted-foreground">严重程度</label>
                        <select className="h-7 w-full rounded-md border bg-background px-2 text-xs"
                          value={cp.severity} onChange={(e) => updateCheckpoint(idx, { severity: e.target.value })}>
                          {severityOptions.map((s) => <option key={s} value={s}>{s}</option>)}
                        </select>
                      </div>
                      <div>
                        <label className="text-[10px] text-muted-foreground">参考标注（可选）</label>
                        <Input className="h-7 text-xs" value={cp.rule_ref} placeholder="留空则自动检索"
                          onChange={(e) => updateCheckpoint(idx, { rule_ref: e.target.value })} />
                      </div>
                    </div>
                    <div>
                      <label className="text-[10px] text-muted-foreground">检查内容</label>
                      <Textarea className="text-xs min-h-[40px]" value={cp.check} placeholder="具体检查什么..."
                        onChange={(e) => updateCheckpoint(idx, { check: e.target.value })} />
                    </div>
                    <div className="flex justify-end gap-1.5">
                      <Button size="sm" variant="ghost" className="h-6 text-xs text-destructive"
                        onClick={() => removeCheckpoint(idx)}>
                        <Trash2 className="h-3 w-3 mr-1" />删除
                      </Button>
                      <Button size="sm" variant="outline" className="h-6 text-xs"
                        onClick={() => setEditingIdx(null)}>
                        <Save className="h-3 w-3 mr-1" />完成
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-start gap-2 px-3 py-1.5 text-xs cursor-pointer hover:bg-secondary group"
                    onClick={() => setEditingIdx(idx)}>
                    <span className="text-muted-foreground font-mono shrink-0 w-12">{cp.id}</span>
                    <div className="flex-1 space-y-0.5">
                      <span>{cp.check || "—"}</span>
                      {cp.reference && (
                        <span className="block text-[10px] text-muted-foreground">引用：{cp.reference}</span>
                      )}
                    </div>
                    {cp.source === "imported" && (
                      <Badge variant="secondary" className="text-[10px] h-4 shrink-0 gap-0.5">
                        <FileInput className="h-2.5 w-2.5" />导入
                      </Badge>
                    )}
                    {cp.severity && (
                      <Badge variant="outline" className="text-[10px] h-4 shrink-0">{cp.severity}</Badge>
                    )}
                    <Pencil className="h-3 w-3 text-muted-foreground opacity-0 group-hover:opacity-100 shrink-0" />
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
