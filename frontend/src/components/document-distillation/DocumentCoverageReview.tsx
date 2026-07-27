"use client";

import React from "react";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Check,
  ChevronRight,
  ExternalLink,
  Loader2,
  RefreshCw,
  Table2,
  X,
} from "lucide-react";

import {
  ApiRequestError,
  getDocumentDistillationEvidenceDetail,
  getDocumentDistillationCoverage,
  updateDocumentDistillationCoverage,
  type DocumentDistillationEvidenceDetail,
  type DocumentSourceCoverage,
  type DocumentSourceCoverageUnit,
  type DocumentTablePreview,
  type DocumentTableSummary,
  type DocumentWorkspaceRun,
} from "@/lib/api";
import { DocumentTableViewer } from "@/components/document-distillation/DocumentTableViewer";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import {
  documentDistillationParseStrategyLabel,
  documentDistillationReasonLabel,
  documentDistillationUnitTypeLabel,
} from "@/lib/document-distillation-workbench";

type TerminalAction = "no_eligible_knowledge" | "excluded_with_reason";

const BLOCKING_STATUSES = new Set(["pending", "needs_human_review", "parse_failed"]);
const TABLE_CHILD_TYPES = new Set(["table_caption", "table_footnote", "table_row", "table_cell"]);

const STATUS_LABELS: Record<string, string> = {
  pending: "待处理",
  extracted: "已处理",
  no_eligible_knowledge: "无可提炼知识",
  excluded_with_reason: "已排除",
  needs_human_review: "待人工确认",
  parse_failed: "识别失败",
};

