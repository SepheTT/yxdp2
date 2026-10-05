"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import { Background, Controls, MarkerType, ReactFlow, type Edge, type Node } from "@xyflow/react";
import { Button } from "@/components/ui/button";
import type { WorkflowV2Catalog } from "./workflow-v2-definition";
import { CONTROL_PORT } from "./workflow-v2-definition";
import { nodeIsRenderable } from "./workflow-v2-renderers";
import { WorkflowV2NodeCard, WORKFLOW_V2_FIT_VIEW, type CanvasNodeData } from "./WorkflowV2Canvas";

const NODE_TYPES = { workflowV2: WorkflowV2NodeCard };

function object(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}

/** A display projection of the original stored JSON, never an editable draft.
 * It deliberately has no onChange/save API and never uses the editor's
 * normalizer (which only accepts types that have editable inspectors).
 */
export function WorkflowV2FixedView({ definition, catalog, name, versionLabel, runHref, runLabel, readOnlyReason, children }: {
  definition: unknown;
  catalog: WorkflowV2Catalog;
  name: string;
  versionLabel: string;
  runHref: string;
  runLabel?: string;
  readOnlyReason?: string;
  children?: ReactNode;
}) {
  return (
    <div className="space-y-4" data-testid="workflow-v2-fixed-view">
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="ghost" asChild><Link href="/my-skills">返回能力中心</Link></Button>
        <h1 className="text-base font-semibold">{name}</h1>
        <span className="text-sm text-muted-foreground">{versionLabel}</span>
        <Button asChild className="ml-auto"><Link href={runHref}>{runLabel ?? "前往运行页"}</Link></Button>
      </div>
      <div role="status" className="rounded-lg border border-warning-border bg-warning-bg px-4 py-3 text-sm text-warning-fg">
        {readOnlyReason ?? "这是固定流程，只能查看，不能修改"}
      </div>
      {children}
      <ReadOnlyGraph definition={definition} catalog={catalog} title="流程图" />
    </div>
  );
}

function ReadOnlyGraph({ definition, catalog, title }: {
  definition: unknown;
  catalog: WorkflowV2Catalog;
  title: string;
}) {
  const graph = object(definition);
  const storedNodes = Array.isArray(graph.nodes) ? graph.nodes.map(object) : [];
  const storedEdges = Array.isArray(graph.edges) ? graph.edges.map(object) : [];
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const storedPositions = storedNodes.map((node) => object(node.position));
  const useStoredPositions = storedPositions.every((p) => Number.isFinite(p.x) && Number.isFinite(p.y))
    && new Set(storedPositions.map((p) => `${p.x}:${p.y}`)).size === storedNodes.length;
  const nodes: Node<CanvasNodeData>[] = storedNodes.map((node, index) => {
    const type = String(node.type ?? "未知类型");
    const id = String(node.id);
    const entry = catalog.byType.get(type);
    // Preserve the actual outgoing ports even for types unknown to the catalog.
    const ports = [...new Set(storedEdges.filter((edge) => edge.source === id)
      .map((edge) => String(edge.source_port || "default")))];
    return {
      id, type: "workflowV2", selected: selectedId === id,
      position: useStoredPositions
        ? { x: Number(storedPositions[index].x), y: Number(storedPositions[index].y) }
        : { x: 40 + (index % 3) * 300, y: 40 + Math.floor(index / 3) * 180 },
      draggable: false, connectable: false, deletable: false,
      data: {
        nodeType: type,
        label: String(node.label || entry?.user_label || type),
        subtitle: entry?.user_description || "当前版本不支持编辑此步骤，仅供查看。",
        readOnly: true,
        typeLabel: !nodeIsRenderable(type) || !entry ? type : undefined,
        ports: ports.map((port) => ({ port, label: "" })),
        hasInput: storedEdges.some((edge) => edge.target === id),
      },
    };
  });
  const edges: Edge[] = storedEdges.map((edge, index) => ({
    id: String(edge.id || `edge_${index}`), source: String(edge.source), target: String(edge.target),
    sourceHandle: String(edge.source_port || "default"), targetHandle: CONTROL_PORT,
    markerEnd: { type: MarkerType.ArrowClosed }, deletable: false, reconnectable: false,
  }));
  const selected = nodes.find((node) => node.id === selectedId);
  return (
    <section className="space-y-3" aria-label={title}>
      <h2 className="text-sm font-medium">{title}</h2>
      <div className="h-[32rem] overflow-hidden rounded-lg border border-border bg-card">
        <ReactFlow
          nodes={nodes} edges={edges} nodeTypes={NODE_TYPES}
          nodesDraggable={false} nodesConnectable={false} edgesReconnectable={false}
          deleteKeyCode={null} elementsSelectable
          onNodeClick={(_, node) => setSelectedId(node.id)} onPaneClick={() => setSelectedId(null)}
          fitView fitViewOptions={WORKFLOW_V2_FIT_VIEW.fitViewOptions} minZoom={WORKFLOW_V2_FIT_VIEW.minZoom}
          proOptions={{ hideAttribution: true }}
        >
          <Background /><Controls showInteractive={false} />
        </ReactFlow>
      </div>
      {selected ? (
        <aside className="rounded-lg border border-border p-4 text-sm" aria-label="步骤说明">
          <h3 className="font-medium">{selected.data.label}</h3>
          <p className="mt-2 text-muted-foreground">{selected.data.subtitle}</p>
          <p className="mt-2 text-xs text-muted-foreground">类型：{selected.data.nodeType} · 只读</p>
        </aside>
      ) : null}
      {storedNodes.map((node, index) => {
        const body = object(node.config).body;
        if (!Array.isArray(object(body).nodes)) return null;
        const label = node.label || catalog.byType.get(String(node.type))?.user_label || node.type;
        return <ReadOnlyGraph key={String(node.id || index)} definition={body} catalog={catalog} title={`${label} · 子流程`} />;
      })}
    </section>
  );
}
