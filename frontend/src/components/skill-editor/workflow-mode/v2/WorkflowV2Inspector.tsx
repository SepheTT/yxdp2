"use client";

import { useMemo, type ReactNode } from "react";
import { Plus, Trash2, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import type {
  ExternalOperationCatalog,
  WorkflowV2CapabilityEntry,
  WorkflowV2ResourceCatalog,
} from "@/lib/api";

import {
  ValueRefField,
  ValueRefMapField,
  KnowledgeScopeField,
  contentTypeLabel,
  type IterationScopeOption,
  type KnowledgeScopeRef,
} from "./WorkflowV2Fields";
import {
  nodeOutputFields,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
  type WorkflowV2Node,
  type WorkflowV2ValueRef,
} from "./workflow-v2-definition";
import { nodeVisual } from "./workflow-v2-node-visuals";
import { RENDERER_COVERAGE_BLOCKED_MESSAGE, nodeIsRenderable } from "./workflow-v2-renderers";
import { callTableReviewer, tableReviewer, tableReviewerInput, defaultTableResultFormat } from './table-review-call-skill';
import { WorkflowV2CallContract } from "./WorkflowV2CallContract";

export type InspectorContext = {
  definition: WorkflowV2Definition;
  catalog: WorkflowV2Catalog;
  resources: WorkflowV2ResourceCatalog | null;
  resourcesLoading: boolean;
  operations: ExternalOperationCatalog | null;
  iterationScope?: IterationScopeOption[];
  readOnly?: boolean;
};

type Props = InspectorContext & {
  node: WorkflowV2Node;
  onChange: (next: WorkflowV2Node) => void;
  onClose: () => void;
  onOpenIteration?: (nodeId: string) => void;
  onTestStep?: (nodeId: string) => void;
  issues?: string[];
};

function config<T = unknown>(node: WorkflowV2Node, key: string, fallback: T): T {
  const value = node.config[key];
  return (value === undefined || value === null ? fallback : value) as T;
}

function patch(node: WorkflowV2Node, next: Record<string, unknown>): WorkflowV2Node {
  return { ...node, config: { ...node.config, ...next } };
}

/**
 * A stable, unique internal key for a new 开始 field.
 *
 * References are written against this key, so it has to be unique and it must
 * not change once anything points at it — but it is a machine identifier, and
 * the frozen boundary says an ordinary user never types or reads one. Deriving
 * it from the existing keys keeps uniqueness a property of this function rather
 * than of the user remembering what they already used.
 */
export function nextStartFieldKey(fields: Array<Record<string, unknown>>): string {
  const taken = new Set(fields.map((field) => String(field?.key ?? "")).filter(Boolean));
  for (let index = fields.length + 1; ; index += 1) {
    const candidate = `field_${index}`;
    if (!taken.has(candidate)) return candidate;
  }
}

const START_FIELD_TYPES: Array<{ value: string; label: string }> = [
  { value: "text", label: "文本" },
  { value: "number", label: "数字" },
  { value: "boolean", label: "是否" },
  { value: "enum", label: "选项" },
  { value: "file", label: "文件" },
  { value: "list<file>", label: "多个文件" },
];

const CONDITION_OPERATORS: Array<{ value: string; label: string; unary?: boolean }> = [
  { value: "equals", label: "等于" },
  { value: "not_equals", label: "不等于" },
  { value: "contains", label: "包含" },
  { value: "gt", label: "大于" },
  { value: "gte", label: "大于等于" },
  { value: "lt", label: "小于" },
  { value: "lte", label: "小于等于" },
  { value: "exists", label: "存在", unary: true },
  { value: "is_empty", label: "为空", unary: true },
];

const LIST_OPERATORS = CONDITION_OPERATORS.filter((item) => item.value !== "is_empty");

/**
 * The right-hand step settings panel.
 *
 * Every node type has its own form, projected from the frozen per-node
 * contract. There is deliberately no generic JSON editor: a type this build
 * cannot draw disables editing instead of exposing raw config.
 */
export function WorkflowV2Inspector(props: Props) {
  const { node, catalog, onChange, onClose, readOnly = false } = props;
  const entry = catalog.byType.get(node.type);
  const visual = nodeVisual(node.type);
  const Icon = visual.icon;

  const outputs = useMemo(() => nodeOutputFields(node, catalog), [catalog, node]);

  if (!entry || !nodeIsRenderable(node.type)) {
    return (
      <aside className="rounded-lg border border-destructive/30 bg-destructive/5 p-4 text-sm text-destructive">
        {RENDERER_COVERAGE_BLOCKED_MESSAGE}
      </aside>
    );
  }

  return (
    <aside className="flex h-full min-h-0 flex-col rounded-lg border border-border bg-card" aria-label="步骤设置">
      <header className="flex items-start gap-2 border-b border-border px-4 py-3">
        <span className={`flex size-7 shrink-0 items-center justify-center rounded-md border ${visual.tone}`}>
          <Icon className="size-4" aria-hidden="true" />
        </span>
        <span className="min-w-0 flex-1">
          <h3 className="truncate text-sm font-semibold">步骤设置 · {entry.user_label}</h3>
          <p className="mt-0.5 text-xs text-muted-foreground">{entry.user_description}</p>
        </span>
        <Button size="icon" variant="ghost" aria-label="关闭步骤设置" onClick={onClose}>
          <X className="size-4" aria-hidden="true" />
        </Button>
      </header>

      <div className="flex-1 space-y-4 overflow-y-auto px-4 py-3">
        <div className="space-y-1.5">
          <Label htmlFor="node-label">步骤名称</Label>
          <Input
            id="node-label"
            value={node.label}
            disabled={readOnly}
            onChange={(event) => onChange({ ...node, label: event.target.value })}
          />
        </div>

        <NodeForm {...props} />

        {outputs.length ? (
          <section className="space-y-1.5">
            <Label>这一步可供后续使用的内容</Label>
            <ul className="flex flex-wrap gap-1.5">
              {outputs.map((field) => (
                <li key={field.key}>
                  {/* The host's business name for this result — the same one
                      the variable picker offers. The key is not shown. */}
                  <Badge variant="secondary">
                    {field.label}
                    <span className="ml-1 text-muted-foreground">{contentTypeLabel(field.type)}</span>
                  </Badge>
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        {node.type !== "external_action" || config<string>(node, "effect", "read") !== "write" ? (
          <section className="space-y-2">
            <Label>失败处理</Label>
            <div className="space-y-1.5">
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="error-policy"
                  checked={node.error_policy.mode === "stop"}
                  disabled={readOnly}
                  onChange={() => onChange({ ...node, error_policy: { mode: "stop", max_attempts: 1 } })}
                />
                失败时停止流程
              </label>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="error-policy"
                  checked={node.error_policy.mode === "retry_then_stop"}
                  disabled={readOnly || (entry.retryable_error_codes ?? []).length === 0}
                  onChange={() => onChange({ ...node, error_policy: { mode: "retry_then_stop", max_attempts: 2 } })}
                />
                重试
                <select
                  className="h-8 rounded-md border border-input bg-background px-2 text-sm"
                  value={node.error_policy.max_attempts}
                  disabled={readOnly || node.error_policy.mode !== "retry_then_stop"}
                  onChange={(event) => onChange({
                    ...node,
                    error_policy: { mode: "retry_then_stop", max_attempts: Number(event.target.value) },
                  })}
                >
                  <option value={2}>2</option>
                  <option value={3}>3</option>
                </select>
                次
              </label>
              {(entry.retryable_error_codes ?? []).length === 0 ? (
                <p className="text-xs text-muted-foreground">这一步的失败不会因为重试而变化，因此只能停止流程。</p>
              ) : null}
            </div>
          </section>
        ) : (
          <p className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
            写入外部系统的步骤失败后一定停止流程，永不自动重试。
          </p>
        )}

        {props.issues?.length ? (
          <section className="space-y-1 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2">
            <h4 className="text-xs font-medium text-destructive">这一步还需要处理</h4>
            <ul className="space-y-0.5 text-xs text-destructive">
              {props.issues.map((issue) => <li key={issue}>{issue}</li>)}
            </ul>
          </section>
        ) : (
          <p className="rounded-md border border-success-border bg-success-bg px-3 py-2 text-xs text-success-fg">
            当前步骤配置正确
          </p>
        )}
      </div>

      {props.onTestStep && entry.supports_sample_test ? (
        <footer className="border-t border-border px-4 py-3">
          <Button variant="outline" className="w-full" onClick={() => props.onTestStep?.(node.id)}>
            测试此步骤
          </Button>
          <p className="mt-1 text-center text-xs text-muted-foreground">只执行此步骤及必要的前置步骤</p>
        </footer>
      ) : null}
    </aside>
  );
}

function NodeForm(props: Props) {
  const { node, definition, catalog, onChange, readOnly = false, iterationScope } = props;
  const set = (next: Record<string, unknown>) => onChange(patch(node, next));

  switch (node.type) {
    case "document_prepare":
      return <p className="text-sm text-muted-foreground">平台自动冻结全部章节/页段；无需填写切段参数。</p>;
    case "document_merge":
      return <p className="text-sm text-muted-foreground">平台按原文位置汇总子结果，保留依据状态与逐段完成清单。</p>;
    case "table_prepare":
      return <p className="text-sm text-muted-foreground">运行时上传审核表，确认列对应和分组键；此步骤保留平台的文件与对象校验。</p>;
    case "table_review_result": {
      const fmt = config<typeof defaultTableResultFormat>(node, 'result_format', defaultTableResultFormat);
      return <section className="space-y-3"><p className="text-sm text-muted-foreground">展示子能力已核验的结果与出处；子结果中的需人工项会原样保留。</p>
        {node.config.review_mode === 'call_skill' ? <>
          <Label>子能力输出的结论标题</Label><Input aria-label="结论标题" value={fmt.conclusion_label} disabled={readOnly}
            onChange={e=>set({result_format:{...fmt,conclusion_label:e.target.value}})} />
          <Label>结论词表（每行：用户结论=合理/不合理/需人工）</Label>
          <Textarea aria-label="结论词表" disabled={readOnly} value={Object.entries(fmt.verdict_map).map(([k,v])=>`${k}=${v}`).join('\n')}
            onChange={e=>set({result_format:{...fmt,verdict_map:Object.fromEntries(e.target.value.split('\n').map(line=>line.split('=').map(s=>s.trim())).filter(pair=>pair.length===2))}})} />
          <p className="text-xs text-muted-foreground">默认提取「总体结论：X」一行；完整理由与原文出处保留在结果中。无法识别结论时列为需人工。</p>
        </> : null}</section>;
    }
    case "start_input": {
      const fields = config<Array<Record<string, unknown>>>(node, "fields", []);
      return (
        <section className="space-y-2">
          <div className="flex items-center justify-between">
            <Label>运行时需要填写的内容</Label>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={readOnly || fields.length >= 20}
              onClick={() => set({
                fields: [
                  ...fields,
                  { key: nextStartFieldKey(fields), label: "", type: "text", required: false, description: "" },
                ],
              })}
            >
              <Plus className="mr-1 size-4" aria-hidden="true" />添加一项
            </Button>
          </div>
          {/* The internal key is generated and kept out of sight: it is a
              machine identifier every reference is written against, and asking
              an ordinary user to invent and keep it unique was the reason this
              panel demanded things like `question`. Uniqueness is now a
              property of the generator, not of the user's discipline. */}
          {fields.map((field, index) => (
            <div key={index} className="space-y-2 rounded-md border border-border-faint p-2">
              <div className="grid gap-2 sm:grid-cols-[1fr_7rem_2.5rem]">
                <Input
                  aria-label={`第 ${index + 1} 项名称`}
                  placeholder="例如：要点评的问题"
                  value={String(field.label ?? "")}
                  disabled={readOnly}
                  onChange={(event) => {
                    const next = [...fields];
                    next[index] = {
                      ...field,
                      label: event.target.value,
                      // A field that never got a key (older draft, or one just
                      // added) gets a stable one now.
                      key: String(field.key ?? "").trim() || nextStartFieldKey(fields),
                    };
                    set({ fields: next });
                  }}
                />
                <select
                  aria-label={`第 ${index + 1} 项类型`}
                  className="h-9 rounded-md border border-input bg-background px-2 text-sm"
                  value={String(field.type ?? "text")}
                  disabled={readOnly}
                  onChange={(event) => {
                    const next = [...fields];
                    next[index] = { ...field, type: event.target.value };
                    set({ fields: next });
                  }}
                >
                  {START_FIELD_TYPES.map((option) => (
                    <option key={option.value} value={option.value}>{option.label}</option>
                  ))}
                </select>
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  aria-label={`删除第 ${index + 1} 项`}
                  disabled={readOnly || fields.length <= 1}
                  onClick={() => set({ fields: fields.filter((_, i) => i !== index) })}
                >
                  <Trash2 className="size-4" aria-hidden="true" />
                </Button>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={Boolean(field.required)}
                    disabled={readOnly}
                    onChange={(event) => {
                      const next = [...fields];
                      next[index] = { ...field, required: event.target.checked };
                      set({ fields: next });
                    }}
                  />
                  必填
                </label>
                {field.type === "enum" ? (
                  <Input
                    aria-label={`第 ${index + 1} 项可选值`}
                    className="h-8 flex-1"
                    placeholder="可选值，用顿号分隔"
                    value={(Array.isArray(field.options) ? field.options : []).join("、")}
                    disabled={readOnly}
                    onChange={(event) => {
                      const next = [...fields];
                      next[index] = {
                        ...field,
                        options: event.target.value.split(/[、,]/).map((item) => item.trim()).filter(Boolean),
                      };
                      set({ fields: next });
                    }}
                  />
                ) : null}
              </div>
            </div>
          ))}
        </section>
      );
    }

    case "document_extract":
      return (
        <section className="space-y-3">
          <ValueRefField
            label="文件来源"
            definition={definition}
            catalog={catalog}
            nodeId={node.id}
            iterationScope={iterationScope}
            value={config<WorkflowV2ValueRef | null>(node, "file_ref", null)}
            onChange={(next) => set({ file_ref: next })}
          />
          <div className="space-y-1.5">
            <Label htmlFor="extract-mode">读取方式</Label>
            <select
              id="extract-mode"
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
              value={config<string>(node, "input_mode", "single")}
              disabled={readOnly}
              onChange={(event) => set({ input_mode: event.target.value })}
            >
              <option value="single">单个文件</option>
              <option value="list">多个文件</option>
            </select>
          </div>
        </section>
      );

    case "grounded_structure_extract":
      return (
        <section className="space-y-3">
          <ValueRefField
            label="文件来源"
            hint="读取运行时已上传并授权的单个文件。"
            definition={definition}
            catalog={catalog}
            nodeId={node.id}
            iterationScope={iterationScope}
            value={config<WorkflowV2ValueRef | null>(node, "file_ref", null)}
            onChange={(next) => set({ file_ref: next })}
          />
          <div className="space-y-1.5">
            <Label htmlFor="grounded-scope">抽取内容</Label>
            <select
              id="grounded-scope"
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
              value={config<string>(node, "scope", "custom")}
              disabled={readOnly}
              onChange={(event) => set({ scope: event.target.value })}
            >
              <option value="medication">用药</option>
              <option value="lab">检验</option>
              <option value="diagnosis">诊断</option>
              <option value="guideline">指南条件与例外</option>
              <option value="custom">全部已配置字段</option>
            </select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="grounded-schema">事实模板</Label>
            <Input
              id="grounded-schema"
              value={config<string>(node, "schema_ref", "clinical_facts_v1")}
              disabled={readOnly}
              onChange={(event) => set({ schema_ref: event.target.value })}
            />
            <p className="text-xs text-muted-foreground">仅使用平台已保存的事实模板；运行时不能临时改写。</p>
          </div>
          <div className="rounded-md border border-success-border bg-success-bg px-3 py-2 text-xs text-success-fg">
            仅输出能精确回到原文的事实；模糊、冲突或覆盖不足会进入待复核。
          </div>
          <div className="grid grid-cols-3 gap-2 text-center text-xs">
            <div className="rounded-md border border-border-faint px-2 py-2"><div className="font-medium">1</div><div className="text-muted-foreground">文件上限</div></div>
            <div className="rounded-md border border-border-faint px-2 py-2"><div className="font-medium">8 万</div><div className="text-muted-foreground">字符上限</div></div>
            <div className="rounded-md border border-border-faint px-2 py-2"><div className="font-medium">20</div><div className="text-muted-foreground">调用上限</div></div>
          </div>
        </section>
      );

    case "knowledge_retrieval":
      return (
        <section className="space-y-3">
          <ValueRefField
            label="查询内容"
            hint="用哪一步的内容去检索。"
            definition={definition}
            catalog={catalog}
            nodeId={node.id}
            iterationScope={iterationScope}
            value={config<WorkflowV2ValueRef | null>(node, "query_ref", null)}
            onChange={(next) => set({ query_ref: next })}
          />
          <KnowledgeScopeField
            value={config<KnowledgeScopeRef[]>(node, "scope_refs", [])}
            onChange={(next) => set({ scope_refs: next })}
            documents={props.resources?.documents ?? []}
            collections={props.resources?.collections ?? []}
            loading={props.resourcesLoading}
          />
        </section>
      );

    case "llm": {
      const output = config<Record<string, unknown>>(node, "output", { mode: "text", json_schema: null });
      const generation = config<Record<string, unknown>>(node, "generation", { temperature: 0.2, max_tokens: 2048 });
      return (
        <section className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="llm-prompt">提示词</Label>
            <Textarea
              id="llm-prompt"
              rows={6}
              value={config<string>(node, "prompt_template", "")}
              disabled={readOnly}
              placeholder="请根据 {{参考内容}} 回答 {{问题}}"
              onChange={(event) => set({ prompt_template: event.target.value })}
            />
            <p className="text-xs text-muted-foreground">用 {"{{变量名}}"} 插入下面配置的内容。由平台选择模型。</p>
          </div>
          <ValueRefMapField
            label="提示词里用到的内容"
            definition={definition}
            catalog={catalog}
            nodeId={node.id}
            iterationScope={iterationScope}
            value={config<Record<string, WorkflowV2ValueRef>>(node, "inputs", {})}
            onChange={(next) => set({ inputs: next })}
          />
          <div className="space-y-1.5">
            <Label htmlFor="llm-mode">结果形式</Label>
            <select
              id="llm-mode"
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
              value={String(output.mode ?? "text")}
              disabled={readOnly}
              onChange={(event) => set({
                output: event.target.value === "object"
                  ? { mode: "object", json_schema: output.json_schema ?? { type: "object", properties: {}, required: [] } }
                  : { mode: "text", json_schema: null },
              })}
            >
              <option value="text">一段文本</option>
              <option value="object">结构化结果</option>
            </select>
          </div>
          {output.mode === "object" ? (
            <StructuredResultFields
              schema={(output.json_schema as Record<string, unknown>) ?? {}}
              disabled={readOnly}
              onChange={(schema) => set({ output: { mode: "object", json_schema: schema } })}
            />
          ) : null}
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="llm-temperature">发挥程度</Label>
              <Input
                id="llm-temperature"
                type="number"
                min={0}
                max={2}
                step={0.1}
                value={Number(generation.temperature ?? 0.2)}
                disabled={readOnly}
                onChange={(event) => set({ generation: { ...generation, temperature: Number(event.target.value) } })}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="llm-max-tokens">最大长度</Label>
              <Input
                id="llm-max-tokens"
                type="number"
                min={200}
                max={4096}
                step={64}
                value={Number(generation.max_tokens ?? 2048)}
                disabled={readOnly}
                onChange={(event) => set({ generation: { ...generation, max_tokens: Number(event.target.value) } })}
              />
            </div>
          </div>
        </section>
      );
    }

    case "template_transform":
      return (
        <section className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="template-text">内容模板</Label>
            <Textarea
              id="template-text"
              rows={6}
              value={config<string>(node, "template", "")}
              disabled={readOnly}
              placeholder={"患者：{{姓名}}\n结论：{{结论}}"}
              onChange={(event) => set({ template: event.target.value })}
            />
          </div>
          <ValueRefMapField
            label="模板里用到的内容"
            definition={definition}
            catalog={catalog}
            nodeId={node.id}
            iterationScope={iterationScope}
            value={config<Record<string, WorkflowV2ValueRef>>(node, "inputs", {})}
            onChange={(next) => set({ inputs: next })}
          />
        </section>
      );

    case "list_operator": {
      const filter = config<Record<string, unknown> | null>(node, "filter", null);
      const sort = config<Record<string, unknown> | null>(node, "sort", null);
      const slice = config<Record<string, unknown> | null>(node, "slice", null);
      const uniqueBy = config<Record<string, unknown> | null>(node, "unique_by", null);
      return (
        <section className="space-y-3">
          <ValueRefField
            label="要处理的列表"
            definition={definition}
            catalog={catalog}
            nodeId={node.id}
            iterationScope={iterationScope}
            value={config<WorkflowV2ValueRef | null>(node, "list_ref", null)}
            onChange={(next) => set({ list_ref: next })}
          />
          <ToggleSection
            title="筛选"
            enabled={Boolean(filter)}
            disabled={readOnly}
            onToggle={(on) => set({ filter: on ? { path: [], operator: "exists" } : null })}
          >
            <div className="grid gap-2 sm:grid-cols-3">
              <Input
                aria-label="筛选依据"
                placeholder="metadata.type"
                value={(Array.isArray(filter?.path) ? (filter?.path as string[]) : []).join(".")}
                disabled={readOnly}
                onChange={(event) => set({
                  filter: { ...(filter ?? {}), path: event.target.value.split(".").map((p) => p.trim()).filter(Boolean) },
                })}
              />
              <select
                aria-label="筛选条件"
                className="h-9 rounded-md border border-input bg-background px-2 text-sm"
                value={String(filter?.operator ?? "exists")}
                disabled={readOnly}
                onChange={(event) => {
                  const operator = event.target.value;
                  const unary = LIST_OPERATORS.find((item) => item.value === operator)?.unary;
                  const next = { ...(filter ?? {}), operator } as Record<string, unknown>;
                  if (unary) delete next.value;
                  set({ filter: next });
                }}
              >
                {LIST_OPERATORS.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
              {LIST_OPERATORS.find((item) => item.value === String(filter?.operator ?? "exists"))?.unary ? null : (
                <Input
                  aria-label="筛选值"
                  value={String(filter?.value ?? "")}
                  disabled={readOnly}
                  onChange={(event) => set({ filter: { ...(filter ?? {}), value: event.target.value } })}
                />
              )}
            </div>
          </ToggleSection>
          <ToggleSection
            title="去重"
            enabled={Boolean(uniqueBy)}
            disabled={readOnly}
            onToggle={(on) => set({ unique_by: on ? { path: [] } : null })}
          >
            <Input
              aria-label="去重依据"
              placeholder="metadata.file_id"
              value={(Array.isArray(uniqueBy?.path) ? (uniqueBy?.path as string[]) : []).join(".")}
              disabled={readOnly}
              onChange={(event) => set({
                unique_by: { path: event.target.value.split(".").map((p) => p.trim()).filter(Boolean) },
              })}
            />
          </ToggleSection>
          <ToggleSection
            title="排序"
            enabled={Boolean(sort)}
            disabled={readOnly}
            onToggle={(on) => set({ sort: on ? { path: [], direction: "asc" } : null })}
          >
            <div className="grid gap-2 sm:grid-cols-2">
              <Input
                aria-label="排序依据"
                value={(Array.isArray(sort?.path) ? (sort?.path as string[]) : []).join(".")}
                disabled={readOnly}
                onChange={(event) => set({
                  sort: { ...(sort ?? {}), path: event.target.value.split(".").map((p) => p.trim()).filter(Boolean) },
                })}
              />
              <select
                aria-label="排序方向"
                className="h-9 rounded-md border border-input bg-background px-2 text-sm"
                value={String(sort?.direction ?? "asc")}
                disabled={readOnly}
                onChange={(event) => set({ sort: { ...(sort ?? {}), direction: event.target.value } })}
              >
                <option value="asc">从小到大</option>
                <option value="desc">从大到小</option>
              </select>
            </div>
          </ToggleSection>
          <ToggleSection
            title="截取"
            enabled={Boolean(slice)}
            disabled={readOnly}
            onToggle={(on) => set({ slice: on ? { offset: 0, limit: 50 } : null })}
          >
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="space-y-1 text-xs text-muted-foreground">
                跳过前几条
                <Input
                  type="number"
                  min={0}
                  max={499}
                  value={Number(slice?.offset ?? 0)}
                  disabled={readOnly}
                  onChange={(event) => set({ slice: { ...(slice ?? {}), offset: Number(event.target.value) } })}
                />
              </label>
              <label className="space-y-1 text-xs text-muted-foreground">
                最多保留
                <Input
                  type="number"
                  min={1}
                  max={50}
                  value={Number(slice?.limit ?? 50)}
                  disabled={readOnly}
                  onChange={(event) => set({ slice: { ...(slice ?? {}), limit: Number(event.target.value) } })}
                />
              </label>
            </div>
          </ToggleSection>
        </section>
      );
    }

    case "skill": {
      const tableBody = definition.nodes.some(n=>n.type==='table_review_result' && n.config.mode==='user_table_review/v1' && n.config.review_mode==='call_skill');
      const capabilities = (props.resources?.capabilities ?? []).filter(c=>!tableBody || tableReviewerInput(c)!==null);
      const selectedId = config<string>(node, "skill_id", "");
      const selected = capabilities.find((item) => item.skill_id === selectedId) ?? null;
      return (
        <section className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="skill-select">要调用的能力</Label>
            <select
              id="skill-select"
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
              value={selectedId}
              disabled={readOnly}
              onChange={(event) => {
                const next=capabilities.find(c=>c.skill_id===event.target.value);
                const key=next && tableBody ? tableReviewerInput(next) : null;
                set({ skill_id:event.target.value, skill_version_id:tableBody ? next?.version_id : undefined,
                  input_encoding: undefined,
                  input_mapping:key ? {[key]:{scope:'node',node_id:'render',output_key:'text',path:[]}} : {} });
              }}
            >
              <option value="">请选择一个已发布能力</option>
              {capabilities.map((capability) => (
                <option key={capability.skill_id} value={capability.skill_id} disabled={!capability.callable}>
                  {capability.display_name}{capability.callable ? "" : "（不可调用）"}
                </option>
              ))}
            </select>
            {selected && !selected.callable ? (
              <p className="text-xs text-destructive">
                这个能力会写入外部系统，不能作为流程中的一步调用。请改用「写入外部系统」步骤。
              </p>
            ) : null}
            {selected ? <p className="text-xs text-muted-foreground">测试和发布时会锁定它当时的发布版本。</p> : null}
          </div>
          {selectedId && typeof node.config.skill_version_id === "string" ? (
            <WorkflowV2CallContract skillId={selectedId} versionId={node.config.skill_version_id}>
              {(contract) => <SkillInputMapping
                capability={{ skill_id: selectedId, display_name: contract.display_name || "", callable: true,
                  input_fields: contract.input_fields ?? [] }}
                definition={definition} catalog={catalog} nodeId={node.id} iterationScope={iterationScope}
                value={config<Record<string, WorkflowV2ValueRef>>(node, "input_mapping", {})}
                onChange={(next) => set({ input_mapping: next })}
              />}
            </WorkflowV2CallContract>
          ) : selected ? (
            <SkillInputMapping
              capability={selected}
              definition={definition}
              catalog={catalog}
              nodeId={node.id}
              iterationScope={iterationScope}
              value={config<Record<string, WorkflowV2ValueRef>>(node, "input_mapping", {})}
              onChange={(next) => set({ input_mapping: next })}
            />
          ) : null}
        </section>
      );
    }

    case "condition": {
      const cases = config<Array<Record<string, unknown>>>(node, "cases", []);
      return (
        <section className="space-y-3">
          <ValueRefField
            label="判断依据"
            definition={definition}
            catalog={catalog}
            nodeId={node.id}
            iterationScope={iterationScope}
            value={config<WorkflowV2ValueRef | null>(node, "left_ref", null)}
            onChange={(next) => set({ left_ref: next })}
          />
          <div className="flex items-center justify-between">
            <Label>条件设置</Label>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={readOnly || cases.length >= 10}
              onClick={() => set({
                cases: [...cases, {
                  case_id: `case_${cases.length + 1}`,
                  label: `情况 ${cases.length + 1}`,
                  operator: "equals",
                  right: "",
                }],
              })}
            >
              <Plus className="mr-1 size-4" aria-hidden="true" />添加条件
            </Button>
          </div>
          {cases.map((item, index) => {
            const unary = CONDITION_OPERATORS.find((option) => option.value === String(item.operator))?.unary;
            return (
              <div key={index} className="grid gap-2 rounded-md border border-border-faint p-2 sm:grid-cols-[1fr_8rem_1fr_2.5rem]">
                <Input
                  aria-label={`条件 ${index + 1} 名称`}
                  value={String(item.label ?? "")}
                  disabled={readOnly}
                  placeholder="高风险"
                  onChange={(event) => {
                    const next = [...cases];
                    next[index] = { ...item, label: event.target.value };
                    set({ cases: next });
                  }}
                />
                <select
                  aria-label={`条件 ${index + 1} 判断`}
                  className="h-9 rounded-md border border-input bg-background px-2 text-sm"
                  value={String(item.operator ?? "equals")}
                  disabled={readOnly}
                  onChange={(event) => {
                    const next = [...cases];
                    const operator = event.target.value;
                    const updated: Record<string, unknown> = { ...item, operator };
                    if (CONDITION_OPERATORS.find((option) => option.value === operator)?.unary) delete updated.right;
                    next[index] = updated;
                    set({ cases: next });
                  }}
                >
                  {CONDITION_OPERATORS.map((option) => (
                    <option key={option.value} value={option.value}>{option.label}</option>
                  ))}
                </select>
                {unary ? <span className="text-xs text-muted-foreground">不需要填值</span> : (
                  <Input
                    aria-label={`条件 ${index + 1} 值`}
                    value={String(item.right ?? "")}
                    disabled={readOnly}
                    onChange={(event) => {
                      const next = [...cases];
                      next[index] = { ...item, right: event.target.value };
                      set({ cases: next });
                    }}
                  />
                )}
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  aria-label={`删除条件 ${index + 1}`}
                  disabled={readOnly || cases.length <= 1}
                  onClick={() => set({ cases: cases.filter((_, i) => i !== index) })}
                >
                  <Trash2 className="size-4" aria-hidden="true" />
                </Button>
              </div>
            );
          })}
          <div className="space-y-1.5">
            <Label htmlFor="else-label">其他情况的名称</Label>
            <Input
              id="else-label"
              value={config<string>(node, "else_label", "其他情况")}
              disabled={readOnly}
              onChange={(event) => set({ else_label: event.target.value })}
            />
          </div>
          <p className="text-xs text-muted-foreground">按从上到下的顺序判断，第一个满足的条件决定后续走向。</p>
        </section>
      );
    }

    case "merge": {
      const inputs = config<Array<Record<string, unknown>>>(node, "inputs", []);
      return (
        <section className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="merge-mode">汇总方式</Label>
            <select
              id="merge-mode"
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
              value={config<string>(node, "mode", "first_active")}
              disabled={readOnly}
              onChange={(event) => set({ mode: event.target.value })}
            >
              <option value="first_active">汇总一个实际分支</option>
              <option value="wait_all">等待全部步骤</option>
            </select>
          </div>
          <div className="flex items-center justify-between">
            <Label>各入口</Label>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={readOnly || inputs.length >= 10}
              onClick={() => set({ inputs: [...inputs, { key: `入口${inputs.length + 1}`, value_ref: null }] })}
            >
              <Plus className="mr-1 size-4" aria-hidden="true" />添加入口
            </Button>
          </div>
          {inputs.map((item, index) => (
            <div key={index} className="space-y-2 rounded-md border border-border-faint p-2">
              <div className="flex items-center gap-2">
                <Input
                  aria-label={`入口 ${index + 1} 名称`}
                  value={String(item.key ?? "")}
                  disabled={readOnly}
                  onChange={(event) => {
                    const next = [...inputs];
                    next[index] = { ...item, key: event.target.value };
                    set({ inputs: next });
                  }}
                />
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  aria-label={`删除入口 ${index + 1}`}
                  disabled={readOnly}
                  onClick={() => set({ inputs: inputs.filter((_, i) => i !== index) })}
                >
                  <Trash2 className="size-4" aria-hidden="true" />
                </Button>
              </div>
              <ValueRefField
                label={`入口「${String(item.key ?? "")}」的内容`}
                definition={definition}
                catalog={catalog}
                nodeId={node.id}
                iterationScope={iterationScope}
                value={(item.value_ref as WorkflowV2ValueRef | null) ?? null}
                onChange={(next) => {
                  const updated = [...inputs];
                  updated[index] = { ...item, value_ref: next };
                  set({ inputs: updated });
                }}
              />
            </div>
          ))}
        </section>
      );
    }

    case "iteration":
      return (
        <section className="space-y-3">
          {node.id === 'review_objects' && definition.nodes.some(n=>n.type==='table_prepare' && n.config.mode==='user_table_review/v1') ?
            <div className="space-y-2"><Label htmlFor="table-reviewer">逐对象审核者</Label>
              <select id="table-reviewer" className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
                value={tableReviewer(node)} disabled={readOnly || props.resourcesLoading} onChange={e=>{
                  const selected=props.resources?.capabilities.find(c=>c.skill_id===e.target.value);
                  if(selected) onChange(callTableReviewer(node,selected));
                }}>
                <option value="" disabled>请选择已发布的单对象能力（旧链仅供存量运行）</option>
                {(props.resources?.capabilities || []).filter(c=>tableReviewerInput(c)!==null).map(c=><option key={c.skill_id} value={c.skill_id}>{c.display_name}</option>)}
              </select>
              <p className="text-xs text-muted-foreground">调用能力：把同组全部行逐行传入已发布的单对象能力，由它自主查资料。结果节点可设置结论标题和词表。</p>
            </div> : null}
          <ValueRefField
            label="要逐项处理的列表"
            definition={definition}
            catalog={catalog}
            nodeId={node.id}
            iterationScope={iterationScope}
            value={config<WorkflowV2ValueRef | null>(node, "items_ref", null)}
            onChange={(next) => set({ items_ref: next })}
          />
          <div className="space-y-1.5">
            <Label htmlFor="iteration-concurrency">同时处理条目数</Label>
            <Input
              id="iteration-concurrency"
              type="number"
              min={1}
              max={catalog.limits.max_iteration_concurrency}
              value={config<number>(node, "max_concurrency", 1)}
              disabled={readOnly}
              onChange={(event) => set({ max_concurrency: Number(event.target.value) })}
            />
          </div>
          <Button
            type="button"
            variant="outline"
            className="w-full"
            disabled={readOnly}
            onClick={() => props.onOpenIteration?.(node.id)}
          >
            编辑逐项处理内部步骤
          </Button>
          <p className="text-xs text-muted-foreground">
            内部步骤可以使用「当前项目」和「序号」，并且不能再放一个逐项处理。
          </p>
        </section>
      );

    case "external_action": {
      const connections = props.operations?.connections ?? [];
      const connectionId = config<string>(node, "connection_id", "");
      const operationId = config<string>(node, "operation_id", "");
      const connection = connections.find((item) => item.connection_id === connectionId) ?? null;
      const effect = config<string>(node, "effect", "read");
      const operations = (connection?.operations ?? []).filter((item) => item.effect === effect);
      const operation = operations.find((item) => item.operation_id === operationId) ?? null;
      return (
        <section className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="external-effect">这一步要做什么</Label>
            <select
              id="external-effect"
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
              value={effect}
              disabled={readOnly}
              onChange={(event) => set({ effect: event.target.value, operation_id: "", input_mapping: {} })}
            >
              <option value="read">获取外部数据</option>
              <option value="write">写入外部系统</option>
            </select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="external-connection">外部系统连接</Label>
            <select
              id="external-connection"
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
              value={connectionId}
              disabled={readOnly}
              onChange={(event) => set({ connection_id: event.target.value, operation_id: "", input_mapping: {} })}
            >
              <option value="">请选择系统</option>
              {connections.map((item) => (
                <option key={item.connection_id} value={item.connection_id}>{item.display_name}</option>
              ))}
            </select>
            <p className="text-xs text-muted-foreground">如需更换连接，请联系信息中心。</p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="external-operation">操作</Label>
            <select
              id="external-operation"
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
              value={operationId}
              disabled={readOnly || !connection}
              onChange={(event) => set({ operation_id: event.target.value, input_mapping: {} })}
            >
              <option value="">请选择操作</option>
              {operations.map((item) => (
                <option key={item.operation_id} value={item.operation_id}>{item.display_name}</option>
              ))}
            </select>
          </div>
          {operation ? (
            <>
              <div className="space-y-2">
                <Label>将发送的内容</Label>
                {operation.request_fields.length === 0 ? (
                  <p className="text-xs text-muted-foreground">这个操作不需要发送业务字段。</p>
                ) : null}
                {operation.request_fields.map((field) => (
                  <ValueRefField
                    key={field.field_key}
                    label={`${field.display_name}${field.required ? "（必填）" : ""}`}
                    definition={definition}
                    catalog={catalog}
                    nodeId={node.id}
                    iterationScope={iterationScope}
                    allowClear
                    value={config<Record<string, WorkflowV2ValueRef>>(node, "input_mapping", {})[field.field_key] ?? null}
                    onChange={(next) => {
                      const mapping = { ...config<Record<string, WorkflowV2ValueRef>>(node, "input_mapping", {}) };
                      if (next) mapping[field.field_key] = next;
                      else delete mapping[field.field_key];
                      set({ input_mapping: mapping });
                    }}
                  />
                ))}
              </div>
              <div className="space-y-1.5">
                <Label>可供后续使用的返回内容</Label>
                <ul className="flex flex-wrap gap-1.5">
                  {operation.response_fields.map((field) => (
                    <li key={field.field_key}><Badge variant="secondary">{field.display_name}</Badge></li>
                  ))}
                  {operation.response_fields.length === 0 ? (
                    <li className="text-xs text-muted-foreground">这个操作没有声明返回字段。</li>
                  ) : null}
                </ul>
              </div>
            </>
          ) : null}
          {effect === "write" ? (
            <p className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
              这一步会在外部系统创建或修改数据。测试时默认只检查字段映射，真实写入需要单独确认，且平台无法自动撤销。
            </p>
          ) : null}
        </section>
      );
    }

    case "output": {
      const fields = config<Array<Record<string, unknown>>>(node, "fields", []);
      return (
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <Label>要返回的内容</Label>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={readOnly || fields.length >= 20}
              onClick={() => set({
                fields: [...fields, { key: `field_${fields.length + 1}`, label: "", value_ref: null, primary: false, nullable: false }],
              })}
            >
              <Plus className="mr-1 size-4" aria-hidden="true" />添加一项
            </Button>
          </div>
          {fields.map((field, index) => (
            <div key={index} className="space-y-2 rounded-md border border-border-faint p-2">
              <div className="grid gap-2 sm:grid-cols-[1fr_1fr_2.5rem]">
                <Input
                  aria-label={`返回项 ${index + 1} 名称`}
                  value={String(field.label ?? "")}
                  disabled={readOnly}
                  onChange={(event) => {
                    const next = [...fields];
                    next[index] = { ...field, label: event.target.value };
                    set({ fields: next });
                  }}
                />
                <Input
                  aria-label={`返回项 ${index + 1} 编号`}
                  value={String(field.key ?? "")}
                  disabled={readOnly}
                  onChange={(event) => {
                    const next = [...fields];
                    next[index] = { ...field, key: event.target.value };
                    set({ fields: next });
                  }}
                />
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  aria-label={`删除返回项 ${index + 1}`}
                  disabled={readOnly || fields.length <= 1}
                  onClick={() => set({ fields: fields.filter((_, i) => i !== index) })}
                >
                  <Trash2 className="size-4" aria-hidden="true" />
                </Button>
              </div>
              <ValueRefField
                label={`返回项「${String(field.label || field.key || index + 1)}」的内容`}
                definition={definition}
                catalog={catalog}
                nodeId={node.id}
                iterationScope={iterationScope}
                value={(field.value_ref as WorkflowV2ValueRef | null) ?? null}
                onChange={(next) => {
                  const updated = [...fields];
                  updated[index] = { ...field, value_ref: next };
                  set({ fields: updated });
                }}
              />
              <div className="flex flex-wrap items-center gap-4">
                <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <input
                    type="radio"
                    name="output-primary"
                    checked={Boolean(field.primary)}
                    disabled={readOnly}
                    onChange={() => set({ fields: fields.map((item, i) => ({ ...item, primary: i === index })) })}
                  />
                  主要展示结果
                </label>
                <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={Boolean(field.nullable)}
                    disabled={readOnly}
                    onChange={(event) => {
                      const next = [...fields];
                      next[index] = { ...field, nullable: event.target.checked };
                      set({ fields: next });
                    }}
                  />
                  允许为空
                </label>
              </div>
            </div>
          ))}
        </section>
      );
    }

    default:
      return (
        <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
          {RENDERER_COVERAGE_BLOCKED_MESSAGE}
        </p>
      );
  }
}

function ToggleSection({
  title,
  enabled,
  disabled,
  onToggle,
  children,
}: {
  title: string;
  enabled: boolean;
  disabled?: boolean;
  onToggle: (enabled: boolean) => void;
  children: ReactNode;
}) {
  return (
    <div className="space-y-2 rounded-md border border-border-faint p-2">
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={enabled} disabled={disabled} onChange={(event) => onToggle(event.target.checked)} />
        {title}
      </label>
      {enabled ? children : null}
    </div>
  );
}

/** Structured result fields → the restricted JSON Schema the host accepts. */
function StructuredResultFields({
  schema,
  disabled,
  onChange,
}: {
  schema: Record<string, unknown>;
  disabled?: boolean;
  onChange: (schema: Record<string, unknown>) => void;
}) {
  const properties = (schema.properties && typeof schema.properties === "object"
    ? schema.properties
    : {}) as Record<string, { type?: string }>;
  const required = Array.isArray(schema.required) ? (schema.required as string[]) : [];
  const entries = Object.entries(properties);

  function write(nextProperties: Record<string, { type?: string }>, nextRequired: string[]) {
    onChange({ type: "object", properties: nextProperties, required: nextRequired });
  }

  return (
    <div className="space-y-2 rounded-md border border-border-faint p-2">
      <div className="flex items-center justify-between">
        <Label>结构化结果包含</Label>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={disabled || entries.length >= 50}
          onClick={() => write({ ...properties, [`字段${entries.length + 1}`]: { type: "string" } }, required)}
        >
          <Plus className="mr-1 size-4" aria-hidden="true" />添加字段
        </Button>
      </div>
      {entries.length === 0 ? <p className="text-xs text-muted-foreground">还没有声明字段。</p> : null}
      {entries.map(([key, value]) => (
        <div key={key} className="grid gap-2 sm:grid-cols-[1fr_8rem_5rem_2.5rem]">
          <Input
            aria-label={`字段 ${key} 名称`}
            value={key}
            disabled={disabled}
            onChange={(event) => {
              const nextProperties: Record<string, { type?: string }> = {};
              for (const [existing, existingValue] of entries) {
                nextProperties[existing === key ? event.target.value : existing] = existingValue;
              }
              write(nextProperties, required.map((item) => (item === key ? event.target.value : item)));
            }}
          />
          <select
            aria-label={`字段 ${key} 类型`}
            className="h-9 rounded-md border border-input bg-background px-2 text-sm"
            value={String(value?.type ?? "string")}
            disabled={disabled}
            onChange={(event) => write({ ...properties, [key]: { type: event.target.value } }, required)}
          >
            <option value="string">文本</option>
            <option value="number">数字</option>
            <option value="boolean">是否</option>
            <option value="object">结构</option>
            <option value="array">列表</option>
          </select>
          <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={required.includes(key)}
              disabled={disabled}
              onChange={(event) => write(
                properties,
                event.target.checked ? [...required, key] : required.filter((item) => item !== key),
              )}
            />
            必需
          </label>
          <Button
            type="button"
            size="icon"
            variant="ghost"
            aria-label={`删除字段 ${key}`}
            disabled={disabled}
            onClick={() => {
              const nextProperties = { ...properties };
              delete nextProperties[key];
              write(nextProperties, required.filter((item) => item !== key));
            }}
          >
            <Trash2 className="size-4" aria-hidden="true" />
          </Button>
        </div>
      ))}
    </div>
  );
}

function SkillInputMapping({
  capability,
  definition,
  catalog,
  nodeId,
  value,
  onChange,
  iterationScope,
}: {
  capability: WorkflowV2CapabilityEntry;
  definition: WorkflowV2Definition;
  catalog: WorkflowV2Catalog;
  nodeId: string;
  value: Record<string, WorkflowV2ValueRef>;
  onChange: (next: Record<string, WorkflowV2ValueRef>) => void;
  iterationScope?: IterationScopeOption[];
}) {
  if (capability.input_fields.length === 0) {
    return <p className="text-xs text-muted-foreground">这个能力不需要额外输入。</p>;
  }
  return (
    <div className="space-y-2">
      <Label>传给这个能力的内容</Label>
      {capability.input_fields.map((field) => (
        <ValueRefField
          key={field.key}
          label={`${field.label || field.key}${field.required ? "（必填）" : ""}`}
          definition={definition}
          catalog={catalog}
          nodeId={nodeId}
          iterationScope={iterationScope}
          allowClear
          value={value?.[field.key] ?? null}
          onChange={(next) => {
            const mapping = { ...(value ?? {}) };
            if (next) mapping[field.key] = next;
            else delete mapping[field.key];
            onChange(mapping);
          }}
        />
      ))}
    </div>
  );
}

export default WorkflowV2Inspector;
