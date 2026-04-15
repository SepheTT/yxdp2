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
  const filtersDirty = Boolean(
    catalogQuery || catalogVisibilityFilter !== "all" || catalogUsageFilter !== "all",
  );
  const showCatalogRefreshHint = catalogLoading && filteredCatalog.length > 0;

  if (collapsed) {
    return (
      <div data-workflow-section-id="catalog" className="h-full">
        <Card className="flex h-full flex-col items-center overflow-hidden py-2.5">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                onClick={() => onCollapsedChange(false)}
                data-testid="workflow-node-panel-expand"
                aria-label="展开目录面板"
              >
                <ChevronRight className="h-4 w-4" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>
              <p>展开子技能目录</p>
            </TooltipContent>
          </Tooltip>

          <div className="mt-3 flex flex-1 flex-col items-center gap-2.5 text-muted-foreground">
            <div className="rounded-lg border border-border-faint bg-secondary p-1.5">
              <Boxes className="h-3.5 w-3.5" />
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
    <div data-workflow-section-id="catalog" className="min-h-full">
      <PageSectionCard
        title="可编排子技能"
        description="这里列出可加入当前流程的技能，既可以直接添加，也可以拖到画布插入点。"
        action={(
          <Button
            variant="ghost"
            size="icon"
            className="h-7 w-7"
            onClick={() => onCollapsedChange(true)}
            data-testid="workflow-node-panel-collapse"
            aria-label="折叠目录面板"
          >
            <ChevronLeft className="h-4 w-4" />
          </Button>
        )}
        className="flex min-h-full flex-col"
        headerClassName="px-4 py-3"
        contentClassName="flex-1"
      >
        <div className="flex min-h-full min-w-0 flex-col gap-3 px-4 py-4">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              className="h-9 pl-9 text-sm"
              value={catalogQuery}
              onChange={(event) => onCatalogQueryChange(event.target.value)}
              placeholder="搜索子技能名称、代码或用途"
            />
            {catalogQuery ? (
              <Button
                variant="ghost"
                size="icon"
                className="absolute right-1 top-1/2 h-6 w-6 -translate-y-1/2"
                onClick={() => onCatalogQueryChange("")}
                title="清空搜索"
                aria-label="清空搜索"
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            ) : null}
          </div>

          {catalogScope === "user" ? (
            <div className="space-y-2.5 rounded-lg border border-border-faint bg-secondary/60 p-2.5">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="space-y-1">
                  <p className="text-[11px] font-medium text-muted-foreground">目录筛选</p>
                  <p className="text-xs text-muted-foreground">
                    当前显示 {filteredCatalog.length} / {catalogCounts.all} 项
                  </p>
                </div>
                {filtersDirty ? (
                  <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={resetCatalogFilters}>
                    重置
                  </Button>
                ) : null}
              </div>
              <div className="space-y-1.5">
                <label className="text-[11px] font-medium text-muted-foreground">目录范围</label>
                <Select
                  value={catalogVisibilityFilter}
                  onValueChange={(value) => onCatalogVisibilityFilterChange(value as CatalogVisibilityFilter)}
                >
                  <SelectTrigger className="h-8 text-sm">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部目录 ({catalogCounts.all})</SelectItem>
                    <SelectItem value="system">仅系统 ({catalogCounts.system})</SelectItem>
                    <SelectItem value="user">仅个人 ({catalogCounts.user})</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <label className="text-[11px] font-medium text-muted-foreground">使用状态</label>
                <Select
                  value={catalogUsageFilter}
                  onValueChange={(value) => onCatalogUsageFilterChange(value as CatalogUsageFilter)}
                >
                  <SelectTrigger className="h-8 text-sm">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部状态 ({catalogUsageCounts.all})</SelectItem>
                    <SelectItem value="used">已添加 ({catalogUsageCounts.used})</SelectItem>
                    <SelectItem value="unused">未添加 ({catalogUsageCounts.unused})</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
          ) : (
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>当前显示 {filteredCatalog.length} / {catalogCounts.all} 项</span>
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
              <SelectTrigger className="h-8 text-sm">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="main">主流程</SelectItem>
                {hasCondition ? <SelectItem value="yes">是分支</SelectItem> : null}
                {hasCondition ? <SelectItem value="no">否分支</SelectItem> : null}
              </SelectContent>
            </Select>
            <p className="text-xs leading-5 text-muted-foreground">
              {hasCondition
                ? "当前目录会把选中的子技能直接追加到所选分支的末尾。"
                : "还没有条件分支时，目录里的子技能会默认追加到主流程。"}
            </p>
          </div>

          {showCatalogRefreshHint ? (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              正在刷新目录
            </div>
          ) : null}

          {catalogLoading && filteredCatalog.length === 0 ? (
            <div className="flex items-center justify-center py-8 text-sm text-muted-foreground">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              正在加载可编排技能...
            </div>
          ) : null}

          {!catalogLoading && filteredCatalog.length === 0 ? (
            <div className="rounded-lg border border-dashed border-border-faint bg-secondary px-4 py-8 text-center text-sm text-muted-foreground">
              当前范围内没有可编排的子技能。
            </div>
          ) : null}

          <div className="min-w-0 overflow-x-hidden pr-1">
            <div className="space-y-2">
              {filteredCatalog.map((item) => (
                <Tooltip key={item.skill_id}>
                  <TooltipTrigger asChild>
                    <div
                      className="w-full"
                      draggable
                      onDragStart={(event) => beginCatalogDrag(event, item)}
                      onDragEnd={endCatalogDrag}
                    >
                      <Card className="w-full cursor-grab gap-0 overflow-hidden rounded-xl border-border-faint bg-[linear-gradient(180deg,rgba(255,255,255,0.98),rgba(248,250,252,0.96))] py-0 transition-colors hover:border-info/35 hover:shadow-sm active:cursor-grabbing">
                        <CardHeader className="gap-1.5 border-b-0 px-3 pb-1.5 pt-2.5">
                          <div className="min-w-0 space-y-1">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <Badge
                                variant={item.visibility_scope === "system" ? "info" : "secondary"}
                                className="h-5 rounded-md px-2 text-[10px]"
                              >
                                {item.visibility_scope === "system" ? "系统目录" : "个人目录"}
                              </Badge>
                              {usedSkillCounts[item.skill_id] ? (
                                <Badge variant="outline" className="h-5 rounded-md border-border-faint px-2 text-[10px] text-muted-foreground">
                                  已用 {usedSkillCounts[item.skill_id]} 次
                                </Badge>
                              ) : (
                                <Badge variant="outline" className="h-5 rounded-md border-border-faint px-2 text-[10px] text-muted-foreground">
                                  未使用
                                </Badge>
                              )}
                            </div>
                            <CardTitle className="truncate text-sm leading-5">{item.skill_name}</CardTitle>
                            <p className="truncate text-[11px] leading-5 text-muted-foreground">
                              {item.skill_code} · 最新 {item.latest_version_label || "-"}
                            </p>
                          </div>
                        </CardHeader>
                        <CardContent className="space-y-2 px-3 pb-2.5 pt-0">
                          <p className="line-clamp-2 text-[11px] leading-5 text-muted-foreground">
                            {item.clinical_intent || "暂未填写用途说明"}
                          </p>
                          <Button
                            variant="outline"
                            size="sm"
                            className="h-7 w-full rounded-lg px-2 text-xs"
                            onClick={() => addCatalogSkill(item)}
                          >
                            <Plus className="h-3 w-3" />
                            添加到{catalogTargetLabel}
                          </Button>
                        </CardContent>
                      </Card>
                    </div>
                  </TooltipTrigger>
                  <TooltipContent
                    side="right"
                    align="start"
                    sideOffset={10}
                    className="max-w-[320px] rounded-xl border border-border bg-popover px-4 py-3 text-left text-xs leading-5 text-popover-foreground shadow-lg"
                  >
                    <div className="space-y-2.5">
                      <div className="space-y-1">
                        <p className="text-sm font-semibold text-foreground">{item.skill_name}</p>
                        <p className="text-xs text-muted-foreground">技能代码：{item.skill_code}</p>
                        <p className="text-xs text-muted-foreground">最新版本：{item.latest_version_label || "-"}</p>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        <Badge variant={item.visibility_scope === "system" ? "info" : "secondary"} className="h-5 rounded-md px-2 text-[10px]">
                          {item.visibility_scope === "system" ? "系统目录" : "个人目录"}
                        </Badge>
                        <Badge variant="outline" className="h-5 rounded-md border-border-faint px-2 text-[10px] text-muted-foreground">
                          {usedSkillCounts[item.skill_id]
                            ? `已使用 ${usedSkillCounts[item.skill_id]} 次`
                            : "当前流程未使用"}
                        </Badge>
                      </div>
                      <p className="text-xs leading-5 text-muted-foreground">
                        {item.clinical_intent || "未填写用途说明"}
                      </p>
                    </div>
                  </TooltipContent>
                </Tooltip>
              ))}
            </div>
          </div>
        </div>
      </PageSectionCard>
    </div>
  );
}
