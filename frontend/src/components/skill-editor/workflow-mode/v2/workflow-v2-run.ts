/**
 * Run projection for the test workbench.
 *
 * Everything here is derived from persisted facts: the owner-scoped studio
 * preview row and the node trace the coordinator checkpoints after every
 * terminal node. The browser keeps no "it succeeded" bit of its own, and a
 * status this module cannot prove from the trace is reported as 等待 or
 * 未执行 — never as 成功.
 */

import {
  answerSourceGroups,
  isKnowledgeGrounding,
  knowledgeSourceForRef,
  type KnowledgeGrounding,
} from "@/lib/knowledge-grounding";

import type { WorkflowV2Definition } from "./workflow-v2-definition";
import { incomingEdges } from "./workflow-v2-definition";
import { RUN_STEP_STATUS_LABELS, workflowV2ReasonMessage, type RunStepStatus } from "./workflow-v2-copy";

export type WorkflowV2TraceNode = {
  node_id: string;
  type?: string;
  label?: string;
  status?: string;
  attempts?: number;
  duration_ms?: number;
  iteration_index?: number | null;
  active_ports?: string[];
  error_code?: string;
  error_message?: string;
  child_run_id?: string;
  effect?: string;
  test_mode?: string;
  [key: string]: unknown;
};

export type WorkflowV2Trace = {
  nodes: WorkflowV2TraceNode[];
};

/**
 * The preview projection returns whatever the run stored. V1 stores an array of
 * steps; V2 stores an object with a `nodes` list. Anything else yields null
 * rather than a half-read trace.
 */
export function readWorkflowV2Trace(raw: unknown): WorkflowV2Trace | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const value = raw as Record<string, unknown>;
  if (value.format !== "general_workflow_v2") return null;
  const nodes = Array.isArray(value.nodes) ? value.nodes : [];
  return {
    nodes: nodes
      .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
      .map((item) => ({ ...(item as WorkflowV2TraceNode), node_id: String(item.node_id ?? "") }))
      .filter((item) => item.node_id),
  };
}

/**
 * Fold `after_seq` node events into the trace the projection already speaks.
 *
 * The workbench reads progress incrementally — only events newer than the last
 * `seq` it saw — instead of re-downloading the whole trace on every tick. The
 * host writes one `workflow_node_finished` event per terminal node with the
 * same payload shape the checkpointed trace carries, so folding them produces
 * exactly the trace the run would have shown, one node at a time.
 *
 * Events arrive in `seq` order; a later event for the same node replaces the
 * earlier one, which is what makes a retry land on its final state.
 */
export function applyRunEvents(
  base: WorkflowV2Trace | null,
  events: Array<{ event_type: string; payload: Record<string, unknown> }>,
): WorkflowV2Trace {
  const byNode = new Map<string, WorkflowV2TraceNode>();
  for (const entry of base?.nodes ?? []) {
    byNode.set(`${entry.node_id}::${entry.iteration_index ?? ""}`, entry);
  }
  for (const event of events) {
    if (event.event_type !== "workflow_node_finished") continue;
    const payload = event.payload ?? {};
    const nodeId = String(payload.node_id ?? "");
    if (!nodeId) continue;
    const iterationIndex = payload.iteration_index === undefined ? null : payload.iteration_index;
    byNode.set(`${nodeId}::${iterationIndex ?? ""}`, {
      ...(payload as WorkflowV2TraceNode),
      node_id: nodeId,
      iteration_index: iterationIndex as number | null,
    });
  }
  return { nodes: [...byNode.values()] };
}

export type RunPhase = "idle" | "running" | "success" | "failed" | "cancelled";

export function runPhase(status: string | null | undefined, running: boolean): RunPhase {
  if (running) return "running";
  const value = String(status ?? "").toLowerCase();
  if (value === "success") return "success";
  if (value === "failed" || value === "error") return "failed";
  if (value === "cancelled" || value === "canceled") return "cancelled";
  if (value === "running" || value === "pending" || value === "queued") return "running";
  return "idle";
}

