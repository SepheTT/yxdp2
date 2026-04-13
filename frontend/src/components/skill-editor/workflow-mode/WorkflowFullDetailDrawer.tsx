"use client";

import type { ReactNode } from "react";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";

type WorkflowFullDetailDrawerProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: ReactNode;
};

export function WorkflowFullDetailDrawer({
  open,
  onOpenChange,
  children,
}: WorkflowFullDetailDrawerProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        className="w-full overflow-hidden p-0 sm:max-w-4xl"
        data-testid="workflow-full-detail-drawer"
      >
        <div className="flex h-full flex-col">
          <SheetHeader className="shrink-0 border-b border-border-faint px-6 py-5">
            <SheetTitle>完整编辑</SheetTitle>
            <SheetDescription>
              这里保留完整编排、模板编辑、变量引用插入和分支结构维护，避免右侧 quick edit 承载过重。
            </SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
            {children}
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}

export default WorkflowFullDetailDrawer;
