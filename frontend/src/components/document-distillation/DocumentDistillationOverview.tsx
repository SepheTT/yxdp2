"use client";

import React from "react";
import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Loader2, Play, RefreshCw } from "lucide-react";

import {
  confirmDocumentDistillationScope,
  getDocumentDistillationCoverage,
  getDocumentDistillationStatus,
  getDocumentDistillationStructure,
  preflightDocumentDistillationRun,
  saveDocumentDistillationResolutions,
  startDocumentDistillationRun,
  type DocumentDistillationCoverage,
  type DocumentSourceCoverage,
  type DocumentDistillationStatus,
  type DocumentDistillationStructure,
  type DocumentWorkspaceRun,
} from "@/lib/api";
import {
  documentDistillationReasonLabel,
  documentDistillationStageLabel,
  getDocumentDistillationPrimaryAction,
} from "@/lib/document-distillation-workbench";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

export function DocumentDistillationOverview({
  run,
  currentVersionRunId,
  onChanged,
  onOpenReview,
  onOpenCoverage,
}: {
  run: DocumentWorkspaceRun | null | undefined;
  currentVersionRunId?: string | null;
  onChanged: () => Promise<void>;
  onOpenReview: () => void;
  onOpenCoverage: () => void;
}) {
  const [status, setStatus] = useState<DocumentDistillationStatus | null>(null);
  const [structure, setStructure] = useState<DocumentDistillationStructure | null>(null);
  const [coverage, setCoverage] = useState<DocumentDistillationCoverage | null>(null);
  const [sourceCoverage, setSourceCoverage] = useState<DocumentSourceCoverage | null>(null);
  const [mode, setMode] = useState<"full" | "selected" | "custom">("full");
  const [objective, setObjective] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [resolution, setResolution] = useState<Record<string, "retry" | "exclude_with_reason" | "keep_blocked">>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const isSourceRun = run?.run_kind === "source_ingest";

  async function load() {
    if (!run?.run_id) return;
    if (run.run_kind === "source_ingest") {
      setStatus(null);
      setStructure(null);
      setCoverage(null);
      setSourceCoverage(null);
      setError("");
      return;
    }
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

  useEffect(() => { void load().catch((cause) => setError(cause instanceof Error ? cause.message : String(cause))); }, [run?.run_id, run?.updated_at]);

  const isPublishedRun = Boolean(run?.run_id && currentVersionRunId && run.run_id === currentVersionRunId);
  const primary = useMemo(() => status ? getDocumentDistillationPrimaryAction(status) : null, [status]);
  const visiblePrimary = isPublishedRun || isSourceRun ? null : primary;
  const displayStage = status?.stage || run?.stage;
  const currentState = isPublishedRun ? "已发布" : documentDistillationStageLabel(displayStage);
  const nextStep = isPublishedRun ? "可测试问答" : isSourceRun && displayStage === "source_ready" ? "可直接问答或按需整理" : visiblePrimary?.label || "查看状态";
  const processingProgress = isSourceRun && displayStage === "source_ready"
    ? `${run?.completed_units || 0} 个原文检索片段已就绪`
    : (status?.total_units || run?.total_units)
    ? `已处理 ${status?.completed_units || run?.completed_units || 0}/${status?.total_units || run?.total_units || 0} 个执行单元`
    : displayStage === "source_ready"
      ? "原文已就绪"
      : displayStage === "source_index_failed"
        ? "索引失败"
        : "处理中";

  async function execute() {
    if (!run || !status || !visiblePrimary) return;
    if (visiblePrimary.kind === "review-content") { onOpenReview(); return; }
    setBusy(true); setError("");
    try {
      if (visiblePrimary.kind === "preflight") await preflightDocumentDistillationRun(run.run_id);
      else if (visiblePrimary.kind === "confirm-scope") await confirmDocumentDistillationScope(run.run_id, { mode, objective_text: objective, selected_structure_node_ids: mode === "full" ? [] : selected, desired_outlets: ["source_rag_only", "checklist_candidate"] });
      else if (visiblePrimary.kind === "start" || visiblePrimary.kind === "retry") await startDocumentDistillationRun(run.run_id, visiblePrimary.kind === "retry");
      else if (visiblePrimary.kind === "remediate-coverage" && coverage && structure) {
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
    <div className="grid gap-4 border-b px-5 py-4 sm:grid-cols-4 border-faint">
      <Metric label="当前状态" value={currentState} /><Metric label="处理进度" value={isPublishedRun ? "已完成" : processingProgress} /><Metric label="原文状态" value={displayStage === "source_ready" ? "可问答" : displayStage === "source_index_failed" ? "索引失败" : "处理中"} /><Metric label="下一步" value={nextStep} />
    </div>
    {!isPublishedRun && status?.blocking_reasons?.length ? <div className="flex flex-wrap gap-2 border-b px-5 py-3 border-faint">{status.blocking_reasons.map((reason) => <Badge key={reason} variant="warning"><AlertTriangle className="mr-1 size-3" />{documentDistillationReasonLabel(reason)}</Badge>)}</div> : null}
    {status?.next_action === "confirm_scope" && structure ? <section className="space-y-3 border-b px-5 py-4 border-faint">
      <div className="flex flex-wrap items-end gap-3"><div className="w-44"><div className="mb-1 text-xs text-muted-foreground">蒸馏范围</div><Select value={mode} onValueChange={(value) => setMode(value as typeof mode)}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="full">全文有价值内容</SelectItem><SelectItem value="selected">选择章节</SelectItem><SelectItem value="custom">按目标选择</SelectItem></SelectContent></Select></div>{mode === "custom" ? <Input className="min-w-64 flex-1" value={objective} onChange={(event) => setObjective(event.target.value)} placeholder="例如：抽取所有监测、不良反应与处置建议" /> : null}</div>
      <div className="max-h-80 overflow-auto border border-faint">{structure.nodes.filter((node) => node.eligible_for_distillation).map((node) => <label key={node.structure_node_id} className="grid cursor-pointer grid-cols-[28px_minmax(0,1fr)_90px] items-center border-b border-faint px-3 py-2 text-sm last:border-b-0"><Checkbox checked={mode === "full" || selected.includes(node.structure_node_id)} disabled={mode === "full"} onCheckedChange={(value) => setSelected((current) => value === true ? [...new Set([...current, node.structure_node_id])] : current.filter((id) => id !== node.structure_node_id))} /><span className="truncate">{node.label}</span><span className="text-right text-xs text-muted-foreground">第 {node.page_numbers.join(", ")} 页</span></label>)}</div>
    </section> : null}
    {sourceCoverage && sourceCoverage.blocking_unit_count > 0 ? <section className="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-4 border-faint" data-testid="source-coverage-blockers">
      <div><h3 className="text-sm font-semibold">原文仍有待处理项</h3><p className="mt-1 text-xs text-muted-foreground">{sourceCoverage.blocking_unit_count} 项原文或表格尚未完成核对。</p></div>
      <Button type="button" variant="outline" onClick={onOpenCoverage}>打开原文核对</Button>
    </section> : sourceCoverage?.coverage_complete ? <section className="border-b px-5 py-3 text-sm text-success-fg border-faint" data-testid="source-coverage-complete"><Check className="mr-2 inline size-4" />原文已全部处理，可继续审核知识。</section> : null}
    {!isPublishedRun && status?.next_action === "remediate_coverage" && coverage ? <section className="border-b px-5 py-4 border-faint"><h3 className="text-sm font-semibold">需要核对的原文</h3><div className="mt-3 border border-faint">{coverage.nodes.filter((node) => ["needs_structure_review", "coverage_blocked", "blocked_needs_human"].includes(node.terminal_status)).map((node) => <div key={node.structure_node_id} className="grid gap-3 border-b border-faint px-3 py-2 md:grid-cols-[130px_minmax(0,1fr)_180px]"><Badge variant="warning">待处理</Badge><span className="text-sm">{structure?.nodes.find((item) => item.structure_node_id === node.structure_node_id)?.label || "需要人工确认的内容"}</span><Select value={resolution[node.structure_node_id] || "keep_blocked"} onValueChange={(value) => setResolution((current) => ({ ...current, [node.structure_node_id]: value as typeof resolution[string] }))}><SelectTrigger className="h-8"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="retry">重新提炼</SelectItem><SelectItem value="exclude_with_reason">确认无需提炼</SelectItem><SelectItem value="keep_blocked">稍后处理</SelectItem></SelectContent></Select></div>)}</div></section> : null}
    {error ? <p className="border-b border-danger-border bg-danger-bg px-5 py-3 text-sm text-danger-fg">{error}</p> : null}
    {visiblePrimary ? <div className="flex justify-end px-5 py-4"><Button data-testid="primary-action" onClick={() => void execute()} disabled={busy}>{busy ? <Loader2 className="size-4 animate-spin" /> : visiblePrimary.kind === "preflight" ? <RefreshCw className="size-4" /> : visiblePrimary.kind === "review-content" ? <Check className="size-4" /> : <Play className="size-4" />}{visiblePrimary.label}</Button></div> : null}
  </div>;
}

function Metric({ label, value }: { label: string; value: unknown }) { return <div><div className="text-xs text-muted-foreground">{label}</div><div className="mt-1 text-sm font-medium">{String(value ?? "-")}</div></div>; }
