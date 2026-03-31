"use client";

import type { DragEvent as ReactDragEvent } from "react";
import { Boxes, ChevronLeft, ChevronRight, Loader2, Plus, Search, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { WorkflowAvailableSkill } from "@/lib/api";
import type { WorkflowCatalogScope } from "./workflow-definition";
import type {
  CatalogUsageFilter,
  CatalogVisibilityFilter,
  WorkflowInsertTarget,
} from "./workflow-editor-types";

type WorkflowNodePanelProps = {
  collapsed: boolean;
  onCollapsedChange: (collapsed: boolean) => void;
  catalogScope: WorkflowCatalogScope;
  catalogLoading: boolean;
  catalogQuery: string;
  onCatalogQueryChange: (value: string) => void;
  catalogVisibilityFilter: CatalogVisibilityFilter;
  onCatalogVisibilityFilterChange: (value: CatalogVisibilityFilter) => void;
  catalogUsageFilter: CatalogUsageFilter;
  onCatalogUsageFilterChange: (value: CatalogUsageFilter) => void;
  filteredCatalog: WorkflowAvailableSkill[];
  catalogCounts: {
    all: number;
    user: number;
    system: number;
  };
  catalogUsageCounts: {
    all: number;
    used: number;
    unused: number;
  };
  usedSkillCounts: Record<string, number>;
  hasCondition: boolean;
  effectiveCatalogInsertTarget: WorkflowInsertTarget;
  onCatalogInsertTargetChange: (value: WorkflowInsertTarget) => void;
  catalogTargetLabel: string;
  beginCatalogDrag: (event: ReactDragEvent<HTMLElement>, item: WorkflowAvailableSkill) => void;
  endCatalogDrag: () => void;
  addCatalogSkill: (item: WorkflowAvailableSkill) => void;
  resetCatalogFilters: () => void;
};

export function WorkflowNodePanel({
  collapsed,
  onCollapsedChange,
  catalogScope,
  catalogLoading,
  catalogQuery,
  onCatalogQueryChange,
  catalogVisibilityFilter,
  onCatalogVisibilityFilterChange,
  catalogUsageFilter,
  onCatalogUsageFilterChange,
  filteredCatalog,
  catalogCounts,
  catalogUsageCounts,
  usedSkillCounts,
  hasCondition,
  effectiveCatalogInsertTarget,
  onCatalogInsertTargetChange,
  catalogTargetLabel,
  beginCatalogDrag,
  endCatalogDrag,
  addCatalogSkill,
  resetCatalogFilters,
}: WorkflowNodePanelProps) {
  if (collapsed) {
    return (
      <div data-workflow-section-id="catalog" className="h-full">
        <Card className="flex h-full flex-col items-center overflow-hidden py-3">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-8 w-8"
                onClick={() => onCollapsedChange(false)}
                data-testid="workflow-node-panel-expand"
                aria-label="展开目录面板"
              >
                <ChevronRight className="h-4 w-4" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>
              <p>展开子 Skill 目录</p>
            </TooltipContent>
          </Tooltip>

          <div className="mt-4 flex flex-1 flex-col items-center gap-3 text-muted-foreground">
            <div className="rounded-2xl border border-border/70 bg-muted/20 p-2">
              <Boxes className="h-4 w-4" />
            </div>
            <span className="[writing-mode:vertical-rl] text-[11px] font-medium tracking-[0.25em]">
              目录
            </span>
            <Badge variant="secondary" className="px-1.5 text-[10px]">
              {filteredCatalog.length}
            </Badge>
          </div>
        </Card>
      </div>
    );
  }

  return (
    <div data-workflow-section-id="catalog" className="h-full">
      <PageSectionCard
        title="可编排子 Skill"
        description="目录由后端 available-for-workflow 接口提供，和运行时 eligibility 保持一致。既可以直接添加，也可以拖到画布插入点。"
        action={(
          <Button
            variant="ghost"
            size="icon"
            className="h-8 w-8"
            onClick={() => onCollapsedChange(true)}
            data-testid="workflow-node-panel-collapse"
            aria-label="折叠目录面板"
          >
            <ChevronLeft className="h-4 w-4" />
          </Button>
        )}
        className="flex h-full flex-col"
        contentClassName="min-h-0 flex-1"
      >
        <div className="flex h-full flex-col gap-4 px-6 py-5">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              className="pl-9"
              value={catalogQuery}
              onChange={(event) => onCatalogQueryChange(event.target.value)}
              placeholder="搜索子 Skill 名称、code 或用途"
            />
            {catalogQuery ? (
              <Button
                variant="ghost"
                size="icon"
                className="absolute right-1 top-1/2 h-7 w-7 -translate-y-1/2"
                onClick={() => onCatalogQueryChange("")}
                title="清空搜索"
                aria-label="清空搜索"
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            ) : null}
          </div>

          {catalogScope === "user" ? (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="text-xs font-medium text-muted-foreground">目录过滤</label>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-muted-foreground">
                    当前结果 {filteredCatalog.length} 项
                  </span>
                  {(catalogQuery || catalogVisibilityFilter !== "all" || catalogUsageFilter !== "all") ? (
                    <Button type="button" variant="ghost" size="sm" onClick={resetCatalogFilters}>
                      重置筛选
                    </Button>
                  ) : null}
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                {([
                  ["all", `全部 ${catalogCounts.all}`],
                  ["user", `个人 ${catalogCounts.user}`],
                  ["system", `系统 ${catalogCounts.system}`],
                ] as const).map(([value, label]) => (
                  <Button
                    key={value}
                    type="button"
                    variant={catalogVisibilityFilter === value ? "secondary" : "outline"}
                    size="sm"
                    onClick={() => onCatalogVisibilityFilterChange(value)}
                  >
                    {label}
                  </Button>
                ))}
              </div>
              <div className="flex flex-wrap gap-2">
                {([
                  ["all", `全部 ${catalogUsageCounts.all}`],
                  ["used", `已使用 ${catalogUsageCounts.used}`],
                  ["unused", `未使用 ${catalogUsageCounts.unused}`],
                ] as const).map(([value, label]) => (
                  <Button
                    key={value}
                    type="button"
                    variant={catalogUsageFilter === value ? "secondary" : "outline"}
                    size="sm"
                    onClick={() => onCatalogUsageFilterChange(value)}
                  >
                    {label}
                  </Button>
                ))}
              </div>
            </div>
          ) : (
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>当前结果 {filteredCatalog.length} 项</span>
              <span>系统目录</span>
            </div>
          )}

          <div className="space-y-2">
            <label className="text-xs font-medium text-muted-foreground">添加位置</label>
            <Select
              value={effectiveCatalogInsertTarget}
              onValueChange={(value) => onCatalogInsertTargetChange(value as WorkflowInsertTarget)}
              disabled={!hasCondition}
            >
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="main">主流程</SelectItem>
                {hasCondition ? <SelectItem value="yes">YES 分支</SelectItem> : null}
                {hasCondition ? <SelectItem value="no">NO 分支</SelectItem> : null}
              </SelectContent>
            </Select>
            <p className="text-xs leading-5 text-muted-foreground">
              {hasCondition
                ? "当前目录会把选中的子 Skill 直接追加到所选分支的末尾。"
                : "还没有条件分支时，目录里的子 Skill 会默认追加到主流程。"}
            </p>
          </div>

          {catalogLoading ? (
            <div className="flex items-center justify-center py-8 text-sm text-muted-foreground">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              正在加载可编排技能...
            </div>
          ) : null}

          {!catalogLoading && filteredCatalog.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-border/80 bg-muted/10 px-4 py-8 text-center text-sm text-muted-foreground">
              当前范围内没有可编排的子 Skill。
            </div>
          ) : null}

          <div className="min-h-0 flex-1 overflow-y-auto pr-1">
            <div className="space-y-3">
              {filteredCatalog.map((item) => (
                <Card
                  key={item.skill_id}
                  className="cursor-grab border-border/70 active:cursor-grabbing"
                  draggable
                  onDragStart={(event) => beginCatalogDrag(event, item)}
                  onDragEnd={endCatalogDrag}
                >
                  <CardHeader className="pb-3">
                    <div className="flex items-start gap-3">
                      <div className="min-w-0 flex-1">
                        <CardTitle className="truncate text-sm">{item.skill_name}</CardTitle>
                        <p className="mt-1 truncate text-xs text-muted-foreground">
                          {item.skill_code} · latest {item.latest_version_label}
                        </p>
                      </div>
                      <div className="flex flex-col items-end gap-2">
                        <Badge variant={item.visibility_scope === "system" ? "info" : "secondary"}>
                          {item.visibility_scope === "system" ? "系统" : "个人"}
                        </Badge>
                        {usedSkillCounts[item.skill_id] ? (
                          <Badge variant="outline">已用 {usedSkillCounts[item.skill_id]} 次</Badge>
                        ) : null}
                        <Badge variant="outline">可拖到画布</Badge>
                      </div>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-3 pt-0">
                    <p className="line-clamp-3 text-sm text-muted-foreground">
                      {item.clinical_intent || "未填写用途说明"}
                    </p>
                    <Button
                      variant="outline"
                      size="sm"
                      className="w-full"
                      onClick={() => addCatalogSkill(item)}
                    >
                      <Plus className="h-3.5 w-3.5" />
                      添加到{catalogTargetLabel}
                    </Button>
                  </CardContent>
                </Card>
              ))}
            </div>
          </div>
        </div>
      </PageSectionCard>
    </div>
  );
}
