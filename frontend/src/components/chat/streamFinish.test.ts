import assert from "node:assert/strict";
import { streamErrorBanner } from "./streamFinish";

// A failure the server already explained ("⚠️ 技能执行失败: …") needs no extra "retry" banner.
assert.equal(streamErrorBanner({ content: "⚠️ 技能执行失败: 这个能力每次只核对输入文字中的一个对象，不读取附件「a.xlsx」。" }), null);
// A reply that broke off, or never arrived, still gets the generic banner.
assert.equal(streamErrorBanner({ content: "部分回答……" }), "生成回复时出错，请重试");
assert.equal(streamErrorBanner({ content: "" }), "生成回复时出错，请重试");
assert.equal(streamErrorBanner(undefined), "生成回复时出错，请重试");
const terminal = { toolName: "default_agent", state: "result", result: {
  contract_version: "pi_default_agent_terminal/v1", status: "failed",
  error_code: "agent_controlled_reading_no_progress_after_delivery",
}};
assert.equal(streamErrorBanner({ toolInvocations: [], parts: [{ type: "tool-invocation", toolInvocation: terminal }] }), null);
assert.equal(streamErrorBanner({ toolInvocations: [{ ...terminal, toolName: "document_source_quote" }] }), "生成回复时出错，请重试");
console.log("streamFinish tests passed");
