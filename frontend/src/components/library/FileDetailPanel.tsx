"use client";
import { localTime } from "@/lib/local-time";

import { useCallback, useEffect, useRef, useState } from "react";
import { DocumentIdentitySection } from "@/components/library/DocumentIdentitySection";
import { Download, Eye, Loader2 } from "lucide-react";
import { statusBadgeVariant } from "@/lib/badge-styles";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import { KbPreviewDrawer } from "@/components/kb/KbPreviewDrawer";
import { DocumentParsedContentDrawer } from "@/components/library/DocumentParsedContentDrawer";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";
import {
  getFileAvailabilityLabel,
  getStorageBackendLabel,
  getStorageStatusMeta,
} from "@/components/library/storage-status";
import {
  DOCUMENT_SOURCE_RUN_POLL_DEADLINE_MS,
  DOCUMENT_SOURCE_RUN_POLL_INTERVAL_MS,
  DOCUMENT_SOURCE_RUN_POLL_MAX_CONSECUTIVE_ERRORS,
  getDocumentKnowledgeFileAction,
  resolveDocumentKnowledgeNavigation,
  resolveDocumentSourceRunPendingOutcome,
  type DocumentKnowledgeFileAction,
  type DocumentSourceRunPending,
} from "@/lib/document-distillation-workbench";
import {
  activationBlockedReasonLabel,
  availabilityBadge,
  ingestStageBadge,
  canRebuildWithMinerU,
  canReprocessDocument,
  PARTIAL_QA_EXPLANATION,
  PARTIAL_QA_LABEL,
  hasNewerFailedAttempt,
  isActivationBlockedDeferred,
  actionableWarningMessages,
  warningMessages,
} from "@/lib/document-availability";
import {
  resolveLibraryDocumentKnowledgeCell,
  resolveLibraryQaStatus,
} from "@/lib/library-document-knowledge-column";
import { documentTypeLabel } from "@/lib/document-types";
import { systemSourceLabel } from "@/lib/library-file-navigation";
import type {
  FileReferences,
  LibraryDocumentProjection,
  LibraryFile,
  LibraryFolder,
  LibraryMineruReadiness,
} from "@/lib/api";
import {
  ApiRequestError,
  deleteLibraryFile,
  checkLibraryFileDelete,
  libraryFileDeleteFailure,
  type FileDeleteCheck,
  downloadLibraryFile,
  getFileReferences,
  getLibraryMineruReadiness,
  getUserId,
  listLibraryFolders,
  patchLibraryFile,
  reprocessLibraryFile,
  retryDocumentSourceRun,
} from "@/lib/api";

type FileDetailPanelProps = {
  file: LibraryFile;
  /** Which 资料库 category the file was opened from; 文档知识 is only offered from 我的文件. */
  category?: string;
  onClose: () => void;
  onFileChanged: () => void;
  /** Owner of the 文档知识 flow: create form, open, file-scoped recover, or inspect. */
  onOpenDocumentKnowledge?: (
    action: DocumentKnowledgeFileAction,
    refs: FileReferences | null,
  ) => void;
  /**
   * A file-scoped 原文 recovery the page submitted *for this file*. The page owns
   * that request because it also owns the navigation it ends in; the panel only
   * has to stop offering the action again while it is in flight.
   */
  documentKnowledgeRecoveryBusy?: boolean;
  /** That recovery's failure, kept on the file it was submitted for. */
  documentKnowledgeRecoveryError?: string | null;
  /** Open canonical original-document Q&A for this library file. */
  onAskDocument?: (fileId: string) => void;
  /** 按目标整理: the single-document workbench with a one-shot new-target intent. */
  onOrganizeByTarget?: (documentId: string) => void;
  askDocumentBusy?: boolean;
  documentKnowledgeProjection?: LibraryDocumentProjection | null;
  documentKnowledgeProjectionLoading?: boolean;
  documentKnowledgeProjectionFailed?: boolean;
};

/** Source formats the document pipeline can parse. */
const SOURCE_EXTENSIONS = [".pdf", ".docx", ".md", ".txt"];

const SOURCE_QA_LABEL: Record<string, string> = {
  none: "只存档，不参与问答",
  processing: "正在处理",
  available: "可以问答",
  available_with_limits: PARTIAL_QA_LABEL,
  failed: "处理失败",
};

const SOURCE_QA_VARIANT: Record<string, "secondary" | "info" | "success" | "warning"> = {
  none: "secondary",
  processing: "info",
  available: "success",
  available_with_limits: "warning",
  failed: "warning",
};

function organizationBadgeLabel(projection: LibraryDocumentProjection | null | undefined): string | null {
  const organization = projection?.organization;
  if (!organization) return null;
  const summary = organization.target_summary;
  switch (organization.headline_state) {
    case "needs_attention":
      return `需要处理 ${Number(summary.failed_count || 0) + Number(summary.stale_count || 0) || 1}`;
    case "running":
    case "prepared":
      return `整理中 ${Number(summary.running_count || 0) + Number(summary.prepared_count || 0) || 1}`;
    case "review_pending":
      return `待审核 ${Number(summary.review_pending_count || 0) || 1}`;
    case "saved":
      return `已保存待合并 ${Number(summary.saved_count || 0) || 1}`;
    case "published_with_updates":
      return `已发布，有更新待合并 ${Number(summary.updated_since_current_count || 0) || 1}`;
    case "published":
      return "已发布";
    default:
      return "未开始";
  }
}

const PARSE_STRATEGY_LABELS: Record<string, string> = {
  fast: "快速文本解析",
  vlm_ocr: "选择性 OCR",
  force_vlm_ocr: "强制全页 OCR",
  mineru_table_first: "MinerU 精确解析（表格优先）",
};

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function getLibraryFileUnavailableMessage(error: unknown, fallback: string): string {
  if (
    error instanceof ApiRequestError &&
    error.status === 404 &&
    (error.detail === "FILE_MISSING" || error.message === "FILE_MISSING")
  ) {
    return "该文件的原始内容已不在本地磁盘，当前无法查看或下载。";
  }
  return error instanceof Error ? error.message : fallback;
}

