"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  reconnectEdge,
  useEdgesState,
  useNodesState,
  type Connection,
  type Edge,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
} from "@xyflow/react";
import {
  BookOpen,
  Bot,
  Braces,
  FileOutput,
  GitBranch,
  GripVertical,
  PlayCircle,
  Puzzle,
  Trash2,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import { listAvailableSkillsForWorkflow, type WorkflowAvailableSkill } from "@/lib/api";
import {
  GENERAL_NODE_REGISTRY,
  canConnectGeneralWorkflow,
  generalWorkflowBranchLabel,
  generalWorkflowNodeRunStatuses,
  validateGeneralWorkflowForCanvas,
  type GeneralWorkflowDefinition,
  type GeneralWorkflowEdge,
  type GeneralWorkflowNode,
  type GeneralWorkflowNodeRunStatus,
  type GeneralWorkflowRuntimeSnapshot,
  type GeneralWorkflowNodeType,
} from "./general-workflow-definition";

type CanvasNodeData = {
  nodeType: GeneralWorkflowNodeType;
  label: string;
  subtitle: string;
  runStatus?: GeneralWorkflowNodeRunStatus;
};

type CanvasNode = Node<CanvasNodeData>;

const TYPE_META: Record<GeneralWorkflowNodeType, { icon: typeof PlayCircle; tone: string }> = {
  start_input: { icon: PlayCircle, tone: "border-emerald-200 bg-emerald-50 text-emerald-700" },
  knowledge_retrieval: { icon: BookOpen, tone: "border-teal-200 bg-teal-50 text-teal-700" },
  llm: { icon: Bot, tone: "border-violet-200 bg-violet-50 text-violet-700" },
  skill: { icon: Puzzle, tone: "border-orange-200 bg-orange-50 text-orange-700" },
  condition: { icon: GitBranch, tone: "border-indigo-200 bg-indigo-50 text-indigo-700" },
  output: { icon: FileOutput, tone: "border-amber-200 bg-amber-50 text-amber-700" },
};

function nodeSubtitle(node: GeneralWorkflowNode): string {
  const data = node.data;
  if (node.type === "knowledge_retrieval") return `${Array.isArray(data.doc_ids) ? data.doc_ids.length : 0} 份资料 · 产生来源`;
  if (node.type === "llm") return String(data.prompt_template || "配置模型提示词").slice(0, 42);
  if (node.type === "skill") return String(data.skill_name || data.skill_id || "选择已发布 Skill");
  if (node.type === "condition") return `${String(data.operator || "exists")} · Yes / No`;
  if (node.type === "output") return `${Array.isArray(data.fields) ? data.fields.length : 0} 个输出字段`;
  return `${Array.isArray(data.fields) ? data.fields.length : 0} 个输入字段`;
}

function WorkflowNodeCard({ data, selected }: NodeProps<CanvasNode>) {
  const meta = TYPE_META[data.nodeType];
  const Icon = meta.icon;
  const condition = data.nodeType === "condition";
  const runMeta = data.runStatus ? {
    running: { label: "运行中", className: "border-sky-300 bg-sky-50 text-sky-700" },
    success: { label: "成功", className: "border-emerald-300 bg-emerald-50 text-emerald-700" },
    failed: { label: "失败", className: "border-rose-300 bg-rose-50 text-rose-700" },
    not_executed: { label: "未执行", className: "border-slate-200 bg-slate-50 text-slate-500" },
  }[data.runStatus] : null;
  return (
    <div className={cn(
      "relative min-w-[220px] rounded-xl border bg-card px-4 py-3 shadow-sm transition",
      selected && "border-primary ring-2 ring-primary/15",
      data.runStatus === "running" && "border-sky-400 ring-2 ring-sky-200",
      data.runStatus === "success" && "border-emerald-300",
      data.runStatus === "failed" && "border-rose-400 ring-2 ring-rose-100",
      data.runStatus === "not_executed" && "border-dashed opacity-75",
    )}>
      {data.nodeType !== "start_input" ? <Handle type="target" position={Position.Left} className="!h-3 !w-3 !border-2 !border-background !bg-slate-500" /> : null}
      <div className="flex items-start gap-3">
        <span className={cn("flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border", meta.tone)}>
          <Icon className="h-4.5 w-4.5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2"><p className="min-w-0 flex-1 truncate text-sm font-semibold">{data.label}</p>{runMeta ? <span className={cn("shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-medium", runMeta.className)}>{runMeta.label}</span> : null}</div>
          <p className="mt-1 max-w-[150px] truncate text-xs text-muted-foreground">{data.subtitle}</p>
        </div>
      </div>
      {condition ? (
        <>
          <Handle id="yes" type="source" position={Position.Right} style={{ top: "38%" }} className="!h-3 !w-3 !border-2 !border-background !bg-emerald-500" />
          <Handle id="no" type="source" position={Position.Right} style={{ top: "72%" }} className="!h-3 !w-3 !border-2 !border-background !bg-rose-500" />
          <span className="absolute -right-10 top-[27%] text-[10px] font-medium text-emerald-600">Yes</span>
          <span className="absolute -right-9 top-[61%] text-[10px] font-medium text-rose-600">No</span>
        </>
      ) : data.nodeType !== "output" ? (
        <Handle type="source" position={Position.Right} className="!h-3 !w-3 !border-2 !border-background !bg-primary" />
      ) : null}
    </div>
  );
}

const NODE_TYPES = { workflowNode: WorkflowNodeCard };

function defaultData(type: GeneralWorkflowNodeType, definition: GeneralWorkflowDefinition): Record<string, unknown> {
  const startId = definition.nodes.find((node) => node.type === "start_input")?.id ?? "start_1";
  const upstream = [...definition.nodes].reverse().find((node) => node.type !== "output")?.id ?? startId;
  const base = { label: GENERAL_NODE_REGISTRY[type].label };
  if (type === "start_input") return { ...base, fields: [{ key: "text", label: "输入", type: "text", required: true }] };
  if (type === "knowledge_retrieval") return { ...base, query_ref: { node_id: upstream, path: "$.text" }, doc_ids: [] };
  if (type === "llm") return { ...base, prompt_template: "请根据输入完成任务：{{input}}", input_refs: { input: { node_id: upstream, path: "$" } } };
  if (type === "skill") return { ...base, skill_id: "", skill_name: "", input_mapping: {} };
  if (type === "condition") return { ...base, left: { node_id: upstream, path: "$" }, operator: "exists" };
  return { ...base, fields: [{ key: "result", label: "结果", sources: [{ node_id: upstream, path: "$" }], required: true, primary: true }] };
}

function JsonEditor({
  label,
  value,
  onChange,
  rows = 6,
  disabled = false,
}: {
  label: string;
  value: unknown;
  onChange: (value: unknown) => void;
  rows?: number;
  disabled?: boolean;
}) {
  const [text, setText] = useState(() => JSON.stringify(value ?? {}, null, 2));
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setText(JSON.stringify(value ?? {}, null, 2)), [value]);
  return (
    <label className="block space-y-2 text-sm">
      <span className="font-medium">{label}</span>
      <Textarea
        value={text}
        rows={rows}
        disabled={disabled}
        className="font-mono text-xs"
        onChange={(event) => setText(event.target.value)}
        onBlur={() => {
          try {
            onChange(JSON.parse(text));
            setError(null);
          } catch {
            setError("JSON 格式不正确");
          }
        }}
      />
      {error ? <span className="text-xs text-destructive">{error}</span> : null}
    </label>
  );
}

