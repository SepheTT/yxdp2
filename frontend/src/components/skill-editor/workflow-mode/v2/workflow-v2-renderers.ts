/**
 * The closed renderer / inspector map.
 *
 * The backend safe catalog is the capability fact source; this file is only the
 * frontend's half of the前后端一致性门: which node types this build can draw
 * and configure. If the catalog ever returns a type that is not in this map the
 * editing is disabled — the graph can still be projected as read-only cards.
 * It must never fall back to a generic JSON editing form.
 */

import type { WorkflowV2Catalog, WorkflowV2NodeType } from "./workflow-v2-definition";
import { WORKFLOW_V2_NODE_TYPES } from "./workflow-v2-definition";

/** The types this build can display. Adding one is a code change. */
export const WORKFLOW_V2_INSPECTOR_TYPES: readonly WorkflowV2NodeType[] = WORKFLOW_V2_NODE_TYPES;

const INSPECTOR_SET = new Set<string>(WORKFLOW_V2_INSPECTOR_TYPES);

export function nodeIsRenderable(type: string): boolean {
  return INSPECTOR_SET.has(type);
}

/** Inspect the stored graph before the editable normalizer can drop a type.
 * No second fixed-node list: use the host catalog and this build's inspector
 * coverage, including iteration bodies. Resource encounter lists use the
 * existing controlled batch composition and have no ordinary form editor.
 */
export function workflowRequiresReadOnlyView(raw: unknown, catalog: WorkflowV2Catalog): boolean {
  if (!raw || typeof raw !== "object") return true;
  const graph = raw as Record<string, unknown>;
  if (!Array.isArray(graph.nodes)) return true;
  return graph.nodes.some((rawNode) => {
    if (!rawNode || typeof rawNode !== "object") return true;
    const node = rawNode as Record<string, unknown>;
    const type = typeof node.type === "string" ? node.type : "";
    const entry = catalog.byType.get(type);
    if (!nodeIsRenderable(type) || !entry || entry.selectable === false) return true;
    const config = node.config as Record<string, unknown> | undefined;
    if ((type === "table_prepare" || type === "table_review_result") && config?.mode !== "user_table_review/v1") return true;
    if (type === "start_input" && Array.isArray(config?.fields)
      && config.fields.some((field) => field?.type === "list<encounter>")) return true;
    return Boolean(config?.body && workflowRequiresReadOnlyView(config.body, catalog));
  });
}

export type RendererCoverage = {
  ok: boolean;
  /** Catalog types this build cannot draw. Editing must be disabled. */
  missing: string[];
  /** Types this build knows about but the backend no longer offers. */
  extra: string[];
};

export function catalogRendererCoverage(catalog: WorkflowV2Catalog): RendererCoverage {
  const catalogTypes = catalog.raw.nodes.map((node) => node.type);
  const catalogSet = new Set(catalogTypes);
  const missing = catalogTypes.filter((type) => !INSPECTOR_SET.has(type)).sort();
  const extra = [...INSPECTOR_SET].filter((type) => !catalogSet.has(type)).sort();
  return { ok: missing.length === 0 && extra.length === 0, missing, extra };
}

export const RENDERER_COVERAGE_BLOCKED_MESSAGE =
  "这个流程里有当前版本无法编辑的步骤，已停止编辑以免改坏它。请联系信息中心升级后再试。";

// -- palette -----------------------------------------------------------------

export type PaletteGroup = {
  id: "basic" | "more";
  title: string;
  types: WorkflowV2NodeType[];
};

/**
 * Frozen palette order.
 *
 * "基础节点" is the set an ordinary user needs for the common 知识问答 shape;
 * everything else stays under "更多节点" so the first screen is not a
 * long wall. Labels and descriptions always come from the catalog.
 */
const BASIC_TYPES: WorkflowV2NodeType[] = [
  "start_input",
  "skill",
  "table_prepare",
  "iteration",
  "merge",
  "output",
];

const MORE_TYPES: WorkflowV2NodeType[] = [
  "document_extract",
  "grounded_structure_extract",
  "template_transform",
  "list_operator",
  "merge",
  "iteration",
  "external_action",
];

export function paletteGroups(catalog: WorkflowV2Catalog): PaletteGroup[] {
  const available = new Set(catalog.raw.nodes.filter(node => node.available !== false && node.selectable !== false).map((node) => node.type));
  const basic = BASIC_TYPES.filter((type) => available.has(type));
  const known = new Set<string>([...BASIC_TYPES, ...MORE_TYPES]);
  const more = [
    ...MORE_TYPES.filter((type) => available.has(type) && !basic.includes(type)),
    // Anything the catalog adds that this build already renders still shows up
    // instead of silently disappearing from the palette.
    ...([...available].filter((type) => !known.has(type) && INSPECTOR_SET.has(type)) as WorkflowV2NodeType[]),
  ];
  return [
    { id: "basic", title: "基础节点", types: basic },
    { id: "more", title: "更多节点", types: more },
  ];
}

export function searchPalette(
  catalog: WorkflowV2Catalog,
  groups: PaletteGroup[],
  query: string,
): PaletteGroup[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return groups;
  return groups
    .map((group) => ({
      ...group,
      types: group.types.filter((type) => {
        const entry = catalog.byType.get(type);
        if (!entry) return false;
        return `${entry.user_label}${entry.user_description}`.toLowerCase().includes(needle);
      }),
    }))
    .filter((group) => group.types.length > 0);
}

/**
 * The 外部操作 step is one node type but two business entries, exactly as the
 * connection freeze requires: 获取外部数据 and 写入外部系统.
 */
export const EXTERNAL_ACTION_ENTRIES = [
  { effect: "read" as const, label: "获取外部数据", description: "从信息中心配置好的系统读取数据。" },
  { effect: "write" as const, label: "写入外部系统", description: "在信息中心配置好的系统里创建或修改数据。" },
];
