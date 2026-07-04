import {
  ApiRequestError,
  type SkillAssetExportCreatePayload,
  type SkillAssetExportDryRunFailure,
  type SkillAssetExportDryRunResult,
  type SkillAssetExportType,
  type SkillAssetImportedSkill,
  type SkillAssetImportCreatePayload,
  type SkillAssetImportRunResult,
  type SkillItem,
  type SkillVersion,
} from "@/lib/api";

export type SkillAssetSelectedItem = {
  skill_id: string;
  skill_name?: string | null;
  skill_code?: string | null;
  skill_version_id: string;
  version_label?: string | null;
  required?: boolean;
};

export type SkillAssetExportPayloadInput = {
  exportType: SkillAssetExportType;
  sourceEnv: string;
  targetEnv?: string | null;
  items: SkillAssetSelectedItem[];
};

export type InstalledSkillSummary = {
  total: number;
  createdCount: number;
  updatedCount: number;
};

const SKILL_ASSET_ERROR_MESSAGES: Record<string, string> = {
  asset_payload_hash_mismatch: "资产文件内容和清单记录不一致，请重新同步资产仓库后再导入。",
  asset_skill_hash_mismatch: "能力资产校验失败，请确认目标环境拿到的是同一个资产目录。",
  duplicate_skill_code_in_release: "发布包里同一个能力只能选择一个版本，请调整选择后重试。",
  external_interface_missing_for_exposed_skill: "该能力对外暴露，但没有可导出的外部接口配置，请先补齐接口配置。",
  import_package_hash_mismatch: "导入记录中的包哈希和当前清单不一致，请重新创建导入记录。",
  installed_import_result_missing: "导入记录缺少暂存结果，请重新创建导入。",
  invalid_import_status: "当前导入记录状态不允许执行该操作，请刷新后重试。",
  kb_source_file_missing: "知识库源文件缺失，资产包无法完整生成，请先修复知识库文件。",
  manifest_package_hash_mismatch: "manifest package_hash 校验不通过，请确认资产目录没有被错换。",
  manifest_path_not_found: "找不到 manifest.json，请确认资产仓库已同步到当前环境。",
  manifest_path_outside_asset_repo: "manifest 路径不在资产仓库根目录内，请使用相对路径或正确的资产仓库配置。",
  manifest_path_required: "请先填写 manifest.json 在资产仓库中的路径。",
  manifest_path_symlink_not_allowed: "manifest 路径不能经过符号链接，请改用资产仓库内的真实路径。",
  method_package_invalid: "能力方法包格式无效，请检查导出的资产内容。",
  package_checksum_invalid: "资产包 checksum 校验失败，请重新同步资产仓库。",
  skill_archived_must_restore_first: "目标环境已有同 code 的归档能力，请先恢复或处理归档记录。",
  skill_asset_file_too_large: "资产包中存在超过限制的单个文件，请缩小知识库文件后重试。",
  skill_asset_total_size_exceeded: "资产包总大小超过限制，请减少知识库或数据表后重试。",
  skill_drift_repair_required: "目标环境已有能力存在 drift，需要先完成修复再导入。",
  skill_version_not_published: "只能导出已发布版本，请重新选择能力版本。",
  verified_activation_launch_contract_missing: "导入版本缺少启动契约，不能激活为线上版本。",
  verified_activation_publish_restricted: "导入版本当前不允许激活发布，请检查目标环境发布限制。",
  distribution_requires_activated_import: "请先激活导入版本，再执行系统分发。",
  unsupported_distribution_scope: "当前只支持分发为系统能力。",
};

const EXPORT_STATUS_LABELS: Record<string, string> = {
  draft: "待生成",
  exported: "已生成",
  failed: "失败",
};

const IMPORT_STATUS_LABELS: Record<string, string> = {
  pending: "待导入",
  installed: "已导入，未激活",
  activated: "已激活",
  failed: "失败",
};

function compactText(value: unknown): string {
  if (typeof value === "string") {
    return value.trim();
  }
  if (value == null) {
    return "";
  }
  return String(value).trim();
}

function objectRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null ? value as Record<string, unknown> : null;
}

export function skillAssetErrorCode(raw: string): string {
  return raw.split(":")[0]?.trim() || raw.trim();
}