export function DocumentCoverageReview({
  run,
  isCurrentVersion = false,
  initialTableId,
  initialItemId,
  onSelectTable,
  onOpenItem,
  onOpenPdf,
  onChanged,
}: {
  run: DocumentWorkspaceRun;
  isCurrentVersion?: boolean;
  initialTableId?: string;
  initialItemId?: string;
  onSelectTable: (tableId: string) => void;
  onOpenItem: (itemId: string) => void;
  onOpenPdf?: (page: number) => void;
  onChanged: () => Promise<void>;
}) {
  const [sourceCoverage, setSourceCoverage] = useState<DocumentSourceCoverage | null>(null);
  const [tablePreview, setTablePreview] = useState<DocumentTablePreview | null>(null);
  const [selectedTableId, setSelectedTableId] = useState(initialTableId || "");
  const [unitActions, setUnitActions] = useState<Record<string, TerminalAction>>({});
  const [unitReasons, setUnitReasons] = useState<Record<string, string>>({});
  const [tableChildAction, setTableChildAction] = useState<TerminalAction | "">("");
  const [tableChildReason, setTableChildReason] = useState("");
  const [statusFilter, setStatusFilter] = useState<"blocking" | "all">("blocking");
  const [sourceFilter, setSourceFilter] = useState<"all" | "text" | "table">("all");
  const [itemEvidence, setItemEvidence] = useState<DocumentDistillationEvidenceDetail | null>(null);
  const [busy, setBusy] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  async function load(tableId?: string) {
    setLoading(true);
    setError("");
    try {
      const result = await getDocumentDistillationCoverage(run.run_id, tableId || undefined);
      setSourceCoverage(result.source_coverage);
      setTablePreview(result.table_preview || null);
      if (isCurrentVersion && result.source_coverage?.blocking_unit_count === 0) setStatusFilter("all");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    const nextTableId = initialTableId || "";
    setSelectedTableId(nextTableId);
    setUnitActions({});
    setUnitReasons({});
    setTableChildAction("");
    setTableChildReason("");
    void load(nextTableId);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialTableId, isCurrentVersion, run.run_id]);

  useEffect(() => {
    setItemEvidence(null);
    if (!initialItemId) return;
    void getDocumentDistillationEvidenceDetail(run.run_id, initialItemId)
      .then(setItemEvidence)
      .catch((cause) => setError(cause instanceof Error ? cause.message : String(cause)));
  }, [initialItemId, run.run_id]);

  const tableSummaries = useMemo(
    () => sourceCoverage?.table_summaries || [],
    [sourceCoverage?.table_summaries],
  );
  const unconfirmedReferencedTableIds = useMemo(() => {
    const units = sourceCoverage?.units || [];
    const tableUnits = new Map(
      units
        .filter((unit) => unit.unit_type === "table" && unit.source_ref.table_id)
        .map((unit) => [String(unit.source_ref.table_id), unit]),
    );
    const referenced = new Set(
      units
        .filter((unit) => unit.coverage_status === "extracted" && unit.source_ref.table_id)
        .map((unit) => String(unit.source_ref.table_id)),
    );
    return new Set(
      [...referenced].filter((tableId) => tableUnits.get(tableId)?.spot_check_decision !== "confirmed"),
    );
  }, [sourceCoverage?.units]);
  const tableNeedsReview = useCallback((tableId: string) => (
    unconfirmedReferencedTableIds.has(tableId)
    || (sourceCoverage?.units || []).some(
      (unit) => unit.source_ref.table_id === tableId && BLOCKING_STATUSES.has(unit.coverage_status),
    )
  ), [sourceCoverage?.units, unconfirmedReferencedTableIds]);
  const filteredTableSummaries = useMemo(() => {
    if (sourceFilter === "text") return [];
    return [...tableSummaries]
      .filter((table) => statusFilter === "all" || tableNeedsReview(table.table_id))
      .sort((left, right) => Number(left.page_no || left.page_numbers[0] || 0) - Number(right.page_no || right.page_numbers[0] || 0));
  }, [sourceFilter, statusFilter, tableNeedsReview, tableSummaries]);
  const selectedSummary = useMemo(
    () => tableSummaries.find((table) => table.table_id === selectedTableId) || null,
    [selectedTableId, tableSummaries],
  );
  const selectedTableUnits = useMemo(
    () => (sourceCoverage?.units || []).filter((unit) => unit.source_ref.table_id === selectedTableId),
    [selectedTableId, sourceCoverage?.units],
  );
  const selectedTableUnit = selectedTableUnits.find((unit) => unit.unit_type === "table") || null;
  const remainingTableChildren = selectedTableUnits.filter(
    (unit) => TABLE_CHILD_TYPES.has(unit.unit_type) && BLOCKING_STATUSES.has(unit.coverage_status),
  );
  const standaloneUnits = useMemo(
    () => (sourceFilter === "table" ? [] : (sourceCoverage?.units || [])
      .filter((unit) => !unit.source_ref.table_id)
      .filter((unit) => statusFilter === "all" || BLOCKING_STATUSES.has(unit.coverage_status))
      .sort((left, right) => Number(left.source_ref.page_no || 0) - Number(right.source_ref.page_no || 0))),
    [sourceCoverage?.units, sourceFilter, statusFilter],
  );
  const referencedItemIds = useMemo(
    () => [...new Set(
      selectedTableUnits.flatMap((unit) => unit.candidate_item_ids_json || []),
    )].sort(),
    [selectedTableUnits],
  );
  const highlightedCellIds = useMemo(() => {
    const values = new Set<string>();
    for (const ref of itemEvidence?.source_refs || []) {
      if (String(ref.table_id || "") !== selectedTableId) continue;
      const cellIds = Array.isArray(ref.cell_ids) ? ref.cell_ids : [];
      for (const cellId of cellIds) if (String(cellId || "")) values.add(String(cellId));
    }
    return values;
  }, [itemEvidence?.source_refs, selectedTableId]);
  const highlightedRowIds = useMemo(() => {
    const values = new Set<string>();
    for (const ref of itemEvidence?.source_refs || []) {
      if (String(ref.table_id || "") !== selectedTableId) continue;
      if (String(ref.row_id || "")) values.add(String(ref.row_id));
    }
    return values;
  }, [itemEvidence?.source_refs, selectedTableId]);

  async function applyUpdates(
    actionName: string,
    updates: Array<{
      coverage_unit_id: string;
      coverage_status?: "no_eligible_knowledge" | "excluded_with_reason";
      reason?: string;
      spot_check_decision?: "confirmed" | "structure_mismatch";
    }>,
  ) {
    if (isCurrentVersion || !sourceCoverage || !updates.length) return;
    setBusy(actionName);
    setError("");
    try {
      await updateDocumentDistillationCoverage(run.run_id, {
        expected_coverage_state_hash: sourceCoverage.coverage_state_hash,
        updates,
      });
      await load(selectedTableId);
      await onChanged();
    } catch (cause) {
      if (cause instanceof ApiRequestError && cause.status === 409) {
        setUnitActions({});
        setUnitReasons({});
        setTableChildAction("");
        setTableChildReason("");
        await load(selectedTableId);
        setError("原文核对内容已变化，页面已刷新，请重新选择处理项。");
      } else {
        setError(cause instanceof Error ? cause.message : String(cause));
      }
    } finally {
      setBusy("");
    }
  }

  async function selectTable(tableId: string) {
    setSelectedTableId(tableId);
    setTableChildAction("");
    setTableChildReason("");
    onSelectTable(tableId);
    await load(tableId);
  }

  async function confirmTable() {
    if (!selectedTableUnit) return;
    await applyUpdates("confirm-table", [
      {
        coverage_unit_id: selectedTableUnit.coverage_unit_id,
        spot_check_decision: "confirmed",
      },
    ]);
  }

  async function markStructureMismatch() {
    if (!selectedTableUnit) return;
    await applyUpdates("mismatch-table", [
      {
        coverage_unit_id: selectedTableUnit.coverage_unit_id,
        spot_check_decision: "structure_mismatch",
      },
    ]);
  }

  async function markNotATable() {
    if (!selectedTableUnit) return;
    if (!window.confirm("确认该候选并不是表格？该表及其全部子单元会一并排除。")) return;
    await applyUpdates("not-a-table", [
      {
        coverage_unit_id: selectedTableUnit.coverage_unit_id,
        coverage_status: "excluded_with_reason",
        reason: "not_a_table",
      },
    ]);
  }

  async function resolveTableChildren() {
    if (!tableChildAction || !remainingTableChildren.length) return;
    if (remainingTableChildren.some((unit) => unit.coverage_status === "parse_failed")) {
      setError("该表有内容识别失败，请重新解析后再处理。");
      return;
    }
    if (tableChildAction === "excluded_with_reason" && !tableChildReason.trim()) {
      setError("排除表格剩余内容时必须填写原因。");
      return;
    }
    await applyUpdates(
      "resolve-table-children",
      remainingTableChildren.map((unit) => ({
        coverage_unit_id: unit.coverage_unit_id,
        coverage_status: tableChildAction,
        reason: tableChildAction === "excluded_with_reason" ? tableChildReason.trim() : "",
      })),
    );
    setTableChildAction("");
    setTableChildReason("");
  }

  async function saveStandaloneUnits() {
    const updates = standaloneUnits
      .filter((unit) => BLOCKING_STATUSES.has(unit.coverage_status))
      .filter((unit) => unitActions[unit.coverage_unit_id])
      .map((unit) => ({
        coverage_unit_id: unit.coverage_unit_id,
        coverage_status: unitActions[unit.coverage_unit_id],
        reason: unitActions[unit.coverage_unit_id] === "excluded_with_reason"
          ? (unitReasons[unit.coverage_unit_id] || "").trim()
          : "",
      }));
    if (updates.some((update) => update.coverage_status === "excluded_with_reason" && !update.reason)) {
      setError("所有选择排除的原文内容都必须填写原因。");
      return;
    }
    await applyUpdates("save-standalone", updates);
    setUnitActions({});
    setUnitReasons({});
  }

  if (loading && !sourceCoverage) {
    return <div className="flex items-center justify-center gap-2 px-5 py-16 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" />正在加载原文核对内容</div>;
  }

  return (
    <div className="min-h-[560px]">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b px-5 py-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold">原文核对</h2>
            {sourceCoverage?.coverage_complete ? <Badge variant="success">原文已全部处理</Badge> : <Badge variant="warning">{sourceCoverage?.blocking_unit_count || 0} 项待处理</Badge>}
            {unconfirmedReferencedTableIds.size ? <Badge variant="warning">{unconfirmedReferencedTableIds.size} 张表格待确认</Badge> : null}
            <Badge variant="outline">{documentDistillationParseStrategyLabel(run.parse_strategy)}</Badge>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">核对表格结构，并处理尚未形成知识的原文内容。</p>
          {isCurrentVersion ? <p className="mt-1 text-xs text-muted-foreground">当前发布版本仅供查看；如需调整原文处理结果，请重新解析新版本。</p> : null}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" size="sm" disabled={loading} onClick={() => void load(selectedTableId)}>
            <RefreshCw className={`size-4 ${loading ? "animate-spin" : ""}`} />刷新
          </Button>
        </div>
      </div>
      <div className="grid gap-3 border-b px-5 py-3 sm:grid-cols-[180px_180px_minmax(0,1fr)] sm:items-center">
        <Select value={statusFilter} onValueChange={(value) => setStatusFilter(value as typeof statusFilter)}>
          <SelectTrigger aria-label="处理状态筛选"><SelectValue /></SelectTrigger>
          <SelectContent><SelectItem value="blocking">只看待处理</SelectItem><SelectItem value="all">全部状态</SelectItem></SelectContent>
        </Select>
        <Select value={sourceFilter} onValueChange={(value) => setSourceFilter(value as typeof sourceFilter)}>
          <SelectTrigger aria-label="来源类型筛选"><SelectValue /></SelectTrigger>
          <SelectContent><SelectItem value="all">正文与表格</SelectItem><SelectItem value="text">只看正文</SelectItem><SelectItem value="table">只看表格</SelectItem></SelectContent>
        </Select>
        <div className="flex flex-wrap justify-start gap-x-5 gap-y-1 text-xs text-muted-foreground sm:justify-end">
          <span>已处理 {Math.max((sourceCoverage?.units.length || 0) - (sourceCoverage?.blocking_unit_count || 0), 0)}/{sourceCoverage?.units.length || 0}</span>
          <span>待处理 {sourceCoverage?.blocking_unit_count || 0}</span>
          <span>待确认表格 {unconfirmedReferencedTableIds.size}</span>
          <span>表格 {tableSummaries.length}</span>
        </div>
      </div>

      {error ? <div className="border-b border-danger-border bg-danger-bg px-5 py-3 text-sm text-danger-fg">{error}</div> : null}

      {filteredTableSummaries.length ? (
        <section className="grid min-h-[480px] border-b lg:grid-cols-[280px_minmax(0,1fr)]">
          <div className="border-b lg:border-b-0 lg:border-r">
            <div className="border-b px-4 py-3 text-xs font-medium text-muted-foreground">表格列表</div>
            <div className="max-h-[680px] overflow-auto">
              {filteredTableSummaries.map((table) => {
                const tableUnit = findTableUnit(sourceCoverage, table.table_id);
                const selected = selectedTableId === table.table_id;
                return (
                  <button
                    key={table.table_id}
                    type="button"
                    className={`flex w-full items-start gap-3 border-b px-4 py-3 text-left ${selected ? "bg-surface-subtle" : "hover:bg-surface-subtle/60"}`}
                    onClick={() => void selectTable(table.table_id)}
                  >
                    <Table2 className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                    <span className="min-w-0 flex-1">
                      <span className="block text-sm font-medium">{table.caption.length ? table.caption.map((part, index) => <span key={`${table.table_id}-caption-${index}`} className="block line-clamp-2">{part}</span>) : "未命名表格"}</span>
                      <span className="mt-1 block text-xs text-muted-foreground">第 {table.page_numbers.join(", ") || table.page_no || "-"} 页</span>
                      <span className="mt-1 flex flex-wrap gap-1">
                        <Badge variant={table.structure_status === "structured" ? "success" : "warning"}>{table.structure_status === "structured" ? "表格已识别" : "需要检查"}</Badge>
                        <Badge variant="outline">{STATUS_LABELS[tableUnit?.coverage_status || "pending"] || "需要检查"}</Badge>
                      </span>
                    </span>
                    <ChevronRight className="mt-1 size-4 shrink-0 text-muted-foreground" />
                  </button>
                );
              })}
            </div>
          </div>

          <div className="min-w-0">
            {!selectedSummary ? (
              <div className="px-5 py-16 text-center text-sm text-muted-foreground">选择一张表格开始核对。</div>
            ) : (
              <>
                <TableReviewActions
                  run={run}
                  summary={selectedSummary}
                  tableUnit={selectedTableUnit}
                  busy={busy}
                  readOnly={isCurrentVersion}
                  onConfirm={() => void confirmTable()}
                  onMismatch={() => void markStructureMismatch()}
                  onNotATable={() => void markNotATable()}
                />
                {tablePreview ? (
                  <DocumentTableViewer
                    table={tablePreview}
                    highlightedCellIds={highlightedCellIds}
                    highlightedRowIds={highlightedRowIds}
                    onOpenPdf={onOpenPdf}
                  />
                ) : null}
                <div className="border-t px-4 py-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h3 className="text-sm font-semibold">剩余表格内容</h3>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {remainingTableChildren.length
                          ? `${remainingTableChildren.length} 项表格内容尚未处理，已形成知识的内容不会被改动。`
                          : "该表没有待处理内容。"}
                      </p>
                    </div>
                    {referencedItemIds.length ? (
                      <div className="flex flex-wrap justify-end gap-1">
                        {referencedItemIds.map((itemId) => (
                          <Button key={itemId} type="button" size="sm" variant="ghost" onClick={() => onOpenItem(itemId)}>
                            <ExternalLink className="size-3.5" />查看知识
                          </Button>
                        ))}
                      </div>
                    ) : null}
                  </div>
                  {remainingTableChildren.length ? (
                    <div className="mt-3 grid gap-3 md:grid-cols-[220px_minmax(0,1fr)_auto]">
                      <Select disabled={isCurrentVersion} value={tableChildAction} onValueChange={(value) => setTableChildAction(value as TerminalAction)}>
                        <SelectTrigger data-testid="table-child-action"><SelectValue placeholder="选择剩余内容处理结果" /></SelectTrigger>
                        <SelectContent>
                          <SelectItem value="no_eligible_knowledge">无可提炼知识</SelectItem>
                          <SelectItem value="excluded_with_reason">有理由排除</SelectItem>
                        </SelectContent>
                      </Select>
                      {tableChildAction === "excluded_with_reason" ? (
                        <Input value={tableChildReason} onChange={(event) => setTableChildReason(event.target.value)} placeholder="填写排除原因" />
                      ) : <div />}
                      <Button type="button" data-testid="resolve-table-children" disabled={isCurrentVersion || !tableChildAction || !!busy} onClick={() => void resolveTableChildren()}>
                        {busy === "resolve-table-children" ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}应用到剩余内容
                      </Button>
                    </div>
                  ) : null}
                </div>
              </>
            )}
          </div>
        </section>
      ) : null}

      {sourceFilter !== "table" ? <section>
        <div className="border-b px-5 py-3">
          <h3 className="text-sm font-semibold">其他原文内容</h3>
          <p className="mt-1 text-xs text-muted-foreground">{standaloneUnits.length} 项非表格内容符合当前筛选。</p>
        </div>
        {standaloneUnits.length ? (
          <div className="divide-y divide-faint">
            {standaloneUnits.map((unit) => {
              const action = unitActions[unit.coverage_unit_id];
              const blocking = BLOCKING_STATUSES.has(unit.coverage_status);
              return (
                <div key={unit.coverage_unit_id} className="grid gap-3 px-5 py-3 lg:grid-cols-[180px_minmax(0,1fr)_240px] lg:items-start">
                  <div>
                    <Badge variant={unit.coverage_status === "parse_failed" ? "destructive" : "warning"}>{STATUS_LABELS[unit.coverage_status] || "需要检查"}</Badge>
                    <p className="mt-1 text-xs text-muted-foreground">第 {coveragePage(unit)} 页 · {documentDistillationUnitTypeLabel(unit.unit_type)}</p>
                  </div>
                  <p className="text-sm">{blocking ? documentDistillationReasonLabel(unit.reason) : unit.candidate_item_ids_json.length ? `已生成 ${unit.candidate_item_ids_json.length} 条候选知识` : documentDistillationReasonLabel(unit.reason || "已处理")}</p>
                  {!blocking ? (
                    <p className="text-xs text-muted-foreground">已处理</p>
                  ) : unit.coverage_status === "parse_failed" ? (
                    <p className="text-xs text-muted-foreground">请重新解析该文档后继续核对。</p>
                  ) : (
                    <div className="space-y-2">
                      <Select disabled={isCurrentVersion} value={action || ""} onValueChange={(value) => setUnitActions((current) => ({ ...current, [unit.coverage_unit_id]: value as TerminalAction }))}>
                        <SelectTrigger data-testid={`coverage-action-${unit.coverage_unit_id}`}><SelectValue placeholder="选择处理结果" /></SelectTrigger>
                        <SelectContent>
                          <SelectItem value="no_eligible_knowledge">无可提炼知识</SelectItem>
                          <SelectItem value="excluded_with_reason">有理由排除</SelectItem>
                        </SelectContent>
                      </Select>
                      {action === "excluded_with_reason" ? (
                        <Input value={unitReasons[unit.coverage_unit_id] || ""} onChange={(event) => setUnitReasons((current) => ({ ...current, [unit.coverage_unit_id]: event.target.value }))} placeholder="填写排除原因" />
                      ) : null}
                    </div>
                  )}
                </div>
              );
            })}
            <div className="flex justify-end px-5 py-3">
              <Button type="button" data-testid="save-source-coverage" disabled={isCurrentVersion || !Object.keys(unitActions).length || !!busy} onClick={() => void saveStandaloneUnits()}>
                {busy === "save-standalone" ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}保存处理结果
              </Button>
            </div>
          </div>
        ) : (
          <div className="px-5 py-10 text-center text-sm text-muted-foreground">没有其他待处理源内容。</div>
        )}
      </section> : null}
    </div>
  );
}

