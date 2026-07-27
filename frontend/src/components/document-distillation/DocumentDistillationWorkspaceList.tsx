"use client";

import Link from "next/link";
import React from "react";
import { AlertTriangle, ArrowRight, FileText, RefreshCw } from "lucide-react";

import { registerDocumentDistillationRun, type DocumentWorkspaceRun, type DocumentWorkspaceSummary } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  buildDocumentWorkbenchDocumentUrl,
  documentDistillationSourceAuthorityLabel,
  documentDistillationStageLabel,
  documentDistillationTaskLabel,
  formatDocumentDerivationProgress,
  formatDocumentDistillationTime,
  isDocumentDerivationRunActive,
} from "@/lib/document-distillation-workbench";

/** Rows opened from this list return to this list. */
const WORKSPACE_SOURCE = { entry: "workspace" as const, libraryFileId: null };

export function DocumentDistillationWorkspaceList({
  documents,
  unregisteredRuns,
  onRefresh,
  onRegistered,
}: {
  documents: DocumentWorkspaceSummary[];
  unregisteredRuns: DocumentWorkspaceRun[];
  onRefresh: () => void;
  onRegistered: (documentId: string) => void;
}) {
  async function register(runId: string) {
    const result = await registerDocumentDistillationRun(runId);
    onRegistered(result.document.document_id);
  }

  /**
   * An active stage outranks `derivation_status`.
   *
   * A run that was just enqueued stays `prepared` in the summary for as long as
   * the worker takes to reach its first checkpoint, so reading the status alone
   * reports 待开始 on work that is already moving.
   */
  function derivationLabel(item: DocumentWorkspaceSummary) {
    if (isDocumentDerivationRunActive(item.derivation_run)) return "整理中";
    const status = item.derivation_status;
    return {
      not_created: "未创建",
      prepared: "待开始",
      running: "整理中",
      review_pending: "待审核",
      partially_failed: "部分失败",
      source_stale: "原文已变化",
      published: "已发布",
      discarded: "已放弃",
      cancelled: "已取消",
    }[String(status || "")] || "未创建";
  }

  /**
   * The line under the label.
   *
   * An active stage shows its real counters, 已完成 0/N included: with a worker
   * running that is progress, not a lie. `prepared` without an active stage is
   * the opposite case — a scoped draft already knows its total_units, so the
   * same 已完成 0/N would dress up a run nothing has started yet.
   */
  function derivationDetail(item: DocumentWorkspaceSummary) {
    const progress = formatDocumentDerivationProgress(item.derivation_run);
    if (isDocumentDerivationRunActive(item.derivation_run)) return progress;
    if (item.derivation_status === "prepared") return "等待开始";
    if (item.derivation_status === "published") return "";
    if (progress) return progress;
    return item.pending_review_count ? `待审核 ${item.pending_review_count} 条` : "";
  }

  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between border-b px-5 py-3 border-faint">
        <div><h2 className="text-sm font-semibold">文档与当前状态</h2><p className="mt-1 text-xs text-muted-foreground">上传后先用于原文检索；需要时再创建定向整理。</p></div>
        <Button variant="ghost" size="icon" title="刷新" onClick={onRefresh}><RefreshCw className="size-4" /></Button>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[860px] text-sm">
          <thead className="border-b bg-surface-subtle text-left text-xs text-muted-foreground border-faint"><tr><th className="px-5 py-2 font-medium">文档</th><th className="px-3 py-2 font-medium">原文状态</th><th className="px-3 py-2 font-medium">整理目标</th><th className="px-3 py-2 font-medium">定向整理</th><th className="px-3 py-2 font-medium">当前整理结果</th><th className="px-3 py-2 font-medium">现在要做</th><th className="px-3 py-2 font-medium">更新时间</th><th className="w-12 px-3 py-2" /></tr></thead>
          <tbody>
            {documents.map((item) => <tr key={item.document_id} className="border-b hover:bg-surface-subtle/60 border-faint">
              <td className="px-5 py-3"><Link href={buildDocumentWorkbenchDocumentUrl(item.document_id, WORKSPACE_SOURCE)} className="flex items-center gap-2 font-medium hover:underline"><FileText className="size-4 text-muted-foreground" />{item.title}</Link><div className="mt-1 text-xs text-muted-foreground">{documentDistillationSourceAuthorityLabel(item.source_authority)}</div></td>
              <td className="px-3 py-3"><Badge variant={item.source_status === "ready" ? "success" : item.source_status === "processing" ? "secondary" : "warning"}>{item.source_status === "ready" ? "可问答" : item.source_status === "processing" ? "解析中" : item.chat_status === "ready" ? "旧原文可用，新版本失败" : "处理失败"}</Badge></td>
              {/* The objective the user typed, straight from the run — no new
                  field, manifest, endpoint or aggregation service. */}
              <td className="max-w-[16rem] px-3 py-3" data-testid={`document-objective-${item.document_id}`}>{item.derivation_run?.objective_text?.trim() ? <span className="line-clamp-2 text-xs">{item.derivation_run.objective_text}</span> : <span className="text-xs text-muted-foreground">未设置</span>}</td>
              <td className="px-3 py-3"><span>{derivationLabel(item)}</span>{derivationDetail(item) ? <div className="mt-1 text-xs text-muted-foreground">{derivationDetail(item)}</div> : null}</td>
              <td className="px-3 py-3">{item.current_version_number ? `v${item.current_version_number}` : <span className="text-muted-foreground">暂无</span>}</td>
              <td className="px-3 py-3"><Badge variant={item.open_feedback_count ? "warning" : "secondary"}>{item.derivation_status === "published" && !item.open_feedback_count ? "—" : documentDistillationTaskLabel(item.current_task)}</Badge></td>
              <td className="px-3 py-3 text-xs text-muted-foreground">{formatDocumentDistillationTime(item.updated_at)}</td>
              <td className="px-3 py-3"><Button asChild variant="ghost" size="icon"><Link href={buildDocumentWorkbenchDocumentUrl(item.document_id, WORKSPACE_SOURCE)} aria-label={`打开${item.title}`}><ArrowRight className="size-4" /></Link></Button></td>
            </tr>)}
            {documents.length === 0 ? <tr><td colSpan={8} className="px-5 py-12 text-center text-muted-foreground">尚未上传文档</td></tr> : null}
          </tbody>
        </table>
      </div>
      {unregisteredRuns.length ? <div className="border-t border-faint">
        <div className="flex items-center gap-2 px-5 py-3"><AlertTriangle className="size-4 text-warning-fg" /><h3 className="text-sm font-medium">待整理文档</h3><span className="text-xs text-muted-foreground">历史任务登记后可继续核对；无法证明原文完整性的任务需要按当前流程重新处理。</span></div>
        {unregisteredRuns.map((run) => <div key={run.run_id} className="flex flex-wrap items-center gap-3 border-t px-5 py-3 text-sm border-faint"><span className="font-medium">{run.source_title}</span><Badge variant={run.needs_attention ? "warning" : "secondary"}>{run.needs_attention ? "需要检查" : documentDistillationStageLabel(run.stage)}</Badge><span className="text-xs text-muted-foreground">{documentDistillationSourceAuthorityLabel(run.source_authority)}</span><Button className="ml-auto" variant="outline" size="sm" onClick={() => void register(run.run_id)}>登记文档</Button></div>)}
      </div> : null}
    </div>
  );
}
