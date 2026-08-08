/**
 * Business projection of the authoring session's server-side diff.
 *
 * The session publishes `workflow_node` / `workflow_edge` entries keyed by the
 * host's own ids. Those ids are not user vocabulary, so this module resolves
 * each one to the step name in whichever definition still contains it, and
 * emits 增加 / 调整 / 将删除 entries a normal user can read. An id that cannot
 * be resolved is described by its step type, never printed.
 */

import type { GeneralAuthoringDiffEntry } from "@/lib/api";

import type { WorkflowV2Catalog, WorkflowV2Definition, WorkflowV2Node } from "./workflow-v2-definition";
import { nodeLabel } from "./workflow-v2-definition";

export type DiffChange = "added" | "modified" | "removed";

export const DIFF_CHANGE_LABELS: Record<DiffChange, string> = {
  added: "新增",
  modified: "修改",
  removed: "将删除",
};

export type BusinessDiffEntry = {
  change: DiffChange;
  /** e.g. "新增 风险点评能力" */
  title: string;
  /** e.g. "在高风险分支增加风险点评步骤" */
  detail: string;
  /** For "定位到画布". Never rendered as text. */
  nodeId?: string;
};

function resolveNode(
  nodeId: string,
  before: WorkflowV2Definition | null,
  after: WorkflowV2Definition | null,
): WorkflowV2Node | null {
  return (
    after?.nodes.find((node) => node.id === nodeId)
    ?? before?.nodes.find((node) => node.id === nodeId)
    ?? null
  );
}

function edgeDescription(
  edgeId: string,
  before: WorkflowV2Definition | null,
  after: WorkflowV2Definition | null,
  catalog: WorkflowV2Catalog,
): string {
  const edge = after?.edges.find((item) => item.id === edgeId) ?? before?.edges.find((item) => item.id === edgeId);
  if (!edge) return "调整了一处流程走向";
  const source = resolveNode(edge.source, before, after);
  const target = resolveNode(edge.target, before, after);
  const sourceName = source ? nodeLabel(source, catalog) : "上一步";
  const targetName = target ? nodeLabel(target, catalog) : "下一步";
  return `${sourceName} → ${targetName}`;
}

/**
 * Group the raw entries into what the drawer shows.
 *
 * Edges are collapsed into one "调整 N 处流程走向" entry because a normal user
 * reads "the flow changed here", not a list of connections.
 */
export function projectConversationDiff(
  entries: GeneralAuthoringDiffEntry[] | undefined,
  context: {
    before: WorkflowV2Definition | null;
    after: WorkflowV2Definition | null;
    catalog: WorkflowV2Catalog;
  },
): BusinessDiffEntry[] {
  const result: BusinessDiffEntry[] = [];
  const edgeDetails: string[] = [];
  let edgeChange: DiffChange = "modified";

  for (const entry of entries ?? []) {
    if (entry.kind === "field" && entry.path === "display_name") {
      result.push({ change: "modified", title: "修改 流程名称", detail: String(entry.after ?? "") });
      continue;
    }
    if (entry.kind === "field" && entry.path === "description") {
      result.push({ change: "modified", title: "修改 流程说明", detail: String(entry.after ?? "") });
      continue;
    }
    if (entry.kind === "workflow_node") {
      const node = resolveNode(entry.path, context.before, context.after);
      const change: DiffChange = entry.change === "added"
        ? "added"
        : entry.change === "removed"
          ? "removed"
          : "modified";
      const typeLabel = node
        ? context.catalog.byType.get(node.type)?.user_label ?? "步骤"
        : context.catalog.byType.get(String(entry.node_type ?? ""))?.user_label ?? "步骤";
      const name = node ? nodeLabel(node, context.catalog) : typeLabel;
      result.push({
        change,
        title: `${DIFF_CHANGE_LABELS[change]} ${name}`,
        detail: change === "added"
          ? `新增一个「${typeLabel}」步骤`
          : change === "removed"
            ? `将删除「${typeLabel}」步骤`
            : `调整了「${typeLabel}」步骤的设置`,
        nodeId: entry.path,
      });
      continue;
    }
    if (entry.kind === "workflow_edge") {
      if (entry.change === "removed") edgeChange = "removed";
      edgeDetails.push(edgeDescription(entry.path, context.before, context.after, context.catalog));
      continue;
    }
    if (entry.kind === "environment") {
      result.push({ change: "modified", title: "修改 运行环境声明", detail: entry.path });
      continue;
    }
    if (entry.kind === "resource") {
      const change: DiffChange = entry.change === "added" ? "added" : entry.change === "removed" ? "removed" : "modified";
      result.push({ change, title: `${DIFF_CHANGE_LABELS[change]} 参考资料`, detail: "本流程使用的资料有变化" });
    }
  }

  if (edgeDetails.length) {
    result.push({
      change: edgeChange === "removed" ? "modified" : "added",
      title: `调整 ${edgeDetails.length} 处流程走向`,
      detail: edgeDetails.slice(0, 4).join("；"),
    });
  }
  return result;
}

/**
 * The drawer's one-line summary.
 *
 * Reads "本轮没有业务改动" rather than an empty list, so a refusal is visible
 * instead of looking like a rendering failure.
 */
export function summarizeBusinessDiff(entries: BusinessDiffEntry[]): string {
  if (entries.length === 0) return "本轮没有业务改动";
  const counts = entries.reduce<Record<DiffChange, number>>(
    (acc, entry) => ({ ...acc, [entry.change]: (acc[entry.change] ?? 0) + 1 }),
    { added: 0, modified: 0, removed: 0 },
  );
  return (["added", "modified", "removed"] as DiffChange[])
    .filter((change) => counts[change] > 0)
    .map((change) => `${DIFF_CHANGE_LABELS[change]} ${counts[change]} 处`)
    .join("，");
}
