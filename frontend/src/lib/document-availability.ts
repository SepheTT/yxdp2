/**
 * One place that turns a document's ingest state into what the UI shows.
 *
 * The rules this file exists to hold (Phase 6 of the Document IR convergence):
 *
 * 1. Availability comes from `availability_state` + `ingest_warning_codes`, never
 *    from re-reading `index_status`. `index_status='success'` deliberately still
 *    covers `ready_with_warnings`, because every existing readiness and recall
 *    consumer keys on that value — so deriving "ready" from it would erase the
 *    warning, and writing a display word into it would hide usable documents.
 * 2. `deferred` is its own bucket. It is not "processing": nothing is queued and
 *    nothing will happen until an operator resumes ingest. Counting it as
 *    processing makes a paused deployment look like a stuck one.
 * 3. The raw `ingest_deferred` value is an internal token and is never rendered.
 */

export type DocumentAvailabilityState =
  | "processing"
  | "ready"
  | "ready_with_warnings"
  | "deferred"
  | "failed";

export const INDEX_STATUS_INGEST_DEFERRED = "ingest_deferred";

/** Warning codes the backend may attach to a served document. */
export const WARNING_LABELS: Record<string, string> = {
  ocr_not_authorized: "未授权外部 OCR，表格结构不可用/未验证",
  table_structure_unverified: "表格结构未验证",
  graph_failed: "关系图谱构建失败，已回退为普通检索",
  latest_request_failed: "最新一次处理失败，当前仍使用上一可用版本",
  coverage_degraded: "正文覆盖不完整",
  table_pages_excluded: "文档已可用，AI将跳过表格校验失败页面；相关回答可能不完整",
  program_recognized_unreviewed: "文档已可检索；内容据原件整理，使用时请对照原文。",
  figure_structure_unverified: "图片里的内容未逐项核对",
  invalid_table_units_excluded: "部分表格结构损坏，已保留同页正文及其他表格；原始识别结果仍可核对",
};

export type DocumentParseProgress = {
  total_pages: number;
  processed_pages: number;
  recognized_pages: number;
  failed_pages: number;
};

export type DocumentIngestLike = {
  parse_progress?: DocumentParseProgress | null;
  availability_state?: DocumentAvailabilityState | string | null;
  ingest_warning_codes?: string[] | null;
  excluded_page_numbers?: number[] | null;
  index_status?: string | null;
  parse_status?: string | null;
  is_searchable?: boolean | null;
  active_parse_run_id?: string | null;
  latest_parse_run_id?: string | null;
  has_newer_attempt?: boolean | null;
  /** Most recent ingest request's failure code, batch-looked-up by doc_id. */
  latest_ingest_failure_code?: string | null;
  latest_ingest_request_status?: string | null;
  latest_ingest_stage?: string | null;
  parse_strategy?: string | null;
  /** Optional source-QA summary when the library file carries one. */
  document_source_qa_summary?: {
    state?: string | null;
    reason?: string | null;
  } | null;
};

/**
 * A verified run whose activation is blocked purely by deployment config
 * (unified ingest mode / OCR policy), not by any parse or verification
 * failure. Section 3.3 of the dual-ingest plan: these two reasons must read
 * as "already verified, waiting to be turned on" — never as "processing" and
 * never as a generic failure.
 */
export const ACTIVATION_BLOCKED_FAILURE_CODES = [
  "shadow_mode_no_activation",
  "ocr_policy_not_configured",
] as const;

export function isActivationBlockedDeferred(
  doc: DocumentIngestLike | null | undefined,
): boolean {
  if (resolveAvailabilityState(doc) !== "deferred") return false;
  const code = String(doc?.latest_ingest_failure_code ?? "").trim();
  return (ACTIVATION_BLOCKED_FAILURE_CODES as readonly string[]).includes(code);
}

export function activationBlockedReasonLabel(
  code: string | null | undefined,
): string {
  switch (code) {
    case "shadow_mode_no_activation":
      return "已验证，等待启用（统一入库模式为影子模式，需管理员在平台设置中启用）";
    case "ocr_policy_not_configured":
      return "已验证，等待启用（需管理员保存 MinerU OCR 授权策略后生效）";
    default:
      return "已验证，等待启用";
  }
}

const KNOWN_STATES: DocumentAvailabilityState[] = [
  "processing",
  "ready",
  "ready_with_warnings",
  "deferred",
  "failed",
];

/**
 * Resolve availability, falling back to the pre-convergence fields only for
 * documents that predate `availability_state`.
 */
