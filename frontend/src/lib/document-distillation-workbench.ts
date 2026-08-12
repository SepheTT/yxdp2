import type {
  DocumentDistillationStatus,
  DocumentKnowledgeRelationshipStatus,
} from "@/lib/api";
import type { DocumentAvailabilityState } from "@/lib/document-availability";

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

/**
 * A queue row's own refusal reason, in Chinese.
 *
 * Shared by the 文档知识任务 table and the 资料库 文档知识 column on purpose: these
 * are the chat resolver's vocabulary, and translating them twice is how the same
 * failed document would read "原文构建中" on one page and "整理结果索引不可用" on the
 * other.
 */
const DOCUMENT_KNOWLEDGE_QUEUE_REASON_LABELS: Record<string, string> = {
  source_building: "原文构建中",
  source_index_failed: "原文构建失败",
  running: "整理中",
  prepared: "待开始",
  review_pending: "等待审核",
  failed: "需要处理",
  source_run_not_ready: "原文尚未解析成功",
  document_source_index_unavailable: "原文索引建立中",
  distilled_document_projection_unavailable: "整理结果索引不可用",
  distilled_version_no_consumable_items: "整理结果无可用条目",
  distilled_version_collection_unavailable: "整理结果内容缺失",
  distilled_version_content_hash_drift: "整理结果内容已变化",
  distilled_version_coverage_blocked: "覆盖检查未通过",
  probe_failed: "状态检查失败",
};

