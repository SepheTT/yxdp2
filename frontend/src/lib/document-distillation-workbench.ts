import type { DocumentDistillationStatus } from "@/lib/api";

export const DOCUMENT_DISTILLATION_PARSE_STRATEGY_LABELS: Record<string, string> = {
  mineru_table_first: "完整识别（推荐）",
  fast: "快速提取文字",
  vlm_ocr: "智能识别部分页面",
  force_vlm_ocr: "完整识别全部页面",
};

export const DOCUMENT_DISTILLATION_ITEM_TYPE_LABELS: Record<string, string> = {
  monitoring_recommendation: "监测建议",
  risk_factor: "风险因素",
  recommendation: "推荐意见",
  evidence_summary: "证据摘要",
  contraindication: "禁忌与避免",
  dose: "剂量建议",
  administration: "给药建议",
  definition: "术语定义",
  question: "临床问题",
};

export const DOCUMENT_DISTILLATION_UNIT_TYPE_LABELS: Record<string, string> = {
  block: "正文段落",
  table: "表格",
  table_caption: "表题",
  table_footnote: "表下注释",
  table_row: "表格行",
  table_cell: "表格单元格",
  unmapped_source_text: "待核对原文",
};

const DOCUMENT_DISTILLATION_TABLE_STRUCTURE_LABELS: Record<string, string> = {
  structured: "表格已识别",
  verified: "表格已确认",
  candidate: "等待确认",
  needs_human_review: "需要核对表格",
  placeholder: "需要重新识别",
  parse_failed: "表格识别失败",
  blocked: "需要核对表格",
};

const DOCUMENT_DISTILLATION_REASON_LABELS: Record<string, string> = {
  repeated_page_margin: "重复页眉或页脚",
  structural_heading_or_bibliography_metadata: "目录或参考文献信息",
  duplicate_bibliography_text: "重复参考文献内容",
  not_a_table: "不是表格",
  table_structure_mismatch: "表格结构与原文不一致",
  human_confirmed_out_of_scope: "人工确认无需提炼",
};

const DOCUMENT_DISTILLATION_STAGE_LABELS: Record<string, string> = {
  prepared: "等待解析",
  parsing: "正在解析",
  source_ready: "原文可问答",
  source_index_failed: "原文索引失败",
  preflighted: "解析完成",
  scope_confirmed: "范围已确认",
  running: "正在整理",
  awaiting_human_review: "待人工确认",
  staging_ready: "待发布",
  completed: "处理完成",
  failed: "处理失败",
  blocked: "需要处理",
  needs_attention: "需要检查",
};

const DOCUMENT_DISTILLATION_TASK_LABELS: Record<string, string> = {
  开始预检: "开始解析",
  确认蒸馏范围: "确认提炼范围",
  开始蒸馏: "开始提炼",
  等待蒸馏完成: "正在提炼",
  审核候选内容: "审核知识",
  处理覆盖阻断: "核对原文问题",
  校验蒸馏结果: "检查提炼结果",
  发布审核结果: "发布审核结果",
  查看当前版本: "查看已发布版本",
  处理运行失败: "重新处理",
  按当前流程重新蒸馏: "按当前流程重新处理",
  问这份文档: "问这份文档",
  重新建立索引: "重新建立索引",
  确认整理范围: "确认整理范围",
  开始整理: "开始整理",
  等待整理完成: "正在整理",
};

export function documentDistillationParseStrategyLabel(value: string | null | undefined): string {
  return DOCUMENT_DISTILLATION_PARSE_STRATEGY_LABELS[String(value || "")] || "需要检查";
}

export function documentDistillationItemTypeLabel(value: string | null | undefined): string {
  return DOCUMENT_DISTILLATION_ITEM_TYPE_LABELS[String(value || "")] || "其他临床信息";
}

export function documentDistillationUnitTypeLabel(value: string | null | undefined): string {
  return DOCUMENT_DISTILLATION_UNIT_TYPE_LABELS[String(value || "")] || "其他原文内容";
}

export function documentDistillationTableStructureLabel(value: string | null | undefined): string {
  return DOCUMENT_DISTILLATION_TABLE_STRUCTURE_LABELS[String(value || "")] || "需要检查";
}

export function documentDistillationReasonLabel(value: string | null | undefined): string {
  const normalized = String(value || "").trim();
  if (!normalized) return "等待人工判断";
  if (DOCUMENT_DISTILLATION_REASON_LABELS[normalized]) return DOCUMENT_DISTILLATION_REASON_LABELS[normalized];
  return /^[a-z0-9_:-]+$/i.test(normalized) ? "需要检查" : normalized;
}

export function documentDistillationStageLabel(value: string | null | undefined): string {
  return DOCUMENT_DISTILLATION_STAGE_LABELS[String(value || "")] || "需要检查";
}

export function documentDistillationTaskLabel(value: string | null | undefined): string {
  const normalized = String(value || "").trim();
  if (!normalized) return "查看文档";
  if (DOCUMENT_DISTILLATION_TASK_LABELS[normalized]) return DOCUMENT_DISTILLATION_TASK_LABELS[normalized];
  return /^[a-z0-9_:-]+$/i.test(normalized) ? "需要检查" : normalized;
}

export function documentDistillationSourceAuthorityLabel(value: string | null | undefined): string {
  const normalized = String(value || "").trim();
  return !normalized || ["unknown", "his", "system"].includes(normalized.toLowerCase()) ? "来源待补充" : normalized;
}

export function formatDocumentDistillationTime(value: string | null | undefined): string {
  if (!value) return "时间未知";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "时间未知" : date.toLocaleString("zh-CN", { hour12: false });
}

