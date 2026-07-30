/**
 * Pure projections for the document review workbench.
 *
 * The review page, its left-hand target queue, the candidate table and the merge
 * drawer all read the *same* targets from here. Before this, the page and the
 * queue each had their own `activeRun` fallback, so "which target am I working
 * on?" depended on which component you asked.
 *
 * Two facts, kept apart on purpose:
 *
 * - the **run** says what the background pipeline did;
 * - the **target result** says whether a person saved it.
 *
 * 已保存 is only ever the second one, and "过期" is only ever the source anchor —
 * never the document's current 整理结果. Deriving staleness from the current
 * version is what made publishing one target expire every other pending target.
 */

/**
 * The execution/recovery statuses that occupy the single serial slot.
 *
 * `source_stale` is deliberately absent: it belongs to an *old* source, and
 * letting it hold the slot blocked the new source from ever being targeted.
 */
export const DOCUMENT_TARGET_EXECUTION_STATUSES = new Set([
  "prepared",
  "running",
  "partially_failed",
]);

export type ReviewWorkspaceRunLike = {
  run_id: string;
  run_kind?: string | null;
  targeted_status?: string | null;
  objective_text?: string | null;
  review_ready?: boolean | null;
  source_run_id?: string | null;
  source_parse_run_id?: string | null;
  source_document_ir_hash?: string | null;
  candidate_count?: number | null;
  decided_count?: number | null;
  updated_at?: string | null;
  stage?: string | null;
};

export type ReviewWorkspaceTargetResultLike = {
  target_result_id: string;
  status: "saved" | "stale";
  revision: number;
  accepted_item_count?: number | null;
  updated_at?: string | null;
};

export type ReviewWorkspacePair<T extends ReviewWorkspaceRunLike> = {
  run: T;
  target_result?: ReviewWorkspaceTargetResultLike | null;
};

/** The current source anchor every target is measured against. */
export type ReviewWorkspaceSourceAnchor = {
  source_run_id?: string | null;
  parse_run_id?: string | null;
  document_ir_hash?: string | null;
};

export type DocumentReviewTargetStatus =
  | "running"
  | "prepared"
  | "review_pending"
  | "saved"
  | "stale"
  | "failed";

export type DocumentReviewTarget<T extends ReviewWorkspaceRunLike> = {
  run: T;
  runId: string;
  objectiveText: string;
  /** `decided_count` — accept + revise + reject, exactly as the server counts. */
  reviewed: number;
  /** `candidate_count`. */
  total: number;
  /** `total - reviewed`, never negative. */
  pending: number;
  /**
   * The document's source moved on. Nothing about this target can be saved or
   * merged any more; the honest exit is discard + recreate against the new source.
   */
  stale: boolean;
  reviewReady: boolean;
  status: DocumentReviewTargetStatus;
  statusLabel: string;
  /** The saved result, or null when this target has never been saved. */
  targetResult: ReviewWorkspaceTargetResultLike | null;
  /** `expected_result_revision` for the next save; null on the first one. */
  expectedResultRevision: number | null;
  /** Saved and not represented at this revision in the current merge version. */
  hasUpdateForMerge: boolean;
};

export type DocumentReviewWorkspace<T extends ReviewWorkspaceRunLike> = {
  /** Every target a person can still act on, newest first, `run_id` as tiebreak. */
  targets: Array<DocumentReviewTarget<T>>;
  /** Targets whose saved result may be merged right now. */
  mergeableTargets: Array<DocumentReviewTarget<T>>;
  /** Waiting-for-review targets only — saved/running/stale never counted here. */
  reviewPendingCount: number;
  savedCount: number;
  canMerge: boolean;
  /** Why 合并发布 is unavailable; "" when it is available. */
  mergeBlockReason: string;
  /** The one run occupying the serial execution slot, if any. */
  executionTarget: T | null;
  /** Compact progress/blocking copy for the execution slot; "" when free. */
  executionNote: string;
  /** The target the URL identifies, or the fallback the page must select. */
  selectedRunId: string;
  selectedTarget: DocumentReviewTarget<T> | null;
  canCreateTarget: boolean;
  /** Why a new target cannot be created right now; "" when it can. */
  createBlockReason: string;
};

