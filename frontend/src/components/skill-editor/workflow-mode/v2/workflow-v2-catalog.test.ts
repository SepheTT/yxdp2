/**
 * 前后端一致性门 (node contract freeze §4), frontend half.
 *
 * The fixture is the *backend's own* `build_safe_node_catalog()` output, dumped
 * verbatim. If the registry gains, loses or renames a node type — or changes an
 * `output_resolution` this build knows how to read — these assertions fail and
 * the renderer map has to be updated deliberately, instead of the editor
 * silently falling back to a generic form.
 *
 * Regenerate with:
 *   PYTHONPATH=backend python -c "import json;\
 *     from app.services.general_workflow_v2_registry import build_safe_node_catalog as c;\
 *     print(json.dumps(c(), ensure_ascii=False, indent=2, sort_keys=True))" \
 *     > frontend/src/components/skill-editor/workflow-mode/v2/__fixtures__/workflow-v2-catalog.json
 */
import assert from "node:assert/strict";

import type { WorkflowV2NodeCatalog } from "@/lib/api";
import rawCatalog from "./__fixtures__/workflow-v2-catalog.json";
import {
  buildCatalogIndex,
  canAddNode,
  canAddIterationBodyNode,
  createWorkflowV2Node,
  defaultConfigFor,
  nodeOutputFields,
  serializeWorkflowV2Definition,
  sourcePorts,
  WORKFLOW_V2_NODE_TYPES,
  type WorkflowV2NodeType,
} from "./workflow-v2-definition";
import {
  WORKFLOW_V2_INSPECTOR_TYPES,
  catalogRendererCoverage,
  nodeIsRenderable,
  paletteGroups,
  searchPalette,
} from "./workflow-v2-renderers";

const catalog = buildCatalogIndex(rawCatalog as unknown as WorkflowV2NodeCatalog);

// --- the catalog is the fact source ----------------------------------------
assert.equal(catalog.raw.format, "general_workflow_v2");
assert.equal(catalog.raw.catalog_schema_version, 1, "a catalog schema bump must be an explicit frontend change");
assert.equal(catalog.raw.nodes.length, 17, "the current catalog includes the two table host gates");

// --- renderer coverage is exact --------------------------------------------
const coverage = catalogRendererCoverage(catalog);
assert.deepEqual(coverage, { ok: true, missing: [], extra: [] });
assert.deepEqual(
  [...WORKFLOW_V2_INSPECTOR_TYPES].sort(),
  catalog.raw.nodes.map((node) => node.type).sort(),
);

// A catalog carrying an unknown type disables editing rather than degrading.
const withUnknown = buildCatalogIndex({
  ...catalog.raw,
  nodes: [...catalog.raw.nodes, { ...catalog.raw.nodes[0], type: "future_node" }],
} as WorkflowV2NodeCatalog);
const brokenCoverage = catalogRendererCoverage(withUnknown);
assert.equal(brokenCoverage.ok, false);
assert.deepEqual(brokenCoverage.missing, ["future_node"]);
assert.equal(nodeIsRenderable("future_node"), false);

// A catalog that drops a type this build still renders is also a mismatch.
const withMissing = buildCatalogIndex({
  ...catalog.raw,
  nodes: catalog.raw.nodes.filter((node) => node.type !== "merge"),
} as WorkflowV2NodeCatalog);
assert.deepEqual(catalogRendererCoverage(withMissing).extra, ["merge"]);

// --- palette covers everything, with labels from the catalog ----------------
const groups = paletteGroups(catalog);
const paletteTypes = groups.flatMap((group) => group.types).sort();
assert.deepEqual(paletteTypes, catalog.raw.nodes.filter(node => node.selectable !== false).map((node) => node.type).sort(), "palette shows authorable generic nodes; history schemas remain renderable");
assert.deepEqual(groups.map((group) => group.title), ["基础节点", "更多节点"]);
assert.ok(groups[0].types.includes("start_input"));
assert.ok(groups[0].types.includes("iteration"));
assert.equal(
  searchPalette(catalog, groups, "知识").flatMap((group) => group.types).includes("knowledge_retrieval"),
  false,
);
assert.deepEqual(searchPalette(catalog, groups, "不存在的节点"), []);

