"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  reconnectEdge,
  useEdgesState,
  useNodesState,
  type Connection,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { ChevronDown, ChevronRight, GripVertical, Search } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

import {
  CONTROL_PORT,
  canAddNode,
  canConnectWorkflowV2,
  createWorkflowV2Node,
  displayNodePositions,
  nodeLabel,
  sourcePorts,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
  type WorkflowV2NodeType,
} from "./workflow-v2-definition";
import { paletteGroups, searchPalette } from "./workflow-v2-renderers";
import { RUN_STATUS_TONE, nodeVisual } from "./workflow-v2-node-visuals";
import { RUN_STEP_STATUS_LABELS, type RunStepStatus } from "./workflow-v2-copy";

export type CanvasNodeData = {
  nodeType: string;
  label: string;
  subtitle: string;
  runStatus?: RunStepStatus;
  diffChange?: "added" | "modified" | "removed";
  ports: Array<{ port: string; label: string }>;
  hasInput: boolean;
  readOnly?: boolean;
  typeLabel?: string;
};

type CanvasNode = Node<CanvasNodeData>;

const DIFF_TONE: Record<string, { className: string; label: string }> = {
  added: { className: "ring-2 ring-primary ring-offset-1", label: "新增" },
  modified: { className: "ring-2 ring-warning-border ring-offset-1", label: "修改" },
  removed: { className: "ring-2 ring-destructive ring-offset-1 opacity-70", label: "将删除" },
};

/**
 * How wide a step card is allowed to be on the canvas, in pixels.
 *
 * `min-w-[13rem]` alone was a floor, not a width: a React Flow node shrinks to
 * fit its content, and the step's own description is long enough that the card
 * grew to the full width of the canvas — one card, 506px measured, and the
 * `truncate` on its two lines never had a bound to truncate against. A graph
 * of cards that wide cannot fit any review frame, and no bounding box computed
 * from 13rem described it.
 *
 * Applied as inline bounds rather than utility classes so the constraint is a
 * property of the element itself: it is then the same fact the layout test
 * reads back and the fit arithmetic uses, instead of three copies of a number.
 */
export const WORKFLOW_V2_NODE_WIDTH = { min: 208, max: 256 } as const;

export function WorkflowV2NodeCard({ data, selected }: NodeProps<CanvasNode>) {
  const visual = nodeVisual(data.nodeType);
  const Icon = visual.icon;
  const diff = data.diffChange ? DIFF_TONE[data.diffChange] : null;
  return (
    <div
      data-testid="workflow-v2-node-card"
      style={{ minWidth: WORKFLOW_V2_NODE_WIDTH.min, maxWidth: WORKFLOW_V2_NODE_WIDTH.max }}
      className={cn(
        "rounded-lg border bg-card px-3 py-2 shadow-sm transition-shadow",
        selected ? "border-primary shadow-md" : "border-border",
        diff?.className,
      )}
    >
      {data.hasInput ? (
        <Handle type="target" position={Position.Top} id={CONTROL_PORT} isConnectable={!data.readOnly} className="!size-2.5 !bg-primary" />
      ) : null}
      <div className="flex items-start gap-2">
        <span className={cn("flex size-7 shrink-0 items-center justify-center rounded-md border", visual.tone)}>
          <Icon className="size-4" aria-hidden="true" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-foreground">{data.label}</span>
          <span className="mt-0.5 block truncate text-xs text-muted-foreground">{data.subtitle}</span>
        </span>
      </div>
      {data.readOnly ? <Badge variant="outline" className="mt-2">只读{data.typeLabel ? ` · ${data.typeLabel}` : ""}</Badge> : null}
      {data.runStatus || diff ? (
        <div className="mt-2 flex flex-wrap gap-1">
          {data.runStatus ? (
            <Badge variant="outline" className={RUN_STATUS_TONE[data.runStatus]}>
              {RUN_STEP_STATUS_LABELS[data.runStatus]}
            </Badge>
          ) : null}
          {/* Difference is expressed by icon, text, border style and colour
              together — never colour alone. */}
          {diff ? <Badge variant="outline">{diff.label}</Badge> : null}
        </div>
      ) : null}
      {data.ports.length === 1 && !data.ports[0].label ? (
        <Handle
          type="source"
          position={Position.Bottom}
          id={data.ports[0].port}
          isConnectable={!data.readOnly}
          className="!size-2.5 !bg-primary"
        />
      ) : (
        <div className="mt-2 flex flex-wrap gap-2">
          {data.ports.map((port, index) => (
            <span key={port.port} className="relative rounded border border-border-faint px-1.5 py-0.5 text-xs text-muted-foreground">
              {port.label || "下一步"}
              <Handle
                type="source"
                position={Position.Bottom}
                id={port.port}
                isConnectable={!data.readOnly}
                style={{ left: `${((index + 0.5) / Math.max(1, data.ports.length)) * 100}%` }}
                className="!size-2.5 !bg-primary"
              />
            </span>
          ))}
        </div>
      )}
      {data.ports.length === 0 ? null : null}
    </div>
  );
}

