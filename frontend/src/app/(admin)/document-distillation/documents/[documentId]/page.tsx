"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, ChevronDown, FileSearch, MessageSquareText } from "lucide-react";

import {
  createCurrentDocumentChatSession,
  discardTargetedDocumentDerivation,
  getCurrentDerivedDocument,
  getDocumentWorkspace,
  getLibraryFile,
  reauthorizeTargetedDocumentDerivationModel,
  retryCurrentDocumentSourceIndex,
  startDocumentDistillationRun,
  type DocumentWorkspaceDetail,
  type CurrentDerivedDocument,
  type LibraryFile,
  type DocumentWorkspaceRun,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { DocumentContentReview } from "@/components/document-distillation/DocumentContentReview";
import { CurrentDerivedDocumentView } from "@/components/document-distillation/CurrentDerivedDocumentView";
import { DocumentCoverageReview } from "@/components/document-distillation/DocumentCoverageReview";
import { DocumentDistillationIntakeDialog } from "@/components/document-distillation/DocumentDistillationIntakeDialog";
import {
  buildDocumentWorkbenchBackTarget,
  buildDocumentWorkbenchDocumentUrl,
  documentWorkbenchTabLabel,
  getVisibleDocumentWorkbenchTabs,
  isDocumentDerivationRunActive,
  parseDocumentWorkbenchEntry,
  resolveDocumentWorkbenchTab,
  shouldOfferLegacyFullRunEntry,
  type DocumentWorkbenchTab,
} from "@/lib/document-distillation-workbench";
import { DocumentDistillationOverview } from "@/components/document-distillation/DocumentDistillationOverview";
import { DocumentFeedbackWorkspace } from "@/components/document-distillation/DocumentFeedbackWorkspace";
import { DocumentSourceWorkspace } from "@/components/document-distillation/DocumentSourceWorkspace";
import { DocumentTargetedProgressBanner } from "@/components/document-distillation/DocumentTargetedProgressBanner";
import { DocumentVersionPanel } from "@/components/document-distillation/DocumentVersionPanel";
import { TargetedDerivationDialog } from "@/components/document-distillation/TargetedDerivationDialog";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { documentDistillationTaskLabel, formatDocumentDistillationTime } from "@/lib/document-distillation-workbench";

const DERIVATION_POLL_INTERVAL_MS = 3000;

export default function DocumentDistillationDocumentPage() {
  const params = useParams();
  const searchParams = useSearchParams();
  const router = useRouter();
  const { user } = useAuth();
  const documentId = String(params.documentId || "");
  // Where the user came from. Every internal navigation below must carry this
  // through, or the back button silently changes meaning mid-session.
  const entrySource = parseDocumentWorkbenchEntry(searchParams);
  const backTarget = buildDocumentWorkbenchBackTarget(entrySource);
  const requestedTab = String(searchParams.get("tab") || "overview");
  const requestedRunId = searchParams.get("run") || "";
  const tableId = searchParams.get("table") || undefined;
  const caseId = searchParams.get("case") || undefined;
  const itemId = searchParams.get("item") || undefined;
  const [detail, setDetail] = useState<DocumentWorkspaceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [previewFile, setPreviewFile] = useState<LibraryFile | null>(null);
  const [previewPage, setPreviewPage] = useState(1);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [currentDerived, setCurrentDerived] = useState<CurrentDerivedDocument | null>(null);
  const [busyAction, setBusyAction] = useState("");

  useEffect(() => {
    if (user && user.role !== "admin") router.replace("/");
  }, [router, user]);

  const refresh = useCallback(async () => {
    setError("");
    try {
      const [workspace, derived] = await Promise.all([
        getDocumentWorkspace(documentId),
        getCurrentDerivedDocument(documentId),
      ]);
      setDetail(workspace);
      setCurrentDerived(derived);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, [documentId]);

  useEffect(() => {
    if (user?.role === "admin") void refresh();
  }, [refresh, user?.role]);

  useEffect(() => {
    if (detail?.source_status !== "processing") return;
    const timer = window.setInterval(() => void refresh(), 2000);
    return () => window.clearInterval(timer);
  }, [detail?.source_status, refresh]);

  const targetedRuns = useMemo(() => {
    const fromRuns = (detail?.runs || []).filter((run) => run.run_kind === "targeted_derivation");
    // `runs` is authoritative, but retain the existing singular projection as
    // a safe compatibility fallback while a just-created manifest has not yet
    // appeared in a workspace scan.
    const projected = detail?.derivation_run;
    return projected?.run_kind === "targeted_derivation" && !fromRuns.some((run) => run.run_id === projected.run_id)
      ? [projected, ...fromRuns]
      : fromRuns;
  }, [detail?.derivation_run, detail?.runs]);
  const executionTargetRun = useMemo(
    () => targetedRuns.find((run) => ["prepared", "running", "partially_failed", "source_stale"].includes(String(run.targeted_status || ""))) || null,
    [targetedRuns],
  );
  const reviewTargets = useMemo(
    () => targetedRuns.filter((run) => run.targeted_status === "review_pending"),
    [targetedRuns],
  );
  // A target whose creation baseline is no longer the current version cannot be
  // reviewed or published: the server closes that publish with
  // `current_version_conflict`, so the only honest exit is discard + recreate.
  const isStaleTarget = useCallback(
    (run: DocumentWorkspaceRun | null | undefined) => Boolean(
      run && (run.expected_current_version_id || null) !== (detail?.current_version?.version_id || null),
    ),
    [detail?.current_version?.version_id],
  );
  const reviewTargetRun = useMemo(() => {
    if (!reviewTargets.length) return null;
    // The URL only selects a target it actually identifies. Anything else falls
    // back to the most recent target a person can still act on, preferring one
    // that is both reviewable and not superseded.
    return reviewTargets.find((run) => run.run_id === requestedRunId)
      || reviewTargets.find((run) => run.review_ready && !isStaleTarget(run))
      || reviewTargets[0];
  }, [isStaleTarget, requestedRunId, reviewTargets]);
  const reviewTargetIsStale = isStaleTarget(reviewTargetRun);
  const derivationActive = isDocumentDerivationRunActive(executionTargetRun);
  useEffect(() => {
    // Only a stage the pipeline is actually advancing is polled. `prepared`
    // waits for the user, so polling it would never end.
    if (!derivationActive) return;
    const timer = window.setInterval(() => void refresh(), DERIVATION_POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [derivationActive, refresh]);

  const activeRun = useMemo(() => {
    if (!detail) return null;
    return detail.runs.find((run) => run.run_id === requestedRunId)
      || detail.active_run
      || detail.derivation_run
      || detail.source_run
      || detail.runs[0]
      || null;
  }, [detail, requestedRunId]);

  const openFeedbackCount = useMemo(() => detail?.remediation_cases.filter((item) => !["resolved", "dismissed"].includes(item.status)).length || 0, [detail]);
  // The visible tabs and the tab a URL resolves to come from one pure function
  // pair, used here in production — not a helper the tests own alone.
  const visibleTabs = useMemo(
    () => getVisibleDocumentWorkbenchTabs({
      // Any target still waiting for review keeps the tab enterable, including a
      // superseded one — its explanation and its 丢弃 exit live in there.
      hasReviewableDraft: reviewTargets.some((run) => run.review_ready),
    }),
    [reviewTargets],
  );
  const tab: DocumentWorkbenchTab = resolveDocumentWorkbenchTab(requestedTab, visibleTabs);
  const showLegacyEntry = shouldOfferLegacyFullRunEntry(activeRun);

  function openTab(next: DocumentWorkbenchTab, additions?: Record<string, string | undefined>) {
    router.replace(
      buildDocumentWorkbenchDocumentUrl(documentId, entrySource, {
        tab: next,
        run: reviewTargetRun?.run_id || activeRun?.run_id || undefined,
        ...(additions || {}),
      }),
    );
  }

  function selectRun(runId: string) {
    const selectedTarget = reviewTargets.some((run) => run.run_id === runId);
    router.replace(
      buildDocumentWorkbenchDocumentUrl(documentId, entrySource, { tab: selectedTarget ? "review" : tab, run: runId }),
    );
  }

  // Only ever *clears a selection the URL no longer identifies*. Rewriting the
  // URL whenever it merely differs from the fallback would keep firing on every
  // render, since nothing here makes the replaced value flow back as state.
  const staleRunSelection = Boolean(
    requestedRunId && reviewTargetRun && requestedRunId !== reviewTargetRun.run_id,
  );
  useEffect(() => {
    if (!staleRunSelection || !reviewTargetRun) return;
    router.replace(buildDocumentWorkbenchDocumentUrl(documentId, entrySource, { tab: requestedTab, run: reviewTargetRun.run_id }));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [staleRunSelection, reviewTargetRun?.run_id]);

  async function openPdf(page: number) {
    const sourceFileId = detail?.current_source?.source_file_id || detail?.source_run?.source_file_id;
    if (!sourceFileId) {
      setError("当前运行没有可预览的源文件。");
      return;
    }
    setError("");
    try {
      const file = await getLibraryFile(sourceFileId);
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

  async function retrySourceIndex() {
    setBusyAction("source-index");
    setError("");
    try {
      await retryCurrentDocumentSourceIndex(documentId);
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusyAction("");
    }
  }

  async function discardStaleDraft(target: DocumentWorkspaceRun) {
    if (!window.confirm("放弃这份已失效的整理草稿，并重新定位范围？")) return;
    setBusyAction("discard");
    setError("");
    try {
      await discardTargetedDocumentDerivation(
        documentId,
        target.run_id,
      );
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusyAction("");
    }
  }

  async function resumeDraft() {
    if (!executionTargetRun) return;
    const retry = executionTargetRun.targeted_status === "partially_failed";
    setBusyAction("resume");
    setError("");
    setNotice("");
    try {
      // Recovery only ever starts/retries the run that already exists.
      await startDocumentDistillationRun(executionTargetRun.run_id, retry);
      await refresh();
      // Staying on 原文 is the point: the run is a background task, and the
      // review page has nothing in it until the run produces candidates.
      setNotice("已开始整理，任务会在后台继续，你可以继续阅读或离开页面。");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusyAction("");
    }
  }

  async function reauthorizeAndResumeDraft() {
    if (!executionTargetRun || executionTargetRun.targeted_status !== "partially_failed") return;
    setBusyAction("reauthorize-model");
    setError("");
    setNotice("");
    try {
      const reauthorized = await reauthorizeTargetedDocumentDerivationModel(
        documentId,
        executionTargetRun.run_id,
        executionTargetRun.expected_current_version_id || null,
      );
      await startDocumentDistillationRun(executionTargetRun.run_id, true);
      await refresh();
      const model = reauthorized.resolved_model?.model_alias || reauthorized.resolved_model?.model_name || "当前模型";
      setNotice(`已重新授权 ${model}，保留 ${reauthorized.preserved_completed_unit_count} 个已完成单元，仅重试 ${reauthorized.failed_unit_count} 个失败单元。`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusyAction("");
    }
  }

  if (!user || user.role !== "admin") return null;

  const sourceFileId = detail?.current_source?.source_file_id || detail?.source_run?.source_file_id || null;

  return <>
    <Header fixed>
      <div className="flex min-w-0 items-center gap-2">
        <Button asChild variant="ghost" size="icon" title={entrySource.entry === "library" ? "返回资料库" : "返回文档知识"}><Link href={backTarget} data-testid="document-back-link"><ArrowLeft className="size-4" /></Link></Button>
        <FileSearch className="size-5 text-muted-foreground" />
        <h1 className="truncate text-base font-semibold">{detail?.document.title || "文档工作台"}</h1>
      </div>
    </Header>
    <Main className="gap-0 px-0 py-0">
      {error ? <div className="border-b border-danger-border bg-danger-bg px-5 py-3 text-sm text-danger-fg">{error}</div> : null}
      {notice ? <div className="border-b bg-surface-subtle px-5 py-3 text-sm border-faint" data-testid="document-notice">{notice}</div> : null}
      {/* The table structure is only trustworthy when the parse actually ran an
          authorized OCR backend. Saying nothing here would let a body-only parse
          read as "fully available", which is exactly what a table-dependent
          derivation must not assume. */}
      {detail && detail.current_source && !detail.current_source.canonical_source_ready && detail.chat_status === "ready" ? (
        <div
          className="border-b border-warning-border bg-warning-bg px-5 py-3 text-sm text-warning-fg"
          data-testid="document-source-version-warning"
        >
          这份文档的原文仍在使用旧版索引；重建完成后才会切换到新的解析版本。
        </div>
      ) : null}
      {loading ? <div className="px-5 py-16 text-center text-sm text-muted-foreground">正在加载文档…</div> : detail ? <>
        <section className="flex flex-wrap items-start gap-4 border-b px-5 py-4 border-faint">
          <div className="w-full lg:min-w-0 lg:flex-1"><div className="flex flex-wrap items-center gap-2"><h2 className="text-lg font-semibold">{detail.document.title}</h2>{detail.chat_status === "ready" ? <Badge variant="success">原文可问答</Badge> : detail.source_status === "processing" ? <Badge variant="secondary">原文解析中</Badge> : <Badge variant="warning">原文处理失败</Badge>}{detail.chat_status === "ready" && detail.source_status === "processing" ? <Badge variant="secondary">新版本解析中</Badge> : null}{detail.chat_status === "ready" && detail.source_status === "failed" ? <Badge variant="warning">新版本处理失败</Badge> : null}{detail.current_version ? <Badge variant="outline">已有整理结果 v{detail.current_version.version_number}</Badge> : <Badge variant="secondary">未创建整理结果</Badge>}{targetedRuns.length ? <Badge variant="outline">{reviewTargets.length} 个待审核目标</Badge> : null}</div><p className="mt-1 text-sm text-muted-foreground">{detail.chat_status === "ready" && detail.source_status !== "processing" && detail.source_status !== "failed" ? "上传解析后的原文已经可以直接检索；定向整理是可选操作。" : documentDistillationTaskLabel(detail.current_task)}</p></div>
          {reviewTargets.length ? <div className="w-full lg:w-80" data-testid="document-target-queue"><div className="mb-1 text-xs text-muted-foreground">待审核目标（{reviewTargets.length}）</div><Select value={reviewTargetRun?.run_id || ""} onValueChange={selectRun}><SelectTrigger aria-label="选择审核目标"><SelectValue placeholder="选择审核目标" /></SelectTrigger><SelectContent>{reviewTargets.map((run) => <SelectItem key={run.run_id} value={run.run_id}>{run.objective_text || "未命名整理目标"} · {isStaleTarget(run) ? "已过期" : run.review_ready ? "待审核" : "整理中"} · 已审核 {run.decided_count}/{run.candidate_count}</SelectItem>)}</SelectContent></Select>{executionTargetRun ? <p className="mt-1 text-xs text-muted-foreground">已有一个正在执行或待恢复的目标，完成或放弃后才能新建下一个。</p> : null}</div> : detail.runs.length > 1 ? <div className="w-full lg:w-64"><div className="mb-1 text-xs text-muted-foreground">处理批次</div><Select value={activeRun?.run_id || ""} onValueChange={selectRun}><SelectTrigger aria-label="选择处理批次"><SelectValue placeholder="选择处理批次" /></SelectTrigger><SelectContent>{detail.runs.map((run) => <SelectItem key={run.run_id} value={run.run_id}>{run.run_id === detail.current_version?.run_id ? `已发布 v${detail.current_version.version_number}` : "处理批次"} · {formatDocumentDistillationTime(run.updated_at)}</SelectItem>)}</SelectContent></Select></div> : null}
          {detail.chat_status === "ready" ? <Button variant="outline" onClick={() => void openCurrentVersionChat()}><MessageSquareText className="size-4" />问这份文档</Button> : null}
          {detail.chat_status !== "ready" && detail.source_run?.stage === "source_index_failed" ? <Button variant="outline" disabled={busyAction === "source-index"} onClick={() => void retrySourceIndex()}>重新建立索引</Button> : null}
          {executionTargetRun?.targeted_status === "source_stale" ? <Button variant="outline" disabled={busyAction === "discard"} onClick={() => void discardStaleDraft(executionTargetRun)}>放弃失效草稿</Button> : null}
          {reviewTargetRun && reviewTargetIsStale ? <Button variant="outline" disabled={busyAction === "discard"} onClick={() => void discardStaleDraft(reviewTargetRun)}>放弃过期目标</Button> : null}
          {/* Enqueue flips the pipeline stage to `queued` before the worker rewrites
              the targeted manifest, so a just-started or just-retried run really is
              prepared/partially_failed + queued for a moment. The stage decides: a
              run a worker is already moving must not still offer 开始整理 or
              只重试失败范围 next to its progress. */}
          {executionTargetRun?.targeted_status === "partially_failed" && !derivationActive ? <Button data-testid="retry-failed-scope" disabled={busyAction === "resume"} onClick={() => void resumeDraft()}>只重试失败范围</Button> : null}
          {executionTargetRun?.targeted_status === "partially_failed" && !derivationActive ? <Button variant="outline" data-testid="reauthorize-failed-scope" disabled={busyAction === "reauthorize-model"} onClick={() => void reauthorizeAndResumeDraft()}>更换模型后重新授权并重试</Button> : null}
          {executionTargetRun?.targeted_status === "prepared" && !derivationActive ? <Button data-testid="resume-prepared-run" disabled={busyAction === "resume"} onClick={() => void resumeDraft()}>开始整理</Button> : null}
          {reviewTargetRun?.review_ready ? <Button onClick={() => openTab("review", { run: reviewTargetRun.run_id })}>审核整理结果</Button> : null}
          <TargetedDerivationDialog
            documentId={documentId}
            currentVersionId={detail.current_version?.version_id || null}
            hasCurrentDerived={Boolean(detail.current_version)}
            disabled={detail.chat_status !== "ready" || detail.source_status === "processing" || Boolean(executionTargetRun)}
            onStarted={async () => {
              setError("");
              await refresh();
              setNotice("已开始整理，任务会在后台继续，你可以继续阅读或离开页面。");
            }}
            onCreatedButNotStarted={async () => {
              setNotice("");
              // The draft survived; the page now shows its own 开始整理.
              await refresh();
              setError("整理草稿已保存，但没有排入后台队列。可以在本页重新开始。");
            }}
          />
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
              router.replace(buildDocumentWorkbenchDocumentUrl(documentId, entrySource, { tab: "overview", run: result.run_id }));
            }}
          />
          <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-right text-xs text-muted-foreground"><span>待审核</span><strong className="text-foreground">{Math.max(0, (reviewTargetRun?.candidate_count || 0) - (reviewTargetRun?.decided_count || 0))}</strong><span>未处理反馈</span><strong className="text-foreground">{openFeedbackCount}</strong></div>
        </section>

        {derivationActive ? <DocumentTargetedProgressBanner
          objectiveText={executionTargetRun?.objective_text}
          completedUnits={executionTargetRun?.completed_units}
          totalUnits={executionTargetRun?.total_units}
          progressPercent={executionTargetRun?.progress_percent}
        /> : null}

        <nav className="flex overflow-x-auto border-b px-5 border-faint" aria-label="文档工作台页面">
          {visibleTabs.map((value) => <button key={value} type="button" className={`shrink-0 border-b-2 px-4 py-3 text-sm ${tab === value ? "border-foreground font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground"}`} onClick={() => openTab(value)}>{documentWorkbenchTabLabel(value)}{value === "feedback" && openFeedbackCount ? ` (${openFeedbackCount})` : ""}</button>)}
        </nav>

        {tab === "overview" ? <DocumentSourceWorkspace
          documentId={documentId}
          sourceFileId={sourceFileId}
          documentTitle={detail.document.title}
          rebuilding={busyAction === "source-index"}
          onRebuildSourceIndex={retrySourceIndex}
          onOpenFilePreview={(page) => void openPdf(page)}
        /> : null}
        {/* Kept reachable by its existing deep link for review evidence and
            diagnosis; deliberately out of the ordinary navigation. */}
        {tab === "coverage" ? detail.source_run ? <DocumentCoverageReview run={detail.source_run} isCurrentVersion={false} initialTableId={tableId} initialItemId={itemId} onSelectTable={(nextTableId) => openTab("coverage", { table: nextTableId })} onOpenItem={(nextItemId) => openTab("review", { item: nextItemId })} onOpenPdf={(page) => void openPdf(page)} onChanged={refresh} /> : <Empty text="该文档还没有可查看的原文结构。" /> : null}
        {tab === "legacy" ? <DocumentDistillationOverview run={activeRun} currentVersionRunId={detail.current_version?.run_id || undefined} onChanged={refresh} onOpenReview={() => openTab("review")} onOpenCoverage={() => openTab("coverage")} /> : null}
        {tab === "review" ? reviewTargetRun?.review_ready && !reviewTargetIsStale ? <DocumentContentReview documentId={documentId} runId={reviewTargetRun.run_id} currentVersionId={detail.current_version?.version_id || null} targetExpectedCurrentVersionId={reviewTargetRun.expected_current_version_id || null} currentDerivedItemCount={currentDerived?.item_count || 0} initialItemId={itemId} onOpenTable={(nextTableId, nextItemId) => openTab("coverage", { table: nextTableId, item: nextItemId })} onChanged={async () => { await refresh(); openTab("derived"); }} /> : reviewTargetRun && reviewTargetIsStale ? <Empty text="当前整理结果已经变化。此目标基于旧版本，不能继续审核或发布；请放弃后按当前整理结果重新创建。" /> : <Empty text="当前没有可审核的整理内容。原文可直接问答，需要时再按目标整理。" /> : null}
        {tab === "derived" ? <CurrentDerivedDocumentView documentId={documentId} onOpenPdf={(page) => void openPdf(page)} /> : null}
        {tab === "feedback" ? activeRun || detail.remediation_cases.length || detail.current_version ? <DocumentFeedbackWorkspace documentId={documentId} currentUserId={user.user_id} hasCurrentVersion={Boolean(detail.current_version)} cases={detail.remediation_cases} initialCaseId={caseId} onChanged={refresh} /> : <Empty text="尚未收到问答反馈。" /> : null}
        {tab === "versions" ? <DocumentVersionPanel documentId={documentId} /> : null}

        <details className="border-t px-5 py-3 text-xs text-muted-foreground border-faint">
          <summary className="flex cursor-pointer list-none items-center gap-1 font-medium"><ChevronDown className="size-3.5" />技术详情</summary>
          <div className="mt-3 grid gap-2 md:grid-cols-2"><span>文档标识：{detail.document.document_id}</span><span>当前任务运行：{activeRun?.run_id || "无"}</span><span>版本数：{detail.versions.length}</span><span>运行数：{detail.runs.length}</span></div>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button variant="ghost" size="sm" data-testid="open-versions-tab" onClick={() => openTab("versions")}>发布版本记录</Button>
            <Button variant="ghost" size="sm" data-testid="open-coverage-tab" onClick={() => openTab("coverage")}>原文结构核对</Button>
            {/* Only a legacy full run that still has an executable step. */}
            {showLegacyEntry ? <Button variant="ghost" size="sm" data-testid="open-legacy-tab" onClick={() => openTab("legacy")}>处理旧任务</Button> : null}
          </div>
        </details>
      </> : null}
    </Main>
    <LibraryFilePreviewDialog open={previewOpen} onOpenChange={setPreviewOpen} file={previewFile} initialPage={previewPage} />
  </>;
}

function Empty({ text }: { text: string }) {
  return <div className="px-5 py-16 text-center text-sm text-muted-foreground">{text}</div>;
}