export function extractSkillAssetErrorText(error: unknown): string {
  if (error instanceof ApiRequestError) {
    return compactText(error.detail) || compactText(error.error_code) || compactText(error.message);
  }
  if (error instanceof Error) {
    return compactText(error.message);
  }
  const record = objectRecord(error);
  if (record) {
    const detail = record.detail;
    if (typeof detail === "string") {
      return detail.trim();
    }
    const detailRecord = objectRecord(detail);
    if (detailRecord) {
      return compactText(detailRecord.code) || compactText(detailRecord.message);
    }
    return compactText(record.error) || compactText(record.error_code) || compactText(record.message);
  }
  return compactText(error);
}

export function skillAssetErrorMessage(error: unknown): string {
  if (error instanceof ApiRequestError && error.status === 403) {
    return "当前账号无权管理能力资产。";
  }
  const raw = extractSkillAssetErrorText(error);
  if (!raw) {
    return "操作失败，请检查资产包和环境配置。";
  }
  const code = skillAssetErrorCode(raw);
  const message = SKILL_ASSET_ERROR_MESSAGES[code];
  if (message) {
    return message;
  }
  return `操作失败，请检查资产包和环境配置。原始错误：${raw}`;
}

export function formatSkillAssetWarning(warning: unknown): string {
  const text = compactText(warning);
  if (!text) {
    return "";
  }
  const indexingMatch = text.match(/^imported KB documents pending indexing:\s*(\d+)/i);
  if (indexingMatch) {
    return `已导入 ${indexingMatch[1]} 个知识库文档，后台仍在索引中，索引完成后检索才会完整可用。`;
  }
  const enqueueFailedMatch = text.match(/^imported KB enqueue failed:\s*(.+)$/i);
  if (enqueueFailedMatch) {
    return `导入的知识库文档入队索引失败：${enqueueFailedMatch[1]}`;
  }
  return text;
}

export function exportStatusLabel(status: string | null | undefined): string {
  const value = compactText(status);
  return EXPORT_STATUS_LABELS[value] ?? (value || "-");
}

export function importStatusLabel(status: string | null | undefined): string {
  const value = compactText(status);
  return IMPORT_STATUS_LABELS[value] ?? (value || "-");
}

export function buildSkillAssetSkillListFilters(): { active_published: true } {
  return { active_published: true };
}

export function isSelectableSkillForAssetExport(skill: SkillItem): boolean {
  return (
    skill.status === "published"
    && !compactText(skill.archived_at)
    && !compactText(skill.replaced_by_skill_id)
  );
}

export function publishedVersionsForAssetExport(versions: SkillVersion[]): SkillVersion[] {
  return versions.filter((item) => item.is_published);
}

export function buildSkillAssetExportPayload(input: SkillAssetExportPayloadInput): SkillAssetExportCreatePayload {
  const targetEnv = compactText(input.targetEnv);
  return {
    export_type: input.exportType,
    source_env: compactText(input.sourceEnv),
    target_env: input.exportType === "release" ? targetEnv || null : targetEnv || undefined,
    items: input.items.map((item) => ({
      skill_id: item.skill_id,
      skill_version_id: item.skill_version_id,
      required: item.required ?? true,
    })),
  };
}

export function buildSkillAssetImportPayload(input: SkillAssetImportCreatePayload): SkillAssetImportCreatePayload {
  const payload: SkillAssetImportCreatePayload = {
    manifest_path: compactText(input.manifest_path),
  };
  const sourceRepo = compactText(input.source_git_repo);
  const sourceCommit = compactText(input.source_git_commit_sha);
  if (sourceRepo) {
    payload.source_git_repo = sourceRepo;
  }
  if (sourceCommit) {
    payload.source_git_commit_sha = sourceCommit;
  }
  return payload;
}

export function isExportDryRunFailure(result: SkillAssetExportDryRunResult): result is SkillAssetExportDryRunFailure {
  return result.ok === false;
}

export function summarizeInstalledSkills(result: SkillAssetImportRunResult | null | undefined): InstalledSkillSummary {
  const skills = Array.isArray(result?.skills) ? result.skills : [];
  const createdCount = skills.filter((skill) => skill.created_skill).length;
  return {
    total: skills.length,
    createdCount,
    updatedCount: skills.length - createdCount,
  };
}

export function installedSkillModeLabel(skill: SkillAssetImportedSkill): string {
  return skill.created_skill ? "新建" : "更新现有";
}

export function activationReplacementNotice(skills: SkillAssetImportedSkill[] | null | undefined): string {
  const updatedCount = (skills ?? []).filter((skill) => !skill.created_skill).length;
  if (updatedCount > 0) {
    return `激活会替换目标环境中 ${updatedCount} 个同名 Skill 当前已发布版本。`;
  }
  return "激活会把导入版本设为目标环境的已发布版本。";
}