/**
 * Per-step status for the graph overlay.
 *
 * A step counts as *activated* only when an upstream step terminated
 * successfully and really opened the port this step hangs off — that is a fact
 * written into the trace (`active_ports`), not a guess. Branches that were
 * never opened stay 未执行 instead of being shown as failed.
 */
export function projectRunStepStatuses(
  definition: WorkflowV2Definition,
  trace: WorkflowV2Trace | null,
  phase: RunPhase,
): Record<string, RunStepStatus> {
  const terminal = new Map<string, WorkflowV2TraceNode>();
  for (const entry of trace?.nodes ?? []) {
    // Top-level statuses only; iteration items are summarized on their parent.
    if (entry.iteration_index !== null && entry.iteration_index !== undefined) continue;
    terminal.set(entry.node_id, entry);
  }
  const statuses: Record<string, RunStepStatus> = {};
  for (const node of definition.nodes) {
    const entry = terminal.get(node.id);
    if (entry) {
      statuses[node.id] = entry.status === "failed" ? "failed" : entry.status === "success" ? "success" : "not_executed";
      continue;
    }
    if (phase === "idle") {
      statuses[node.id] = "waiting";
      continue;
    }
    const incoming = incomingEdges(definition, node.id);
    const activated = node.type === "start_input"
      ? terminal.size > 0 || phase === "running"
      : incoming.some((edge) => {
        const upstream = terminal.get(edge.source);
        return Boolean(upstream)
          && upstream?.status === "success"
          && (upstream.active_ports ?? []).includes(edge.source_port);
      });
    if (phase === "running") statuses[node.id] = activated ? "running" : "waiting";
    else statuses[node.id] = "not_executed";
  }
  return statuses;
}

export function runStepStatusLabel(status: RunStepStatus): string {
  return RUN_STEP_STATUS_LABELS[status];
}

export type RunSummary = {
  phase: RunPhase;
  headline: string;
  durationText: string | null;
  stepCount: number;
};

function formatSeconds(durationMs: number | null | undefined): string | null {
  if (durationMs === null || durationMs === undefined || !Number.isFinite(durationMs)) return null;
  const seconds = Math.max(0, durationMs) / 1000;
  return seconds < 10 ? `${seconds.toFixed(1)} 秒` : `${Math.round(seconds)} 秒`;
}

export function summarizeRun(
  phase: RunPhase,
  trace: WorkflowV2Trace | null,
  durationMs: number | null | undefined,
  failedLabel?: string | null,
): RunSummary {
  const stepCount = (trace?.nodes ?? []).filter(
    (node) => node.iteration_index === null || node.iteration_index === undefined,
  ).length;
  const durationText = formatSeconds(durationMs);
  const headline = phase === "success"
    ? "测试通过"
    : phase === "failed"
      ? failedLabel ? `测试未通过 · 停在${failedLabel}` : "测试未通过"
      : phase === "cancelled"
        ? "测试已取消"
        : phase === "running"
          ? "测试进行中"
          : "尚未测试";
  return { phase, headline, durationText, stepCount };
}

export type RunFailure = {
  nodeId: string;
  label: string;
  /** Plain-language explanation. Never a raw code. */
  message: string;
  /** Stable code, for the collapsed technical detail only. */
  code: string;
};

export function findRunFailure(trace: WorkflowV2Trace | null): RunFailure | null {
  const failed = (trace?.nodes ?? []).find((node) => node.status === "failed");
  if (!failed) return null;
  return {
    nodeId: failed.node_id,
    label: String(failed.label || ""),
    message: workflowV2ReasonMessage(failed.error_code, "这一步执行时出现问题，后续步骤尚未执行。"),
    code: String(failed.error_code || ""),
  };
}

// -- step detail --------------------------------------------------------------