// --- every node's config + outputs are understood ---------------------------
for (const entry of catalog.raw.nodes) {
  const type = entry.type as WorkflowV2NodeType;
  assert.ok(WORKFLOW_V2_NODE_TYPES.includes(type), `${type} is a known type`);

  // The default config a dropped step gets must only use keys the registry
  // declares — an invented key is rejected fail-closed by the host.
  const allowed = new Set(Object.keys(entry.config_schema.fields ?? {}));
  for (const key of Object.keys(defaultConfigFor(type))) {
    assert.ok(allowed.has(key), `${type}: default config key "${key}" is not in the registry contract`);
  }

  const node = createWorkflowV2Node(type, catalog, { x: 0, y: 0 });
  assert.equal(node.node_version, entry.node_version);
  assert.equal(node.error_policy.mode, "stop");
  assert.ok(node.label.length > 0, `${type} gets the catalog's business label`);

  // Ports come from the catalog, except condition, which owns its own.
  const ports = sourcePorts(node, catalog).map((port) => port.port);
  if (type === "condition") {
    assert.deepEqual(ports, ["case:case_1", "else"], "condition ports come from its own cases plus else");
    assert.ok(!ports.includes("default"), "condition has no default port");
  } else {
    assert.deepEqual(ports, entry.output_ports);
  }

  // Every declared output_resolution must be one this build can read.
  const outputs = nodeOutputFields(node, catalog);
  if (entry.output_resolution === "static") {
    assert.deepEqual(outputs.map((field) => field.key), entry.output_schema.map((field) => field.key));
  } else {
    assert.ok(
      ["start_fields", "extract_mode", "llm_mode", "list_element", "merge_mode", "iteration_element"]
        .includes(entry.output_resolution),
      `${type}: unhandled output_resolution ${entry.output_resolution}`,
    );
    if (type !== "output") {
      assert.ok(outputs.length > 0, `${type}: dynamic outputs must resolve to something`);
    }
  }
}

// --- graph limits come from the catalog, not from a second copy --------------
assert.equal(catalog.limits.max_nodes, 20);
assert.equal(catalog.limits.max_edges, 40);
assert.equal(catalog.limits.max_iteration_body_nodes, 10);
assert.equal(catalog.limits.max_iteration_items, 50);
assert.equal(catalog.limits.max_iteration_concurrency, 4);

// --- external_action is the only write-capable type -------------------------
const writeTypes = catalog.raw.nodes.filter((node) => node.side_effect === "write").map((node) => node.type);
assert.deepEqual(writeTypes, ["external_action"]);
assert.equal(catalog.byType.get("external_action")?.side_effect_from_config, true);
assert.deepEqual(catalog.byType.get("external_action")?.retryable_error_codes, [], "a write is never auto-retried");

// --- the serializer never claims a frozen dependency manifest ---------------
const serialized = serializeWorkflowV2Definition({
  format: "general_workflow_v2",
  schema_version: 1,
  nodes: [],
  edges: [],
  frozen_dependencies: { knowledge_scopes: { a: { resolved_doc_ids: ["doc-1"] } } },
});
assert.equal(serialized.frozen_dependencies, null, "the canvas never submits a frozen manifest");

console.log(`workflow v2 catalog agreement tests passed (${catalog.raw.nodes.length} node types)`);

// The unified compatibility slice carries current availability; stale UI choices
// may be inspected but cannot be added as new declarations.
const unavailableCatalog = buildCatalogIndex({ ...catalog.raw, nodes: catalog.raw.nodes.map((node) =>
  node.type === "llm" ? { ...node, available: false, selectable: false } : node) });
assert.equal(canAddNode({ nodes: [], edges: [], format: "general_workflow_v2" } as never, unavailableCatalog, "llm").ok, false);

assert.equal(canAddIterationBodyNode({ nodes: [], edges: [], output_ref: null } as never, unavailableCatalog, "llm").ok, false);
