"use client";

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
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="bottom"
        // TODO(workflow-editor): upgrade this to a draggable/resizable bottom panel.
        className="h-[min(72vh,760px)] overflow-hidden rounded-t-[28px] p-0"
        data-testid="workflow-runtime-sheet"
      >
        <div className="flex h-full flex-col">
          <SheetHeader className="shrink-0 border-b border-border/80 px-6 py-5">
            <SheetTitle>运行调试</SheetTitle>
            <SheetDescription>
              这里专门回看当前选中版本的历史运行，把轨迹覆盖到画布上；关闭后会回到纯编辑态。
            </SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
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