function TableReviewActions({
  run,
  summary,
  tableUnit,
  busy,
  readOnly,
  onConfirm,
  onMismatch,
  onNotATable,
}: {
  run: DocumentWorkspaceRun;
  summary: DocumentTableSummary;
  tableUnit: DocumentSourceCoverageUnit | null;
  busy: string;
  readOnly: boolean;
  onConfirm: () => void;
  onMismatch: () => void;
  onNotATable: () => void;
}) {
  const confirmed = tableUnit?.spot_check_decision === "confirmed";
  const mismatch = tableUnit?.spot_check_decision === "structure_mismatch";
  const canMarkNotATable = run.parse_strategy === "fast"
    && ["placeholder", "needs_human_review"].includes(summary.structure_status);
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 px-4 py-3">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={confirmed ? "success" : mismatch ? "destructive" : "outline"}>
            {confirmed ? "结构已确认" : mismatch ? "结构不一致" : "尚未抽查"}
          </Badge>
          <Badge variant="outline">{STATUS_LABELS[tableUnit?.coverage_status || "pending"] || "需要检查"}</Badge>
        </div>
        {summary.structure_status !== "structured" ? (
          <p className="mt-2 flex items-center gap-1 text-xs text-warning-fg"><AlertTriangle className="size-3.5" />当前未能确认表格结构，请使用“完整识别（推荐）”重新解析。</p>
        ) : null}
        {!tableUnit ? (
          <p className="mt-2 flex items-center gap-1 text-xs text-danger-fg"><AlertTriangle className="size-3.5" />缺少表格核对信息，请重新解析该文档。</p>
        ) : null}
      </div>
      <div className="flex flex-wrap gap-2">
        {tableUnit && summary.structure_status === "structured" ? (
          <>
            <Button type="button" size="sm" disabled={readOnly || confirmed || !!busy} onClick={onConfirm}>
              {busy === "confirm-table" ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}确认结构
            </Button>
            <Button type="button" size="sm" variant="outline" disabled={readOnly || !!busy} onClick={onMismatch}>
              {busy === "mismatch-table" ? <Loader2 className="size-4 animate-spin" /> : <X className="size-4" />}结构不一致
            </Button>
          </>
        ) : null}
        {tableUnit && canMarkNotATable ? (
          <Button type="button" size="sm" variant="outline" disabled={readOnly || !!busy} onClick={onNotATable}>
            {busy === "not-a-table" ? <Loader2 className="size-4 animate-spin" /> : <X className="size-4" />}这不是表格
          </Button>
        ) : null}
      </div>
    </div>
  );
}

function findTableUnit(
  sourceCoverage: DocumentSourceCoverage | null,
  tableId: string,
): DocumentSourceCoverageUnit | null {
  return sourceCoverage?.units.find(
    (unit) => unit.unit_type === "table" && unit.source_ref.table_id === tableId,
  ) || null;
}

function coveragePage(unit: DocumentSourceCoverageUnit): string {
  if (unit.source_ref.page_numbers?.length) return unit.source_ref.page_numbers.join(", ");
  return String(unit.source_ref.page_no || "-");
}
