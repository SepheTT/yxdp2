"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { FileSearch } from "lucide-react";

import {
  getDocumentDistillationWorkspace,
  type DocumentWorkspaceRun,
  type DocumentWorkspaceSummary,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { DocumentDistillationIntakeDialog } from "@/components/document-distillation/DocumentDistillationIntakeDialog";
import { buildDocumentWorkbenchDocumentUrl } from "@/lib/document-distillation-workbench";

/** Everything reached from this list returns to this list. */
const WORKSPACE_SOURCE = { entry: "workspace" as const, libraryFileId: null };
import { DocumentDistillationWorkspaceList } from "@/components/document-distillation/DocumentDistillationWorkspaceList";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";

type Filter = "all" | "review" | "feedback" | "running" | "failed";

export default function DocumentDistillationPage() {
  const { user } = useAuth();
  const router = useRouter();
  const [documents, setDocuments] = useState<DocumentWorkspaceSummary[]>([]);
  const [unregistered, setUnregistered] = useState<DocumentWorkspaceRun[]>([]);
  const [filter, setFilter] = useState<Filter>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    if (user && user.role !== "admin") router.replace("/");
  }, [router, user]);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const result = await getDocumentDistillationWorkspace();
      setDocuments(result.documents);
      setUnregistered(result.unregistered_runs);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (user?.role === "admin") void refresh();
  }, [refresh, user?.role]);

  const visible = useMemo(() => documents.filter((item) => {
    if (filter === "review") return item.pending_review_count > 0;
    if (filter === "feedback") return item.open_feedback_count > 0;
    if (filter === "running") return ["等待整理完成", "开始预检", "确认整理范围", "开始整理"].includes(item.current_task);
    if (filter === "failed") return item.active_run?.needs_attention || item.active_run?.status === "failed";
    return true;
  }), [documents, filter]);

  if (!user || user.role !== "admin") return null;

  return <>
    <Header fixed><div className="flex min-w-0 items-center gap-3"><FileSearch className="size-5 text-muted-foreground" /><h1 className="truncate text-base font-semibold">文档知识</h1></div></Header>
    <Main className="gap-0 px-0 py-0">
      <section className="flex flex-wrap items-center gap-3 border-b px-5 py-4">
        <div className="mr-auto"><h2 className="text-lg font-semibold">文档知识</h2><p className="mt-1 text-sm text-muted-foreground">上传后即可检索和问答；需要时再按目标整理信息。</p></div>
        <DocumentDistillationIntakeDialog documents={documents} onCreated={(result) => router.push(buildDocumentWorkbenchDocumentUrl(result.document_id, WORKSPACE_SOURCE))} />
      </section>
      <div className="flex flex-wrap gap-1 border-b px-5 py-2" role="tablist" aria-label="待办筛选">
        {([
          ["all", "全部"], ["review", "待审核"], ["feedback", "有反馈"], ["running", "进行中"], ["failed", "需处理"],
        ] as const).map(([value, label]) => <Button key={value} role="tab" aria-selected={filter === value} variant={filter === value ? "secondary" : "ghost"} size="sm" onClick={() => setFilter(value)}>{label}</Button>)}
      </div>
      {error ? <div className="border-b border-danger-border bg-danger-bg px-5 py-3 text-sm text-danger-fg">{error}</div> : null}
      {loading ? <div className="px-5 py-12 text-center text-sm text-muted-foreground">正在加载文档…</div> : <DocumentDistillationWorkspaceList documents={visible} unregisteredRuns={unregistered} onRefresh={() => void refresh()} onRegistered={(documentId) => router.push(`/document-distillation/documents/${documentId}`)} />}
    </Main>
  </>;
}
