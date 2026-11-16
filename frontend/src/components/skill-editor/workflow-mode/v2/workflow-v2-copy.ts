/**
 * The one place a `general_workflow_v2` backend reason code becomes user copy.
 *
 * Two rules:
 *
 * 1. A raw code never reaches a normal user. An unmapped code falls back to a
 *    generic sentence plus, where relevant, an expandable technical detail the
 *    caller renders separately.
 * 2. Every message says what happened *and* what to do, in business language.
 *    "workflow_knowledge_not_indexed" is not an answer; "所选知识资料还在建立
 *    索引，完成后才能测试或发布" is.
 */

/** Technical vocabulary that must never appear in ordinary user-facing copy. */
export const BANNED_USER_COPY_TERMS = [
  "general_workflow_v2",
  "workflow_v1",
  "schema",
  "hash",
  "receipt",
  "node id",
  "node_id",
  "operation id",
  "operation_id",
  "connection_id",
  "runtime",
  "tool_runtime",
  "ValueRef",
  "value_ref",
  "revision",
  "snapshot",
  "trace",
  "JSON",
  "CAS",
  "ACL",
  "studio_eval",
  "iteration_index",
] as const;

const REASON_MESSAGES: Record<string, string> = {
  document_section_identity_drift: "绑定资料或访问权限已变化，本次分段整理已停止，请核对资料后新建运行。",
  // -- graph / configuration -------------------------------------------------
  workflow_definition_invalid: "流程结构还不完整，请按提示补齐。",
  workflow_node_invalid: "这个步骤的设置还不完整，请补齐必填项。",
  workflow_node_id_duplicate: "流程里出现了重复的步骤，请删除多余的一个。",
  workflow_edge_invalid: "流程里有一条流转指向了不存在的步骤。",
  workflow_graph_invalid: "流程走向还不完整：请确认每一步都能从开始到达输出。",
  workflow_value_ref_invalid: "有一处“来自哪一步”指向了不可用的内容，请重新选择。",
  workflow_type_mismatch: "选中的内容类型和这里需要的不一致，请换一个。",
  workflow_dependency_unresolved: "流程用到的资料、能力或外部操作暂时不可用。",
  workflow_v2_disabled: "新版流程当前未开放。",
  workflow_format_unsupported: "这个流程使用了当前编辑器不支持的格式，已停止打开。",
  version_immutable: "已发布的版本不能直接修改，继续编辑会创建新的未发布草稿。",
  version_not_found: "这个版本已不存在，请返回重新选择。",
  resource_access_denied: "你没有权限修改这个流程。",
  draft_etag_conflict: "这个草稿已在其他页面被修改，已为你载入最新内容。",

  workflow_table_input_invalid: "表格或列对应无法读取，请重新上传并预览确认。",
  workflow_table_freeze_drift: "表格或分组已变化，请重新预览后新建运行。",
  workflow_table_result_invalid: "本对象未返回有效结论，请修正说明后新建运行。",
  workflow_table_items_incomplete: "部分对象审核失败，可回查已保存结果；请修正后新建运行。",
  workflow_table_input_too_large: "本对象数据过多，请缩小分组后重新审核。",
  // -- per node --------------------------------------------------------------
  workflow_input_invalid: "开始步骤收到的内容不符合要求，请检查填写项。",
  workflow_input_file_unreadable: "选择的文件无法读取，请重新上传或换一个文件。",
  workflow_document_unreadable: "这份文件当前无法读取。",
  workflow_document_not_parsed: "这份文件还没有解析完成。",
  workflow_document_extract_failed: "读取文档时出错，没有取到可用内容。",
  workflow_grounded_extraction_invalid: "结构化事实抽取的文件或字段设置还不完整。",
  workflow_grounded_extraction_unavailable: "结构化事实抽取暂时不可用，请联系信息中心检查模型配置。",
  workflow_grounded_extraction_budget_exceeded: "文件超出本次结构化抽取范围，请缩小字段或改用普通问答。",
  workflow_grounded_extraction_failed: "这次结构化事实抽取没有完成，原文和旧结果未被覆盖。",
  workflow_knowledge_scope_empty: "还没有选择知识文档或知识集合。",
  workflow_knowledge_unreadable: "选择的知识资料当前无权访问，请联系资料负责人。",
  workflow_knowledge_not_indexed: "所选知识资料还在建立索引，完成后才能测试或发布。",
  workflow_retrieval_unavailable: "检索服务暂时不可用，请稍后再试。",
  workflow_retrieval_failed: "这次检索没有完成。",
  workflow_llm_route_unavailable: "运行模型未配置，流程暂时无法运行。",
  workflow_llm_failed: "生成步骤这次没有完成。",
  workflow_llm_output_invalid: "生成结果缺少下一步需要的内容，流程无法继续。",
  workflow_llm_source_ref_invalid: "生成步骤引用了本次没有检索到的资料。",
  workflow_template_invalid: "组合内容的模板还不完整。",
  workflow_template_value_missing: "组合内容时缺少某一项内容，请检查引用的步骤。",
  workflow_list_input_invalid: "处理列表步骤需要一份列表内容。",
  workflow_list_rule_invalid: "筛选、排序或截取的规则还不完整。",
  workflow_list_value_missing: "列表里缺少规则需要的内容。",
  workflow_skill_unavailable: "所选能力当前不可用，请重新选择一个已发布能力。",
  workflow_skill_version_drift: "所选能力的版本已经变化，请重新选择并重新测试。",
  workflow_skill_input_invalid: "传给所选能力的内容不符合它的要求。",
  workflow_skill_run_failed: "调用能力这一步没有完成。",
  workflow_skill_source_invalid: "所选能力返回的引用无法验证，已不展示。",
  workflow_condition_input_missing: "条件判断缺少判断依据。",
  workflow_condition_type_mismatch: "条件两边的内容类型不一致。",
  workflow_condition_invalid: "条件设置还不完整。",
  workflow_merge_invalid: "汇总分支的设置还不完整。",
  workflow_merge_no_active_input: "汇总分支没有收到任何一个分支的结果。",
  workflow_merge_multiple_active_inputs: "汇总分支同时收到了多个分支的结果，请检查分支是否互斥。",
  workflow_merge_upstream_failed: "汇总分支等待的某一步没有成功。",
  workflow_iteration_input_invalid: "逐项处理需要一份列表内容。",
  workflow_iteration_limit_exceeded: "逐项处理的条目超出上限。",
  workflow_iteration_body_invalid: "逐项处理内部的步骤还不完整。",
  workflow_iteration_item_failed: "逐项处理中有条目没有成功。",
  workflow_output_missing: "输出步骤缺少要返回的内容。",
  workflow_output_type_invalid: "输出内容的类型和声明不一致。",
  workflow_output_source_invalid: "输出引用的资料无法验证，已不展示。",

  // -- shared external operation contract ------------------------------------
  connection_not_found: "这个外部系统连接已不存在，请联系信息中心。",
  connection_inactive: "外部系统连接已停用，请联系信息中心启用。",
  connection_not_ready: "外部系统连接配置已更新，请联系信息中心重新检查后再测试。",
  operation_not_found: "所选外部操作已不存在或已停用，请联系信息中心。",
  operation_contract_mismatch: "外部操作的字段已经变化，请重新选择并重新测试。",
  invalid_input: "发送给外部系统的内容不符合该操作的要求。",
  authentication_failed: "外部系统认证失败，请联系信息中心。",
  network_timeout: "外部系统没有在规定时间内响应。",
  remote_rejected: "外部系统拒绝了这次请求。",
  response_too_large: "外部系统返回的内容过大。",
  response_invalid: "外部系统返回的内容无法解析。",
  duplicate_write_blocked: "已阻止重复写入：这一步在本次运行中只会真实发送一次。",
  write_result_unknown: "外部系统结果未知，需要人工确认。平台不会自动重试。",

  // -- publish gate ----------------------------------------------------------
  workflow_v2_proof_required: "当前草稿还没有完整测试通过，请先测试整个流程。",
  batch_admin_publish_required: "固定批量流程发布仅限管理员。",
  workflow_v2_dependencies_not_frozen: "当前草稿还没有完成配置检查，请先修正配置问题。",
  workflow_v2_write_step_untested: "有写入外部系统的步骤还没有真正执行过，请先完整测试一次。",
  workflow_v2_proof_owner_unknown: "这个流程没有可归属的所有者，无法确认测试记录。",
  workflow_v2_revalidation_failed: "发布前重新检查没有通过，请回到编辑修正后再试。",
  external_operation_proof_required: "绑定的外部操作还没有完整测试通过，请先测试整个流程。",
  external_operation_unavailable: "流程用到的外部操作当前不可用，请联系信息中心处理后再试。",
  external_operations_runtime_not_supported: "当前运行方式不支持外部操作。",
  workflow_v2_publish_blocked: "当前草稿还不满足发布条件。",

  // -- selected-step test and 修复后从这里继续 ---------------------------------
  workflow_selected_step_not_reached: "所选步骤这次没有产生结果，请检查它前面的步骤。",
  workflow_resume_step_missing: "这一步已经不在当前流程里，请完整重新测试。",
  workflow_resume_process_expired: "过程明细已按保留期清理，无法接着继续，请完整重新测试。",
  workflow_resume_definition_changed: "草稿已经改过了，之前那次测试的结果不能再接着用，请完整重新测试。",
  workflow_resume_upstream_missing: "这一步前面还有步骤没有成功完成，无法接着继续，请完整重新测试。",
  workflow_resume_value_unavailable: "前面步骤的结果太大，没有保留下来，无法接着继续，请完整重新测试。",
  workflow_resume_write_in_interval: "接着继续会涉及已经写入外部系统的步骤，为避免重复写入，请完整重新测试。",
};

