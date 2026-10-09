/** Only Host/runtime-owned review failure codes; never inspect answer text. */
export function chatReviewFailureMessage(code: unknown): string | undefined {
  if (typeof code !== "string") return undefined;
  if (["retrieval_deadline_exceeded", "agent_tool_deadline_expired", "agent_tool_deadline_expired_after_dispatch"].includes(code)) {
    return "查资料超时，本次读取未完成，请稍后重试。这不表示资料中没有相关依据。";
  }
  if (["agent_source_read_consumption_unknown", "agent_finalizer_host_state_invalid"].includes(code)) {
    return "资料读取未完成，本轮未能正常收尾，请重试。";
  }
  if (code === "completion_default_tasks_open") return "本轮任务未能正常收尾，请重试。";
  if (code === "agent_review_output_truncated") {
    return "本次核验输出被截断，尚未发布答案；这不表示资料中没有相关依据。";
  }
  if (code === "agent_review_incomplete" || code.startsWith("agent_review_incomplete:")) {
    return "本次核验未完成，尚未发布答案；这不表示资料中没有相关依据。";
  }
  return undefined;
}
