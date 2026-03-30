"use client";

import { memo, useEffect, useMemo, useRef } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type ReactFlowInstance,
  useEdgesState,
  useNodesState,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { Boxes, CircleCheckBig, CircleSlash, GitBranch, Play, RotateCcw } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  type WorkflowConditionDraft,
  type WorkflowStepDraft,
} from "./workflow-definition";

type WorkflowCanvasProps = {
  steps: WorkflowStepDraft[];
  condition: WorkflowConditionDraft | null;
  nodeFeedback?: Record<string, { issueCount: number; warningCount: number }>;
  selectedNodeId?: string | null;
  onSelectNode?: (nodeId: string | null) => void;
};

type CanvasNodeData = {
  label: string;
  subtitle?: string;
  tone: "start" | "skill" | "condition" | "end";
  issueCount?: number;
  warningCount?: number;
};

type WorkflowCanvasNode = Node<CanvasNodeData>;

type PositionedGraph = {
  nodes: WorkflowCanvasNode[];
  edges: Array<Edge>;
};

const START_NODE_ID = "start_1";
const END_NODE_ID = "end_1";
const CANVAS_X_GAP = 250;
const CANVAS_MAIN_Y = 165;
const CANVAS_BRANCH_YES = 56;
const CANVAS_BRANCH_NO = 302;
const FIT_VIEW_OPTIONS = { padding: 0.18, maxZoom: 1.05, duration: 250 } as const;

function createNode(
  id: string,
  position: { x: number; y: number },
  data: CanvasNodeData,
): WorkflowCanvasNode {
  return {
    id,
    type: data.tone,
    position,
    data,
    draggable: true,
  };
}

function createEdge(source: string, target: string, sourceHandle?: string): Edge {
  return {
    id: sourceHandle ? `${source}__${sourceHandle}__${target}` : `${source}__${target}`,
    source,
    target,
    sourceHandle,
    type: "smoothstep",
    animated: false,
    markerEnd: {
      type: MarkerType.ArrowClosed,
      width: 18,
      height: 18,
    },
    ...(sourceHandle ? { label: sourceHandle.toUpperCase() } : {}),
  };
}

function getPositionedGraph(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
  nodeFeedback: Record<string, { issueCount: number; warningCount: number }>,
): PositionedGraph {
  const nodes: WorkflowCanvasNode[] = [];
  const edges: Array<Edge> = [];

  const startX = 40;
  nodes.push(createNode(START_NODE_ID, { x: startX, y: CANVAS_MAIN_Y }, {
    label: "Start",
    subtitle: "工作流输入",
    tone: "start",
  }));

  let currentX = startX + CANVAS_X_GAP;
  for (const [index, step] of steps.entries()) {
    const feedback = nodeFeedback[step.nodeId];
    nodes.push(createNode(step.nodeId, { x: currentX, y: CANVAS_MAIN_Y }, {
      label: step.skillName || `主流程 Step ${index + 1}`,
      subtitle: step.inputMode === "template" ? "模板输入" : "prev_output",
      tone: "skill",
      issueCount: feedback?.issueCount ?? 0,
      warningCount: feedback?.warningCount ?? 0,
    }));
    edges.push(createEdge(index === 0 ? START_NODE_ID : steps[index - 1]!.nodeId, step.nodeId));
    currentX += CANVAS_X_GAP;
  }

  if (!condition) {
    nodes.push(createNode(END_NODE_ID, { x: currentX, y: CANVAS_MAIN_Y }, {
      label: "End",
      subtitle: steps.length > 0 ? "主流程结束" : "等待编排",
      tone: "end",
    }));
    edges.push(createEdge(steps.length > 0 ? steps[steps.length - 1]!.nodeId : START_NODE_ID, END_NODE_ID));
    return { nodes, edges };
  }

  const conditionFeedback = nodeFeedback[condition.nodeId];
  nodes.push(createNode(condition.nodeId, { x: currentX, y: CANVAS_MAIN_Y }, {
    label: "条件判断",
    subtitle: condition.conditionType === "is_success"
      ? "按执行结果分流"
      : condition.conditionValue.trim() || "等待填写条件值",
    tone: "condition",
    issueCount: conditionFeedback?.issueCount ?? 0,
    warningCount: conditionFeedback?.warningCount ?? 0,
  }));
  edges.push(createEdge(steps.length > 0 ? steps[steps.length - 1]!.nodeId : START_NODE_ID, condition.nodeId));

  const longestBranch = Math.max(condition.yesSteps.length, condition.noSteps.length, 1);
  const endX = currentX + CANVAS_X_GAP * (longestBranch + 1);
  nodes.push(createNode(END_NODE_ID, { x: endX, y: CANVAS_MAIN_Y }, {
    label: "End",
    subtitle: "分支汇总结束",
    tone: "end",
  }));

  let yesPrev = condition.nodeId;
  let yesX = currentX + CANVAS_X_GAP;
  if (condition.yesSteps.length === 0) {
    edges.push(createEdge(condition.nodeId, END_NODE_ID, "yes"));
  } else {
    for (const [index, step] of condition.yesSteps.entries()) {
      const feedback = nodeFeedback[step.nodeId];
      nodes.push(createNode(step.nodeId, { x: yesX, y: CANVAS_BRANCH_YES }, {
        label: step.skillName || `YES ${index + 1}`,
        subtitle: step.inputMode === "template" ? "模板输入" : "prev_output",
        tone: "skill",
        issueCount: feedback?.issueCount ?? 0,
        warningCount: feedback?.warningCount ?? 0,
      }));
      edges.push(createEdge(yesPrev, step.nodeId, yesPrev === condition.nodeId ? "yes" : undefined));
      yesPrev = step.nodeId;
      yesX += CANVAS_X_GAP;
    }
    edges.push(createEdge(yesPrev, END_NODE_ID));
  }

  let noPrev = condition.nodeId;
  let noX = currentX + CANVAS_X_GAP;
  if (condition.noSteps.length === 0) {
    edges.push(createEdge(condition.nodeId, END_NODE_ID, "no"));
  } else {
    for (const [index, step] of condition.noSteps.entries()) {
      const feedback = nodeFeedback[step.nodeId];
      nodes.push(createNode(step.nodeId, { x: noX, y: CANVAS_BRANCH_NO }, {
        label: step.skillName || `NO ${index + 1}`,
        subtitle: step.inputMode === "template" ? "模板输入" : "prev_output",
        tone: "skill",
        issueCount: feedback?.issueCount ?? 0,
        warningCount: feedback?.warningCount ?? 0,
      }));
      edges.push(createEdge(noPrev, step.nodeId, noPrev === condition.nodeId ? "no" : undefined));
      noPrev = step.nodeId;
      noX += CANVAS_X_GAP;
    }
    edges.push(createEdge(noPrev, END_NODE_ID));
  }

  return { nodes, edges };
}

