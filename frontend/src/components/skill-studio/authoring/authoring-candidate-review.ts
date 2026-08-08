/**
 * The step-3 review: what this draft would actually create, in business words.
 *
 * The screen it feeds is the last thing a user sees before Apply creates a real
 * object, so it has two jobs and they pull in opposite directions: show enough
 * that the draft can be judged, and show nothing an ordinary user should never
 * read. Everything here is therefore a projection — a runtime key becomes a way
 * of working, a bound operation becomes 系统 > 业务操作, a scope reference
 * becomes the name the host resolved — and any fact the projection cannot state
 * in business language is left to the host's own blocking items instead of being
 * printed raw.
 */

import type { GeneralAuthoringSession } from "@/lib/api";

import {
  nodeLabel,
  projectBusinessView,
  readIterationBody,
  type BusinessStep,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
  type WorkflowV2Node,
} from "@/components/skill-editor/workflow-mode/v2/workflow-v2-definition";

type Record_ = Record<string, unknown>;

function asRecord(value: unknown): Record_ | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record_) : null;
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

// --- Skill drafts -----------------------------------------------------------

export type SkillCandidateReview = {
  displayName: string;
  description: string;
  /** 逻辑: how it works and what it produces. */
  logic: string[];
  /** 文件与知识: what it may read, with the host's own readiness. */
  filesAndKnowledge: string[];
  /** 环境与凭据: what the information centre must provide, never named. */
  environment: string[];
  /** 系统 > 业务操作 for every bound external operation. */
  externalOperations: string[];
  /** Bindings the live catalog cannot resolve; these must block Apply. */
  missingOperations: string[];
  /** How many operations this draft binds, and how many could not be named. */
  operationBindingCount: number;
  unresolvedOperationCount: number;
};

/**
 * How this Skill works, explained by what it means rather than by which runtime
 * it selects. The reason is derived from the draft itself, never guessed.
 */
function runModeLines(spec: Record_): string[] {
  const lines: string[] = [];
  const bundleCount = Array.isArray(spec.bundle_files) ? spec.bundle_files.length : 0;
  if (text(spec.runtime_mode) === "deep_agent") {
    lines.push("运行方式：隔离执行。这个能力需要运行脚本或处理文件，会在与业务系统隔离的环境里执行。");
    if (bundleCount > 0) {
      lines.push(`随能力一起保存 ${bundleCount} 个脚本或模板文件。`);
    }
  } else {
    lines.push("运行方式：默认模式。按写好的说明直接作答，不会运行脚本。");
  }
  return lines;
}

const RESULT_KIND_LABELS: Record<string, string> = {
  text: "输出一段文字",
  json: "输出一组分项内容",
  file: "输出一个文件",
};

function resultLines(spec: Record_): string[] {
  const output = asRecord(spec.output_schema);
  const contract = asRecord(output?.result_contract);
  if (!contract) return [];
  const kind = RESULT_KIND_LABELS[text(contract.kind)] ?? "输出结果";
  const description = text(contract.description);
  const keys = Array.isArray(contract.required_keys) ? contract.required_keys.length : 0;
  const line = description ? `${kind}：${description}` : kind;
  return keys > 0 ? [line, `结果里必须包含 ${keys} 项内容。`] : [line];
}

function inputLines(spec: Record_): string[] {
  const input = asRecord(spec.input_schema);
  const fields = Array.isArray(input?.fields) ? (input?.fields as Record_[]) : [];
  if (fields.length === 0) return ["使用时不需要额外填写内容。"];
  // The author's own label, and whether it must be filled in. The field's
  // internal key and its widget type are how the form is built, not something a
  // user needs in order to judge the draft.
  return [
    `使用时需要填写：${fields
      .map((field) => `${text(field.label) || "未命名内容"}${field.required ? "（必填）" : "（可不填）"}`)
      .join("、")}`,
  ];
}

/** 文件与知识 comes from the *session*, because only the host resolved it. */
function resourceLines(session: GeneralAuthoringSession): string[] {
  const lines: string[] = [];
  for (const item of session.resources ?? []) {
    const name = text(item.display_name) || "未命名资料";
    lines.push(item.searchable === false ? `${name}（还在建立索引）` : name);
  }
  for (const item of session.collections ?? []) {
    const name = text(item.display_name) || "未命名资料库";
    lines.push(
      item.ready === false
        ? `${name}（整批纳入，暂时不可用）`
        : `${name}（应用这一版时整批纳入${item.document_count ? `，当前 ${item.document_count} 份文档` : ""}）`,
    );
  }
  return lines;
}

