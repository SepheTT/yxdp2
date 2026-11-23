/**
 * 资料库「文档知识」列的唯一状态判据。
 *
 * The column shows two independent facts on two lines, and the whole point of
 * this module is that neither line is ever guessed by a component:
 *
 * * line 1 is 原文 availability, which the *file list* already resolved
 *   server-side (`document_knowledge_summary.availability`);
 * * line 2 is target work, which only the admin `library-projection` knows.
 *
 * A document can be 原文-answerable *and* hold running, failed or unreviewed
 * targets at the same time. Line 1 must therefore never be downgraded because
 * line 2 is busy — doing so is exactly how a perfectly answerable document
 * stopped offering 问答 while one of its targets was being generated.
 *
 * Two more states exist only because the two lines arrive in two requests:
 * while the projection is in flight line 2 is a fixed-height skeleton (never a
 * premature "未整理"), and when it fails line 2 says so instead of silently
 * reading as "no targets".
 */
import type {
  DocumentKnowledgeAvailability,
  DocumentKnowledgeTask,
  DocumentSourceQaState,
  LibraryDocumentProjection,
} from "@/lib/api";
import { documentKnowledgeQueueReasonLabel } from "@/lib/document-distillation-workbench";
import {
  PARTIAL_QA_LABEL,
  hasActionableWarning,
  ingestStageBadge,
  type DocumentIngestLike,
} from "@/lib/document-availability";

export type LibraryDocumentKnowledgePrimaryTone = "none" | "building" | "failed" | "available" | "limited";

export type LibraryDocumentKnowledgeSecondary =
  /** Nothing to say — 未建立, or a viewer who never receives a projection. */
  | { kind: "empty" }
  /** The projection is still loading. Fixed height, no claim about targets. */
  | { kind: "skeleton" }
  /** The projection could not be read for this row. */
  | { kind: "unavailable"; label: string }
  | { kind: "text"; label: string; progressPercent: number | null };

export type LibraryDocumentKnowledgeCell = {
  primary: {
    label: string;
    tone: LibraryDocumentKnowledgePrimaryTone;
    /** Real 原文 progress, only while 构建中 and only when the run reported one. */
    progressPercent: number | null;
  };
  secondary: LibraryDocumentKnowledgeSecondary;
};

export type LibraryDocumentKnowledgeInput = {
  availability: DocumentKnowledgeAvailability | null | undefined;
  /** Canonical original-QA state resolved directly from the library source. */
  sourceQaState?: DocumentSourceQaState | null;
  /** This row's projection, once the page's one request has resolved. */
  projection: LibraryDocumentProjection | null | undefined;
  /** Whether a projection is ever requested at all (admin only). */
  projectionEnabled: boolean;
  /** The page-level projection request is in flight. */
  projectionLoading: boolean;
  /** The page-level projection request failed. */
  projectionFailed: boolean;
  /**
   * Whether this row has a 文档知识 document at all. `false` means there is
   * nothing a projection could report for it, so line 2 stays empty instead of
   * claiming the projection is unreadable. Omitted = unknown (treated as yes).
   */
  hasDocument?: boolean;
};

type TargetState =
  | { kind: "unknown"; reason: "disabled" | "loading" | "failed" }
  | { kind: "none" }
  | {
      kind: "pending";
      tab: "attention" | "review" | "running";
      count: number;
      progressPercent: number | null;
    }
  | { kind: "updated"; count: number }
  | { kind: "saved"; count: number }
  | { kind: "published" };

function positive(value: unknown): number {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
}

function taskProgress(task: DocumentKnowledgeTask | null | undefined): number | null {
  const percent = positive(task?.progress_percent);
  return percent > 0 ? percent : null;
}

