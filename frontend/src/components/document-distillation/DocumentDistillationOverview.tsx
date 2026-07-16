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
  onOpenCoverage,
}: {
  run: DocumentWorkspaceRun | null | undefined;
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
    {sourceCoverage && sourceCoverage.blocking_unit_count > 0 ? <section className="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-4" data-testid="source-coverage-blockers">
      <div><h3 className="text-sm font-semibold">源覆盖仍有阻断</h3><p className="mt-1 text-xs text-muted-foreground">{sourceCoverage.blocking_unit_count} 项原文或表格尚未完成审核。</p></div>
      <Button type="button" variant="outline" onClick={onOpenCoverage}>打开源覆盖审核</Button>
    </section> : sourceCoverage?.coverage_complete ? <section className="border-b px-5 py-3 text-sm text-success-fg" data-testid="source-coverage-complete"><Check className="mr-2 inline size-4" />源内容覆盖已完成，可进入内容审核继续发布。</section> : null}
    {status?.next_action === "remediate_coverage" && coverage ? <section className="border-b px-5 py-4"><h3 className="text-sm font-semibold">覆盖阻断</h3><div className="mt-3 border">{coverage.nodes.filter((node) => ["needs_structure_review", "coverage_blocked", "blocked_needs_human"].includes(node.terminal_status)).map((node) => <div key={node.structure_node_id} className="grid gap-3 border-b px-3 py-2 md:grid-cols-[130px_minmax(0,1fr)_180px]"><Badge variant="warning">{node.terminal_status}</Badge><span className="text-sm">{structure?.nodes.find((item) => item.structure_node_id === node.structure_node_id)?.label || "需要人工确认的内容"}</span><Select value={resolution[node.structure_node_id] || "keep_blocked"} onValueChange={(value) => setResolution((current) => ({ ...current, [node.structure_node_id]: value as typeof resolution[string] }))}><SelectTrigger className="h-8"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="retry">重新蒸馏</SelectItem><SelectItem value="exclude_with_reason">确认排除</SelectItem><SelectItem value="keep_blocked">保留阻断</SelectItem></SelectContent></Select></div>)}</div></section> : null}
    {error ? <p className="border-b border-danger-border bg-danger-bg px-5 py-3 text-sm text-danger-fg">{error}</p> : null}
    <div className="flex justify-end px-5 py-4"><Button data-testid="primary-action" onClick={() => void execute()} disabled={busy || !primary}>{busy ? <Loader2 className="size-4 animate-spin" /> : primary?.kind === "preflight" ? <RefreshCw className="size-4" /> : primary?.kind === "review-content" ? <Check className="size-4" /> : <Play className="size-4" />}{primary?.label || "刷新状态"}</Button></div>
  </div>;
}

function Metric({ label, value }: { label: string; value: unknown }) { return <div><div className="text-xs text-muted-foreground">{label}</div><div className="mt-1 text-sm font-medium">{String(value ?? "-")}</div></div>; }