/**
 * 环境与凭据.
 *
 * The variable name is the platform's own wiring detail, and a name like
 * `UPSTREAM_HEADER` says nothing useful to the person approving the draft. What
 * they need is what it is for and whether it must be supplied.
 */
function environmentLines(candidate: Record_): string[] {
  const items = Array.isArray(candidate.environment_requirements)
    ? (candidate.environment_requirements as Record_[])
    : [];
  if (items.length === 0) return ["不需要额外的接入参数。密钥不会保存在草稿或版本里。"];
  return items.map((item) => {
    const purpose = text(item.purpose) || "用途未说明";
    return `${purpose}${item.required ? "（必须由信息中心提供）" : "（可选）"}`;
  });
}

/** Same sentence the manual selector uses when a binding cannot be resolved. */
export const UNRESOLVED_OPERATION_MESSAGE = "请联系信息中心配置该操作";

/**
 * The operations this Skill would call, as 系统 > 业务操作.
 *
 * The names come from the live member-safe catalog, so an operation the
 * information centre has since disabled or deleted resolves to nothing — and
 * that is reported as something to go fix rather than printed as a raw id.
 */
function skillOperationLines(
  spec: Record_,
  operationNames: Map<string, string>,
): { lines: string[]; missing: string[]; bindingCount: number; unresolvedCount: number } {
  const lines: string[] = [];
  const missing: string[] = [];
  let unresolvedCount = 0;
  const bindings = Array.isArray(spec.external_operations)
    ? (spec.external_operations as Record_[])
    : [];
  for (const binding of bindings) {
    const key = `${text(binding.connection_id)}:${text(binding.operation_id)}`;
    const named = operationNames.get(key);
    if (named) {
      lines.push(`将使用：${named}`);
    } else {
      unresolvedCount += 1;
      missing.push(UNRESOLVED_OPERATION_MESSAGE);
    }
  }
  return {
    lines: [...new Set(lines)],
    missing: [...new Set(missing)],
    bindingCount: bindings.length,
    unresolvedCount,
  };
}

export function projectSkillCandidateReview(
  candidate: Record<string, unknown>,
  session: GeneralAuthoringSession,
  /** `连接:操作` → 系统 > 业务操作, resolved by the host's own catalog. */
  operationNames: Map<string, string> = new Map(),
): SkillCandidateReview | null {
  const spec = asRecord(candidate.skill_spec);
  if (!spec) return null;
  const operations = skillOperationLines(spec, operationNames);
  return {
    displayName: text(candidate.display_name),
    description: text(candidate.description),
    logic: [...runModeLines(spec), ...inputLines(spec), ...resultLines(spec)],
    filesAndKnowledge: resourceLines(session),
    environment: environmentLines(candidate),
    externalOperations: operations.lines,
    // Kept apart from the resolved lines: this is the part that has to stop
    // Apply, and the panel shows it as a problem rather than as a fact.
    missingOperations: operations.missing,
    operationBindingCount: operations.bindingCount,
    unresolvedOperationCount: operations.unresolvedCount,
  };
}

// --- Workflow (V2) drafts ---------------------------------------------------

export type WorkflowCandidateStep = {
  nodeId: string;
  label: string;
  kind: BusinessStep["kind"];
  /** Key configuration, one business sentence per fact. */
  config: string[];
  /** Resources this step points at that the draft cannot use. */
  missing: string[];
  /** Named branches, for a 条件判断 step. */
  branches: Array<{ label: string; steps: WorkflowCandidateStep[] }>;
};

export type WorkflowCandidateReview = {
  steps: WorkflowCandidateStep[];
  /** Set when the topology cannot be shown faithfully as an ordered list. */
  complexReason: string | null;
  /** Every 系统 > 业务操作 this flow would call. */
  externalOperations: string[];
  /** Whether the answer carries the sources it used through to the output. */
  sourcePropagation: string;
  /** Union of every step's missing resources, deduplicated. */
  missing: string[];
  /** How many steps bind an operation, and how many could not be named. */
  operationBindingCount: number;
  unresolvedOperationCount: number;
};

