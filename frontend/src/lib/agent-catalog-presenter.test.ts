import assert from "node:assert/strict";

import {
  agentCategoryLabel,
  agentDistributionLabel,
  agentInputSummary,
  agentOutputSummary,
  agentUseModeLabel,
  hasActiveAgentCatalogFilters,
  isAgentCatalogDisabledError,
} from "./agent-catalog-presenter";
import type { AgentCatalogItem } from "./api";

const ppi = {
  agent_key: "ppi",
  profile: {
    schema_version: "agent_product_profile_v1",
    agent_enabled: true,
    display_name: "PPI 表格批量点评",
  },
  distribution_scope: "system",
  relations: { created_by_me: false, installed: false, system: true, shared: false },
  availability: { can_browse: true, can_launch: true, mode: "launch" },
  launch_contract: {
    contract_schema_version: "v2",
    mode: "job",
    entry_label: "开始表格规则筛查",
    result_surface: "table_batch_report",
    supports_inline_edit: false,
    export_formats: ["markdown", "pdf"],
    history_mode: "runs",
    runner_scope: "case",
    accepts_file_types: ["xlsx", "xls", "csv"],
    requires_upload: true,
  },
  output_object_types: ["table_batch_report"],
} satisfies AgentCatalogItem;

assert.equal(agentCategoryLabel("medication_review"), "用药点评");
assert.equal(agentDistributionLabel(ppi.distribution_scope), "全院可用");
assert.equal(agentInputSummary(ppi.launch_contract), "上传 XLSX / XLS / CSV 文件");
assert.equal(agentOutputSummary(ppi), "批量点评报告");
assert.equal(agentUseModeLabel(ppi.launch_contract), "表格批量");
assert.equal(isAgentCatalogDisabledError({ status: 404, detail: "agent_catalog_disabled" }), true);
assert.equal(isAgentCatalogDisabledError({ status: 404, detail: "agent_not_available" }), false);
assert.equal(hasActiveAgentCatalogFilters({ query: "", category: "all", filter: "all" }), false);
assert.equal(hasActiveAgentCatalogFilters({ query: "PPI", category: "all", filter: "all" }), true);
assert.equal(hasActiveAgentCatalogFilters({ query: "", category: "medication_review", filter: "all" }), true);

console.log("agent catalog presenter tests passed");
