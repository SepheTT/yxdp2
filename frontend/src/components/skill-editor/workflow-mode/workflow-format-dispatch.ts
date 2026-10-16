export function storedFormatForRequestedVersion(
  versions: Array<{ skill_version_id: string; compiled_dsl?: { format?: unknown } | null }>,
  requestedVersionId: string | null | undefined,
): string {
  const requested = requestedVersionId
    ? versions.find((item) => item.skill_version_id === requestedVersionId)
    : null;
  if (requestedVersionId && !requested) return "__unreadable__";
  return String((requested ?? versions[0])?.compiled_dsl?.format ?? "__unreadable__");
}


export const WORKFLOW_V2_DISABLED_MESSAGE =
  "新版流程当前未开放，暂时不能编辑、测试、发布或运行。历史记录仍可查看；需要开放请联系信息中心。";
