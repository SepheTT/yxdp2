import type { AgentExposureSubject } from "@/lib/api"

const ALL = "__all__"
const ACTOR = "__actor__"

export function isAgentExposureAdmin(role: string | null | undefined): boolean {
  return role === "admin"
}

export function buildAgentExposureQuery(input: {
  subject: string
  page: number
  pageSize: number
  keyword: string
  reason: string
  eligibility: string
}) {
  return {
    subject_user_id: input.subject === ACTOR ? undefined : input.subject,
    page: input.page,
    page_size: input.pageSize,
    keyword: input.keyword.trim() || undefined,
    reason: input.reason.trim() || undefined,
    eligible: input.eligibility === ALL ? undefined : input.eligibility === "eligible",
  }
}

export function agentExposureSimulationLabel(subject: AgentExposureSubject, name?: string): string | null {
  if (!subject.simulated) return null
  return "正在模拟 " + (name || "所选账号") + " 的使用范围。实际操作权限以当前登录人为准。"
}

export const EXPOSURE_REASONS = {
  skill_not_found: ["找不到此能力", "请核对原来配置的能力。"],
  hidden_platform_substrate: ["此能力仅供平台内部使用", "该能力无需启用对话展示。"],
  skill_archived: ["已下线", "如果仍需使用，请到能力管理恢复。"],
  skill_drift_repair_required: ["能力配置需要修复", "请联系平台维护人员核对这项能力的配置。"],
  skill_not_published: ["能力尚未发布", "请在现有创作工作区完成试跑与发布。"],
  invalid_visibility_scope: ["能力的可见范围需要核对", "请让有权限的人员检查能力的分享范围。"],
  agent_profile_missing: ["未填写展示信息", "当前界面还不能填写展示资料，请联系平台维护人员。"],
  agent_profile_invalid: ["展示信息需要修正", "请联系平台维护人员核对展示资料。"],
  agent_disabled: ["尚未启用对话展示", "启用需要审批，请联系有权审批的人员。"],
  permission_denied: ["当前账号没有使用权限", "请让有权限的人员核对能力授权。"],
  multiple_published_versions: ["有多个发布中的版本", "请在版本管理核对当前发布的版本。"],
  stale_version_pin: ["原来指定的版本不可用", "请在版本管理核对已发布版本。"],
  no_published_version: ["没有已发布版本", "请在现有创作工作区完成试跑与发布。"],
  install_required: ["当前账号尚未安装", "如已公开到能力广场，可从那里安装。"],
  bundle_not_ready: ["能力包还没准备好", "请到能力管理核对导入结果，或联系维护人员。"],
  runtime_not_ready: ["运行环境未就绪", "请检查能力运行环境。"],
  launch_contract_unavailable: ["运行需要的输入尚未设置", "请在现有创作工作区核对输入要求。"],
  output_contract_unavailable: ["没有设置输出要求", "请在现有创作工作区核对输出要求。"],
} as const

export function exposureReason(code: string) {
  return Object.prototype.hasOwnProperty.call(EXPOSURE_REASONS, code)
    ? EXPOSURE_REASONS[code as keyof typeof EXPOSURE_REASONS]
    : ["原因待核对", "请联系平台维护人员检查这项能力。"]
}
