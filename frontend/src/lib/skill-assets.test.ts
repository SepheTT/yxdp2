import assert from "node:assert/strict";
import { ApiRequestError, type SkillItem, type SkillVersion } from "@/lib/api";
import {
  activationReplacementNotice,
  buildSkillAssetExportPayload,
  buildSkillAssetImportPayload,
  buildSkillAssetSkillListFilters,
  exportStatusLabel,
  formatSkillAssetWarning,
  importStatusLabel,
  installedSkillModeLabel,
  isExportDryRunFailure,
  isSelectableSkillForAssetExport,
  publishedVersionsForAssetExport,
  skillAssetErrorCode,
  skillAssetErrorMessage,
  summarizeInstalledSkills,
} from "@/lib/skill-assets";

function skill(overrides: Partial<SkillItem>): SkillItem {
  return {
    skill_id: "skill-1",
    skill_name: "病历质控0603",
    skill_code: "chart_qc_0603",
    skill_category: "chart_qc",
    applicable_review_type: "chart_qc_case_review",
    status: "published",
    created_at: "2026-06-03T00:00:00Z",
    updated_at: "2026-06-03T00:00:00Z",
    ...overrides,
  };
}

function version(overrides: Partial<SkillVersion>): SkillVersion {
  return {
    skill_version_id: "version-1",
    skill_id: "skill-1",
    version_label: "v1",
    input_schema: {},
    output_schema: {},
    rule_templates: [],
    risk_mapping_rules: [],
    compiled_dsl: {},
    validation_messages: [],
    is_published: false,
    created_at: "2026-06-03T00:00:00Z",
    ...overrides,
  };
}

const filters = buildSkillAssetSkillListFilters();
assert.deepEqual(filters, { active_published: true });
assert.equal(Object.prototype.hasOwnProperty.call(filters, "status"), false);

assert.equal(isSelectableSkillForAssetExport(skill({})), true);
assert.equal(isSelectableSkillForAssetExport(skill({ archived_at: "2026-06-04T00:00:00Z" })), false);
assert.equal(isSelectableSkillForAssetExport(skill({ replaced_by_skill_id: "new-skill" })), false);
assert.equal(isSelectableSkillForAssetExport(skill({ status: "draft" })), false);

assert.deepEqual(
  publishedVersionsForAssetExport([
    version({ skill_version_id: "draft", is_published: false }),
    version({ skill_version_id: "published", is_published: true }),
  ]).map((item) => item.skill_version_id),
  ["published"],
);

assert.equal(skillAssetErrorCode("skill_version_not_published:skill-1:version-1"), "skill_version_not_published");
assert.equal(
  skillAssetErrorMessage("asset_skill_hash_mismatch:methods/chart_qc_0603"),
  "Skill 资产校验失败，请确认目标环境拿到的是同一个资产目录。",
);
assert.equal(
  skillAssetErrorMessage(new ApiRequestError(403, "Forbidden", undefined, "Forbidden")),
  "当前账号无权管理 Skill 资产。",
);
assert.equal(
  skillAssetErrorMessage({ detail: "unknown_code:payload" }),
  "操作失败，请检查资产包和环境配置。原始错误：unknown_code:payload",
);

assert.equal(
  formatSkillAssetWarning("imported KB documents pending indexing: 3"),
  "已导入 3 个知识库文档，后台仍在索引中，索引完成后检索才会完整可用。",
);
assert.equal(formatSkillAssetWarning("该 Skill 尚未绑定任何知识库文档。"), "该 Skill 尚未绑定任何知识库文档。");

assert.deepEqual(
  buildSkillAssetExportPayload({
    exportType: "release",
    sourceEnv: " prod ",
    targetEnv: " staging ",
    items: [
      {
        skill_id: "skill-1",
        skill_version_id: "version-1",
      },
    ],
  }),
  {
    export_type: "release",
    source_env: "prod",
    target_env: "staging",
    items: [{ skill_id: "skill-1", skill_version_id: "version-1", required: true }],
  },
);

assert.deepEqual(
  buildSkillAssetImportPayload({
    manifest_path: " releases/export-1/manifest.json ",
    source_git_repo: " ",
    source_git_commit_sha: " abc123 ",
  }),
  {
    manifest_path: "releases/export-1/manifest.json",
    source_git_commit_sha: "abc123",
  },
);

assert.equal(isExportDryRunFailure({ ok: false, export_id: "export-1", error: "kb_source_file_missing:doc-1" }), true);
assert.equal(exportStatusLabel("draft"), "待生成");
assert.equal(exportStatusLabel("exported"), "已生成");
assert.equal(importStatusLabel("installed"), "已安装，未激活");

const installedResult = {
  ok: true as const,
  import_id: "import-1",
  activated: false,
  skills: [
    {
      skill_id: "skill-1",
      skill_version_id: "version-1",
      skill_code: "chart_qc_0603",
      created_skill: true,
    },
    {
      skill_id: "skill-2",
      skill_version_id: "version-2",
      skill_code: "ppi",
      created_skill: false,
    },
  ],
};

assert.deepEqual(summarizeInstalledSkills(installedResult), { total: 2, createdCount: 1, updatedCount: 1 });
assert.equal(installedSkillModeLabel(installedResult.skills[0]), "新建");
assert.equal(installedSkillModeLabel(installedResult.skills[1]), "更新现有");
assert.equal(activationReplacementNotice(installedResult.skills), "激活会替换目标环境中 1 个同名 Skill 当前已发布版本。");

console.log("skill-assets helpers passed");
