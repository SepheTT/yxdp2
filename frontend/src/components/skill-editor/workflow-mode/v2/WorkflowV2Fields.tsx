"use client";

import { useMemo } from "react";
import { Plus, Trash2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { WorkflowV2KnowledgeCollection, WorkflowV2KnowledgeDocument } from "@/lib/api";

import {
  availableValueRefs,
  nodeLabel,
  nodeOutputFields,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
  type WorkflowV2ValueRef,
} from "./workflow-v2-definition";
import { workflowV2ReasonMessage } from "./workflow-v2-copy";

const TYPE_LABELS: Record<string, string> = {
  text: "文本",
  number: "数字",
  boolean: "是否",
  enum: "选项",
  object: "结构",
  file: "文件",
  artifact: "产物",
  unknown: "内容",
};

export function contentTypeLabel(type: string): string {
  if (type.startsWith("list<")) {
    const inner = type.slice(5, -1);
    return `${TYPE_LABELS[inner] ?? "内容"}列表`;
  }
  return TYPE_LABELS[type] ?? "内容";
}

function refKey(ref: WorkflowV2ValueRef | null | undefined): string {
  if (!ref) return "";
  if (ref.scope === "iteration") return `iteration::${ref.output_key}`;
  return `node::${ref.node_id}::${ref.output_key}`;
}

export type IterationScopeOption = { outputKey: "item" | "index"; label: string };

/**
 * "来自哪一步 > 输出字段" picker.
 *
 * The user selects a business step and one of its named results; the internal
 * `ValueRef` shape is assembled here and never shown. `path` is deliberately
 * not user-editable in this build — a step's declared results are the whole
 * vocabulary an ordinary author needs.
 */
export function ValueRefField({
  label,
  hint,
  definition,
  catalog,
  nodeId,
  value,
  onChange,
  iterationScope,
  allowClear = false,
  scope = "upstream",
}: {
  label: string;
  hint?: string;
  definition: WorkflowV2Definition;
  catalog: WorkflowV2Catalog;
  nodeId: string;
  value: WorkflowV2ValueRef | null;
  onChange: (next: WorkflowV2ValueRef | null) => void;
  /** Present inside a 逐项处理 sub-canvas. */
  iterationScope?: IterationScopeOption[];
  allowClear?: boolean;
  /**
   * "upstream" is the rule for a step's own inputs. "all" exists for one place
   * only: the iteration body's返回内容, which is chosen for the body as a whole
   * and therefore has no owning step to be upstream of.
   */
  scope?: "upstream" | "all";
}) {
  const options = useMemo(
    () => (scope === "all"
      ? definition.nodes.flatMap((node) =>
        nodeOutputFields(node, catalog).map((field) => ({
          nodeId: node.id,
          nodeLabel: nodeLabel(node, catalog),
          outputKey: field.key,
          outputLabel: field.label,
          type: field.type,
          nullable: field.nullable,
        })))
      : availableValueRefs(definition, catalog, nodeId)),
    [catalog, definition, nodeId, scope],
  );
  const selected = refKey(value);
  const current = options.find((option) => `node::${option.nodeId}::${option.outputKey}` === selected);

  return (
    <div className="space-y-1.5">
      <Label>{label}</Label>
      <div className="flex items-center gap-2">
        <select
          aria-label={label}
          className="h-9 min-w-0 flex-1 rounded-md border border-input bg-background px-2 text-sm"
          value={selected}
          onChange={(event) => {
            const raw = event.target.value;
            if (!raw) return onChange(null);
            if (raw.startsWith("iteration::")) {
              const key = raw.split("::")[1] as "item" | "index";
              return onChange({ scope: "iteration", output_key: key, path: [] });
            }
            const [, node_id, output_key] = raw.split("::");
            return onChange({ scope: "node", node_id, output_key, path: [] });
          }}
        >
          <option value="">请选择来源</option>
          {(iterationScope ?? []).map((option) => (
            <option key={option.outputKey} value={`iteration::${option.outputKey}`}>{option.label}</option>
          ))}
          {/* 「来源步骤 > 结果名称」. The output key is the value, never the text:
              a normal user picks 「查资料 > 找到的资料」, not `hits`. */}
          {options.map((option) => (
            <option key={`${option.nodeId}::${option.outputKey}`} value={`node::${option.nodeId}::${option.outputKey}`}>
              {option.nodeLabel} &gt; {option.outputLabel}
            </option>
          ))}
        </select>
        {current ? <Badge variant="secondary">{contentTypeLabel(current.type)}</Badge> : null}
        {allowClear && value ? (
          <Button type="button" size="icon" variant="ghost" aria-label={`清除${label}`} onClick={() => onChange(null)}>
            <Trash2 className="size-4" aria-hidden="true" />
          </Button>
        ) : null}
      </div>
      {current?.nullable ? <p className="text-xs text-muted-foreground">这一项可能为空。</p> : null}
      {hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
      {!options.length && !(iterationScope ?? []).length ? (
        <p className="text-xs text-muted-foreground">这一步前面还没有可用的内容，请先连接上一步。</p>
      ) : null}
    </div>
  );
}

/** `{{variable}}` → one ValueRef each. Variable names are the user's own words. */
export function ValueRefMapField({
  label,
  definition,
  catalog,
  nodeId,
  value,
  onChange,
  iterationScope,
}: {
  label: string;
  definition: WorkflowV2Definition;
  catalog: WorkflowV2Catalog;
  nodeId: string;
  value: Record<string, WorkflowV2ValueRef>;
  onChange: (next: Record<string, WorkflowV2ValueRef>) => void;
  iterationScope?: IterationScopeOption[];
}) {
  const entries = Object.entries(value ?? {});
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <Label>{label}</Label>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => {
            let index = entries.length + 1;
            let key = `变量${index}`;
            while (key in (value ?? {})) { index += 1; key = `变量${index}`; }
            onChange({ ...(value ?? {}), [key]: { scope: "node", node_id: "", output_key: "", path: [] } });
          }}
        >
          <Plus className="mr-1 size-4" aria-hidden="true" />添加变量
        </Button>
      </div>
      {entries.length === 0 ? <p className="text-xs text-muted-foreground">还没有添加变量。</p> : null}
      {entries.map(([key, ref]) => (
        <div key={key} className="grid gap-2 rounded-md border border-border-faint p-2 sm:grid-cols-[10rem_minmax(0,1fr)_2.5rem]">
          <Input
            aria-label={`变量名称 ${key}`}
            value={key}
            onChange={(event) => {
              const nextKey = event.target.value;
              const next: Record<string, WorkflowV2ValueRef> = {};
              for (const [existingKey, existingRef] of entries) {
                next[existingKey === key ? nextKey : existingKey] = existingRef;
              }
              onChange(next);
            }}
          />
          <ValueRefField
            label={`变量「${key}」的来源`}
            definition={definition}
            catalog={catalog}
            nodeId={nodeId}
            // A freshly added row carries an empty placeholder ref; show it as
            // "not chosen yet" rather than as a broken selection.
            value={ref && ref.scope === "node" && !ref.node_id ? null : ref}
            iterationScope={iterationScope}
            onChange={(next) => onChange({ ...(value ?? {}), [key]: next ?? { scope: "node", node_id: "", output_key: "", path: [] } })}
          />
          <Button
            type="button"
            size="icon"
            variant="ghost"
            aria-label={`删除变量 ${key}`}
            onClick={() => {
              const next = { ...(value ?? {}) };
              delete next[key];
              onChange(next);
            }}
          >
            <Trash2 className="size-4" aria-hidden="true" />
          </Button>
        </div>
      ))}
    </div>
  );
}

