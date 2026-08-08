"use client";

import { useMemo, useState } from "react";
import { ArrowDown, ArrowRight, ArrowUp, GripVertical, MoreHorizontal, Plus } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";

import {
  flattenBusinessSteps,
  nodeLabel,
  projectBusinessView,
  type BusinessStep,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
} from "./workflow-v2-definition";
import { nodeVisual, RUN_STATUS_TONE } from "./workflow-v2-node-visuals";
import { RUN_STEP_STATUS_LABELS, type RunStepStatus } from "./workflow-v2-copy";

export type WorkflowV2BusinessViewProps = {
  definition: WorkflowV2Definition;
  catalog: WorkflowV2Catalog;
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string) => void;
  /** Opens the business type picker; the caller inserts the chosen type. */
  onAddAfter: (nodeId: string) => void;
  /** Adds one more named branch to a 条件判断 step. */
  onAddBranch: (nodeId: string) => void;
  onDuplicate: (nodeId: string) => void;
  onDelete: (nodeId: string) => void;
  /** Real reorder. The caller runs the same connection checks the canvas does
   *  and reports the refusal when a step cannot be moved safely. */
  onReorder: (nodeId: string, direction: "up" | "down") => void;
  /**
   * Drop `nodeId` at `targetNodeId`'s position — the direct-drag gesture.
   *
   * The same owner as `onReorder`: a drag reaches exactly the graphs the arrows
   * can reach, and a refusal is reported rather than silently ignored.
   */
  onMoveTo: (nodeId: string, targetNodeId: string) => void;
  onSwitchToCanvas: () => void;
  runStatuses?: Record<string, RunStepStatus>;
  readOnly?: boolean;
};

/** Which step is being dragged, shared by every row. */
type DragState = { draggingId: string | null; overId: string | null };

/**
 * The default view for a normal user.
 *
 * It is generated from the real topology — branches, merges and iterations
 * included — and never from the node array order. When a structure cannot be
 * shown faithfully the header says so and offers the advanced canvas; the
 * structure is summarised, never hidden or flattened into a fake line.
 */
export function WorkflowV2BusinessView({
  definition,
  catalog,
  selectedNodeId,
  onSelectNode,
  onAddAfter,
  onAddBranch,
  onDuplicate,
  onDelete,
  onReorder,
  onMoveTo,
  onSwitchToCanvas,
  runStatuses,
  readOnly = false,
}: WorkflowV2BusinessViewProps) {
  const projection = useMemo(() => projectBusinessView(definition, catalog), [catalog, definition]);
  const numbering = useMemo(() => {
    const flat = flattenBusinessSteps(projection.steps);
    return new Map(flat.map((node, index) => [node.id, index + 1]));
  }, [projection.steps]);
  const [drag, setDrag] = useState<DragState>({ draggingId: null, overId: null });

  return (
    <div className="space-y-3">
      {projection.complex ? (
        <div
          role="status"
          className="flex flex-wrap items-center gap-3 rounded-lg border border-warning-border bg-warning-bg px-4 py-2.5 text-sm text-warning-fg"
        >
          <span>{projection.complexReason}</span>
          <Button size="sm" variant="outline" onClick={onSwitchToCanvas}>在高级画布中精确编辑</Button>
        </div>
      ) : null}

      <ol className="space-y-2 rounded-lg border border-border bg-card p-4">
        {projection.steps.length === 0 ? (
          <li className="py-6 text-center text-sm text-muted-foreground">这个流程还没有步骤。</li>
        ) : null}
        {projection.steps.map((step, index) => (
          <StepRow
            key={step.node.id}
            step={step}
            depth={0}
            last={index === projection.steps.length - 1}
            numbering={numbering}
            catalog={catalog}
            selectedNodeId={selectedNodeId}
            onSelectNode={onSelectNode}
            onAddAfter={onAddAfter}
            onAddBranch={onAddBranch}
            onDuplicate={onDuplicate}
            onDelete={onDelete}
            onReorder={onReorder}
            onMoveTo={onMoveTo}
            onSwitchToCanvas={onSwitchToCanvas}
            runStatuses={runStatuses}
            readOnly={readOnly}
            drag={drag}
            setDrag={setDrag}
          />
        ))}
      </ol>

      {projection.unplacedNodeIds.length ? (
        <p className="rounded-lg border border-warning-border bg-warning-bg px-4 py-2.5 text-sm text-warning-fg">
          还有 {projection.unplacedNodeIds.length} 个步骤没有出现在上面的顺序里，它们仍然保留在流程中。请在高级画布中查看和编辑。
        </p>
      ) : null}
    </div>
  );
}

