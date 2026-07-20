import type {
  CapabilityLibraryItem,
  CapabilityPresentation,
  CapabilityRelation,
  LaunchContract,
} from "@/lib/api";
import { agentInputSummary, agentUseModeLabel } from "@/lib/agent-catalog-presenter";

export const PRESENTATION_OPTIONS: Array<{ value: CapabilityPresentation; label: string }> = [
  { value: "all", label: "全部" },
  { value: "agent", label: "智能体" },
  { value: "skill", label: "技能" },
];

export const RELATION_OPTIONS: Array<{ value: CapabilityRelation; label: string }> = [
  { value: "all", label: "全部关系" },
  { value: "created", label: "我创建的" },
  { value: "installed", label: "已安装" },
  { value: "system", label: "全院可用" },
  { value: "shared", label: "已共享" },
];

export const CATEGORY_OPTIONS = [
  { value: "all", label: "全部分类" },
  { value: "medication_review", label: "用药点评" },
  { value: "clinical_quality", label: "医疗质量" },
  { value: "knowledge_assistance", label: "知识辅助" },
  { value: "content_creation", label: "内容创作" },
  { value: "data_analysis", label: "数据分析" },
  { value: "workflow_automation", label: "流程自动化" },
  { value: "general_productivity", label: "通用效率" },
  { value: "general", label: "通用任务" },
  { value: "drug", label: "用药审查" },
  { value: "disease", label: "专病管理" },
  { value: "other", label: "其他" },
] as const;

export function parseCapabilityPresentation(value: string | null): CapabilityPresentation {
  return value === "agent" || value === "skill" ? value : "all";
}

export function parseCapabilityRelation(value: string | null): CapabilityRelation {
  return ["created", "installed", "system", "shared"].includes(value ?? "")
    ? value as CapabilityRelation
    : "all";
}

export function parseCapabilityPage(value: string | null): number {
  const parsed = Number.parseInt(value ?? "1", 10);
  return Number.isFinite(parsed) && parsed >= 1 ? parsed : 1;
}

export function capabilityCategoryLabel(value?: string | null): string {
  return CATEGORY_OPTIONS.find((option) => option.value === value)?.label ?? value ?? "未分类";
}

export function capabilityRelationLabels(item: CapabilityLibraryItem): string[] {
  const labels: string[] = [];
  if (item.relations.created_by_me) labels.push("我创建的");
  if (item.relations.installed) labels.push("已安装");
  if (item.relations.system) labels.push("全院可用");
  if (item.relations.shared) labels.push("已共享");
  return labels;
}

export function capabilityInputSummary(item: CapabilityLibraryItem): string {
  return agentInputSummary(item.launch_contract as LaunchContract);
}

export function capabilityUseMode(item: CapabilityLibraryItem): string {
  return agentUseModeLabel(item.launch_contract as LaunchContract);
}

export function capabilityOutputSummary(item: CapabilityLibraryItem): string {
  const contract = item.launch_contract as LaunchContract;
  if (contract?.result_surface === "table_batch_report") return "批量点评报告";
  if (contract?.result_surface === "review_detail") return "点评详情与证据";
  if (contract?.result_surface === "artifact_preview") return "可预览结果与产物";
  if (contract?.result_surface === "chat_session") return "对话结果";
  if (contract?.result_surface === "workspace_editor") return "工作台内容";
  return item.output_object_types.length > 0 ? item.output_object_types.join("、") : "任务结果";
}

export function capabilityUnavailableLabel(reason?: string | null): string {
  const labels: Record<string, string> = {
    viewer_browse_only: "只读，可浏览",
    runtime_unavailable: "运行环境暂不可用",
    version_unavailable: "可用版本暂不可用",
    launch_unavailable: "启动方式暂不可用",
    install_required: "需要先安装",
    permission_denied: "无启动权限",
    unavailable: "暂不可用",
  };
  return labels[String(reason || "")] ?? "暂不可用";
}

export function capabilityCurrentHref(pathname: string, query: string): string {
  return query ? `${pathname}?${query}` : pathname;
}