const NODE_TYPES = { workflowV2: WorkflowV2NodeCard };

function subtitleFor(
  node: WorkflowV2Definition["nodes"][number],
  catalog: WorkflowV2Catalog,
): string {
  return catalog.byType.get(node.type)?.user_description ?? "";
}

/**
 * How the graph is fitted the first time the canvas opens.
 *
 * React Flow's own defaults clamp `fitView` at `minZoom = 0.5`. A legal flow is
 * about 850px wide before it even branches, so in any host narrower than that
 * the clamp wins and `fitView` "fits" a graph that is still hanging outside the
 * frame — which is what a reviewer saw as an empty canvas with one step poking
 * past the right edge. The floor is lowered here so the fit is a real fit; the
 * constant is exported because it is what a layout test has to reason about.
 */
export const WORKFLOW_V2_FIT_VIEW = {
  minZoom: 0.2,
  /** React Flow's own default, stated explicitly so a fit can be reasoned about. */
  fitViewOptions: { padding: 0.1 },
} as const;

export type WorkflowV2CanvasProps = {
  definition: WorkflowV2Definition;
  catalog: WorkflowV2Catalog;
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string | null) => void;
  onChange: (next: WorkflowV2Definition) => void;
  readOnly?: boolean;
  runStatuses?: Record<string, RunStepStatus>;
  diffChanges?: Record<string, "added" | "modified" | "removed">;
  onBlocked?: (reason: string) => void;
  /**
   * Embedded in a fixed, clipping frame that is too small for the step library
   * — the authoring candidate's review panel.
   *
   * The host declares this; the canvas never measures the window, because a
   * viewport-width media query is exactly what got this wrong: at 1280 the
   * library opened inside a 540px review column, took 16rem of it and pushed
   * the graph out of the remaining strip. A step added there could not be
   * configured either — the review panel has no inspector — so it is the
   * library, not the graph, that does not belong in this frame.
   */
  embedded?: boolean;
};

/**
 * The advanced canvas.
 *
 * Dragging a node only moves it on the canvas; execution order comes from the
 * connections. Every connect / reconnect goes through `canConnectWorkflowV2`
 * first, so a type, cycle or illegal-merge problem is refused at the gesture
 * rather than at save time.
 */
