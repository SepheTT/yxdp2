"use client";

import { ReferenceSourceContext } from "./ReferenceSourceContext";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Check, ChevronRight, Loader2, MoreHorizontal, X } from "lucide-react";
import { toast } from "sonner";

import { localTime } from "@/lib/local-time";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { SheetTitle } from "@/components/ui/sheet";
import { Input } from "@/components/ui/input";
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
} from "@/components/ui/alert-dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useAuth } from "@/lib/auth-context";
import { DocumentIdentityFields } from "@/components/library/DocumentIdentityFields";
import { KbPreviewDrawer } from "@/components/kb/KbPreviewDrawer";
import { ReparseGuardDialog } from "./text-supplement/ReparseGuardDialog";
import { reparseSupplementPreflight, type ReparsePreflight } from "@/lib/api";
import {
  TextSupplementAttention,
  LibraryPreviewSupplements,
} from "./text-supplement/LibrarySupplements";
import { DocumentParsedContentDrawer } from "@/components/library/DocumentParsedContentDrawer";
import { LibraryDocumentQuality, libraryTableUsageNotice } from "./LibraryDocumentQuality";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";
import { DocumentIdentityDrawer } from "@/components/library/DocumentIdentityDrawer";
import { DocumentVersionDrawer } from "@/components/library/DocumentVersionDrawer";
import { FileMaintenanceDrawer } from "@/components/library/FileMaintenanceDrawer";
import {
  identityStatusLabel,
  sourceVersionLabel,
  useDocumentIdentity,
} from "@/components/library/useDocumentIdentity";
import { getFileAvailabilityLabel } from "@/components/library/storage-status";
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
  hasNewerFailedAttempt,
  isActivationBlockedDeferred,
  resolveDocumentProcessingSteps,
  type DocumentProcessingStepStatus,
  actionableWarningMessages,
} from "@/lib/document-availability";
import { getLibraryFileQaAvailability, libraryFileQaLabel, supportsLibraryDocumentSource } from "./file-qa-availability";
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
  referenceSource?: boolean;
  /** Which 资料库 category the file was opened from; 文档知识 is only offered from 我的文件. */
  category?: string;
  onClose: () => void;
  inSheet?: boolean;
  /** The file is gone (deleted): refresh the list; the panel closes itself. */
  onFileChanged: () => void;
  /**
   * The file changed but is still there (renamed, moved, archived, identity or
   * version edited, reprocessed): refresh the list and this file's detail while
   * keeping it selected.
   */
  onFileUpdated: () => void;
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
  onUploadClearCopy?: () => void;
  /** 按目标整理: the single-document workbench with a one-shot new-target intent. */
  onOrganizeByTarget?: (documentId: string) => void;
  askDocumentBusy?: boolean;
  documentKnowledgeProjection?: LibraryDocumentProjection | null;
};


/**
 * 整理成果 in plain words, or null when nothing has been organised yet — the
 * row is only shown when there is a real result to open.
 */
function organizationResultLabel(projection: LibraryDocumentProjection | null | undefined): string | null {
  const organization = projection?.organization;
  if (!organization) return null;
  const summary = organization.target_summary;
  switch (organization.headline_state) {
    case "needs_attention":
      return `需要处理 ${Number(summary.failed_count || 0) + Number(summary.stale_count || 0) || 1} 项`;
    case "running":
    case "prepared":
      return `整理中 ${Number(summary.running_count || 0) + Number(summary.prepared_count || 0) || 1} 项`;
    case "review_pending":
      return `待审核 ${Number(summary.review_pending_count || 0) || 1} 项`;
    case "saved":
      return `已保存待合并 ${Number(summary.saved_count || 0) || 1} 项`;
    case "published_with_updates":
      return "已发布 · 有更新待合并";
    case "published":
      return "已发布";
    default:
      return null;
  }
}

const STATUS_CARD_TONE: Record<string, string> = {
  success: "border-success-border bg-success-bg",
  warning: "border-warning-border bg-warning-bg",
  info: "border-info-border bg-info-bg",
  danger: "border-danger-border bg-danger-bg",
  secondary: "border-faint bg-surface-subtle",
};

