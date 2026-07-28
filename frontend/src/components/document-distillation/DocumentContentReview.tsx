"use client";

import React from "react";
import { useEffect, useMemo, useState } from "react";
import {
  Check,
  ChevronDown,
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
  publishReviewedDocumentVersion,
  saveDocumentDistillationContentDecisions,
  type DocumentDistillationEvidenceDetail,
  type DocumentDistillationReviewItem,
  type DocumentDistillationReviewProgress,
  type DocumentSourceCoverage,
} from "@/lib/api";
import { documentDistillationItemTypeLabel } from "@/lib/document-distillation-workbench";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

type Action = "accept" | "revise" | "reject";
type StoredDecision = Record<string, unknown>;
type ReviewGroup = {
  groupId: string;
  label: string;
  pageNumbers: number[];
  items: DocumentDistillationReviewItem[];
};
type UndoState = {
  label: string;
  previous: Array<{ itemId: string; decision?: StoredDecision }>;
};

const ACTION_LABELS: Record<string, string> = {
  accept: "保留",
  revise: "稍后处理",
  reject: "不采用",
  merge: "已合并",
  pending: "未审核",
};

function normalizedStatement(value: string): string {
  return value.trim().replace(/\s+/g, " ");
}

function firstPage(item: DocumentDistillationReviewItem): number {
  return item.page_numbers.find((value) => Number.isFinite(value)) || 0;
}

function groupIdFor(item: DocumentDistillationReviewItem): string {
  if (item.source_table_ids?.length) return `table:${item.source_table_ids.join("+")}`;
  return `page:${firstPage(item)}`;
}

function formatRecordValues(value: Record<string, unknown>): string {
  const values = Object.values(value).flatMap((item) => {
    if (typeof item === "string" || typeof item === "number") return [String(item)];
    if (Array.isArray(item)) return item.filter((entry) => typeof entry === "string" || typeof entry === "number").map(String);
    return [];
  });
  return [...new Set(values.map((item) => item.trim()).filter(Boolean))].join("、");
}

