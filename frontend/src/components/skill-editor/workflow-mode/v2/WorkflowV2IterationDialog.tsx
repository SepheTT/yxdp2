"use client";

import { useMemo, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { ExternalOperationCatalog, WorkflowV2ResourceCatalog } from "@/lib/api";

import WorkflowV2Canvas from "./WorkflowV2Canvas";
import WorkflowV2Inspector from "./WorkflowV2Inspector";
import { ValueRefField } from "./WorkflowV2Fields";
import {
  WORKFLOW_V2_FORMAT,
  WORKFLOW_V2_SCHEMA_VERSION,
  iterationCatalog,
  readIterationBody,
  validateIterationBody,
  writeIterationBody,
  type IterationBody,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
  type WorkflowV2Node,
  type WorkflowV2ValueRef,
} from "./workflow-v2-definition";

const ITERATION_SCOPE = [
  { outputKey: "item" as const, label: "当前项目" },
  { outputKey: "index" as const, label: "序号" },
];

function bodyToDefinition(body: IterationBody): WorkflowV2Definition {
  return {
    format: WORKFLOW_V2_FORMAT,
    schema_version: WORKFLOW_V2_SCHEMA_VERSION,
    nodes: body.nodes,
    edges: body.edges,
    frozen_dependencies: null,
  };
}

/**
 * 逐项处理 sub-canvas — one level, and one level only.
 *
 * The palette is a restricted catalog with 开始 / 输出 / 逐项处理 removed, so a
 * nested iteration is not something the user can build and then be told off
 * for. The two read-only iteration variables are always visible at the top.
 */
export function WorkflowV2IterationDialog({
  open,
  node,
  catalog,
  resources,
  resourcesLoading,
  operations,
  onClose,
  onSave,
}: {
  open: boolean;
  node: WorkflowV2Node | null;
  catalog: WorkflowV2Catalog;
  resources: WorkflowV2ResourceCatalog | null;
  resourcesLoading: boolean;
  operations: ExternalOperationCatalog | null;
  onClose: () => void;
  onSave: (next: WorkflowV2Node) => void;
}) {
  const [draft, setDraft] = useState<IterationBody | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [blocked, setBlocked] = useState<string | null>(null);

  const body = draft ?? (node ? readIterationBody(node) : { nodes: [], edges: [], output_ref: null });
  const subCatalog = useMemo(() => iterationCatalog(catalog), [catalog]);
  const definition = useMemo(() => bodyToDefinition(body), [body]);
  const issues = useMemo(() => validateIterationBody(body, catalog), [body, catalog]);
  const selected = body.nodes.find((item) => item.id === selectedId) ?? null;

  if (!open || !node) return null;

  function update(next: IterationBody) {
    setDraft(next);
    setBlocked(null);
  }

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) { setDraft(null); onClose(); } }}>
      <DialogContent className="max-h-[92vh] max-w-6xl overflow-hidden">
        <DialogHeader>
          <DialogTitle>逐项处理内部步骤</DialogTitle>
        </DialogHeader>

        <div className="flex flex-wrap items-center gap-2 rounded-md border border-border-faint bg-secondary/40 px-3 py-2">
          <span className="text-caption text-muted-foreground">内部步骤可以直接使用：</span>
          {ITERATION_SCOPE.map((scope) => <Badge key={scope.outputKey} variant="secondary">{scope.label}</Badge>)}
          <span className="text-caption-light text-muted-foreground">这里不能再添加逐项处理。</span>
        </div>

        {blocked ? (
          <p role="alert" className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-sm text-warning-fg">
            {blocked}
          </p>
        ) : null}

        <div className="grid max-h-[58vh] grid-cols-1 gap-3 overflow-hidden lg:grid-cols-[minmax(0,1fr)_22rem]">
          <div className="min-h-[26rem] overflow-hidden">
            <WorkflowV2Canvas
              definition={definition}
              catalog={subCatalog}
              selectedNodeId={selectedId}
              onSelectNode={setSelectedId}
              onBlocked={setBlocked}
              onChange={(next) => update({ ...body, nodes: next.nodes, edges: next.edges })}
            />
          </div>
          <div className="min-h-0 overflow-y-auto">
            {selected ? (
              <WorkflowV2Inspector
                node={selected}
                definition={definition}
                catalog={subCatalog}
                resources={resources}
                resourcesLoading={resourcesLoading}
                operations={operations}
                iterationScope={ITERATION_SCOPE}
                onChange={(next) => update({
                  ...body,
                  nodes: body.nodes.map((item) => (item.id === next.id ? next : item)),
                })}
                onClose={() => setSelectedId(null)}
              />
            ) : (
              <div className="space-y-3 rounded-lg border border-border bg-card p-4">
                <ValueRefField
                  label="每一项返回的内容"
                  hint="逐项处理会把这一项的结果按原顺序汇总起来。"
                  definition={definition}
                  catalog={subCatalog}
                  nodeId=""
                  scope="all"
                  value={body.output_ref}
                  onChange={(next) => update({ ...body, output_ref: next as WorkflowV2ValueRef | null })}
                />
                <p className="text-xs text-muted-foreground">选择左侧的一个步骤可以配置它。</p>
              </div>
            )}
          </div>
        </div>

        {issues.length ? (
          <ul className="space-y-0.5 text-xs text-destructive">
            {issues.map((issue, index) => <li key={`${issue.message}-${index}`}>{issue.message}</li>)}
          </ul>
        ) : null}

        <DialogFooter>
          <Button variant="outline" onClick={() => { setDraft(null); onClose(); }}>取消</Button>
          <Button
            disabled={issues.length > 0}
            onClick={() => { onSave(writeIterationBody(node, body)); setDraft(null); onClose(); }}
          >
            保存内部步骤
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default WorkflowV2IterationDialog;
