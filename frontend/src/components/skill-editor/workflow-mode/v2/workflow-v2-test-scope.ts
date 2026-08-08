/**
 * 只测试所选步骤: which steps must run, and what a simulated upstream value is.
 *
 * The host owns both facts too — it recomputes the closure before executing and
 * re-checks every simulated value against the output types its own graph
 * validator derived. This module exists so the form can show the same closure
 * and refuse an obviously wrong value before a run is started, never so the
 * browser can decide what runs.
 */

import {
  incomingEdges,
  nodeOutputFields,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
} from "./workflow-v2-definition";

/**
 * The minimal prerequisite closure of one step.
 *
 * The walk backwards stops at any step the author simulated: that step is part
 * of the closure (it supplies a value) but its own upstream is not, which is
 * what keeps this *minimal* instead of "the whole graph up to the start".
 */
export function prerequisiteClosure(
  definition: WorkflowV2Definition,
  targetId: string,
  mockedIds: Set<string>,
): Set<string> {
  const closure = new Set<string>();
  const stack = [targetId];
  while (stack.length) {
    const current = stack.pop() as string;
    if (closure.has(current)) continue;
    if (!definition.nodes.some((node) => node.id === current)) continue;
    closure.add(current);
    if (mockedIds.has(current) && current !== targetId) continue;
    for (const edge of incomingEdges(definition, current)) stack.push(edge.source);
  }
  return closure;
}

export type MockField = {
  key: string;
  label: string;
  type: string;
  nullable: boolean;
};

/**
 * Types a person can reasonably type into a form field.
 *
 * A step that also produces structured content, a file or an artifact is *not*
 * offered for simulation: the host requires a simulated step to supply every one
 * of its declared outputs, and a half-simulated step would be neither real nor
 * fake. Such a step simply runs for real inside the closure.
 */
const SIMULATABLE_TYPES = new Set(["text", "number", "boolean", "enum"]);

const MOCK_TYPE_LABELS: Record<string, string> = {
  text: "文本",
  number: "数字",
  boolean: "是/否（填 是 或 否）",
  enum: "选项",
};

function simulatable(type: string): boolean {
  if (type.startsWith("list<")) return SIMULATABLE_TYPES.has(type.slice("list<".length, -1));
  return SIMULATABLE_TYPES.has(type);
}

/**
 * The outputs one step declares, i.e. exactly what may be simulated for it.
 *
 * Returns an empty list when the step cannot be fully simulated — because one
 * of its outputs is not a value a person can type, or because its output shape
 * depends on a config that is not filled in yet. The form then offers nothing
 * for that step and it runs for real.
 */
export function mockFieldsForNode(
  definition: WorkflowV2Definition,
  catalog: WorkflowV2Catalog,
  nodeId: string,
): MockField[] {
  const node = definition.nodes.find((item) => item.id === nodeId);
  if (!node) return [];
  const declared = nodeOutputFields(node, catalog);
  if (declared.length === 0 || declared.some((field) => !simulatable(field.type))) return [];
  return declared.map((field) => ({
    key: field.key,
    label: `${field.key}（${MOCK_TYPE_LABELS[field.type] ?? field.type}）`,
    type: field.type,
    nullable: field.nullable,
  }));
}

export type ParsedMockValue = { ok: true; value: unknown } | { ok: false };

/**
 * Turn one typed-in string into a value of the declared type.
 *
 * There is no implicit conversion: `"12"` is a number only where the step
 * declares a number, and `"true"` is a boolean only where it declares one. That
 * is the same discipline the graph itself uses, so a simulated value can never
 * be something the real step could not have produced.
 */
export function parseMockValue(raw: string, declared: string): ParsedMockValue {
  const text = String(raw ?? "");
  if (declared.startsWith("list<")) {
    const element = declared.slice("list<".length, -1);
    const items = text.split("\n").map((item) => item.trim()).filter(Boolean);
    const parsed: unknown[] = [];
    for (const item of items) {
      const one = parseMockValue(item, element);
      if (!one.ok) return { ok: false };
      parsed.push(one.value);
    }
    return { ok: true, value: parsed };
  }
  if (declared === "number") {
    const value = Number(text.trim());
    return Number.isFinite(value) && text.trim() !== "" ? { ok: true, value } : { ok: false };
  }
  if (declared === "boolean") {
    if (text.trim() === "true" || text.trim() === "是") return { ok: true, value: true };
    if (text.trim() === "false" || text.trim() === "否") return { ok: true, value: false };
    return { ok: false };
  }
  if (!SIMULATABLE_TYPES.has(declared)) return { ok: false };
  return { ok: true, value: text };
}