export function resolveAvailabilityState(
  doc: DocumentIngestLike | null | undefined,
): DocumentAvailabilityState {
  const explicit = String(doc?.availability_state ?? "").trim();
  if ((KNOWN_STATES as string[]).includes(explicit)) {
    return explicit as DocumentAvailabilityState;
  }
  // Legacy rows: the deferred token is the one `index_status` value that is
  // unambiguous, so it is honoured before any other inference.
  const indexStatus = String(doc?.index_status ?? "").trim();
  if (indexStatus === INDEX_STATUS_INGEST_DEFERRED) return "deferred";
  if (indexStatus === "failed") return "failed";
  if (indexStatus === "success" || doc?.is_searchable) return "ready";
  if (indexStatus === "" && !doc?.parse_status) return "processing";
  return "processing";
}

export function warningCodes(doc: DocumentIngestLike | null | undefined): string[] {
  const codes = doc?.ingest_warning_codes;
  return Array.isArray(codes) ? codes.filter((code) => Boolean(String(code ?? "").trim())) : [];
}

export function warningMessages(doc: DocumentIngestLike | null | undefined): string[] {
  return warningCodes(doc).map((code) => {
    if (code === "table_pages_excluded") {
      const pages = Array.isArray(doc?.excluded_page_numbers)
        ? doc.excluded_page_numbers.filter((page) => Number.isInteger(page) && page > 0)
        : [];
      const suffix = pages.length > 0 ? `（已排除第${pages.join("、")}页）` : "";
      return `${WARNING_LABELS[code]}${suffix}`;
    }
    return WARNING_LABELS[code] ?? code;
  });
}

/** True when a newer attempt exists that is not the served version. */
export function hasNewerFailedAttempt(doc: DocumentIngestLike | null | undefined): boolean {
  if (doc?.has_newer_attempt != null) return Boolean(doc.has_newer_attempt);
  const latest = String(doc?.latest_parse_run_id ?? "").trim();
  const active = String(doc?.active_parse_run_id ?? "").trim();
  return Boolean(latest && latest !== active);
}

/**
 * Plain-word availability, shared by 资料库, /kb and the authoring pickers so a
 * document never reads one way in the list and another in its detail.
 */
export const PARTIAL_QA_LABEL = "可以问答 · 部分内容待核对";
export const PARTIAL_QA_EXPLANATION =
  "正文都能问到，但有部分内容（如表格）识别没把握，回答引用到时请对照原文。";

/**
 * Warnings that hold for almost every document and change nothing about the
 * answer: machine recognition nobody has reviewed yet, figures whose structure
 * was not checked, a knowledge graph that fell back to plain retrieval. Shown
 * in the detail, never as the row's caution — on the middle machine they were
 * on 1047 of 1060 documents and painted every row yellow. Any other or unknown
 * code still reads as 部分内容待核对.
 */
const INFORMATIONAL_WARNING_CODES = new Set([
  "program_recognized_unreviewed",
  "figure_structure_unverified",
  "graph_failed",
]);

/** True when a usable document carries a warning a reader should act on. */
export function hasActionableWarning(doc: DocumentIngestLike | null | undefined): boolean {
  if (resolveAvailabilityState(doc) !== "ready_with_warnings") return false;
  const codes = warningCodes(doc);
  return codes.length === 0 || codes.some((code) => !INFORMATIONAL_WARNING_CODES.has(code));
}

/** The reasons behind 部分内容待核对, in words, without the routine ones. */
export function actionableWarningMessages(doc: DocumentIngestLike | null | undefined): string[] {
  const codes = warningCodes(doc).filter((code) => !INFORMATIONAL_WARNING_CODES.has(code));
  return warningMessages({ ...doc, ingest_warning_codes: codes });
}

export type AvailabilityBadge = {
  state: DocumentAvailabilityState;
  label: string;
  tone: "ready" | "warning" | "deferred" | "failed" | "processing";
};

export function availabilityBadge(
  doc: DocumentIngestLike | null | undefined,
): AvailabilityBadge {
  const state = resolveAvailabilityState(doc);
  switch (state) {
    case "ready":
      return { state, label: "可以问答", tone: "ready" };
    case "ready_with_warnings":
      return hasActionableWarning(doc)
        ? { state, label: PARTIAL_QA_LABEL, tone: "warning" }
        : { state, label: "可以问答", tone: "ready" };
    case "deferred":
      if (isActivationBlockedDeferred(doc)) {
        // Verified and waiting on an operator to flip a config switch — not
        // "processing" and not a generic pause.
        return { state, label: "已验证，等待启用", tone: "deferred" };
      }
      // Never "可以问答" and never "正在处理": nothing is queued.
      return { state, label: "索引暂缓", tone: "deferred" };
    case "failed":
      return { state, label: "处理失败", tone: "failed" };
    default:
      return { state, label: "正在处理", tone: "processing" };
  }
}

/**
 * Refine the broad processing bucket with the canonical ingest ledger. The
 * stage is display-only: terminal safety and readiness still come exclusively
 * from `availability_state` via `availabilityBadge()`.
 */
