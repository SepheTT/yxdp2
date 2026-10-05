import type { LaunchContract, SkillItem, SkillRunConfigV2, SkillVersion } from "@/lib/api";

export type SkillOverviewReadinessStatus =
  | "ready"
  | "needs_setup"
  | "failed"
  | "draft"
  | "archived"
  | "unknown";

export type SkillOverviewRequirementStatus =
  | "ready"
  | "missing"
  | "optional"
  | "unknown";

export type SkillOverviewCapabilityState =
  | "enabled"
  | "disabled"
  | "not_applicable"
  | "unknown";

export type SkillOverviewVisibility = "public" | "owner_or_admin";

export type SkillOverviewViewModel = {
  title: string;
  description: string;
  readiness: {
    status: SkillOverviewReadinessStatus;
    label: string;
    detail?: string;
    nextAction?: string;
  };
  requirements: Array<{
    label: string;
    status: SkillOverviewRequirementStatus;
    action?: string;
  }>;
  capabilities: Array<{
    label: string;
    state: SkillOverviewCapabilityState;
    visibility: SkillOverviewVisibility;
    badgeLabel?: string;
    note?: string;
  }>;
  output: {
    label: string;
    artifactHint?: string;
  };
  technicalSummary?: Array<{
    label: string;
    value: string;
  }>;
};

type ParsedAgentPolicy =
  | { status: "valid"; value: Record<string, unknown> }
  | { status: "missing" | "invalid"; value: null };

const CLINICAL_EVENT_RUNTIME_ADAPTER = "clinical_event";

function asRecord(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  return value as Record<string, unknown>;
}

function parseAgentPolicyJson(value: unknown): ParsedAgentPolicy {
  if (value === null || value === undefined || value === "") {
    return { status: "missing", value: null };
  }
  if (typeof value === "string") {
    try {
      const parsed = JSON.parse(value);
      const record = asRecord(parsed);
      return record
        ? { status: "valid", value: record }
        : { status: "invalid", value: null };
    } catch {
      return { status: "invalid", value: null };
    }
  }
  const record = asRecord(value);
  return record
    ? { status: "valid", value: record }
    : { status: "invalid", value: null };
}