export function workflowV2ReasonMessage(code: string | null | undefined, fallback?: string): string {
  const key = String(code ?? "").trim();
  return REASON_MESSAGES[key] ?? fallback ?? "这一步没有完成，请稍后再试。";
}

export function hasWorkflowV2ReasonMessage(code: string | null | undefined): boolean {
  return Boolean(REASON_MESSAGES[String(code ?? "").trim()]);
}

/**
 * Reduce a publish-gate failure to its leading stable code.
 *
 * The publish transaction raises `cannot publish: <code> — <detail>`; the
 * detail may name a step id or a resource, so only the code survives this
 * boundary and only the code is ever translated for the user.
 */
export function stablePublishCode(detail: unknown): string {
  const text = typeof detail === "string"
    ? detail
    : String((detail as { error?: string; message?: string } | null)?.error
      ?? (detail as { message?: string } | null)?.message
      ?? "");
  const stripped = text.trim().replace(/^cannot publish:\s*/, "");
  return stripped.split("—")[0].split(":")[0].trim();
}

/** Recovery actions the UI is allowed to offer for a given blocking code. */
export type RecoveryAction = "edit" | "contact_information_centre" | "retest" | "wait" | "none";

const RECOVERY_ACTIONS: Record<string, RecoveryAction> = {
  workflow_definition_invalid: "edit",
  workflow_node_invalid: "edit",
  workflow_graph_invalid: "edit",
  workflow_value_ref_invalid: "edit",
  workflow_type_mismatch: "edit",
  workflow_knowledge_not_indexed: "wait",
  workflow_knowledge_unreadable: "contact_information_centre",
  workflow_retrieval_unavailable: "wait",
  workflow_llm_route_unavailable: "contact_information_centre",
  connection_not_found: "contact_information_centre",
  connection_inactive: "contact_information_centre",
  connection_not_ready: "contact_information_centre",
  operation_not_found: "contact_information_centre",
  operation_contract_mismatch: "edit",
  authentication_failed: "contact_information_centre",
  workflow_v2_proof_required: "retest",
  workflow_v2_write_step_untested: "retest",
  workflow_skill_version_drift: "retest",
  external_operation_proof_required: "retest",
  workflow_v2_dependencies_not_frozen: "edit",
  workflow_v2_revalidation_failed: "edit",
};

