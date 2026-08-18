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

export type LibraryDocumentKnowledgePrimaryTone = "none" | "building" | "failed" | "available";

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
  if (!input.projectionEnabled) return { kind: "unknown", reason: "disabled" };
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
  label: "目标状态暂不可用",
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
      primary: { label: "未建立", tone: "none", progressPercent: null },
      secondary: { kind: "empty" },
    };
  }

  if (availability === "building") {
    const primary = {
      label: input.sourceQaState ? "正在准备问答" : "构建中",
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
    const primary = { label: input.sourceQaState ? "暂不可用" : "需要处理", tone: "failed" as const, progressPercent: null };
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
  const primary = {
    label: input.sourceQaState
      ? availability === "available_with_limits" ? "可问答，需核对" : "可问答"
      : availability === "available_with_limits" ? "部分可用" : "可用",
    tone: "available" as const,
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