export function ingestStageBadge(
  doc: DocumentIngestLike | null | undefined,
): AvailabilityBadge {
  const availability = availabilityBadge(doc);
  const requestStatus = String(doc?.latest_ingest_request_status ?? "").trim();
  const stage = String(doc?.latest_ingest_stage ?? "").trim();
  const parsing = requestStatus === "running" && (!stage || stage === "request_created");
  if (parsing) {
    const progress = doc?.parse_progress;
    if (progress && Number.isInteger(progress.total_pages) && progress.total_pages > 0
      && Number.isInteger(progress.recognized_pages) && progress.recognized_pages >= 0
      && progress.recognized_pages <= progress.total_pages) {
      return { state: "processing", tone: "processing",
        label: `已识别 ${progress.recognized_pages}/${progress.total_pages} 页` };
    }
    return { state: "processing", tone: "processing", label: "OCR / 解析中" };
  }
  if (availability.state !== "processing") return availability;
  if (!stage || stage === "request_created") {
    return {
      ...availability,
      label: requestStatus === "running" ? "OCR / 解析中" : "等待后台处理",
    };
  }
  if (stage === "parser_completed") {
    return { ...availability, label: "文档结构化中" };
  }
  if (stage === "ir_persisted" || stage === "local_projected") {
    return { ...availability, label: "切片 / 索引中" };
  }
  if (stage === "pg_staged" || stage === "qdrant_staged" || stage === "graph_staged") {
    return { ...availability, label: "索引校验中" };
  }
  if (stage === "verified") {
    return { ...availability, label: "校验完成，正在启用" };
  }
  return availability;
}

/**
 * A document can be asked questions only when a verified projection is actually
 * being served. `processing` and `deferred` have nothing to answer from, and a
 * `failed` document has no active version at all.
 */
export function canQueryDocument(doc: DocumentIngestLike | null | undefined): boolean {
  const state = resolveAvailabilityState(doc);
  return state === "ready" || state === "ready_with_warnings";
}

/**
 * Reprocess/rebuild are disabled while deferred: creating a request is exactly
 * what the paused mode exists to prevent, so offering the button would either
 * fail or quietly bypass the rollback gate.
 */
export function canReprocessDocument(doc: DocumentIngestLike | null | undefined): boolean {
  const state = resolveAvailabilityState(doc);
  return state !== "deferred" && state !== "processing";
}

/**
 * "使用 MinerU 精确重建" is a narrow, explicit exception to the rules above:
 * it is the only reprocess path allowed on a document that is deferred for
 * one of the activation-blocked reasons (plan §3.3/C.4), and it never
 * silently upgrades a PyMuPDF/generic-OCR version — the caller must already
 * know MinerU readiness (adapter/policy/mode) is satisfied before offering
 * this control, and the document must actually be a library PDF.
 */
export function canRebuildWithMinerU(
  doc: DocumentIngestLike | null | undefined,
  opts: { isLibraryPdf: boolean; readinessSatisfied: boolean },
): boolean {
  if (!opts.isLibraryPdf || !opts.readinessSatisfied) return false;
  if (String(doc?.parse_strategy ?? "") === "mineru_table_first") return false;
  const state = resolveAvailabilityState(doc);
  if (state === "processing") return false;
  if (state === "deferred") return isActivationBlockedDeferred(doc);
  return true;
}

/** The five buckets the KB admin page counts documents into. */
export type AvailabilityBucket = "ready" | "warning" | "processing" | "deferred" | "failed";

export function availabilityBucket(
  doc: DocumentIngestLike | null | undefined,
): AvailabilityBucket {
  const state = resolveAvailabilityState(doc);
  if (state === "ready") return "ready";
  if (state === "ready_with_warnings") return hasActionableWarning(doc) ? "warning" : "ready";
  if (state === "deferred") return "deferred";
  if (state === "failed") return "failed";
  return "processing";
}

export function countByAvailability(
  docs: readonly DocumentIngestLike[],
): Record<AvailabilityBucket, number> {
  const counts: Record<AvailabilityBucket, number> = {
    ready: 0,
    warning: 0,
    processing: 0,
    deferred: 0,
    failed: 0,
  };
  for (const doc of docs) counts[availabilityBucket(doc)] += 1;
  return counts;
}

/**
 * 资料详情里的四步处理进度（上传 → 解析 → 建立检索 → 可以问答）。
 * 只用于展示，不改变任何“能否问答”的判定；判定仍以 availability 与原文问答摘要为准。
 */
export type DocumentProcessingStepId = "upload" | "parse" | "index" | "qa";
export type DocumentProcessingStepStatus = "done" | "active" | "pending" | "failed" | "paused";

