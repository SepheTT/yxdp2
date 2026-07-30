"use client";

import Link from "next/link";
import React from "react";
import { AlertTriangle, ArrowRight, FileText, MessageSquareText, RefreshCw } from "lucide-react";

import { registerDocumentDistillationRun, type DocumentWorkspaceRun, type DocumentWorkspaceSummary } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  buildDocumentWorkbenchDocumentUrl,
  documentDistillationSourceAuthorityLabel,
  documentDistillationStageLabel,
  formatDocumentDistillationTime,
  formatDocumentTargetSummary,
} from "@/lib/document-distillation-workbench";

/** Rows opened from this list return to this list. */
const WORKSPACE_SOURCE = { entry: "workspace" as const, libraryFileId: null };

/**
 * 文档、来源、原文问答、整理状态、最近更新、打开.
 *
 * This is an overview of documents that already entered 文档知识, not a second file
 * list and not a task centre. 问这份文档 is a visible direct entry, and the
 * derivation state is a *summary of every target* — there is no per-row
 * "按目标整理" primary action pretending a document has exactly one objective.
 */
export function DocumentDistillationWorkspaceList({
  documents,
  unregisteredRuns,
  onRefresh,
  onRegistered,
  onAskDocument,
}: {
  documents: DocumentWorkspaceSummary[];
  unregisteredRuns: DocumentWorkspaceRun[];
  onRefresh: () => void;
  onRegistered: (documentId: string) => void;
  onAskDocument: (documentId: string) => void;
}) {
  async function register(runId: string) {
    const result = await registerDocumentDistillationRun(runId);
    onRegistered(result.document.document_id);
  }

  /**
   * The source label states what is true, and never hides 问这份文档.
   *
   * A document whose *new* parse failed can still answer from the old one; only
   * a document with no usable source at all loses the entry.
   */
  function sourceLabel(item: DocumentWorkspaceSummary): { text: string; tone: "success" | "secondary" | "warning" } {
    if (item.source_status === "processing") {
      return item.chat_status === "ready"
        ? { text: "旧原文可用，新版本解析中", tone: "secondary" }
        : { text: "解析中", tone: "secondary" };
    }
    if (item.source_status === "ready") return { text: "可问答", tone: "success" };
    return item.chat_status === "ready"
      ? { text: "旧原文可用，新版本失败", tone: "warning" }
      : { text: "处理失败", tone: "warning" };
  }

  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between border-b px-5 py-3 border-faint">
        <div><h2 className="text-sm font-semibold">文档与当前状态</h2><p className="mt-1 text-xs text-muted-foreground">上传后先用于原文检索；需要时再创建定向整理。</p></div>
        <Button variant="ghost" size="icon" title="刷新" onClick={onRefresh}><RefreshCw className="size-4" /></Button>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[860px] text-sm" data-testid="document-workspace-table">
          <thead className="border-b bg-surface-subtle text-left text-xs text-muted-foreground border-faint"><tr><th className="px-5 py-2 font-medium">文档</th><th className="px-3 py-2 font-medium">来源</th><th className="px-3 py-2 font-medium">原文问答</th><th className="px-3 py-2 font-medium">整理状态</th><th className="px-3 py-2 font-medium">最近更新</th><th className="w-12 px-3 py-2 font-medium">打开</th></tr></thead>
          <tbody>
            {documents.map((item) => {
              const source = sourceLabel(item);
              const targets = item.target_summary;
              return <tr key={item.document_id} className="border-b hover:bg-surface-subtle/60 border-faint">
                <td className="px-5 py-3"><Link href={buildDocumentWorkbenchDocumentUrl(item.document_id, WORKSPACE_SOURCE)} className="flex items-center gap-2 font-medium hover:underline"><FileText className="size-4 text-muted-foreground" />{item.title}</Link></td>
                <td className="px-3 py-3 text-xs text-muted-foreground">{documentDistillationSourceAuthorityLabel(item.source_authority)}</td>
                {/* 问这份文档 is gated on `chat_status` alone — the current
                    整理结果 and the target states have no say in whether the
                    original document can be questioned. */}
                <td className="px-3 py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant={source.tone}>{source.text}</Badge>
                    {item.chat_status === "ready" ? (
                      <Button
                        size="sm"
                        variant="outline"
                        data-testid={`document-ask-${item.document_id}`}
                        onClick={() => onAskDocument(item.document_id)}
                      >
                        <MessageSquareText className="size-4" />问这份文档
                      </Button>
                    ) : null}
                  </div>
                </td>
                {/* One cell for every target, not one target pretending to be all. */}
                <td className="max-w-[18rem] px-3 py-3" data-testid={`document-target-summary-${item.document_id}`}>
                  <Link className="text-xs hover:underline" href={buildDocumentWorkbenchDocumentUrl(item.document_id, WORKSPACE_SOURCE, { tab: "review" })}>
                    {formatDocumentTargetSummary(targets)}
                  </Link>
                  {targets.updated_since_current_count > 0 ? <div className="mt-1 text-xs text-warning-fg" data-testid={`document-target-pending-merge-${item.document_id}`}>{targets.updated_since_current_count} 个已保存目标有更新待合并</div> : null}
                  {item.open_feedback_count ? <div className="mt-1 text-xs text-warning-fg">{item.open_feedback_count} 条未处理反馈</div> : null}
                </td>
                <td className="px-3 py-3 text-xs text-muted-foreground">{formatDocumentDistillationTime(item.updated_at)}</td>
                <td className="px-3 py-3"><Button asChild variant="ghost" size="icon"><Link href={buildDocumentWorkbenchDocumentUrl(item.document_id, WORKSPACE_SOURCE)} aria-label={`打开${item.title}`}><ArrowRight className="size-4" /></Link></Button></td>
              </tr>;
            })}
            {documents.length === 0 ? <tr><td colSpan={6} className="px-5 py-12 text-center text-muted-foreground">尚未上传文档</td></tr> : null}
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
