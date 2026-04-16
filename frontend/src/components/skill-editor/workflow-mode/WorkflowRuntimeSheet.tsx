"use client";

import { useEffect, useState } from "react";
import type { GeneralTaskAuditItem, GeneralTaskDetail } from "@/lib/api";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { WorkflowRunOverlayPanel } from "./WorkflowRunOverlayPanel";

type WorkflowRuntimeSheetProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  recentWorkflowRuns: GeneralTaskAuditItem[];
  recentRunsLoading: boolean;
  recentRunsError: string | null;
  selectedRunOverlayId: string | null;
  selectedRunOverlaySummary: GeneralTaskAuditItem | null;
  selectedRunOverlayDetail: GeneralTaskDetail | null;
  selectedRunOverlayLoading: boolean;
  selectedRunOverlayError: string | null;
  selectedRunOverlayLabel: string;
  onReload: () => void;
  onClear: () => void;
  onSelectRun: (runId: string) => void;
};

export function WorkflowRuntimeSheet({
  open,
  onOpenChange,
  recentWorkflowRuns,
  recentRunsLoading,
  recentRunsError,
  selectedRunOverlayId,
  selectedRunOverlaySummary,
  selectedRunOverlayDetail,
  selectedRunOverlayLoading,
  selectedRunOverlayError,
  selectedRunOverlayLabel,
  onReload,
  onClear,
  onSelectRun,
}: WorkflowRuntimeSheetProps) {
  const [sheetHeight, setSheetHeight] = useState(760);

  useEffect(() => {
    if (!open) {
      return;
    }
    const maxHeight = Math.min(Math.round(window.innerHeight * 0.86), 900);
    setSheetHeight((current) => Math.min(Math.max(current, 420), maxHeight));
  }, [open]);

  const beginResize = (startClientY: number) => {
    const startHeight = sheetHeight;
    const maxHeight = Math.min(Math.round(window.innerHeight * 0.9), 960);
    const minHeight = 360;

    const handleMove = (clientY: number) => {
      const delta = startClientY - clientY;
      const nextHeight = Math.min(Math.max(startHeight + delta, minHeight), maxHeight);
      setSheetHeight(nextHeight);
    };

    const handleMouseMove = (event: MouseEvent) => handleMove(event.clientY);
    const handleTouchMove = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (touch) {
        handleMove(touch.clientY);
      }
    };
    const stop = () => {
      window.removeEventListener("mousemove", handleMouseMove);
      window.removeEventListener("mouseup", stop);
      window.removeEventListener("touchmove", handleTouchMove);
      window.removeEventListener("touchend", stop);
    };

    window.addEventListener("mousemove", handleMouseMove);
    window.addEventListener("mouseup", stop);
    window.addEventListener("touchmove", handleTouchMove, { passive: true });
    window.addEventListener("touchend", stop, { passive: true });
  };

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="bottom"
        className="overflow-hidden rounded-t-[28px] p-0"
        style={{ height: `${sheetHeight}px` }}
        data-testid="workflow-runtime-sheet"
      >
        <div className="flex h-full flex-col">
          <div
            className="flex h-6 cursor-row-resize items-center justify-center border-b border-border-faint bg-secondary"
            role="presentation"
            onMouseDown={(event) => beginResize(event.clientY)}
            onTouchStart={(event) => {
              const touch = event.touches[0];
              if (touch) {
                beginResize(touch.clientY);
              }
            }}
          >
            <div className="h-1.5 w-14 rounded-full bg-muted-foreground/35" />
          </div>
          <SheetHeader className="shrink-0 border-b border-border-faint px-5 py-4">
            <SheetTitle>运行回看</SheetTitle>
            <SheetDescription>
              这里可以查看当前选中版本的历史运行，并把执行状态同步到画布上；关闭后会回到编辑状态。
            </SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3">
            <WorkflowRunOverlayPanel
              recentWorkflowRuns={recentWorkflowRuns}
              recentRunsLoading={recentRunsLoading}
              recentRunsError={recentRunsError}
              selectedRunOverlayId={selectedRunOverlayId}
              selectedRunOverlaySummary={selectedRunOverlaySummary}
              selectedRunOverlayDetail={selectedRunOverlayDetail}
              selectedRunOverlayLoading={selectedRunOverlayLoading}
              selectedRunOverlayError={selectedRunOverlayError}
              selectedRunOverlayLabel={selectedRunOverlayLabel}
              onReload={onReload}
              onClear={onClear}
              onSelectRun={onSelectRun}
            />
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}

export default WorkflowRuntimeSheet;
