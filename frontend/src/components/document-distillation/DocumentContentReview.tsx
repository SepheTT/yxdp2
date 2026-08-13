"use client";

import React from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Loader2,
  RotateCcw,
  Search,
  Table2,
  Pencil,
  X,
} from "lucide-react";

import {
  getDocumentDistillationEvidenceDetail,
  getDocumentDistillationCoverage,
  getDocumentDistillationReviewProgress,
  getDocumentDistillationStatus,
  listDocumentDistillationReviewItems,
  saveDocumentDistillationContentDecisions,
  type DocumentDistillationEvidenceDetail,
  type DocumentDistillationCoverage,
  type DocumentDistillationReviewItem,
  type DocumentDistillationReviewProgress,
  type DocumentSourceCoverage,
} from "@/lib/api";
import { documentDistillationItemTypeLabel } from "@/lib/document-distillation-workbench";
import {
  DOCUMENT_REVIEW_PAGE_SIZE,
  documentReviewPageCount,
  documentReviewPageOfIndex,
  documentReviewPageSlice,
  sortDocumentReviewCandidates,
} from "@/lib/document-review-workbench-view-model";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

type Action = "accept" | "revise" | "reject";
type StoredDecision = Record<string, unknown>;
type UndoState = {
  label: string;
  previous: Array<{ itemId: string; decision?: StoredDecision }>;
};

const ACTION_LABELS: Record<string, string> = {
  accept: "保留",
  revise: "稍后处理",
  reject: "排除",
  merge: "已合并",
  pending: "待决定",
};

/** Row status wording. `待决定 / 已保留 / 已排除` are the three states 3.4 asks for. */
const STATUS_LABELS: Record<string, string> = {
  accept: "已保留",
  revise: "稍后处理",
  reject: "已排除",
  merge: "已合并",
  pending: "待决定",
};

function normalizedStatement(value: string): string {
  return value.trim().replace(/\s+/g, " ");
}

function shortLabel(item: DocumentDistillationReviewItem): string {
  return (item.statement_text || item.item_id).slice(0, 32);
}

function formatRecordValues(value: Record<string, unknown>): string {
  const values = Object.values(value).flatMap((item) => {
    if (typeof item === "string" || typeof item === "number") return [String(item)];
    if (Array.isArray(item)) return item.filter((entry) => typeof entry === "string" || typeof entry === "number").map(String);
    return [];
  });
  return [...new Set(values.map((item) => item.trim()).filter(Boolean))].join("、");
}

/** Path nodes are objects like { axis, cell_id, text } on the wire; older
    payloads used bare strings. Anything without readable text is dropped
    rather than stringified into [object Object]. */
function headerNodeText(node: unknown): string {
  if (typeof node === "string" || typeof node === "number") return String(node).trim();
  if (node && typeof node === "object" && !Array.isArray(node)) {
    const text = (node as Record<string, unknown>).text;
    if (typeof text === "string" || typeof text === "number") return String(text).trim();
  }
  return "";
}

function formatHeaderPaths(ref: Record<string, unknown>): string {
  const raw = ref.cell_header_paths;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return "";
  return [
    ...new Set(
      Object.values(raw)
        .filter(Array.isArray)
        .map((path) => path.map(headerNodeText).filter(Boolean).join(" › "))
        .filter(Boolean),
    ),
  ].join("；");
}

function formatPages(item: { page_numbers: number[] }): string {
  const pages = item.page_numbers.filter((value) => Number.isFinite(value) && value > 0);
  return pages.length ? `第 ${pages.join(", ")} 页` : "页码待确认";
}

function sourcePositionLabel(ref: Record<string, unknown>): string {
  if (ref.page_semantics === "logical_partition") return "文档 / 逻辑分区";
  const page = Number(ref.page_no || 0);
  return page > 0 ? `第 ${page} 页` : "位置待确认";
}

function restoreDecisionPayload(itemId: string, decision?: StoredDecision): Record<string, unknown> {
  if (!decision) return { item_id: itemId, action: "clear" };
  return {
    item_id: itemId,
    action: decision.action,
    evidence_support: decision.evidence_support,
    medical_usefulness: decision.medical_usefulness,
    outlet_correctness: decision.outlet_correctness,
    field_quality: decision.field_quality,
    pdf_spot_check_passed: Boolean(decision.pdf_spot_check_passed),
    revised_statement_text: decision.revised_statement_text,
    reviewer_attested_source_support: Boolean(decision.reviewer_attested_source_support),
    expected_item_hash: decision.expected_item_hash,
    expected_source_refs_hash: decision.expected_source_refs_hash,
    review_note: String(decision.review_note || ""),
  };
}

/**
 * The server-side snapshot a submit has to echo back.
 *
 * Every value here came from a server response — target review status/coverage
 * and the review-items read. The page may not fill any of it in from local state,
 * and the target path deliberately does not borrow the legacy publish preview
 * (`apply:false`) to obtain it.
 */
