import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import {
  agentExposureSimulationLabel,
  buildAgentExposureQuery,
  exposureReason,
  EXPOSURE_REASONS,
  isAgentExposureAdmin,
} from "./policy"

const pageSource = readFileSync(new URL("./page.tsx", import.meta.url), "utf8")

assert.match(pageSource, /<PageHeader title="对话展示检查"/)
assert.match(pageSource, /getCapabilityEditor\(item\.skill_id, version\)/)
assert.equal(Object.keys(EXPOSURE_REASONS).length, 18)
assert.deepEqual(exposureReason("agent_profile_missing"), ["未填写展示信息", "当前界面还不能填写展示资料，请联系平台维护人员。"])
assert.equal(exposureReason("future_reason")[0], "原因待核对")

assert.equal(isAgentExposureAdmin("admin"), true)
assert.equal(isAgentExposureAdmin("member"), false)
assert.equal(isAgentExposureAdmin("viewer"), false)

assert.deepEqual(buildAgentExposureQuery({
  subject: "member-1",
  page: 3,
  pageSize: 50,
  keyword: "  处方  ",
  reason: " agent_profile_missing ",
  eligibility: "excluded",
}), {
  subject_user_id: "member-1",
  page: 3,
  page_size: 50,
  keyword: "处方",
  reason: "agent_profile_missing",
  eligible: false,
})

assert.equal(agentExposureSimulationLabel({
  user_id: "member-1",
  role: "member",
  simulated: true,
  simulation_authorizes_launch: false,
}), "正在模拟 所选账号 的使用范围。实际操作权限以当前登录人为准。")
assert.equal(agentExposureSimulationLabel({
  user_id: "admin-1",
  role: "admin",
  simulated: false,
  simulation_authorizes_launch: false,
}), null)

console.log("Agent exposure Admin page policy tests passed")