function resolveTargetState(input: LibraryDocumentKnowledgeInput): TargetState {
  if (!input.projectionEnabled || input.hasDocument === false) {
    return { kind: "unknown", reason: "disabled" };
  }
  if (input.projectionFailed) return { kind: "unknown", reason: "failed" };
  const projection = input.projection;
  if (!projection) {
    // Loading wins over "absent": a row whose projection has not arrived must not
    // assert 未整理 and then flip to 整理中 a moment later.
    return input.projectionLoading
      ? { kind: "unknown", reason: "loading" }
      : { kind: "unknown", reason: "failed" };
  }
  if (projection.projection_state !== "ready" || !projection.target_summary) {
    return { kind: "unknown", reason: "failed" };
  }
  if (!projection.organization) return { kind: "unknown", reason: "failed" };
  const summary = projection.organization.target_summary;
  const latest = projection.latest_target_task;
  // The server owns the lifecycle priority. The frontend reads counts only to
  // enrich that state; it never re-derives the headline from a task or shell.
  if (projection.organization.headline_state === "needs_attention") {
    return {
      kind: "pending",
      tab: "attention",
      count: positive(summary.failed_count) + positive(summary.stale_count) || 1,
      progressPercent: null,
    };
  }
  if (["running", "prepared"].includes(projection.organization.headline_state)) {
    return {
      kind: "pending",
      tab: "running",
      count: positive(summary.running_count) + positive(summary.prepared_count) || 1,
      progressPercent:
        projection.organization.headline_state === "running" ? taskProgress(latest) : null,
    };
  }
  if (projection.organization.headline_state === "review_pending") {
    return {
      kind: "pending",
      tab: "review",
      count: positive(summary.review_pending_count) || 1,
      progressPercent: null,
    };
  }
  if (projection.organization.headline_state === "published_with_updates") {
    return { kind: "updated", count: positive(summary.updated_since_current_count) };
  }
  if (projection.organization.headline_state === "saved") {
    return { kind: "saved", count: positive(summary.saved_count) };
  }
  if (projection.organization.headline_state === "published") return { kind: "published" };
  return { kind: "none" };
}

const PENDING_TAB_LABELS = {
  attention: "需要处理",
  review: "待审核",
  running: "进行中",
} as const;

const AVAILABLE_PENDING_LABELS = {
  attention: "需要处理",
  review: "待审核",
  running: "整理中",
} as const;

const UNKNOWN_SECONDARY: LibraryDocumentKnowledgeSecondary = {
  kind: "unavailable",
  label: "整理情况暂时读不到",
};

/** Compact "目标：进行中 1" suffix used while the 原文 itself is the headline. */
function targetSuffix(state: TargetState): string | null {
  if (state.kind !== "pending") return null;
  return `目标：${PENDING_TAB_LABELS[state.tab]} ${state.count}`;
}

function unknownSecondary(state: TargetState): LibraryDocumentKnowledgeSecondary | null {
  if (state.kind !== "unknown") return null;
  if (state.reason === "disabled") return { kind: "empty" };
  if (state.reason === "loading") return { kind: "skeleton" };
  return UNKNOWN_SECONDARY;
}

/** A file that is kept but never parsed for 问答. */
export const ARCHIVE_ONLY_LABEL = "仅供查阅，不参与问答";

