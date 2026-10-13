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
  retryDocumentSourceRun,
  saveDocumentTargetResult,
  startDocumentDistillationRun,
  type DocumentWorkspaceDetail,
  type CurrentDerivedDocument,
  type LibraryFile,
  type DocumentWorkspaceRun,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import {
  DocumentContentReview,
  type DocumentReviewSubmitSnapshot,
} from "@/components/document-distillation/DocumentContentReview";
import { DocumentTargetMergeDrawer } from "@/components/document-distillation/DocumentTargetMergeDrawer";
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
import { DocumentTargetQueue } from "@/components/document-distillation/DocumentTargetQueue";
import { projectDocumentReviewWorkspace } from "@/lib/document-review-workbench-view-model";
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
  // 资料库's 按目标整理 deep link. A one-shot intent, not a mode: it opens the one
  // existing TargetedDerivationDialog and is then stripped from the URL, so a
  // refresh or a back navigation does not re-open the drawer.
  const newTargetIntent = searchParams.get("intent") === "new-target";
  const [newTargetIntentPending, setNewTargetIntentPending] = useState(newTargetIntent);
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

  /**
   * A silent refresh keeps the mounted tree intact.
   *
   * Background polling must never flip `loading`: doing so unmounts the
   * three-column workbench and the merge drawer with it, which discarded a
   * user's unpublished conflict choices mid-review.
   */
  const refresh = useCallback(async (options?: { silent?: boolean }) => {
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
      if (!options?.silent) setLoading(false);
    }
  }, [documentId]);

  useEffect(() => {
    if (user?.role === "admin") void refresh();
  }, [refresh, user?.role]);

  useEffect(() => {
    if (detail?.source_status !== "processing") return;
    const timer = window.setInterval(() => void refresh({ silent: true }), 2000);
    return () => window.clearInterval(timer);
  }, [detail?.source_status, refresh]);

  const targetPairs = useMemo(() => {
    const pairs = detail?.targets || [];
    // `targets` is authoritative, but retain the singular projection as a safe
    // compatibility fallback while a just-created manifest has not yet appeared
    // in a workspace scan.
    const projected = detail?.derivation_run;
    return projected?.run_kind === "targeted_derivation"
      && !pairs.some((pair) => pair.run.run_id === projected.run_id)
      ? [{ run: projected, target_result: null }, ...pairs]
      : pairs;
  }, [detail?.derivation_run, detail?.targets]);
  // One projection owns "which target am I reviewing?", its progress numbers,
  // whether it is saved, and the single serial execution slot. The page, the left
  // queue, the candidate table and the merge drawer read only this.
  const reviewWorkspace = useMemo(
    () => projectDocumentReviewWorkspace<DocumentWorkspaceRun>({
      targets: targetPairs,
      currentSource: detail?.current_source || null,
      updatedSinceCurrentTargetResultIds: detail?.updated_since_current_target_result_ids || [],
      requestedRunId,
      // Never inferred from `chat_status`/`source_status`: whether a new target
      // can be created follows the same readiness projection that decides
      // whether `DocumentSourceWorkspace` mounts at all.
      sourceReady: detail?.source_readiness === "ready",
    }),
    [
      detail?.current_source,
      detail?.source_readiness,
      detail?.updated_since_current_target_result_ids,
      requestedRunId,
      targetPairs,
    ],
  );
  const executionTargetRun = reviewWorkspace.executionTarget;
  const reviewTargets = reviewWorkspace.targets;
  const selectedTarget = reviewWorkspace.selectedTarget;
  const reviewTargetRun = selectedTarget?.run || null;
  // Only the source anchor stales a target. Another target's merge publish does
  // not: that is exactly what used to expire every other pending target.
  const reviewTargetIsStale = Boolean(selectedTarget?.stale);
  const derivationActive = isDocumentDerivationRunActive(executionTargetRun);
  useEffect(() => {
    // Only a stage the pipeline is actually advancing is polled, and always
    // silently, so the workbench subtree and the merge drawer survive.
    if (!derivationActive) return;
    const timer = window.setInterval(() => void refresh({ silent: true }), DERIVATION_POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [derivationActive, refresh]);

  /** 独立保存: writes this target's result only; the current 整理结果 is untouched. */
  const saveTargetResult = useCallback(
    async (snapshot: DocumentReviewSubmitSnapshot) => {
      const result = await saveDocumentTargetResult(documentId, snapshot.runId, {
        expected_scope_hash: snapshot.expectedScopeHash,
        expected_decisions_hash: snapshot.expectedDecisionsHash,
        expected_parse_run_id: snapshot.expectedParseRunId,
        expected_coverage_state_hash: snapshot.expectedCoverageStateHash,
        expected_table_asset_hash: snapshot.expectedTableAssetHash,
        expected_result_revision: snapshot.expectedResultRevision,
      });
      // Refresh in place: staying on this target is the point, and the queue now
      // shows it as 已独立保存 with 合并发布 enabled.
      await refresh({ silent: true });
      return result.already_saved
        ? "这个目标的审核结果已经保存过，无需重复操作。"
        : `已保存这个目标的 ${result.accepted_item_count} 条保留内容，可参加合并发布。`;
    },
    [documentId, refresh],
  );

  // The run the *non-target* surfaces are about: 原文结构、旧任务 and the technical
  // details block. It is deliberately not part of the target queue's projection.
  const activeRun = useMemo(() => {
    if (!detail) return null;
    return detail.runs.find((run) => run.run_id === requestedRunId)
      || detail.active_run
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
      hasReviewableDraft: reviewTargets.some((target) => Boolean(target.run.review_ready)),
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
    const isReviewTarget = reviewTargets.some((target) => target.runId === runId);
    router.replace(
      buildDocumentWorkbenchDocumentUrl(documentId, entrySource, { tab: isReviewTarget ? "review" : tab, run: runId }),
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
    setBusyAction("open-chat");
    setError("");
    try {
      const next = await createCurrentDocumentChatSession(documentId);
      router.push(`/chat/${next.session_id}`);
    } catch {
      setError("创建文档问答失败，原文状态或权限可能已变化。请刷新文档后重试。");
    } finally { setBusyAction(""); }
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

  /**
   * Re-enqueues this document's own 原文 run — never index rebuild, never a
   * fresh intake. `already_active` gets its own message: a caller who just
   * found a live job is not the same event as one who started a new attempt.
   */
  async function retrySourceRun() {
    setBusyAction("source-run");
    setError("");
    setNotice("");
    try {
      const result = await retryDocumentSourceRun(documentId);
      await refresh();
      setNotice(
        result.already_active
          ? "原文解析任务已经在处理中，无需重复提交。"
          : "已重新提交原文解析，任务会在后台继续。",
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusyAction("");
    }
  }

  async function discardStaleDraft(target: DocumentWorkspaceRun) {
    if (!window.confirm("放弃这份基于旧原文的整理草稿，并按当前原文重新定位范围？")) return;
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

  /** Consume the one-shot intent: drop it from the URL, keep everything else. */
  const clearNewTargetIntent = useCallback(() => {
    setNewTargetIntentPending(false);
    const query = new URLSearchParams(searchParams.toString());
    if (!query.has("intent")) return;
    query.delete("intent");
    const suffix = query.toString();
    router.replace(
      `/document-distillation/documents/${encodeURIComponent(documentId)}${suffix ? `?${suffix}` : ""}`,
    );
  }, [documentId, router, searchParams]);

  /**
   * The one 新建整理目标 entry. The review page renders it in the left column
   * and only renames the trigger — same drawer, same scope preview, same
   * create/start API, same serial-execution guard.
   */
  function renderTargetedDerivationTrigger(options?: {
    triggerLabel?: string;
    triggerVariant?: "default" | "outline" | "ghost" | "secondary";
    triggerSize?: "default" | "sm";
  }) {
    if (!detail) return null;
    return (
      <TargetedDerivationDialog
        documentId={documentId}
        hasCurrentDerived={Boolean(detail.current_version)}
        disabled={!reviewWorkspace.canCreateTarget}
        triggerLabel={options?.triggerLabel}
        triggerVariant={options?.triggerVariant}
        triggerSize={options?.triggerSize}
        openSignal={newTargetIntentPending}
        onOpenSignalConsumed={clearNewTargetIntent}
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
    );
  }

  /**
   * The one 合并发布 entry, rendered into the review workbench's bottom bar.
   *
   * Built here and injected so its state sits outside the polled candidate/queue
   * subtree: a silent detail refresh must not unmount the drawer or reset the
   * conflict choices a reviewer already made.
   */
  const mergeDrawer = (
    <DocumentTargetMergeDrawer
      documentId={documentId}
      mergeableTargets={reviewWorkspace.mergeableTargets}
      canMerge={reviewWorkspace.canMerge}
      mergeBlockReason={reviewWorkspace.mergeBlockReason}
      onPublished={async (message) => {
        setError("");
        await refresh({ silent: true });
        setNotice(message);
      }}
    />
  );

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
          <div className="w-full lg:min-w-0 lg:flex-1"><div className="flex flex-wrap items-center gap-2"><h2 className="text-lg font-semibold">{detail.document.title}</h2>{detail.source_readiness === "ready" ? <Badge variant="success">原文可问答</Badge> : detail.source_reason === "document_source_index_unavailable" ? <Badge variant="warning">原文处理失败</Badge> : <Badge variant="secondary">原文尚未就绪</Badge>}{detail.chat_status === "ready" && detail.source_status === "processing" ? <Badge variant="secondary">新版本解析中</Badge> : null}{detail.chat_status === "ready" && detail.source_status === "failed" ? <Badge variant="warning">新版本处理失败</Badge> : null}{detail.current_version ? <Badge variant="outline">已有整理结果 v{detail.current_version.version_number}</Badge> : <Badge variant="secondary">未创建整理结果</Badge>}{reviewWorkspace.reviewPendingCount ? <Badge variant="outline" data-testid="document-review-pending-count">{reviewWorkspace.reviewPendingCount} 个待审核目标</Badge> : null}{reviewWorkspace.savedCount ? <Badge variant="outline" data-testid="document-saved-target-count">{reviewWorkspace.savedCount} 个已保存目标</Badge> : null}</div>{/* A not-ready source has no liveness to report: `current_task` turns a
              stale/failed source run into 等待原文解析完成, which reads as "a job is
              running, just wait". The state, not a task label, decides the copy. */}
          <p className="mt-1 text-sm text-muted-foreground" data-testid="document-header-status-copy">{detail.source_readiness !== "ready" ? (detail.source_reason === "document_source_index_unavailable" ? "原文已解析成功，但切片索引不可用，需要重新建立索引后才能按原文检索。" : "原文解析结果尚未就绪，并不表示当前有解析任务在运行；可在下方重试，或到任务列表查看这份文档的处理记录。") : detail.chat_status === "ready" && detail.source_status !== "processing" && detail.source_status !== "failed" ? "上传解析后的原文已经可以直接检索；定向整理是可选操作。" : documentDistillationTaskLabel(detail.current_task)}</p>
            {/* 真实的来源解析标识，没有人类可读的版本序号就不编造一个。 */}
            {tab === "review" && detail.current_source ? <p className="mt-1 text-xs text-muted-foreground" data-testid="document-review-source-identity">来源解析批次 {detail.current_source.parse_run_id}{detail.source_run?.updated_at ? ` · 更新于 ${formatDocumentDistillationTime(detail.source_run.updated_at)}` : ""}</p> : null}</div>
          {/* 审核页把目标选择交给左栏队列；这个紧凑下拉只服务其它标签。 */}
          {tab !== "review" && reviewTargets.length ? <div className="w-full lg:w-80" data-testid="document-target-queue"><div className="mb-1 text-xs text-muted-foreground">待审核目标（{reviewWorkspace.reviewPendingCount}）</div><Select value={reviewTargetRun?.run_id || ""} onValueChange={selectRun}><SelectTrigger aria-label="选择审核目标"><SelectValue placeholder="选择审核目标" /></SelectTrigger><SelectContent>{reviewTargets.map((target) => <SelectItem key={target.runId} value={target.runId}>{target.objectiveText} · {target.statusLabel} · 已审核 {target.reviewed}/{target.total}</SelectItem>)}</SelectContent></Select>{executionTargetRun ? <p className="mt-1 text-xs text-muted-foreground">{reviewWorkspace.createBlockReason}</p> : null}</div> : tab !== "review" && detail.runs.length > 1 ? <div className="w-full lg:w-64"><div className="mb-1 text-xs text-muted-foreground">处理批次</div><Select value={activeRun?.run_id || ""} onValueChange={selectRun}><SelectTrigger aria-label="选择处理批次"><SelectValue placeholder="选择处理批次" /></SelectTrigger><SelectContent>{detail.runs.map((run) => <SelectItem key={run.run_id} value={run.run_id}>{run.run_id === detail.current_version?.run_id ? `已发布 v${detail.current_version.version_number}` : "处理批次"} · {formatDocumentDistillationTime(run.updated_at)}</SelectItem>)}</SelectContent></Select></div> : null}
          {detail.chat_status === "ready" ? <Button variant="outline" disabled={busyAction === "open-chat"} onClick={() => void openCurrentVersionChat()}><MessageSquareText className="size-4" />问这份文档</Button> : null}
          {detail.chat_status !== "ready" && detail.source_run?.stage === "source_index_failed" ? <Button variant="outline" disabled={busyAction === "source-index"} onClick={() => void retrySourceIndex()}>重新建立索引</Button> : null}
          {/* 审核页的过期出口在左栏卡片里，页头不再重复。 */}
          {tab !== "review" && reviewTargetRun && reviewTargetIsStale ? <Button variant="outline" disabled={busyAction === "discard"} onClick={() => void discardStaleDraft(reviewTargetRun)}>放弃失效目标</Button> : null}
          {/* Enqueue flips the pipeline stage to `queued` before the worker rewrites
              the targeted manifest, so a just-started or just-retried run really is
              prepared/partially_failed + queued for a moment. The stage decides: a
              run a worker is already moving must not still offer 开始整理 or
              只重试失败范围 next to its progress. */}
          {tab !== "review" && executionTargetRun?.targeted_status === "partially_failed" && !derivationActive ? <Button data-testid="retry-failed-scope" disabled={busyAction === "resume"} onClick={() => void resumeDraft()}>只重试失败范围</Button> : null}
          {tab !== "review" && executionTargetRun?.targeted_status === "partially_failed" && !derivationActive ? <Button variant="outline" data-testid="reauthorize-failed-scope" disabled={busyAction === "reauthorize-model"} onClick={() => void reauthorizeAndResumeDraft()}>更换模型后重新授权并重试</Button> : null}
          {tab !== "review" && executionTargetRun?.targeted_status === "prepared" && !derivationActive ? <Button data-testid="resume-prepared-run" disabled={busyAction === "resume"} onClick={() => void resumeDraft()}>开始整理</Button> : null}
          {/* 审核标签内不再重复这个入口：标签和左栏目标卡片承担导航。 */}
          {tab !== "review" && reviewTargetRun?.review_ready ? <Button onClick={() => openTab("review", { run: reviewTargetRun.run_id })}>审核整理结果</Button> : null}
          {/* 审核页的新建整理目标入口在左栏标题右侧，这里只服务其它标签。 */}
          {tab !== "review" ? renderTargetedDerivationTrigger() : null}
          {/* A document-scoped recovery contract exists for not-ready source:
              document-redistill-action must not offer a bypass that starts a
              new run while that contract is what governs recovery. */}
          {detail.source_readiness === "ready" ? (
            <DocumentDistillationIntakeDialog
              documents={[]}
              defaultDocument={{ document_id: documentId, title: detail.document.title }}
              defaultParseStrategy="mineru_table_first"
              defaultSourceAuthority={detail.document.source_authority || ""}
              triggerLabel="重新解析当前文件"
              triggerVariant="outline"
              triggerTestId="document-redistill-action"
              onCreated={(result) => {
                void refresh();
                router.replace(buildDocumentWorkbenchDocumentUrl(documentId, entrySource, { tab: "overview", run: result.run_id }));
              }}
            />
          ) : null}
          {/* 待审核 counts review-pending targets only: a saved target is done
              work, and a running or stale one is not waiting for a reviewer. */}
          <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-right text-xs text-muted-foreground"><span>待审核目标</span><strong className="text-foreground">{reviewWorkspace.reviewPendingCount}</strong><span>已保存目标</span><strong className="text-foreground">{reviewWorkspace.savedCount}</strong><span>未处理反馈</span><strong className="text-foreground">{openFeedbackCount}</strong></div>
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

        {/* `DocumentSourceWorkspace` reads `/source-chunks`, which only a real
            `current_source` can answer. Mounting it on anything less — a
            queued/failed source run, an index that never built — is exactly
            what made that read fail; the compact panel below covers every
            other case and issues no such request. */}
        {tab === "overview" ? (
          detail.current_source && detail.source_readiness === "ready" ? (
            <DocumentSourceWorkspace
              documentId={documentId}
              sourceFileId={sourceFileId}
              documentTitle={detail.document.title}
              rebuilding={busyAction === "source-index"}
              onRebuildSourceIndex={retrySourceIndex}
              onOpenFilePreview={(page) => void openPdf(page)}
            />
          ) : (
            <DocumentSourceNotReadyPanel
              reason={detail.source_reason}
              retryable={Boolean(detail.source_run_retryable)}
              busy={busyAction}
              onRetrySourceRun={() => void retrySourceRun()}
              onRebuildIndex={() => void retrySourceIndex()}
              sourceFileId={sourceFileId}
              onOpenFilePreview={(page) => void openPdf(page)}
              backTarget={backTarget}
            />
          )
        ) : null}
        {/* Kept reachable by its existing deep link for review evidence and
            diagnosis; deliberately out of the ordinary navigation. */}
        {tab === "coverage" ? detail.source_run ? <DocumentCoverageReview run={detail.source_run} isCurrentVersion={false} initialTableId={tableId} initialItemId={itemId} onSelectTable={(nextTableId) => openTab("coverage", { table: nextTableId })} onOpenItem={(nextItemId) => openTab("review", { item: nextItemId })} onOpenPdf={(page) => void openPdf(page)} onChanged={refresh} /> : <Empty text="该文档还没有可查看的原文结构。" /> : null}
        {tab === "legacy" ? <DocumentDistillationOverview run={activeRun} currentVersionRunId={detail.current_version?.run_id || undefined} onChanged={refresh} onOpenReview={() => openTab("review")} onOpenCoverage={() => openTab("coverage")} /> : null}
        {/* The page owns the workbench shell: a fixed left target queue and the
            review content. Only the review tab uses it; 原文、当前整理结果 and
            反馈 keep their own reading layouts. Below 2xl the columns fall back
            to 目标 → 审核内容 in source order. */}
        {tab === "review" ? <div className="2xl:grid 2xl:grid-cols-[minmax(220px,250px)_minmax(0,1fr)] 2xl:items-start">
          <DocumentTargetQueue
            targets={reviewTargets}
            selectedRunId={reviewWorkspace.selectedRunId}
            onSelectTarget={selectRun}
            executionNote={reviewWorkspace.executionNote}
            createBlockReason={reviewWorkspace.createBlockReason}
            createTrigger={renderTargetedDerivationTrigger({ triggerLabel: "+ 新建整理目标", triggerVariant: "outline", triggerSize: "sm" })}
            onDiscardStaleTarget={(target) => void discardStaleDraft(target)}
            discarding={busyAction === "discard"}
          />
          <div className="min-w-0">
            {/* The target path can only save this target's own result. It gets no
                current-version props, so it cannot render a 替换当前整理结果
                confirmation and cannot reach the legacy publish endpoint. The
                合并发布 trigger is injected from here, outside the polled tree, so
                a silent refresh never resets the drawer's selection. */}
            {/* No `key` here on purpose: the component already resets on a
                `runId` change, and remounting it would take the injected merge
                drawer — and the selections inside it — down with it. */}
            {reviewTargetRun?.review_ready && !reviewTargetIsStale ? <DocumentContentReview
              runId={reviewTargetRun.run_id}
              submit={{
                kind: "save-target",
                expectedResultRevision: selectedTarget?.expectedResultRevision ?? null,
                onSaveResult: saveTargetResult,
              }}
              mergeAction={mergeDrawer}
              initialItemId={itemId}
              onOpenTable={(nextTableId, nextItemId) => openTab("coverage", { table: nextTableId, item: nextItemId })}
            /> : reviewTargetRun && reviewTargetIsStale ? <Empty text="这份原文已经有了新版本。此目标基于旧原文，不能继续审核、保存或合并；请放弃后按当前原文重新创建。" /> : <Empty text="当前没有可审核的整理内容。原文可直接问答，需要时再按目标整理。" />}
          </div>
        </div> : null}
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

/**
 * What the overview tab shows instead of `DocumentSourceWorkspace` whenever
 * there is no answerable 原文 yet — never a mounted workspace issuing a
 * `/source-chunks` read that a fail-closed backend can only refuse.
 *
 * The action offered is exactly the one the readiness projection proved safe:
 * a genuinely recoverable source run gets 重试原文解析, a parsed source with an
 * empty index gets the existing 重新建立索引, and neither is offered on a
 * source run the exact-recovery helper could not prove — that document only
 * gets an exit.
 */
function DocumentSourceNotReadyPanel({
  reason,
  retryable,
  busy,
  onRetrySourceRun,
  onRebuildIndex,
  sourceFileId,
  onOpenFilePreview,
  backTarget,
}: {
  reason: "ready" | "source_run_not_ready" | "document_source_index_unavailable";
  retryable: boolean;
  busy: string;
  onRetrySourceRun: () => void;
  onRebuildIndex: () => void;
  sourceFileId: string | null;
  onOpenFilePreview: (page: number) => void;
  backTarget: string;
}) {
  const indexUnavailable = reason === "document_source_index_unavailable";
  return (
    <div className="px-5 py-16" data-testid="document-source-not-ready-panel">
      <div className="mx-auto flex max-w-md flex-col items-center gap-3 rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
        <p>
          {indexUnavailable
            ? "这份文档已经解析成功，但原文切片索引暂时不可用。"
            : "这份文档还没有可用的原文处理结果。"}
        </p>
        <div className="flex flex-wrap justify-center gap-2">
          {indexUnavailable ? (
            <Button variant="outline" disabled={busy === "source-index"} data-testid="document-source-not-ready-rebuild-index" onClick={onRebuildIndex}>
              重新建立索引
            </Button>
          ) : retryable ? (
            <Button variant="outline" disabled={busy === "source-run"} data-testid="document-source-not-ready-retry-run" onClick={onRetrySourceRun}>
              重试原文解析
            </Button>
          ) : (
            <>
              <Button asChild variant="outline" data-testid="document-source-not-ready-view-tasks">
                <Link href="/document-distillation">查看任务</Link>
              </Button>
              <Button asChild variant="ghost" data-testid="document-source-not-ready-back">
                <Link href={backTarget}>返回资料库</Link>
              </Button>
            </>
          )}
          {sourceFileId ? (
            <Button variant="ghost" data-testid="document-source-not-ready-preview" onClick={() => onOpenFilePreview(1)}>
              查看原文文件
            </Button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
