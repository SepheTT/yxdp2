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

export function getDocumentKnowledgeFileAction(input: {
  status: DocumentKnowledgeRelationshipStatus;
  runState?: string | null;
  sourceFileAvailable?: boolean;
  availability?: DocumentAvailabilityState | string | null;
}): DocumentKnowledgeFileAction {
  const {
    status,
    runState = null,
    sourceFileAvailable = true,
    availability = null,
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
    case "ready":
      return { label: "打开文档知识", kind: "open", disabled: false };
    case "active_run":
      return { label: "查看文档知识处理进度", kind: "open", disabled: false };
    case "recoverable_run":
      if (runState === "terminal_not_recoverable") {
        return {
          label: "查看文档知识失败原因",
          kind: "open",
          disabled: false,
          hint: "上一次处理已失败且不能直接重试，请在文档详情中查看原因。",
        };
      }
      return {
        label: "恢复文档知识处理",
        kind: "recover",
        disabled: false,
        hint: "上一次处理没有完成，将继续使用同一份文档知识，不会新建。",
      };
    case "identity_only_orphan":
      return {
        label: "恢复文档知识",
        kind: "recover",
        disabled: false,
        hint: "已存在同一份文档知识但缺少处理记录，将在原文档上重新解析。",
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
 * reading "恢复文档知识处理" has to reach the intake endpoint and re-enqueue.
 * Routing recovery straight to the document page would leave the run stalled
 * while telling the user it was being recovered.
 */
export type DocumentKnowledgeNavigation =
  | { kind: "open"; documentId: string }
  | { kind: "intake" }
  | { kind: "inspect"; href: string };

export function resolveDocumentKnowledgeNavigation(
  action: DocumentKnowledgeFileAction,
  documentId: string | null,
): DocumentKnowledgeNavigation {
  if (action.kind === "inspect") {
    return { kind: "inspect", href: action.href || "/document-distillation" };
  }
  // `open` covers both a ready document and a terminally failed one — the latter
  // is opened precisely so the user can read the failure, never retried.
  if (action.kind === "open" && documentId) {
    return { kind: "open", documentId };
  }
  // create, recover, orphan recovery, and any open with nothing to open:
  // all of these go through intake, which owns document/run creation and the
  // idempotent re-enqueue.
  return { kind: "intake" };
}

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
 * 全部 / 整理中 / 待审核 / 已保存 / 需处理.
 *
 * The old `feedback` chip is folded into 需处理: open feedback is something to
 * handle, not a separate inbox, and the overview must not become a task centre.
 * Its URL still resolves (see `parseDocumentWorkspaceListFilter`).
 */
export type DocumentWorkspaceListFilter = "all" | "running" | "review" | "saved" | "attention";

export const DOCUMENT_WORKSPACE_LIST_FILTERS: Array<[DocumentWorkspaceListFilter, string]> = [
  ["all", "全部"],
  ["running", "整理中"],
  ["review", "待审核"],
  ["saved", "已保存"],
  ["attention", "需处理"],
];

const DOCUMENT_WORKSPACE_LIST_FILTER_VALUES = new Set<string>(
  DOCUMENT_WORKSPACE_LIST_FILTERS.map(([value]) => value),
);

/**
 * Resolve a URL `filter` value. `feedback` is the pre-convergence name for
 * 需处理, so an old link keeps working; anything unknown falls back to 全部
 * rather than rendering an empty list with a chip nobody selected.
 */
export function parseDocumentWorkspaceListFilter(
  value: string | null | undefined,
): DocumentWorkspaceListFilter {
  const normalized = String(value || "").trim();
  if (normalized === "feedback") return "attention";
  return DOCUMENT_WORKSPACE_LIST_FILTER_VALUES.has(normalized)
    ? (normalized as DocumentWorkspaceListFilter)
    : "all";
}

/**
 * The target counts a row is filtered by. Required, not optional: an optional
 * shape reads as zero the moment a caller forgets it, which is how a document
 * with three running targets reported "未创建".
 */
export type DocumentWorkspaceListTargetSummary = {
  running_count: number;
  prepared_count: number;
  review_pending_count: number;
  saved_count: number;
  stale_count: number;
  failed_count: number;
};

type WorkspaceListItem = {
  target_summary: DocumentWorkspaceListTargetSummary;
  open_feedback_count?: number | null;
  source_status?: string | null;
  active_run?: { status?: string | null; needs_attention?: boolean | null } | null;
  updated_at?: string | null;
};

/**
 * Filtering runs on structured counts, never on the Chinese `current_task` text.
 *
 * `current_task` is display copy; matching on it makes a filter break the moment
 * a label is reworded.
 */
export function matchesDocumentWorkspaceListFilter(
  item: WorkspaceListItem,
  filter: DocumentWorkspaceListFilter,
): boolean {
  const targets = item.target_summary;
  switch (filter) {
    // 整理中 means a worker is advancing something. `prepared_count` is only an
    // inline "待开始" note: a scoped draft nobody started is not in progress.
    case "running":
      return Number(targets.running_count) > 0;
    case "review":
      return Number(targets.review_pending_count) > 0;
    case "saved":
      return Number(targets.saved_count) > 0;
    case "attention":
      return (
        Number(targets.failed_count) > 0
        || Number(targets.stale_count) > 0
        || Number(item.open_feedback_count || 0) > 0
        || String(item.source_status || "") === "failed"
        || Boolean(item.active_run?.needs_attention)
        || String(item.active_run?.status || "") === "failed"
      );
    case "all":
    default:
      return true;
  }
}

export function countDocumentWorkspaceListFilters<T extends WorkspaceListItem>(
  items: T[],
): Record<DocumentWorkspaceListFilter, number> {
  const counts = { all: 0, running: 0, review: 0, saved: 0, attention: 0 };
  for (const [filter] of DOCUMENT_WORKSPACE_LIST_FILTERS) {
    counts[filter] = items.filter((item) => matchesDocumentWorkspaceListFilter(item, filter)).length;
  }
  return counts;
}

/**
 * Whether background polling has anything to watch.
 *
 * Only `running_count`: a `prepared` target waits for a person, so polling it
 * would spin forever against work nothing is advancing.
 */
export function hasRunningDocumentTargets(items: WorkspaceListItem[]): boolean {
  return items.some((item) => Number(item.target_summary.running_count) > 0);
}

/** "1 个进行中 · 2 个已保存" — the row's 整理状态 column, from real counts only. */
export function formatDocumentTargetSummary(targets: DocumentWorkspaceListTargetSummary): string {
  const parts: Array<string> = [];
  if (Number(targets.running_count) > 0) parts.push(`${targets.running_count} 个进行中`);
  if (Number(targets.prepared_count) > 0) parts.push(`${targets.prepared_count} 个待开始`);
  if (Number(targets.review_pending_count) > 0) parts.push(`${targets.review_pending_count} 个待审核`);
  if (Number(targets.saved_count) > 0) parts.push(`${targets.saved_count} 个已保存`);
  if (Number(targets.failed_count) > 0) parts.push(`${targets.failed_count} 个失败`);
  if (Number(targets.stale_count) > 0) parts.push(`${targets.stale_count} 个原文已变化`);
  return parts.length ? parts.join(" · ") : "尚未创建整理目标";
}

export function sortDocumentWorkspaceListByUpdatedAt<T extends WorkspaceListItem>(items: T[]): T[] {
  return [...items].sort((left, right) => {
    const leftTime = Date.parse(String(left.updated_at || "")) || 0;
    const rightTime = Date.parse(String(right.updated_at || "")) || 0;
    return rightTime - leftTime;
  });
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
