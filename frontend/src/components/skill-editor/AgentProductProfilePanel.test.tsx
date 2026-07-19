import assert from "node:assert/strict"
import { profileForSave } from "./AgentProductProfilePanel"

const emptyDraft = profileForSave({
  schema_version: "agent_product_profile_v1",
  agent_enabled: false,
  display_name: "",
  short_description: "",
  use_cases: [],
  tags: [],
}, false)
assert.deepEqual(emptyDraft, {
  schema_version: "agent_product_profile_v1",
  agent_enabled: false,
})

const authored = profileForSave({
  schema_version: "agent_product_profile_v1",
  agent_enabled: false,
  display_name: "作者原文",
  short_description: "作者填写的完整业务说明文字。",
  use_cases: ["场景一"],
  product_category: "other",
  tags: ["标签"],
}, false)
assert.equal(authored.display_name, "作者原文")
assert.deepEqual(authored.use_cases, ["场景一"])
assert.equal(authored.agent_enabled, false)

const enabling = profileForSave(authored, true)
assert.equal(enabling.agent_enabled, true)
assert.equal(enabling.short_description, "作者填写的完整业务说明文字。")

console.log("AgentProductProfilePanel contract tests passed")