export function resolveLibraryDocumentKnowledgeCell(
  input: LibraryDocumentKnowledgeInput,
): LibraryDocumentKnowledgeCell {
  const sourceQaState = input.projection?.projection_state === "ready"
    ? input.projection.source_qa?.state
    : null;
  const availability = String(
    input.sourceQaState === "processing" || sourceQaState === "processing"
      ? "building"
      : input.sourceQaState === "available_with_limits" || sourceQaState === "available_with_limits"
        ? "available_with_limits"
        : input.sourceQaState || sourceQaState || input.availability || "none",
  ) as DocumentKnowledgeAvailability | "available_with_limits";
  const target = resolveTargetState(input);
  const sourceTask = input.projection?.source_task ?? null;

  // 未建立 has no second line at all: there is no document, so there is nothing
  // a projection could add and nothing to keep a skeleton open for.
  if (availability === "none") {
    return {
      primary: { label: ARCHIVE_ONLY_LABEL, tone: "none", progressPercent: null },
      secondary: { kind: "empty" },
    };
  }

  if (availability === "building") {
    const primary = {
      label: "正在处理",
      tone: "building" as const,
      progressPercent: taskProgress(sourceTask),
    };
    const suffix = targetSuffix(target);
    if (suffix) return { primary, secondary: { kind: "text", label: suffix, progressPercent: null } };
    const unknown = unknownSecondary(target);
    if (unknown && unknown.kind !== "empty") return { primary, secondary: unknown };
    // No unfinished target: the second line explains what the 原文 itself is doing.
    return {
      primary,
      secondary: sourceTask
        ? {
            kind: "text",
            label: documentKnowledgeQueueReasonLabel(sourceTask.queue_reason),
            progressPercent: null,
          }
        : { kind: "empty" },
    };
  }

  if (availability === "failed") {
    const primary = { label: "处理失败", tone: "failed" as const, progressPercent: null };
    const reason = sourceTask ? documentKnowledgeQueueReasonLabel(sourceTask.queue_reason) : "";
    const suffix = targetSuffix(target);
    const unknown = unknownSecondary(target);
    if (unknown && unknown.kind !== "empty" && !reason) return { primary, secondary: unknown };
    // The real failure reason leads; the target note is appended compactly so a
    // failed 原文 never loses its explanation to a target count.
    const label = [reason, suffix].filter(Boolean).join(" · ");
    return {
      primary,
      secondary: label ? { kind: "text", label, progressPercent: null } : { kind: "empty" },
    };
  }

  // available: 原文 stays answerable no matter what the targets are doing.
  const limited = availability === "available_with_limits";
  const primary = {
    label: limited ? PARTIAL_QA_LABEL : "可以问答",
    tone: limited ? ("limited" as const) : ("available" as const),
    progressPercent: null,
  };
  const unknown = unknownSecondary(target);
  if (unknown) return { primary, secondary: unknown };
  if (target.kind === "pending") {
    return {
      primary,
      secondary: {
        kind: "text",
        label: `${AVAILABLE_PENDING_LABELS[target.tab]} ${target.count}`,
        progressPercent: target.tab === "running" ? target.progressPercent : null,
      },
    };
  }
  if (target.kind === "updated") {
    return {
      primary,
      secondary: { kind: "text", label: `有更新待合并 ${target.count}`, progressPercent: null },
    };
  }
  if (target.kind === "saved") {
    return {
      primary,
      secondary: { kind: "text", label: `已保存待合并 ${target.count}`, progressPercent: null },
    };
  }
  if (target.kind === "published") {
    return { primary, secondary: { kind: "text", label: "已发布", progressPercent: null } };
  }
  return { primary, secondary: { kind: "text", label: "未整理", progressPercent: null } };
}

/**
 * The document ids one page of files needs a projection for.
 *
 * Sorted and de-duplicated so the request key is stable: two renders of the same
 * page must not look like two different pages and re-fire the request.
 */
export function libraryProjectionDocumentIds(
  files: Array<{ document_knowledge_summary?: { document_id?: string | null } | null }>,
  limit: number,
): string[] {
  const ids = new Set<string>();
  for (const file of files) {
    const documentId = String(file.document_knowledge_summary?.document_id || "").trim();
    if (documentId) ids.add(documentId);
  }
  return [...ids].sort().slice(0, limit);
}

/** Badge tone of the merged「能否问答」status. */
export type LibraryQaTone = "success" | "warning" | "info" | "danger" | "secondary";

export type LibraryQaStatus = {
  label: string;
  tone: LibraryQaTone;
  /** Real progress while 正在处理, when the pipeline reported one. */
  progressPercent: number | null;
  /** The finer stage wording (e.g. 已识别 4/24 页), kept for a tooltip. */
  detail: string | null;
  /** 可以问答 · 部分内容待核对. */
  limited: boolean;
};

export type LibraryQaFileLike = DocumentIngestLike & {
  doc_id?: string | null;
  is_authoring_attachment?: boolean | null;
  document_source_qa_summary?: {state: string; reason?: string | null; limitations?: string[]} | null;
};

