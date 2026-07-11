import type { DocumentDistillationStatus } from "@/lib/api";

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
  upload_source: { kind: "upload-source", label: "上传并创建运行", tone: "accent" },
  preflight: { kind: "preflight", label: "运行预检", tone: "accent" },
  confirm_scope: { kind: "confirm-scope", label: "确认蒸馏范围", tone: "accent" },
  start: { kind: "start", label: "开始自动蒸馏", tone: "accent" },
  retry: { kind: "retry", label: "重试失败阶段", tone: "warning" },
  review_content: { kind: "review-content", label: "审核候选内容", tone: "accent" },
  remediate_coverage: { kind: "remediate-coverage", label: "处理覆盖阻断", tone: "warning" },
  create_source_manifest: { kind: "prepare", label: "准备资料包", tone: "accent" },
  prepare_prompt: { kind: "prepare", label: "准备资料包", tone: "accent" },
  seal_raw_output: { kind: "seal", label: "封存模型输出", tone: "accent" },
  parse_raw_output: { kind: "parse", label: "解析模型输出", tone: "accent" },
  create_reviewer_decisions: { kind: "review-pack", label: "生成审核包", tone: "accent" },
  validate_pack: { kind: "validate", label: "校验蒸馏包", tone: "accent" },
  remediate_validation: { kind: "validate", label: "查看校验阻断", tone: "warning" },
  import_staging: { kind: "import-staging", label: "试导入暂存", tone: "accent" },
  export_db_reviewer_pack: { kind: "export-db-review-pack", label: "导出 DB 审核包", tone: "accent" },
  apply_db_review_decisions: { kind: "apply-review", label: "试应用审核决定", tone: "accent" },
  query_source_grounding: { kind: "query-source-grounding", label: "查询已审证据", tone: "accent" },
  source_grounding_ready: { kind: "query-source-grounding", label: "查询已审证据", tone: "accent" },
  done: { kind: "query-source-grounding", label: "查询已审证据", tone: "secondary" },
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
    start: "蒸馏任务已进入专用队列。",
    retry: "已创建新的重试 attempt。",
    "review-content": "内容审核已保存并重新校验。",
    "remediate-coverage": "覆盖阻断决定已保存。",
    prepare: "资料包已写入本地工作台目录。",
    seal: "模型输出凭据已封存。",
    parse: "模型输出已解析。",
    "review-pack": "审核包已生成。",
    validate: "蒸馏包校验已完成。",
    "import-staging": "试导入完成，数据库变更已回滚。",
    "export-db-review-pack": "DB 审核包已导出（只读）。",
    "apply-review": "审核决定 dry-run 已完成，数据库变更已回滚。",
    "query-source-grounding": "已审证据查询完成（只读）。",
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