function mergeNodePositions(
  previous: WorkflowCanvasNode[],
  next: WorkflowCanvasNode[],
): WorkflowCanvasNode[] {
  const previousPositions = new Map(previous.map((node) => [node.id, node.position]));
  return next.map((node) => ({
    ...node,
    position: previousPositions.get(node.id) ?? node.position,
  }));
}

const toneClasses: Record<CanvasNodeData["tone"], string> = {
  start: "border-success-border bg-success-bg text-success-fg",
  skill: "border-border/80 bg-background text-foreground",
  condition: "border-info-border bg-info-bg text-info-fg",
  end: "border-warning-border bg-warning-bg text-warning-fg",
};

const FlowNodeCard = memo(function FlowNodeCard({
  data,
  selected,
}: NodeProps<WorkflowCanvasNode>) {
  return (
    <div
      className={cn(
        "min-w-[170px] rounded-2xl border px-4 py-3 shadow-sm transition-all",
        toneClasses[data.tone],
        selected ? "ring-2 ring-info/40 shadow-md" : "ring-0",
      )}
    >
      {data.tone === "start" ? <Handle type="source" position={Position.Right} className="!h-3 !w-3 !border-0 !bg-success" /> : null}
      {data.tone === "end" ? <Handle type="target" position={Position.Left} className="!h-3 !w-3 !border-0 !bg-warning" /> : null}
      {data.tone === "skill" ? (
        <>
          <Handle type="target" position={Position.Left} className="!h-3 !w-3 !border-0 !bg-muted-foreground" />
          <Handle type="source" position={Position.Right} className="!h-3 !w-3 !border-0 !bg-primary" />
        </>
      ) : null}
      {data.tone === "condition" ? (
        <>
          <Handle type="target" position={Position.Left} className="!h-3 !w-3 !border-0 !bg-info" />
          <Handle
            id="yes"
            type="source"
            position={Position.Right}
            style={{ top: "38%" }}
            className="!h-3 !w-3 !border-0 !bg-success"
          />
          <Handle
            id="no"
            type="source"
            position={Position.Right}
            style={{ top: "68%" }}
            className="!h-3 !w-3 !border-0 !bg-warning"
          />
        </>
      ) : null}

      <div className="flex items-start gap-2">
        <div className="mt-0.5 shrink-0">
          {data.tone === "start" ? <Play className="h-4 w-4" /> : null}
          {data.tone === "skill" ? <Boxes className="h-4 w-4 text-muted-foreground" /> : null}
          {data.tone === "condition" ? <GitBranch className="h-4 w-4" /> : null}
          {data.tone === "end" ? <CircleSlash className="h-4 w-4" /> : null}
        </div>
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-semibold">{data.label}</div>
          {data.subtitle ? (
            <div className="mt-1 text-xs leading-5 text-muted-foreground">{data.subtitle}</div>
          ) : null}
        </div>
      </div>

      {data.issueCount || data.warningCount ? (
        <div className="mt-3 flex flex-wrap gap-1">
          {data.issueCount ? (
            <span className="rounded-full border border-danger-border bg-danger-bg px-2 py-0.5 text-[11px] font-medium text-danger-fg">
              待补齐 {data.issueCount}
            </span>
          ) : null}
          {data.warningCount ? (
            <span className="rounded-full border border-warning-border bg-warning-bg px-2 py-0.5 text-[11px] font-medium text-warning-fg">
              提醒 {data.warningCount}
            </span>
          ) : null}
        </div>
      ) : null}

      {data.tone === "end" ? (
        <div className="mt-3 flex items-center gap-1 text-[11px] text-warning-fg">
          <CircleCheckBig className="h-3.5 w-3.5" />
          结束节点
        </div>
      ) : null}
    </div>
  );
});