/**
 * Chinese labels for the host's `trace_projection` keys.
 *
 * A key without a label is dropped rather than shown raw: a normal user must
 * never read `used_source_ref_count` on the step detail panel.
 */
export const TRACE_FIELD_LABELS: Record<string, string> = {
  field_keys: "表单字段",
  provided_field_keys: "已填写字段",
  input_mode: "读取方式",
  file_count: "文件数量",
  text_length: "内容长度",
  scope_count: "知识范围",
  hit_count: "找到相关资料",
  source_ref_count: "可引用来源",
  output_mode: "输出方式",
  used_source_ref_count: "实际采用的来源",
  variable_keys: "使用的内容",
  input_count: "处理前条目",
  output_count: "处理后条目",
  terminal_status: "能力运行结果",
  matched_case: "命中的分支",
  matched: "是否命中",
  mode: "汇总方式",
  selected_key: "采用的分支",
  item_count: "条目数量",
  failed_index: "失败的条目",
  connection_display_name: "外部系统",
  operation_display_name: "操作",
  effect: "操作类型",
  status: "外部系统结果",
  primary_key: "主要展示结果",
};

const VALUE_LABELS: Record<string, string> = {
  single: "单个文件",
  list: "多个文件",
  text: "文本",
  object: "结构化结果",
  read: "读取数据",
  write: "写入数据",
  first_active: "汇总一个实际分支",
  wait_all: "等待全部步骤",
  success: "成功",
  failed: "失败",
  needs_manual_confirmation: "需要人工确认",
  sample: "使用测试结果样例",
  real: "真实写入",
  true: "是",
  false: "否",
};

/**
 * Which projected trace keys describe what went *into* a step.
 *
 * The split is the host's own vocabulary, not a second contract: these are the
 * keys the node registry declares in `trace_projection` that answer "what did
 * this step receive", and the rest answer "what did it produce / do".
 */
const INPUT_TRACE_KEYS = new Set([
  "field_keys",
  "provided_field_keys",
  "input_mode",
  "file_count",
  "scope_count",
  "variable_keys",
  "input_count",
  "item_count",
  "connection_display_name",
  "operation_display_name",
  "effect",
]);

export type StepDetailField = { label: string; value: string };

/** The step's own input summary, as far as the persisted trace can prove it. */
export function stepInputFields(entry: WorkflowV2TraceNode | null | undefined): StepDetailField[] {
  return stepDetailFields(entry).filter((field) => INPUT_LABELS.has(field.label));
}

const INPUT_LABELS = new Set(
  Object.entries(TRACE_FIELD_LABELS)
    .filter(([key]) => INPUT_TRACE_KEYS.has(key))
    .map(([, label]) => label),
);

export type StepOutputEntry = {
  /** Business name for this result, never a raw output key. */
  label: string;
  preview: string;
  count: number | null;
};

/**
 * The step's results, from the host's bounded `outputs_summary`.
 *
 * `resultLabel` maps an internal output key to the business name the catalog
 * (or the author's own field label) gives it; an unmapped key is shown as
 * 结果 rather than leaked raw.
 */
export function stepOutputEntries(
  entry: WorkflowV2TraceNode | null | undefined,
  resultLabel: (outputKey: string) => string,
): StepOutputEntry[] {
  const summary = entry?.outputs_summary;
  if (!summary || typeof summary !== "object" || Array.isArray(summary)) return [];
  return Object.entries(summary as Record<string, unknown>)
    .map(([key, raw]) => {
      const value = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
      const preview = typeof value.preview === "string" ? value.preview : "";
      const count = typeof value.count === "number" ? value.count : null;
      return { label: resultLabel(key), preview, count };
    })
    .filter((item) => item.preview !== "" || item.count !== null);
}

