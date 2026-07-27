"use client";

import React from "react";
import { Badge } from "@/components/ui/badge";
import type { ReasoningUnit, ValidationIssue } from "./types";

type Props = {
  units: ReasoningUnit[];
  activeUnitId: string | null;
  issues: ValidationIssue[];
  onSelect: (unitId: string) => void;
};

const TYPE_LABELS: Record<string, string> = {
  review: "审查",
  summary: "汇总",
  education: "教育",
};

export function UnitNavigator({ units, activeUnitId, issues, onSelect }: Props) {
  if (units.length === 0) return null;

  const issuesByUnit = new Map<string, number>();
  for (const issue of issues) {
    if (issue.unit_id && issue.level === "blocker") {
      issuesByUnit.set(issue.unit_id, (issuesByUnit.get(issue.unit_id) || 0) + 1);
    }
  }

  return (
    <div className="flex gap-1.5 overflow-x-auto py-2 px-4 border-b border-faint bg-secondary">
      {units.map((unit, idx) => {
        const isActive = unit.unit_id === activeUnitId;
        const issueCount = issuesByUnit.get(unit.unit_id) || 0;
        return (
          <button
            key={unit.unit_id}
            onClick={() => onSelect(unit.unit_id)}
            className={`shrink-0 flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs transition-colors ${
              isActive
                ? "border-primary bg-accent text-primary font-medium"
                : "border-border bg-background text-muted-foreground hover:bg-secondary"
            }`}
          >
            <span className="text-[10px] text-muted-foreground">{idx + 1}</span>
            <span className="max-w-[120px] truncate">{unit.unit_name}</span>
            <Badge variant="outline" className="text-[9px] h-4 px-1">
              {TYPE_LABELS[unit.unit_type] || unit.unit_type}
            </Badge>
            {issueCount > 0 && (
              <span className="flex h-4 w-4 items-center justify-center rounded-full bg-destructive text-[9px] text-destructive-foreground">
                {issueCount}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