function resourceNameIndex(session: GeneralAuthoringSession): Map<string, string> {
  const index = new Map<string, string>();
  for (const item of session.resources ?? []) {
    if (item.doc_id) index.set(String(item.doc_id), text(item.display_name) || "未命名资料");
  }
  for (const item of session.collections ?? []) {
    index.set(String(item.collection_id), `${text(item.display_name) || "未命名资料库"}（整库）`);
  }
  return index;
}

function knowledgeLines(
  node: WorkflowV2Node,
  names: Map<string, string>,
): { config: string[]; missing: string[] } {
  const config: string[] = [];
  const missing: string[] = [];
  const refs = Array.isArray((node.config as Record_)?.scope_refs)
    ? ((node.config as Record_).scope_refs as Record_[])
    : [];
  const found: string[] = [];
  for (const ref of refs) {
    const id = text(ref.id);
    const name = names.get(id);
    if (name) found.push(name);
    else missing.push("这一步要查的资料不在你选择的范围里，请在上一步补选后再应用。");
  }
  if (found.length) config.push(`会检索：${found.join("、")}`);
  return { config, missing };
}

function externalActionLine(node: WorkflowV2Node): string {
  const config = (node.config ?? {}) as Record_;
  const effect = text(config.effect) === "write" ? "写入" : "读取";
  // Ids are how the host resolves the target; the operation's business name is
  // what a user recognises. The names live in the session's own catalog, so an
  // unresolved id is described rather than printed.
  return `会${effect}外部系统（${text(config.operation_id) ? "已选择具体操作" : "还没有选择具体操作"}）`;
}

function stepConfig(
  node: WorkflowV2Node,
  names: Map<string, string>,
  operationNames: Map<string, string>,
): { config: string[]; missing: string[] } {
  const config = (node.config ?? {}) as Record_;
  switch (node.type) {
    case "knowledge_retrieval":
      return knowledgeLines(node, names);
    case "external_action": {
      const key = `${text(config.connection_id)}:${text(config.operation_id)}`;
      const named = operationNames.get(key);
      const effect = text(config.effect) === "write" ? "写入" : "读取";
      return named
        ? { config: [`会${effect}：${named}`], missing: [] }
        : {
          config: [externalActionLine(node)],
          missing: text(config.operation_id)
            ? ["这一步要用的外部操作当前不可用，请联系信息中心配置后再应用。"]
            : [],
        };
    }
    case "skill":
      return {
        config: [text(config.skill_id) ? "会调用另一个已发布的能力" : "还没有选择要调用的能力"],
        missing: text(config.skill_id) ? [] : [],
      };
    case "condition": {
      const cases = Array.isArray(config.cases) ? (config.cases as Record_[]) : [];
      return {
        config: cases.length
          ? [`按 ${cases.length} 种情况分别处理，其余走「${text(config.else_label) || "其他情况"}」`]
          : [],
        missing: [],
      };
    }
    case "iteration": {
      const body = readIterationBody(node);
      return { config: [`逐项处理，内部有 ${body.nodes.length} 个步骤`], missing: [] };
    }
    case "output": {
      const fields = Array.isArray(config.fields) ? (config.fields as Record_[]) : [];
      return {
        config: fields.length
          ? [`最终给出：${fields.map((field) => text(field.label) || "未命名内容").join("、")}`]
          : [],
        missing: [],
      };
    }
    case "start_input": {
      const fields = Array.isArray(config.fields) ? (config.fields as Record_[]) : [];
      return {
        config: fields.length
          ? [`开始时需要填写：${fields.map((field) => text(field.label) || "未命名内容").join("、")}`]
          : [],
        missing: [],
      };
    }
    default:
      return { config: [], missing: [] };
  }
}

/**
 * Whether the answer still carries where it came from.
 *
 * A flow that searches knowledge and then answers, but never passes the sources
 * along, produces an answer nobody can check — and that is precisely the kind of
 * thing that is invisible in a list of step names.
 */