const STATUS_LABEL_TONE: Record<string, string> = {
  success: "text-success-fg",
  warning: "text-warning-fg",
  info: "text-info-fg",
  danger: "text-danger-fg",
  secondary: "text-muted-foreground",
};

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function fileFormat(name: string): string | null {
  const dot = name.lastIndexOf(".");
  return dot > 0 && dot < name.length - 1 ? name.slice(dot + 1).toUpperCase() : null;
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

function AdminRow({
  label,
  status,
  onClick,
  testId,
}: {
  label: string;
  status?: string | null;
  onClick: () => void;
  testId: string;
}) {
  return (
    <button
      type="button"
      className="flex w-full items-center justify-between gap-2 rounded-sm px-1 py-1.5 text-left text-sm text-primary hover:bg-surface-subtle"
      onClick={onClick}
      data-testid={testId}
    >
      <span>{label}</span>
      <span className="flex items-center gap-1 text-xs text-muted-foreground">
        {status}
        <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
      </span>
    </button>
  );
}

const PIPELINE_STEP_TONE: Record<DocumentProcessingStepStatus, string> = {
  done: "text-success-fg",
  active: "text-info-fg",
  failed: "text-danger-fg",
  paused: "text-warning-fg",
  pending: "text-muted-foreground",
};

function PipelineStepIcon({ status }: { status: DocumentProcessingStepStatus }) {
  if (status === "done") return <Check className="h-3 w-3" strokeWidth={2.5} aria-hidden="true" />;
  if (status === "active") return <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />;
  if (status === "failed") return <X className="h-3 w-3" strokeWidth={2.5} aria-hidden="true" />;
  return null;
}

export default function FileDetailPanel({
  file,
  referenceSource = false,
  category,
  onClose,
  inSheet = false,
  onFileChanged,
  onFileUpdated,
  onOpenDocumentKnowledge,
  documentKnowledgeRecoveryBusy = false,
  documentKnowledgeRecoveryError = null,
  onAskDocument,
  onUploadClearCopy,
  onOrganizeByTarget,
  askDocumentBusy = false,
  documentKnowledgeProjection = null,
}: FileDetailPanelProps) {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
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
  const [renameOpen, setRenameOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [moveOpen, setMoveOpen] = useState(false);
  const [targetFolder, setTargetFolder] = useState<string | null>(null);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [previewPage, setPreviewPage] = useState<number | null>(null);
  const previewTrigger = useRef<HTMLElement | null>(null);
  const parsedContentTrigger = useRef<HTMLElement | null>(null);

  function openPreview(page: number | undefined, trigger: HTMLElement) {
    previewTrigger.current = trigger;
    setPreviewPage(page && Number.isInteger(page) && page > 0 ? page : 1);
  }
  const [indexDiagnosticsOpen, setIndexDiagnosticsOpen] = useState(false);
  const [reparseGuard, setReparseGuard] = useState<{
    preflight: ReparsePreflight;
    mineru: boolean;
  } | null>(null);
  const [parsedContentOpen, setParsedContentOpen] = useState(false);
  const [identityOpen, setIdentityOpen] = useState(false);
  const [versionOpen, setVersionOpen] = useState(false);
  const [maintenanceOpen, setMaintenanceOpen] = useState(false);
  const [mineruReadiness, setMineruReadiness] = useState<LibraryMineruReadiness | null>(null);
  // A submitted 原文 recovery, tracked for this page session only. The read-only
  // references projection cannot see Redis, so it keeps reporting a genuinely
  // queued run as `recoverable_run/needs_verification`; only this local record
  // knows that *we* just submitted it and are waiting for it to converge.
  const [sourceRunPending, setSourceRunPending] = useState<DocumentSourceRunPending | null>(null);
  const [sourceRunNotice, setSourceRunNotice] = useState<string | null>(null);
  // Identity is read once per file and shared by the summary, the admin rows and
  // both drawers, so they can never show different revisions.
  const identity = useDocumentIdentity(file.file_id, !!file.doc_id, file.original_name, referenceSource);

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
    setPreviewPage(null);
    setIndexDiagnosticsOpen(false);
    setParsedContentOpen(false);
    setIdentityOpen(false);
    setVersionOpen(false);
    setMaintenanceOpen(false);
    setRenameOpen(false);
    setMoveOpen(false);
    setArchiveOpen(false);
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
      setRenameOpen(false);
      onFileUpdated();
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
      setMoveOpen(false);
      onFileUpdated();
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
      onFileUpdated();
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

  function handleDeleteOpenChange(open: boolean) {
    if (actionLoading === "delete") return;
    setDeleteOpen(open);
    if (open) void prepareDelete(); else ++deleteRequest.current;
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

  async function handleReprocess(proof?: ReparsePreflight) {
    if (!proof && file.doc_id) {
      try {
        setReparseGuard({
          preflight: await reparseSupplementPreflight(file.doc_id, "library_reprocess"),
          mineru: false,
        });
      } catch (e) {
        toast.error(e instanceof Error ? e.message : "无法检查正文版本。");
      }
      return;
    }
    setActionLoading("reprocess");
    try {
      await reprocessLibraryFile(file.file_id, { supplementPreflight: proof });
      toast.success("已触发重新处理");
      onFileUpdated();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "重新处理失败");
    } finally {
      setActionLoading(null);
    }
  }

  async function handleMineruRebuild(proof?: ReparsePreflight) {
    if (!proof && file.doc_id) {
      try {
        setReparseGuard({
          preflight: await reparseSupplementPreflight(file.doc_id, "mineru_rebuild"),
          mineru: true,
        });
      } catch (e) {
        toast.error(e instanceof Error ? e.message : "无法检查正文版本。");
      }
      return;
    }
    setActionLoading("mineru-rebuild");
    try {
      await reprocessLibraryFile(file.file_id, {
        targetParseStrategy: "mineru_table_first",
        supplementPreflight: proof,
      });
      toast.success("已创建 MinerU 精确重建任务");
      onFileUpdated();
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
      await downloadLibraryFile(file.file_id, file.original_name, { referenceSource });
    } catch (e) {
      toast.error(getLibraryFileUnavailableMessage(e, "下载失败"));
    } finally {
      setActionLoading(null);
    }
  }

  const folderName = file.folder_id
    ? folders.find((f) => f.folder_id === file.folder_id)?.folder_name ?? "其他目录"
    : "未归类";

  const moveOptions = [
    { label: "未归类（根目录）", value: "__root__" },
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
  const showsNewerFailedAttempt =
    hasNewerFailedAttempt(file) && availability.state !== "processing" && availability.state !== "failed";
  // Rebuilding is meaningless for a 文档知识 source file that has not been
  // converged yet (its index of record is still the workbench), and it is
  // deliberately unavailable while deferred: creating a request is exactly what
  // the paused mode exists to prevent.
  const ocrRejected = !file.is_searchable && (file.document_quality?.issues.some(issue => issue.code === "ocr_quality_rejected")
    || file.ingest_warning_codes?.includes("ocr_quality_rejected"));
  const supportsReprocess =
    !ocrRejected && file.source_channel !== "chat_artifact"
    && (!isDocumentKnowledgeSourceFile || !!file.active_parse_run_id)
    && canReprocessDocument(file);
  const isLibraryPdf = file.original_name.toLowerCase().endsWith(".pdf")
    && ["library_upload", "system_kb_upload", "kb_upload", "kb_submission"].includes(file.source_channel || "");
  const supportsMineruRebuild =
    !ocrRejected && isAdmin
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
  // record is 文档知识 — it never gets a kb_documents row, so there is nothing
  // for the 资料库 index diagnostics to show.
  const showIndexDiagnostics = isAdmin && !isDocumentKnowledgeSourceFile && hasLibraryIndex;
  // The same single sentence the file table's 状态 column shows, so the row and
  // the detail can never disagree about whether a file is usable.
  const fileAvailability = getFileAvailabilityLabel(file);

  const documentKnowledgeSupported = supportsLibraryDocumentSource(file.original_name);
  // 按目标整理 is admin-only and only meaningful for one's own active source files.
  const showDocumentKnowledge =
    isAdmin
    && category === "my_files"
    && file.visibility_scope === "user"
    && file.owner_user_id === getUserId()
    && file.lifecycle_status === "active"
    && documentKnowledgeSupported;
  const qa = getLibraryFileQaAvailability(file);
  const canAskDocument = qa.kind === "available";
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
  const knowledgeDocumentId =
    refs?.document_knowledge_document_id ?? file.document_knowledge_summary?.document_id ?? null;
  // Server-resolved answerability of the *document knowledge*. This is the one
  // positive gate for 按目标整理: it fails on click for a document that cannot
  // answer, so it is offered only on `available` — never merely on the absence
  // of a failure.
  const projectedSourceQa = documentKnowledgeProjection?.projection_state === "ready"
    ? documentKnowledgeProjection.source_qa
    : null;
  const knowledgeAvailability = projectedSourceQa?.state === "processing"
    ? "building"
    : projectedSourceQa?.state ?? file.document_knowledge_summary?.availability ?? "none";
  const knowledgeReady = ["available", "available_with_limits"].includes(knowledgeAvailability)
    && !!knowledgeDocumentId;
  const organizationLabel = showDocumentKnowledge ? organizationResultLabel(documentKnowledgeProjection) : null;
  const qaTone = canAskDocument ? "success" : qa.kind === "failed" ? "danger" : "secondary";
  // 四步进度只在还不能问答时出现（处理中、失败、暂缓），能问答时保持状态卡简洁。
  const processingSteps =
    file.doc_id && !file.is_authoring_attachment && (qa.kind === "processing" || qa.kind === "failed" || qa.kind === "deferred")
      ? resolveDocumentProcessingSteps(file)
      : null;
  const sourceProblem = fileAvailability.label === "源文件缺失"
    ? "原文件丢失"
    : fileAvailability.label === "待确认"
      ? "原文件待确认"
      : null;
  const sourceProblemDetail = !sourceFileKnownUnavailable
    ? null
    : file.stored_file_error === "FILE_PROBE_FAILED"
      ? "暂时无法确认原文件状态，可能是存储环境异常；处理好之前不能预览或下载。"
      : file.stored_file_error
        ? "这条记录的原文件位置需要管理员核对，暂时不能预览或下载。"
        : "原文件已不在服务器上，只保留了文件信息，不能预览或下载。";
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

  const identityView = identity.view;
  const identityNoticeShown = isAdmin && file.document_quality?.state !== "not_applicable"
    && !!file.document_quality?.issues.some(issue => issue.code === "identity");
  const tableUsageNotice = libraryTableUsageNotice(file);
  const missingBody = file.document_quality?.issues.some(issue => issue.code === "missing_body");
  const showReprocessPrimary = qa.kind === "failed" && supportsReprocess && canWriteFile;
  const qaLimits = [...new Set([
    ...actionableWarningMessages(file)
      .map(note => file.ingest_warning_codes?.includes(note) ? "部分内容待核对" : note)
      .filter(note => !tableUsageNotice || !note.includes("表格")),
    ...(missingBody ? ["正文有缺页"] : []),
  ])];
  let qaExplanation: string | null = null;
  switch (qa.kind) {
    case "available":
      qaExplanation = qaLimits.length
        ? `${qaLimits.join("。")}。使用这些内容时请对照原文。`
        : qa.limited && !tableUsageNotice ? "部分内容需要对照原件核对。" : null;
      break;
    case "processing":
      qaExplanation = "资料正在准备，稍后可再查看。";
      break;
    case "failed":
      qaExplanation = ocrRejected ? null : showReprocessPrimary
        ? "上次处理没有成功，可以重新处理。" : "上次处理没有成功，请联系资料管理员。";
      break;
    case "deferred":
      qaExplanation = isActivationBlockedDeferred(file)
        ? activationBlockedReasonLabel(file.latest_ingest_failure_code)
        : "文件已接收，问答准备已暂停，恢复后会自动处理。";
      break;
    case "unavailable":
      qaExplanation = qa.reason;
  }
  if (!canAskDocument && qaLimits.length) {
    qaExplanation = `${qaExplanation ?? ""} ${qaLimits.join("。")}，请对照原件查看。`.trim();
  }

  const attention: Array<{ key: string; node: ReactNode }> = [];
  if (file.document_identity_conflict) {
    attention.push({key:'subject-conflict',node:<span data-testid="file-subject-conflict">{file.document_identity_conflict.message}</span>});
  }
  if (identityView?.source_version_state === "superseded") {
    attention.push({
      key: "superseded",
      node: (
        <span data-testid="file-detail-superseded">
          已被新版替代，默认检索用新版；以前的回答引用仍指向这份原文。
          {identityView.replacement_file_id ? (
            <a className="ml-1 text-primary underline" href={`/library?file_id=${encodeURIComponent(identityView.replacement_file_id)}${referenceSource ? "&reference_source=1" : ""}`}>查看新版</a>
          ) : null}
        </span>
      ),
    });
  }
  if (identityView?.default_retrieval_excluded) {
    attention.push({ key: "excluded", node: <span data-testid="file-detail-retrieval-excluded">不参与默认检索（重复副本或内部资料），需要时可指定这份文件提问。</span> });
  }
  if (showsNewerFailedAttempt && hasLibraryIndex) {
    attention.push({ key: "newer-failed", node: <span>新版本处理未完成，当前仍用上一可用版本。</span> });
  }
  if (file.lifecycle_status === "archived") {
    attention.push({
      key: "archived",
      node: (
        <span className="flex flex-wrap items-center gap-2">
          已归档，不出现在默认列表。
          {canWriteFile && supportsArchive ? (
            <Button
              variant="outline"
              size="sm"
              className="h-6 px-2 text-xs"
              disabled={actionLoading === "restore"}
              onClick={() => void handleLifecycle("restore")}
            >
              {actionLoading === "restore" ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : null}
              恢复
            </Button>
          ) : null}
        </span>
      ),
    });
  }
  if (sourceRunPending) {
    attention.push({ key: "run-pending", node: <span data-testid="document-source-run-pending">正在等待原文处理完成，页面会自动刷新状态。</span> });
  }
  if (sourceRunNotice) {
    attention.push({ key: "run-notice", node: <span data-testid="document-source-run-notice">{sourceRunNotice}</span> });
  }
  if (documentKnowledgeRecoveryError) {
    attention.push({ key: "recovery-error", node: <span className="text-danger-fg" data-testid="document-source-recovery-error">{documentKnowledgeRecoveryError}</span> });
  }
  if (refsError) {
    attention.push({
      key: "refs-error",
      node: (
        <span role="alert" className="flex flex-wrap items-center gap-2 text-danger-fg">
          {refsError}
          <Button size="sm" variant="outline" className="h-6 px-2 text-xs" onClick={() => void loadRefs()}>重试</Button>
        </span>
      ),
    });
  }

  const organizationAction = knowledgeAction && (knowledgeAction.kind === "open" || knowledgeAction.kind === "inspect") && !knowledgeAction.disabled
    ? knowledgeAction
    : null;
  const format = fileFormat(file.original_name);
  const metaParts = [
    file.doc_type ? documentTypeLabel(file.doc_type) : null,
    format,
    formatBytes(file.file_size_bytes),
    visibilityTag,
  ].filter((part): part is string => !!part);
  const canDelete = canWriteFile && file.lifecycle_status !== "deleted";

  return (
    <ReferenceSourceContext.Provider value={referenceSource}>
    <div className="file-detail-panel">
      {/* ── 1. 头部 ─────────────────────────────────────────────────── */}
      <div className={cn("file-detail-header", inSheet && "pr-8")}>
        <div className="min-w-0 flex-1">
          {inSheet
            ? <SheetTitle className="file-detail-title" title={file.original_name}>{file.original_name}</SheetTitle>
            : <h3 className="file-detail-title" title={file.original_name}>{file.original_name}</h3>}
          <p className="mt-1 text-xs text-muted-foreground" data-testid="file-detail-tags">
            {metaParts.join(" · ")}
            {file.visibility_scope === "system" ? (
              <>
                {" "}
                ·{" "}
                <span data-testid="file-detail-source-tag">
                  {systemSourceLabel(file.source_channel)}
                </span>
              </>
            ) : null}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-0.5">
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                className="h-7 w-7 p-0"
                aria-label="更多操作"
                data-testid="file-detail-more"
              >
                <MoreHorizontal className="h-4 w-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-60" aria-label="更多操作菜单">
              <DropdownMenuItem
                disabled={!sourceFileAvailable || actionLoading === "download"}
                onSelect={() => void handleDownload()}
              >
                下载原文件
              </DropdownMenuItem>
              {showDocumentKnowledge && !referenceSource ? (
                refsError ? null : loadingRefs || !knowledgeAction ? (
                  <DropdownMenuItem disabled>正在确认整理状态…</DropdownMenuItem>
                ) : knowledgeReady ? (
                  <DropdownMenuItem
                    data-testid="document-knowledge-new-target"
                    onSelect={() => onOrganizeByTarget?.(knowledgeDocumentId as string)}
                  >
                    按目标整理…
                  </DropdownMenuItem>
                ) : (
                  <DropdownMenuItem
                    disabled={knowledgeAction.disabled || documentKnowledgeActionBusy}
                    data-testid="document-knowledge-action"
                    data-action-kind={knowledgeAction.kind}
                    className="flex-col items-start gap-0.5"
                    onSelect={() => handleDocumentKnowledgeAction(knowledgeAction)}
                  >
                    <span className="flex items-center">
                      {actionLoading === "document-source-run-retry" ||
                      documentKnowledgeRecoveryBusy ? (
                        <Loader2 className="mr-2 h-3 w-3 animate-spin" />
                      ) : null}
                      {knowledgeAction.label}
                    </span>
                    {knowledgeAction.hint ? (
                      <span className="text-[11px] leading-4 text-muted-foreground">
                        {knowledgeAction.hint}
                      </span>
                    ) : null}
                  </DropdownMenuItem>
                )
              ) : null}
              {canWriteFile ? (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    onSelect={() => {
                      setNewName(file.original_name);
                      setRenameOpen(true);
                    }}
                  >
                    重命名…
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    onSelect={() => {
                      setTargetFolder(file.folder_id);
                      setMoveOpen(true);
                    }}
                  >
                    移动到…
                  </DropdownMenuItem>
                  {supportsArchive && file.lifecycle_status === "active" ? (
                    <DropdownMenuItem
                      disabled={actionLoading === "archive"}
                      onSelect={() => setArchiveOpen(true)}
                    >
                      归档
                    </DropdownMenuItem>
                  ) : null}
                  {supportsArchive && file.lifecycle_status === "archived" ? (
                    <DropdownMenuItem
                      disabled={actionLoading === "restore"}
                      onSelect={() => void handleLifecycle("restore")}
                    >
                      恢复
                    </DropdownMenuItem>
                  ) : null}
                </>
              ) : null}
              {canDelete ? (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    className="text-danger-fg focus:text-danger-fg"
                    disabled={actionLoading === "delete"}
                    onSelect={() => handleDeleteOpenChange(true)}
                  >
                    删除…
                  </DropdownMenuItem>
                </>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
          {!inSheet && <Button
            variant="ghost"
            className="file-detail-close h-7 w-7 p-0"
            onClick={onClose}
            aria-label="关闭详情"
          >×</Button>}
        </div>
      </div>

      {/* ── 2. 状态卡：唯一的「能否问答」 ──────────────────────────────── */}
      <div
        className={cn(
          "file-detail-summary rounded-md border px-3 py-2.5",
          STATUS_CARD_TONE[qaTone] ?? STATUS_CARD_TONE.secondary,
        )}
        data-testid="file-detail-availability-summary"
        data-tone={qaTone}
      >
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={cn("text-sm font-medium", STATUS_LABEL_TONE[qaTone])}
            data-testid="file-availability-badge"
          >
            能否问答：{libraryFileQaLabel(qa.kind)}
          </span>
          {qa.kind === "processing" && ingest.state === "processing" ? (
            <span
              className="text-xs text-muted-foreground tabular-nums"
              data-testid="file-detail-parse-progress"
              aria-live="polite"
            >
              {ingest.label}
            </span>
          ) : null}
        </div>
        {processingSteps ? (
          <ol className="file-detail-pipeline" data-testid="file-detail-processing-pipeline" aria-label="文件处理进度">
            {processingSteps.map((step) => (
              <li
                key={step.id}
                className={cn("file-detail-pipeline-step", PIPELINE_STEP_TONE[step.status])}
                data-step={step.id}
                data-status={step.status}
              >
                <span className="file-detail-pipeline-rail" aria-hidden="true">
                  <span className="file-detail-pipeline-dot"><PipelineStepIcon status={step.status} /></span>
                </span>
                <span className="file-detail-pipeline-body">
                  <span className="file-detail-pipeline-label">{step.label}</span>
                  {step.status !== "pending" ? <span className="file-detail-pipeline-status-label">{step.statusLabel}</span> : null}
                </span>
              </li>
            ))}
          </ol>
        ) : null}
        {qaExplanation && <p className="text-xs leading-5 text-muted-foreground" data-testid="file-detail-qa-explanation">{qaExplanation}</p>}
        <div className="flex flex-wrap gap-2 pt-0.5">
          {showReprocessPrimary ? (
            <Button
              className="flex-1"
              size="sm"
              disabled={actionLoading === "reprocess"}
              data-testid="file-detail-reprocess-primary"
              onClick={() => void handleReprocess()}
            >
              {actionLoading === "reprocess" ? (
                <Loader2 className="mr-2 h-3 w-3 animate-spin" />
              ) : null}
              重新处理
            </Button>
          ) : canAskDocument ? (
            <Button
              className="flex-1"
              size="sm"
              disabled={askDocumentBusy}
              data-testid="library-document-ask-primary"
              onClick={() => onAskDocument?.(file.file_id)}
            >
              {askDocumentBusy ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}
              问原文
            </Button>
          ) : null}
          <Button
            variant="outline"
            size="sm"
            className={showReprocessPrimary || canAskDocument ? undefined : "flex-1"}
            disabled={!sourceFileAvailable}
            onClick={event => openPreview(undefined, event.currentTarget)}
          >
            预览
          </Button>
          {parsedContentAvailable && (
            <Button variant="ghost" size="sm" data-testid="document-parsed-content-action" onClick={event => {
              parsedContentTrigger.current = event.currentTarget;
              setParsedContentOpen(true);
            }}>查看识别内容</Button>
          )}
        </div>
        {sourceProblem && <p className="text-xs leading-5 text-danger-fg" data-testid="file-detail-source-problem">
          {sourceProblemDetail || sourceProblem}
        </p>}
      </div>

      {/* ── 3. 需要注意：只在有事时出现 ─────────────────────────────── */}
      <LibraryDocumentQuality key={file.file_id} fileId={file.file_id} summary={file.document_quality}
        useNotice={tableUsageNotice} showMaintenance={isAdmin}
        canWrite={isAdmin || canWriteFile} canOpenIdentity={isAdmin && !!file.doc_id} canReprocess={supportsReprocess && canWriteFile}
        hiddenActions={[...(isAdmin && file.doc_id ? ["identity" as const] : []), ...(parsedContentAvailable ? ["content" as const, "supplement" as const] : []), ...(showReprocessPrimary ? ["reprocess" as const] : []), ...(!onUploadClearCopy ? ["upload_clear_copy" as const] : [])]}
        onChanged={onFileUpdated} onAction={action => {
          if (action === "identity") setIdentityOpen(true);
          else if (action === "reprocess") { if (supportsReprocess) void handleReprocess(); }
          else if (action === "upload_clear_copy") onUploadClearCopy?.();
          else setParsedContentOpen(true);
        }} />
      <TextSupplementAttention file={file} onChanged={onFileUpdated} showMaintenance={isAdmin}>
        {attention.length > 0 ? <ul className="space-y-1.5 text-xs leading-5 text-warning-fg">
          {attention.map(item=><li key={item.key}>{item.node}</li>)}
        </ul> : null}
      </TextSupplementAttention>

      {/* ── 4. 整理成果：只在真的整理过时出现 ─────────────────────────── */}
      {organizationLabel ? (
        organizationAction && !referenceSource ? (
          <button
            type="button"
            className="flex w-full items-center justify-between rounded-md border border-faint px-3 py-2 text-left text-xs hover:bg-surface-subtle"
            data-testid="file-detail-organization-result"
            disabled={documentKnowledgeActionBusy}
            onClick={() => handleDocumentKnowledgeAction(organizationAction)}
          >
            <span>整理成果：{organizationLabel}</span>
            <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
          </button>
        ) : (
          <div
            className="rounded-md border border-faint px-3 py-2 text-xs"
            data-testid="file-detail-organization-result"
          >
            整理成果：{organizationLabel}
          </div>
        )
      ) : null}

      {/* ── 5. 资料信息 ─────────────────────────────────────────────── */}
      <details className="file-detail-metadata" open data-testid="file-detail-info">
        <summary className="file-detail-metadata-summary">资料信息</summary>
        {identityView && (isAdmin || identityView.doc_id === file.doc_id)
          ? <DocumentIdentityFields view={identityView} showMaintenance={isAdmin} identityNoticeShown={identityNoticeShown} />
          : null}
        <dl className="file-detail-metadata-body grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
          <dt className="text-muted-foreground">所在目录</dt>
          <dd>{folderName}</dd>
          <dt className="text-muted-foreground">上传</dt>
          <dd>
            {file.owner_user_id === getUserId() ? "我" : "其他用户"} · {localTime(file.created_at)}
          </dd>
          {refs ? (
            <>
              <dt className="text-muted-foreground">被能力引用</dt>
              <dd>{refs.skill_count} 个</dd>
            </>
          ) : null}
        </dl>
      </details>

      {/* ── 6. 管理（仅管理员可见） ─────────────────────────────────── */}
      {isAdmin ? (
        <div className="file-detail-section" data-testid="file-detail-admin">
          <div className="file-detail-section-title">管理（仅管理员可见）</div>
          {file.doc_id ? (
            <>
              <AdminRow
                label="校对身份"
                testId="file-detail-identity-entry"
                status={
                  identityView
                    ? identityNoticeShown && identityStatusLabel(identityView) === "待核对" ? null : identityStatusLabel(identityView)
                    : identity.error
                      ? "加载失败"
                      : "加载中"
                }
                onClick={() => setIdentityOpen(true)}
              />
              <AdminRow
                label="查看和更换版本"
                testId="file-detail-version-entry"
                status={
                  identityView
                    ? sourceVersionLabel(identityView.source_version_state)
                    : identity.error
                      ? "加载失败"
                      : "加载中"
                }
                onClick={() => setVersionOpen(true)}
              />
            </>
          ) : null}
          <AdminRow
            label="排查处理问题"
            testId="file-detail-maintenance-entry"
            onClick={() => setMaintenanceOpen(true)}
          />
        </div>
      ) : null}

      {/* ── 弹层 ─────────────────────────────────────────────────────── */}
      <Dialog open={renameOpen} onOpenChange={setRenameOpen}>
        <DialogContent className="sm:max-w-[420px]">
          <DialogHeader>
            <DialogTitle>重命名</DialogTitle>
            <DialogDescription>只改资料库里显示的名字，不影响原文件内容。</DialogDescription>
          </DialogHeader>
          <Input
            aria-label="新文件名"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void handleRename();
            }}
            placeholder="新文件名"
          />
          <DialogFooter>
            <Button variant="outline" onClick={() => setRenameOpen(false)}>
              取消
            </Button>
            <Button
              disabled={actionLoading === "rename" || !newName.trim()}
              onClick={() => void handleRename()}
            >
              {actionLoading === "rename" ? (
                <Loader2 className="mr-2 h-3 w-3 animate-spin" />
              ) : null}
              确定
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={moveOpen} onOpenChange={setMoveOpen}>
        <DialogContent className="sm:max-w-[420px]">
          <DialogHeader>
            <DialogTitle>移动到</DialogTitle>
            <DialogDescription>选择要放进的目录。</DialogDescription>
          </DialogHeader>
          <Select
            value={targetFolder ?? "__root__"}
            onValueChange={(v) => setTargetFolder(v === "__root__" ? null : v)}
          >
            <SelectTrigger aria-label="目标目录">
              <SelectValue placeholder="选择目标目录" />
            </SelectTrigger>
            <SelectContent>
              {moveOptions.map((opt) => (
                <SelectItem key={opt.value} value={opt.value}>
                  {opt.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <DialogFooter>
            <Button variant="outline" onClick={() => setMoveOpen(false)}>
              取消
            </Button>
            <Button disabled={actionLoading === "move"} onClick={() => void handleMove()}>
              {actionLoading === "move" ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}
              移动
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog open={archiveOpen} onOpenChange={setArchiveOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确定归档此文件？</AlertDialogTitle>
            <AlertDialogDescription>
              归档后文件将不会出现在默认列表中。{nonCascadeNotice}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={() => void handleLifecycle("archive")}>
              归档
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={deleteOpen} onOpenChange={handleDeleteOpenChange}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确定删除此文件？</AlertDialogTitle>
            <AlertDialogDescription>
              删除后文件将被标记为已删除。当前引用：能力 {refs?.skill_count ?? 0}、对话{" "}
              {refs?.chat_count ?? 0}、分析 {refs?.review_count ?? 0}、文档知识{" "}
              {refs?.document_knowledge_count ?? 0}。{nonCascadeNotice}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="text-sm max-h-48 overflow-y-auto">
            {!deleteCheck && !deleteError && <p role="status">正在检查引用和删除权限…</p>}
            {deleteCheck && (
              <>
                <p>
                  将被拦截 {deleteCheck.code === "FILE_REFERENCED" ? 1 : 0}{" "}
                  个（被能力引用或内容发布受管）
                </p>
                {deleteCheck.delete_blockers?.map((item, index) => (
                  <p key={index}>
                    {file.original_name}：{item.reason}
                  </p>
                ))}
              </>
            )}
            {deleteError && (
              <p role="alert">
                {file.original_name}：{deleteError}
              </p>
            )}
          </div>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={actionLoading === "delete"}>取消</AlertDialogCancel>
            <Button
              variant="destructive"
              disabled={!deleteCheck?.can_delete || actionLoading === "delete"}
              onClick={() => void handleDelete()}
            >
              {actionLoading === "delete" ? "正在删除…" : "确认删除"}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <ReparseGuardDialog
        preflight={reparseGuard?.preflight || null}
        onCancel={() => setReparseGuard(null)}
        title={reparseGuard?.mineru ? "使用 MinerU 精确重建资料库索引？" : "重新解析并重建索引？"}
        onConfirm={() => {
          const guard = reparseGuard!;
          setReparseGuard(null);
          if (guard.mineru) void handleMineruRebuild(guard.preflight);
          else void handleReprocess(guard.preflight);
        }}
      />
      <LibraryFilePreviewDialog
        open={previewPage !== null}
        onOpenChange={open => { if (!open) setPreviewPage(null); }}
        file={file}
        referenceSource={referenceSource}
        libraryMode
        initialPage={previewPage ?? undefined}
        returnFocusTo={previewTrigger}
        sidebar={isAdmin && sourceFileAvailable && file.doc_id
          ? onJump => <LibraryPreviewSupplements
              key={JSON.stringify([file.file_id, file.active_parse_run_id, file.active_retrieval_projection_id])}
              docId={file.doc_id!} onJump={onJump} />
          : undefined}
      />
      <KbPreviewDrawer
        open={indexDiagnosticsOpen}
        onOpenChange={setIndexDiagnosticsOpen}
        docId={file.doc_id}
        referenceSource={referenceSource}
      />
      <DocumentParsedContentDrawer
        open={parsedContentOpen}
        onOpenChange={setParsedContentOpen}
        onChanged={onFileUpdated}
        file={file}
        onOpenPreview={sourceFileAvailable ? openPreview : undefined}
        originalUnavailableReason={sourceProblemDetail ?? undefined}
        returnFocusTo={parsedContentTrigger}
      />
      {isAdmin ? (
        <FileMaintenanceDrawer
          open={maintenanceOpen}
          onOpenChange={setMaintenanceOpen}
          file={file}
          refs={refs}
          loadingRefs={loadingRefs}
          actionLoading={actionLoading}
          showIndexDiagnostics={showIndexDiagnostics}
          canReprocess={canWriteFile && supportsReprocess}
          canMineruRebuild={supportsMineruRebuild}
          onOpenIndexDiagnostics={() => setIndexDiagnosticsOpen(true)}
          onReprocess={() => void handleReprocess()}
          onMineruRebuild={() => void handleMineruRebuild()}
        />
      ) : null}
      {isAdmin && file.doc_id ? (
        <>
          <DocumentIdentityDrawer
            key={`identity-${file.file_id}`}
            open={identityOpen}
            onOpenChange={setIdentityOpen}
            file={file}
            view={identityView}
            loadError={identity.error}
            onApply={identity.apply}
            onChanged={onFileUpdated}
          />
          <DocumentVersionDrawer
            key={`version-${file.file_id}`}
            open={versionOpen}
            onOpenChange={setVersionOpen}
            fileId={file.file_id}
            fileName={file.original_name}
            view={identityView}
            loadError={identity.error}
            onApply={identity.apply}
            onChanged={onFileUpdated}
          />
        </>
      ) : null}
    </div>
    </ReferenceSourceContext.Provider>
  );
}