/** The source references one trace entry recorded, deduplicated. */
export function stepSourceRefs(entry: WorkflowV2TraceNode | null | undefined): Set<string> {
  const summary = entry?.outputs_summary;
  const refs = new Set<string>();
  if (summary && typeof summary === "object" && !Array.isArray(summary)) {
    for (const raw of Object.values(summary as Record<string, unknown>)) {
      const value = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
      for (const ref of Array.isArray(value.source_refs) ? value.source_refs : []) {
        const text = String(ref).trim();
        if (text) refs.add(text);
      }
    }
  }
  return refs;
}

/**
 * Which sources this step actually adopted.
 *
 * `sourceName` resolves a host source reference to a document title; a
 * reference the page cannot name is dropped rather than shown as an opaque id.
 */
export function stepSourceNames(
  entry: WorkflowV2TraceNode | null | undefined,
  sourceName: (ref: string) => string | null,
): string[] {
  const named: string[] = [];
  for (const ref of stepSourceRefs(entry)) {
    const name = sourceName(ref);
    if (name) named.push(name);
  }
  return [...new Set(named)].sort();
}

/**
 * The run's adopted grounding, narrowed to one step.
 *
 * The step detail used to hand `AnswerSources` the whole run's grounding, so a
 * flow with two retrieval steps showed both steps' sources under either one —
 * the opposite of "what this step used". The narrowing is an intersection, and
 * fail-closed on both sides: a reference the step did not record is dropped, and
 * so is one the host's verified grounding does not resolve to exactly one source
 * (`knowledgeSourceForRef`'s own rule). Nothing is inferred from titles.
 *
 * Returns `null` when nothing survives, so the caller renders no source block
 * rather than an empty one.
 */
export function stepGrounding(
  entry: WorkflowV2TraceNode | null | undefined,
  grounding: unknown,
): KnowledgeGrounding | null {
  if (!isKnowledgeGrounding(grounding)) return null;
  const refs = stepSourceRefs(entry);
  if (refs.size === 0) return null;
  const kept = [...refs]
    .map((ref) => knowledgeSourceForRef(grounding, ref))
    .filter((source): source is NonNullable<typeof source> => source !== null);
  if (kept.length === 0) return null;
  return { ...grounding, sources: kept };
}

export function stepDetailFields(entry: WorkflowV2TraceNode | null | undefined): StepDetailField[] {
  if (!entry) return [];
  const fields: StepDetailField[] = [];
  for (const [key, label] of Object.entries(TRACE_FIELD_LABELS)) {
    if (!(key in entry)) continue;
    // Every trace entry carries the node's own terminal `status`; only an
    // external action means "what the外部系统 answered" by it.
    if (key === "status" && entry.type !== "external_action") continue;
    const raw = entry[key];
    if (raw === null || raw === undefined || raw === "") continue;
    const value = Array.isArray(raw)
      ? raw.map((item) => VALUE_LABELS[String(item)] ?? String(item)).join("、")
      : VALUE_LABELS[String(raw)] ?? String(raw);
    if (!value) continue;
    fields.push({ label, value });
  }
  return fields;
}

export function stepDurationText(entry: WorkflowV2TraceNode | null | undefined): string | null {
  return formatSeconds(entry?.duration_ms ?? null);
}

export function stepRetryCount(entry: WorkflowV2TraceNode | null | undefined): number {
  const attempts = Number(entry?.attempts ?? 1);
  return Number.isFinite(attempts) && attempts > 1 ? attempts - 1 : 0;
}

// -- adopted sources ----------------------------------------------------------

/**
 * Whether the "参考来源" surface has anything to show.
 *
 * The projection itself is not re-derived here: `answerSourceGroups` is the
 * existing fail-closed owner, and `<AnswerSources />` is the existing renderer.
 * A run whose answer adopted nothing yields zero groups, and the caller renders
 * nothing at all rather than an empty citation card.
 */
export function hasAdoptedSources(grounding: unknown): boolean {
  return answerSourceGroups(grounding).length > 0;
}
