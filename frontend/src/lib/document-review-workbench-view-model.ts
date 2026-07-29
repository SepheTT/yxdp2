/**
 * Pure projections for the document review workbench.
 *
 * The review page, its left-hand target queue and the candidate table all read
 * the *same* numbers and the *same* selected target from here. Before this, the
 * page and the queue each had their own `activeRun` fallback, so "which target
 * am I publishing?" depended on which component you asked.
 *
 * Nothing here invents data: a target's progress is `decided_count` and
 * `candidate_count` as the API reports them, and "过期" is derived from the
 * publish baseline the server already enforces, not from a task status.
 */

/** The execution/recovery statuses that occupy the single serial slot. */
export const DOCUMENT_TARGET_EXECUTION_STATUSES = new Set([
  "prepared",
  "running",
  "partially_failed",
  "source_stale",
]);

export type ReviewWorkspaceRunLike = {
  run_id: string;
  run_kind?: string | null;
  targeted_status?: string | null;
  objective_text?: string | null;
  review_ready?: boolean | null;
  expected_current_version_id?: string | null;
  candidate_count?: number | null;
  decided_count?: number | null;
  updated_at?: string | null;
};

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
   * The target was created against a current version that is no longer current.
   * The server closes that publish with `current_version_conflict`, so the only
   * honest exit is discard + recreate.
   */
  stale: boolean;
  reviewReady: boolean;
  statusLabel: string;
};

export type DocumentReviewWorkspace<T extends ReviewWorkspaceRunLike> = {
  /** Reviewable and superseded targets, newest first, `run_id` as tiebreak. */
  targets: Array<DocumentReviewTarget<T>>;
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

function targetedRunsOf<T extends ReviewWorkspaceRunLike>(runs: T[]): T[] {
  return runs.filter((run) => String(run.run_kind || "") === "targeted_derivation");
}

/** "已审核 11/23 · 待处理 12" — one phrasing, used everywhere. */
export function formatDocumentReviewProgress(target: {
  reviewed: number;
  total: number;
  pending: number;
}): string {
  return `已审核 ${target.reviewed}/${target.total} · 待处理 ${target.pending}`;
}

export function projectDocumentReviewWorkspace<T extends ReviewWorkspaceRunLike>(input: {
  runs: T[];
  currentVersionId?: string | null;
  requestedRunId?: string | null;
  /** False while the source is still parsing or its index is unusable. */
  sourceReady?: boolean;
}): DocumentReviewWorkspace<T> {
  const runs = targetedRunsOf(input.runs);
  const currentVersionId = input.currentVersionId || null;
  const executionTarget = runs.find(
    (run) => DOCUMENT_TARGET_EXECUTION_STATUSES.has(String(run.targeted_status || "")),
  ) || null;

  const targets = runs
    .filter((run) => String(run.targeted_status || "") === "review_pending")
    .map((run): DocumentReviewTarget<T> => {
      const total = Math.max(0, Number(run.candidate_count || 0));
      const reviewed = Math.max(0, Number(run.decided_count || 0));
      const stale = (run.expected_current_version_id || null) !== currentVersionId;
      const reviewReady = Boolean(run.review_ready) && !stale;
      return {
        run,
        runId: run.run_id,
        objectiveText: String(run.objective_text || "").trim() || "未命名整理目标",
        reviewed,
        total,
        pending: Math.max(total - reviewed, 0),
        stale,
        reviewReady,
        statusLabel: stale ? "已过期" : run.review_ready ? "待审核" : "审核中",
      };
    })
    .sort((left, right) => {
      const leftTime = Date.parse(String(left.run.updated_at || "")) || 0;
      const rightTime = Date.parse(String(right.run.updated_at || "")) || 0;
      return rightTime - leftTime || left.runId.localeCompare(right.runId);
    });

  // The URL only selects a target it actually identifies. Anything else falls
  // back to the most recent target a person can still act on.
  const selectedTarget = targets.find((target) => target.runId === input.requestedRunId)
    || targets.find((target) => target.reviewReady)
    || targets[0]
    || null;

  const sourceReady = input.sourceReady !== false;
  const createBlockReason = !sourceReady
    ? "原文还在解析或索引未就绪，暂时不能新建整理目标。"
    : executionTarget
      ? "已有一个正在执行或待恢复的目标，完成或放弃后才能新建下一个。"
      : "";

  return {
    targets,
    executionTarget,
    executionNote: executionTarget
      ? String(executionTarget.targeted_status) === "partially_failed"
        ? "上一个目标部分失败，请回到原文页重试或放弃后再新建。"
        : String(executionTarget.targeted_status) === "source_stale"
          ? "上一个目标的原文已变化，请回到原文页放弃该草稿。"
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
