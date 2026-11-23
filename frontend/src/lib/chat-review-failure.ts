/** Only Host/runtime-owned review failure codes; never inspect answer text. */
export function chatReviewFailureMessage(code: unknown, inputCapacityChars?: unknown): string | undefined {
  if (typeof code !== "string") return undefined;
  if (code === "agent_runtime_run_lost") return "这次运行已中断，请重新发送。";
  if (["agent_chat_input_too_large", "agent_composable_parent_single_model_input_exhausted", "agent_controlled_publication_single_model_input_exhausted", "agent_runtime_request_too_large"].includes(code)) {
    const limit = typeof inputCapacityChars === "number" && Number.isSafeInteger(inputCapacityChars) && inputCapacityChars > 0
      ? `当前完整请求的大致上限为 ${inputCapacityChars.toLocaleString("zh-CN")} 字符，包含历史、系统提示和工具定义，实际可发送正文更少。`
      : "单条可发送长度取决于当前模型、对话历史和工具所占空间。";
    return `本次内容超过单次输入容量，尚未生成回答。${limit}请拆分后分次发送，或上传为文件（资料库或聊天附件）后选择该文件。`;
  }
  if (["retrieval_deadline_exceeded", "agent_tool_deadline_expired", "agent_tool_deadline_expired_after_dispatch"].includes(code)) {
    return "查资料超时，本次读取未完成，请稍后重试。这不表示资料中没有相关依据。";
  }
  if (["agent_source_read_consumption_unknown", "agent_finalizer_host_state_invalid"].includes(code)) {
    return "资料读取未完成，本轮未能正常收尾，请重试。";
  }
  if (code === "completion_default_tasks_open") return "本轮任务未能正常收尾，请重试。";
  if (["limited_explanation_review_decisions_invalid", "agent_controlled_revision_no_progress",
    "agent_controlled_candidate_ref_no_progress", "agent_controlled_protocol_retry_budget_exhausted",
    "agent_controlled_read_ref_not_issued"].includes(code)) {
    return "原文选择结果未通过校验，本轮未生成摘录。";
  }
  if (["publication_commit_validation_failed", "commit_source_revalidation_failed",
    "kb_current_run_evidence_required", "kb_evidence_binding_failed"].includes(code)) {
    return "本轮未能核验答案所依据的原文，请重新查阅资料。";
  }
  if (code === "agent_controlled_reading_no_progress_after_delivery") {
    return "已读取资料，本次未能完成答案核验。请重新发送原问题。";
  }
  if (code === "agent_controlled_reading_no_progress") {
    return "本次未能完成原文核验，请重新发送原问题。";
  }
  if (code === "agent_controlled_repeated_query_no_progress") {
    return "本次未能从查找结果取得可核验的原文，请重新发送问题。";
  }
  if (["agent_controlled_terminal_input_budget_exhausted", "agent_controlled_completion_chain_budget_exhausted",
    "agent_controlled_parent_completion_reserve_exhausted"].includes(code)) {
    return "本轮未能在可用额度内完成资料核验，请缩小问题范围后重试。";
  }
  if (code === "agent_composable_answer_execution_failed") {
    return "资料处理执行失败，未取得可发布答案。请重试。";
  }
  if (code === "agent_review_output_truncated") {
    return "本次核验输出被截断，尚未发布答案；这不表示资料中没有相关依据。";
  }
  if (code === "agent_review_incomplete:json_format_invalid") {
    return "本次核验返回的格式有误，尚未发布答案。请重新发送。若输入框提供「标准」核验，也可切换后再发送。";
  }
  if (code === "agent_review_incomplete" || code.startsWith("agent_review_incomplete:")) {
    return "本次核验未完成，尚未发布答案；这不表示资料中没有相关依据。";
  }
  return undefined;
}