export function GeneralWorkflowCanvas({
  definition,
  onChange,
  readOnly = false,
  initialSelectedNodeId = null,
  runtimeSnapshot = null,
}: {
  definition: GeneralWorkflowDefinition;
  onChange: (definition: GeneralWorkflowDefinition) => void;
  readOnly?: boolean;
  initialSelectedNodeId?: string | null;
  runtimeSnapshot?: GeneralWorkflowRuntimeSnapshot | null;
}) {
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(initialSelectedNodeId);
  const [notice, setNotice] = useState<string | null>(null);
  const [flow, setFlow] = useState<ReactFlowInstance<CanvasNode, Edge> | null>(null);
  const [skills, setSkills] = useState<WorkflowAvailableSkill[]>([]);
  const runStatuses = useMemo(
    () => generalWorkflowNodeRunStatuses(definition.nodes.map((node) => node.id), runtimeSnapshot),
    [definition.nodes, runtimeSnapshot],
  );
  const canvasNodes = useMemo<CanvasNode[]>(() => definition.nodes.map((node, index) => ({
    id: node.id,
    type: "workflowNode",
    position: node.position ?? { x: 90 + (index % 3) * 300, y: 90 + Math.floor(index / 3) * 170 },
    data: {
      nodeType: node.type,
      label: String(node.data.label || GENERAL_NODE_REGISTRY[node.type].label),
      subtitle: nodeSubtitle(node),
      runStatus: runStatuses[node.id],
    },
    deletable: !readOnly && !["start_input", "output"].includes(node.type),
    draggable: !readOnly,
  })), [definition.nodes, readOnly, runStatuses]);
  const canvasEdges = useMemo<Edge[]>(() => definition.edges.map((edge) => ({
    ...edge,
    type: "smoothstep",
    markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18 },
    label: edge.sourceHandle === "yes" ? "满足" : edge.sourceHandle === "no" ? "不满足" : undefined,
    labelStyle: { fontSize: 11, fontWeight: 600 },
  })), [definition.edges]);
  const [nodes, setNodes, onNodesChange] = useNodesState<CanvasNode>(canvasNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>(canvasEdges);

  useEffect(() => setNodes(canvasNodes), [canvasNodes, setNodes]);
  useEffect(() => setEdges(canvasEdges), [canvasEdges, setEdges]);
  useEffect(() => {
    if (!readOnly) void listAvailableSkillsForWorkflow("user").then(setSkills).catch(() => setSkills([]));
  }, [readOnly]);

  const emit = useCallback((nextNodes: GeneralWorkflowNode[], nextEdges = definition.edges) => {
    onChange({ ...definition, nodes: nextNodes, edges: nextEdges, frozen_versions: null });
  }, [definition, onChange]);

  const updateNodeData = useCallback((nodeId: string, patch: Record<string, unknown>) => {
    emit(definition.nodes.map((node) => node.id === nodeId ? { ...node, data: { ...node.data, ...patch } } : node));
  }, [definition.nodes, emit]);

  const connect = useCallback((connection: Connection) => {
    if (readOnly || !connection.source || !connection.target) return;
    const verdict = canConnectGeneralWorkflow(definition, connection);
    if (!verdict.ok) {
      setNotice(verdict.reason ?? "无法连接这两个节点");
      return;
    }
    const edge: GeneralWorkflowEdge = {
      id: `${connection.source}__${connection.sourceHandle ?? "main"}__${connection.target}`,
      source: connection.source,
      target: connection.target,
      ...(connection.sourceHandle === "yes" || connection.sourceHandle === "no" ? { sourceHandle: connection.sourceHandle } : {}),
    };
    onChange({ ...definition, edges: [...definition.edges, edge], frozen_versions: null });
    setNotice(null);
  }, [definition, onChange, readOnly]);

  const reconnect = useCallback((oldEdge: Edge, connection: Connection) => {
    if (readOnly || !connection.source || !connection.target) return;
    const base = { ...definition, edges: definition.edges.filter((edge) => edge.id !== oldEdge.id) };
    const verdict = canConnectGeneralWorkflow(base, connection);
    if (!verdict.ok) {
      setNotice(verdict.reason ?? "无法重新连接");
      return;
    }
    const next = reconnectEdge(oldEdge, connection, edges);
    setEdges(next);
    onChange({ ...definition, edges: next.map((edge) => ({ id: edge.id, source: edge.source, target: edge.target, ...(edge.sourceHandle === "yes" || edge.sourceHandle === "no" ? { sourceHandle: edge.sourceHandle } : {}) })), frozen_versions: null });
    setNotice(null);
  }, [definition, edges, onChange, readOnly, setEdges]);

  const addNode = useCallback((type: GeneralWorkflowNodeType, position?: { x: number; y: number }) => {
    if (readOnly) return;
    if (type === "start_input" && definition.nodes.some((node) => node.type === type)) return setNotice("只能有一个开始输入节点");
    if (type === "output" && definition.nodes.some((node) => node.type === type)) return setNotice("只能有一个输出节点");
    const count = definition.nodes.filter((node) => node.type === type).length + 1;
    const id = `${type}_${Date.now().toString(36)}_${count}`;
    emit([...definition.nodes, { id, type, position: position ?? { x: 350, y: 180 + count * 28 }, data: defaultData(type, definition) }]);
    setSelectedNodeId(id);
    setNotice(null);
  }, [definition, emit, readOnly]);

  const selected = definition.nodes.find((node) => node.id === selectedNodeId) ?? null;
  const selectedRunStatus = selected ? runStatuses[selected.id] : undefined;
  const selectedRunStep = selected
    ? [...(runtimeSnapshot?.trace ?? [])].reverse().find((step) => step.node_id === selected.id) ?? null
    : null;
  const selectedBranch = generalWorkflowBranchLabel(selectedRunStep?.branch);
  const issues = validateGeneralWorkflowForCanvas(definition);

  return (
    <div className="grid min-h-[calc(100vh-8.5rem)] overflow-hidden rounded-2xl border bg-card lg:grid-cols-[240px_minmax(0,1fr)_320px]">
      <aside className="border-b bg-card p-4 lg:border-b-0 lg:border-r">
        <h3 className="font-semibold">节点</h3>
        <p className="mt-1 text-xs text-muted-foreground">拖入画布，或点击添加</p>
        <div className="mt-4 space-y-2">
          {(Object.keys(GENERAL_NODE_REGISTRY) as GeneralWorkflowNodeType[]).map((type) => {
            const meta = TYPE_META[type];
            const Icon = meta.icon;
            const disabled = readOnly || (["start_input", "output"].includes(type) && definition.nodes.some((node) => node.type === type));
            return (
              <button
                key={type}
                type="button"
                draggable={!disabled}
                disabled={disabled}
                onDragStart={(event) => event.dataTransfer.setData("application/yxdp-workflow-node", type)}
                onClick={() => addNode(type)}
                className="flex w-full items-center gap-3 rounded-xl border bg-background px-3 py-3 text-left transition hover:border-primary disabled:cursor-not-allowed disabled:opacity-45"
              >
                <span className={cn("flex h-8 w-8 items-center justify-center rounded-lg border", meta.tone)}><Icon className="h-4 w-4" /></span>
                <span className="min-w-0 flex-1"><span className="block text-sm font-medium">{GENERAL_NODE_REGISTRY[type].label}</span><span className="block truncate text-[11px] text-muted-foreground">{GENERAL_NODE_REGISTRY[type].description}</span></span>
                <GripVertical className="h-4 w-4 text-muted-foreground" />
              </button>
            );
          })}
        </div>
      </aside>

      <section className="relative min-h-[calc(100vh-8.5rem)] bg-slate-50/70">
        <div className="absolute left-4 top-4 z-10 flex max-w-[calc(100%-2rem)] flex-wrap gap-2">
          <Badge variant={issues.length ? "destructive" : "secondary"}>{issues.length ? `${issues.length} 个结构问题` : "结构校验通过"}</Badge>
          {notice ? <Badge variant="outline" className="border-amber-300 bg-amber-50 text-amber-700">{notice}</Badge> : null}
        </div>
        <ReactFlow<CanvasNode, Edge>
          nodes={nodes}
          edges={edges}
          nodeTypes={NODE_TYPES}
          onInit={setFlow}
          onNodesChange={readOnly ? undefined : (changes) => {
            onNodesChange(changes);
            const positions = new Map(nodes.map((node) => [node.id, node.position]));
            for (const change of changes) if (change.type === "position" && change.position) positions.set(change.id, change.position);
            const next = definition.nodes.map((node) => ({ ...node, position: positions.get(node.id) ?? node.position }));
            if (changes.some((change) => change.type === "position" && !change.dragging)) emit(next);
          }}
          onEdgesChange={readOnly ? undefined : onEdgesChange}
          onConnect={connect}
          onReconnect={reconnect}
          onNodeClick={(_, node) => setSelectedNodeId(node.id)}
          onPaneClick={() => setSelectedNodeId(null)}
          onNodesDelete={(deleted) => {
            if (readOnly) return;
            const deletedIds = new Set(deleted.map((node) => node.id));
            const nextNodes = definition.nodes.filter((node) => !deletedIds.has(node.id));
            const nextEdges = definition.edges.filter((edge) => !deletedIds.has(edge.source) && !deletedIds.has(edge.target));
            onChange({ ...definition, nodes: nextNodes, edges: nextEdges, frozen_versions: null });
            setSelectedNodeId(null);
          }}
          onEdgesDelete={(deleted) => {
            if (!readOnly) onChange({ ...definition, edges: definition.edges.filter((edge) => !deleted.some((item) => item.id === edge.id)), frozen_versions: null });
          }}
          onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = "move"; }}
          onDrop={(event) => {
            event.preventDefault();
            const type = event.dataTransfer.getData("application/yxdp-workflow-node") as GeneralWorkflowNodeType;
            if (type && TYPE_META[type]) addNode(type, flow?.screenToFlowPosition({ x: event.clientX, y: event.clientY }));
          }}
          fitView
          fitViewOptions={{ padding: 0.22, maxZoom: 1.05 }}
          minZoom={0.72}
          nodesConnectable={!readOnly}
          elementsSelectable
          deleteKeyCode={readOnly ? null : ["Backspace", "Delete"]}
        >
          <Background gap={20} size={1} color="#cbd5e1" />
          <Controls showInteractive={!readOnly} />
          <MiniMap pannable zoomable className="!border !bg-background" />
        </ReactFlow>
      </section>

      <aside className="border-t bg-card p-5 lg:border-l lg:border-t-0">
        {selected ? (
          <div className="space-y-5">
            <div className="flex items-start justify-between gap-3">
              <div><p className="text-xs text-muted-foreground">节点配置</p><h3 className="font-semibold">{GENERAL_NODE_REGISTRY[selected.type].label}</h3></div>
              {!readOnly && !["start_input", "output"].includes(selected.type) ? (
                <Button size="icon" variant="ghost" className="text-destructive" onClick={() => {
                  const nextNodes = definition.nodes.filter((node) => node.id !== selected.id);
                  const nextEdges = definition.edges.filter((edge) => edge.source !== selected.id && edge.target !== selected.id);
                  onChange({ ...definition, nodes: nextNodes, edges: nextEdges, frozen_versions: null });
                  setSelectedNodeId(null);
                }}><Trash2 className="h-4 w-4" /></Button>
              ) : null}
            </div>
            {selectedRunStatus ? (
              <div className={cn(
                "rounded-xl border px-3 py-3 text-xs",
                selectedRunStatus === "failed" ? "border-rose-200 bg-rose-50 text-rose-800" : selectedRunStatus === "success" ? "border-emerald-200 bg-emerald-50 text-emerald-800" : selectedRunStatus === "running" ? "border-sky-200 bg-sky-50 text-sky-800" : "border-slate-200 bg-slate-50 text-slate-600",
              )}>
                <p className="font-semibold">本次 Preview：{{ running: "运行中", success: "成功", failed: "失败", not_executed: "未执行" }[selectedRunStatus]}</p>
                {typeof selectedRunStep?.duration_ms === "number" ? <p className="mt-1">耗时 {selectedRunStep.duration_ms} ms</p> : null}
                {selectedBranch ? <p className="mt-1">分支结果：{selectedBranch}</p> : null}
                {selectedRunStep?.child_run_id ? <p className="mt-1 break-all">子运行：{String(selectedRunStep.child_run_id)}</p> : null}
                {selectedRunStep?.error ? <p className="mt-2 whitespace-pre-wrap break-words">{String(selectedRunStep.error)}</p> : null}
              </div>
            ) : null}
            <label className="block space-y-2 text-sm"><span className="font-medium">名称</span><Input disabled={readOnly} value={String(selected.data.label || "")} onChange={(event) => updateNodeData(selected.id, { label: event.target.value })} /></label>
            {selected.type === "start_input" ? <JsonEditor disabled={readOnly} label="输入字段" value={selected.data.fields ?? []} onChange={(value) => updateNodeData(selected.id, { fields: value })} /> : null}
            {selected.type === "knowledge_retrieval" ? <><JsonEditor disabled={readOnly} label="查询来源 ValueRef" value={selected.data.query_ref ?? {}} onChange={(value) => updateNodeData(selected.id, { query_ref: value })} rows={4} /><JsonEditor disabled={readOnly} label="绑定文档 ID" value={selected.data.doc_ids ?? []} onChange={(value) => updateNodeData(selected.id, { doc_ids: value })} rows={4} /></> : null}
            {selected.type === "llm" ? <><label className="block space-y-2 text-sm"><span className="font-medium">提示词</span><Textarea disabled={readOnly} rows={7} value={String(selected.data.prompt_template || "")} onChange={(event) => updateNodeData(selected.id, { prompt_template: event.target.value })} /></label><JsonEditor disabled={readOnly} label="输入变量映射" value={selected.data.input_refs ?? {}} onChange={(value) => updateNodeData(selected.id, { input_refs: value })} /></> : null}
            {selected.type === "skill" ? <><label className="block space-y-2 text-sm"><span className="font-medium">已发布 Skill</span><select disabled={readOnly} className="h-10 w-full rounded-md border bg-background px-3 text-sm" value={String(selected.data.skill_id || "")} onChange={(event) => { const item = skills.find((skill) => skill.skill_id === event.target.value); updateNodeData(selected.id, { skill_id: event.target.value, skill_name: item?.skill_name ?? "" }); }}><option value="">请选择</option>{skills.map((skill) => <option key={skill.skill_id} value={skill.skill_id}>{skill.skill_name} · {skill.latest_version_label}</option>)}</select></label><JsonEditor disabled={readOnly} label="输入映射" value={selected.data.input_mapping ?? {}} onChange={(value) => updateNodeData(selected.id, { input_mapping: value })} /></> : null}
            {selected.type === "condition" ? <><JsonEditor disabled={readOnly} label="左侧 ValueRef" value={selected.data.left ?? {}} onChange={(value) => updateNodeData(selected.id, { left: value })} rows={4} /><label className="block space-y-2 text-sm"><span className="font-medium">运算符</span><select disabled={readOnly} className="h-10 w-full rounded-md border bg-background px-3 text-sm" value={String(selected.data.operator || "exists")} onChange={(event) => updateNodeData(selected.id, { operator: event.target.value })}>{["exists", "equals", "not_equals", "contains", "gt", "gte", "lt", "lte"].map((operator) => <option key={operator}>{operator}</option>)}</select></label>{selected.data.operator !== "exists" ? <label className="block space-y-2 text-sm"><span className="font-medium">比较值</span><Input disabled={readOnly} value={String(selected.data.right ?? "")} onChange={(event) => updateNodeData(selected.id, { right: event.target.value })} /></label> : null}<div className="rounded-xl border p-3 text-xs"><p><Badge className="mr-2 bg-emerald-100 text-emerald-700 hover:bg-emerald-100">满足</Badge>走 Yes 端口</p><p className="mt-2"><Badge className="mr-2 bg-rose-100 text-rose-700 hover:bg-rose-100">不满足</Badge>走 No 端口</p></div></> : null}
            {selected.type === "output" ? <JsonEditor disabled={readOnly} label="输出字段与分支来源" value={selected.data.fields ?? []} onChange={(value) => updateNodeData(selected.id, { fields: value })} rows={10} /> : null}
          <div className="border-t pt-4"><p className="mb-2 text-xs font-medium text-muted-foreground">可引用变量</p><div className="space-y-1 text-xs text-muted-foreground">{definition.nodes.filter((node) => node.id !== selected.id).map((node) => <p key={node.id} className="rounded bg-secondary/60 px-2 py-1 font-mono">{node.id} · $</p>)}</div></div>
          </div>
        ) : (
          <div className="flex min-h-64 flex-col items-center justify-center text-center text-sm text-muted-foreground"><Braces className="mb-3 h-8 w-8" /><p>选择一个节点查看配置</p><p className="mt-1 text-xs">执行顺序由连线决定，拖动只改变位置。</p></div>
        )}
      </aside>
    </div>
  );
}
