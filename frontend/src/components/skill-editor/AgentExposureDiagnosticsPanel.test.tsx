import assert from "node:assert/strict"
import { diagnosticReasonRows } from "./AgentExposureDiagnosticsPanel"
import type { AgentExposureDiagnostic } from "@/lib/api"

const item: AgentExposureDiagnostic = {
  skill_id: "skill-1",
  eligible: false,
  reason_codes: ["agent_profile_missing", "install_required"],
  primary_reason: "agent_profile_missing",
  remediation: ["填写产品展示。", "完成现有安装。"],
  resolved_version_id: "version-pinned-1",
  raw_resolver_reason: "install_required",
  subject: {
    user_id: "member-1",
    role: "member",
    simulated: true,
    simulation_authorizes_launch: false,
  },
}

assert.deepEqual(diagnosticReasonRows(item), [
  { code: "agent_profile_missing", remediation: "填写产品展示。" },
  { code: "install_required", remediation: "完成现有安装。" },
])
assert.equal(item.resolved_version_id, "version-pinned-1")
assert.equal(item.raw_resolver_reason, "install_required")
assert.equal(item.subject.simulation_authorizes_launch, false)

console.log("AgentExposureDiagnosticsPanel contract tests passed")
