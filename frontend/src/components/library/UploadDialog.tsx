"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type DragEvent,
  type MutableRefObject,
} from "react";
import {
  AlertCircle,
  CheckCircle2,
  Clock3,
  FileText,
  FolderOpen,
  LoaderCircle,
  Upload,
  UserRound,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { toast } from "sonner";
import { DocumentIdentityFields } from "@/components/library/DocumentIdentityFields";
import { useDocumentIdentity } from "@/components/library/useDocumentIdentity";
import {
  getLibraryFile,
  getUserId,
  listLibraryFolders,
  type LibraryFile,
  type LibraryFolder,
  uploadLibraryFiles,
  type LibraryFileCategory,
  type LibraryUploadResponse,
  type UploadSkippedItem,
  type UploadFailedItem,
} from "@/lib/api";
import { DOCUMENT_TYPES, documentTypeLabel, type DocumentType } from "@/lib/document-types";
import { ingestStageBadge, resolveAvailabilityState } from "@/lib/document-availability";

type UploadDialogProps = {
  initialDocType?: DocumentType;
  open: boolean;
  onClose: () => void;
  onUploadComplete: () => void;
  targetScope: "system" | "user";
  targetFolderId: string | null;
  libraryCategory?: LibraryFileCategory;
  canReviewIdentity?: boolean;
};

type PendingFile = {
  name: string;
  size: number;
  relativePath?: string;
};

type FileWithPath = LibraryUploadResponse["files"][number] & {
  _relative_path?: string;
  _submitted_name?: string;
  _file_size_bytes?: number;
};

type QueueRowKind = "pending" | "uploading" | "processing" | "success" | "warning" | "failed";

type QueueRow = {
  key: string;
  name: string;
  size?: number;
  label: string;
  helper: string;
  kind: QueueRowKind;
  detail?: LibraryFile;
};

const MAX_FILES = 20;
const MAX_TOTAL_BYTES = 200 * 1024 * 1024;
const MAX_FILE_BYTES = 100 * 1024 * 1024;
function formatBytes(bytes?: number): string {
  if (bytes == null) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function reusedRecordLabel(file: { original_name: string; doc_type?: string | null }): string {
  return "已保留原有记录：" + file.original_name
    + (file.doc_type ? " · " + documentTypeLabel(file.doc_type) : "");
}

function skippedLabel(reason: string): string {
  if (reason === "skipped_duplicate") return "重复文件已跳过";
  if (reason === "skipped_unsupported") return "文件类型不支持";
  if (reason === "skipped_empty") return "空文件已跳过";
  return "已跳过";
}

function terminalHelper(state: ReturnType<typeof resolveAvailabilityState>): string {
  if (state === "ready") return "后台处理完成，可在文件列表中使用";
  if (state === "ready_with_warnings") return "处理已完成，部分内容需要关注";
  if (state === "failed") return "处理未完成，可在文件列表中查看原因并重试";
  if (state === "deferred") return "原文件已保存，当前处理暂缓";
  return "上传已完成，关闭窗口不会中断处理";
}

function UploadedIdentity({ file, isAdmin }: { file: LibraryFile; isAdmin: boolean }) {
  const identity = useDocumentIdentity(file.file_id, true);
  if (identity.loading) return null;
  if (identity.error) {
    return <p className="mt-2 text-xs text-muted-foreground">暂未读到身份信息，可在资料详情查看</p>;
  }
  return identity.view ? (
    <div className="mt-3">
      <DocumentIdentityFields
        view={identity.view}
        conflict={file.document_identity_conflict?.message}
        review={isAdmin ? { href: `/library?file_id=${encodeURIComponent(file.file_id)}` } : undefined}
      />
    </div>
  ) : null;
}

function QueueStatus({ row, isAdmin }: { row: QueueRow; isAdmin: boolean }) {
  const textClass = row.kind === "success"
    ? "text-success-fg"
    : row.kind === "warning"
      ? "text-warning-fg"
      : row.kind === "failed"
        ? "text-danger-fg"
        : row.kind === "pending"
          ? "text-muted-foreground"
          : "text-primary";

  return (
    <div className="min-w-0" data-testid="upload-queue-status">
      <div className={cn("flex items-center gap-2 text-base font-medium", textClass)}>
        {row.kind === "success" ? (
          <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
        ) : row.kind === "warning" ? (
          <Clock3 className="size-4 shrink-0" aria-hidden="true" />
        ) : row.kind === "failed" ? (
          <AlertCircle className="size-4 shrink-0" aria-hidden="true" />
        ) : row.kind === "pending" ? (
          <Clock3 className="size-4 shrink-0" aria-hidden="true" />
        ) : (
          <LoaderCircle className="size-4 shrink-0 animate-spin" aria-hidden="true" />
        )}
        <span>{row.label}</span>
      </div>
      {row.helper ? <p className="mt-1 text-sm leading-5 text-muted-foreground">{row.helper}</p> : null}
      {row.detail?.doc_id && (row.kind === "success" || resolveAvailabilityState(row.detail) === "ready_with_warnings")
        ? <UploadedIdentity file={row.detail} isAdmin={isAdmin} /> : null}
    </div>
  );
}

export default function UploadDialog({
  open,
  onClose,
  onUploadComplete,
  targetScope,
  targetFolderId,
  libraryCategory,
  initialDocType,
  canReviewIdentity = false,
}: UploadDialogProps) {
  const [docType, setDocType] = useState<DocumentType | null>(initialDocType ?? null);
  const [selection, setSelection] = useState<{ files: File[]; relativePaths?: string[] } | null>(null);
  const uploadInFlight = useRef(false);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState({ done: 0, total: 0 });
  const [result, setResult] = useState<LibraryUploadResponse | null>(null);
  const [pendingFiles, setPendingFiles] = useState<PendingFile[]>([]);
  const [targetFolders, setTargetFolders] = useState<LibraryFolder[]>([]);
  const [fileStatuses, setFileStatuses] = useState<Record<string, LibraryFile>>({});
  const [dragActive, setDragActive] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);
  const allFilesRef = useRef<FileWithPath[]>([]) as MutableRefObject<FileWithPath[]>;

  useEffect(() => {
    if (!open || !targetFolderId) {
      setTargetFolders([]);
      return;
    }

    let cancelled = false;
    async function loadTargetFolders() {
      try {
        const res = await listLibraryFolders();
        if (!cancelled) setTargetFolders(res.folders);
      } catch {
        if (!cancelled) setTargetFolders([]);
      }
    }

    void loadTargetFolders();
    return () => {
      cancelled = true;
    };
  }, [open, targetFolderId]);

  const resetBatch = useCallback(() => {
    setResult(null);
    setPendingFiles([]);
    setSelection(null);
    setFileStatuses({});
    allFilesRef.current = [];
    setProgress({ done: 0, total: 0 });
  }, []);

  useEffect(() => {
    if (!open || !result?.summary.uploaded) return;

    let cancelled = false;
    let timer: number | undefined;

    async function refreshStages() {
      const files = allFilesRef.current.filter(file => !file.dedup_hit);
      const settled = await Promise.allSettled(files.map((file) => getLibraryFile(file.file_id)));
      if (cancelled) return;

      const next: Record<string, LibraryFile> = {};
      settled.forEach((entry, index) => {
        if (entry.status === "fulfilled") next[files[index].file_id] = entry.value;
      });
      if (Object.keys(next).length > 0) {
        setFileStatuses((current) => ({ ...current, ...next }));
      }

      const hasProcessing = files.some((file) => {
        const detail = next[file.file_id];
        return !detail || resolveAvailabilityState(detail) === "processing";
      });
      if (hasProcessing) {
        timer = window.setTimeout(() => void refreshStages(), 2500);
      }
    }

    void refreshStages();
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [open, result]);

  function buildTargetFolderLabel(folderId: string | null): string {
    if (!folderId) return "根目录";

    const folder = targetFolders.find((item) => item.folder_id === folderId);
    if (!folder) return `文件夹 ${folderId.slice(0, 8)}`;

    const parts: string[] = [folder.folder_name];
    let parentId = folder.parent_folder_id;
    while (parentId) {
      const parent = targetFolders.find((item) => item.folder_id === parentId);
      if (!parent) break;
      parts.unshift(parent.folder_name);
      parentId = parent.parent_folder_id;
    }

    if (folder.visibility_scope === "user") {
      const ownerLabel = folder.owner_user_id === getUserId() ? "当前用户" : folder.owner_user_id;
      return `${parts.join(" / ")} (${ownerLabel})`;
    }

    return parts.join(" / ");
  }

  const targetFolderLabel = buildTargetFolderLabel(targetFolderId);
  const targetLabel = libraryCategory === "system_knowledge_base"
    ? "系统知识库"
    : targetScope === "system"
      ? "系统文件"
      : "个人文件";

  const doUpload = useCallback(
    async (files: File[], relativePaths?: string[]) => {
      if (!docType || uploadInFlight.current || files.length === 0) return;
      if (files.length > MAX_FILES) {
        toast.error(`单批最多 ${MAX_FILES} 个文件`);
        return;
      }
      const totalSize = files.reduce((sum, file) => sum + file.size, 0);
      if (totalSize > MAX_TOTAL_BYTES) {
        toast.error("总大小不能超过 200MB");
        return;
      }
      const oversize = files.find((file) => file.size > MAX_FILE_BYTES);
      if (oversize) {
        toast.error(`文件 ${oversize.name} 超过 100MB 限制`);
        return;
      }

      uploadInFlight.current = true;
      setUploading(true);
      setSelection(null);
      setResult(null);
      setFileStatuses({});
      allFilesRef.current = [];
      setPendingFiles(files.map((file, index) => ({
        name: file.name,
        size: file.size,
        relativePath: relativePaths?.[index],
      })));
      setProgress({ done: 0, total: files.length });

      try {
        const allFiles: FileWithPath[] = [];
        const allSkipped: UploadSkippedItem[] = [];
        const allFailed: UploadFailedItem[] = [];

        for (let index = 0; index < files.length; index += 1) {
          try {
            const relativePath = relativePaths ? [relativePaths[index]] : undefined;
            const response = await uploadLibraryFiles({
              files: [files[index]],
              folder_id: targetFolderId ?? undefined,
              visibility_scope: targetScope,
              library_category: libraryCategory,
              doc_type: docType,
              skip_dedup: true,
              relative_paths: relativePath,
            });
            for (const file of response.files) {
              allFiles.push({
                ...file,
                _relative_path: relativePaths?.[index],
                _submitted_name: files[index].name,
                _file_size_bytes: files[index].size,
              });
            }
            allSkipped.push(...response.skipped);
            allFailed.push(...response.failed);
          } catch (error: unknown) {
            allFailed.push({
              original_name: files[index].name,
              relative_path: relativePaths?.[index] ?? null,
              reason: error instanceof Error ? error.message : "上传失败",
            });
          }
          setProgress({ done: index + 1, total: files.length });
        }

        const combined: LibraryUploadResponse = {
          summary: {
            received: files.length,
            accepted: allFiles.length,
            uploaded: allFiles.filter((file) => !file.dedup_hit).length,
            deduped: allFiles.filter((file) => file.dedup_hit).length,
            skipped_duplicate: allSkipped.filter((item) => item.reason === "skipped_duplicate").length,
            skipped_unsupported: allSkipped.filter((item) => item.reason === "skipped_unsupported").length,
            skipped_empty: allSkipped.filter((item) => item.reason === "skipped_empty").length,
            failed: allFailed.length,
          },
          files: allFiles,
          skipped: allSkipped,
          failed: allFailed,
        };
        allFilesRef.current = allFiles;
        setResult(combined);
        const existingIds = [...new Set(allSkipped.flatMap(item => item.existing_file_id ? [item.existing_file_id] : []))];
        const existing = await Promise.allSettled(existingIds.map(id => getLibraryFile(id)));
        const reused: Record<string, LibraryFile> = {};
        existing.forEach((entry, index) => {
          if (entry.status === "fulfilled") reused[existingIds[index]] = entry.value;
        });
        setFileStatuses(current => ({ ...current, ...reused }));

        if (allFiles.length > 0) onUploadComplete();
        if (combined.summary.uploaded > 0) {
          toast.success("新文件已接收，后台处理中");
        } else if ((combined.summary.deduped ?? 0) > 0 || combined.summary.skipped_duplicate > 0) {
          toast.info("已保留相同文件的原有记录");
        } else if (allSkipped.length > 0) {
          toast.info("上传已结束，请查看文件结果");
        } else {
          toast.error("上传失败");
        }
      } catch (error: unknown) {
        toast.error(error instanceof Error ? error.message : "上传失败");
      } finally {
        uploadInFlight.current = false;
        setUploading(false);
      }
    },
    [targetScope, targetFolderId, libraryCategory, docType, onUploadComplete],
  );

  const stage = useCallback((files: File[], relativePaths?: string[]) => {
    if (uploadInFlight.current || files.length === 0) return;
    resetBatch();
    setSelection({ files, relativePaths });
    setPendingFiles(files.map((file, index) => ({
      name: file.name, size: file.size, relativePath: relativePaths?.[index],
    })));
  }, [resetBatch]);

  const handleFileSelect = useCallback(
    (event: React.ChangeEvent<HTMLInputElement>) => {
      const fileList = event.target.files;
      if (!fileList || fileList.length === 0) return;
      stage(Array.from(fileList));
      event.target.value = "";
    },
    [stage],
  );

  const handleFolderSelect = useCallback(
    (event: React.ChangeEvent<HTMLInputElement>) => {
      const fileList = event.target.files;
      if (!fileList || fileList.length === 0) return;
      const files = Array.from(fileList);
      const relativePaths = files.map((file) => {
        const path = (file as File & { webkitRelativePath?: string }).webkitRelativePath;
        return path || file.name;
      });
      stage(files, relativePaths);
      event.target.value = "";
    },
    [stage],
  );

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragActive(false);
    if (uploading) return;
    const files = Array.from(event.dataTransfer.files);
    stage(files);
  };

  const handleClose = () => {
    if (!uploading) {
      resetBatch();
      setDocType(initialDocType ?? null);
    }
    // Closing remains a UI action while the request continues in the mounted
    // component. Completion still refreshes the library in the background.
    onClose();
  };

  const pendingSize = (name: string, relativePath?: string | null) => pendingFiles.find((file) => (
    (relativePath && file.relativePath === relativePath) || (!relativePath && file.name === name)
  ))?.size;

  const queueRows: QueueRow[] = result
    ? [
        ...allFilesRef.current.map((file, index) => {
          const key = `returned-${index}-${file.file_id}`;
          if (file.dedup_hit) {
            return {
              key,
              name: file._relative_path || file._submitted_name || file.original_name,
              size: file._file_size_bytes,
              label: "已保留原有文件",
              helper: reusedRecordLabel(file),
              kind: "warning" as const,
            };
          }
          const detail = fileStatuses[file.file_id];
          const state = detail ? resolveAvailabilityState(detail) : "processing";
          const presentation = detail ? ingestStageBadge(detail) : null;
          const kind: QueueRowKind = state === "ready"
            ? "success"
            : state === "ready_with_warnings" || state === "deferred"
              ? "warning"
              : state === "failed"
                ? "failed"
                : "processing";
          return {
            key,
            name: file._relative_path || file.original_name,
            size: file._file_size_bytes,
            label: state === "processing" ? "已接收，后台处理中" : presentation?.label || "已接收",
            helper: terminalHelper(state),
            kind,
            detail,
          };
        }),
        ...result.skipped.map((item, index) => ({
          key: `skipped-${index}-${item.original_name}`,
          name: item.relative_path || item.original_name,
          size: pendingSize(item.original_name, item.relative_path),
          label: skippedLabel(item.reason),
          helper: (() => {
            const existing = item.existing_file_id ? fileStatuses[item.existing_file_id] : undefined;
            if (item.reason === "skipped_duplicate") {
              return existing ? reusedRecordLabel(existing) : "已保留原有记录";
            }
            return "原文件未进入后台处理";
          })(),
          kind: "warning" as const,
        })),
        ...result.failed.map((item, index) => ({
          key: `failed-${index}-${item.original_name}`,
          name: item.relative_path || item.original_name,
          size: pendingSize(item.original_name, item.relative_path),
          label: "上传失败",
          helper: item.reason || "请重新选择文件后再试",
          kind: "failed" as const,
        })),
      ]
    : pendingFiles.map((file, index) => {
        if (index < progress.done) {
          return {
            key: `pending-${index}-${file.name}`,
            name: file.relativePath || file.name,
            size: file.size,
            label: "上传请求已结束",
            helper: "批次结束后查看结果",
            kind: "processing" as const,
          };
        }
        if (uploading && index === progress.done) {
          return {
            key: `pending-${index}-${file.name}`,
            name: file.relativePath || file.name,
            size: file.size,
            label: "正在上传",
            helper: "正在保存原文件",
            kind: "uploading" as const,
          };
        }
        return {
          key: `pending-${index}-${file.name}`,
          name: file.relativePath || file.name,
          size: file.size,
          label: "等待上传",
          helper: index > progress.done ? "将在前一个文件上传后开始" : "",
          kind: "pending" as const,
        };
      });

  const uploadedCount = result?.summary.uploaded ?? 0;
  const subtitle = result
    ? uploadedCount > 0 && result.summary.failed === 0 && result.skipped.length === 0 && !result.summary.deduped
      ? `已接收 ${uploadedCount} 个文件，进度见处理队列`
      : "上传已结束，请查看处理队列"
    : uploading
      ? `正在上传 ${progress.done + 1 > progress.total ? progress.total : progress.done + 1} / ${progress.total} 个文件`
      : "文件接收后会在后台处理";

  return (
    <Dialog open={open} onOpenChange={(nextOpen) => { if (!nextOpen) handleClose(); }}>
      <DialogContent
        className={cn(
          "flex max-h-[calc(100vh-2rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-[1040px]",
          queueRows.length > 0 && "sm:min-h-[600px]",
        )}
      >
        <DialogHeader className="shrink-0 border-b border-faint px-8 pb-6 pt-7 sm:px-10 sm:pt-8">
          <DialogTitle className="text-2xl leading-tight sm:text-[28px]">上传文件</DialogTitle>
          <DialogDescription className="mt-1 text-base leading-6">{subtitle}</DialogDescription>
        </DialogHeader>

        <div className="flex-1 overflow-y-auto px-8 py-6 sm:px-10">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex min-w-0 items-center gap-3 text-base text-muted-foreground">
              <span className="flex items-center gap-2 font-medium text-success-fg">
                <UserRound className="size-5" aria-hidden="true" />
                {targetLabel}
              </span>
              <span className="text-text-tertiary" aria-hidden="true">/</span>
              <span className="truncate" title={targetFolderLabel}>{targetFolderLabel}</span>
            </div>

            {result ? (
              uploadedCount > 0 && docType ? <Badge variant="outline" className="h-8 rounded-sm bg-surface px-3 text-sm text-foreground">
                {result.summary.deduped || result.summary.skipped_duplicate ? "新上传：" : ""}{documentTypeLabel(docType)}
              </Badge> : null
            ) : (
              <div>
                <p className="mb-2 text-sm font-medium">资料类型（应用于本次全部文件）</p>
                <div className="flex flex-wrap gap-1 rounded-sm border border-border bg-surface-subtle p-0.5" role="group" aria-label="资料类型">
                  {DOCUMENT_TYPES.map(type => <button key={type.value} type="button"
                    className={cn("rounded-[6px] px-3 py-2 text-sm font-medium transition-colors",
                      docType === type.value ? "bg-surface text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground")}
                    onClick={() => setDocType(type.value)} disabled={uploading} aria-pressed={docType === type.value}>
                    {type.label}
                  </button>)}
                </div>
                <p className="mt-2 text-xs text-muted-foreground">请选择资料类型，再确认上传。指南、说明书等请选择对应类型，之后才能选作依据资料。</p>
              </div>
            )}
          </div>

          <div
            aria-disabled={uploading}
            className={cn(
              "mt-6 flex min-h-20 flex-col items-stretch justify-between gap-3 rounded-md border border-dashed border-border px-5 py-4 transition-colors sm:flex-row sm:items-center sm:gap-4 sm:px-6",
              uploading ? "opacity-60" : "hover:border-primary/60 hover:bg-primary/[0.025]",
              dragActive && !uploading && "border-primary bg-primary/[0.045]",
            )}
            onDragEnter={(event) => { event.preventDefault(); if (!uploading) setDragActive(true); }}
            onDragOver={(event) => event.preventDefault()}
            onDragLeave={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragActive(false);
            }}
            onDrop={handleDrop}
          >
            <div className="flex min-w-0 flex-1 items-center justify-center gap-3 text-center text-base text-muted-foreground sm:justify-start sm:text-left">
              <Upload className="size-5 shrink-0" aria-hidden="true" />
              <span>拖放文件到此处</span>
            </div>
            <div className="flex w-full shrink-0 flex-col gap-2 sm:w-auto sm:flex-row">
              <Button
                type="button"
                size="lg"
                className="w-full sm:w-auto"
                disabled={uploading}
                onClick={() => fileInputRef.current?.click()}
              >
                <Upload className="size-4" aria-hidden="true" />
                选择文件
              </Button>
              <Button
                type="button"
                variant="outline"
                size="lg"
                className="w-full bg-surface sm:w-auto"
                disabled={uploading}
                onClick={() => folderInputRef.current?.click()}
              >
                <FolderOpen className="size-4" aria-hidden="true" />
                选择文件夹（仅目录）
              </Button>
            </div>
          </div>

          <input
            ref={fileInputRef}
            type="file"
            multiple
            className="hidden"
            onChange={handleFileSelect}
          />
          <input
            ref={folderInputRef}
            type="file"
            // @ts-expect-error webkitdirectory is not in standard types
            webkitdirectory=""
            multiple
            className="hidden"
            onChange={handleFolderSelect}
          />

          {queueRows.length > 0 ? (
            <section className="mt-7" aria-labelledby="upload-queue-title">
              <div className="flex items-baseline gap-3">
                <h3 id="upload-queue-title" className="text-lg font-semibold text-foreground">处理队列</h3>
                <span className="text-base text-muted-foreground">{queueRows.length} 个文件</span>
              </div>

              <div className="mt-4 hidden grid-cols-[minmax(0,1.4fr)_110px_minmax(260px,1fr)] gap-6 border-b border-faint px-1 pb-3 text-sm text-muted-foreground sm:grid">
                <span>文件名称</span>
                <span>大小</span>
                <span>状态</span>
              </div>

              <div className="divide-y divide-border-faint">
                {queueRows.map((row) => (
                  <div
                    key={row.key}
                    className="grid gap-3 px-1 py-5 sm:grid-cols-[minmax(0,1.4fr)_110px_minmax(260px,1fr)] sm:items-start sm:gap-6"
                    data-testid="upload-queue-row"
                  >
                    <div className="flex min-w-0 items-center gap-3">
                      <span className="flex size-11 shrink-0 items-center justify-center rounded-sm bg-danger-bg text-danger-fg">
                        <FileText className="size-6" aria-hidden="true" />
                      </span>
                      <span className="min-w-0 truncate text-base font-medium text-foreground" title={row.name}>{row.name}</span>
                    </div>
                    <span className="pl-[56px] text-base tabular-nums text-muted-foreground sm:pl-0 sm:pt-2">{formatBytes(row.size)}</span>
                    <QueueStatus row={row} isAdmin={canReviewIdentity} />
                  </div>
                ))}
              </div>
            </section>
          ) : (
            <p className="mt-5 text-sm leading-6 text-muted-foreground">
              单个文件最大 100MB，单批最多 20 个文件；原文件保存后即可关闭窗口。
            </p>
          )}
        </div>

        {queueRows.length > 0 ? (
          <div className="flex shrink-0 flex-col-reverse gap-3 border-t border-faint px-8 py-5 sm:flex-row sm:justify-end sm:px-10">
            <Button type="button" size="lg" variant="outline" className="bg-surface" onClick={resetBatch} disabled={uploading}>
              <Upload className="size-4" aria-hidden="true" />
              {selection ? "清空待上传文件" : "继续上传"}
            </Button>
            {selection ? <Button type="button" size="lg" disabled={!docType || uploading}
              onClick={() => void doUpload(selection.files, selection.relativePaths)}>
              上传并解析
            </Button> : <Button type="button" size="lg" onClick={handleClose}>关闭窗口</Button>}
          </div>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