function sourcePropagationLine(definition: WorkflowV2Definition): string {
  const retrieves = definition.nodes.some((node) => node.type === "knowledge_retrieval");
  if (!retrieves) return "这个流程不查知识资料。";
  const serialized = JSON.stringify(
    definition.nodes.filter((node) => node.type !== "knowledge_retrieval").map((node) => node.config ?? {}),
  );
  return serialized.includes("source_refs") || serialized.includes("used_source_refs")
    ? "查到的资料会作为来源一直带到最终结果。"
    : "查到的资料没有作为来源带到最终结果，使用者将无法核对答案出处。";
}

function projectSteps(
  steps: BusinessStep[],
  catalog: WorkflowV2Catalog,
  names: Map<string, string>,
  operationNames: Map<string, string>,
): WorkflowCandidateStep[] {
  return steps.map((step) => {
    const { config, missing } = stepConfig(step.node, names, operationNames);
    return {
      nodeId: step.node.id,
      label: nodeLabel(step.node, catalog),
      kind: step.kind,
      config,
      missing,
      branches:
        step.kind === "branch"
          ? step.branches.map((branch) => ({
            label: branch.label,
            steps: projectSteps(branch.steps, catalog, names, operationNames),
          }))
          : step.kind === "parallel"
            ? step.lanes.map((lane, index) => ({
              label: `并行分支 ${index + 1}`,
              steps: projectSteps(lane.steps, catalog, names, operationNames),
            }))
            : [],
    };
  });
}

function collectMissing(steps: WorkflowCandidateStep[]): string[] {
  const found: string[] = [];
  for (const step of steps) {
    found.push(...step.missing);
    for (const branch of step.branches) found.push(...collectMissing(branch.steps));
  }
  return [...new Set(found)];
}

/**
 * Which external systems this flow would call, straight from the definition.
 *
 * Deliberately independent of the V2 *node* catalog: that catalog is what turns
 * a graph into readable steps, and it is a second host read that can still be in
 * flight or have failed. Deriving the binding facts from it made "the node
 * catalog has not arrived" indistinguishable from "this flow calls nothing",
 * which let Apply run on a flow with an unverified external write. The step list
 * still needs the node catalog; this does not.
 *
 * A step that has not picked an operation yet is a configuration gap the host's
 * own validator reports — it is not a binding waiting on the operation catalog.
 */
export function workflowExternalOperations(
  definition: WorkflowV2Definition | null | undefined,
  operationNames: Map<string, string>,
): { lines: string[]; bindingCount: number; unresolvedCount: number } {
  if (!definition) return { lines: [], bindingCount: 0, unresolvedCount: 0 };
  const lines: string[] = [];
  let bindingCount = 0;
  let unresolvedCount = 0;
  const visit = (nodes: WorkflowV2Node[]) => {
    for (const node of nodes) {
      if (node.type === "iteration") visit(readIterationBody(node).nodes);
      if (node.type !== "external_action") continue;
      const config = (node.config ?? {}) as Record_;
      // A step that has not picked an operation yet is a config gap the host's
      // own validator reports; it is not a *binding* waiting on the catalog.
      if (!text(config.connection_id) || !text(config.operation_id)) continue;
      bindingCount += 1;
      const key = `${text(config.connection_id)}:${text(config.operation_id)}`;
      const named = operationNames.get(key);
      if (!named) unresolvedCount += 1;
      const effect = text(config.effect) === "write" ? "写入" : "读取";
      lines.push(`${effect}：${named ?? "该外部操作当前不可用"}`);
    }
  };
  visit(definition.nodes);
  return { lines: [...new Set(lines)], bindingCount, unresolvedCount };
}

export function projectWorkflowCandidateReview(
  definition: WorkflowV2Definition,
  catalog: WorkflowV2Catalog,
  session: GeneralAuthoringSession,
  /** `连接:操作` → 系统 > 业务操作, resolved by the host's own catalog. */
  operationNames: Map<string, string> = new Map(),
): WorkflowCandidateReview {
  const projection = projectBusinessView(definition, catalog);
  const names = resourceNameIndex(session);
  const steps = projectSteps(projection.steps, catalog, names, operationNames);
  const operations = workflowExternalOperations(definition, operationNames);
  return {
    steps,
    complexReason: projection.complexReason,
    externalOperations: operations.lines,
    sourcePropagation: sourcePropagationLine(definition),
    missing: collectMissing(steps),
    operationBindingCount: operations.bindingCount,
    unresolvedOperationCount: operations.unresolvedCount,
  };
}
