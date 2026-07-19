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

export function agentExposureSimulationLabel(subject: AgentExposureSubject): string | null {
  if (!subject.simulated) return null
  return `正在模拟 ${subject.user_id} 的读取与运行关系；此结果不能用作启动授权。`
}
