"use client";

import { useCallback, useEffect, useState } from "react";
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
import { DocumentSourceChunkDrawer } from "@/components/document-distillation/DocumentSourceChunkDrawer";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";
import { getStorageBackendLabel, getStorageStatusMeta } from "@/components/library/storage-status";
import {
  getDocumentKnowledgeFileAction,
  type DocumentKnowledgeFileAction,
} from "@/lib/document-distillation-workbench";
import {
  activationBlockedReasonLabel,
  availabilityBadge,
  canRebuildWithMinerU,
  canReprocessDocument,
  hasNewerFailedAttempt,
  isActivationBlockedDeferred,
  warningMessages,
} from "@/lib/document-availability";
import type {
  FileReferences,
  LibraryFile,
  LibraryFolder,
  LibraryMineruReadiness,
} from "@/lib/api";
import {
  ApiRequestError,
  deleteLibraryFile,
  downloadLibraryFile,
  getFileReferences,
  getLibraryMineruReadiness,
  getUserId,
  listLibraryFolders,
  patchLibraryFile,
  reprocessLibraryFile,
} from "@/lib/api";

type FileDetailPanelProps = {
  file: LibraryFile;
  /** Which 资料库 category the file was opened from; 文档知识 is only offered from 我的文件. */
  category?: string;
  onClose: () => void;
  onFileChanged: () => void;
  /** Owner of the 文档知识 flow: create dialog, open, recover, or inspect. */
  onOpenDocumentKnowledge?: (
    action: DocumentKnowledgeFileAction,
    refs: FileReferences | null,
  ) => void;
};

