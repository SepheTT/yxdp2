export type StoredGeneralAuthoringSession = { requestId?: string; draftId?: string };

export function parseGeneralAuthoringSession(raw: string | null): StoredGeneralAuthoringSession | null {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw) as Record<string, unknown>;
    const requestId = typeof value.requestId === "string" && value.requestId ? value.requestId : undefined;
    const draftId = typeof value.draftId === "string" && value.draftId ? value.draftId : undefined;
    return requestId || draftId ? { requestId, draftId } : null;
  } catch {
    return null;
  }
}

export function canApplyGeneralAuthoringDraft(input: {
  hasDraft: boolean;
  runtimeModelReady: boolean;
  busy: boolean;
}): boolean {
  return input.hasDraft && input.runtimeModelReady && !input.busy;
}

export function generalAuthoringRecoveryAction(
  state: string,
  draftId?: string | null,
): "adopt_draft" | "poll" | "cancelled" | "failed" | "expired" {
  if (state === "generated" && draftId) return "adopt_draft";
  if (state === "cancelled") return "cancelled";
  if (state === "failed") return "failed";
  if (["generating", "applying"].includes(state)) return "poll";
  return "expired";
}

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
  apply_failed: "应用失败，草稿已保留",
  preview_failed: "真实运行预检失败",
  deep_agent_preflight_failed: "Deep Agent 运行环境预检失败",
  publish_blocked: "当前版本不满足发布条件",
};

export function generalAuthoringReasonMessage(reason: string | null | undefined): string {
  return REASON_MESSAGES[String(reason || "")] ?? String(reason || "操作失败");
}

// --- session v2 view model -------------------------------------------------

const SESSION_REASON_MESSAGES: Record<string, string> = {
  authoring_model_unqualified: "创建模型尚未通过资格测试",
  authoring_route_changed: "创建模型配置已变化，请重新开始一个会话",
  authoring_turn_budget_exceeded: "本轮超出构建预算",
  candidate_invalid: "本轮修改未通过校验",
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
};

export function generalAuthoringSessionReasonMessage(reason: string | null | undefined): string {
  const key = String(reason || "");
  return SESSION_REASON_MESSAGES[key] ?? generalAuthoringReasonMessage(reason);
}

export type AuthoringSessionView = {
  state: string;
  runtimeModelReady?: boolean;
  revision: number;
  operation: "create" | "revise";
  canUndo: boolean;
  current?: unknown;
  validation?: { blocking: string[] } | null;
  activeTurn?: { state: string; reason_code?: string | null } | null;
  applyResult?: unknown;
};

/** Main-action labels are frozen Chinese copy; English stays an internal state key. */
export function authoringPrimaryActionLabels(operation: "create" | "revise"): {
  discard: string;
  apply: string;
  note: string | null;
} {
  return operation === "revise"
    ? {
        discard: "放弃修改",
        apply: "应用更改",
        note: "将创建新的未发布版本，不影响当前发布版本",
      }
    : { discard: "放弃草稿", apply: "应用草稿", note: null };
}

export function canApplyAuthoringSession(view: AuthoringSessionView, busy: boolean): boolean {
  if (busy) return false;
  if (view.state !== "ready") return false;
  if (view.revision < 1 || view.current == null) return false;
  // Apply runs the real create/revise path, so a missing runtime route must block
  // here rather than fail halfway through the transaction.
  if (view.runtimeModelReady === false) return false;
  return (view.validation?.blocking?.length ?? 0) === 0;
}

export function canUndoAuthoringSession(view: AuthoringSessionView, busy: boolean): boolean {
  return !busy && view.state === "ready" && view.canUndo;
}

/** A failed turn must read as "not applied this round", never as a lost draft. */
export function authoringTurnNotice(view: AuthoringSessionView): {
  tone: "idle" | "running" | "failed" | "cancelled";
  message: string;
} {
  const turn = view.activeTurn;
  if (view.state === "modifying" || turn?.state === "running") {
    return { tone: "running", message: "正在修改…当前有效版本保持不变" };
  }
  if (turn?.state === "cancelled") {
    return { tone: "cancelled", message: "本轮已取消，本轮未应用" };
  }
  if (turn?.state === "failed") {
    return {
      tone: "failed",
      message: `本轮未应用：${generalAuthoringSessionReasonMessage(turn.reason_code)}`,
    };
  }
  return { tone: "idle", message: "" };
}

export function summarizeAuthoringDiff(
  entries: Array<{ kind: string; path: string; change?: string }> | undefined,
): string {
  if (!entries || entries.length === 0) return "本轮无字段变化";
  const counts = entries.reduce<Record<string, number>>((acc, entry) => {
    acc[entry.kind] = (acc[entry.kind] ?? 0) + 1;
    return acc;
  }, {});
  const labels: Record<string, string> = {
    field: "配置",
    schema: "输入输出",
    environment: "环境变量",
    bundle_file: "包内文件",
    workflow_node: "节点",
    workflow_edge: "连线",
  };
  return Object.entries(counts)
    .map(([kind, count]) => `${labels[kind] ?? kind} ${count} 处`)
    .join("，");
}


/** session-v2 storage holds one session id; a legacy draft payload is ignored. */
export function parseStoredAuthoringSessionId(raw: string | null): string | null {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw) as Record<string, unknown>;
    const sessionId = typeof value.sessionId === "string" ? value.sessionId.trim() : "";
    return sessionId ? sessionId : null;
  } catch {
    return null;
  }
}