const nodeTypes = {
  start: FlowNodeCard,
  skill: FlowNodeCard,
  condition: FlowNodeCard,
  end: FlowNodeCard,
};

export function WorkflowCanvas({
  steps,
  condition,
  nodeFeedback = {},
  selectedNodeId,
  onSelectNode,
}: WorkflowCanvasProps) {
  const graph = useMemo(
    () => getPositionedGraph(steps, condition, nodeFeedback),
    [condition, nodeFeedback, steps],
  );
  const topologySignature = useMemo(
    () => JSON.stringify({
      main: steps.map((step) => step.nodeId),
      condition: condition
        ? {
          id: condition.nodeId,
          yes: condition.yesSteps.map((step) => step.nodeId),
          no: condition.noSteps.map((step) => step.nodeId),
        }
        : null,
    }),
    [condition, steps],
  );
  const [nodes, setNodes, onNodesChange] = useNodesState<WorkflowCanvasNode>(graph.nodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(graph.edges);
  const reactFlowRef = useRef<ReactFlowInstance<WorkflowCanvasNode, Edge> | null>(null);

  function fitCanvasToGraph() {
    if (!reactFlowRef.current) {
      return;
    }

    const frame = window.requestAnimationFrame(() => {
      reactFlowRef.current?.fitView(FIT_VIEW_OPTIONS);
    });

    return () => {
      window.cancelAnimationFrame(frame);
    };
  }

  useEffect(() => {
    setNodes((current) => mergeNodePositions(current, graph.nodes));
    setEdges(graph.edges);
  }, [graph.edges, graph.nodes, setEdges, setNodes]);

  useEffect(() => {
    return fitCanvasToGraph();
  }, [topologySignature]);

  function resetCanvasLayout() {
    setNodes(graph.nodes);
    setEdges(graph.edges);
    fitCanvasToGraph();
  }

  useEffect(() => {
    if (!selectedNodeId) {
      setNodes((current) => current.map((node) => ({ ...node, selected: false })));
      return;
    }
    setNodes((current) => current.map((node) => ({ ...node, selected: node.id === selectedNodeId })));
  }, [selectedNodeId, setNodes]);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="outline">Start / End</Badge>
        <Badge variant="secondary">Skill</Badge>
        <Badge variant="info">Condition</Badge>
        <div className="ml-auto flex flex-wrap items-center justify-end gap-2 text-xs text-muted-foreground">
          <span>点击节点可定位到对应编辑表单。</span>
          <span>拖拽仅调整当前画布布局，不会写入 workflow 定义。</span>
          <Button type="button" variant="outline" size="sm" onClick={resetCanvasLayout}>
            <RotateCcw className="h-3.5 w-3.5" />
            重置布局
          </Button>
        </div>
      </div>
      <div className="h-[460px] overflow-hidden rounded-[24px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(15,118,110,0.08),transparent_30%),linear-gradient(180deg,rgba(255,255,255,0.92),rgba(245,245,245,0.88))]">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          onInit={(instance) => {
            reactFlowRef.current = instance;
          }}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onNodeClick={(_, node) => onSelectNode?.(node.id)}
          onPaneClick={() => onSelectNode?.(null)}
          fitView
          fitViewOptions={FIT_VIEW_OPTIONS}
          proOptions={{ hideAttribution: true }}
          nodesConnectable={false}
          elementsSelectable
          minZoom={0.35}
          maxZoom={1.4}
        >
          <MiniMap
            pannable
            zoomable
            className="!rounded-2xl !border !border-border/70 !bg-background/95"
            nodeColor={(node) => {
              if (node.type === "start") return "var(--success)";
              if (node.type === "condition") return "var(--info)";
              if (node.type === "end") return "var(--warning)";
              return "var(--foreground)";
            }}
          />
          <Controls className="!rounded-2xl !border !border-border/70 !bg-background/95 !shadow-sm" showInteractive={false} />
          <Background gap={18} size={1} color="rgba(38,38,38,0.08)" />
        </ReactFlow>
      </div>
    </div>
  );
}