/** Source formats the document pipeline can parse. */
const SOURCE_EXTENSIONS = [".pdf", ".docx", ".md", ".txt"];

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
}: FileDetailPanelProps) {
  const { user } = useAuth();
  const [refs, setRefs] = useState<FileReferences | null>(null);
  const [loadingRefs, setLoadingRefs] = useState(false);
  const [folders, setFolders] = useState<LibraryFolder[]>([]);
  const [actionLoading, setActionLoading] = useState<string | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [newName, setNewName] = useState("");
  const [moving, setMoving] = useState(false);
  const [targetFolder, setTargetFolder] = useState<string | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [chunkPreviewOpen, setChunkPreviewOpen] = useState(false);
  const [sourceChunksOpen, setSourceChunksOpen] = useState(false);
  const [mineruReadiness, setMineruReadiness] = useState<LibraryMineruReadiness | null>(null);

  const loadRefs = useCallback(async () => {
    setLoadingRefs(true);
    try {
      const r = await getFileReferences(file.file_id);
      setRefs(r);
    } catch {
      // ignore
    } finally {
      setLoadingRefs(false);
    }
  }, [file.file_id]);

  useEffect(() => {
    void loadRefs();
    void loadFolders();
  }, [loadRefs]);

  useEffect(() => {
    setPreviewOpen(false);
    setChunkPreviewOpen(false);
    setSourceChunksOpen(false);
  }, [file.file_id]);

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

  async function handleDelete() {
    setActionLoading("delete");
    try {
      await deleteLibraryFile(file.file_id);
      toast.success("已删除");
      onFileChanged();
      onClose();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "删除失败");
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
  const chunkPreviewAvailable = !!file.doc_id;
  const hasLibraryIndex = !!file.doc_id;
  // A 文档知识 source file is processed by the document pipeline, whose index of
  // record is 文档知识 — it never gets a kb_documents row. Showing the generic
  // 资料库 index facts for it only tells the user what is *not* there, which
  // reads as "this document was never parsed or chunked" even though its 原文 is
  // parsed, sliced and answerable.
  const showLibraryIndexFacts = !isDocumentKnowledgeSourceFile;
  const storageMeta = getStorageStatusMeta(file);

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
  const knowledgeDocumentId = refs?.document_knowledge_document_id ?? null;
  // The 原文切片 are the document's processed source text — what 文档问答 reads.
  // Readiness, not the upload channel, decides whether they can be opened: a
  // 文档知识 built from an ordinary 资料库 upload has exactly the same slices.
  // Deliberately *not* gated on this library file's `availability_state`: a
  // 文档知识 source file may have no kb_documents row at all, so its own KB
  // availability says nothing about whether the 原文 is readable. The backend's
  // `ready` relationship already means "a served source projection exists" —
  // canonical active run or, until rebuild, the legacy document_source chunks.
  const sourceChunksAvailable = knowledgeStatus === "ready" && !!knowledgeDocumentId;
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
        <dd className="text-caption-light">{file.created_at}</dd>
      </dl>

      {/* References */}
      <div className="file-detail-section">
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

      {showDocumentKnowledge ? (
        <div className="file-detail-section" data-testid="document-knowledge-section">
          <div className="file-detail-section-title">文档知识</div>
          {loadingRefs || !knowledgeAction ? (
            <span className="text-muted-foreground text-caption-light">正在确认关联…</span>
          ) : (
            <div className="flex flex-col gap-2">
              <Button
                variant={knowledgeAction.kind === "create" ? "default" : "outline"}
                size="sm"
                className="w-full"
                disabled={knowledgeAction.disabled}
                data-testid="document-knowledge-action"
                data-action-kind={knowledgeAction.kind}
                onClick={() => onOpenDocumentKnowledge?.(knowledgeAction, refs)}
              >
                {knowledgeAction.label}
              </Button>
              {sourceChunksAvailable ? (
                <Button
                  variant="outline"
                  size="sm"
                  className="w-full"
                  data-testid="document-source-chunks-action"
                  onClick={() => setSourceChunksOpen(true)}
                >
                  <Eye className="mr-2 h-4 w-4" />
                  查看原文切片
                </Button>
              ) : null}
              {knowledgeHint ? (
                <div className="text-xs leading-5 text-muted-foreground">
                  {knowledgeHint}
                </div>
              ) : null}
              {sourceChunksAvailable ? (
                <div className="text-xs leading-5 text-muted-foreground">
                  原文切片是文档问答的基础；知识摘要是在原文之上的可选整理结果。
                </div>
              ) : null}
            </div>
          )}
        </div>
      ) : null}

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
          {showLibraryIndexFacts ? (
            <>
              <Button
                variant="ghost"
                size="sm"
                className="w-full justify-start text-muted-foreground"
                disabled={!chunkPreviewAvailable}
                onClick={() => setChunkPreviewOpen(true)}
              >
                <Eye className="mr-2 h-4 w-4" />
                查看资料库索引切片
              </Button>
              <div className="text-xs leading-5 text-muted-foreground">
                这里展示资料库通用索引切片；文档问答和按目标整理使用文档知识的原文处理结果。
              </div>
            </>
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
          {showLibraryIndexFacts && !chunkPreviewAvailable ? (
            <div className="text-xs leading-5 text-muted-foreground">
              该文件还没有建立资料库索引，暂时不能查看资料库索引切片。
            </div>
          ) : null}
        </div>
      </div>

      {/* Actions — only shown for writable files (system=admin, user=owner) */}
      {canWriteFile && (
        <div className="file-detail-section">
          <div className="file-detail-section-title">操作</div>
          <div className="flex flex-col gap-2 w-full">
            {/* Rename */}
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

            {/* Move */}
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

            {/* Archive / Restore */}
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

            {/* Reprocess */}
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

            {/* Delete */}
            {file.lifecycle_status !== "deleted" && (
              <AlertDialog>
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
                  <AlertDialogFooter>
                    <AlertDialogCancel>取消</AlertDialogCancel>
                    <AlertDialogAction
                      className="bg-destructive text-destructive-foreground hover:bg-danger-fg"
                      onClick={() => void handleDelete()}
                    >
                      删除
                    </AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            )}
          </div>
        </div>
      )}

      <LibraryFilePreviewDialog
        open={previewOpen}
        onOpenChange={setPreviewOpen}
        file={file}
      />
      <KbPreviewDrawer
        open={chunkPreviewOpen}
        onOpenChange={setChunkPreviewOpen}
        docId={file.doc_id}
      />
      <DocumentSourceChunkDrawer
        open={sourceChunksOpen}
        onOpenChange={setSourceChunksOpen}
        documentId={knowledgeDocumentId}
        documentName={file.original_name}
      />
    </div>
  );
}
