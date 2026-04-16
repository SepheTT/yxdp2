"use client";

import type { ReactNode } from "react";
import { ChevronLeft, ChevronRight, SlidersHorizontal } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

type WorkflowPropertyPanelProps = {
  collapsed: boolean;
  onCollapsedChange: (collapsed: boolean) => void;
  issueCount: number;
  warningCount: number;
  summary: string;
  children: ReactNode;
};

export function WorkflowPropertyPanel({
  collapsed,
  onCollapsedChange,
  issueCount,
  warningCount,
  summary,
  children,
}: WorkflowPropertyPanelProps) {
  if (collapsed) {
    return (
      <div className="h-full">
        <Card className="flex h-full flex-col items-center overflow-hidden py-2.5">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                onClick={() => onCollapsedChange(false)}
                data-testid="workflow-property-panel-expand"
                aria-label="展开属性面板"
              >
                <ChevronLeft className="h-4 w-4" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>
              <p>展开属性面板</p>
            </TooltipContent>
          </Tooltip>

          <div className="mt-3 flex flex-1 flex-col items-center gap-2.5 text-muted-foreground">
            <div className="rounded-lg border border-border-faint bg-secondary p-1.5">
              <SlidersHorizontal className="h-3.5 w-3.5" />
            </div>
            <span className="[writing-mode:vertical-rl] text-[11px] font-medium tracking-[0.25em]">
              属性
            </span>
            {issueCount > 0 ? <Badge variant="danger">待补齐 {issueCount}</Badge> : null}
            {issueCount === 0 && warningCount > 0 ? <Badge variant="warning">提醒 {warningCount}</Badge> : null}
          </div>
        </Card>
      </div>
    );
  }

  return (
    <div className="flex min-h-full flex-col gap-3 pr-0.5">
      <Card className="shrink-0 overflow-hidden border border-border-faint bg-card shadow-sm">
        <CardContent className="flex flex-wrap items-center gap-2.5 px-3 py-2.5">
          <div className="flex min-w-0 flex-1 items-start gap-2.5">
            <div className="rounded-lg border border-border-faint bg-secondary p-1.5 text-muted-foreground">
              <SlidersHorizontal className="h-3.5 w-3.5" />
            </div>
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-foreground">属性面板</div>
              <p className="line-clamp-1 text-xs text-muted-foreground">{summary}</p>
            </div>
          </div>

          {issueCount > 0 ? <Badge variant="danger">待补齐 {issueCount}</Badge> : null}
          {warningCount > 0 ? <Badge variant="warning">提醒 {warningCount}</Badge> : null}

          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                onClick={() => onCollapsedChange(true)}
                data-testid="workflow-property-panel-collapse"
                aria-label="折叠属性面板"
              >
                <ChevronRight className="h-4 w-4" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>
              <p>折叠属性面板</p>
            </TooltipContent>
          </Tooltip>
        </CardContent>
      </Card>

      {children}
    </div>
  );
}
