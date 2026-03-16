"use client";

import { useCallback, useEffect, useRef, useState, type MutableRefObject } from "react";
import { Upload, FolderOpen } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { toast } from "sonner";
import {
  getUserId,
  listLibraryFolders,
  type LibraryFolder,
  uploadLibraryFiles,
  type LibraryUploadResponse,
  type UploadSkippedItem,
  type UploadFailedItem,
} from "@/lib/api";

type UploadDialogProps = {
  open: boolean;
  onClose: () => void;
  onUploadComplete: () => void;
  targetScope: "system" | "user";
  targetFolderId: string | null;
};

export default function UploadDialog({
  open,
  onClose,
  onUploadComplete,
  targetScope,
  targetFolderId,
}: UploadDialogProps) {
  const [docType, setDocType] = useState<"other" | "paper">("other");
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState({ done: 0, total: 0 });
  const [result, setResult] = useState<LibraryUploadResponse | null>(null);
  const [targetFolders, setTargetFolders] = useState<LibraryFolder[]>([]);
  type FileWithPath = LibraryUploadResponse["files"][number] & { _relative_path?: string };
  const fileInputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);
  const allFilesRef = useRef<FileWithPath[]>([]) as MutableRefObject<FileWithPath[]>;

  const MAX_FILES = 20;
  const MAX_TOTAL_BYTES = 200 * 1024 * 1024;
  const MAX_FILE_BYTES = 100 * 1024 * 1024;

  useEffect(() => {
    if (!open || !targetFolderId) {
      setTargetFolders([]);
      return;
    }

    let cancelled = false;
    async function loadTargetFolders() {
      try {
        const res = await listLibraryFolders();
        if (!cancelled) {
          setTargetFolders(res.folders);
        }
      } catch {
        if (!cancelled) {
          setTargetFolders([]);
        }
      }
    }

    void loadTargetFolders();
    return () => {
      cancelled = true;
    };
  }, [open, targetFolderId]);

  function buildTargetFolderLabel(folderId: string | null): string {
    if (!folderId) {
      return "根目录";
    }

    const folder = targetFolders.find((f) => f.folder_id === folderId);
    if (!folder) {
      return `文件夹 ${folderId.slice(0, 8)}`;
    }

    const parts: string[] = [folder.folder_name];
    let parentId = folder.parent_folder_id;
    while (parentId) {
      const parent = targetFolders.find((f) => f.folder_id === parentId);
      if (!parent) break;
      parts.unshift(parent.folder_name);
      parentId = parent.parent_folder_id;
    }

    if (folder.visibility_scope === "user") {
      const ownerLabel = folder.owner_user_id === getUserId()
        ? "当前用户"
        : folder.owner_user_id;
      return `${parts.join(" / ")} (${ownerLabel})`;
    }

    return parts.join(" / ");
  }

  const targetFolderLabel = buildTargetFolderLabel(targetFolderId);

  const doUpload = useCallback(
    async (files: File[], relativePaths?: string[]) => {
      if (files.length === 0) return;
      if (files.length > MAX_FILES) {
        toast.error(`单批最多 ${MAX_FILES} 个文件`);
        return;
      }
      const totalSize = files.reduce((s, f) => s + f.size, 0);
      if (totalSize > MAX_TOTAL_BYTES) {
        toast.error(`总大小不能超过 200MB`);
        return;
      }
      const oversize = files.find((f) => f.size > MAX_FILE_BYTES);
      if (oversize) {
        toast.error(`文件 ${oversize.name} 超过 100MB 限制`);
        return;
      }

      setUploading(true);
      setResult(null);
      setProgress({ done: 0, total: files.length });

      try {
        // Upload file by file for progress tracking
        const allFiles: FileWithPath[] = [];
        const allSkipped: UploadSkippedItem[] = [];
        const allFailed: UploadFailedItem[] = [];

        for (let i = 0; i < files.length; i++) {
          try {
            const rp = relativePaths ? [relativePaths[i]] : undefined;
            const res = await uploadLibraryFiles({
              files: [files[i]],
              folder_id: targetFolderId ?? undefined,
              visibility_scope: targetScope,
              doc_type: docType,
              skip_dedup: true,
              relative_paths: rp,
            });
            // Attach relative path to successful files for display
            for (const f of res.files) {
              allFiles.push({ ...f, _relative_path: relativePaths?.[i] });
            }
            allSkipped.push(...res.skipped);
            allFailed.push(...res.failed);
          } catch (err: unknown) {
            allFailed.push({
              original_name: files[i].name,
              relative_path: relativePaths?.[i] ?? null,
              reason: err instanceof Error ? err.message : "上传失败",
            });
          }
          setProgress({ done: i + 1, total: files.length });
        }

        const combined: LibraryUploadResponse = {
          summary: {
            received: files.length,
            uploaded: allFiles.length,
            skipped_duplicate: allSkipped.filter((s) => s.reason === "skipped_duplicate").length,
            skipped_unsupported: allSkipped.filter((s) => s.reason === "skipped_unsupported").length,
            skipped_empty: allSkipped.filter((s) => s.reason === "skipped_empty").length,
            failed: allFailed.length,
          },
          files: allFiles,
          skipped: allSkipped,
          failed: allFailed,
        };
        allFilesRef.current = allFiles;
        setResult(combined);

        if (allFiles.length > 0) {
          toast.success(`成功上传 ${allFiles.length} 个文件`);
          onUploadComplete();
        } else if (allSkipped.length > 0) {
          toast.info("所有文件已跳过（重复或不支持）");
        } else {
          toast.error("上传失败");
        }
      } catch (err: unknown) {
        toast.error(err instanceof Error ? err.message : "上传失败");
      } finally {
        setUploading(false);
      }
    },
    [targetScope, targetFolderId, docType, onUploadComplete]
  );

  const handleFileSelect = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const fileList = e.target.files;
      if (!fileList || fileList.length === 0) return;
      doUpload(Array.from(fileList));
      e.target.value = "";
    },
    [doUpload]
  );

  const handleFolderSelect = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const fileList = e.target.files;
      if (!fileList || fileList.length === 0) return;
      const files = Array.from(fileList);
      // Extract relative paths from webkitRelativePath
      const relativePaths = files.map((f) => {
        const wrp = (f as File & { webkitRelativePath?: string }).webkitRelativePath;
        return wrp || f.name;
      });
      doUpload(files, relativePaths);
      e.target.value = "";
    },
    [doUpload]
  );

  const handleClose = () => {
    if (!uploading) {
      setResult(null);
      allFilesRef.current = [];
      setProgress({ done: 0, total: 0 });
      onClose();
    }
  };

  const progressPercent = Math.round((progress.done / Math.max(progress.total, 1)) * 100);

  return (
    <Dialog open={open} onOpenChange={(v) => { if (!v) handleClose(); }}>
      <DialogContent className="sm:max-w-[520px]">
        <DialogHeader>
          <DialogTitle>上传文件</DialogTitle>
        </DialogHeader>

        <div className="flex flex-col gap-4">
          {/* Target info */}
          <div>
            <strong className="text-sm">上传目标：</strong>
            <Badge
              variant="secondary"
              className={cn(
                "ml-1",
                targetScope === "system" ? "border-blue-200 bg-blue-50 text-blue-700" : "border-green-200 bg-green-50 text-green-700"
              )}
            >
              {targetScope === "system" ? "系统文件" : "个人文件"}
            </Badge>
            <span className="text-muted-foreground ml-2 text-sm">
              {targetFolderLabel}
            </span>
          </div>

          {/* Doc type selector */}
          <div>
            <strong className="text-sm">文件类型：</strong>
            <div className="inline-flex border rounded-lg overflow-hidden ml-2">
              <button
                type="button"
                className={cn(
                  "px-3 py-1.5 text-sm transition-colors",
                  docType === "other"
                    ? "bg-primary text-primary-foreground"
                    : "bg-background hover:bg-muted"
                )}
                onClick={() => setDocType("other")}
                disabled={uploading}
              >
                通用文件
              </button>
              <button
                type="button"
                className={cn(
                  "px-3 py-1.5 text-sm border-l transition-colors",
                  docType === "paper"
                    ? "bg-primary text-primary-foreground"
                    : "bg-background hover:bg-muted"
                )}
                onClick={() => setDocType("paper")}
                disabled={uploading}
              >
                医疗文献
              </button>
            </div>
          </div>

          {/* Upload buttons */}
          <div className="flex gap-2">
            <Button
              variant="outline"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
            >
              <Upload className="mr-2 h-4 w-4" />
              选择文件
            </Button>
            <Button
              variant="outline"
              onClick={() => folderInputRef.current?.click()}
              disabled={uploading}
            >
              <FolderOpen className="mr-2 h-4 w-4" />
              选择文件夹
            </Button>
          </div>

          {/* Hidden file inputs */}
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".pdf,.doc,.docx,.rtf,.txt,.md,.csv,.tsv,.xlsx,.xls,.png,.jpg,.jpeg,.bmp,.tif,.tiff"
            style={{ display: "none" }}
            onChange={handleFileSelect}
          />
          <input
            ref={folderInputRef}
            type="file"
            // @ts-expect-error webkitdirectory is not in standard types
            webkitdirectory=""
            multiple
            style={{ display: "none" }}
            onChange={handleFolderSelect}
          />

          {/* Upload progress */}
          {uploading && (
            <div>
              <div className="flex justify-between text-sm text-muted-foreground mb-1">
                <span>上传进度</span>
                <span>{progress.done} / {progress.total}</span>
              </div>
              <div className="h-2 bg-muted rounded-full overflow-hidden">
                <div
                  className="h-full bg-primary transition-all"
                  style={{ width: `${progressPercent}%` }}
                />
              </div>
            </div>
          )}

          {/* Results */}
          {result && (
            <div className="max-h-[300px] overflow-auto">
              <div className="flex flex-wrap gap-1 mb-2">
                <Badge variant="secondary" className="border-green-200 bg-green-50 text-green-700">
                  成功 {result.summary.uploaded}
                </Badge>
                {result.summary.skipped_duplicate > 0 && (
                  <Badge variant="secondary" className="border-orange-200 bg-orange-50 text-orange-700">
                    重复跳过 {result.summary.skipped_duplicate}
                  </Badge>
                )}
                {result.summary.skipped_unsupported > 0 && (
                  <Badge variant="secondary">
                    不支持 {result.summary.skipped_unsupported}
                  </Badge>
                )}
                {result.summary.failed > 0 && (
                  <Badge variant="secondary" className="border-red-200 bg-red-50 text-red-700">
                    失败 {result.summary.failed}
                  </Badge>
                )}
              </div>

              {allFilesRef.current.length > 0 && (
                <div className="mb-2">
                  <strong className="text-sm">成功文件：</strong>
                  {allFilesRef.current.map((f, i) => (
                    <div key={i} className="text-xs text-green-600">
                      {f._relative_path || f.original_name}
                    </div>
                  ))}
                </div>
              )}

              {result.skipped.length > 0 && (
                <div className="mb-2">
                  <strong className="text-sm">跳过文件：</strong>
                  {result.skipped.map((s, i) => (
                    <div key={i} className="text-xs text-muted-foreground">
                      {s.relative_path || s.original_name} — {s.reason === "skipped_duplicate" ? "重复" : s.reason === "skipped_unsupported" ? "不支持" : "空文件"}
                    </div>
                  ))}
                </div>
              )}

              {result.failed.length > 0 && (
                <div>
                  <strong className="text-sm">失败文件：</strong>
                  {result.failed.map((f, i) => (
                    <div key={i} className="text-xs text-red-600">
                      {f.relative_path || f.original_name} — {f.reason}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
