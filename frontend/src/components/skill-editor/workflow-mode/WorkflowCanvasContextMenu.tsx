"use client";

import { useEffect, useRef } from "react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { SelectedCanvasTarget } from "./workflow-editor-types";
import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";

type ContextMenuState = {
  x: number;
  y: number;
  target: SelectedCanvasTarget | null;
} | null;

type WorkflowCanvasContextMenuProps = {
  state: ContextMenuState;
  onClose: () => void;
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
  canAddCondition: boolean;
  onAddStep: () => void;
  onAddCondition: () => void;
  onDuplicateStep: (index: number) => void;
  onRemoveStep: (index: number) => void;
  onMoveStep: (index: number, direction: -1 | 1) => void;
  onDuplicateBranchStep: (branch: "yes" | "no", index: number) => void;
  onRemoveBranchStep: (branch: "yes" | "no", index: number) => void;
  onRemoveCondition: () => void;
  onSwapConditionBranches: () => void;
  onOpenFullDetail: (nodeId: string) => void;
};

export function WorkflowCanvasContextMenu({
  state,
  onClose,
  steps,
  conditionDraft,
  canAddCondition,
  onAddStep,
  onAddCondition,
  onDuplicateStep,
  onRemoveStep,
  onMoveStep,
  onDuplicateBranchStep,
  onRemoveBranchStep,
  onRemoveCondition,
  onSwapConditionBranches,
  onOpenFullDetail,
}: WorkflowCanvasContextMenuProps) {
  const triggerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (state && triggerRef.current) {
      triggerRef.current.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    }
  }, [state]);

  if (!state) return null;

  const { target } = state;

  return (
    <DropdownMenu open={Boolean(state)} onOpenChange={(open) => { if (!open) onClose(); }}>
      <DropdownMenuTrigger asChild>
        <div
          ref={triggerRef}
          className="pointer-events-none fixed"
          style={{ left: state.x, top: state.y, width: 1, height: 1 }}
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-48">
        {!target || target.kind === "start" || target.kind === "end" ? (
          <>
            <DropdownMenuItem onSelect={onAddStep}>添加主流程步骤</DropdownMenuItem>
            {canAddCondition && !conditionDraft ? (
              <DropdownMenuItem onSelect={onAddCondition}>添加条件分支</DropdownMenuItem>
            ) : null}
          </>
        ) : null}

        {target?.kind === "main-step" ? (
          <>
            <DropdownMenuItem onSelect={() => onOpenFullDetail(target.step.nodeId)}>
              编辑
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => onDuplicateStep(target.index)}>
              复制
              <DropdownMenuShortcut>Ctrl+D</DropdownMenuShortcut>
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => onMoveStep(target.index, -1)} disabled={target.index === 0}>
              上移
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => onMoveStep(target.index, 1)} disabled={target.index === steps.length - 1}>
              下移
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem className="text-danger-fg focus:text-danger-fg" onSelect={() => onRemoveStep(target.index)}>
              删除
              <DropdownMenuShortcut>Del</DropdownMenuShortcut>
            </DropdownMenuItem>
          </>
        ) : null}

        {target?.kind === "branch-step" ? (
          <>
            <DropdownMenuItem onSelect={() => onOpenFullDetail(target.step.nodeId)}>
              编辑
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => onDuplicateBranchStep(target.branch, target.index)}>
              复制
              <DropdownMenuShortcut>Ctrl+D</DropdownMenuShortcut>
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem className="text-danger-fg focus:text-danger-fg" onSelect={() => onRemoveBranchStep(target.branch, target.index)}>
              删除
              <DropdownMenuShortcut>Del</DropdownMenuShortcut>
            </DropdownMenuItem>
          </>
        ) : null}

        {target?.kind === "condition" ? (
          <>
            <DropdownMenuItem onSelect={() => onOpenFullDetail(target.condition.nodeId)}>
              编辑
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={onSwapConditionBranches}>
              交换 YES / NO
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem className="text-danger-fg focus:text-danger-fg" onSelect={onRemoveCondition}>
              删除条件
              <DropdownMenuShortcut>Del</DropdownMenuShortcut>
            </DropdownMenuItem>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export type { ContextMenuState };
