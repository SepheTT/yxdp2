"use client";

import React, { useState } from "react";
import { ChevronDown, ChevronRight, Copy, Trash2, GripVertical } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ReasoningTaskTab } from "./ReasoningTaskTab";
import { ReasoningDataTab } from "./ReasoningDataTab";
import { ReasoningCheckpointTab } from "./ReasoningCheckpointTab";
import { ReasoningEvidenceTab } from "./ReasoningEvidenceTab";
import { ReasoningCompletionTab } from "./ReasoningCompletionTab";
import type { ReasoningUnit, ValidationIssue } from "./types";

type Props = {
  unit: ReasoningUnit;
  index: number;
  expanded: boolean;
  severityOptions: string[];
  issues: ValidationIssue[];
  onToggle: () => void;
  onChange: (updates: Partial<ReasoningUnit>) => void;
  onDuplicate: () => void;
  onDelete: () => void;
};

const TYPE_LABELS: Record<string, string> = {
  review: "审查",
  summary: "汇总",
  education: "教育",
};

const TYPE_COLORS: Record<string, string> = {
  review: "bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-400",
  summary: "bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-400",
  education: "bg-purple-100 text-purple-700 dark:bg-purple-900/30 dark:text-purple-400",
};

export function ReasoningUnitCard({
  unit, index, expanded, severityOptions, issues, onToggle, onChange, onDuplicate, onDelete,
}: Props) {
  const [activeTab, setActiveTab] = useState("task");

  const unitIssues = issues.filter((i) => i.unit_id === unit.unit_id);
  const blockerCount = unitIssues.filter((i) => i.level === "blocker").length;

  const sectionCount = unit.section_selectors.reduce((s, sel) => s + sel.values.length, 0);
  const factCount = unit.fact_selectors.length;
  const intentCount = unit.evidence_plan.intents.length;

  return (
    <Card className={`${blockerCount > 0 ? "border-destructive/50" : ""}`} id={`unit-${unit.unit_id}`}>
      {/* Card header */}
      <div
        className="flex items-center gap-2 px-3 py-2.5 cursor-pointer hover:bg-muted/30"
        onClick={onToggle}
      >
        <GripVertical className="h-3.5 w-3.5 text-muted-foreground/40 shrink-0" />
        {expanded ? (
          <ChevronDown className="h-4 w-4 text-muted-foreground shrink-0" />
        ) : (
          <ChevronRight className="h-4 w-4 text-muted-foreground shrink-0" />
        )}
        <span className="text-xs text-muted-foreground">{index + 1}</span>
        <span className="font-medium text-sm flex-1 truncate">{unit.unit_name}</span>
        <Badge className={`text-[10px] h-5 ${TYPE_COLORS[unit.unit_type] || ""}`}>
          {TYPE_LABELS[unit.unit_type] || unit.unit_type}
        </Badge>
        {unit.unit_type === "review" && (
          <span className="text-[10px] text-muted-foreground">{unit.checkpoints.length} 检查点</span>
        )}
        <span className="text-[10px] text-muted-foreground">{sectionCount} 文书</span>
        <span className="text-[10px] text-muted-foreground">{intentCount} 证据</span>
        {blockerCount > 0 && (
          <span className="flex h-4 w-4 items-center justify-center rounded-full bg-destructive text-[9px] text-destructive-foreground">
            {blockerCount}
          </span>
        )}
        {/* Actions */}
        <div className="flex gap-0.5" onClick={(e) => e.stopPropagation()}>
          <Button size="sm" variant="ghost" className="h-6 w-6 p-0" title="复制" onClick={onDuplicate}>
            <Copy className="h-3 w-3" />
          </Button>
          <Button size="sm" variant="ghost" className="h-6 w-6 p-0 text-destructive" title="删除" onClick={onDelete}>
            <Trash2 className="h-3 w-3" />
          </Button>
        </div>
      </div>

      {/* Expanded content — 5 tabs */}
      {expanded && (
        <div className="border-t">
          <Tabs value={activeTab} onValueChange={setActiveTab}>
            <TabsList className="w-full justify-start rounded-none border-b bg-transparent px-3 h-8">
              <TabsTrigger value="task" className="text-xs h-7">任务</TabsTrigger>
              <TabsTrigger value="data" className="text-xs h-7">
                数据
                {sectionCount === 0 && factCount === 0 && (
                  <span className="ml-1 text-destructive">!</span>
                )}
              </TabsTrigger>
              {unit.unit_type === "review" && (
                <TabsTrigger value="checkpoints" className="text-xs h-7">
                  检查点
                  {unit.checkpoints.length === 0 && (
                    <span className="ml-1 text-destructive">!</span>
                  )}
                </TabsTrigger>
              )}
              <TabsTrigger value="evidence" className="text-xs h-7">
                证据
                {intentCount === 0 && unit.unit_type === "review" && (
                  <span className="ml-1 text-destructive">!</span>
                )}
              </TabsTrigger>
              <TabsTrigger value="completion" className="text-xs h-7">完成</TabsTrigger>
            </TabsList>

            <TabsContent value="task" className="mt-0">
              <ReasoningTaskTab unit={unit} onChange={onChange} />
            </TabsContent>
            <TabsContent value="data" className="mt-0">
              <ReasoningDataTab unit={unit} onChange={onChange} />
            </TabsContent>
            {unit.unit_type === "review" && (
              <TabsContent value="checkpoints" className="mt-0">
                <ReasoningCheckpointTab unit={unit} severityOptions={severityOptions} onChange={onChange} />
              </TabsContent>
            )}
            <TabsContent value="evidence" className="mt-0">
              <ReasoningEvidenceTab unit={unit} onChange={onChange} />
            </TabsContent>
            <TabsContent value="completion" className="mt-0">
              <ReasoningCompletionTab unit={unit} onChange={onChange} />
            </TabsContent>
          </Tabs>
        </div>
      )}
    </Card>
  );
}