export type DocumentDistillationActionKind =
  | "upload-source"
  | "preflight"
  | "confirm-scope"
  | "start"
  | "retry"
  | "review-content"
  | "remediate-coverage"
  | "prepare"
  | "seal"
  | "parse"
  | "review-pack"
  | "validate"
  | "import-staging"
  | "export-db-review-pack"
  | "apply-review"
  | "query-source-grounding"
  | "refresh";

export type DocumentDistillationPrimaryAction = {
  kind: DocumentDistillationActionKind;
  label: string;
  tone: "default" | "accent" | "secondary" | "warning";
  disabled?: boolean;
};

export const DOCUMENT_DISTILLATION_FORBIDDEN_RESPONSE_KEYS = new Set([
  "quote_text",
  "quote_excerpt",
  "claim_text",
  "claim_excerpt",
  "section",
  "raw_model_output",
  "raw_model_outputs",
  "source_packet_text",
  "reviewer_note",
  "review_note",
]);

const ACTION_BY_NEXT_STEP: Record<string, DocumentDistillationPrimaryAction> = {
  upload_source: { kind: "upload-source", label: "上传文档", tone: "accent" },
  preflight: { kind: "preflight", label: "开始解析", tone: "accent" },
  confirm_scope: { kind: "confirm-scope", label: "确认提炼范围", tone: "accent" },
  start: { kind: "start", label: "开始提炼", tone: "accent" },
  retry: { kind: "retry", label: "重新处理", tone: "warning" },
  review_content: { kind: "review-content", label: "审核知识", tone: "accent" },
  remediate_coverage: { kind: "remediate-coverage", label: "核对原文问题", tone: "warning" },
  create_source_manifest: { kind: "prepare", label: "准备处理资料", tone: "accent" },
  prepare_prompt: { kind: "prepare", label: "准备处理资料", tone: "accent" },
  seal_raw_output: { kind: "seal", label: "保存提炼结果", tone: "accent" },
  parse_raw_output: { kind: "parse", label: "整理提炼结果", tone: "accent" },
  create_reviewer_decisions: { kind: "review-pack", label: "准备知识审核", tone: "accent" },
  validate_pack: { kind: "validate", label: "检查提炼结果", tone: "accent" },
  remediate_validation: { kind: "validate", label: "处理结果问题", tone: "warning" },
  import_staging: { kind: "review-content", label: "查看知识审核", tone: "accent" },
  export_db_reviewer_pack: { kind: "export-db-review-pack", label: "准备审核资料", tone: "accent" },
  apply_db_review_decisions: { kind: "apply-review", label: "检查审核结果", tone: "accent" },
  query_source_grounding: { kind: "query-source-grounding", label: "查看已审知识", tone: "accent" },
  source_grounding_ready: { kind: "query-source-grounding", label: "查看已审知识", tone: "accent" },
  done: { kind: "query-source-grounding", label: "查看已审知识", tone: "secondary" },
  blocked: { kind: "refresh", label: "刷新状态", tone: "secondary" },
  legacy_coverage_unproven: { kind: "refresh", label: "旧运行仅供核对", tone: "warning" },
};

export function getDocumentDistillationPrimaryAction(
  status: Pick<DocumentDistillationStatus, "next_action"> | null,
): DocumentDistillationPrimaryAction {
  if (!status?.next_action) {
    return { kind: "refresh", label: "查看状态", tone: "secondary" };
  }
  return ACTION_BY_NEXT_STEP[status.next_action] ?? {
    kind: "refresh",
    label: "刷新状态",
    tone: "secondary",
  };
}

export function getDocumentDistillationActionSuccessMessage(
  kind: DocumentDistillationActionKind,
): string {
  const messages: Record<DocumentDistillationActionKind, string> = {
    "upload-source": "文档已进入建设期工作台。",
    preflight: "解析、分段和模型预检已完成。",
    "confirm-scope": "蒸馏范围已确认。",
    start: "文档已开始提炼。",
    retry: "已开始重新处理。",
    "review-content": "知识审核结果已保存。",
    "remediate-coverage": "原文核对结果已保存。",
    prepare: "处理资料已准备完成。",
    seal: "提炼结果已保存。",
    parse: "提炼结果已整理完成。",
    "review-pack": "知识审核内容已准备完成。",
    validate: "提炼结果已检查完成。",
    "import-staging": "知识审核内容已准备完成。",
    "export-db-review-pack": "审核资料已准备完成。",
    "apply-review": "审核结果已检查完成。",
    "query-source-grounding": "已打开审核通过的知识。",
    refresh: "状态已刷新。",
  };
  return messages[kind];
}

export function getDocumentDistillationStatusTone(
  status: Pick<DocumentDistillationStatus, "next_action" | "go_qualified" | "source_grounding_ready"> | null,
): "success" | "danger" | "warning" | "secondary" | "info" {
  if (!status) return "secondary";
  if (status.source_grounding_ready) return "success";
  if (status.next_action === "remediate_validation" || status.go_qualified === false) return "warning";
  if (status.next_action === "blocked") return "danger";
  if (status.go_qualified === true) return "success";
  return "info";
}

export function hasForbiddenDocumentDistillationContent(value: unknown): boolean {
  if (Array.isArray(value)) {
    return value.some((item) => hasForbiddenDocumentDistillationContent(item));
  }
  if (typeof value !== "object" || value === null) {
    return false;
  }
  for (const [key, child] of Object.entries(value as Record<string, unknown>)) {
    if (DOCUMENT_DISTILLATION_FORBIDDEN_RESPONSE_KEYS.has(key)) {
      return true;
    }
    if (hasForbiddenDocumentDistillationContent(child)) {
      return true;
    }
  }
  return false;
}

export function formatDocumentDistillationActionLabel(action: DocumentDistillationPrimaryAction): string {
  return action.label;
}
