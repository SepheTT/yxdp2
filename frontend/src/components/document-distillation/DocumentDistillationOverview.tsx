"use client";

import React from "react";
import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, ChevronDown, ChevronRight, Loader2, Play, RefreshCw, Table2 } from "lucide-react";

import {
  confirmDocumentDistillationScope,
  getDocumentDistillationCoverage,
  getDocumentDistillationStatus,
  getDocumentDistillationStructure,
  preflightDocumentDistillationRun,
  saveDocumentDistillationResolutions,
  startDocumentDistillationRun,
  updateDocumentDistillationCoverage,
  type DocumentDistillationCoverage,
  type DocumentSourceCoverage,
  type DocumentTablePreview,
  type DocumentDistillationStatus,
  type DocumentDistillationStructure,
  type DocumentWorkspaceRun,
} from "@/lib/api";
import { getDocumentDistillationPrimaryAction } from "@/lib/document-distillation-workbench";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

export function DocumentDistillationOverview({
  run,
  onChanged,
  onOpenReview,
}: {
  run: DocumentWorkspaceRun | null | undefined;
  onChanged: () => Promise<void>;
  onOpenReview: () => void;
}) {
  const [status, setStatus] = useState<DocumentDistillationStatus | null>(null);
  const [structure, setStructure] = useState<DocumentDistillationStructure | null>(null);
  const [coverage, setCoverage] = useState<DocumentDistillationCoverage | null>(null);
  const [sourceCoverage, setSourceCoverage] = useState<DocumentSourceCoverage | null>(null);
  const [sourceResolution, setSourceResolution] = useState<Record<string, "extracted" | "no_eligible_knowledge" | "excluded_with_reason">>({});
  const [sourceReason, setSourceReason] = useState<Record<string, string>>({});
  const [tablePreview, setTablePreview] = useState<DocumentTablePreview | null>(null);
  const [expandedTableId, setExpandedTableId] = useState("");
  const [mode, setMode] = useState<"full" | "selected" | "custom">("full");
  const [objective, setObjective] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [resolution, setResolution] = useState<Record<string, "retry" | "exclude_with_reason" | "keep_blocked">>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function load() {
    if (!run?.run_id) return;
    const next = await getDocumentDistillationStatus(run.run_id);
    setStatus(next);
    if (["confirm_scope", "remediate_coverage"].includes(next.next_action)) {
      const result = await getDocumentDistillationStructure(run.run_id);
      setStructure(result.structure);
      if (next.next_action === "confirm_scope") {
        setSelected((current) => current.length ? current : result.structure.nodes.filter((node) => node.eligible_for_distillation).map((node) => node.structure_node_id));
      }
    }
    if (next.coverage || ["review_content", "remediate_coverage"].includes(next.next_action)) {
      try {
        const result = await getDocumentDistillationCoverage(run.run_id);
        setCoverage(result.coverage);
        setSourceCoverage(result.source_coverage);
      } catch (cause) {
        setSourceCoverage(null);
        setError(cause instanceof Error ? cause.message : String(cause));
      }
    }
  }

  useEffect(() => { void load().catch((cause) => setError(cause instanceof Error ? cause.message : String(cause))); }, [run?.run_id]);

  const primary = useMemo(() => status ? getDocumentDistillationPrimaryAction(status) : null, [status]);

  async function toggleTable(tableId: string) {
    if (!run) return;
    if (expandedTableId === tableId) {
      setExpandedTableId("");
      setTablePreview(null);
      return;
    }
    setExpandedTableId(tableId);
    try {
      const result = await getDocumentDistillationCoverage(run.run_id, tableId);
      setTablePreview(result.table_preview || null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }

  async function saveSourceCoverage() {
    if (!run || !sourceCoverage) return;
    const updates = sourceCoverage.units
      .filter((unit) => sourceResolution[unit.coverage_unit_id])
      .map((unit) => ({
        coverage_unit_id: unit.coverage_unit_id,
        coverage_status: sourceResolution[unit.coverage_unit_id],
        reason: sourceReason[unit.coverage_unit_id] || "",
      }));
    if (!updates.length) return;
    if (updates.some((update) => update.coverage_status === "excluded_with_reason" && !update.reason.trim())) {
      setError("选择有理由排除时必须填写排除原因");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await updateDocumentDistillationCoverage(run.run_id, {
        expected_coverage_state_hash: sourceCoverage.coverage_state_hash,
        updates,
      });
      setSourceCoverage(result.source_coverage);
      setSourceResolution({});
      setSourceReason({});
      await load();
      await onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  async function execute() {
    if (!run || !status || !primary) return;
    if (primary.kind === "review-content") { onOpenReview(); return; }
    setBusy(true); setError("");
    try {
      if (primary.kind === "preflight") await preflightDocumentDistillationRun(run.run_id);
      else if (primary.kind === "confirm-scope") await confirmDocumentDistillationScope(run.run_id, { mode, objective_text: objective, selected_structure_node_ids: mode === "full" ? [] : selected, desired_outlets: ["source_rag_only", "checklist_candidate"] });
      else if (primary.kind === "start" || primary.kind === "retry") await startDocumentDistillationRun(run.run_id, primary.kind === "retry");
      else if (primary.kind === "remediate-coverage" && coverage && structure) {
        await saveDocumentDistillationResolutions(run.run_id, {
          expected_structure_map_hash: structure.structure_map_hash,
          expected_scope_hash: coverage.scope_hash,
          decisions: coverage.nodes.filter((node) => ["needs_structure_review", "coverage_blocked", "blocked_needs_human"].includes(node.terminal_status)).map((node) => ({ structure_node_id: node.structure_node_id, action: resolution[node.structure_node_id] || "keep_blocked", reason: resolution[node.structure_node_id] === "exclude_with_reason" ? "human_confirmed_out_of_scope" : node.exclusion_reason || "requires_follow_up", pdf_spot_check_passed: true })),
        });
      } else await load();
      await load(); await onChanged();
    } catch (cause) { setError(cause instanceof Error ? cause.message : String(cause)); }
    finally { setBusy(false); }
  }

  if (!run) return <div className="px-5 py-12 text-sm text-muted-foreground">该文档还没有蒸馏任务。请上传一个新版本。</div>;

  return <div>
    <div className="grid gap-4 border-b px-5 py-4 sm:grid-cols-4">
      <Metric label="当前阶段" value={status?.stage || run.stage} /><Metric label="进度" value={`${status?.progress_percent ?? run.progress_percent}%`} /><Metric label="覆盖状态" value={status?.coverage?.review_ready === true ? "完整" : status?.coverage?.review_ready === false ? "有阻断" : "待计算"} /><Metric label="下一步" value={primary?.label || run.next_action} />
    </div>
    {status?.blocking_reasons?.length ? <div className="flex flex-wrap gap-2 border-b px-5 py-3">{status.blocking_reasons.map((reason) => <Badge key={reason} variant="warning"><AlertTriangle className="mr-1 size-3" />{reason}</Badge>)}</div> : null}
    {status?.next_action === "confirm_scope" && structure ? <section className="space-y-3 border-b px-5 py-4">
      <div className="flex flex-wrap items-end gap-3"><div className="w-44"><div className="mb-1 text-xs text-muted-foreground">蒸馏范围</div><Select value={mode} onValueChange={(value) => setMode(value as typeof mode)}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="full">全文有价值内容</SelectItem><SelectItem value="selected">选择章节</SelectItem><SelectItem value="custom">按目标选择</SelectItem></SelectContent></Select></div>{mode === "custom" ? <Input className="min-w-64 flex-1" value={objective} onChange={(event) => setObjective(event.target.value)} placeholder="例如：抽取所有监测、不良反应与处置建议" /> : null}</div>
      <div className="max-h-80 overflow-auto border">{structure.nodes.filter((node) => node.eligible_for_distillation).map((node) => <label key={node.structure_node_id} className="grid cursor-pointer grid-cols-[28px_minmax(0,1fr)_90px] items-center border-b px-3 py-2 text-sm last:border-b-0"><Checkbox checked={mode === "full" || selected.includes(node.structure_node_id)} disabled={mode === "full"} onCheckedChange={(value) => setSelected((current) => value === true ? [...new Set([...current, node.structure_node_id])] : current.filter((id) => id !== node.structure_node_id))} /><span className="truncate">{node.label}</span><span className="text-right text-xs text-muted-foreground">第 {node.page_numbers.join(", ")} 页</span></label>)}</div>
    </section> : null}
    {sourceCoverage && sourceCoverage.blocking_unit_count > 0 ? <section className="border-b px-5 py-4" data-testid="source-coverage-blockers">
      <div className="flex items-center justify-between gap-3"><div><h3 className="text-sm font-semibold">待处理内容</h3><p className="mt-1 text-xs text-muted-foreground">{sourceCoverage.blocking_unit_count} 项内容尚未完成覆盖确认</p></div><Badge variant="warning">发布阻断</Badge></div>
      <div className="mt-3 divide-y border">
        {sourceCoverage.units.filter((unit) => ["pending", "needs_human_review", "parse_failed"].includes(unit.coverage_status)).map((unit) => {
          const tableId = String(unit.source_ref.table_id || "");
          const page = unit.source_ref.page_no || unit.source_ref.page_numbers?.join(", ") || "-";
          const selectedAction = sourceResolution[unit.coverage_unit_id];
          return <div key={unit.coverage_unit_id} className="grid gap-3 px-3 py-3 lg:grid-cols-[150px_minmax(0,1fr)_220px] lg:items-start" data-testid={`coverage-unit-${unit.coverage_unit_id}`}>
            <div><Badge variant={unit.coverage_status === "parse_failed" ? "destructive" : "warning"}>{unit.unit_type}</Badge><div className="mt-1 text-xs text-muted-foreground">第 {page} 页 · {unit.candidate_item_ids_json.length} 条候选</div></div>
            <div className="min-w-0"><p className="text-sm">{unit.reason || "等待人工确认"}</p>{tableId ? <Button className="mt-2" size="sm" variant="ghost" onClick={() => void toggleTable(tableId)}>{expandedTableId === tableId ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}<Table2 className="size-4" />查看表格</Button> : null}</div>
            {unit.coverage_status === "parse_failed" ? <p className="text-xs text-muted-foreground">请使用当前页面的重新运行操作恢复解析。</p> : <div className="space-y-2"><Select value={selectedAction || ""} onValueChange={(value) => setSourceResolution((current) => ({ ...current, [unit.coverage_unit_id]: value as typeof sourceResolution[string] }))}><SelectTrigger className="h-9" data-testid={`coverage-action-${unit.coverage_unit_id}`}><SelectValue placeholder="选择处理结果" /></SelectTrigger><SelectContent>{unit.candidate_item_ids_json.length > 0 ? <SelectItem value="extracted">确认已覆盖</SelectItem> : null}<SelectItem value="no_eligible_knowledge">无可提炼知识</SelectItem><SelectItem value="excluded_with_reason">有理由排除</SelectItem></SelectContent></Select>{selectedAction === "excluded_with_reason" ? <Input value={sourceReason[unit.coverage_unit_id] || ""} onChange={(event) => setSourceReason((current) => ({ ...current, [unit.coverage_unit_id]: event.target.value }))} placeholder="填写排除原因" data-testid={`coverage-reason-${unit.coverage_unit_id}`} /> : null}</div>}
          </div>;
        })}
      </div>
      {tablePreview && expandedTableId === tablePreview.table_id ? <SimpleTablePreview table={tablePreview} /> : null}
      <div className="mt-3 flex justify-end"><Button onClick={() => void saveSourceCoverage()} disabled={busy || !Object.keys(sourceResolution).length} data-testid="save-source-coverage">{busy ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}保存处理结果</Button></div>
    </section> : sourceCoverage?.coverage_complete ? <section className="border-b px-5 py-3 text-sm text-success-fg" data-testid="source-coverage-complete"><Check className="mr-2 inline size-4" />源内容覆盖已完成，可进入内容审核继续发布。</section> : null}
    {status?.next_action === "remediate_coverage" && coverage ? <section className="border-b px-5 py-4"><h3 className="text-sm font-semibold">覆盖阻断</h3><div className="mt-3 border">{coverage.nodes.filter((node) => ["needs_structure_review", "coverage_blocked", "blocked_needs_human"].includes(node.terminal_status)).map((node) => <div key={node.structure_node_id} className="grid gap-3 border-b px-3 py-2 md:grid-cols-[130px_minmax(0,1fr)_180px]"><Badge variant="warning">{node.terminal_status}</Badge><span className="text-sm">{structure?.nodes.find((item) => item.structure_node_id === node.structure_node_id)?.label || "需要人工确认的内容"}</span><Select value={resolution[node.structure_node_id] || "keep_blocked"} onValueChange={(value) => setResolution((current) => ({ ...current, [node.structure_node_id]: value as typeof resolution[string] }))}><SelectTrigger className="h-8"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="retry">重新蒸馏</SelectItem><SelectItem value="exclude_with_reason">确认排除</SelectItem><SelectItem value="keep_blocked">保留阻断</SelectItem></SelectContent></Select></div>)}</div></section> : null}
    {error ? <p className="border-b border-danger-border bg-danger-bg px-5 py-3 text-sm text-danger-fg">{error}</p> : null}
    <div className="flex justify-end px-5 py-4"><Button data-testid="primary-action" onClick={() => void execute()} disabled={busy || !primary}>{busy ? <Loader2 className="size-4 animate-spin" /> : primary?.kind === "preflight" ? <RefreshCw className="size-4" /> : primary?.kind === "review-content" ? <Check className="size-4" /> : <Play className="size-4" />}{primary?.label || "刷新状态"}</Button></div>
  </div>;
}

function Metric({ label, value }: { label: string; value: unknown }) { return <div><div className="text-xs text-muted-foreground">{label}</div><div className="mt-1 text-sm font-medium">{String(value ?? "-")}</div></div>; }

function SimpleTablePreview({ table }: { table: DocumentTablePreview }) {
  const rows = new Map<number, typeof table.cells>();
  for (const cell of table.cells) rows.set(cell.row_index, [...(rows.get(cell.row_index) || []), cell]);
  return <div className="mt-3 overflow-x-auto border" data-testid="structured-table-preview"><div className="border-b px-3 py-2 text-sm font-medium">{table.caption.join(" ") || `表格 ${table.table_id}`}</div><table className="min-w-full border-collapse text-sm"><tbody>{[...rows.entries()].sort(([left], [right]) => left - right).map(([rowIndex, cells]) => <tr key={rowIndex}>{cells.sort((left, right) => left.column_index - right.column_index).map((cell) => { const Cell = cell.is_header ? "th" : "td"; return <Cell key={cell.cell_id} rowSpan={cell.rowspan} colSpan={cell.colspan} className="border px-3 py-2 text-left align-top">{cell.text || cell.header_path.join(" / ") || "-"}</Cell>; })}</tr>)}</tbody></table></div>;
}