function stringValue(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function numberValue(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function countInputFields(inputSchema: unknown): number {
  if (Array.isArray(inputSchema)) {
    return inputSchema.length;
  }
  const record = asRecord(inputSchema);
  if (!record) {
    return 0;
  }
  if (Array.isArray(record.fields)) {
    return record.fields.length;
  }
  if (Array.isArray(record.properties)) {
    return record.properties.length;
  }
  const properties = asRecord(record.properties);
  return properties ? Object.keys(properties).length : 0;
}

function readRunContract(version: SkillVersion | null): Record<string, unknown> {
  const skillConfig = asRecord(version?.skill_config);
  return asRecord(skillConfig?.run_contract) ?? {};
}

function effectiveLaunchContract(
  skill: SkillItem,
  version: SkillVersion | null,
): LaunchContract | null {
  return (
    version?.launch_contract
    ?? skill.launch_contract
    ?? skill.default_launch_contract
    ?? null
  );
}

function effectiveOutputObjectTypes(
  skill: SkillItem,
  version: SkillVersion | null,
): string[] {
  const raw = version?.output_object_types ?? skill.output_object_types ?? [];
  return Array.isArray(raw)
    ? raw.map((item) => String(item || "").trim()).filter(Boolean)
    : [];
}

function buildReadiness(
  skill: SkillItem,
  version: SkillVersion | null,
  runtimeMode: string,
): SkillOverviewViewModel["readiness"] {
  if (skill.status === "archived") {
    return {
      status: "archived",
      label: "已归档",
      detail: "这个能力不再作为当前可用版本维护。",
    };
  }
  if (!version) {
    return {
      status: "draft",
      label: "还没有版本",
      detail: "需要先保存一个版本，才能继续发布和验证。",
      nextAction: "保存版本",
    };
  }
  if (version.runtime_status === "failed") {
    return {
      status: "failed",
      label: "运行时验证失败",
      detail: version.runtime_error_text || "当前版本的运行环境没有通过验证。",
      nextAction: "查看运行时错误",
    };
  }
  if (runtimeMode === "deep_agent" && version.runtime_status !== "ready") {
    return {
      status: "needs_setup",
      label: "运行时待验证",
      detail: version.runtime_status
        ? `当前状态：${version.runtime_status}`
        : "沙箱运行方式需要完成运行时验证。",
      nextAction: "重新验证运行时",
    };
  }
  // Version-level readiness follows the *selected version* only.  A Skill whose
  // status is "published" may well be opened on an unpublished version (that is
  // exactly what Apply deep-links to), and labelling that version "已发布" would
  // misreport what the editor and Preview are actually working on.
  if (version.is_published) {
    return {
      status: "ready",
      label: "当前版本已发布",
      detail: "这是编辑页看到的版本状态；运行页是否可启动仍以后端 can_run 为准。",
    };
  }
  return {
    status: "draft",
    label: "草稿未发布",
    detail: skill.status === "published"
      ? "当前查看的是未发布版本；该能力另有已发布版本在正式运行。保存后可以继续做发布前验证。"
      : "保存后可以继续做发布前验证。",
    nextAction: "保存并发布",
  };
}

function runtimeModeLabel(
  skill: SkillItem,
  runtimeMode: string,
  executionProtocol: string,
  runtimeAdapter: string,
): string {
  if (
    runtimeAdapter.startsWith("clinical_")
    || runtimeAdapter === CLINICAL_EVENT_RUNTIME_ADAPTER
    || skill.execution_profile === "medical_strict"
    || skill.domain_engine === "clinical"
  ) {
    return "专用医疗流程";
  }
  if (runtimeMode === "workflow") {
    return "工作流执行";
  }
  if (runtimeMode === "deep_agent" && executionProtocol === "tool_runtime_v1") {
    return "沙箱工具执行";
  }
  if (runtimeMode === "deep_agent") {
    return "沙箱脚本执行";
  }
  return "大模型直答";
}

function buildRequirements(
  skill: SkillItem,
  version: SkillVersion | null,
  runtimeMode: string,
  executionProtocol: string,
): SkillOverviewViewModel["requirements"] {
  const skillScope = version?.skill_scope ?? skill.skill_scope ?? "case";
  const inputFieldCount = countInputFields(version?.input_schema);
  const launchContract = effectiveLaunchContract(skill, version);
  const runContract = readRunContract(version);
  const requirements: SkillOverviewViewModel["requirements"] = [];

  if (skillScope === "case") {
    requirements.push({
      label: "病例输入",
      status: "ready",
      action: launchContract?.accepts_file_types?.length
        ? `支持 ${launchContract.accepts_file_types.join(", ")}`
        : "运行时需要病例材料",
    });
    requirements.push({
      label: "表单字段",
      status: inputFieldCount > 0 ? "ready" : "optional",
      action: inputFieldCount > 0 ? `${inputFieldCount} 个字段` : "未配置额外字段",
    });
  } else {
    requirements.push({
      label: "输入内容",
      status: inputFieldCount > 0 ? "ready" : "optional",
      action: inputFieldCount > 0 ? `${inputFieldCount} 个表单字段` : "可直接输入任务说明",
    });
  }

  if (runContract.needs_kb_selector || launchContract?.needs_kb_docs) {
    requirements.push({
      label: "知识库",
      status: "unknown",
      action: "运行时选择或校验",
    });
  }

  if (runContract.needs_rule_selector || launchContract?.needs_rule_assets) {
    requirements.push({
      label: "规则资产",
      status: "unknown",
      action: "运行时选择或校验",
    });
  }

  if (runContract.needs_data_source) {
    requirements.push({
      label: "数据源",
      status: "unknown",
      action: "运行时选择或校验",
    });
  }

  if (runtimeMode === "deep_agent" && executionProtocol === "tool_runtime_v1") {
    requirements.push({
      label: "运行 bundle",
      status: version?.has_bundle ? "ready" : "missing",
      action: version?.has_bundle ? "已绑定" : "缺少 bundle，工具执行不可用",
    });
  }

  return requirements;
}

function policyBooleanCapability(
  label: string,
  key: string,
  policy: ParsedAgentPolicy,
): SkillOverviewViewModel["capabilities"][number] {
  if (policy.status !== "valid") {
    return {
      label,
      state: "unknown",
      visibility: "owner_or_admin",
      note: "运行限制不可读",
    };
  }
  if (!(key in policy.value)) {
    return {
      label,
      state: "unknown",
      visibility: "owner_or_admin",
      note: "运行限制未声明",
    };
  }
  if (typeof policy.value[key] !== "boolean") {
    return {
      label,
      state: "unknown",
      visibility: "owner_or_admin",
      note: "运行限制格式需确认",
    };
  }
  return {
    label,
    state: policy.value[key] ? "enabled" : "disabled",
    visibility: "owner_or_admin",
  };
}

function policyNumberCapability(
  label: string,
  key: string,
  unit: string,
  policy: ParsedAgentPolicy,
): SkillOverviewViewModel["capabilities"][number] {
  if (policy.status !== "valid") {
    return {
      label,
      state: "unknown",
      visibility: "owner_or_admin",
      note: "运行限制不可读",
    };
  }
  const value = numberValue(policy.value[key]);
  if (value === null) {
    return {
      label,
      state: "unknown",
      visibility: "owner_or_admin",
      note: "运行限制未声明",
    };
  }
  return {
    label,
    state: "enabled",
    visibility: "owner_or_admin",
    badgeLabel: "上限",
    note: `${value} ${unit}`,
  };
}

function buildTaskProgressCapability(
  policy: ParsedAgentPolicy,
  runtimeMode: string,
  executionProtocol: string,
  runtimeAdapter: string,
): SkillOverviewViewModel["capabilities"][number] {
  if (runtimeMode !== "deep_agent" || executionProtocol !== "tool_runtime_v1") {
    return {
      label: "显示任务进度",
      state: "not_applicable",
      visibility: "owner_or_admin",
      note: "仅沙箱工具执行支持",
    };
  }
  if (policy.status !== "valid") {
    return {
      label: "显示任务进度",
      state: "unknown",
      visibility: "owner_or_admin",
      note: "运行限制不可读",
    };
  }
  if (!("task_tools_enabled" in policy.value)) {
    return {
      label: "显示任务进度",
      state: "unknown",
      visibility: "owner_or_admin",
      note: "运行限制未声明",
    };
  }
  if (policy.value.task_tools_enabled !== true) {
    return {
      label: "显示任务进度",
      state: "disabled",
      visibility: "owner_or_admin",
    };
  }
  if (runtimeAdapter === CLINICAL_EVENT_RUNTIME_ADAPTER) {
    return {
      label: "显示任务进度",
      state: "not_applicable",
      visibility: "owner_or_admin",
      note: "已配置，但此类技能运行时不生效",
    };
  }
  return {
    label: "显示任务进度",
    state: "enabled",
    visibility: "owner_or_admin",
    note: "会占用工具步骤预算",
  };
}

function buildCapabilities(
  skill: SkillItem,
  version: SkillVersion | null,
  policy: ParsedAgentPolicy,
  runtimeMode: string,
  executionProtocol: string,
  runtimeAdapter: string,
): SkillOverviewViewModel["capabilities"] {
  const capabilities: SkillOverviewViewModel["capabilities"] = [
    {
      label: "运行方式",
      state: "enabled",
      visibility: "public",
      badgeLabel: "方式",
      note: runtimeModeLabel(skill, runtimeMode, executionProtocol, runtimeAdapter),
    },
    buildTaskProgressCapability(policy, runtimeMode, executionProtocol, runtimeAdapter),
  ];

  if (runtimeMode === "deep_agent") {
    capabilities.push(
      policyBooleanCapability("允许脚本执行", "allow_code_execution", policy),
      policyBooleanCapability("允许访问互联网", "network_enabled", policy),
    );
    const config = asRecord(version?.skill_config);
    const materialRuntime = executionProtocol === "tool_runtime_v1"
      && asRecord(asRecord(version?.output_schema)?.result_contract)?.kind === "patient_record_report"
      && Boolean(config?.material_plan || config?.template);
    if (materialRuntime) {
      const limits = parseAgentPolicyJson(version?.material_runtime_limits);
      capabilities.push(
        policyNumberCapability("最大模型请求", "max_model_attempts_total", "次", limits),
        policyNumberCapability("最长运行时间", "max_run_seconds", "秒", limits),
      );
    } else {
      capabilities.push(
        policyNumberCapability("最大执行步骤", "max_steps", "步", policy),
        policyNumberCapability("最长运行时间", "timeout_seconds", "秒", policy),
      );
    }
  }

  if (runtimeMode === "deep_agent" && executionProtocol === "tool_runtime_v1") {
    capabilities.push({
      label: "工具调用",
      state: version?.has_bundle ? "enabled" : "unknown",
      visibility: "owner_or_admin",
      badgeLabel: version?.has_bundle ? "可用" : undefined,
      note: version?.has_bundle ? "bundle 已绑定" : "缺少 bundle",
    });
  }

  return capabilities;
}

function buildOutput(
  skill: SkillItem,
  version: SkillVersion | null,
): SkillOverviewViewModel["output"] {
  const outputTypes = effectiveOutputObjectTypes(skill, version);
  const launchContract = effectiveLaunchContract(skill, version);
  if (launchContract?.result_surface === "table_batch_report") {
    return { label: "表格批量报告", artifactHint: "结果会进入专用报告页" };
  }
  if (launchContract?.result_surface === "chat_session") {
    return { label: "对话答复", artifactHint: "结果留在会话中" };
  }
  if (launchContract?.result_surface === "workspace_editor") {
    return { label: "工作台文件", artifactHint: "支持在工作台继续编辑" };
  }
  if (outputTypes.includes("artifact")) {
    return { label: "输出文件", artifactHint: "运行后可下载或预览" };
  }
  if (outputTypes.includes("finding")) {
    return { label: "审查结论", artifactHint: "每条结论需要证据支撑" };
  }
  if (outputTypes.includes("consult_answer")) {
    return { label: "对话答复", artifactHint: "适合问答式使用" };
  }
  return { label: "运行结果", artifactHint: "按启动方式展示" };
}

function buildRunOutput(config: SkillRunConfigV2): SkillOverviewViewModel["output"] {
  const outputTypes = Array.isArray(config.output_object_types)
    ? config.output_object_types.map((item) => String(item || "").trim()).filter(Boolean)
    : [];
  const launchContract = config.launch_contract;
  if (launchContract?.result_surface === "table_batch_report") {
    return { label: "表格批量报告", artifactHint: "结果会进入专用报告页" };
  }
  if (launchContract?.result_surface === "chat_session") {
    return { label: "对话答复", artifactHint: "结果留在会话中" };
  }
  if (launchContract?.result_surface === "workspace_editor") {
    return { label: "工作台文件", artifactHint: "支持在工作台继续编辑" };
  }
  if (outputTypes.includes("artifact")) {
    return { label: "输出文件", artifactHint: "运行后可下载或预览" };
  }
  if (outputTypes.includes("finding")) {
    return { label: "审查结论", artifactHint: "每条结论需要证据支撑" };
  }
  if (outputTypes.includes("consult_answer")) {
    return { label: "对话答复", artifactHint: "适合问答式使用" };
  }
  return { label: "运行结果", artifactHint: "按启动方式展示" };
}

function buildTechnicalSummary(
  version: SkillVersion | null,
  runtimeMode: string,
  executionProtocol: string,
  runtimeAdapter: string,
): SkillOverviewViewModel["technicalSummary"] {
  const items = [
    { label: "版本", value: version?.version_label ?? "未保存" },
    { label: "运行模式", value: runtimeMode },
    { label: "执行协议", value: executionProtocol },
  ];
  if (runtimeAdapter) {
    items.push({ label: "运行适配", value: runtimeAdapter });
  }
  if (version?.runtime_status) {
    items.push({ label: "运行准备状态", value: version.runtime_status });
  }
  return items;
}

export function skillVersionToOverview(
  skill: SkillItem,
  version: SkillVersion | null,
): SkillOverviewViewModel {
  const runtimeMode = stringValue(version?.runtime_mode) || "default";
  const executionProtocol = stringValue(version?.execution_protocol) || "code_block_v1";
  const runtimeAdapter = stringValue(version?.runtime_adapter) || stringValue(skill.runtime_adapter);
  const policy = parseAgentPolicyJson(version?.agent_policy_json);

  return {
    title: skill.skill_name,
    description:
      stringValue(version?.clinical_intent)
      || stringValue(skill.clinical_intent)
      || "暂无用途说明",
    readiness: buildReadiness(skill, version, runtimeMode),
    requirements: buildRequirements(skill, version, runtimeMode, executionProtocol),
    capabilities: buildCapabilities(
      skill,
      version,
      policy,
      runtimeMode,
      executionProtocol,
      runtimeAdapter,
    ),
    output: buildOutput(skill, version),
    technicalSummary: buildTechnicalSummary(
      version,
      runtimeMode,
      executionProtocol,
      runtimeAdapter,
    ),
  };
}

function roleCanCreateRun(role?: string | null): boolean {
  return role === "admin" || role === "member";
}

function buildRunReadiness(
  config: SkillRunConfigV2,
  currentUserRole?: string | null,
): SkillOverviewViewModel["readiness"] {
  if (config.can_run === false) {
    return {
      status: "needs_setup",
      label: "暂不可运行",
      detail: config.block_message || config.block_reason || "当前能力还没有满足运行条件。",
    };
  }
  if (currentUserRole && !roleCanCreateRun(currentUserRole)) {
    return {
      status: "needs_setup",
      label: "当前用户没有运行权限",
      detail: "需要 member 或 admin 权限才能创建运行。",
    };
  }
  if (!currentUserRole) {
    return {
      status: config.can_run === true ? "ready" : "unknown",
      label: config.can_run === true ? "可以创建运行" : "运行权限待确认",
      detail: "正在等待当前用户权限信息。",
    };
  }
  if (config.can_run !== true) {
    return {
      status: "unknown",
      label: "运行条件待确认",
      detail: "系统还没有返回明确的可运行状态。",
    };
  }
  return {
    status: "ready",
    label: "可以创建运行",
    detail: "运行页会根据系统配置和当前用户权限判断能否启动。",
  };
}

function buildRunRequirements(config: SkillRunConfigV2): SkillOverviewViewModel["requirements"] {
  const skillConfig = asRecord(config.skill_config_json) ?? {};
  const runContract = asRecord(skillConfig.run_contract) ?? {};
  const launchContract = config.launch_contract;
  const inputFieldCount = countInputFields(config.input_schema);
  const requirements: SkillOverviewViewModel["requirements"] = [];

  if (config.skill_scope === "case") {
    requirements.push({
      label: "病例输入",
      status: launchContract?.requires_upload === true || runContract.needs_case !== false ? "ready" : "optional",
      action: launchContract?.accepts_file_types?.length
        ? `支持 ${launchContract.accepts_file_types.join(", ")}`
        : "可复用已有病例或按入口要求填写",
    });
  } else {
    requirements.push({
      label: "输入内容",
      status: inputFieldCount > 0 ? "ready" : "optional",
      action: inputFieldCount > 0 ? `${inputFieldCount} 个表单字段` : "可直接输入任务说明",
    });
  }

  if (runContract.needs_kb_selector || launchContract?.needs_kb_docs) {
    requirements.push({
      label: "知识库",
      status: "unknown",
      action: "运行前选择或按绑定状态校验",
    });
  }

  if (runContract.needs_rule_selector || launchContract?.needs_rule_assets) {
    requirements.push({
      label: "规则资产",
      status: "unknown",
      action: "运行前选择或按绑定状态校验",
    });
  }

  if (runContract.needs_data_source || launchContract?.generates_rule_assets) {
    requirements.push({
      label: "数据源",
      status: "unknown",
      action: "运行前选择或由入口校验",
    });
  }

  return requirements;
}

function launchModeLabel(mode?: string | null): string {
  if (mode === "chat") return "对话入口";
  if (mode === "workspace") return "工作台入口";
  return "任务运行入口";
}

function buildRunCapabilities(config: SkillRunConfigV2): SkillOverviewViewModel["capabilities"] {
  const runtimeMode = stringValue(config.runtime_mode) || "default";
  const runtimeAdapter = stringValue(config.runtime_adapter);
  const capabilities: SkillOverviewViewModel["capabilities"] = [
    {
      label: "运行方式",
      state: "enabled",
      visibility: "public",
      badgeLabel: "方式",
      note: runtimeModeLabel(
        {
          skill_id: config.skill_id,
          skill_name: config.skill_name,
          skill_code: config.skill_code,
          skill_category: config.skill_category,
          applicable_review_type: "general_task",
          status: "published",
          execution_profile: config.execution_profile ?? undefined,
          domain_engine: config.domain_engine ?? undefined,
          created_at: "",
          updated_at: "",
        },
        runtimeMode,
        "",
        runtimeAdapter,
      ),
    },
    {
      label: "启动入口",
      state: "enabled",
      visibility: "public",
      badgeLabel: "入口",
      note: launchModeLabel(config.launch_contract?.mode),
    },
  ];

  if (config.runtime_status) {
    capabilities.push({
      label: "运行准备状态",
      state: config.runtime_status === "ready" ? "enabled" : "unknown",
      visibility: "public",
      badgeLabel: config.runtime_status === "ready" ? "就绪" : undefined,
      note: config.runtime_status,
    });
  }

  return capabilities;
}

function buildRunTechnicalSummary(config: SkillRunConfigV2): SkillOverviewViewModel["technicalSummary"] {
  const items = [
    { label: "版本", value: config.selected_version_label ?? "未指定" },
    { label: "技能范围", value: config.skill_scope },
    { label: "运行模式", value: config.runtime_mode ?? "default" },
  ];
  if (config.runtime_adapter) {
    items.push({ label: "运行适配", value: config.runtime_adapter });
  }
  if (config.capability_type) {
    items.push({ label: "能力类型", value: config.capability_type });
  }
  return items;
}

export function runConfigToOverview(
  config: SkillRunConfigV2,
  currentUserRole?: string | null,
): SkillOverviewViewModel {
  return {
    title: config.skill_name,
    description: stringValue(config.clinical_intent) || "选择输入和资源，创建运行并查看结果。",
    readiness: buildRunReadiness(config, currentUserRole),
    requirements: buildRunRequirements(config),
    capabilities: buildRunCapabilities(config),
    output: buildRunOutput(config),
    technicalSummary: buildRunTechnicalSummary(config),
  };
}
