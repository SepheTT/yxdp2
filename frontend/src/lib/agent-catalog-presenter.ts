import type { AgentCatalogItem, AgentProductCategory, LaunchContract } from "@/lib/api";

type AgentCatalogErrorShape = {
  status?: unknown;
  detail?: unknown;
};

const CATEGORY_LABELS: Record<AgentProductCategory, string> = {
  medication_review: "用药点评",
  clinical_quality: "医疗质量",
  knowledge_assistance: "知识辅助",
  content_creation: "内容创作",
  data_analysis: "数据分析",
  workflow_automation: "流程自动化",
  general_productivity: "通用效率",
  other: "其他",
};

export function agentCategoryLabel(category?: AgentProductCategory): string {
  return category ? CATEGORY_LABELS[category] : "未分类";
}

export function agentDistributionLabel(scope?: string | null): string {
  if (scope === "system") return "全院可用";
  if (scope === "shared") return "已共享";
  if (scope === "user") return "个人能力";
  return "可用范围已确认";
}

export function agentInputSummary(contract?: LaunchContract | null): string {
  if (!contract) return "输入要求将在开始使用时显示";
  const fileTypes = contract.accepts_file_types ?? [];
  if (contract.requires_upload && fileTypes.length > 0) {
    return `上传 ${fileTypes.map((item) => item.toUpperCase()).join(" / ")} 文件`;
  }
  if (contract.requires_upload) return "需要上传文件";
  if (contract.mode === "chat") return "输入问题或任务说明";
  return "按页面提示填写任务内容";
}

export function agentOutputSummary(item: AgentCatalogItem): string {
  const contract = item.launch_contract;
  if (contract?.result_surface === "table_batch_report") return "批量点评报告";
  if (contract?.result_surface === "review_detail") return "点评详情与证据";
  if (contract?.result_surface === "artifact_preview") return "可预览结果与产物";
  if (contract?.result_surface === "chat_session") return "对话结果";
  if (contract?.result_surface === "workspace_editor") return "工作区内容";
  return item.output_object_types.length > 0 ? item.output_object_types.join("、") : "任务结果";
}

export function agentUseModeLabel(contract?: LaunchContract | null): string {
  if (contract?.mode === "chat") return "对话";
  if (contract?.mode === "workspace") return "工作台";
  if (contract?.result_surface === "table_batch_report") return "表格批量";
  return "任务";
}

export function isAgentCatalogDisabledError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const candidate = error as AgentCatalogErrorShape;
  return candidate.status === 404 && candidate.detail === "agent_catalog_disabled";
}

export function hasActiveAgentCatalogFilters(options: {
  query: string;
  category: AgentProductCategory | "all";
  filter: "all" | string;
}): boolean {
  return Boolean(options.query.trim()) || options.category !== "all" || options.filter !== "all";
}