/** "已审核 11/23 · 待处理 12" — one phrasing, used everywhere. */
export function formatDocumentReviewProgress(target: {
  reviewed: number;
  total: number;
  pending: number;
}): string {
  return `已审核 ${target.reviewed}/${target.total} · 待处理 ${target.pending}`;
}

const RUN_ACTIVE_STAGES = new Set([
  "queued",
  "parsing",
  "ingestion_gate",
  "unitizing",
  "distilling",
  "reviewer_suggestion",
  "validating",
]);

function runAnchorMatches(
  run: ReviewWorkspaceRunLike,
  source: ReviewWorkspaceSourceAnchor | null | undefined,
): boolean {
  if (!source) return true;
  return (
    String(source.source_run_id || "") === String(run.source_run_id || "")
    && String(source.parse_run_id || "") === String(run.source_parse_run_id || "")
    && String(source.document_ir_hash || "") === String(run.source_document_ir_hash || "")
  );
}

const STATUS_LABELS: Record<DocumentReviewTargetStatus, string> = {
  running: "整理中",
  prepared: "待开始",
  review_pending: "待审核",
  saved: "已独立保存",
  stale: "原文已变化",
  failed: "部分失败",
};

export function projectDocumentReviewWorkspace<T extends ReviewWorkspaceRunLike>(input: {
  /** `{ run, target_result }` pairs from the workspace detail. */
  targets: Array<ReviewWorkspacePair<T>>;
  /** The document's current source anchor; the only thing that stales a target. */
  currentSource?: ReviewWorkspaceSourceAnchor | null;
  /** Target result ids the current merge version does not already contain. */
  updatedSinceCurrentTargetResultIds?: string[];
  requestedRunId?: string | null;
  /** False while the source is still parsing or its index is unusable. */
  sourceReady?: boolean;
}): DocumentReviewWorkspace<T> {
  const pairs = input.targets.filter(
    (pair) => String(pair.run.run_kind || "") === "targeted_derivation",
  );
  const pendingMerge = new Set(input.updatedSinceCurrentTargetResultIds || []);
  const source = input.currentSource || null;

  const all = pairs
    .map((pair): DocumentReviewTarget<T> => {
      const run = pair.run;
      const result = pair.target_result || null;
      const total = Math.max(0, Number(run.candidate_count || 0));
      const reviewed = Math.max(0, Number(run.decided_count || 0));
      const targetedStatus = String(run.targeted_status || "");
      const stale =
        targetedStatus === "source_stale"
        || !runAnchorMatches(run, source)
        || result?.status === "stale";
      const saved = !stale && result?.status === "saved";
      const status: DocumentReviewTargetStatus = stale
        ? "stale"
        : targetedStatus === "partially_failed"
          ? "failed"
          : RUN_ACTIVE_STAGES.has(String(run.stage || "")) || targetedStatus === "running"
            ? "running"
            : targetedStatus === "prepared"
              ? "prepared"
              : saved
                ? "saved"
                : "review_pending";
      return {
        run,
        runId: run.run_id,
        objectiveText: String(run.objective_text || "").trim() || "未命名整理目标",
        reviewed,
        total,
        pending: Math.max(total - reviewed, 0),
        stale,
        // A saved target stays reviewable: saving is not a terminal state.
        reviewReady: Boolean(run.review_ready) && !stale,
        status,
        statusLabel: status === "review_pending" && !run.review_ready ? "审核中" : STATUS_LABELS[status],
        targetResult: result,
        expectedResultRevision: result ? Number(result.revision) : null,
        hasUpdateForMerge: Boolean(result && result.status === "saved" && pendingMerge.has(result.target_result_id)),
      };
    })
    .sort((left, right) => {
      const leftTime = Date.parse(String(left.run.updated_at || "")) || 0;
      const rightTime = Date.parse(String(right.run.updated_at || "")) || 0;
      return rightTime - leftTime || left.runId.localeCompare(right.runId);
    });

  // Terminal targets are not part of the queue at all.
  const targets = all.filter(
    (target) => !["discarded", "cancelled", "published"].includes(String(target.run.targeted_status || "")),
  );
  const mergeableTargets = targets.filter((target) => target.status === "saved");
  const executionTarget = targets.find(
    (target) => DOCUMENT_TARGET_EXECUTION_STATUSES.has(String(target.run.targeted_status || "")) && !target.stale,
  )?.run || null;

  // The URL only selects a target it actually identifies. Anything else falls
  // back to the most recent target a person can still act on.
  const selectedTarget = targets.find((target) => target.runId === input.requestedRunId)
    || targets.find((target) => target.reviewReady && target.status === "review_pending")
    || targets.find((target) => target.reviewReady)
    || targets[0]
    || null;

  const sourceReady = input.sourceReady !== false;
  // Only execution/recovery blocks a new target. A saved or reviewable target
  // waits for a person and must not hold the document hostage.
  const createBlockReason = !sourceReady
    ? "原文还在解析或索引未就绪，暂时不能新建整理目标。"
    : executionTarget
      ? "已有一个正在执行或待恢复的目标，完成或放弃后才能新建下一个。"
      : "";

  return {
    targets,
    mergeableTargets,
    reviewPendingCount: targets.filter((target) => target.status === "review_pending").length,
    savedCount: mergeableTargets.length,
    canMerge: mergeableTargets.length > 0,
    mergeBlockReason: mergeableTargets.length
      ? ""
      : "还没有已独立保存的目标。先在底部保存这个目标的审核结果，再选择要合并的目标。",
    executionTarget,
    executionNote: executionTarget
      ? String(executionTarget.targeted_status) === "partially_failed"
        ? "上一个目标部分失败，请回到原文页重试或放弃后再新建。"
        : String(executionTarget.targeted_status) === "prepared"
          ? "有一个目标尚未开始，请回到原文页开始整理。"
          : "正在整理，完成后进入队列。"
      : "",
    selectedRunId: selectedTarget?.runId || "",
    selectedTarget,
    canCreateTarget: !createBlockReason,
    createBlockReason,
  };
}