type StepRowProps = Omit<WorkflowV2BusinessViewProps, "definition"> & {
  step: BusinessStep;
  depth: number;
  last: boolean;
  numbering: Map<string, number>;
  drag: DragState;
  setDrag: (next: DragState) => void;
};

function StepRow(props: StepRowProps) {
  const {
    step, depth, numbering, catalog, selectedNodeId, onSelectNode,
    onAddAfter, onAddBranch, onDuplicate, onDelete, onReorder, onMoveTo,
    onSwitchToCanvas, runStatuses, readOnly, drag, setDrag,
  } = props;
  const visual = nodeVisual(step.node.type);
  const Icon = visual.icon;
  const entry = catalog.byType.get(step.node.type);
  const status = runStatuses?.[step.node.id];
  const selected = step.node.id === selectedNodeId;
  const label = nodeLabel(step.node, catalog);
  const dragging = drag.draggingId === step.node.id;
  const dropTarget = drag.overId === step.node.id && drag.draggingId !== step.node.id;

  return (
    <li className="space-y-2">
      <div
        data-business-step={step.node.id}
        data-drop-target={dropTarget ? "true" : undefined}
        className={cn(
          "flex items-start gap-3 rounded-lg border px-3 py-2.5 transition-colors",
          selected ? "border-primary bg-primary/5" : "border-border-faint hover:border-border",
          dragging ? "opacity-50" : "",
          dropTarget ? "border-primary border-dashed" : "",
        )}
        style={depth ? { marginLeft: depth * 16 } : undefined}
        onDragOver={(event) => {
          if (readOnly || !drag.draggingId) return;
          // Required for a drop to be accepted at all.
          event.preventDefault();
          if (drag.overId !== step.node.id) setDrag({ ...drag, overId: step.node.id });
        }}
        onDrop={(event) => {
          if (readOnly || !drag.draggingId) return;
          event.preventDefault();
          const moving = drag.draggingId;
          setDrag({ draggingId: null, overId: null });
          if (moving !== step.node.id) onMoveTo(moving, step.node.id);
        }}
      >
        {/* The frozen gesture is a real drag handle. The arrows below it stay as
            the keyboard/assistive equivalent — an accessible alternative, not a
            replacement. Both go through the same safe reorder owner, so a drag
            can never reach a graph the arrows would have refused. */}
        <span className="mt-0.5 flex shrink-0 flex-col items-center">
          <span
            role="button"
            tabIndex={-1}
            aria-hidden="true"
            data-drag-handle={step.node.id}
            draggable={!readOnly}
            className={cn(
              "flex size-5 items-center justify-center text-muted-foreground",
              readOnly ? "cursor-not-allowed opacity-40" : "cursor-grab active:cursor-grabbing",
            )}
            onDragStart={(event) => {
              if (readOnly) return;
              event.dataTransfer.effectAllowed = "move";
              // Some browsers refuse to start a drag without any payload.
              event.dataTransfer.setData("text/plain", step.node.id);
              setDrag({ draggingId: step.node.id, overId: null });
            }}
            onDragEnd={() => setDrag({ draggingId: null, overId: null })}
          >
            <GripVertical className="size-3.5" />
          </span>
          <Button
            size="icon"
            variant="ghost"
            className="size-5"
            aria-label={`把「${label}」往前移`}
            data-reorder={`${step.node.id}:up`}
            disabled={readOnly}
            onClick={() => onReorder(step.node.id, "up")}
          >
            <ArrowUp className="size-3.5" aria-hidden="true" />
          </Button>
          <Button
            size="icon"
            variant="ghost"
            className="size-5"
            aria-label={`把「${label}」往后移`}
            data-reorder={`${step.node.id}:down`}
            disabled={readOnly}
            onClick={() => onReorder(step.node.id, "down")}
          >
            <ArrowDown className="size-3.5" aria-hidden="true" />
          </Button>
        </span>
        <span className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full border border-border-faint text-xs text-muted-foreground">
          {numbering.get(step.node.id) ?? "-"}
        </span>
        <button
          type="button"
          className="flex min-w-0 flex-1 items-start gap-3 text-left"
          aria-current={selected ? "true" : undefined}
          onClick={() => onSelectNode(step.node.id)}
        >
          <span className={cn("flex size-8 shrink-0 items-center justify-center rounded-lg border", visual.tone)}>
            <Icon className="size-4" aria-hidden="true" />
          </span>
          <span className="min-w-0">
            <span className="flex flex-wrap items-center gap-2">
              <span className="text-body-medium text-foreground">{nodeLabel(step.node, catalog)}</span>
              {status ? (
                <Badge variant="outline" className={RUN_STATUS_TONE[status]}>{RUN_STEP_STATUS_LABELS[status]}</Badge>
              ) : null}
              {step.kind === "iteration" ? <Badge variant="secondary">逐项处理</Badge> : null}
              {step.kind === "parallel" ? <Badge variant="secondary">并行</Badge> : null}
            </span>
            <span className="mt-0.5 block text-caption-light text-muted-foreground">
              {entry?.user_description ?? ""}
            </span>
          </span>
        </button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button size="icon" variant="ghost" aria-label={`${nodeLabel(step.node, catalog)} 的更多操作`}>
              <MoreHorizontal className="size-4" aria-hidden="true" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem disabled={readOnly} onClick={() => onDuplicate(step.node.id)}>复制这一步</DropdownMenuItem>
            <DropdownMenuItem disabled={readOnly} onClick={() => onDelete(step.node.id)}>删除这一步</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      {step.kind === "iteration" ? (
        <div className="rounded-lg border border-dashed border-border-faint px-3 py-2" style={{ marginLeft: (depth + 1) * 16 }}>
          <p className="text-caption text-muted-foreground">逐项处理内部步骤</p>
          <ul className="mt-1 flex flex-wrap gap-1.5">
            {step.body.nodes.length === 0 ? (
              <li className="text-caption-light text-muted-foreground">还没有内部步骤</li>
            ) : null}
            {step.body.nodes.map((child) => (
              <li key={child.id}><Badge variant="secondary">{nodeLabel(child, catalog)}</Badge></li>
            ))}
          </ul>
          <Button size="sm" variant="ghost" className="mt-1 px-0" onClick={() => onSelectNode(step.node.id)}>
            打开逐项处理设置
          </Button>
        </div>
      ) : null}

      {step.kind === "branch" ? (
        <div className="space-y-2 rounded-lg border border-border-faint p-3" style={{ marginLeft: (depth + 1) * 16 }}>
          <p className="text-caption text-muted-foreground">分支：根据条件选择后续路径</p>
          {step.branches.map((branch) => (
            <div key={branch.port} className="space-y-2">
              <div className="flex items-center gap-2">
                <Badge variant="outline">{branch.label}</Badge>
                <ArrowRight className="size-4 text-muted-foreground" aria-hidden="true" />
                <span className="text-sm text-muted-foreground">
                  {branch.steps.length ? nodeLabel(branch.steps[0].node, catalog) : "直接继续"}
                </span>
              </div>
              {branch.steps.length ? (
                <ol className="space-y-2">
                  {branch.steps.map((child, index) => (
                    <StepRow
                      key={child.node.id}
                      {...props}
                      step={child}
                      depth={depth + 1}
                      last={index === branch.steps.length - 1}
                    />
                  ))}
                </ol>
              ) : null}
            </div>
          ))}
          <Button
            size="sm"
            variant="ghost"
            className="px-0 text-primary"
            data-add-branch={step.node.id}
            disabled={readOnly}
            onClick={() => onAddBranch(step.node.id)}
          >
            <Plus className="mr-1 size-4" aria-hidden="true" />添加分支
          </Button>
          {!step.joinNodeId ? (
            <p className="text-caption-light text-warning-fg">这些分支没有汇合到同一步，请在高级画布中确认。</p>
          ) : null}
        </div>
      ) : null}

      {step.kind === "parallel" ? (
        <div className="space-y-2 rounded-lg border border-border-faint p-3" style={{ marginLeft: (depth + 1) * 16 }}>
          <p className="text-caption text-muted-foreground">
            这一步之后有 {step.lanes.length} 条并行路径，业务视图只显示概要。
          </p>
          <ul className="flex flex-wrap gap-1.5">
            {step.lanes.map((lane) => (
              <li key={lane.port}>
                <Badge variant="secondary">
                  {lane.steps.length ? nodeLabel(lane.steps[0].node, catalog) : "空路径"}
                  {lane.steps.length > 1 ? ` 等 ${lane.steps.length} 步` : ""}
                </Badge>
              </li>
            ))}
          </ul>
          <Button size="sm" variant="outline" onClick={onSwitchToCanvas}>在高级画布中精确编辑</Button>
        </div>
      ) : null}

      {step.kind !== "branch" && step.kind !== "parallel" ? (
        <div className="flex justify-center" style={depth ? { marginLeft: depth * 16 } : undefined}>
          <Button
            size="sm"
            variant="ghost"
            className="text-primary"
            disabled={readOnly}
            onClick={() => onAddAfter(step.node.id)}
          >
            <Plus className="mr-1 size-4" aria-hidden="true" />添加下一步
          </Button>
        </div>
      ) : null}
    </li>
  );
}

export default WorkflowV2BusinessView;