const CELL_TONE: Record<LibraryDocumentKnowledgePrimaryTone, LibraryQaTone> = {
  none: "secondary",
  building: "info",
  failed: "danger",
  available: "success",
  limited: "warning",
};

function parsePercent(file: LibraryQaFileLike): number | null {
  const progress = file.parse_progress;
  if (!progress || !Number.isInteger(progress.total_pages) || progress.total_pages <= 0) return null;
  const done = Number(progress.recognized_pages);
  if (!Number.isInteger(done) || done < 0 || done > progress.total_pages) return null;
  return Math.round((done / progress.total_pages) * 100);
}

/**
 * The one「能否问答」answer for a library file, used by the list column and the
 * detail panel alike.
 *
 * A file with a library document answers from its ingest state (the same
 * availability the old 处理状态 column showed); a file without one falls back to
 * the 文档知识 cell's line 1, and a file with neither is only archived.
 */
export function resolveLibraryQaStatus(
  file: LibraryQaFileLike,
  cell: LibraryDocumentKnowledgeCell | null,
): LibraryQaStatus {
  if (file.is_authoring_attachment) {
    return { label: "随能力使用，不能在这里问答", tone: "secondary", progressPercent: null, detail: null, limited: false };
  }
  const qa = file.document_source_qa_summary;
  if (qa) {
    if (qa.state === 'none' && !file.doc_id) return {label:ARCHIVE_ONLY_LABEL,tone:'secondary',progressPercent:null,detail:'文件仅存档，尚未建立原文问答索引。',limited:false};
    if (qa.state === 'available' || qa.state === 'available_with_limits') {
      const limited = qa.state === 'available_with_limits';
      return {label: limited ? PARTIAL_QA_LABEL : '可以问答', tone: limited ? 'warning' : 'success', progressPercent: null, detail: null, limited};
    }
    if (qa.state === 'processing') return {label:'正在处理', tone:'info', progressPercent:parsePercent(file), detail:'原文处理完成后可提问。', limited:false};
    const reasons: Record<string,string> = {
      parse_not_complete:'当前原文解析未完成', active_projection_unavailable:'当前原文索引不可用',
      document_not_readable:'当前账号无权读取这份原文', document_not_indexed:'尚未建立原文问答索引',
    };
    return {label:'原文问答不可用', tone:'danger', progressPercent:null, limited:false,
      detail:(reasons[qa.reason || ''] || '当前原文未满足问答条件') + (qa.reason === 'document_not_readable'
        ? '，请联系资料管理员确认权限。' : '，请打开文件详情，选择重新处理；无权限时请联系资料管理员。')};
  }
  if (file.doc_id) {
    const stage = ingestStageBadge(file);
    switch (stage.state) {
      case "ready":
        return { label: "可以问答", tone: "success", progressPercent: null, detail: null, limited: false };
      case "ready_with_warnings":
        return hasActionableWarning(file)
          ? { label: PARTIAL_QA_LABEL, tone: "warning", progressPercent: null, detail: null, limited: true }
          : { label: "可以问答", tone: "success", progressPercent: null, detail: null, limited: false };
      case "failed":
        return { label: "处理失败", tone: "danger", progressPercent: null, detail: null, limited: false };
      case "deferred":
        return { label: stage.label, tone: "secondary", progressPercent: null, detail: null, limited: false };
      default:
        return {
          label: "正在处理",
          tone: "info",
          progressPercent: parsePercent(file) ?? cell?.primary.progressPercent ?? null,
          detail: stage.label === "正在处理" ? null : stage.label,
          limited: false,
        };
    }
  }
  if (cell && cell.primary.tone !== "none") {
    return {
      label: cell.primary.label,
      tone: CELL_TONE[cell.primary.tone],
      progressPercent: cell.primary.progressPercent,
      detail: null,
      limited: cell.primary.tone === "limited",
    };
  }
  return { label: ARCHIVE_ONLY_LABEL, tone: "secondary", progressPercent: null, detail: null, limited: false };
}
