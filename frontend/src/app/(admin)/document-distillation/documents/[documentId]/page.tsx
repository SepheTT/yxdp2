"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, ChevronDown, FileSearch, MessageSquareText } from "lucide-react";

import {
  createCurrentDocumentChatSession,
  getDocumentWorkspace,
  getLibraryFile,
  type DocumentWorkspaceDetail,
  type LibraryFile,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { DocumentContentReview } from "@/components/document-distillation/DocumentContentReview";
import { DocumentCoverageReview } from "@/components/document-distillation/DocumentCoverageReview";
import { DocumentDistillationIntakeDialog } from "@/components/document-distillation/DocumentDistillationIntakeDialog";
import { DocumentDistillationOverview } from "@/components/document-distillation/DocumentDistillationOverview";
import { DocumentFeedbackWorkspace } from "@/components/document-distillation/DocumentFeedbackWorkspace";
import { DocumentVersionPanel } from "@/components/document-distillation/DocumentVersionPanel";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { documentDistillationTaskLabel, formatDocumentDistillationTime } from "@/lib/document-distillation-workbench";

type Tab = "overview" | "coverage" | "review" | "feedback" | "versions";

const TABS: Array<[Tab, string]> = [
  ["overview", "概览"],
  ["coverage", "原文核对"],
  ["review", "知识审核"],
  ["feedback", "问题反馈"],
  ["versions", "发布版本"],
];

export default function DocumentDistillationDocumentPage() {
  const params = useParams();
  const searchParams = useSearchParams();
  const router = useRouter();
  const { user } = useAuth();
  const documentId = String(params.documentId || "");
  const requestedTab = String(searchParams.get("tab") || "overview");
  const tab: Tab = TABS.some(([value]) => value === requestedTab) ? requestedTab as Tab : "overview";
  const requestedRunId = searchParams.get("run") || "";
  const tableId = searchParams.get("table") || undefined;
  const caseId = searchParams.get("case") || undefined;
  const itemId = searchParams.get("item") || undefined;
  const [detail, setDetail] = useState<DocumentWorkspaceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [previewFile, setPreviewFile] = useState<LibraryFile | null>(null);
  const [previewPage, setPreviewPage] = useState(1);
  const [previewOpen, setPreviewOpen] = useState(false);

  useEffect(() => {
    if (user && user.role !== "admin") router.replace("/");
  }, [router, user]);

  const refresh = useCallback(async () => {
    setError("");
    try {
      setDetail(await getDocumentWorkspace(documentId));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, [documentId]);

  useEffect(() => {
    if (user?.role === "admin") void refresh();
  }, [refresh, user?.role]);

  const activeRun = useMemo(() => {
    if (!detail) return null;
    return detail.runs.find((run) => run.run_id === requestedRunId)
      || detail.active_run
      || detail.runs[0]
      || null;
  }, [detail, requestedRunId]);

  function openTab(next: Tab, additions?: Record<string, string | undefined>) {
    const query = new URLSearchParams();
    query.set("tab", next);
    if (activeRun?.run_id) query.set("run", activeRun.run_id);
    for (const [key, value] of Object.entries(additions || {})) if (value) query.set(key, value);
    router.replace(`/document-distillation/documents/${encodeURIComponent(documentId)}?${query.toString()}`);
  }

  function selectRun(runId: string) {
    const query = new URLSearchParams();
    query.set("tab", tab);
    query.set("run", runId);
    router.replace(`/document-distillation/documents/${encodeURIComponent(documentId)}?${query.toString()}`);
  }

  async function openPdf(page: number) {
    if (!activeRun?.source_file_id) {
      setError("当前运行没有可预览的源文件。");
      return;
    }
    setError("");
    try {
      const file = await getLibraryFile(activeRun.source_file_id);
      setPreviewFile(file);
      setPreviewPage(page);
      setPreviewOpen(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }

  async function openCurrentVersionChat() {
    const next = await createCurrentDocumentChatSession(documentId);
    router.push(`/chat/${next.session_id}`);
  }

  const openFeedbackCount = useMemo(() => detail?.remediation_cases.filter((item) => !["resolved", "dismissed"].includes(item.status)).length || 0, [detail]);

  if (!user || user.role !== "admin") return null;

  return <>
    <Header fixed>
      <div className="flex min-w-0 items-center gap-2">
        <Button asChild variant="ghost" size="icon" title="返回文档列表"><Link href="/document-distillation"><ArrowLeft className="size-4" /></Link></Button>
        <FileSearch className="size-5 text-muted-foreground" />
        <h1 className="truncate text-base font-semibold">{detail?.document.title || "文档工作台"}</h1>
      </div>
    </Header>
    <Main className="gap-0 px-0 py-0">
      {error ? <div className="border-b border-danger-border bg-danger-bg px-5 py-3 text-sm text-danger-fg">{error}</div> : null}
      {loading ? <div className="px-5 py-16 text-center text-sm text-muted-foreground">正在加载文档…</div> : detail ? <>
        <section className="flex flex-wrap items-start gap-4 border-b px-5 py-4">
          <div className="w-full lg:min-w-0 lg:flex-1"><div className="flex flex-wrap items-center gap-2"><h2 className="text-lg font-semibold">{detail.document.title}</h2>{detail.current_version ? <Badge variant="success">已发布 v{detail.current_version.version_number}</Badge> : <Badge variant="secondary">尚未发布</Badge>}{detail.current_version && activeRun && detail.current_version.run_id !== activeRun.run_id ? <Badge variant="outline">新版本处理中</Badge> : null}</div><p className="mt-1 text-sm text-muted-foreground">{activeRun?.run_id === detail.current_version?.run_id ? "当前版本已可用于智能问答。" : documentDistillationTaskLabel(detail.current_task)}</p></div>
          {detail.runs.length > 1 ? <div className="w-full lg:w-64"><div className="mb-1 text-xs text-muted-foreground">处理批次</div><Select value={activeRun?.run_id || ""} onValueChange={selectRun}><SelectTrigger aria-label="选择处理批次"><SelectValue placeholder="选择处理批次" /></SelectTrigger><SelectContent>{detail.runs.map((run) => <SelectItem key={run.run_id} value={run.run_id}>{run.run_id === detail.current_version?.run_id ? `已发布 v${detail.current_version.version_number}` : "处理批次"} · {formatDocumentDistillationTime(run.updated_at)}</SelectItem>)}</SelectContent></Select></div> : null}
          {detail.current_version ? <Button variant="outline" onClick={() => void openCurrentVersionChat()}><MessageSquareText className="size-4" />测试问答</Button> : null}
          <DocumentDistillationIntakeDialog
            documents={[]}
            defaultDocument={{ document_id: documentId, title: detail.document.title }}
            defaultParseStrategy="mineru_table_first"
            defaultSourceAuthority={detail.document.source_authority || ""}
            triggerLabel="重新解析新版本"
            triggerVariant="outline"
            triggerTestId="document-redistill-action"
            onCreated={(result) => {
              void refresh();
              router.replace(`/document-distillation/documents/${encodeURIComponent(documentId)}?tab=overview&run=${encodeURIComponent(result.run_id)}`);
            }}
          />
          <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-right text-xs text-muted-foreground"><span>待审核</span><strong className="text-foreground">{Math.max(0, (activeRun?.candidate_count || 0) - (activeRun?.decided_count || 0))}</strong><span>未处理反馈</span><strong className="text-foreground">{openFeedbackCount}</strong></div>
        </section>

        <nav className="flex overflow-x-auto border-b px-5" aria-label="文档工作台页面">
          {TABS.map(([value, label]) => <button key={value} type="button" className={`shrink-0 border-b-2 px-4 py-3 text-sm ${tab === value ? "border-foreground font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground"}`} onClick={() => openTab(value)}>{label}{value === "feedback" && openFeedbackCount ? ` (${openFeedbackCount})` : ""}</button>)}
        </nav>

        {tab === "overview" ? <DocumentDistillationOverview run={activeRun} currentVersionRunId={detail.current_version?.run_id} onChanged={refresh} onOpenReview={() => openTab("review")} onOpenCoverage={() => openTab("coverage")} /> : null}
        {tab === "coverage" ? activeRun ? <DocumentCoverageReview run={activeRun} isCurrentVersion={activeRun.run_id === detail.current_version?.run_id} initialTableId={tableId} initialItemId={itemId} onSelectTable={(nextTableId) => openTab("coverage", { table: nextTableId })} onOpenItem={(nextItemId) => openTab("review", { item: nextItemId })} onOpenPdf={(page) => void openPdf(page)} onChanged={refresh} /> : <Empty text="该文档还没有可审核的蒸馏任务。" /> : null}
        {tab === "review" ? activeRun ? <DocumentContentReview documentId={documentId} runId={activeRun.run_id} currentVersionId={detail.current_version?.version_id} isCurrentVersion={activeRun.run_id === detail.current_version?.run_id} initialItemId={itemId} onOpenTable={(nextTableId, nextItemId) => openTab("coverage", { table: nextTableId, item: nextItemId })} onChanged={refresh} /> : <Empty text="该文档还没有可审核的蒸馏任务。" /> : null}
        {tab === "feedback" ? activeRun || detail.remediation_cases.length || detail.current_version ? <DocumentFeedbackWorkspace documentId={documentId} currentUserId={user.user_id} hasCurrentVersion={Boolean(detail.current_version)} cases={detail.remediation_cases} initialCaseId={caseId} onChanged={refresh} /> : <Empty text="尚未收到问答反馈。" /> : null}
        {tab === "versions" ? <DocumentVersionPanel documentId={documentId} /> : null}

        <details className="border-t px-5 py-3 text-xs text-muted-foreground">
          <summary className="flex cursor-pointer list-none items-center gap-1 font-medium"><ChevronDown className="size-3.5" />技术详情</summary>
          <div className="mt-3 grid gap-2 md:grid-cols-2"><span>文档标识：{detail.document.document_id}</span><span>当前任务运行：{activeRun?.run_id || "无"}</span><span>版本数：{detail.versions.length}</span><span>运行数：{detail.runs.length}</span></div>
        </details>
      </> : null}
    </Main>
    <LibraryFilePreviewDialog open={previewOpen} onOpenChange={setPreviewOpen} file={previewFile} initialPage={previewPage} />
  </>;
}

function Empty({ text }: { text: string }) {
  return <div className="px-5 py-16 text-center text-sm text-muted-foreground">{text}</div>;
}