export type DocumentReviewSubmitSnapshot = {
  runId: string;
  acceptedCount: number;
  expectedScopeHash: string;
  expectedDecisionsHash: string;
  expectedParseRunId: string;
  expectedCoverageStateHash: string;
  expectedTableAssetHash: string;
  /** Target path only; null on the very first save. */
  expectedResultRevision: number | null;
};

/**
 * What this component is allowed to submit, injected by the parent.
 *
 * The module owns no publish of its own any more. The target path can only save
 * *this target's* work result; only the legacy/source path may replace the
 * document's current 整理结果 directly, and the parent supplies that callback.
 * Both return the notice to show, or "" when the user cancelled.
 */
export type DocumentReviewSubmit =
  | {
      kind: "save-target";
      /** From the workspace detail's target-result summary, never guessed here. */
      expectedResultRevision: number | null;
      onSaveResult: (snapshot: DocumentReviewSubmitSnapshot) => Promise<string>;
    }
  | {
      kind: "direct-publish";
      onDirectPublish: (snapshot: DocumentReviewSubmitSnapshot) => Promise<string>;
    };

export function DocumentContentReview({
  runId,
  submit,
  mergeAction,
  isCurrentVersion = false,
  initialItemId,
  onOpenTable,
}: {
  runId: string;
  submit: DocumentReviewSubmit;
  /** The 合并发布 trigger, owned by the page so polling cannot unmount its drawer. */
  mergeAction?: React.ReactNode;
  isCurrentVersion?: boolean;
  initialItemId?: string;
  onOpenTable?: (tableId: string, itemId: string) => void;
}) {
  const [items, setItems] = useState<DocumentDistillationReviewItem[]>([]);
  const [progress, setProgress] = useState<DocumentDistillationReviewProgress | null>(null);
  const [decisionsHash, setDecisionsHash] = useState("");
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("pending");
  const [typeFilter, setTypeFilter] = useState("all");
  const [alignmentFilter, setAlignmentFilter] = useState("all");
  const [inspectedItemId, setInspectedItemId] = useState(initialItemId || "");
  const [page, setPage] = useState(1);
  const [details, setDetails] = useState<Record<string, DocumentDistillationEvidenceDetail>>({});
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [busy, setBusy] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [canSubmit, setCanSubmit] = useState(false);
  const [blockReason, setBlockReason] = useState("");
  const [snapshot, setSnapshot] = useState<DocumentReviewSubmitSnapshot | null>(null);
  const [sourceCoverage, setSourceCoverage] = useState<DocumentSourceCoverage | null>(null);
  const [groundedCoverage, setGroundedCoverage] = useState<DocumentDistillationCoverage["grounded_extraction"] | null>(null);
  const [unconfirmedTableIds, setUnconfirmedTableIds] = useState<Set<string>>(new Set());
  const [notice, setNotice] = useState("");
  const [noticeTableId, setNoticeTableId] = useState("");
  const [undoState, setUndoState] = useState<UndoState | null>(null);
  const [editingItemId, setEditingItemId] = useState("");
  const [editedStatement, setEditedStatement] = useState("");
  const [editAttested, setEditAttested] = useState(false);
  const filterInitRef = useRef(true);

  async function load() {
    const [review, nextProgress, status] = await Promise.all([
      listDocumentDistillationReviewItems(runId),
      getDocumentDistillationReviewProgress(runId),
      getDocumentDistillationStatus(runId),
    ]);
    let coverageResult = null;
    let coverageError = "";
    try {
      coverageResult = await getDocumentDistillationCoverage(runId);
    } catch (cause) {
      coverageError = cause instanceof Error ? cause.message : String(cause);
    }
    setItems(review.items);
    setDecisionsHash(review.decisions_hash);
    setProgress(nextProgress);
    setStatusFilter((current) => current === "pending" && nextProgress.pending_count === 0 ? "all" : current);
    const nextSourceCoverage = coverageResult?.source_coverage || null;
    setSourceCoverage(nextSourceCoverage);
    setGroundedCoverage(coverageResult?.coverage?.grounded_extraction || null);
    const coverageUnits = nextSourceCoverage?.units || [];
    const tableUnits = new Map(
      coverageUnits
        .filter((unit) => unit.unit_type === "table" && unit.source_ref.table_id)
        .map((unit) => [String(unit.source_ref.table_id), unit]),
    );
    const nextUnconfirmedTables = new Set(
      coverageUnits
        .filter((unit) => unit.coverage_status === "extracted" && unit.source_ref.table_id)
        .map((unit) => String(unit.source_ref.table_id))
        .filter((tableId) => tableUnits.get(tableId)?.spot_check_decision !== "confirmed"),
    );
    setUnconfirmedTableIds(nextUnconfirmedTables);
    const targeted = status.run_kind === "targeted_derivation";
    // The drift snapshot: a targeted run reads it from its own status response,
    // a legacy/source run from the file coverage ledger it already loaded.
    const anchor = status.target_source_anchor || null;
    const nextSnapshot: DocumentReviewSubmitSnapshot = {
      runId,
      acceptedCount: Number(nextProgress.accepted_count || 0),
      expectedScopeHash: String(status.scope_summary?.scope_hash || ""),
      expectedDecisionsHash: String(review.decisions_hash || ""),
      expectedParseRunId: String((targeted ? anchor?.parse_run_id : nextSourceCoverage?.parse_run_id) || ""),
      expectedCoverageStateHash: String(
        (targeted ? anchor?.coverage_state_hash : nextSourceCoverage?.coverage_state_hash) || "",
      ),
      expectedTableAssetHash: String(
        (targeted ? anchor?.table_asset_hash : nextSourceCoverage?.table_asset_hash) || "",
      ),
      expectedResultRevision: submit.kind === "save-target" ? submit.expectedResultRevision : null,
    };
    setSnapshot(nextSnapshot);
    const snapshotComplete = Boolean(
      nextSnapshot.expectedScopeHash
      && nextSnapshot.expectedDecisionsHash
      && nextSnapshot.expectedParseRunId
      && nextSnapshot.expectedCoverageStateHash
      && nextSnapshot.expectedTableAssetHash,
    );
    const ready = !isCurrentVersion
      && nextProgress.complete
      && nextProgress.accepted_count > 0
      && status.coverage?.review_ready === true
      && (targeted || nextSourceCoverage?.blocking_unit_count === 0)
      && (targeted || nextUnconfirmedTables.size === 0)
      && status.go_qualified === true
      && snapshotComplete;
    setCanSubmit(ready);
    setBlockReason(isCurrentVersion
      ? "该处理批次已经发布为当前版本"
      : !nextProgress.complete
        ? `还有 ${nextProgress.pending_count} 条候选未决定`
        : nextProgress.revise_count > 0
          ? `还有 ${nextProgress.revise_count} 条稍后处理项，需改为保留或排除后才能继续`
          : nextProgress.accepted_count === 0
            ? "至少保留一条知识后才能继续"
            : status.coverage?.review_ready !== true
              ? "原文核对尚未完成"
              : !targeted && !nextSourceCoverage
                ? coverageError || "原文核对结果尚未生成，请先返回概览完成处理"
                : !targeted && Number(nextSourceCoverage?.blocking_unit_count || 0) > 0
                  ? `原文仍有 ${nextSourceCoverage?.blocking_unit_count || 0} 项待处理`
                  : !targeted && nextUnconfirmedTables.size > 0
                    ? `还有 ${nextUnconfirmedTables.size} 张引用表格未确认结构，请进入原文核对`
                    : status.go_qualified !== true
                      ? "审核决定尚未满足条件"
                      : !snapshotComplete
                        ? "原文校验信息不完整，请刷新页面后重试"
                        : "");
    return { items: review.items, progress: nextProgress, decisionsHash: review.decisions_hash };
  }

  useEffect(() => {
    setSelectedIds([]);
    setUndoState(null);
    setPage(1);
    void load().catch((cause) => setNotice(cause instanceof Error ? cause.message : String(cause)));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isCurrentVersion, runId]);

  useEffect(() => {
    if (initialItemId) setInspectedItemId(initialItemId);
  }, [initialItemId]);

  const decisionRecordById = useMemo(
    () => new Map((progress?.decisions || []).map((value) => [String(value.item_id), value])),
    [progress],
  );
  const decisionById = useMemo(
    () => new Map([...decisionRecordById].map(([itemId, value]) => [itemId, String(value.action)])),
    [decisionRecordById],
  );
  const types = useMemo(() => [...new Set(items.map((item) => item.item_type))].sort(), [items]);
  const duplicateTextCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of items) {
      const key = normalizedStatement(item.statement_text);
      counts.set(key, (counts.get(key) || 0) + 1);
    }
    return counts;
  }, [items]);
  // One order for the whole workbench: smallest usable page, then item_id.
  const ordered = useMemo(() => sortDocumentReviewCandidates(items), [items]);
  const filtered = useMemo(() => ordered.filter((item) => {
    const action = decisionById.get(item.item_id) || "pending";
    const text = `${item.statement_text} ${item.group_label || ""} ${item.page_numbers.join(" ")} ${formatRecordValues(item.subject)}`.toLowerCase();
    return (!query.trim() || text.includes(query.trim().toLowerCase()))
      && (statusFilter === "all" || action === statusFilter)
      && (typeFilter === "all" || item.item_type === typeFilter)
      && (alignmentFilter === "all" || item.alignment_status === alignmentFilter);
  }), [alignmentFilter, decisionById, ordered, query, statusFilter, typeFilter]);
  const tableCaptionById = useMemo(() => new Map(
    (sourceCoverage?.table_summaries || []).map((table) => [table.table_id, table.caption.filter(Boolean).join(" · ")]),
  ), [sourceCoverage?.table_summaries]);

  // Two candidates may carry the same sentence with different conditions, so a
  // label built from the text alone would not be unique. The stable position in
  // the full candidate order is.
  const ordinalById = useMemo(
    () => new Map(ordered.map((item, index) => [item.item_id, index + 1])),
    [ordered],
  );
  function rowLabel(item: DocumentDistillationReviewItem): string {
    return `第 ${ordinalById.get(item.item_id) || 0} 条 ${shortLabel(item)}`;
  }

  const pageCount = documentReviewPageCount(filtered.length);
  const currentPage = Math.min(Math.max(1, page), pageCount);
  const pageItems = documentReviewPageSlice(filtered, currentPage);

  async function openItem(itemId: string) {
    setInspectedItemId(itemId);
    if (details[itemId]) return;
    try {
      const detail = await getDocumentDistillationEvidenceDetail(runId, itemId);
      setDetails((current) => ({ ...current, [itemId]: detail }));
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : String(cause));
    }
  }

  // Changing search or a filter is the only thing that drops the selection: it
  // also returns to page 1 and re-points the inspector at the new first row.
  useEffect(() => {
    if (filterInitRef.current) {
      filterInitRef.current = false;
      return;
    }
    setSelectedIds([]);
    setPage(1);
    const first = filtered[0];
    if (first) void openItem(first.item_id);
    else setInspectedItemId("");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [alignmentFilter, query, statusFilter, typeFilter]);

  // The inspector always has exactly one candidate as long as one is visible.
  useEffect(() => {
    if (inspectedItemId || !filtered.length) return;
    void openItem(filtered[0].item_id);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inspectedItemId, filtered]);

  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  // Selection survives paging, so it is kept as ids and read back in list order.
  const selected = filtered.filter((item) => selectedSet.has(item.item_id));

  // With a selection, the inspector walks the selection; without one it walks
  // the filtered list. Either way it is one candidate, never a count of them.
  const inspectorScope = selected.length ? selected : filtered;
  const inspectorScopeLabel = selected.length ? "已选" : "筛选结果";
  const inspectorIndex = inspectorScope.findIndex((item) => item.item_id === inspectedItemId);

  useEffect(() => {
    if (!selected.length || !inspectedItemId) return;
    if (selected.some((item) => item.item_id === inspectedItemId)) return;
    void openItem(selected[0].item_id);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inspectedItemId, selectedIds, items]);

  // Inspecting a candidate that lives on another page turns the table to it.
  useEffect(() => {
    if (!inspectedItemId) return;
    const index = filtered.findIndex((item) => item.item_id === inspectedItemId);
    if (index < 0) return;
    setPage(documentReviewPageOfIndex(index));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inspectedItemId, filtered]);

  function stepInspector(delta: number) {
    if (!inspectorScope.length) return;
    const next = inspectorIndex < 0
      ? inspectorScope[0]
      : inspectorScope[Math.min(Math.max(inspectorIndex + delta, 0), inspectorScope.length - 1)];
    if (next) void openItem(next.item_id);
  }

  function batchAcceptProblem(targets: DocumentDistillationReviewItem[]): { message: string; tableId?: string } | null {
    const missingEvidence = targets.filter((item) => item.evidence_count <= 0);
    if (missingEvidence.length) return { message: `${missingEvidence.length} 条候选缺少原文依据，不能批量保留` };
    const unconfirmed = new Set(targets.flatMap((item) => item.source_table_ids || []).filter((tableId) => unconfirmedTableIds.has(tableId)));
    if (unconfirmed.size) return { message: `${unconfirmed.size} 张来源表格尚未确认，请先完成原文核对`, tableId: [...unconfirmed][0] };
    return null;
  }

  function selectionScopeLabel(targets: DocumentDistillationReviewItem[]): string {
    const targetIds = new Set(targets.map((item) => item.item_id));
    if (filtered.length > 0 && filtered.length === targets.length && filtered.every((item) => targetIds.has(item.item_id))) {
      return "当前筛选结果";
    }
    if (pageItems.length > 0 && pageItems.length === targets.length && pageItems.every((item) => targetIds.has(item.item_id))) {
      return `第 ${currentPage} 页`;
    }
    return "手动选择";
  }

  async function applyDecision(targets: DocumentDistillationReviewItem[], action: Action, mode: "single" | "batch") {
    if (isCurrentVersion || !targets.length) return;
    if (action === "accept" && mode === "batch") {
      const problem = batchAcceptProblem(targets);
      if (problem) {
        setNotice(problem.message);
        setNoticeTableId(problem.tableId || "");
        return;
      }
      if (!window.confirm(`确认已逐条核对${selectionScopeLabel(targets)}中的 ${targets.length} 条候选，包括原文、页码和知识陈述，并批量保留？`)) return;
    }
    setBusy(mode === "single" ? targets[0].item_id : `batch-${action}`);
    setNotice("");
    setNoticeTableId("");
    const previous = targets.map((item) => ({ itemId: item.item_id, decision: decisionRecordById.get(item.item_id) }));
    try {
      await saveDocumentDistillationContentDecisions(
        runId,
        targets.map((item) => ({
          item_id: item.item_id,
          action,
          pdf_spot_check_passed: action === "accept",
          expected_item_hash: item.candidate_hash,
          expected_source_refs_hash: item.source_refs_hash,
          review_note: mode === "batch" ? "document workbench batch decision" : "document workbench decision",
        })),
        decisionsHash,
      );
      setUndoState({ label: `${mode === "batch" ? "批量" : ""}${ACTION_LABELS[action]} ${targets.length} 条`, previous });
      setSelectedIds([]);
      const next = await load();
      const nextDecisions = new Set(next.progress.decisions.map((value) => String(value.item_id)));
      const nextPending = sortDocumentReviewCandidates(next.items).find((item) => !nextDecisions.has(item.item_id));
      if (nextPending) await openItem(nextPending.item_id);
      else setInspectedItemId("");
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy("");
    }
  }

  async function saveEditedDecision(item: DocumentDistillationReviewItem) {
    if (!editedStatement.trim() || editedStatement.trim() === item.statement_text.trim()) {
      setNotice("修改后的陈述不能为空，也不能与原陈述完全相同。");
      return;
    }
    if (!editAttested) {
      setNotice("请先确认修改后的陈述仍由所示原文直接支持。");
      return;
    }
    setBusy(item.item_id);
    setNotice("");
    try {
      await saveDocumentDistillationContentDecisions(
        runId,
        [{
          item_id: item.item_id,
          action: "accept",
          revised_statement_text: editedStatement.trim(),
          reviewer_attested_source_support: true,
          pdf_spot_check_passed: true,
          expected_item_hash: item.candidate_hash,
          expected_source_refs_hash: item.source_refs_hash,
          review_note: "edited after source verification",
        }],
        decisionsHash,
      );
      setEditingItemId("");
      setEditedStatement("");
      setEditAttested(false);
      await load();
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy("");
    }
  }

  async function undoLastDecision() {
    if (isCurrentVersion || !undoState) return;
    setBusy("undo");
    setNotice("");
    setNoticeTableId("");
    try {
      await saveDocumentDistillationContentDecisions(
        runId,
        undoState.previous.map(({ itemId, decision }) => restoreDecisionPayload(itemId, decision)),
        decisionsHash,
      );
      setNotice(`已撤销：${undoState.label}`);
      setUndoState(null);
      setSelectedIds([]);
      await load();
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy("");
    }
  }

  /**
   * Hand the reviewed snapshot to whichever submit the parent injected.
   *
   * Any drift closes with the server's 409 message shown here and a reload; this
   * component never retries, never guesses a hash, and never publishes anything
   * on the target path.
   */
  async function runSubmit() {
    if (isCurrentVersion || !snapshot) return;
    setSubmitting(true);
    setNotice("");
    try {
      const message = submit.kind === "save-target"
        ? await submit.onSaveResult(snapshot)
        : await submit.onDirectPublish(snapshot);
      if (message) {
        setNotice(message);
        setUndoState(null);
      }
      await load();
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSubmitting(false);
    }
  }

  function toggleSelected(itemIds: string[], checked: boolean) {
    setSelectedIds((current) => {
      const next = new Set(current);
      for (const itemId of itemIds) checked ? next.add(itemId) : next.delete(itemId);
      return [...next];
    });
  }

  const inspected = items.find((item) => item.item_id === inspectedItemId) || null;
  const inspectedDetail = inspected ? details[inspected.item_id] : undefined;
  const inspectedTableId = inspected?.source_table_ids?.[0] || "";
  const inspectedTableCaption = inspectedTableId ? tableCaptionById.get(inspectedTableId) || "" : "";
  const inspectedAction = inspected ? decisionById.get(inspected.item_id) || "pending" : "pending";
  const batchAcceptBlocked = selected.length ? batchAcceptProblem(selected) : null;
  const pageIds = pageItems.map((item) => item.item_id);
  const pageAllSelected = pageIds.length > 0 && pageIds.every((itemId) => selectedSet.has(itemId));

  const decidedCount = progress?.decided_count || 0;
  const totalCount = progress?.candidate_count || items.length;
  const acceptedCount = progress?.accepted_count || 0;
  const rejectedCount = progress?.rejected_count || 0;
  const reviseCount = progress?.revise_count || 0;
  const pendingCount = Math.max(totalCount - decidedCount, 0);

  return (
    <div className="min-h-[560px]">
      <div className="sticky top-0 z-10 border-b border-faint bg-surface-raised px-5 py-3">
        <div className="grid gap-3 lg:grid-cols-[minmax(220px,1fr)_170px_170px_150px]">
          <div className="relative"><Search className="absolute left-3 top-2.5 size-4 text-muted-foreground" /><Input className="pl-9" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索知识陈述、适用对象或页码" /></div>
          <Select value={statusFilter} onValueChange={setStatusFilter}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="pending">待决定</SelectItem><SelectItem value="all">全部审核状态</SelectItem><SelectItem value="accept">已保留</SelectItem><SelectItem value="revise">稍后处理</SelectItem><SelectItem value="reject">已排除</SelectItem></SelectContent></Select>
          <Select value={typeFilter} onValueChange={setTypeFilter}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="all">全部知识类型</SelectItem>{types.map((value) => <SelectItem key={value} value={value}>{documentDistillationItemTypeLabel(value)}</SelectItem>)}</SelectContent></Select>
          <Select value={alignmentFilter} onValueChange={setAlignmentFilter}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="all">全部原文状态</SelectItem><SelectItem value="exact">精确定位</SelectItem></SelectContent></Select>
        </div>
        {groundedCoverage ? <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground" data-testid="grounded-coverage-summary">
          <Badge variant={groundedCoverage.coverage?.complete ? "success" : "warning"}>{groundedCoverage.coverage?.complete ? "原文覆盖完整" : "原文覆盖不完整"}</Badge>
          <span>已处理 {groundedCoverage.coverage?.processed_units ?? 0}/{groundedCoverage.coverage?.eligible_units ?? 0} 个来源单元</span>
          <span>精确候选 {groundedCoverage.verified_fact_count ?? 0} 条 · 待复核 {groundedCoverage.review_required_fact_count ?? 0} 条</span>
        </div> : null}
        {isCurrentVersion ? <p className="mt-2 text-xs text-muted-foreground">当前发布版本仅供查看；如需调整知识，请重新解析当前文件。</p> : null}
      </div>

      {/* Candidate table in the middle, one evidence inspector on the right. The
          page owns the target queue column; this component owns these two, so no
          grid spans a DOM boundary. Below 2xl they fall back to 候选 → 证据. */}
      <div className="2xl:grid 2xl:grid-cols-[minmax(0,1.15fr)_minmax(330px,0.8fr)] 2xl:items-start">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2 border-b border-faint px-5 py-2 text-xs text-muted-foreground" data-testid="review-table-toolbar">
          <span>筛选结果 {filtered.length} 条</span>
          {selected.length ? <>
            <span className="font-medium text-foreground" data-testid="review-selection-count">已选 {selected.length} 条</span>
            {/* Only a selection that is entirely source-backed and free of
                unconfirmed tables may be kept in one action; anything else is
                disabled with the reason next to it, not refused on click. */}
            <Button size="sm" data-testid="batch-accept" title={batchAcceptBlocked?.message} disabled={Boolean(busy) || isCurrentVersion || Boolean(batchAcceptBlocked)} onClick={() => void applyDecision(selected, "accept", "batch")}><Check className="size-4" />批量保留已选 {selected.length} 条</Button>
            <Button size="sm" variant="outline" data-testid="batch-reject" disabled={Boolean(busy) || isCurrentVersion} onClick={() => void applyDecision(selected, "reject", "batch")}><X className="size-4" />批量排除已选 {selected.length} 条</Button>
            <Button size="sm" variant="ghost" data-testid="batch-revise" disabled={Boolean(busy) || isCurrentVersion} onClick={() => void applyDecision(selected, "revise", "batch")}>稍后处理</Button>
            <Button size="sm" variant="ghost" onClick={() => setSelectedIds([])}>清空选择</Button>
            {batchAcceptBlocked ? <span data-testid="batch-accept-blocked">{batchAcceptBlocked.message}</span> : null}
          </> : null}
          {/* Undo lives here only: one place for both single and batch. */}
          {undoState ? <Button className="ml-auto" size="sm" variant="ghost" data-testid="review-undo" disabled={busy === "undo" || isCurrentVersion} onClick={() => void undoLastDecision()}>{busy === "undo" ? <Loader2 className="size-4 animate-spin" /> : <RotateCcw className="size-4" />}撤销最近操作</Button> : null}
        </div>

        <table className="w-full table-fixed border-collapse text-left" data-testid="review-candidate-table">
          <caption className="sr-only">候选知识列表，按最小页码排序，每页 {DOCUMENT_REVIEW_PAGE_SIZE} 条</caption>
          <thead>
            <tr className="border-b border-faint bg-surface-subtle/50 text-xs text-muted-foreground">
              <th scope="col" className="w-10 px-3 py-2">
                <Checkbox aria-label={`选择本页 ${pageIds.length} 条`} disabled={isCurrentVersion || !pageIds.length} checked={pageAllSelected} onCheckedChange={(value) => toggleSelected(pageIds, value === true)} />
              </th>
              <th scope="col" className="w-20 px-3 py-2 font-medium">状态</th>
              <th scope="col" className="w-24 px-3 py-2 font-medium">类型</th>
              <th scope="col" className="px-3 py-2 font-medium">候选内容</th>
              <th scope="col" className="w-36 px-3 py-2 font-medium">依据</th>
              <th scope="col" className="w-28 px-3 py-2 font-medium">原文位置</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-faint">
            {pageItems.map((item) => {
              const action = decisionById.get(item.item_id) || "pending";
              const subject = formatRecordValues(item.subject);
              const sameTextCount = duplicateTextCounts.get(normalizedStatement(item.statement_text)) || 0;
              const inspecting = inspectedItemId === item.item_id;
              const pendingTable = (item.source_table_ids || []).some((tableId) => unconfirmedTableIds.has(tableId));
              return <tr key={item.item_id} id={`review-item-${item.item_id}`} data-testid={`review-row-${item.item_id}`} data-inspected={inspecting ? "true" : undefined} className={inspecting ? "bg-surface-subtle/40" : ""}>
                <td className="px-3 py-3 align-top">
                  <Checkbox aria-label={`选择候选：${rowLabel(item)}`} disabled={isCurrentVersion} checked={selectedSet.has(item.item_id)} onCheckedChange={(value) => toggleSelected([item.item_id], value === true)} />
                </td>
                <td className="px-3 py-3 align-top text-xs"><Badge variant={action === "accept" ? "success" : action === "pending" ? "secondary" : "outline"}>{STATUS_LABELS[action] || "需要检查"}</Badge></td>
                <td className="px-3 py-3 align-top text-xs text-muted-foreground">{item.group_label || documentDistillationItemTypeLabel(item.item_type)}</td>
                <td className="min-w-0 px-3 py-3 align-top">
                  <button type="button" className="w-full text-left" aria-label={`查看证据：${rowLabel(item)}`} aria-current={inspecting ? "true" : undefined} onClick={() => void openItem(item.item_id)}>
                    <span className="block text-sm leading-6">{item.statement_text || "该候选缺少可审核陈述"}</span>
                    {subject ? <span className="mt-1 block text-xs text-muted-foreground">适用：{subject}</span> : null}
                    {sameTextCount > 1 ? <span className="mt-1 block text-xs text-muted-foreground">同文案，条件可能不同</span> : null}
                  </button>
                </td>
                {/* Only fields the API really has: an evidence count, a table
                    source flag and the table spot-check state. No 强/中/弱. */}
                <td className="px-3 py-3 align-top text-xs text-muted-foreground">
                  <span className="block">原文依据 {item.evidence_count} 条</span>
                  {item.has_table_source ? <span className="mt-1 block">表格依据</span> : null}
                  {item.alignment_status === "exact" ? <span className="mt-1 block text-success-fg">精确定位</span> : null}
                  {pendingTable ? <span className="mt-1 block">表格待核对</span> : null}
                </td>
                <td className="px-3 py-3 align-top text-xs text-muted-foreground">{formatPages(item)}</td>
              </tr>;
            })}
          </tbody>
        </table>
        {filtered.length === 0 ? <div className="px-5 py-14 text-center text-sm text-muted-foreground">没有符合当前筛选条件的候选知识。</div> : null}
        {/* Client-side paging for readability; it never changes the API result,
            the candidate order or any saved decision. */}
        {filtered.length ? <div className="flex flex-wrap items-center gap-2 border-t border-faint px-5 py-2 text-xs text-muted-foreground" data-testid="review-table-pager">
          <span>第 {currentPage}/{pageCount} 页 · 共 {filtered.length} 条</span>
          <Button size="sm" variant="ghost" aria-label="上一页候选" disabled={currentPage <= 1} onClick={() => setPage(currentPage - 1)}><ChevronLeft className="size-4" />上一页</Button>
          <Button size="sm" variant="ghost" aria-label="下一页候选" disabled={currentPage >= pageCount} onClick={() => setPage(currentPage + 1)}>下一页<ChevronRight className="size-4" /></Button>
        </div> : null}
      </div>

      <aside className="border-t border-faint px-5 py-4 2xl:sticky 2xl:top-28 2xl:max-h-[calc(100vh-13rem)] 2xl:overflow-auto 2xl:border-l 2xl:border-t-0" data-testid="review-evidence-inspector">
        {!inspected ? <p className="text-sm text-muted-foreground">选择左侧任意候选，这里显示它的陈述、适用条件和原文摘录。</p>
          : <div className="space-y-5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-medium" data-testid="inspector-position">当前查看 {inspectorIndex >= 0 ? inspectorIndex + 1 : 1}/{inspectorScope.length}（{inspectorScopeLabel}）</span>
              <Button className="ml-auto" size="sm" variant="ghost" aria-label="上一条候选" disabled={inspectorIndex <= 0} onClick={() => stepInspector(-1)}><ChevronLeft className="size-4" />上一条</Button>
              <Button size="sm" variant="ghost" aria-label="下一条候选" disabled={inspectorIndex < 0 || inspectorIndex >= inspectorScope.length - 1} onClick={() => stepInspector(1)}>下一条<ChevronRight className="size-4" /></Button>
            </div>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="text-xs font-medium text-muted-foreground">{documentDistillationItemTypeLabel(inspected.item_type)} · {formatPages(inspected)} · {STATUS_LABELS[inspectedAction] || "待决定"}</div>
                <p className="mt-1 text-sm leading-6">{inspectedDetail?.claim_text || inspected.statement_text}</p>
                {inspectedDetail && formatRecordValues(inspectedDetail.condition_expression) ? <p className="mt-2 text-xs text-muted-foreground">适用条件：{formatRecordValues(inspectedDetail.condition_expression)}</p> : null}
                {inspectedTableId ? <p className="mt-2 text-xs text-muted-foreground">表格位置：{inspectedTableCaption || inspectedTableId}{unconfirmedTableIds.has(inspectedTableId) ? " · 表格待核对" : ""}</p> : null}
              </div>
              {inspectedTableId && onOpenTable ? <Button size="sm" variant="outline" onClick={() => onOpenTable(inspectedTableId, inspected.item_id)}><Table2 className="size-4" />查看表格原文</Button> : null}
            </div>

            {/* 保留 / 排除 are the decision; edit-then-keep and 稍后处理 stay,
                one level down. 撤销 is in the table toolbar, not duplicated. */}
            <div className="flex flex-wrap gap-2" data-testid="inspector-actions">
              <Button aria-label={`保留：${rowLabel(inspected)}`} size="sm" disabled={isCurrentVersion || busy === inspected.item_id} onClick={() => void applyDecision([inspected], "accept", "single")}><Check className="size-4" />保留</Button>
              <Button aria-label={`排除：${rowLabel(inspected)}`} size="sm" variant={inspectedAction === "reject" ? "secondary" : "outline"} disabled={isCurrentVersion || busy === inspected.item_id} onClick={() => void applyDecision([inspected], "reject", "single")}><X className="size-4" />排除</Button>
              <Button aria-label={`编辑后保留：${rowLabel(inspected)}`} size="sm" variant="ghost" disabled={isCurrentVersion || busy === inspected.item_id} onClick={() => {
                setEditingItemId(inspected.item_id);
                setEditedStatement(String(decisionRecordById.get(inspected.item_id)?.revised_statement_text || inspected.statement_text));
                setEditAttested(false);
              }}><Pencil className="size-4" />编辑后保留</Button>
              <Button aria-label={`稍后处理：${rowLabel(inspected)}`} size="sm" variant={inspectedAction === "revise" ? "secondary" : "ghost"} disabled={isCurrentVersion || busy === inspected.item_id} onClick={() => void applyDecision([inspected], "revise", "single")}>稍后处理</Button>
            </div>

            {!inspectedDetail ? <div className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" />加载完整证据</div>
              : inspectedDetail.source_refs.map((ref, index) => <div key={index} className="border-l-2 border-border pl-4">
                <div className="mb-1 text-xs text-muted-foreground">原文依据 {index + 1} · {sourcePositionLabel(ref)}{ref.paragraph_id ? ` · 段落 ${String(ref.paragraph_id)}` : ""}{ref.alignment_status === "exact" ? " · 精确定位" : ""}</div>
                {formatHeaderPaths(ref) ? <p className="mb-2 text-xs text-muted-foreground">表头路径：{formatHeaderPaths(ref)}</p> : null}
                <p className="max-h-72 overflow-auto whitespace-pre-wrap text-sm leading-6">{String(ref.quote_text || "")}</p>
              </div>)}

            {editingItemId === inspected.item_id ? <div className="space-y-3 rounded-md border p-3">
              <div className="text-xs font-medium text-muted-foreground">修改陈述</div>
              <Textarea value={editedStatement} onChange={(event) => setEditedStatement(event.target.value)} rows={4} />
              <label className="flex items-start gap-2 text-sm"><Checkbox checked={editAttested} onCheckedChange={(value) => setEditAttested(value === true)} /><span>我已核对原文，修改后的陈述仍由所示原文直接支持。</span></label>
              <div className="flex justify-end gap-2"><Button variant="ghost" onClick={() => setEditingItemId("")}>取消</Button><Button disabled={!editAttested || busy === inspected.item_id} onClick={() => void saveEditedDecision(inspected)}>{busy === inspected.item_id ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}保存并保留</Button></div>
            </div> : null}
          </div>}
      </aside>
      </div>

      {/* N = A + R + S and P = M − N, in one phrasing, from the server counts. */}
      <div className="sticky bottom-0 z-10 border-t border-faint bg-surface-raised px-5 py-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="text-sm" data-testid="review-progress-summary">
            <span className="font-medium">已审核 {decidedCount}/{totalCount}</span>
            <span className="ml-3 text-muted-foreground">待处理 {pendingCount} · 保留 {acceptedCount}（其中编辑后 {progress?.edited_accepted_count || 0}） · 排除 {rejectedCount} · 稍后处理 {reviseCount}</span>
          </div>
          {/* Saving a target is not publishing: it stores this target's own work
              result and leaves the document's current 整理结果 untouched. Only
              合并发布 replaces that, and its trigger is injected by the page. */}
          <div className="w-full text-left text-xs text-muted-foreground lg:min-w-0 lg:flex-1 lg:text-right" data-testid="review-publish-hint">{canSubmit ? (submit.kind === "save-target" ? "保存后这个目标可以参加合并发布；当前整理结果不变" : "仅保留的知识进入新版本") : blockReason}</div>
          {mergeAction}
          {isCurrentVersion ? <Badge variant="success"><Check className="mr-1 size-3" />当前版本已发布</Badge> : <Button data-testid="review-primary-action" disabled={!canSubmit || submitting} onClick={() => void runSubmit()}>{submitting ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}{submit.kind === "save-target" ? `保存这个目标的 ${acceptedCount} 条保留内容` : `发布 ${acceptedCount} 条保留内容`}</Button>}
        </div>
      </div>
      {notice ? <div className="flex flex-wrap items-center justify-between gap-2 border-t px-5 py-3 text-sm text-muted-foreground"><span>{notice}</span>{noticeTableId && onOpenTable ? <Button size="sm" variant="outline" onClick={() => onOpenTable(noticeTableId, "")}><Table2 className="size-4" />打开对应原文核对</Button> : null}</div> : null}
    </div>
  );
}
