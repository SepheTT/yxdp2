export type AuditedFeatureFlagKey =
  | "chat"
  | "chat_artifacts"
  | "default_agent_chat"
  | "default_agent_preflight"
  | "default_agent_kb_grounding_v2"
  | "mcp"
  | "skill_studio"
  | "scheduler"
  | "skill_market"
  | "general_engine"
  | "system_kb_tab"
  | "product_registry_v1"
  | "product_registry_llm_intent"
  | "product_shell_v1"
  | "agent_catalog_v1"
  | "agent_workspace_v1"
  | "execution_view_v1"
  | "work_context_v1"
  | "clinical_table_batch"
  | "launch_input_validator"
  | "launch_contract_v2_infer"
  | "selected_skill_snapshot_v1"
  | "retry_inherit_snapshot"
  | "general_workflow_v2"
  | "kb_pdf_engine_router_enabled"
  | "vlm_ocr_enabled"
  | "model_registry_enabled";

export type AuditedFeatureFlagFailurePolicy = "fallback_legacy" | "last_known_good" | "disabled";

export type FeatureFlagPolicy = {
  failurePolicy: AuditedFeatureFlagFailurePolicy;
  // Used only when the authoritative /features request is unavailable. This is
  // an outage fallback, not the backend capability's release default.
  safeDefault: boolean | "false" | "shadow" | "true";
  fallbackRoute?: string;
  rationale: string;
};

export const FEATURE_FLAG_POLICIES: Record<AuditedFeatureFlagKey, FeatureFlagPolicy> = {
  chat: { failurePolicy: "last_known_good", safeDefault: false, fallbackRoute: "/", rationale: "存量能力；无缓存时采用后端默认并明确状态未知" },
  chat_artifacts: { failurePolicy: "last_known_good", safeDefault: true, rationale: "存量只读渲染能力" },
  default_agent_chat: { failurePolicy: "fallback_legacy", safeDefault: false, fallbackRoute: "/chat", rationale: "失败时回到普通 Chat 路径" },
  default_agent_preflight: { failurePolicy: "fallback_legacy", safeDefault: false, fallbackRoute: "/chat", rationale: "状态未知时不改变 Chat 路由" },
  default_agent_kb_grounding_v2: { failurePolicy: "disabled", safeDefault: false, rationale: "状态未知时不启用证据回答快路径" },
  mcp: { failurePolicy: "last_known_good", safeDefault: false, rationale: "存量集成能力；无缓存采用后端默认" },
  skill_studio: { failurePolicy: "last_known_good", safeDefault: false, fallbackRoute: "/skills", rationale: "存量创作能力保留旧管理入口" },
  scheduler: { failurePolicy: "last_known_good", safeDefault: false, fallbackRoute: "/skill-runs", rationale: "存量计划能力；无缓存采用后端默认" },
  skill_market: { failurePolicy: "last_known_good", safeDefault: false, fallbackRoute: "/my-skills", rationale: "存量市场能力保留我的能力入口" },
  general_engine: { failurePolicy: "last_known_good", safeDefault: false, fallbackRoute: "/my-skills", rationale: "存量运行能力；无缓存采用后端默认" },
  system_kb_tab: { failurePolicy: "last_known_good", safeDefault: false, fallbackRoute: "/library", rationale: "存量知识视图；无缓存采用后端默认" },
  product_registry_v1: { failurePolicy: "disabled", safeDefault: false, fallbackRoute: "/skills", rationale: "包含创建入口且没有无歧义的离线状态" },
  product_registry_llm_intent: { failurePolicy: "disabled", safeDefault: false, rationale: "LLM 意图解析失败时不猜测产品类型" },
  product_shell_v1: { failurePolicy: "fallback_legacy", safeDefault: false, fallbackRoute: "/", rationale: "状态未知时完整保留旧导航和旧路由" },
  agent_catalog_v1: { failurePolicy: "disabled", safeDefault: false, fallbackRoute: "/my-skills", rationale: "目录状态未知时不展示 Agent 数据并回到既有能力页" },
  agent_workspace_v1: { failurePolicy: "disabled", safeDefault: false, fallbackRoute: "/my-skills", rationale: "Phase 1 不开放 Agent 工作区" },
  execution_view_v1: { failurePolicy: "disabled", safeDefault: false, fallbackRoute: "/skill-runs", rationale: "继续使用现有任务 DTO 和详情页" },
  work_context_v1: { failurePolicy: "disabled", safeDefault: false, fallbackRoute: "/", rationale: "继续使用 Phase 1 首页，不拼装跨接口工作上下文" },
  clinical_table_batch: { failurePolicy: "disabled", safeDefault: false, rationale: "影响临床批处理输入契约，状态未知时关闭" },
  launch_input_validator: { failurePolicy: "disabled", safeDefault: false, rationale: "输入校验状态未知时不扩大启动行为" },
  launch_contract_v2_infer: { failurePolicy: "fallback_legacy", safeDefault: false, rationale: "失败时继续使用显式旧 Launch Contract" },
  selected_skill_snapshot_v1: { failurePolicy: "disabled", safeDefault: false, rationale: "涉及运行追溯快照" },
  retry_inherit_snapshot: { failurePolicy: "disabled", safeDefault: false, rationale: "涉及重试继承和追溯语义" },
  // Never "last_known_good" and never a legacy fallback: an unknown state must
  // hide the new流程 entry outright. Falling back to the old流程 format would
  // silently open a different runtime for the same object.
  general_workflow_v2: { failurePolicy: "disabled", safeDefault: false, fallbackRoute: "/my-skills", rationale: "状态未知时隐藏新流程入口，且绝不降级到旧流程格式" },
  kb_pdf_engine_router_enabled: { failurePolicy: "last_known_good", safeDefault: false, rationale: "解析路由能力；无缓存采用关闭" },
  vlm_ocr_enabled: { failurePolicy: "disabled", safeDefault: false, rationale: "外部 OCR 依赖未知时关闭" },
  model_registry_enabled: { failurePolicy: "disabled", safeDefault: "false", rationale: "模型路由安全边界，未知时回到 bootstrap/mock fallback" },
};

export function safeFeatureFlagDefaults(): Record<AuditedFeatureFlagKey, FeatureFlagPolicy["safeDefault"]> {
  return Object.fromEntries(
    Object.entries(FEATURE_FLAG_POLICIES).map(([key, policy]) => [key, policy.safeDefault]),
  ) as Record<AuditedFeatureFlagKey, FeatureFlagPolicy["safeDefault"]>;
}

export function resolveFeatureFlagFetchFailure<T extends object>(
  lastKnownGood: { flags: T; staleUntil: number } | null,
  safeDefaults: T,
  now: number,
): { flags: T; fromCache: boolean; source: "last_known_good" | "safe_default" } {
  const flags = { ...safeDefaults } as unknown as Record<string, unknown>;
  let usedLastKnownGood = false;
  if (lastKnownGood && lastKnownGood.staleUntil > now) {
    const cached = lastKnownGood.flags as unknown as Record<string, unknown>;
    for (const [key, policy] of Object.entries(FEATURE_FLAG_POLICIES)) {
      if (policy.failurePolicy === "last_known_good" && key in cached) {
        flags[key] = cached[key];
        usedLastKnownGood = true;
      }
    }
  }
  return usedLastKnownGood
    ? { flags: flags as unknown as T, fromCache: true, source: "last_known_good" }
    : { flags: safeDefaults, fromCache: false, source: "safe_default" };
}