export type DocumentProcessingStep = {
  id: DocumentProcessingStepId;
  label: string;
  status: DocumentProcessingStepStatus;
  statusLabel: string;
};

const PROCESSING_STEP_STATUS_LABEL: Record<DocumentProcessingStepStatus, string> = {
  done: "已完成",
  active: "进行中",
  failed: "失败",
  pending: "未开始",
  paused: "暂缓",
};

const PARSE_ACTIVE_STAGES = new Set(["", "request_created", "parser_completed"]);

function failureLooksLikeIndexStage(doc: DocumentIngestLike): boolean {
  const code = String(doc.latest_ingest_failure_code ?? "").toUpperCase();
  if (code.includes("EMBEDDING") || code.includes("VECTOR") || code.includes("QDRANT")) return true;
  return String(doc.document_source_qa_summary?.reason ?? "").trim() === "active_projection_unavailable";
}

function indexSucceeded(doc: DocumentIngestLike): boolean {
  const state = resolveAvailabilityState(doc);
  if (state === "ready" || state === "ready_with_warnings") return true;
  if (doc.is_searchable) return true;
  return String(doc.index_status ?? "").trim() === "success";
}

export function resolveDocumentProcessingSteps(
  doc: DocumentIngestLike | null | undefined,
): DocumentProcessingStep[] | null {
  if (!doc) return null;
  const availability = resolveAvailabilityState(doc);
  const rawParse = String(doc.parse_status ?? "").trim();
  const indexStageFailed = failureLooksLikeIndexStage(doc);
  const parseOk = rawParse === "success" || rawParse === "partial" || indexStageFailed;
  const parseBad = !indexStageFailed && rawParse === "failed";
  const overallFailed = availability === "failed";
  const deferred = availability === "deferred";

  let parseStatus: DocumentProcessingStepStatus;
  if (parseOk) parseStatus = "done";
  else if (parseBad || overallFailed) parseStatus = "failed";
  else if (availability === "processing") parseStatus = "active";
  else parseStatus = "pending";

  let indexStatus: DocumentProcessingStepStatus;
  if (parseStatus !== "done") indexStatus = "pending";
  else if (indexSucceeded(doc)) indexStatus = "done";
  else if (deferred) indexStatus = "paused";
  else if (
    overallFailed
    // 新一次处理进行中时，上一次留下的失败字段不能把进度卡在“建立检索失败”。
    || (availability !== "processing" && (indexStageFailed || String(doc.index_status ?? "").trim() === "failed"))
  ) indexStatus = "failed";
  else if (availability === "processing") {
    const stage = String(doc.latest_ingest_stage ?? "").trim();
    const requestStatus = String(doc.latest_ingest_request_status ?? "").trim();
    const parsing = (requestStatus === "running" || requestStatus === "queued") && PARSE_ACTIVE_STAGES.has(stage)
      && rawParse !== "success" && rawParse !== "partial";
    indexStatus = parsing ? "pending" : "active";
  } else indexStatus = "pending";

  let qaStatus: DocumentProcessingStepStatus;
  if (indexStatus === "done" && (availability === "ready" || availability === "ready_with_warnings")) qaStatus = "done";
  else if (indexStatus === "paused" || deferred) qaStatus = "paused";
  else if (indexStatus === "done" && availability === "processing") qaStatus = "active";
  else qaStatus = "pending";

  // 与状态卡同源：原文问答摘要说可问时全部完成；说失败时按原因对齐到对应步骤。
  const summaryState = String(doc.document_source_qa_summary?.state ?? "").trim();
  const summaryReason = String(doc.document_source_qa_summary?.reason ?? "").trim();
  if (summaryState === "available" || summaryState === "available_with_limits") {
    parseStatus = "done";
    indexStatus = "done";
    qaStatus = "done";
  } else if (summaryState === "processing") {
    if (qaStatus === "done") qaStatus = "active";
  } else if (summaryState === "failed") {
    if (summaryReason === "active_projection_unavailable") {
      if (parseStatus !== "failed") parseStatus = "done";
      indexStatus = "failed";
      qaStatus = "pending";
    } else if (summaryReason === "parse_not_complete") {
      parseStatus = "failed";
      indexStatus = "pending";
      qaStatus = "pending";
    } else if (summaryReason !== "document_not_readable" && qaStatus === "done") {
      qaStatus = "failed";
    }
  }

  return ([
    { id: "upload", label: "上传", status: "done" },
    { id: "parse", label: "解析", status: parseStatus },
    { id: "index", label: "建立检索", status: indexStatus },
    { id: "qa", label: "可以问答", status: qaStatus },
  ] as const).map((step) => ({ ...step, statusLabel: PROCESSING_STEP_STATUS_LABEL[step.status] }));
}