function formatHeaderPaths(ref: Record<string, unknown>): string {
  const raw = ref.cell_header_paths;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return "";
  return [
    ...new Set(
      Object.values(raw)
        .filter(Array.isArray)
        .map((path) => path.map(String).filter(Boolean).join(" › "))
        .filter(Boolean),
    ),
  ].join("；");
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

export function DocumentContentReview({
  documentId,
  runId,
  currentVersionId,
  targetExpectedCurrentVersionId,
  isCurrentVersion = false,
  initialItemId,
  onOpenTable,
  onChanged,
  currentDerivedItemCount = 0,
}: {
  documentId: string;
  runId: string;
  currentVersionId?: string | null;
  targetExpectedCurrentVersionId?: string | null;
  isCurrentVersion?: boolean;
  initialItemId?: string;
  onOpenTable?: (tableId: string, itemId: string) => void;
  onChanged: () => Promise<void>;
  currentDerivedItemCount?: number;
}) {
  const [items, setItems] = useState<DocumentDistillationReviewItem[]>([]);
  const [progress, setProgress] = useState<DocumentDistillationReviewProgress | null>(null);
  const [decisionsHash, setDecisionsHash] = useState("");
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("pending");
  const [typeFilter, setTypeFilter] = useState("all");
  const [expandedItemId, setExpandedItemId] = useState(initialItemId || "");
  const [expandedGroupId, setExpandedGroupId] = useState("");
  const [details, setDetails] = useState<Record<string, DocumentDistillationEvidenceDetail>>({});
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [busy, setBusy] = useState("");
  const [publishing, setPublishing] = useState(false);
  const [canPublish, setCanPublish] = useState(false);
  const [blockReason, setBlockReason] = useState("");
  const [sourceCoverage, setSourceCoverage] = useState<DocumentSourceCoverage | null>(null);
  const [unconfirmedTableIds, setUnconfirmedTableIds] = useState<Set<string>>(new Set());
  const [notice, setNotice] = useState("");
  const [noticeTableId, setNoticeTableId] = useState("");
  const [undoState, setUndoState] = useState<UndoState | null>(null);
  const [editingItemId, setEditingItemId] = useState("");
  const [editedStatement, setEditedStatement] = useState("");
  const [editAttested, setEditAttested] = useState(false);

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
    const ready = !isCurrentVersion
      && nextProgress.complete
      && nextProgress.accepted_count > 0
      && status.coverage?.review_ready === true
      && (targeted || nextSourceCoverage?.blocking_unit_count === 0)
      && (targeted || nextUnconfirmedTables.size === 0)
      && status.go_qualified === true;
    setCanPublish(ready);
    setBlockReason(isCurrentVersion
      ? "该处理批次已经发布为当前版本"
      : !nextProgress.complete
        ? `还有 ${nextProgress.pending_count} 条候选未审核`
        : nextProgress.revise_count > 0
          ? `还有 ${nextProgress.revise_count} 条稍后处理项，需改为审核通过或不采用后才能发布`
          : nextProgress.accepted_count === 0
            ? "至少审核通过一条知识后才能发布"
            : status.coverage?.review_ready !== true
              ? "原文核对尚未完成"
              : !targeted && !nextSourceCoverage
                ? coverageError || "原文核对结果尚未生成，请先返回概览完成处理"
                : !targeted && Number(nextSourceCoverage?.blocking_unit_count || 0) > 0
                  ? `原文仍有 ${nextSourceCoverage?.blocking_unit_count || 0} 项待处理`
                  : !targeted && nextUnconfirmedTables.size > 0
                    ? `还有 ${nextUnconfirmedTables.size} 张引用表格未确认结构，请进入原文核对`
                    : status.go_qualified !== true
                      ? "审核决定尚未满足发布条件"
                      : "");
    return { items: review.items, progress: nextProgress, decisionsHash: review.decisions_hash };
  }

  useEffect(() => {
    setSelectedIds([]);
    setUndoState(null);
    void load().catch((cause) => setNotice(cause instanceof Error ? cause.message : String(cause)));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isCurrentVersion, runId]);

  useEffect(() => {
    setSelectedIds([]);
  }, [query, statusFilter, typeFilter]);

  useEffect(() => {
    if (initialItemId) setExpandedItemId(initialItemId);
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
  const filtered = useMemo(() => items.filter((item) => {
    const action = decisionById.get(item.item_id) || "pending";
    const text = `${item.statement_text} ${item.group_label || ""} ${item.page_numbers.join(" ")} ${formatRecordValues(item.subject)}`.toLowerCase();
    return (!query.trim() || text.includes(query.trim().toLowerCase()))
      && (statusFilter === "all" || action === statusFilter)
      && (typeFilter === "all" || item.item_type === typeFilter);
  }), [decisionById, items, query, statusFilter, typeFilter]);
  const tableCaptionById = useMemo(() => new Map(
    (sourceCoverage?.table_summaries || []).map((table) => [table.table_id, table.caption.filter(Boolean).join(" · ")]),
  ), [sourceCoverage?.table_summaries]);
  const groups = useMemo(() => {
    const byId = new Map<string, DocumentDistillationReviewItem[]>();
    for (const item of filtered) {
      const groupId = groupIdFor(item);
      byId.set(groupId, [...(byId.get(groupId) || []), item]);
    }
    return [...byId].map(([groupId, groupItems]): ReviewGroup => {
      const pageNumbers = [...new Set(groupItems.flatMap((item) => item.page_numbers))].sort((a, b) => a - b);
      const tableIds = groupItems[0]?.source_table_ids || [];
      const caption = tableIds.map((tableId) => tableCaptionById.get(tableId)).find(Boolean);
      const label = tableIds.length ? caption || "表格内容" : pageNumbers.length ? `第 ${pageNumbers[0]} 页` : "页码待确认";
      return {
        groupId,
        label,
        pageNumbers,
        items: [...groupItems].sort((left, right) => normalizedStatement(left.statement_text).localeCompare(normalizedStatement(right.statement_text), "zh-CN") || left.item_id.localeCompare(right.item_id)),
      };
    }).sort((left, right) => (left.pageNumbers[0] || 0) - (right.pageNumbers[0] || 0) || left.label.localeCompare(right.label, "zh-CN"));
  }, [filtered, tableCaptionById]);

  useEffect(() => {
    if (!expandedGroupId && groups[0]) setExpandedGroupId(groups[0].groupId);
    else if (expandedGroupId && !groups.some((group) => group.groupId === expandedGroupId)) setExpandedGroupId(groups[0]?.groupId || "");
  }, [expandedGroupId, groups]);

  async function openItem(itemId: string, knownItem?: DocumentDistillationReviewItem) {
    setExpandedItemId(itemId);
    const item = knownItem || items.find((value) => value.item_id === itemId);
    if (item) setExpandedGroupId(groupIdFor(item));
    if (!details[itemId]) {
      try {
        const detail = await getDocumentDistillationEvidenceDetail(runId, itemId);
        setDetails((current) => ({ ...current, [itemId]: detail }));
      } catch (cause) {
        setNotice(cause instanceof Error ? cause.message : String(cause));
      }
    }
  }

  async function toggleDetail(itemId: string) {
    if (expandedItemId === itemId) {
      setExpandedItemId("");
      return;
    }
    await openItem(itemId);
  }

  function selectedItems(): DocumentDistillationReviewItem[] {
    const selected = new Set(selectedIds);
    return filtered.filter((item) => selected.has(item.item_id));
  }

  function batchAcceptProblem(targets: DocumentDistillationReviewItem[]): { message: string; tableId?: string } | null {
    const missingEvidence = targets.filter((item) => item.evidence_count <= 0);
    if (missingEvidence.length) return { message: `${missingEvidence.length} 条候选缺少原文依据，不能批量通过` };
    const unconfirmed = new Set(targets.flatMap((item) => item.source_table_ids || []).filter((tableId) => unconfirmedTableIds.has(tableId)));
    if (unconfirmed.size) return { message: `${unconfirmed.size} 张来源表格尚未确认，请先完成原文核对`, tableId: [...unconfirmed][0] };
    return null;
  }

  function selectionScopeLabel(targets: DocumentDistillationReviewItem[]): string {
    const targetIds = new Set(targets.map((item) => item.item_id));
    if (filtered.length > 0 && filtered.every((item) => targetIds.has(item.item_id)) && filtered.length === targets.length) {
      return "当前筛选结果";
    }
    const exactGroup = groups.find((group) => group.items.length === targets.length && group.items.every((item) => targetIds.has(item.item_id)));
    if (exactGroup) return `“${exactGroup.label}”分组`;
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
      if (!window.confirm(`确认已逐条核对${selectionScopeLabel(targets)}中的 ${targets.length} 条候选，包括原文、页码和知识陈述，并批量审核通过？`)) return;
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
      const nextPending = next.items.find((item) => !nextDecisions.has(item.item_id));
      if (nextPending) await openItem(nextPending.item_id, nextPending);
      else setExpandedItemId("");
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

  async function publish() {
    if (isCurrentVersion) return;
    setPublishing(true);
    setNotice("");
    try {
      const preview = await publishReviewedDocumentVersion(documentId, runId, {
        apply: false,
        expected_current_version_id: targetExpectedCurrentVersionId || null,
      });
      const itemCount = Number(preview.imported_item_count || preview.item_count || progress?.accepted_count || 0);
      const regression = preview.coverage_regression as { regression?: boolean; reasons?: string[] } | undefined;
      const regressionWarning = regression?.regression
        ? `\n\n检测到原文范围缩小：${(regression.reasons || []).join("、")}。继续将确认使用本次范围。`
        : "";
      const replacementWarning = currentVersionId
        ? `\n\n这会替换当前整理结果（${currentDerivedItemCount} 条）。`
        : "";
      if (!window.confirm(`将 ${itemCount} 条保留内容发布为当前整理结果？不采用的候选不会进入问答。${replacementWarning}${regressionWarning}`)) return;
      const result = await publishReviewedDocumentVersion(documentId, runId, {
        apply: true,
        expected_current_version_id: targetExpectedCurrentVersionId || null,
        expected_scope_hash: typeof preview.scope_hash === "string" ? preview.scope_hash : undefined,
        expected_decisions_hash: typeof preview.decisions_hash === "string" ? preview.decisions_hash : undefined,
        expected_parse_run_id: typeof preview.parse_run_id === "string" ? preview.parse_run_id : sourceCoverage?.parse_run_id,
        expected_coverage_state_hash: typeof preview.coverage_state_hash === "string" ? preview.coverage_state_hash : sourceCoverage?.coverage_state_hash,
        expected_table_asset_hash: typeof preview.table_asset_hash === "string" ? preview.table_asset_hash : sourceCoverage?.table_asset_hash || undefined,
        allow_coverage_regression: regression?.regression === true,
      });
      setNotice(result.already_applied ? "该审核结果已经发布，无需重复操作。" : "已发布为当前版本，可进入测试问答。");
      setUndoState(null);
      await load();
      await onChanged();
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setPublishing(false);
    }
  }

  function toggleSelected(itemIds: string[], checked: boolean) {
    setSelectedIds((current) => {
      const next = new Set(current);
      for (const itemId of itemIds) checked ? next.add(itemId) : next.delete(itemId);
      return [...next];
    });
  }

  const selected = selectedItems();
  const filteredIds = filtered.map((item) => item.item_id);
  // The one candidate the evidence inspector is showing.
  const inspected = items.find((item) => item.item_id === expandedItemId) || null;
  const inspectedDetail = inspected ? details[inspected.item_id] : undefined;
  const inspectedTableId = inspected?.source_table_ids?.[0] || "";
  const batchAcceptBlocked = selected.length ? batchAcceptProblem(selected) : null;

  return (
    <div className="min-h-[560px]">
      <div className="sticky top-0 z-10 border-b border-faint bg-surface-raised px-5 py-3">
        <div className="grid gap-3 lg:grid-cols-[minmax(220px,1fr)_170px_170px]">
          <div className="relative"><Search className="absolute left-3 top-2.5 size-4 text-muted-foreground" /><Input className="pl-9" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索知识陈述、适用对象或页码" /></div>
          <Select value={statusFilter} onValueChange={setStatusFilter}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="pending">未审核</SelectItem><SelectItem value="all">全部审核状态</SelectItem><SelectItem value="accept">已通过</SelectItem><SelectItem value="revise">稍后处理</SelectItem><SelectItem value="reject">不采用</SelectItem></SelectContent></Select>
          <Select value={typeFilter} onValueChange={setTypeFilter}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="all">全部知识类型</SelectItem>{types.map((value) => <SelectItem key={value} value={value}>{documentDistillationItemTypeLabel(value)}</SelectItem>)}</SelectContent></Select>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span>当前结果 {filtered.length} 条</span>
          <Button type="button" size="sm" variant="ghost" disabled={isCurrentVersion || !filtered.length} onClick={() => toggleSelected(filteredIds, true)}>选择当前结果</Button>
          {selectedIds.length ? <Button type="button" size="sm" variant="ghost" onClick={() => setSelectedIds([])}>清空选择</Button> : null}
        </div>
        {isCurrentVersion ? <p className="mt-2 text-xs text-muted-foreground">当前发布版本仅供查看；如需调整知识，请重新解析新版本。</p> : null}
      </div>

      {/* Candidates left, evidence right. One inspector node, not a copy of the
          row detail: on a narrow screen the grid collapses and the same node
          simply follows the list in document order. */}
      <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(320px,420px)] lg:items-start">
      <div className="min-w-0">
        {groups.map((group) => {
          const open = expandedGroupId === group.groupId;
          const groupIds = group.items.map((item) => item.item_id);
          const selectedCount = groupIds.filter((itemId) => selectedIds.includes(itemId)).length;
          const pendingCount = group.items.filter((item) => !decisionById.has(item.item_id)).length;
          const acceptedCount = group.items.filter((item) => decisionById.get(item.item_id) === "accept").length;
          return <section key={group.groupId} className="border-b" data-testid={`review-group-${group.groupId}`}>
            <div className="flex flex-wrap items-center gap-3 bg-surface-subtle/50 px-5 py-3">
              <Checkbox aria-label={`选择${group.label}全部候选`} disabled={isCurrentVersion} checked={selectedCount === groupIds.length && groupIds.length > 0} onCheckedChange={(value) => toggleSelected(groupIds, value === true)} />
              <button type="button" className="flex min-w-0 flex-1 items-center gap-2 text-left" onClick={() => setExpandedGroupId(open ? "" : group.groupId)} aria-expanded={open}>
                {open ? <ChevronDown className="size-4 shrink-0" /> : <ChevronRight className="size-4 shrink-0" />}
                <span className="truncate text-sm font-semibold">{group.label}</span>
              </button>
              <div className="flex flex-wrap gap-3 text-xs text-muted-foreground"><span>{group.items.length} 条</span><span>未审核 {pendingCount}</span><span>已通过 {acceptedCount}</span>{group.pageNumbers.length ? <span>第 {group.pageNumbers.join(", ")} 页</span> : null}</div>
            </div>
            {open ? <div className="divide-y divide-faint">
              {group.items.map((item) => {
                const action = decisionById.get(item.item_id) || "pending";
                const subject = formatRecordValues(item.subject);
                const sameTextCount = duplicateTextCounts.get(normalizedStatement(item.statement_text)) || 0;
                return <article key={item.item_id} id={`review-item-${item.item_id}`} className={expandedItemId === item.item_id ? "bg-surface-subtle/30" : ""}>
                  <div className="grid gap-3 px-5 py-4 lg:grid-cols-[auto_minmax(0,1fr)_auto] lg:items-start">
                    <Checkbox aria-label={`选择候选：${item.statement_text.slice(0, 32)}`} disabled={isCurrentVersion} checked={selectedIds.includes(item.item_id)} onCheckedChange={(value) => toggleSelected([item.item_id], value === true)} />
                    <button type="button" className="min-w-0 text-left" onClick={() => void toggleDetail(item.item_id)} aria-expanded={expandedItemId === item.item_id}>
                      <div className="flex items-start gap-2">
                        {expandedItemId === item.item_id ? <ChevronDown className="mt-1 size-4 shrink-0 text-muted-foreground" /> : <ChevronRight className="mt-1 size-4 shrink-0 text-muted-foreground" />}
                        <div className="min-w-0">
                          <p className="text-sm font-medium leading-6">{item.statement_text || "该候选缺少可审核陈述"}</p>
                          <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground"><span>{item.group_label || documentDistillationItemTypeLabel(item.item_type)}</span>{subject ? <span>适用：{subject}</span> : null}<span>第 {item.page_numbers.join(", ") || "-"} 页</span><span>{item.evidence_count} 条依据</span>{item.has_table_source ? <Badge variant="outline"><Table2 className="mr-1 size-3" />表格依据</Badge> : null}{sameTextCount > 1 ? <Badge variant="outline">同文案，条件可能不同</Badge> : null}<Badge variant={action === "accept" ? "success" : action === "pending" ? "secondary" : "outline"}>{ACTION_LABELS[action] || "需要检查"}</Badge></div>
                        </div>
                      </div>
                    </button>
                    <div className="flex flex-wrap gap-2 lg:justify-end">
                      <Button aria-label={`保留：${item.statement_text.slice(0, 32)}`} size="sm" variant={action === "accept" ? "default" : "outline"} disabled={isCurrentVersion || busy === item.item_id} onClick={() => void applyDecision([item], "accept", "single")}><Check className="size-4" />保留</Button>
                      <Button aria-label={`编辑后保留：${item.statement_text.slice(0, 32)}`} size="sm" variant="outline" disabled={isCurrentVersion || busy === item.item_id} onClick={() => {
                        setEditingItemId(item.item_id);
                        setEditedStatement(String(decisionRecordById.get(item.item_id)?.revised_statement_text || item.statement_text));
                        setEditAttested(false);
                        void openItem(item.item_id, item);
                      }}><Pencil className="size-4" />编辑后保留</Button>
                      <Button aria-label={`稍后处理：${item.statement_text.slice(0, 32)}`} size="sm" variant={action === "revise" ? "secondary" : "ghost"} disabled={isCurrentVersion || busy === item.item_id} onClick={() => void applyDecision([item], "revise", "single")}>稍后处理</Button>
                      <Button aria-label={`不采用：${item.statement_text.slice(0, 32)}`} size="sm" variant={action === "reject" ? "secondary" : "ghost"} disabled={isCurrentVersion || busy === item.item_id} onClick={() => void applyDecision([item], "reject", "single")}><X className="size-4" />不采用</Button>
                    </div>
                  </div>
                </article>;
              })}
            </div> : null}
          </section>;
        })}
        {groups.length === 0 ? <div className="px-5 py-14 text-center text-sm text-muted-foreground">没有符合当前筛选条件的候选知识。</div> : null}
      </div>

      <aside className="border-t border-faint px-5 py-4 lg:sticky lg:top-28 lg:max-h-[calc(100vh-13rem)] lg:overflow-auto lg:border-l lg:border-t-0" data-testid="review-evidence-inspector">
        {!inspected ? <p className="text-sm text-muted-foreground">选择左侧任意候选，这里显示它的陈述、适用条件和原文摘录。</p>
          : !inspectedDetail ? <div className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" />加载完整证据</div>
          : <div className="space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-3"><div className="min-w-0"><div className="text-xs font-medium text-muted-foreground">候选知识 · 第 {inspected.page_numbers.join(", ") || "-"} 页</div><p className="mt-1 text-sm leading-6">{inspectedDetail.claim_text}</p>{formatRecordValues(inspectedDetail.condition_expression) ? <p className="mt-2 text-xs text-muted-foreground">适用条件：{formatRecordValues(inspectedDetail.condition_expression)}</p> : null}</div>{inspectedTableId && onOpenTable ? <Button size="sm" variant="outline" onClick={() => onOpenTable(inspectedTableId, inspected.item_id)}><Table2 className="size-4" />查看表格原文</Button> : null}</div>
            {inspectedDetail.source_refs.map((ref, index) => <div key={index} className="border-l-2 border-border pl-4"><div className="mb-1 text-xs text-muted-foreground">原文依据 {index + 1} · 第 {String(ref.page_no || "-")} 页</div>{formatHeaderPaths(ref) ? <p className="mb-2 text-xs text-muted-foreground">表头路径：{formatHeaderPaths(ref)}</p> : null}<p className="max-h-72 overflow-auto whitespace-pre-wrap text-sm leading-6">{String(ref.quote_text || "")}</p></div>)}
            {editingItemId === inspected.item_id ? <div className="space-y-3 rounded-md border p-3">
              <div className="text-xs font-medium text-muted-foreground">修改陈述</div>
              <Textarea value={editedStatement} onChange={(event) => setEditedStatement(event.target.value)} rows={4} />
              <label className="flex items-start gap-2 text-sm"><Checkbox checked={editAttested} onCheckedChange={(value) => setEditAttested(value === true)} /><span>我已核对原文，修改后的陈述仍由所示原文直接支持。</span></label>
              <div className="flex justify-end gap-2"><Button variant="ghost" onClick={() => setEditingItemId("")}>取消</Button><Button disabled={!editAttested || busy === inspected.item_id} onClick={() => void saveEditedDecision(inspected)}>{busy === inspected.item_id ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}保存并保留</Button></div>
            </div> : null}
          </div>}
      </aside>
      </div>

      <div className="sticky bottom-0 z-10 border-t border-faint bg-surface-raised px-5 py-3">
        {selected.length ? <div className="mb-3 flex flex-wrap items-center gap-2" data-testid="batch-review-bar">
          <span className="mr-2 text-sm font-medium">已选 {selected.length} 条</span>
          {/* Only a selection that is entirely source-backed and free of
              unconfirmed tables may be kept in one action; anything else is
              disabled with the reason, not silently refused on click. */}
          <Button size="sm" data-testid="batch-accept" title={batchAcceptBlocked?.message} disabled={Boolean(busy) || isCurrentVersion || Boolean(batchAcceptBlocked)} onClick={() => void applyDecision(selected, "accept", "batch")}><Check className="size-4" />批量保留已选 {selected.length} 条</Button>
          <Button size="sm" variant="secondary" disabled={Boolean(busy)} onClick={() => void applyDecision(selected, "revise", "batch")}>稍后处理</Button>
          <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void applyDecision(selected, "reject", "batch")}><X className="size-4" />不采用</Button>
          {batchAcceptBlocked ? <span className="text-xs text-muted-foreground" data-testid="batch-accept-blocked">{batchAcceptBlocked.message}</span> : null}
        </div> : null}
        <div className="flex flex-wrap items-center gap-3">
          <div className="text-sm"><span className="font-medium">已审核 {progress?.decided_count || 0}/{progress?.candidate_count || items.length}</span><span className="ml-3 text-muted-foreground">待处理 {progress?.pending_count ?? Math.max(0, items.length - (progress?.decided_count || 0))} · 保留 {progress?.accepted_count || 0}（编辑后 {progress?.edited_accepted_count || 0}） · 稍后处理 {progress?.revise_count || 0} · 不采用 {progress?.rejected_count || 0}</span></div>
          {undoState ? <Button size="sm" variant="ghost" disabled={busy === "undo"} onClick={() => void undoLastDecision()}>{busy === "undo" ? <Loader2 className="size-4 animate-spin" /> : <RotateCcw className="size-4" />}撤销最近操作</Button> : null}
          <div className="w-full text-left text-xs text-muted-foreground lg:min-w-0 lg:flex-1 lg:text-right">{canPublish ? "仅审核通过的知识进入新版本" : blockReason}</div>
          {isCurrentVersion ? <Badge variant="success"><Check className="mr-1 size-3" />当前版本已发布</Badge> : <Button data-testid="review-primary-action" disabled={!canPublish || publishing} onClick={() => void publish()}>{publishing ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}发布当前整理结果</Button>}
        </div>
      </div>
      {notice ? <div className="flex flex-wrap items-center justify-between gap-2 border-t px-5 py-3 text-sm text-muted-foreground"><span>{notice}</span>{noticeTableId && onOpenTable ? <Button size="sm" variant="outline" onClick={() => onOpenTable(noticeTableId, "")}><Table2 className="size-4" />打开对应原文核对</Button> : null}</div> : null}
    </div>
  );
}