export type KnowledgeScopeRef = { kind: "document" | "collection"; id: string };

/**
 * 知识范围 picker.
 *
 * Submits only what the author picked — a document or a collection. A
 * collection's members are expanded by the host when the version is frozen, so
 * resolved document ids never travel from this form.
 */
export function KnowledgeScopeField({
  value,
  onChange,
  documents,
  collections,
  loading,
}: {
  value: KnowledgeScopeRef[];
  onChange: (next: KnowledgeScopeRef[]) => void;
  documents: WorkflowV2KnowledgeDocument[];
  collections: WorkflowV2KnowledgeCollection[];
  loading: boolean;
}) {
  const selected = new Set((value ?? []).map((ref) => `${ref.kind}::${ref.id}`));

  function toggle(ref: KnowledgeScopeRef) {
    const key = `${ref.kind}::${ref.id}`;
    onChange(selected.has(key)
      ? (value ?? []).filter((item) => `${item.kind}::${item.id}` !== key)
      : [...(value ?? []), ref]);
  }

  return (
    <div className="space-y-3">
      <Label>知识范围</Label>
      {loading ? <p className="text-xs text-muted-foreground">正在读取可选知识资料…</p> : null}
      {!loading && documents.length === 0 && collections.length === 0 ? (
        <p className="text-xs text-muted-foreground">你还没有可访问的知识资料。请先在知识工作台上传并完成索引。</p>
      ) : null}

      {collections.length ? (
        <section className="space-y-1">
          <h5 className="text-xs font-medium text-muted-foreground">知识集合</h5>
          <ul className="space-y-1">
            {collections.map((collection) => (
              <li key={collection.id}>
                <label className="flex cursor-pointer items-start gap-2 rounded-md px-2 py-1.5 hover:bg-secondary">
                  <input
                    type="checkbox"
                    className="mt-1"
                    checked={selected.has(`collection::${collection.id}`)}
                    onChange={() => toggle({ kind: "collection", id: collection.id })}
                  />
                  <span className="min-w-0">
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="text-sm text-foreground">{collection.display_name}</span>
                      <Badge variant="secondary">{collection.document_count} 份文档</Badge>
                      {collection.ready
                        ? <Badge variant="outline" className="border-success-border bg-success-bg text-success-fg">可检索</Badge>
                        : <Badge variant="outline" className="border-warning-border bg-warning-bg text-warning-fg">暂不可用</Badge>}
                    </span>
                    {!collection.ready ? (
                      <span className="mt-0.5 block text-xs text-muted-foreground">
                        {workflowV2ReasonMessage(collection.reason_code)}
                      </span>
                    ) : null}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {documents.length ? (
        <section className="space-y-1">
          <h5 className="text-xs font-medium text-muted-foreground">知识文档</h5>
          <ul className="max-h-64 space-y-1 overflow-y-auto">
            {documents.map((document) => (
              <li key={document.id}>
                <label className="flex cursor-pointer items-start gap-2 rounded-md px-2 py-1.5 hover:bg-secondary">
                  <input
                    type="checkbox"
                    className="mt-1"
                    checked={selected.has(`document::${document.id}`)}
                    onChange={() => toggle({ kind: "document", id: document.id })}
                  />
                  <span className="min-w-0">
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="text-sm text-foreground">{document.display_name}</span>
                      {document.ready
                        ? <Badge variant="outline" className="border-success-border bg-success-bg text-success-fg">可检索</Badge>
                        : <Badge variant="outline" className="border-warning-border bg-warning-bg text-warning-fg">索引未完成</Badge>}
                    </span>
                    {!document.ready ? (
                      <span className="mt-0.5 block text-xs text-muted-foreground">
                        {workflowV2ReasonMessage(document.reason_code)}
                      </span>
                    ) : null}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <p className="text-xs text-muted-foreground">
        检索方式由平台统一配置，这里只需要选择要检索的范围。
      </p>
    </div>
  );
}
