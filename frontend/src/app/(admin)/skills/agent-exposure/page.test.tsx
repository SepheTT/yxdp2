import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import {
  agentExposureSimulationLabel,
  buildAgentExposureQuery,
  isAgentExposureAdmin,
} from "./policy"

const pageSource = readFileSync(new URL("./page.tsx", import.meta.url), "utf8")

assert.equal(pageSource.match(/<h1\b/g)?.length ?? 0, 1)
assert.match(pageSource, /<h1 className="text-page-title">智能体曝光诊断<\/h1>/)
assert.match(pageSource, /withStudioReturnTo\(getSkillStudioProductProfileHref\(item\.skill_id\), "\/skills\/agent-exposure"\)/)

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
}), "正在模拟 member-1 的读取与运行关系；此结果不能用作启动授权。")
assert.equal(agentExposureSimulationLabel({
  user_id: "admin-1",
  role: "admin",
  simulated: false,
  simulation_authorizes_launch: false,
}), null)

console.log("Agent exposure Admin page policy tests passed")
