const REASON_MESSAGES: Record<string, string> = {
  route_unavailable: "创建模型未配置",
  readiness_unavailable: "无法确认创建模型状态",
  generation_failed: "模型没有生成可用草稿",
  invalid_draft: "草稿结构校验未通过",
  draft_store_unavailable: "草稿服务暂不可用",
  draft_conflict: "草稿已在其他页面更新，请刷新后重试",
  draft_expired: "草稿已过期，请重新生成",
  resource_unreadable: "部分资源无权访问",
  resource_not_accessible: "部分资源无权访问",
  resource_not_indexed: "知识资料尚未完成索引",
  resource_not_ready: "资源尚未准备完成",
  runtime_unsupported: "草稿包含不支持的运行方式",
  authoring_failed: "草稿生成失败",
  brief_confirmation_required: "需求已经变化，请重新核对并确认",
  brief_review_required: "请先逐项核对当前草稿，再应用",
  brief_route_changed: "处理路径已变化，请重新选择并确认",
  brief_coverage_invalid: "部分要求没有进入执行内容，请修改草稿或重新生成",
  brief_requires_edit: "请在需求卡中自行补充或修改要求",
  candidate_invalid: "本轮没有通过创建检查，请核对需求和平台缺口",
  apply_failed: "应用失败，草稿已保留",
  preview_failed: "真实运行预检失败",
  deep_agent_preflight_failed: "Deep Agent 运行环境预检失败",
  publish_blocked: "当前版本不满足发布条件",
};

function generalAuthoringReasonMessage(reason: string | null | undefined): string {
  return REASON_MESSAGES[String(reason || "")] ?? String(reason || "操作失败");
}

// --- session v2 view model -------------------------------------------------

/** Message used when the canvas authoring entry is disabled. */
const WORKFLOW_ENTRY_DISABLED_TEXT =
  "流程创建已暂时关闭，现在只能创建 Skill；已发布的流程仍可查看。";

const SESSION_REASON_MESSAGES: Record<string, string> = {
  workflow_v1_authoring_unsupported: "该流程为旧格式，创作助手不再支持修改，请新建",
  workflow_v2_disabled: WORKFLOW_ENTRY_DISABLED_TEXT,
  authoring_model_unqualified: "创建模型尚未通过资格测试",
  authoring_route_changed: "创建模型配置已变化，请重新开始一个会话",
  authoring_turn_budget_exceeded: "本轮超出构建预算",
  candidate_invalid: "本轮修改未通过校验",
  brief_confirmation_required: "需求已经变化，请重新核对并确认",
  brief_review_required: "请先逐项核对当前草稿，再应用",
  brief_route_changed: "处理路径已变化，请重新选择并确认",
  brief_coverage_invalid: "部分要求没有进入执行内容，请修改草稿或重新生成",
  brief_requires_edit: "请在需求卡中自行补充或修改要求",
  brief_input_not_connected: "所选处理对象还没有接入运行输入",
  brief_source_not_connected: "所选资料或取数操作还没有接入草稿",
  brief_result_not_connected: "草稿的输出与所选结果形式不一致",
  candidate_unchanged: "本轮没有产生任何修改（模型可能拒绝了该请求）",
  revision_conflict: "草稿已在其他页面更新，请刷新后重试",
  turn_in_progress: "上一轮还在进行中",
  apply_in_progress: "正在应用中",
  base_version_conflict: "基线版本已变化，请重新载入基线",
  resource_change_requires_new_object: "修改既有对象时不能调整资源绑定，请新建",
  resource_access_denied: "部分资源无权访问",
  resource_not_searchable: "知识资料尚未完成索引",
  cancelled_by_user: "本轮已取消",
  session_expired: "会话已过期",
  feature_disabled: "该能力当前未开放",
  runtime_route_unavailable: "运行模型未配置，应用后无法真实运行",
  needs_configuration: "本轮用到的知识范围或外部操作当前不可用，请先在平台里配置好再重试",
  external_operation_id_ambiguous:
    "有多个系统使用了同一个操作名称，平台无法确定该调用哪一个；请让信息中心区分开后再选择",
};

export function generalAuthoringSessionReasonMessage(reason: string | null | undefined): string {
  const key = String(reason || "");
  return SESSION_REASON_MESSAGES[key] ?? generalAuthoringReasonMessage(reason);
}

/**
 * One blocking item, whichever shape the session published.
 *
 * Skill / workflow_v1 sessions publish the validator's own strings.
 * general_workflow_v2 publishes host-owned `{code, message}` pairs so an
 * untrusted candidate value can never be echoed back. Readers normalize both
 * here instead of each screen guessing.
 */
export type AuthoringBlockingItem = string | { code: string; message?: string };

export function authoringBlockingEntries(
  blocking: AuthoringBlockingItem[] | null | undefined,
): Array<{ code: string; message: string }> {
  return (blocking ?? []).map((item) => {
    if (typeof item === "string") {
      return { code: item, message: generalAuthoringSessionReasonMessage(item) };
    }
    const code = String(item?.code ?? "");
    const message = String(item?.message ?? "").trim();
    return { code, message: message || generalAuthoringSessionReasonMessage(code) };
  });
}