export function documentKnowledgeQueueReasonLabel(value: string | null | undefined): string {
  const normalized = String(value || "").trim();
  if (!normalized) return "进行中";
  return DOCUMENT_KNOWLEDGE_QUEUE_REASON_LABELS[normalized] || normalized;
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

/** `MM/DD HH:mm` for dense table and detail rows. Same value, less width. */
export function formatDocumentDistillationTimeCompact(value: string | null | undefined): string {
  if (!value) return "时间未知";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "时间未知";
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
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

/**
 * Where the user opened a single-document page from.
 *
 * Deliberately a closed enum plus an opaque file id rather than a return URL:
 * an arbitrary `returnUrl` would be an open redirect, and it would also invite
 * serialising page state into links that outlive the state they describe.
 * Scope: the document workbench pages only — not a general navigation layer.
 */
export type DocumentWorkbenchEntry = {
  entry: "library" | "workspace";
  libraryFileId: string | null;
};

const WORKSPACE_ENTRY: DocumentWorkbenchEntry = { entry: "workspace", libraryFileId: null };

type ReadableParams = { get(key: string): string | null };

export function parseDocumentWorkbenchEntry(params: ReadableParams): DocumentWorkbenchEntry {
  if (params.get("entry") !== "library") return WORKSPACE_ENTRY;
  const libraryFileId = (params.get("library_file_id") || "").trim();
  // Without a file id there is no library target to return to, so claiming the
  // library as the source would strand the user on a dead back button.
  if (!libraryFileId) return WORKSPACE_ENTRY;
  return { entry: "library", libraryFileId };
}

export function buildDocumentWorkbenchBackTarget(source: DocumentWorkbenchEntry): string {
  if (source.entry === "library" && source.libraryFileId) {
    const query = new URLSearchParams({
      category: "my_files",
      file_id: source.libraryFileId,
    });
    return `/library?${query.toString()}`;
  }
  return "/document-distillation";
}

/**
 * The 文档知识 area of a 资料库 file detail: one resolver state, one action.
 *
 * `create` is reserved for files with no document at all. Every state that
 * already has a document resolves to open/recover/inspect, because offering a
 * creation action there is what produces a second document for one file.
 *
 * Since the Document IR convergence there is no manual "建立文档知识" step:
 * uploading already parses and indexes the file. What remains behind this action
 * is only the optional *derivation* workspace, so the label must not promise a
 * parse that has already happened automatically.
 */
export type DocumentKnowledgeFileAction = {
  label: string;
  kind: "create" | "open" | "recover" | "inspect";
  disabled: boolean;
  hint?: string;
  href?: string;
};

/**
 * Run states whose recovery is a *retry of one exact run*.
 *
 * Mirrors what `resolve_document_knowledge_for_file` projects and what
 * `/documents/{id}/source-run/retry` will accept. Every one of them names a real
 * run that the backend can re-verify and re-enqueue, so sending the user to the
 * intake dialog ("建立文档知识") would describe the wrong action — and, worse,
 * suggest a second document is about to be created.
 */
export const DOCUMENT_KNOWLEDGE_RETRYABLE_RUN_STATES = new Set([
  "needs_verification",
  "prepared_no_job",
  "orphaned_job",
  "retryable_failed",
  // Enqueue outcome unproven: still recoverable, but only via the backend, which
  // re-checks the preserved job id before creating the next attempt.
  "enqueue_unknown",
]);

/** Bound to a document by a parse row alone: there is no run to retry. */
export const DOCUMENT_KNOWLEDGE_NO_RUN_ARTIFACT_STATE = "no_run_artifact";

export function getDocumentKnowledgeFileAction(input: {
  status: DocumentKnowledgeRelationshipStatus;
  runState?: string | null;
  sourceFileAvailable?: boolean;
  availability?: DocumentAvailabilityState | string | null;
  /** Whether the *document knowledge* can answer right now — server-resolved,
   *  equivalent to `resolve_chat_context` succeeding. Distinct from
   *  `availability`, which is this library file's own index state. */
  knowledgeAvailability?: "none" | "building" | "available" | "failed" | string | null;
}): DocumentKnowledgeFileAction {
  const {
    status,
    runState = null,
    sourceFileAvailable = true,
    availability = null,
    knowledgeAvailability = null,
  } = input;

  // The automatic pipeline owns parsing now, so an unlinked file's action is
  // gated on the *canonical* document's state rather than offering a build.
  if (status === "unlinked") {
    const state = String(availability ?? "").trim();
    if (state === "deferred") {
      return {
        label: "索引暂缓",
        kind: "inspect",
        disabled: true,
        hint: "系统已接收这份文件，但索引当前处于暂缓状态，恢复后会自动处理。",
      };
    }
    if (state === "processing") {
      return {
        label: "正在自动解析",
        kind: "inspect",
        disabled: true,
        hint: "上传后系统会自动解析并索引，无需手动建立。",
      };
    }
    if (state === "failed") {
      return {
        label: "自动解析失败",
        kind: "inspect",
        disabled: true,
        hint: "自动解析失败，请在文件详情中重新处理后再整理。",
      };
    }
    return {
      label: "开始文档整理",
      kind: "create",
      disabled: !sourceFileAvailable,
      hint: sourceFileAvailable
        ? "原文已自动解析并索引；这里只用于把它整理成可执行的规则。"
        : "原始文件当前不可读取，无法解析，请先处理存储问题。",
    };
  }

  switch (status) {
    case "ready": {
      // `ready` proves the binding, not that the document can answer. A version
      // whose projection or consumable items went bad still reports `ready`
      // here, so offering 问答 on that alone hands the user a button that errors
      // on click. Only the server-resolved knowledge availability may unlock it.
      const knowledge = String(knowledgeAvailability ?? "").trim();
      // Opening is gated on a positive `available`, not on the absence of a
      // negative. `none` (bound by manifest but never parsed) and a missing
      // value both mean "not proven answerable", and treating either as
      // openable is exactly how the panel ends up offering 问答 on a document
      // that errors on click.
      if (knowledge === "available") {
        return { label: "打开文档知识", kind: "open", disabled: false };
      }
      if (knowledge === "failed") {
        return {
          label: "查看任务",
          kind: "inspect",
          disabled: false,
          href: "/document-distillation?tab=attention",
          hint: "文档知识当前不可用，需要处理后才能问答。",
        };
      }
      return {
        label: "查看任务",
        kind: "inspect",
        disabled: false,
        href: "/document-distillation",
        hint: "文档知识尚未就绪，暂时还不能问答。",
      };
    }
    case "active_run":
      return { label: "查看文档知识处理进度", kind: "open", disabled: false };
    case "recoverable_run": {
      if (runState === "terminal_not_recoverable") {
        return {
          label: "查看文档知识失败原因",
          kind: "open",
          disabled: false,
          hint: "上一次处理已失败且不能直接重试，请在文档详情中查看原因。",
        };
      }
      // No run artefact left to retry: the document is real, but recovery has to
      // rebuild its 原文 through the existing file-scoped intake instead of
      // re-enqueuing a run that does not exist.
      if (runState === DOCUMENT_KNOWLEDGE_NO_RUN_ARTIFACT_STATE) {
        return {
          label: "恢复文档知识处理",
          kind: "recover",
          disabled: false,
          hint: "上一次处理没有留下可重试的记录，将在原文档上重新解析，不会新建文档。",
        };
      }
      if (DOCUMENT_KNOWLEDGE_RETRYABLE_RUN_STATES.has(String(runState ?? ""))) {
        return {
          label: "恢复文档知识处理",
          kind: "recover",
          disabled: false,
          hint: "上一次处理没有完成，将重试同一次原文解析，不会新建文档。",
        };
      }
      // An unknown or missing run state proves nothing about what a retry would
      // do. Sending a POST on a guess is how a live run gets a rival attempt.
      return {
        label: "查看任务",
        kind: "inspect",
        disabled: false,
        href: "/document-distillation",
        hint: "无法确认这次处理的状态，请先在任务列表中核对后再决定是否恢复。",
      };
    }
    // Reached only when a *content-hash* candidate matched on authority alone —
    // never from the 资料库 references projection, which passes no authority at
    // all. The document it points at was not proven to come from this file, so
    // both creating and recovering would be a guess: one risks a second
    // document, the other rebuilds a stranger's 原文. It fails closed into the
    // same 核对 path as the other unproven identities.
    case "identity_only_orphan":
      return {
        label: "需要核对关联",
        kind: "inspect",
        disabled: false,
        href: "/document-distillation",
        hint: "已有内容相同的文档知识，但它与这份文件的关联尚未证明，请先前往列表核对。",
      };
    case "identity_unproven":
      return {
        label: "需要核对关联",
        kind: "inspect",
        disabled: false,
        href: "/document-distillation",
        hint: "已有内容相同的文档知识，但无法确认它来自这份文件，请先前往列表核对。",
      };
    case "ambiguous":
      return {
        label: "关联异常",
        kind: "inspect",
        disabled: false,
        href: "/document-distillation",
        hint: "这份文件关联到多份文档知识或身份不一致，请前往列表处理。",
      };
    default:
      return {
        label: "开始文档整理",
        kind: "create",
        disabled: !sourceFileAvailable,
        hint: sourceFileAvailable
          ? "原文已自动解析并索引；这里只用于把它整理成可执行的规则。"
          : "原始文件当前不可读取，无法解析，请先处理存储问题。",
      };
  }
}

/**
 * What clicking the 文档知识 action must actually do.
 *
 * Kept separate from the label mapping so the two cannot drift: a button
 * reading "恢复文档知识处理" has to actually recover. Routing recovery straight to
 * the document page would leave the run stalled while telling the user it was
 * being recovered.
 *
 * Recovery is two different actions, not one. A file whose document still has an
 * exact, retryable run must re-run *that* run through the document-scoped retry
 * endpoint; opening a creation form there describes creating a document that
 * already exists. Only the case with no run to retry (`no_run_artifact`) rebuilds
 * the 原文 through the file-scoped intake, whose job is to make sure the file's
 * canonical source ingest exists and stays wired to the *original* document.
 *
 * Creation and recovery are therefore separate outcomes, not one `intake` value:
 * the old shared value made "ask the user for a title" and "recover the document
 * that already exists" indistinguishable at the call site, which is exactly how a
 * recovery ends up rendering a 建立 form.
 */
export type DocumentKnowledgeNavigation =
  /** Open the existing document. */
  | { kind: "open"; documentId: string }
  /** Re-run the document's own exact run through the document-scoped endpoint. */
  | { kind: "retry_run"; documentId: string }
  /**
   * Rebuild the 原文 of a document that already exists, through the file-scoped
   * idempotent intake. `documentId` is the one the response must come back with;
   * it is a verification target, never a request field the client aims.
   */
  | { kind: "recover_file_source"; documentId: string }
  /** First-time creation: the only case that may ask the user for metadata. */
  | { kind: "create_metadata" }
  | { kind: "inspect"; href: string };

export type DocumentKnowledgeNavigationContext = {
  status?: DocumentKnowledgeRelationshipStatus | string | null;
  documentId: string | null;
  /** Server-projected run id. The client never invents or forwards a run id. */
  runId?: string | null;
  runState?: string | null;
};

export function resolveDocumentKnowledgeNavigation(
  action: DocumentKnowledgeFileAction,
  context: DocumentKnowledgeNavigationContext,
): DocumentKnowledgeNavigation {
  const { documentId, runId = null, runState = null, status = null } = context;
  if (action.kind === "inspect") {
    return { kind: "inspect", href: action.href || "/document-distillation" };
  }
  // `open` covers both a ready document and a terminally failed one — the latter
  // is opened precisely so the user can read the failure, never retried.
  if (action.kind === "open" && documentId) {
    return { kind: "open", documentId };
  }
  if (action.kind === "recover") {
    // Recovery without a document to recover onto is not recovery. Falling back
    // to creation here is how "恢复" quietly creates a second document.
    if (status !== "recoverable_run" || !documentId) {
      return { kind: "inspect", href: "/document-distillation" };
    }
    if (runId && DOCUMENT_KNOWLEDGE_RETRYABLE_RUN_STATES.has(String(runState ?? ""))) {
      // Only the document id is submitted; the backend re-resolves and re-verifies
      // the document's own exact run, so a client can never aim this elsewhere.
      return { kind: "retry_run", documentId };
    }
    if (String(runState ?? "") === DOCUMENT_KNOWLEDGE_NO_RUN_ARTIFACT_STATE) {
      // The one state with nothing to retry: the file-scoped intake rebuilds the
      // 原文 on the document that already exists. The id travels only as the
      // value the response has to come back with.
      return { kind: "recover_file_source", documentId };
    }
    // A run state that claims a retryable run but carries no run id describes a
    // run this client cannot address. Sending it through the file-scoped intake
    // would hand the decision to the backend's own resolution of "what should
    // happen to this file", which is a guess dressed as a recovery.
    return { kind: "inspect", href: "/document-distillation" };
  }
  if (action.kind === "create") {
    return { kind: "create_metadata" };
  }
  // An `open` with nothing to open, or any action kind this mapping does not
  // know: send the user to check rather than guess at creating or recovering.
  return { kind: "inspect", href: "/document-distillation" };
}

export type DocumentSourceRunPending = {
  fileId: string;
  documentId: string;
  runId: string | null;
  jobId: string | null;
  /** ms epoch of the POST that opened this pending window. */
  startedAt: number;
};

export type DocumentSourceRunPendingOutcome =
  | { stop: false }
  | {
      stop: true;
      reason: "ready" | "recoverable" | "terminal" | "identity_changed";
      notice?: string;
    };

export type DocumentKnowledgeRefsProjection = {
  document_knowledge_relationship_status?: string | null;
  document_knowledge_document_id?: string | null;
  document_knowledge_run_id?: string | null;
  document_knowledge_run_state?: string | null;
};

/**
 * Should the page keep waiting for a submitted 原文 recovery?
 *
 * The read-only references projection never reaches Redis, so it reports a
 * genuinely queued run as `recoverable_run/needs_verification`. That is *not* a
 * stop condition and must never trigger a second POST — treating it as one is
 * how one click becomes a stream of duplicate attempts. Waiting ends only on a
 * ready document, a state that offers its own recovery action, a terminal
 * failure, or an identity that no longer matches what was submitted.
 */
export function resolveDocumentSourceRunPendingOutcome(
  pending: Pick<DocumentSourceRunPending, "documentId" | "runId">,
  refs: DocumentKnowledgeRefsProjection | null,
): DocumentSourceRunPendingOutcome {
  if (!refs) {
    return {
      stop: true,
      reason: "identity_changed",
      notice: "无法读取这份文件的关联状态，已停止自动刷新。",
    };
  }
  const status = String(refs.document_knowledge_relationship_status ?? "");
  if (status === "ready") return { stop: true, reason: "ready" };
  if (status === "ambiguous" || status === "identity_unproven") {
    return {
      stop: true,
      reason: "identity_changed",
      notice: "这份文件的文档知识关联已经变化，已停止自动刷新，请重新核对。",
    };
  }
  const documentId = refs.document_knowledge_document_id ?? null;
  if (documentId !== pending.documentId) {
    return {
      stop: true,
      reason: "identity_changed",
      notice: "这份文件的文档知识关联已经变化，已停止自动刷新，请重新核对。",
    };
  }
  const runId = refs.document_knowledge_run_id ?? null;
  if (pending.runId && runId !== pending.runId) {
    // The run we submitted was cleared or replaced by another one. Acting on the
    // new object without the user asking would retry something they never chose.
    return {
      stop: true,
      reason: "identity_changed",
      notice: "这次处理的任务记录已经变化，已停止自动刷新，请重新核对后再恢复。",
    };
  }
  const runState = String(refs.document_knowledge_run_state ?? "");
  if (runState === "terminal_not_recoverable") return { stop: true, reason: "terminal" };
  if (DOCUMENT_KNOWLEDGE_RETRYABLE_RUN_STATES.has(runState) && runState !== "needs_verification") {
    return { stop: true, reason: "recoverable" };
  }
  return { stop: false };
}

/** Frozen client pending-window parameters. */
export const DOCUMENT_SOURCE_RUN_POLL_INTERVAL_MS = 5_000;
export const DOCUMENT_SOURCE_RUN_POLL_DEADLINE_MS = 30 * 60 * 1_000;
export const DOCUMENT_SOURCE_RUN_POLL_MAX_CONSECUTIVE_ERRORS = 3;

/**
 * The one pipeline stage set that means "a worker is still moving this run".
 *
 * Mirrors `ACTIVE_STAGES` in `document_distillation_pipeline.py`. `prepared` is
 * deliberately absent: it means the run is waiting for the *user* to press 开始整理,
 * so polling it would spin forever against a run nothing is advancing.
 */
export const DOCUMENT_DISTILLATION_ACTIVE_STAGES = new Set([
  "queued",
  "parsing",
  "ingestion_gate",
  "unitizing",
  "distilling",
  "reviewer_suggestion",
  "validating",
]);

export function isDocumentDerivationRunActive(
  run: { stage?: string | null } | null | undefined,
): boolean {
  return DOCUMENT_DISTILLATION_ACTIVE_STAGES.has(String(run?.stage || ""));
}

export type DocumentWorkbenchTab =
  | "overview"
  | "coverage"
  | "review"
  | "derived"
  | "feedback"
  | "versions"
  | "legacy";

/**
 * Tabs a normal user navigates by. 原文 is always first and always the default.
 *
 * `coverage`, `versions` and `legacy` are intentionally missing: they still
 * render from their own deep links (existing review evidence and diagnosis rely
 * on that), but the old full-coverage ledger is not a prerequisite of 原文 RAG or
 * of targeted derivation, so it must not sit in the ordinary navigation.
 */
const DOCUMENT_WORKBENCH_TAB_LABELS: Record<DocumentWorkbenchTab, string> = {
  overview: "原文",
  coverage: "原文结构",
  review: "待审核整理",
  derived: "当前整理结果",
  feedback: "问题反馈",
  versions: "发布版本",
  legacy: "旧任务",
};

const DOCUMENT_WORKBENCH_HIDDEN_TABS: DocumentWorkbenchTab[] = ["coverage", "versions", "legacy"];

export function documentWorkbenchTabLabel(tab: DocumentWorkbenchTab): string {
  return DOCUMENT_WORKBENCH_TAB_LABELS[tab];
}

export function getVisibleDocumentWorkbenchTabs(input: {
  hasReviewableDraft?: boolean;
}): DocumentWorkbenchTab[] {
  const tabs: DocumentWorkbenchTab[] = ["overview"];
  if (input.hasReviewableDraft) tabs.push("review");
  // The view itself has a deliberate empty state. Hiding this entry whenever
  // no version exists made “当前整理结果” impossible to find precisely when
  // an author needs to understand what has (not) been published.
  tabs.push("derived");
  tabs.push("feedback");
  return tabs;
}

/**
 * Which tab a URL actually resolves to.
 *
 * A hidden tab stays reachable by link; anything else that is not currently
 * visible — a stale `tab=review` after the draft was published, say — falls back
 * to 原文 rather than rendering a dead page.
 */
export function resolveDocumentWorkbenchTab(
  requested: string | null | undefined,
  visible: DocumentWorkbenchTab[],
): DocumentWorkbenchTab {
  const value = String(requested || "") as DocumentWorkbenchTab;
  if (DOCUMENT_WORKBENCH_HIDDEN_TABS.includes(value)) return value;
  return visible.includes(value) ? value : "overview";
}

/** Next actions on a legacy full run that a user can still execute today. */
const LEGACY_FULL_RUN_ACTIONABLE_NEXT_ACTIONS = new Set([
  "preflight",
  "confirm_scope",
  "start",
  "retry",
  "remediate_coverage",
  "remediate_validation",
]);

/**
 * Whether to surface the secondary “处理旧任务” entry.
 *
 * Only a selected `legacy_full` run that still has something to execute earns
 * it. A source-first document has no such run, so it never sees the entry.
 */
export function shouldOfferLegacyFullRunEntry(
  run: { run_kind?: string | null; next_action?: string | null } | null | undefined,
): boolean {
  if (!run || String(run.run_kind || "") !== "legacy_full") return false;
  return LEGACY_FULL_RUN_ACTIONABLE_NEXT_ACTIONS.has(String(run.next_action || ""));
}

/**
 * 文档知识任务 tabs.
 *
 * These replace the old document-list filters (全部/整理中/待审核/已保存/需处理).
 * That set described *documents* and included 已保存 — a completed state that has
 * no place in a queue of unfinished work. A saved target now leaves the queue
 * entirely and is found in 资料库 instead.
 */
export type DocumentKnowledgeTaskTabValue = "running" | "review" | "attention";

export const DOCUMENT_KNOWLEDGE_TASK_TABS: Array<[DocumentKnowledgeTaskTabValue, string]> = [
  ["running", "进行中"],
  ["review", "等待审核"],
  ["attention", "需要处理"],
];

const DOCUMENT_KNOWLEDGE_TASK_TAB_VALUES = new Set<string>(
  DOCUMENT_KNOWLEDGE_TASK_TABS.map(([value]) => value),
);

/**
 * Resolve a URL tab value.
 *
 * The old contract used `?filter=running`; that value maps onto the running tab
 * so an existing 资料库 activity link keeps working. Anything unknown — including
 * the retired `all`/`saved` filters — falls back to 进行中 rather than rendering
 * an empty table with no tab selected.
 */
export function parseDocumentKnowledgeTaskTab(
  value: string | null | undefined,
): DocumentKnowledgeTaskTabValue {
  const normalized = String(value || "").trim();
  if (DOCUMENT_KNOWLEDGE_TASK_TAB_VALUES.has(normalized)) {
    return normalized as DocumentKnowledgeTaskTabValue;
  }
  return "running";
}

type TaskListItem = {
  queue_tab?: string | null;
  updated_at?: string | null;
  run_id?: string | null;
};

/** Rows of one tab, newest first. Ordering is stable so a silent poll cannot
 *  reshuffle the table under the user's cursor. */
export function tasksForTab<T extends TaskListItem>(
  tasks: T[],
  tab: DocumentKnowledgeTaskTabValue,
): T[] {
  return tasks
    .filter((task) => String(task.queue_tab || "") === tab)
    .sort((left, right) => {
      const leftTime = Date.parse(String(left.updated_at || "")) || 0;
      const rightTime = Date.parse(String(right.updated_at || "")) || 0;
      if (leftTime !== rightTime) return rightTime - leftTime;
      return String(left.run_id || "").localeCompare(String(right.run_id || ""));
    });
}

/**
 * The tab a count of `total_count` may land on.
 *
 * The chip counts *all* unfinished tasks, so sending every click to 进行中 shows
 * an empty table whenever the outstanding work is review or attention. Pick the
 * first tab that actually has rows, in the order a person would work them.
 */
export function landingTabForCounts(
  counts:
    | { running_count?: number; review_pending_count?: number; attention_count?: number }
    | null
    | undefined,
): DocumentKnowledgeTaskTabValue {
  if (Number(counts?.running_count || 0) > 0) return "running";
  if (Number(counts?.review_pending_count || 0) > 0) return "review";
  if (Number(counts?.attention_count || 0) > 0) return "attention";
  return "running";
}

/**
 * Whether background polling has anything to watch on the visible tab.
 *
 * Only 进行中 advances on its own; 等待审核 and 需要处理 wait for a person, so
 * polling them would spin against work nothing is moving.
 */
export function hasPollableDocumentKnowledgeTasks(
  tasks: TaskListItem[],
  tab: DocumentKnowledgeTaskTabValue,
): boolean {
  if (tab !== "running") return false;
  return tasks.some((task) => String(task.queue_tab || "") === "running");
}

/**
 * A task's stable identity across silent refreshes.
 *
 * `run_id` alone is not enough: a 原文 task may have no run at all (a document
 * bound by a parse row, or one whose manifest is gone), and every such task would
 * then share the key `null` and select each other. `task_kind` is part of the key
 * because one document can hold a 原文 task *and* a target task simultaneously.
 */
export function documentKnowledgeTaskKey(
  task: { task_kind?: string | null; run_id?: string | null; document_id?: string | null } | null | undefined,
): string {
  if (!task) return "";
  const kind = String(task.task_kind || "");
  const runId = String(task.run_id || "").trim();
  return runId ? `${kind}:run:${runId}` : `${kind}:document:${String(task.document_id || "")}`;
}

/** Page sizes offered by the task table. Real options, not decoration. */
export const DOCUMENT_KNOWLEDGE_TASK_PAGE_SIZES = [20, 50, 100] as const;
export const DOCUMENT_KNOWLEDGE_TASK_DEFAULT_PAGE_SIZE = 20;

export function documentKnowledgeTaskPageCount(total: number, pageSize: number): number {
  const size = Math.max(1, Number(pageSize) || DOCUMENT_KNOWLEDGE_TASK_DEFAULT_PAGE_SIZE);
  return Math.max(1, Math.ceil(Math.max(0, Number(total) || 0) / size));
}

/**
 * Keep a page number inside the table that exists *now*.
 *
 * A silent refresh can finish tasks. Without clamping, the user is left staring
 * at page 3 of a two-page table and concludes the queue is empty.
 */
export function clampDocumentKnowledgeTaskPage(page: number, total: number, pageSize: number): number {
  const maxPage = documentKnowledgeTaskPageCount(total, pageSize);
  return Math.min(Math.max(1, Math.floor(Number(page) || 1)), maxPage);
}

/** Which page the given task currently sits on, or `null` if it is gone. */
export function documentKnowledgeTaskPageOf<T extends { task_kind?: string | null; run_id?: string | null; document_id?: string | null }>(
  tasks: T[],
  key: string,
  pageSize: number,
): number | null {
  if (!key) return null;
  const index = tasks.findIndex((task) => documentKnowledgeTaskKey(task) === key);
  if (index < 0) return null;
  const size = Math.max(1, Number(pageSize) || DOCUMENT_KNOWLEDGE_TASK_DEFAULT_PAGE_SIZE);
  return Math.floor(index / size) + 1;
}

export type DocumentKnowledgeTaskStageState = "done" | "current" | "waiting";

export type DocumentKnowledgeTaskStage = {
  key: string;
  label: string;
  state: DocumentKnowledgeTaskStageState;
  /** Only ever set for 已创建, and only from a real creation time. */
  timestamp?: string | null;
};

/**
 * Per-task-kind stage models.
 *
 * Deliberately two lists, not one pipeline. The production contract has two
 * independent kinds of work (`task_kind=source|target`); splicing them into a
 * single 已创建 → 解析 → 生成 → 审核 → 保存 line would render a run record that
 * does not exist, and would imply a 原文 task is on its way to producing a target.
 */
const SOURCE_TASK_STAGES: Array<[string, string]> = [
  ["created", "已创建"],
  ["parse", "解析原文"],
  ["index", "建立切片索引"],
  ["ready", "原文可用"],
];

const TARGET_TASK_STAGES: Array<[string, string]> = [
  ["created", "已创建"],
  ["scope", "定位范围"],
  ["candidates", "生成候选结果"],
  ["review", "等待审核"],
  ["saved", "独立保存"],
];

/** Which stage index a task currently occupies, from its own real state. */
function currentSourceStageIndex(task: { stage?: string | null; queue_reason?: string | null }): number {
  const stage = String(task.stage || "");
  const reason = String(task.queue_reason || "");
  if (reason === "document_source_index_unavailable" || stage === "source_index_failed") return 2;
  if (stage === "source_ready") return 2;
  if (stage === "prepared" || stage === "queued" || stage === "parsing") return 1;
  // A published version that stopped being consumable leaves the source run at
  // 原文可用 while chat still refuses: the work sits at the last stage.
  return reason && reason !== "source_building" ? 3 : 1;
}

function currentTargetStageIndex(task: { stage?: string | null; queue_reason?: string | null }): number {
  const stage = String(task.stage || "");
  const reason = String(task.queue_reason || "");
  if (reason === "review_pending" || stage === "awaiting_human_review" || stage === "staging_ready") return 3;
  if (stage === "prepared" || reason === "prepared") return 1;
  if (stage === "unitizing" || stage === "ingestion_gate" || stage === "queued") return 1;
  if (stage === "distilling" || stage === "reviewer_suggestion" || stage === "validating" || stage === "parsing") return 2;
  return 2;
}

export function documentKnowledgeTaskStages(
  task: {
    task_kind?: string | null;
    stage?: string | null;
    queue_reason?: string | null;
    queue_tab?: string | null;
    created_at?: string | null;
  } | null | undefined,
): DocumentKnowledgeTaskStage[] {
  if (!task) return [];
  const isSource = String(task.task_kind || "") === "source";
  const model = isSource ? SOURCE_TASK_STAGES : TARGET_TASK_STAGES;
  const currentIndex = isSource ? currentSourceStageIndex(task) : currentTargetStageIndex(task);
  return model.map(([key, label], index) => ({
    key,
    label,
    state: index < currentIndex ? "done" : index === currentIndex ? "current" : "waiting",
    // 已创建 is the only stage with a recorded time. Stamping the others with
    // `updated_at` would invent per-stage events the pipeline never wrote.
    timestamp: key === "created" ? task.created_at ?? null : null,
  }));
}

/** The action label a task's tab implies. */
export function documentKnowledgeTaskActionLabel(tab: string | null | undefined): string {
  if (tab === "review") return "打开审核";
  if (tab === "attention") return "处理";
  return "查看进度";
}

/** Progress copy for one derivation run, from real counters only. */
export function formatDocumentDerivationProgress(
  run: { completed_units?: number | null; total_units?: number | null; progress_percent?: number | null } | null | undefined,
): string {
  if (!run) return "";
  const total = Number(run.total_units || 0);
  if (total > 0) return `已完成 ${Number(run.completed_units || 0)}/${total} 个原文单元`;
  const percent = Number(run.progress_percent || 0);
  return percent > 0 ? `已完成 ${percent}%` : "";
}

export function buildDocumentWorkbenchDocumentUrl(
  documentId: string,
  source: DocumentWorkbenchEntry,
  extra?: Record<string, string | undefined>,
): string {
  const query = new URLSearchParams();
  query.set("entry", source.entry);
  if (source.entry === "library" && source.libraryFileId) {
    query.set("library_file_id", source.libraryFileId);
  }
  for (const [key, value] of Object.entries(extra || {})) {
    if (value !== undefined && value !== "") query.set(key, value);
  }
  return `/document-distillation/documents/${encodeURIComponent(documentId)}?${query.toString()}`;
}
