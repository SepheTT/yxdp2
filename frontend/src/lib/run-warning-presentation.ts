import { WARNING_LABELS as DOCUMENT_WARNING_LABELS } from "@/lib/document-availability";

export const PLATFORM_CITATION_RULE_CHANGE = "平台底线规则变化：缺少本次已核对依据的判断改为需人工。";
const DOCUMENT_REPORT_FAILURE_NOTICE = "文档报告没能整理完成，请查看保留的内容或重新运行。";
const WARNING_LABELS: Record<string, string> = {
  ...DOCUMENT_WARNING_LABELS,
  consistency_review_incomplete: "这份结果还有引用需要对照原文核对。",
  tool_runtime_file_operations_unavailable: "本次运行无法使用文件操作工具。",
  patient_record_items_repaired_or_omitted: "部分病历报告条目已修正或省略，请结合原文核对。",
  patient_record_note_omitted: "部分病历说明格式不完整，已省略，请人工核对。",
  patient_record_note_fact_unverified: "病历说明引用的部分事实未核实到原文。",
  patient_record_unreferenced_mentions: "部分病历内容没能对上原文，已查出的问题仍保留。",
  bound_file_skipped: "有一份附件未能读取，请检查后重新上传。",
  runtime_file_skipped: "有一份附件未能读取，请检查后重新上传。",
  invalid_output_artifact_skipped: "有一份生成文件未能交付，请检查结果或重新运行。",
  patient_record_model_text_unverified: "模型分析中的部分内容未核实到原文，请药师核对。",
  patient_record_items_omitted_needs_manual: "部分报告条目未通过核实，已省略，需要人工核对。",
  wrapped_output_unwrapped: "",
  source_ref_unwrapped: "",
  tool_runtime_network_tools_disabled: "本次未开放联网查询。",
  tool_runtime_sqlite_tools_disabled: "本次运行未开放本地数据库工具。",
  tool_runtime_validation_tools_disabled: "本次运行未开放校验工具。",
  tool_runtime_task_tools_disabled: "本次运行未开放任务工具。",
  tool_runtime_orchestration_tools_disabled: "本次运行未开放能力调度工具。",
  tool_runtime_search_skill_kb_document_context_unmapped: "本次无法从当前文档中检索原文。",
  tool_runtime_search_skill_kb_no_readable_docs: "本次没有可读取的参考资料，未进行参考资料检索。",
  tool_runtime_web_search_no_host_conn: "联网搜索连接不可用。",
  tool_runtime_web_search_config_error: "联网搜索配置异常。",
  tool_call_protocol_recovered: "",
  tool_runtime_tool_call_batch_truncated: "本次有些内容没有处理完，请核对未完成范围。",
  tool_runtime_document_report_assemble_failed: DOCUMENT_REPORT_FAILURE_NOTICE,
  document_report_autofill_failed: DOCUMENT_REPORT_FAILURE_NOTICE,
  tool_runtime_evidence_contract_failed: "结果未通过证据校验。",
  tool_runtime_required_coverage_failed: "结果未覆盖全部必需内容。",
  capability_discovery_guard_exhausted: "未能在本次运行内完成能力查找。",
  child_skill_failure_observed: "调用的子能力执行失败，请检查执行明细。",
  terminal_result_failed: "本次结果未通过完成校验。",
  item_split_failed: "条目识别没完成，已按原行继续检查。",
  item_split_empty: "没有识别出可核对的条目，已按原行继续检查。",
  completion_contract_failed: "本次结果未满足完成要求。",
};

export function runWarningPresentation(warning: unknown): { message: string; technical: string } {
  const record = warning && typeof warning === "object" ? warning as Record<string, unknown> : null;
  const raw = typeof warning === "string" ? warning : JSON.stringify(warning) ?? "";
  const code = typeof record?.code === "string" ? record.code : typeof warning === "string" ? warning : "";
  const message = typeof record?.message === "string" ? record.message : typeof warning === "string" ? warning : "";
  const label = message === PLATFORM_CITATION_RULE_CHANGE || message.trim().replace(/。$/, '') === '本次还有内容需要核对'
    ? "" : WARNING_LABELS[code] ?? WARNING_LABELS[code.split(":", 1)[0]];
  return {
    message: label ?? (/[\u3400-\u9fff]/.test(message) ? message : ""),
    technical: raw,
  };
}
