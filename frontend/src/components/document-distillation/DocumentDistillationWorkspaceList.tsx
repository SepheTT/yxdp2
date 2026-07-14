"use client";

import Link from "next/link";
import { AlertTriangle, ArrowRight, FileText, RefreshCw } from "lucide-react";

import { registerDocumentDistillationRun, type DocumentWorkspaceRun, type DocumentWorkspaceSummary } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

function formatTime(value: string): string {
  if (!value) return "-";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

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

  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between border-b px-5 py-3">
        <div><h2 className="text-sm font-semibold">文档与当前任务</h2><p className="mt-1 text-xs text-muted-foreground">按待办排序，不需要记忆内部运行标识。</p></div>
        <Button variant="ghost" size="icon" title="刷新" onClick={onRefresh}><RefreshCw className="size-4" /></Button>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[860px] text-sm">
          <thead className="border-b bg-surface-subtle text-left text-xs text-muted-foreground"><tr><th className="px-5 py-2 font-medium">文档</th><th className="px-3 py-2 font-medium">当前版本</th><th className="px-3 py-2 font-medium">现在要做</th><th className="px-3 py-2 font-medium">待审核</th><th className="px-3 py-2 font-medium">未处理反馈</th><th className="px-3 py-2 font-medium">Chat</th><th className="px-3 py-2 font-medium">更新时间</th><th className="w-12 px-3 py-2" /></tr></thead>
          <tbody>
            {documents.map((item) => <tr key={item.document_id} className="border-b hover:bg-surface-subtle/60">
              <td className="px-5 py-3"><Link href={`/document-distillation/documents/${item.document_id}`} className="flex items-center gap-2 font-medium hover:underline"><FileText className="size-4 text-muted-foreground" />{item.title}</Link><div className="mt-1 text-xs text-muted-foreground">{item.source_authority}</div></td>
              <td className="px-3 py-3">{item.current_version_number ? `v${item.current_version_number}` : <span className="text-muted-foreground">未发布</span>}</td>
              <td className="px-3 py-3"><Badge variant={item.open_feedback_count ? "warning" : "secondary"}>{item.current_task}</Badge></td>
              <td className="px-3 py-3 tabular-nums">{item.pending_review_count}</td>
              <td className="px-3 py-3 tabular-nums">{item.open_feedback_count}</td>
              <td className="px-3 py-3">{item.chat_status === "ready" ? "可验收" : "未发布"}</td>
              <td className="px-3 py-3 text-xs text-muted-foreground">{formatTime(item.updated_at)}</td>
              <td className="px-3 py-3"><Button asChild variant="ghost" size="icon"><Link href={`/document-distillation/documents/${item.document_id}`} aria-label={`打开${item.title}`}><ArrowRight className="size-4" /></Link></Button></td>
            </tr>)}
            {documents.length === 0 ? <tr><td colSpan={8} className="px-5 py-12 text-center text-muted-foreground">尚未上传蒸馏文档</td></tr> : null}
          </tbody>
        </table>
      </div>
      {unregisteredRuns.length ? <div className="border-t">
        <div className="flex items-center gap-2 px-5 py-3"><AlertTriangle className="size-4 text-warning-fg" /><h3 className="text-sm font-medium">待登记文档</h3><span className="text-xs text-muted-foreground">旧运行可以登记后继续；legacy 运行仍不能绕过覆盖门发布。</span></div>
        {unregisteredRuns.map((run) => <div key={run.run_id} className="flex flex-wrap items-center gap-3 border-t px-5 py-3 text-sm"><span className="font-medium">{run.source_title}</span><Badge variant={run.needs_attention ? "warning" : "secondary"}>{run.needs_attention ? "需要检查" : run.stage}</Badge><span className="text-xs text-muted-foreground">{run.source_authority}</span><Button className="ml-auto" variant="outline" size="sm" onClick={() => void register(run.run_id)}>登记为文档</Button></div>)}
      </div> : null}
    </div>
  );
}
