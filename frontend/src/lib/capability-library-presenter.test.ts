import assert from "node:assert/strict";

import type { CapabilityLibraryItem } from "./api";
import {
  capabilityCurrentHref,
  capabilityInputSummary,
  capabilityOutputSummary,
  capabilityRelationLabels,
  capabilityUnavailableLabel,
  parseCapabilityPage,
  parseCapabilityPresentation,
  parseCapabilityRelation,
} from "./capability-library-presenter";

const item: CapabilityLibraryItem = {
  skill_id: "skill-1",
  ability_kind: "skill",
  presentation: "agent",
  updated_at: "2026-07-20",
  display: { name: "处方点评", description: null, category: "medication_review", tags: [] },
  relations: { created_by_me: true, installed: true, system: false, shared: true },
  install: { install_id: "install-1", installed_at: "2026-07-20" },
  availability: {
    can_browse: true,
    can_launch: true,
    reason: null,
    can_auto_select: false,
    auto_select_reason: "not_enabled",
  },
  lifecycle: {
    status: "published",
    has_published_version: true,
    has_unpublished_changes: false,
    editable_version_id: null,
    runnable_version_id: "version-1",
    can_edit: true,
    can_share: true,
    can_archive: true,
    can_delete: true,
    can_uninstall: true,
  },
  authoring: { editor_kind: "none", editor_url: null, blocked_reason: "no_editable_draft" },
  launch_contract: {
    mode: "job",
    entry_label: "运行",
    result_surface: "table_batch_report",
    supports_inline_edit: false,
    export_formats: [],
    history_mode: "runs",
    requires_upload: true,
    accepts_file_types: ["xlsx"],
  },
  execution_route: "child_run",
  output_object_types: ["table_batch_report"],
  agent_detail_available: true,
};

assert.equal(parseCapabilityPresentation("agent"), "agent");
assert.equal(parseCapabilityPresentation("unknown"), "all");
assert.equal(parseCapabilityRelation("shared"), "shared");
assert.equal(parseCapabilityRelation("department"), "all");
assert.equal(parseCapabilityPage("3"), 3);
assert.equal(parseCapabilityPage("0"), 1);
assert.deepEqual(capabilityRelationLabels(item), ["我创建的", "已安装", "已共享"]);
assert.equal(capabilityInputSummary(item), "上传 XLSX 文件");
assert.equal(capabilityOutputSummary(item), "批量点评报告");
assert.equal(capabilityUnavailableLabel("viewer_browse_only"), "只读，可浏览");
assert.equal(capabilityCurrentHref("/my-skills", "presentation=agent&page=2"), "/my-skills?presentation=agent&page=2");

console.log("capability library presenter tests passed");