export const RECOVERY_ACTION_LABELS: Record<RecoveryAction, string> = {
  edit: "返回编辑并修正",
  contact_information_centre: "请联系信息中心处理",
  retest: "重新测试整个流程",
  wait: "稍后再试",
  none: "",
};

export function workflowV2RecoveryAction(code: string | null | undefined): RecoveryAction {
  return RECOVERY_ACTIONS[String(code ?? "").trim()] ?? "none";
}

// -- lifecycle copy (frozen strings) -----------------------------------------

export const LIFECYCLE_COPY = {
  draft: "草稿",
  configCheckPassed: "配置检查通过",
  configCheckFailed: "配置检查未通过",
  notTested: "尚未测试",
  testing: "测试中",
  testFailed: "测试未通过",
  testPassed: "已测试通过",
  publishable: "可发布",
  published: "已发布",
  autosaved: "已自动保存",
  autosaving: "正在保存…",
  candidateNotApplied: "这次修改还没有应用",
  draftUnchanged: "当前草稿没有变化",
  draftUnchangedShort: "当前草稿未变更",
  suggestionReady: "已生成修改建议，流程检查通过",
} as const;

export const RUN_STEP_STATUS_LABELS = {
  waiting: "等待",
  running: "运行中",
  success: "成功",
  failed: "失败",
  not_executed: "未执行",
} as const;