/** Client-side page size for the candidate table. Readability only. */
export const DOCUMENT_REVIEW_PAGE_SIZE = 10;

type CandidateLike = { item_id: string; page_numbers?: number[] | null };

/** The smallest usable printed page, or `Infinity` when none is known. */
export function documentReviewCandidatePage(item: CandidateLike): number {
  const pages = (item.page_numbers || []).filter((value) => Number.isFinite(value) && Number(value) > 0);
  return pages.length ? Math.min(...pages.map(Number)) : Number.POSITIVE_INFINITY;
}

/**
 * The candidate order, everywhere: smallest usable page first, `item_id` as the
 * stable tiebreak. Search and filters narrow this list; they never reorder it,
 * so paging, the header checkbox and the inspector all agree on "第 i 条".
 */
export function sortDocumentReviewCandidates<T extends CandidateLike>(items: T[]): T[] {
  return [...items].sort((left, right) => {
    const leftPage = documentReviewCandidatePage(left);
    const rightPage = documentReviewCandidatePage(right);
    if (leftPage !== rightPage) return leftPage - rightPage;
    return left.item_id.localeCompare(right.item_id);
  });
}

export function documentReviewPageCount(total: number, pageSize = DOCUMENT_REVIEW_PAGE_SIZE): number {
  return Math.max(1, Math.ceil(Math.max(0, total) / pageSize));
}

/** 1-based page holding the 0-based `index`. */
export function documentReviewPageOfIndex(index: number, pageSize = DOCUMENT_REVIEW_PAGE_SIZE): number {
  return Math.floor(Math.max(0, index) / pageSize) + 1;
}

export function documentReviewPageSlice<T>(
  items: T[],
  page: number,
  pageSize = DOCUMENT_REVIEW_PAGE_SIZE,
): T[] {
  const start = (Math.max(1, page) - 1) * pageSize;
  return items.slice(start, start + pageSize);
}