export default function FileDetailPanel({
  file,
  category,
  onClose,
  onFileChanged,
  onOpenDocumentKnowledge,
  documentKnowledgeRecoveryBusy = false,
  documentKnowledgeRecoveryError = null,
  onAskDocument,
  onOrganizeByTarget,
  askDocumentBusy = false,
  documentKnowledgeProjection = null,
  documentKnowledgeProjectionLoading = false,
  documentKnowledgeProjectionFailed = false,
}: FileDetailPanelProps) {
  const { user } = useAuth();
  const [refs, setRefs] = useState<FileReferences | null>(null);
  const [loadingRefs, setLoadingRefs] = useState(false);
  const [refsError, setRefsError] = useState("");
  const [folders, setFolders] = useState<LibraryFolder[]>([]);
  const [actionLoading, setActionLoading] = useState<string | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteCheck, setDeleteCheck] = useState<FileDeleteCheck | null>(null);
  const [deleteError, setDeleteError] = useState("");
  const deleteRequest = useRef(0);
  useEffect(() => {
    ++deleteRequest.current;
    setDeleteOpen(false); setDeleteCheck(null); setDeleteError("");
    return () => { ++deleteRequest.current; };
  }, [file.file_id]);
  const [renaming, setRenaming] = useState(false);
  const [newName, setNewName] = useState("");
  const [moving, setMoving] = useState(false);
  const [targetFolder, setTargetFolder] = useState<string | null>(null);
  const [identityPage, setIdentityPage] = useState(1);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [indexDiagnosticsOpen, setIndexDiagnosticsOpen] = useState(false);
  const [parsedContentOpen, setParsedContentOpen] = useState(false);
  const [mineruReadiness, setMineruReadiness] = useState<LibraryMineruReadiness | null>(null);
  // A submitted 原文 recovery, tracked for this page session only. The read-only
  // references projection cannot see Redis, so it keeps reporting a genuinely
  // queued run as `recoverable_run/needs_verification`; only this local record
  // knows that *we* just submitted it and are waiting for it to converge.
  const [sourceRunPending, setSourceRunPending] = useState<DocumentSourceRunPending | null>(null);
  const [sourceRunNotice, setSourceRunNotice] = useState<string | null>(null);

  const refsRequest = useRef(0);
  const loadRefs = useCallback(async () => {
    const request = ++refsRequest.current;
    setLoadingRefs(true);
    setRefsError("");
    try {
      const r = await getFileReferences(file.file_id);
      if (request === refsRequest.current) setRefs(r);
    } catch {
      if (request !== refsRequest.current) return;
      setRefs(null);
      setRefsError("加载整理状态失败，可能是权限已变化或网络异常，请重试。");
    } finally {
      if (request === refsRequest.current) setLoadingRefs(false);
    }
  }, [file.file_id]);

  useEffect(() => {
    setRefs(null);
    void loadRefs();
    void loadFolders();
    return () => { refsRequest.current += 1; };
  }, [loadRefs]);

  useEffect(() => {
    setPreviewOpen(false);
    setIndexDiagnosticsOpen(false);
    setParsedContentOpen(false);
    // Switching files ends the previous file's pending window: it belongs to
    // that file's detail view, not to the panel.
    setSourceRunPending(null);
    setSourceRunNotice(null);
  }, [file.file_id]);

  // Low-frequency refresh of *this file's* references while a recovery we
  // submitted is converging. One request at a time, no global polling, and every
  // timer/request is dropped on unmount, close or file switch.
  useEffect(() => {
    if (!sourceRunPending) return;
    const pending = sourceRunPending;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let consecutiveErrors = 0;

    const schedule = () => {
      timer = setTimeout(() => {
        void tick();
      }, DOCUMENT_SOURCE_RUN_POLL_INTERVAL_MS);
    };

    const stop = (notice: string | null) => {
      setSourceRunPending(null);
      setSourceRunNotice(notice);
    };

    const tick = async () => {
      if (cancelled) return;
      if (Date.now() - pending.startedAt >= DOCUMENT_SOURCE_RUN_POLL_DEADLINE_MS) {
        stop("等待原文处理超过 30 分钟仍未完成，已停止自动刷新，可稍后再次恢复。");
        return;
      }
      let next: FileReferences;
      try {
        next = await getFileReferences(pending.fileId);
      } catch {
        if (cancelled) return;
        consecutiveErrors += 1;
        if (consecutiveErrors >= DOCUMENT_SOURCE_RUN_POLL_MAX_CONSECUTIVE_ERRORS) {
          // A single blip must not abandon a live recovery; a sustained one must
          // not keep claiming the page is up to date.
          stop("状态刷新失败，已暂停自动刷新，请手动刷新后再查看处理结果。");
          return;
        }
        schedule();
        return;
      }
      if (cancelled) return;
      consecutiveErrors = 0;
      setRefs(next);
      const outcome = resolveDocumentSourceRunPendingOutcome(pending, next);
      if (!outcome.stop) {
        schedule();
        return;
      }
      stop(outcome.notice ?? null);
    };

    schedule();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [sourceRunPending]);

  useEffect(() => {
    if (user?.role !== "admin") {
      setMineruReadiness(null);
      return;
    }
    let cancelled = false;
    void getLibraryMineruReadiness()
      .then((readiness) => {
        if (!cancelled) setMineruReadiness(readiness);
      })
      .catch(() => {
        if (!cancelled) setMineruReadiness(null);
      });
    return () => { cancelled = true; };
  }, [file.file_id, user?.role]);

  async function loadFolders() {
    try {
      const res = await listLibraryFolders();
      setFolders(res.folders);
    } catch {
      // ignore
    }
  }

  async function handleRename() {
    const name = newName.trim();
    if (!name) return;
    setActionLoading("rename");
    try {
      await patchLibraryFile(file.file_id, { display_name: name });
      toast.success("已重命名");
      setRenaming(false);
      onFileChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "重命名失败");
    } finally {
      setActionLoading(null);
    }
  }

  async function handleMove() {
    setActionLoading("move");
    try {
      await patchLibraryFile(file.file_id, { folder_id: targetFolder });
      toast.success("已移动");
      setMoving(false);
      onFileChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "移动失败");
    } finally {
      setActionLoading(null);
    }
  }

  async function handleLifecycle(action: "archive" | "restore") {
    setActionLoading(action);
    try {
      await patchLibraryFile(file.file_id, { lifecycle_action: action });
      toast.success(action === "archive" ? "已归档" : "已恢复");
      onFileChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "操作失败");
    } finally {
      setActionLoading(null);
    }
  }

  async function prepareDelete() {
    const request = ++deleteRequest.current;
    setDeleteCheck(null); setDeleteError("");
    try {
      const check = await checkLibraryFileDelete(file.file_id);
      if (request === deleteRequest.current) setDeleteCheck(check);
    } catch (error) {
      if (request === deleteRequest.current) setDeleteError(libraryFileDeleteFailure(error));
    }
  }

  async function handleDelete() {
    if (!deleteCheck?.can_delete || actionLoading === "delete") return;
    setActionLoading("delete");
    try {
      await deleteLibraryFile(file.file_id);
      toast.success("已删除");
      onFileChanged();
      onClose();
    } catch (e) {
      setDeleteError(libraryFileDeleteFailure(e));
      setDeleteCheck(null);
    } finally {
      setActionLoading(null);
    }
  }

  async function handleReprocess() {
    setActionLoading("reprocess");
    try {
      await reprocessLibraryFile(file.file_id);
      toast.success("已触发重新处理");
      onFileChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "重新处理失败");
    } finally {
      setActionLoading(null);
    }
  }

  async function handleMineruRebuild() {
    setActionLoading("mineru-rebuild");
    try {
      await reprocessLibraryFile(file.file_id, { targetParseStrategy: "mineru_table_first" });
      toast.success("已创建 MinerU 精确重建任务");
      onFileChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "MinerU 精确重建失败");
    } finally {
      setActionLoading(null);
    }
  }

  async function handleRetryDocumentSourceRun(documentId: string) {
    setActionLoading("document-source-run-retry");
    setSourceRunNotice(null);
    try {
      const result = await retryDocumentSourceRun(documentId);
      toast.success(
        result.already_active
          ? "这份文档的原文处理已经在进行中。"
          : "已重新提交原文解析。",
      );
      // `already_active` and a brand new attempt enter the same waiting window:
      // in both cases something is running and the page has to watch it settle.
      setSourceRunPending({
        fileId: file.file_id,
        documentId,
        runId: result.run_id ?? null,
        jobId: result.job_id ?? null,
        startedAt: Date.now(),
      });
    } catch (e) {
      const status = e instanceof ApiRequestError ? e.status : 0;
      const detail = e instanceof Error && e.message ? e.message : "";
      const message =
        status === 409
          ? detail || "当前状态不能直接重试，请刷新后查看这份文档的处理记录。"
          : status === 503
            ? detail || "暂时无法提交原文解析，请稍后再试。"
            : detail || "恢复文档知识处理失败。";
      toast.error(message);
      // The file detail stays open with a stable error: nothing was enqueued, so
      // there is nothing to wait for.
      setSourceRunNotice(message);
    } finally {
      setActionLoading(null);
    }
  }

  function handleDocumentKnowledgeAction(action: DocumentKnowledgeFileAction) {
    const navigation = resolveDocumentKnowledgeNavigation(action, {
      status: refs?.document_knowledge_relationship_status ?? null,
      documentId: refs?.document_knowledge_document_id ?? null,
      runId: refs?.document_knowledge_run_id ?? null,
      runState: refs?.document_knowledge_run_state ?? null,
    });
    if (navigation.kind === "retry_run") {
      void handleRetryDocumentSourceRun(navigation.documentId);
      return;
    }
    // open / inspect / create / file-scoped recover stay with the page, which
    // owns routing, the 资料库 creation form and the recovery request.
    onOpenDocumentKnowledge?.(action, refs);
  }

  async function handleDownload() {
    setActionLoading("download");
    try {
      await downloadLibraryFile(file.file_id, file.original_name);
    } catch (e) {
      toast.error(getLibraryFileUnavailableMessage(e, "下载失败"));
    } finally {
      setActionLoading(null);
    }
  }

  const folderName = file.folder_id
    ? folders.find((f) => f.folder_id === file.folder_id)?.folder_name || file.folder_id.slice(0, 8)
    : "根目录";

  const moveOptions = [
    { label: "根目录", value: "__root__" },
    ...folders
      .filter((f) => f.visibility_scope === file.visibility_scope)
      .filter((f) => f.visibility_scope !== "user" || f.owner_user_id === getUserId())
      .map((f) => {
        const parts: string[] = [f.folder_name];
        let pid = f.parent_folder_id;
        while (pid) {
          const parent = folders.find((p) => p.folder_id === pid);
          if (parent) { parts.unshift(parent.folder_name); pid = parent.parent_folder_id; }
          else break;
        }
        return { label: parts.join(" / "), value: f.folder_id };
      }),
  ];
  const canManage = user?.role === "admin" || user?.role === "member";
  const canWriteFile = file.visibility_scope === "system"
    ? user?.role === "admin"
    : canManage && file.owner_user_id === getUserId();
  const isSystemKbFile = file.source_channel === "system_kb_upload";
  const supportsArchive = !isSystemKbFile && file.source_channel !== "chat_upload" && file.source_channel !== "chat_artifact";
  const isDocumentKnowledgeSourceFile = file.source_channel === "document_distillation";
  const availability = availabilityBadge(file);
  const ingest = ingestStageBadge(file);
  const ingestWarnings = warningMessages(file);
  const showsNewerFailedAttempt =
    hasNewerFailedAttempt(file) && availability.state !== "processing";
  // Rebuilding is meaningless for a 文档知识 source file that has not been
  // converged yet (its index of record is still the workbench), and it is
  // deliberately unavailable while deferred: creating a request is exactly what
  // the paused mode exists to prevent.
  const supportsReprocess =
    file.source_channel !== "chat_artifact"
    && (!isDocumentKnowledgeSourceFile || !!file.active_parse_run_id)
    && canReprocessDocument(file);
  const isLibraryPdf = file.original_name.toLowerCase().endsWith(".pdf")
    && ["library_upload", "system_kb_upload", "kb_upload", "kb_submission"].includes(file.source_channel || "");
  const supportsMineruRebuild =
    user?.role === "admin"
    && canWriteFile
    && canRebuildWithMinerU(file, {
      isLibraryPdf,
      readinessSatisfied: mineruReadiness?.ready === true,
    });
  const sourceFileKnownUnavailable = file.stored_file_exists === false || !!file.stored_file_error;
  const sourceFileAvailable = !sourceFileKnownUnavailable;
  const parsedContentAvailable = !!file.doc_id || !!file.active_parse_run_id;
  const hasLibraryIndex = !!file.doc_id;
  // A 文档知识 source file is processed by the document pipeline, whose index of
  // record is 文档知识 — it never gets a kb_documents row. Showing the generic
  // 资料库 index facts for it only tells the user what is *not* there, which
  // reads as "this document was never parsed or chunked" even though its 原文 is
  // parsed, sliced and answerable.
  const showLibraryIndexFacts = !isDocumentKnowledgeSourceFile;
  const showIndexDiagnostics = user?.role === "admin" && showLibraryIndexFacts && hasLibraryIndex;
  const storageMeta = getStorageStatusMeta(file);
  // The same single sentence the file table's 状态 column shows, so the row and
  // the detail can never disagree about whether a file is usable.
  const fileAvailability = getFileAvailabilityLabel(file);

  // 文档知识 is admin-only and only meaningful for one's own active source files.
  const documentKnowledgeSupported = SOURCE_EXTENSIONS.some((ext) =>
    file.original_name.toLowerCase().endsWith(ext),
  );
  const showDocumentKnowledge =
    user?.role === "admin"
    && category === "my_files"
    && file.visibility_scope === "user"
    && file.owner_user_id === getUserId()
    && file.lifecycle_status === "active"
    && documentKnowledgeSupported;
  const sourceQaState = file.document_source_qa_summary?.state ?? "none";
  const sourceQaReady = ["available", "available_with_limits"].includes(sourceQaState);
  const showSourceQa =
    user?.role === "admin"
    && file.lifecycle_status === "active"
    && documentKnowledgeSupported;
  const knowledgeStatus = refs?.document_knowledge_relationship_status ?? null;
  const knowledgeAction = knowledgeStatus
    ? getDocumentKnowledgeFileAction({
        status: knowledgeStatus,
        runState: refs?.document_knowledge_run_state ?? null,
        sourceFileAvailable,
        // Parsing is automatic now, so an unlinked file's action reflects the
        // canonical document's state instead of offering a manual build.
        availability: availability.state,
        // Server-resolved answerability of the *document knowledge*, so a bound
        // file whose document cannot answer does not offer 问答/打开.
        knowledgeAvailability: file.document_knowledge_summary?.availability ?? null,
      })
    : null;
  // `ready` is the one state whose action label ("打开文档知识") says nothing about
  // the 原文 having been parsed and sliced. Without this line the panel is silent
  // on the only processing that actually happened for this file.
  const knowledgeHint =
    knowledgeAction?.hint
    ?? (knowledgeStatus === "ready" ? "原文已处理，可用于问答和按目标整理。" : undefined);
  const knowledgeDocumentId =
    refs?.document_knowledge_document_id ?? file.document_knowledge_summary?.document_id ?? null;
  // Server-resolved answerability of the *document knowledge*. This is the one
  // positive gate for 问答 / 查看文档知识 / 按目标整理: all three fail on click for a
  // document that cannot answer, so they are offered only on `available` — never
  // merely on the absence of a failure.
  const projectedSourceQa = documentKnowledgeProjection?.projection_state === "ready"
    ? documentKnowledgeProjection.source_qa
    : null;
  const knowledgeAvailability = projectedSourceQa?.state === "processing"
    ? "building"
    : projectedSourceQa?.state ?? file.document_knowledge_summary?.availability ?? "none";
  const knowledgeReady = ["available", "available_with_limits"].includes(knowledgeAvailability)
    && !!knowledgeDocumentId;
  const organizationLabel = organizationBadgeLabel(documentKnowledgeProjection);
  // The same「能否问答」answer the list row shows.
  const qaStatus = resolveLibraryQaStatus(
    file,
    resolveLibraryDocumentKnowledgeCell({
      availability: file.document_knowledge_summary?.availability,
      sourceQaState: file.document_source_qa_summary?.state,
      projection: documentKnowledgeProjection ?? null,
      projectionEnabled: false,
      projectionLoading: false,
      projectionFailed: false,
    }),
  );
  const sourceProblem = fileAvailability.label === "可用"
    ? null
    : fileAvailability.label === "源文件缺失"
      ? "原文件丢失"
      : fileAvailability.label === "待确认"
        ? "原文件待确认"
        : fileAvailability.label;
  const sourceQaLabel = SOURCE_QA_LABEL[sourceQaState] ?? "处理失败";
  const visibilityTag = file.visibility_scope === "system"
    ? "所有人可见"
    : file.visibility_scope === "user"
      ? "仅自己可见"
      : null;
  // Disabled while the POST is in flight *and* while a submitted recovery is
  // still converging: repeated `recoverable_run/needs_verification` reads are the
  // normal waiting state, not an invitation to submit again.
  const documentKnowledgeActionBusy =
    actionLoading === "document-source-run-retry"
    || sourceRunPending !== null
    || documentKnowledgeRecoveryBusy;
  const hasDocumentKnowledge = (refs?.document_knowledge_count ?? 0) > 0;
  const nonCascadeNotice = hasDocumentKnowledge
    ? "这里只影响资料库中的文件记录，不会删除或停用已经建立的文档知识、原文问答和历史问答。"
    : "";

  return (
    <div className="file-detail-panel">
      <div className="file-detail-header">
        <h3 className="file-detail-title" title={file.original_name}>
          {file.original_name}
        </h3>
        <Button variant="ghost" className="file-detail-close h-6 w-6 p-0" onClick={onClose} title="关闭" aria-label="关闭详情">
          ×
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-1.5" data-testid="file-detail-tags">
        {file.doc_type ? (
          <Badge variant="secondary" className="text-badge px-1.5 py-0 h-5">{documentTypeLabel(file.doc_type)}</Badge>
        ) : null}
        <Badge variant="secondary" className="text-badge px-1.5 py-0 h-5 tabular-nums">{formatBytes(file.file_size_bytes)}</Badge>
        {visibilityTag ? (
          <Badge variant={file.visibility_scope === "system" ? "info" : "secondary"} className="text-badge px-1.5 py-0 h-5">
            {visibilityTag}
          </Badge>
        ) : null}
        {file.visibility_scope === "system" ? (
          <Badge variant="outline" className="text-badge px-1.5 py-0 h-5" data-testid="file-detail-source-tag">
            {systemSourceLabel(file.source_channel)}
          </Badge>
        ) : null}
      </div>

      {/* ── 1. 可用性摘要 ─────────────────────────────────────────────
          What this file is good for right now, and — when 文档知识 is not yet
          answerable — the one action that moves it forward. The 原文 recovery
          feedback lives here too: a submitted recovery is a waiting state on
          *this* file, not a toast that disappears. */}
      <div className="file-detail-summary" data-testid="file-detail-availability-summary">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge variant={qaStatus.tone} className="text-badge px-1.5 py-0 h-5" data-testid="file-availability-badge">
            {qaStatus.label}
          </Badge>
          {qaStatus.progressPercent !== null ? (
            <span className="text-xs tabular-nums text-muted-foreground">{qaStatus.progressPercent}%</span>
          ) : null}
          {ingest.state === "processing" && file.doc_id && !file.is_authoring_attachment ? (
            <span className="text-xs text-muted-foreground tabular-nums" data-testid="file-detail-parse-progress" aria-live="polite">
              {ingest.label}
            </span>
          ) : null}
          {showSourceQa && sourceQaLabel !== qaStatus.label ? (
            <Badge
              variant={SOURCE_QA_VARIANT[sourceQaState] ?? "secondary"}
              className="text-badge px-1.5 py-0 h-5"
              data-testid="file-detail-source-qa-badge"
            >
              原文问答：{sourceQaLabel}
            </Badge>
          ) : null}
          {showDocumentKnowledge ? (
            <Badge
              variant={organizationLabel === "未开始" ? "secondary" : "info"}
              className="text-badge px-1.5 py-0 h-5"
              data-testid="file-detail-organization-badge"
            >
              整理结果：{organizationLabel
                ?? (documentKnowledgeProjectionLoading
                  ? "确认中"
                  : documentKnowledgeProjectionFailed
                    ? "暂不可用"
                    : "暂不可用")}
            </Badge>
          ) : null}
        </div>
        {sourceProblem ? (
          <p
            className={sourceProblem.startsWith("原文件") ? "text-xs text-danger-fg" : "text-xs text-muted-foreground"}
            data-testid="file-detail-source-problem"
          >
            {sourceProblem}
          </p>
        ) : null}
        <p className="text-xs leading-5 text-muted-foreground" data-testid="file-detail-qa-explanation">
          {qaStatus.limited || (sourceQaReady && sourceQaState === "available_with_limits")
            ? (actionableWarningMessages(file).length
              ? `正文都能问到。需要注意：${actionableWarningMessages(file).join("；")}。回答引用到这些内容时请对照原文。`
              : PARTIAL_QA_EXPLANATION)
            : sourceQaReady
              ? "文档已完成解析和索引，可直接对原文提问。"
              : fileAvailability.detail}
        </p>
        {showSourceQa && sourceQaReady ? (
          <Button
            className="w-full"
            size="sm"
            disabled={askDocumentBusy}
            data-testid="library-document-ask-primary"
            onClick={() => onAskDocument?.(file.file_id)}
          >
            {askDocumentBusy ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}
            问原文
          </Button>
        ) : null}
      </div>

      {/* ── 2. 查看 ─────────────────────────────────────────────────── */}
      <div className="file-detail-section">
        <div className="file-detail-section-title">查看</div>
        <div className="flex flex-col gap-2">
          <Button
            variant="outline"
            size="sm"
            className="w-full"
            disabled={!sourceFileAvailable}
            onClick={() => setPreviewOpen(true)}
          >
            <Eye className="mr-2 h-4 w-4" />
            预览
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="w-full"
            disabled={!sourceFileAvailable || actionLoading === "download"}
            onClick={() => void handleDownload()}
          >
            {actionLoading === "download" ? (
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            ) : (
              <Download className="mr-2 h-4 w-4" />
            )}
            下载原文件
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="w-full"
            data-testid="document-parsed-content-action"
            disabled={!parsedContentAvailable}
            onClick={() => setParsedContentOpen(true)}
          >
            <Eye className="mr-2 h-4 w-4" />
            查看解析内容
          </Button>
          <div className="text-xs leading-5 text-muted-foreground">
            统一展示当前活动解析版本的正文、表格矩阵和图形结构状态。
          </div>
          {showIndexDiagnostics ? (
            <Button
              variant="ghost"
              size="sm"
              className="w-full justify-start text-muted-foreground"
              onClick={() => setIndexDiagnosticsOpen(true)}
              data-testid="document-index-diagnostics-action"
            >
              <Eye className="mr-2 h-4 w-4" />
              索引诊断（管理员）
            </Button>
          ) : null}
          {sourceFileKnownUnavailable ? (
            <div className="text-xs leading-5 text-muted-foreground">
              {file.stored_file_error === "FILE_PROBE_FAILED"
                ? "当前环境暂时无法确认原始文件状态，可能是权限、挂载或文件系统异常；请先处理存储环境问题后再预览或下载。"
                : file.stored_file_error
                  ? "这条记录仍依赖旧路径引用或缺少 storage_key，strict 模式下暂时不能直接预览或下载原文件。"
                  : "这条记录的原始文件已不在本地磁盘，当前只能保留元信息，无法预览或下载。"}
            </div>
          ) : null}
          {!parsedContentAvailable ? (
            <div className="text-xs leading-5 text-muted-foreground">
              当前文件还没有可读取的活动解析版本。
            </div>
          ) : null}
        </div>
      </div>

      {/* ── 3. 文档知识 ─────────────────────────────────────────────── */}
      {showDocumentKnowledge ? (
        <div className="file-detail-section" data-testid="document-knowledge-section">
          <div className="file-detail-section-title">按目标整理（可选）</div>
          <p className="mb-2 text-xs leading-5 text-muted-foreground">
            用于按专项目标提取规则或方法，不影响上方的原文问答。
          </p>
          {refsError ? (
            <div role="alert" className="text-sm text-danger-fg">{refsError}<Button size="sm" variant="outline" onClick={() => void loadRefs()}>重试</Button></div>
          ) : loadingRefs || !knowledgeAction ? (
            <span className="text-muted-foreground text-caption-light">正在确认整理状态…</span>
          ) : knowledgeReady ? (
            <Button
              variant="outline"
              size="sm"
              className="w-full"
              data-testid="document-knowledge-new-target"
              onClick={() => onOrganizeByTarget?.(knowledgeDocumentId as string)}
            >
              按目标整理
            </Button>
          ) : (
            <Button
              variant="outline"
              size="sm"
              className="w-full"
              disabled={knowledgeAction.disabled || documentKnowledgeActionBusy}
              data-testid="document-knowledge-action"
              data-action-kind={knowledgeAction.kind}
              onClick={() => handleDocumentKnowledgeAction(knowledgeAction)}
            >
              {actionLoading === "document-source-run-retry" || documentKnowledgeRecoveryBusy ? (
                <Loader2 className="mr-2 h-3 w-3 animate-spin" />
              ) : null}
              {knowledgeAction.label}
            </Button>
          )}
          {knowledgeHint ? <div className="mt-2 text-xs leading-5 text-muted-foreground">{knowledgeHint}</div> : null}
          {sourceRunPending ? <div className="mt-2 text-xs leading-5 text-muted-foreground" data-testid="document-source-run-pending">正在等待原文处理完成，页面会自动刷新状态。</div> : null}
          {sourceRunNotice ? <div className="mt-2 text-xs leading-5 text-muted-foreground" data-testid="document-source-run-notice">{sourceRunNotice}</div> : null}
          {documentKnowledgeRecoveryError ? <div className="mt-2 text-xs leading-5 text-danger-fg" data-testid="document-source-recovery-error">{documentKnowledgeRecoveryError}</div> : null}
        </div>
      ) : null}

      {/* ── 4. 文件操作 ─────────────────────────────────────────────── */}
      {canWriteFile ? (
        <div className="file-detail-section">
          <div className="file-detail-section-title">文件操作</div>
          <div className="flex w-full flex-col gap-2">
            {renaming ? (
              <div className="flex">
                <Input
                  className="h-7 text-xs rounded-r-none flex-1"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void handleRename();
                  }}
                  placeholder="新文件名"
                />
                <Button
                  size="sm"
                  className="h-7 rounded-none px-2"
                  disabled={actionLoading === "rename"}
                  onClick={() => void handleRename()}
                >
                  {actionLoading === "rename" ? <Loader2 className="h-3 w-3 animate-spin" /> : "确定"}
                </Button>
                <Button variant="outline" size="sm" className="h-7 rounded-l-none px-2" onClick={() => setRenaming(false)}>
                  取消
                </Button>
              </div>
            ) : (
              <Button
                variant="outline"
                size="sm"
                className="w-full"
                onClick={() => { setRenaming(true); setNewName(file.original_name); }}
              >
                重命名
              </Button>
            )}

            {moving ? (
              <div className="flex">
                <Select
                  value={targetFolder ?? "__root__"}
                  onValueChange={(v) => setTargetFolder(v === "__root__" ? null : v)}
                >
                  <SelectTrigger className="h-7 text-xs rounded-r-none flex-1">
                    <SelectValue placeholder="选择目标文件夹" />
                  </SelectTrigger>
                  <SelectContent>
                    {moveOptions.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Button
                  size="sm"
                  className="h-7 rounded-none px-2"
                  disabled={actionLoading === "move"}
                  onClick={() => void handleMove()}
                >
                  {actionLoading === "move" ? <Loader2 className="h-3 w-3 animate-spin" /> : "移动"}
                </Button>
                <Button variant="outline" size="sm" className="h-7 rounded-l-none px-2" onClick={() => setMoving(false)}>
                  取消
                </Button>
              </div>
            ) : (
              <Button
                variant="outline"
                size="sm"
                className="w-full"
                onClick={() => { setMoving(true); setTargetFolder(file.folder_id); }}
              >
                移动到文件夹
              </Button>
            )}

            {supportsArchive && file.lifecycle_status === "active" && (
              <AlertDialog>
                <AlertDialogTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    className="w-full"
                    disabled={actionLoading === "archive"}
                  >
                    {actionLoading === "archive" && <Loader2 className="mr-2 h-3 w-3 animate-spin" />}
                    归档
                  </Button>
                </AlertDialogTrigger>
                <AlertDialogContent>
                  <AlertDialogHeader>
                    <AlertDialogTitle>确定归档此文件？</AlertDialogTitle>
                    <AlertDialogDescription>
                      归档后文件将不会出现在默认列表中。{nonCascadeNotice}
                    </AlertDialogDescription>
                  </AlertDialogHeader>
                  <AlertDialogFooter>
                    <AlertDialogCancel>取消</AlertDialogCancel>
                    <AlertDialogAction onClick={() => void handleLifecycle("archive")}>归档</AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            )}
            {supportsArchive && file.lifecycle_status === "archived" && (
              <Button
                variant="outline"
                size="sm"
                className="w-full"
                disabled={actionLoading === "restore"}
                onClick={() => void handleLifecycle("restore")}
              >
                {actionLoading === "restore" && <Loader2 className="mr-2 h-3 w-3 animate-spin" />}
                恢复
              </Button>
            )}

            {file.lifecycle_status !== "deleted" && (
              <AlertDialog open={deleteOpen} onOpenChange={open => {
                if (actionLoading === "delete") return;
                setDeleteOpen(open);
                if (open) void prepareDelete(); else ++deleteRequest.current;
              }}>
                <AlertDialogTrigger asChild>
                  <Button
                    variant="destructive"
                    size="sm"
                    className="w-full"
                    disabled={actionLoading === "delete"}
                  >
                    {actionLoading === "delete" && <Loader2 className="mr-2 h-3 w-3 animate-spin" />}
                    删除
                  </Button>
                </AlertDialogTrigger>
                <AlertDialogContent>
                  <AlertDialogHeader>
                    <AlertDialogTitle>确定删除此文件？</AlertDialogTitle>
                    <AlertDialogDescription>
                      删除后文件将被标记为已删除。当前引用：技能 {refs?.skill_count ?? 0}、对话 {refs?.chat_count ?? 0}、分析 {refs?.review_count ?? 0}、文档知识 {refs?.document_knowledge_count ?? 0}。{nonCascadeNotice}
                    </AlertDialogDescription>
                  </AlertDialogHeader>
                  <div className="text-sm max-h-48 overflow-y-auto">
                    {!deleteCheck && !deleteError && <p role="status">正在检查引用和删除权限…</p>}
                    {deleteCheck && <>
                      <p>将被拦截 {deleteCheck.code === "FILE_REFERENCED" ? 1 : 0} 个（被能力引用或内容发布受管）</p>
                      {deleteCheck.delete_blockers?.map((item, index) => <p key={index}>{file.original_name}：{item.reason}</p>)}
                    </>}
                    {deleteError && <p role="alert">{file.original_name}：{deleteError}</p>}
                  </div>
                  <AlertDialogFooter>
                    <AlertDialogCancel disabled={actionLoading === "delete"}>取消</AlertDialogCancel>
                    <Button variant="destructive" disabled={!deleteCheck?.can_delete || actionLoading === "delete"}
                      onClick={() => void handleDelete()}
                    >
                      {actionLoading === "delete" ? "正在删除…" : "确认删除"}
                    </Button>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            )}
          </div>
        </div>
      ) : null}

      {/* ── 5. 底部主动作 ───────────────────────────────────────────── */}
      {file.document_structure_summary ? (
        <details className="file-detail-metadata" data-testid="document-structure-summary">
          <summary className="file-detail-metadata-summary">解析检查</summary>
          <div className="file-detail-metadata-body space-y-1.5 text-xs text-muted-foreground">
            <div className="flex items-center justify-between gap-3">
              <span>结构保真</span>
              <Badge variant={file.document_structure_summary.status === "ready" ? "success" : "warning"}>
                {file.document_structure_summary.status === "ready" ? "已完成" : "暂不可用"}
              </Badge>
            </div>
            {file.document_structure_summary.status === "ready" ? <>
              <div>{file.document_structure_summary.block_count} 个内容块 · {file.document_structure_summary.table_count} 张表格 · {file.document_structure_summary.table_cell_count} 个单元格</div>
              <div>来源定位：{file.document_structure_summary.page_semantics === "logical_partition" ? "文档 / 逻辑分区" : "原始页码"}</div>
              {(file.document_structure_summary.limited_table_count ?? 0) > 0 ? <div>{file.document_structure_summary.limited_table_count} 张表格需要限制性问答</div> : null}
              {(file.document_structure_summary.untrusted_table_count ?? 0) > 0 ? <div>{file.document_structure_summary.untrusted_table_count} 张表格未通过完整矩阵校验</div> : null}
              {(file.document_structure_summary.figure_count ?? 0) > 0 && (file.document_structure_summary.structured_figure_count ?? 0) === 0 ? <div>{file.document_structure_summary.figure_count} 个图形尚未具备结构问答资格</div> : null}
              {file.document_structure_summary.warning_count > 0 ? <div>另有 {file.document_structure_summary.warning_count} 条处理提醒</div> : null}
            </> : <div>当前解析产物未通过完整性校验，未展示结构统计。</div>}
          </div>
        </details>
      ) : null}

      {/* ── 6. 更多元数据 ───────────────────────────────────────────── */}
      <details className="file-detail-metadata" data-testid="file-detail-metadata">
        <summary className="file-detail-metadata-summary">更多元数据</summary>
        <div className="file-detail-metadata-body">
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-caption-light">
        <dt className="text-muted-foreground text-badge">文件大小</dt>
        <dd className="text-caption-light">{formatBytes(file.file_size_bytes)}</dd>

        <dt className="text-muted-foreground text-badge">可见范围</dt>
        <dd>
          <Badge variant={file.visibility_scope === "system" ? "info" : "secondary"} className="text-badge px-1.5 py-0 h-5">
            {file.visibility_scope === "system" ? "系统" : "个人"}
          </Badge>
        </dd>

        <dt className="text-muted-foreground text-badge">所有者</dt>
        <dd className="text-caption-light">{file.owner_user_id}</dd>

        <dt className="text-muted-foreground text-badge">文件夹</dt>
        <dd className="text-caption-light">{folderName}</dd>

        <dt className="text-muted-foreground text-badge">文档类型</dt>
        <dd>
          {file.doc_type === "paper" ? (
            <Badge variant="accent" className="text-badge px-1.5 py-0 h-5">医疗文献</Badge>
          ) : file.doc_type ? (
            <Badge variant="secondary" className="text-badge px-1.5 py-0 h-5">{file.doc_type}</Badge>
          ) : (
            <span className="text-caption-light">-</span>
          )}
        </dd>

        <dt className="text-muted-foreground text-badge">生命周期</dt>
        <dd>
          <Badge variant={statusBadgeVariant(file.lifecycle_status)} className="text-badge px-1.5 py-0 h-5">
            {file.lifecycle_status}
          </Badge>
        </dd>

        {showLibraryIndexFacts ? (
          <>
            <dt className="text-muted-foreground text-badge">资料库解析状态</dt>
            <dd>
              {hasLibraryIndex ? (
                <Badge variant={statusBadgeVariant(file.parse_status)} className="text-badge px-1.5 py-0 h-5">
                  {file.parse_status || "-"}
                </Badge>
              ) : (
                <span className="text-caption-light text-muted-foreground">未建立资料库索引</span>
              )}
            </dd>

            <dt className="text-muted-foreground text-badge">资料库索引状态</dt>
            <dd className="space-y-1">
              {hasLibraryIndex ? (
                <>
                  {/* Driven by availability_state, never by index_status: a
                      warned document is still index_status='success' by design,
                      and the raw `ingest_deferred` token is never rendered. */}
                  <Badge
                    variant={statusBadgeVariant(availability.tone)}
                    className="text-badge px-1.5 py-0 h-5"
                    data-testid="availability-badge"
                  >
                    {availability.label}
                  </Badge>
                  {availability.state === "deferred" ? (
                    <div className="text-[11px] leading-5 text-muted-foreground">
                      {isActivationBlockedDeferred(file)
                        ? activationBlockedReasonLabel(file.latest_ingest_failure_code)
                        : "已接收，索引暂缓；恢复后会自动处理。"}
                    </div>
                  ) : null}
                  {ingestWarnings.length > 0 ? (
                    <ul className="text-[11px] leading-5 text-muted-foreground list-disc pl-4">
                      {ingestWarnings.map((message) => (
                        <li key={message}>{message}</li>
                      ))}
                    </ul>
                  ) : null}
                  {showsNewerFailedAttempt ? (
                    <div className="text-[11px] leading-5 text-muted-foreground">
                      新版本处理未完成；当前仍使用上一可用版本。
                    </div>
                  ) : null}
                </>
              ) : (
                <span className="text-caption-light text-muted-foreground">未建立资料库索引</span>
              )}
            </dd>

            <dt className="text-muted-foreground text-badge">资料库解析方式</dt>
            <dd>
              {hasLibraryIndex && file.parse_strategy ? (
                <Badge variant="outline" className="text-badge px-1.5 py-0 h-5">
                  {PARSE_STRATEGY_LABELS[file.parse_strategy] || file.parse_strategy}
                </Badge>
              ) : (
                <span className="text-caption-light text-muted-foreground">-</span>
              )}
            </dd>
          </>
        ) : null}

        <dt className="text-muted-foreground text-badge">存储后端</dt>
        <dd>
          <Badge variant={statusBadgeVariant(file.storage_backend)} className="text-badge px-1.5 py-0 h-5">
            {getStorageBackendLabel(file.storage_backend)}
          </Badge>
        </dd>

        <dt className="text-muted-foreground text-badge">存储状态</dt>
        <dd className="space-y-1">
          <Badge variant={statusBadgeVariant(storageMeta.tone)} className="text-badge px-1.5 py-0 h-5">
            {storageMeta.label}
          </Badge>
          <div className="text-[11px] leading-5 text-muted-foreground">
            {storageMeta.detail}
          </div>
        </dd>

        {showLibraryIndexFacts ? (
          <>
            <dt className="text-muted-foreground text-badge">资料库可检索</dt>
            <dd>
              {!hasLibraryIndex ? (
                // No kb_documents row yet. Saying "否" here reads as "this file
                // cannot be searched at all", when the only fact known is that
                // the generic 资料库 index has not been built.
                <span className="text-caption-light text-muted-foreground">未建立资料库索引</span>
              ) : file.is_searchable ? (
                <Badge variant="success" className="text-badge px-1.5 py-0 h-5">是</Badge>
              ) : (
                <Badge variant="secondary" className="text-badge px-1.5 py-0 h-5">否</Badge>
              )}
            </dd>
          </>
        ) : null}

        <dt className="text-muted-foreground text-badge">图谱状态</dt>
        <dd>
          <Badge variant={statusBadgeVariant(file.graph_status)} className="text-badge px-1.5 py-0 h-5">
            {file.graph_status || "-"}
          </Badge>
        </dd>

        <dt className="text-muted-foreground text-badge">最近扫描</dt>
        <dd className="text-caption-light">{file.storage_last_checked_at || "-"}</dd>

        <dt className="text-muted-foreground text-badge">缺失记录</dt>
        <dd className="text-caption-light">{file.storage_missing_detected_at || "-"}</dd>

        <dt className="text-muted-foreground text-badge">创建时间</dt>
        <dd className="text-caption-light">{localTime(file.created_at)}</dd>
      </dl>

          <div className="file-detail-subsection">
            <div className="file-detail-section-title">引用统计</div>
            {loadingRefs ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : refs ? (
              <div className="flex gap-3 text-caption-light">
                <span>技能: <strong>{refs.skill_count}</strong></span>
                <span>对话: <strong>{refs.chat_count}</strong></span>
                <span>分析: <strong>{refs.review_count}</strong></span>
              </div>
            ) : (
              <span className="text-muted-foreground text-caption-light">加载失败</span>
            )}
          </div>

          {/* Index rebuilds are technical maintenance, not everyday file
              operations. They keep working — they simply moved in here with the
              raw parse/index/storage facts they act on. */}
          {canWriteFile && (supportsReprocess || supportsMineruRebuild) ? (
            <div className="file-detail-subsection">
              <div className="file-detail-section-title">索引维护</div>
              <div className="flex w-full flex-col gap-2">
                {supportsReprocess ? (
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button
                        variant="outline"
                        size="sm"
                        className="w-full"
                        disabled={actionLoading === "reprocess"}
                      >
                        {actionLoading === "reprocess" && <Loader2 className="mr-2 h-3 w-3 animate-spin" />}
                        重建资料库索引
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>确定重建资料库索引？</AlertDialogTitle>
                        <AlertDialogDescription>
                          将重新解析并重建这份文件的资料库通用索引，不影响文档知识的原文处理结果。
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>取消</AlertDialogCancel>
                        <AlertDialogAction onClick={() => void handleReprocess()}>确定</AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                ) : null}
                {supportsMineruRebuild ? (
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button
                        variant="outline"
                        size="sm"
                        className="w-full"
                        disabled={actionLoading === "mineru-rebuild"}
                      >
                        {actionLoading === "mineru-rebuild" && <Loader2 className="mr-2 h-3 w-3 animate-spin" />}
                        使用 MinerU 精确重建
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>使用 MinerU 精确重建资料库索引？</AlertDialogTitle>
                        <AlertDialogDescription>
                          将以 MinerU 精确解析（表格优先）创建新的解析版本。只有结构化内容、页覆盖和投影校验全部通过后，才会切换为当前可检索版本；现有可用版本不会被提前替换。
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>取消</AlertDialogCancel>
                        <AlertDialogAction onClick={() => void handleMineruRebuild()}>确定重建</AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      </details>

      {file.doc_id && <DocumentIdentitySection key={file.file_id} fileId={file.file_id} isAdmin={user?.role === "admin"} onChanged={onFileChanged}
        onPreviewPage={page => { setIdentityPage(page); setPreviewOpen(true); }} />}
      <LibraryFilePreviewDialog
        initialPage={identityPage}
        open={previewOpen}
        onOpenChange={setPreviewOpen}
        file={file}
      />
      <KbPreviewDrawer
        open={indexDiagnosticsOpen}
        onOpenChange={setIndexDiagnosticsOpen}
        docId={file.doc_id}
      />
      <DocumentParsedContentDrawer
        open={parsedContentOpen}
        onOpenChange={setParsedContentOpen}
        file={file}
        onAskDocument={showSourceQa && sourceQaReady ? () => onAskDocument?.(file.file_id) : undefined}
        askDocumentBusy={askDocumentBusy}
      />
    </div>
  );
}
