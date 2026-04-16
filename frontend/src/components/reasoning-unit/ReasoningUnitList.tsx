"use client";

import React, { useCallback, useState } from "react";
import { Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ReasoningUnitCard } from "./ReasoningUnitCard";
import type { ReasoningUnit, ReasoningSchema, UnitType, ValidationIssue } from "./types";
import { createEmptyUnit } from "./types";

type Props = {
  schema: ReasoningSchema;
  issues: ValidationIssue[];
  onSchemaChange: (schema: ReasoningSchema) => void;
};

export function ReasoningUnitList({ schema, issues, onSchemaChange }: Props) {
  const [expandedId, setExpandedId] = useState<string | null>(
    schema.reasoning_units[0]?.unit_id || null,
  );

  const units = schema.reasoning_units;
  const severityOptions = schema.aggregation_policy?.severity_order ?? ["严重缺陷", "一般缺陷", "提示"];

  const updateUnit = useCallback((unitId: string, updates: Partial<ReasoningUnit>) => {
    onSchemaChange({
      ...schema,
      reasoning_units: units.map((u) => (u.unit_id === unitId ? { ...u, ...updates } : u)),
    });
  }, [schema, units, onSchemaChange]);

  const addUnit = useCallback((type: UnitType) => {
    const newUnit = createEmptyUnit(type);
    onSchemaChange({
      ...schema,
      reasoning_units: [...units, newUnit],
    });
    setExpandedId(newUnit.unit_id);
  }, [schema, units, onSchemaChange]);

  const duplicateUnit = useCallback((unitId: string) => {
    const source = units.find((u) => u.unit_id === unitId);
    if (!source) return;
    const newUnit: ReasoningUnit = {
      ...JSON.parse(JSON.stringify(source)),
      unit_id: `unit_${Date.now()}`,
      unit_name: `${source.unit_name}（副本）`,
    };
    const idx = units.findIndex((u) => u.unit_id === unitId);
    const next = [...units];
    next.splice(idx + 1, 0, newUnit);
    onSchemaChange({ ...schema, reasoning_units: next });
    setExpandedId(newUnit.unit_id);
  }, [schema, units, onSchemaChange]);

  const deleteUnit = useCallback((unitId: string) => {
    const unit = units.find((u) => u.unit_id === unitId);
    if (!unit) return;
    if (!window.confirm(`确定删除审查单元「${unit.unit_name}」及其所有检查点吗？`)) return;
    onSchemaChange({
      ...schema,
      reasoning_units: units.filter((u) => u.unit_id !== unitId),
    });
    if (expandedId === unitId) setExpandedId(null);
  }, [schema, units, expandedId, onSchemaChange]);

  return (
    <div className="space-y-3">
      {units.length === 0 ? (
        <div className="rounded-lg border-2 border-dashed border-border-faint py-8 text-center">
          <p className="text-sm text-muted-foreground mb-3">尚未添加审查单元</p>
          <p className="text-xs text-muted-foreground mb-4">每个审查单元代表一个独立的审查主题，如"抗栓治疗审查"或"出院用药小结"</p>
        </div>
      ) : (
        units.map((unit, idx) => (
          <ReasoningUnitCard
            key={unit.unit_id}
            unit={unit}
            index={idx}
            expanded={expandedId === unit.unit_id}
            severityOptions={severityOptions}
            issues={issues}
            onToggle={() => setExpandedId(expandedId === unit.unit_id ? null : unit.unit_id)}
            onChange={(updates) => updateUnit(unit.unit_id, updates)}
            onDuplicate={() => duplicateUnit(unit.unit_id)}
            onDelete={() => deleteUnit(unit.unit_id)}
          />
        ))
      )}

      {/* Add unit button */}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" className="w-full">
            <Plus className="h-4 w-4 mr-2" />
            添加审查单元
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="center">
          <DropdownMenuItem onClick={() => addUnit("review")}>
            <span className="font-medium">审查单元</span>
            <span className="ml-2 text-xs text-muted-foreground">逐项检查，输出问题清单</span>
          </DropdownMenuItem>
          <DropdownMenuItem onClick={() => addUnit("summary")}>
            <span className="font-medium">汇总单元</span>
            <span className="ml-2 text-xs text-muted-foreground">分析汇总，输出结构化文档</span>
          </DropdownMenuItem>
          <DropdownMenuItem onClick={() => addUnit("education")}>
            <span className="font-medium">教育单元</span>
            <span className="ml-2 text-xs text-muted-foreground">生成面向患者的指导内容</span>
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