export function WorkflowV2Canvas({
  definition,
  catalog,
  selectedNodeId,
  onSelectNode,
  onChange,
  readOnly = false,
  runStatuses,
  diffChanges,
  onBlocked,
  embedded = false,
}: WorkflowV2CanvasProps) {
  const [paletteQuery, setPaletteQuery] = useState("");
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});

  // Stored positions when they are usable, a deterministic grid when they are
  // not: a graph whose steps all sit at {0,0} must still open readable.
  const drawnPositions = useMemo(() => displayNodePositions(definition), [definition]);

  const flowNodes = useMemo<CanvasNode[]>(() => definition.nodes.map((node) => ({
    id: node.id,
    type: "workflowV2",
    position: drawnPositions.get(node.id) ?? node.position,
    selected: node.id === selectedNodeId,
    data: {
      nodeType: node.type,
      label: nodeLabel(node, catalog),
      subtitle: subtitleFor(node, catalog),
      runStatus: runStatuses?.[node.id],
      diffChange: diffChanges?.[node.id],
      ports: sourcePorts(node, catalog),
      hasInput: (catalog.byType.get(node.type)?.input_ports ?? []).length > 0,
    },
  })), [catalog, definition.nodes, diffChanges, drawnPositions, runStatuses, selectedNodeId]);

  const flowEdges = useMemo<Edge[]>(() => definition.edges.map((edge) => {
    const source = definition.nodes.find((node) => node.id === edge.source);
    const port = source ? sourcePorts(source, catalog).find((item) => item.port === edge.source_port) : undefined;
    return {
      id: edge.id,
      source: edge.source,
      sourceHandle: edge.source_port,
      target: edge.target,
      targetHandle: CONTROL_PORT,
      label: port?.label || undefined,
      markerEnd: { type: MarkerType.ArrowClosed },
    };
  }), [catalog, definition.edges, definition.nodes]);

  const [nodes, setNodes, onNodesChange] = useNodesState<CanvasNode>(flowNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>(flowEdges);

  useEffect(() => { setNodes(flowNodes); }, [flowNodes, setNodes]);
  useEffect(() => { setEdges(flowEdges); }, [flowEdges, setEdges]);

  const commitPositions = useCallback(() => {
    if (readOnly) return;
    const byId = new Map(nodes.map((node) => [node.id, node.position]));
    onChange({
      ...definition,
      nodes: definition.nodes.map((node) => ({ ...node, position: byId.get(node.id) ?? node.position })),
    });
  }, [definition, nodes, onChange, readOnly]);

  const connect = useCallback((connection: Connection) => {
    if (readOnly) return;
    const candidate = {
      source: connection.source ?? "",
      source_port: connection.sourceHandle ?? "default",
      target: connection.target ?? "",
    };
    const check = canConnectWorkflowV2(definition, catalog, candidate);
    if (!check.ok) {
      onBlocked?.(check.reason ?? "这条流转暂时不能连接");
      return;
    }
    onChange({
      ...definition,
      edges: [...definition.edges, {
        id: `${candidate.source}__${candidate.source_port}__${candidate.target}`,
        source: candidate.source,
        source_port: candidate.source_port,
        target: candidate.target,
        target_port: CONTROL_PORT,
      }],
    });
  }, [catalog, definition, onBlocked, onChange, readOnly]);

  const reconnect = useCallback((oldEdge: Edge, connection: Connection) => {
    if (readOnly) return;
    const withoutOld: WorkflowV2Definition = {
      ...definition,
      edges: definition.edges.filter((edge) => edge.id !== oldEdge.id),
    };
    const candidate = {
      source: connection.source ?? "",
      source_port: connection.sourceHandle ?? "default",
      target: connection.target ?? "",
    };
    const check = canConnectWorkflowV2(withoutOld, catalog, candidate);
    if (!check.ok) {
      onBlocked?.(check.reason ?? "这条流转暂时不能改动");
      return;
    }
    setEdges((current) => reconnectEdge(oldEdge, connection, current));
    onChange({
      ...withoutOld,
      edges: [...withoutOld.edges, {
        id: `${candidate.source}__${candidate.source_port}__${candidate.target}`,
        source: candidate.source,
        source_port: candidate.source_port,
        target: candidate.target,
        target_port: CONTROL_PORT,
      }],
    });
  }, [catalog, definition, onBlocked, onChange, readOnly, setEdges]);

  const deleteEdges = useCallback((deleted: Edge[]) => {
    if (readOnly) return;
    const removed = new Set(deleted.map((edge) => edge.id));
    onChange({ ...definition, edges: definition.edges.filter((edge) => !removed.has(edge.id)) });
  }, [definition, onChange, readOnly]);

  const deleteNodes = useCallback((deleted: Node[]) => {
    if (readOnly) return;
    const removed = new Set(deleted.map((node) => node.id));
    const protectedIds = definition.nodes
      .filter((node) => node.type === "start_input" || node.type === "output")
      .map((node) => node.id);
    if (protectedIds.some((id) => removed.has(id))) {
      onBlocked?.("开始步骤和输出步骤不能删除");
      return;
    }
    onChange({
      ...definition,
      nodes: definition.nodes.filter((node) => !removed.has(node.id)),
      edges: definition.edges.filter((edge) => !removed.has(edge.source) && !removed.has(edge.target)),
    });
  }, [definition, onBlocked, onChange, readOnly]);

  const addNode = useCallback((type: WorkflowV2NodeType) => {
    if (readOnly) return;
    const check = canAddNode(definition, catalog, type);
    if (!check.ok) {
      onBlocked?.(check.reason ?? "暂时不能添加这个步骤");
      return;
    }
    const created = createWorkflowV2Node(type, catalog, {
      x: 160 + (definition.nodes.length % 4) * 60,
      y: 120 + definition.nodes.length * 90,
    });
    onChange({ ...definition, nodes: [...definition.nodes, created] });
    onSelectNode(created.id);
  }, [catalog, definition, onBlocked, onChange, onSelectNode, readOnly]);

  const groups = useMemo(
    () => searchPalette(catalog, paletteGroups(catalog), paletteQuery),
    [catalog, paletteQuery],
  );

  return (
    /*
     * Embedded, the canvas fills its host and never floors itself.
     *
     * It used to carry `min-h-[32rem]` here *and* on the graph panel, and the
     * single grid row was sized by whichever child was tallest — the step
     * library, whose content runs past 800px. Inside a frame that clips at
     * 32rem that made the graph panel taller than the frame, so `fitView`
     * centred the flow in a box whose lower half was cut off: a blank canvas
     * with the steps sitting underneath it. `grid-rows-[minmax(0,1fr)]` plus
     * `min-h-0` is what stops a child's content from deciding the row height,
     * so the panel is exactly as tall as the frame the user can see.
     *
     * A page-hosted canvas keeps the floor it always had: its host only sets a
     * `min-height`, so a percentage height there resolves to content and the
     * canvas would otherwise collapse whenever the step library is hidden.
     */
    <div
      data-testid="workflow-v2-canvas-root"
      data-canvas-frame={embedded ? "embedded" : "page"}
      className={cn(
        "grid h-full grid-cols-1 gap-3",
        embedded
          ? "min-h-0 grid-rows-[minmax(0,1fr)] overflow-hidden"
          : "min-h-[32rem] lg:grid-cols-[16rem_minmax(0,1fr)]",
      )}
    >
      {embedded ? null : (
        <aside className="hidden min-h-0 flex-col rounded-lg border border-border bg-card lg:flex" aria-label="节点库">
          <div className="border-b border-border p-3">
            <h3 className="mb-2 text-sm font-medium">节点库</h3>
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <Input
                aria-label="搜索节点"
                className="h-8 pl-8"
                placeholder="搜索节点"
                value={paletteQuery}
                onChange={(event) => setPaletteQuery(event.target.value)}
              />
            </div>
          </div>
          <div className="flex-1 space-y-3 overflow-y-auto p-3">
            {groups.map((group) => {
              const isCollapsed = collapsed[group.id] ?? false;
              return (
                <section key={group.id}>
                  <button
                    type="button"
                    className="flex w-full items-center justify-between rounded px-1 py-1 text-xs font-medium text-muted-foreground hover:text-foreground"
                    aria-expanded={!isCollapsed}
                    onClick={() => setCollapsed((current) => ({ ...current, [group.id]: !isCollapsed }))}
                  >
                    {group.title}
                    {isCollapsed ? <ChevronRight className="size-4" aria-hidden="true" /> : <ChevronDown className="size-4" aria-hidden="true" />}
                  </button>
                  {isCollapsed ? null : (
                    <ul className="mt-1 space-y-1">
                      {group.types.map((type) => {
                        const entry = catalog.byType.get(type);
                        if (!entry) return null;
                        const visual = nodeVisual(type);
                        const Icon = visual.icon;
                        return (
                          <li key={type}>
                            <button
                              type="button"
                              disabled={readOnly}
                              data-palette-node={type}
                              className="flex w-full items-start gap-2 rounded-md border border-border-faint px-2 py-2 text-left hover:border-primary/40 hover:bg-secondary disabled:opacity-50"
                              onClick={() => addNode(type)}
                            >
                              <span className={cn("flex size-6 shrink-0 items-center justify-center rounded border", visual.tone)}>
                                <Icon className="size-3.5" aria-hidden="true" />
                              </span>
                              <span className="min-w-0">
                                <span className="block truncate text-sm text-foreground">{entry.user_label}</span>
                                <span className="block truncate text-xs text-muted-foreground">{entry.user_description}</span>
                              </span>
                              <GripVertical className="ml-auto size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </section>
              );
            })}
          </div>
          <p className="border-t border-border px-3 py-2 text-xs text-muted-foreground">
            点击节点加入画布，然后从下方端口拖出连线决定流程走向。
          </p>
        </aside>
      )}

      <div
        data-testid="workflow-v2-canvas-panel"
        className={cn(
          "h-full overflow-hidden rounded-lg border border-border bg-card",
          embedded ? "min-h-0" : "min-h-[32rem]",
        )}
      >
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={NODE_TYPES}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onNodeDragStop={commitPositions}
          onConnect={connect}
          onReconnect={reconnect}
          onEdgesDelete={deleteEdges}
          onNodesDelete={deleteNodes}
          onNodeClick={(_, node) => onSelectNode(node.id)}
          onPaneClick={() => onSelectNode(null)}
          nodesConnectable={!readOnly}
          nodesDraggable={!readOnly}
          elementsSelectable
          fitView
          fitViewOptions={WORKFLOW_V2_FIT_VIEW.fitViewOptions}
          minZoom={WORKFLOW_V2_FIT_VIEW.minZoom}
          proOptions={{ hideAttribution: true }}
        >
          <Background />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
    </div>
  );
}

export default WorkflowV2Canvas;