/** Test scope copy. The freeze fixes both labels word for word. */
export const TEST_SCOPE_COPY = {
  full: "测试整个流程",
  selected: "只测试所选步骤",
  selectedHint: "只运行这一步和它必需的前置步骤；其余步骤不会执行。",
  selectedNeedsTarget: "请先在左侧选择一个要测试的步骤。",
  mockHint: "前置步骤可以直接填写模拟结果，填了就不会真的执行它。",
  mockTypeMismatch: "填写的内容和这一步的结果类型不一致，请检查。",
  resumeLabel: "修复后从这里继续",
  resumeHint: "会新建一次测试记录，复用前面已经完成的步骤结果；不会修改上一次记录。",
  historyLabel: "查看历史",
  suggestionLabel: "生成修复建议",
  suggestionHint: "会把问题交给对话助手生成一份修改建议，需要你确认后才会改动草稿。",

  // -- what a run proves, and what it does not -------------------------------
  // 「这一次跑通了」 and 「这份草稿已经整体验证过」 are different claims. Only a
  // full-flow run of the current draft can support the second one, and even
  // then the platform — not this page — is the one that says so.
  runSucceeded: "本次运行成功",
  runFailed: "本次运行未通过",
  draftFullyTested: "当前草稿已完整测试通过",
  draftNotFullyTested: "当前草稿尚未完整测试通过",
  partialRunNote: "这是一次局部测试，不能作为发布依据。",
  resumeRunNote: "这是一次从中间继续的测试，不能作为发布依据。",
  notTestedYet: "尚未测试",

  // -- start inputs ----------------------------------------------------------
  requiredFieldMissing: "请先填写这一项。",
  numberFieldInvalid: "请填写一个数字。",

  // -- cancelling ------------------------------------------------------------
  cancelLabel: "取消测试",
  cancelRequested: "已请求取消，正在等待当前步骤安全停下…",
  cancelFailed: "取消请求没有送达，请稍后再试。",

  // -- step detail -----------------------------------------------------------
  detailTabInput: "输入",
  detailTabOutput: "输出",
  detailTabSource: "来源",
  detailEmptyInput: "这一步没有记录可展示的输入。",
  detailEmptyOutput: "这一步没有记录可展示的结果。",
  detailEmptySource: "这一步没有采用任何资料来源。",
} as const;

export type RunStepStatus = keyof typeof RUN_STEP_STATUS_LABELS;

/** External write test mode copy. Sample is the default and says so. */
export const EXTERNAL_WRITE_COPY = {
  sampleLabel: "使用测试结果样例（推荐）",
  sampleHint: "不会真实写入外部系统，只检查字段映射是否正确。",
  realLabel: "真实写入测试",
  realHint: "会在外部系统真实创建或修改数据。",
  irreversible: "真实写入后平台无法自动撤销。",
  noRetry: "写入永不自动重试。",
  confirmTitle: "再次确认真实写入",
  sampleOnlyPublishNote: "外部写入未真实发送；本次只检查了字段映射。",
  /**
   * The sample mode covers *writes*, and only writes.
   *
   * A flow that both reads from and writes to outside systems still performs
   * its real reads in this mode, so an absolute "nothing leaves the platform"
   * promise would be false exactly where it matters most.
   */
  sampleModeScope: "本次不发送外部写入请求；流程里的读取步骤仍会访问已配置的系统。",
} as const;
