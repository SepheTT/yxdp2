"use client";

import { useCallback, useEffect, useRef, useState, type MutableRefObject } from "react";
import { Button, Modal, Radio, Space, Tag, message, Progress } from "antd";
import { Upload, FolderOpen } from "lucide-react";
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
  const [messageApi, contextHolder] = message.useMessage();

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
        messageApi.error(`单批最多 ${MAX_FILES} 个文件`);
        return;
      }
      const totalSize = files.reduce((s, f) => s + f.size, 0);
      if (totalSize > MAX_TOTAL_BYTES) {
        messageApi.error(`总大小不能超过 200MB`);
        return;
      }
      const oversize = files.find((f) => f.size > MAX_FILE_BYTES);
      if (oversize) {
        messageApi.error(`文件 ${oversize.name} 超过 100MB 限制`);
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
          messageApi.success(`成功上传 ${allFiles.length} 个文件`);
          onUploadComplete();
        } else if (allSkipped.length > 0) {
          messageApi.info("所有文件已跳过（重复或不支持）");
        } else {
          messageApi.error("上传失败");
        }
      } catch (err: unknown) {
        messageApi.error(err instanceof Error ? err.message : "上传失败");
      } finally {
        setUploading(false);
      }
    },
    [targetScope, targetFolderId, docType, messageApi, onUploadComplete]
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

  return (
    <Modal
      title="上传文件"
      open={open}
      onCancel={handleClose}
      footer={null}
      width={520}
      destroyOnClose
    >
      {contextHolder}

      <Space direction="vertical" size="middle" style={{ width: "100%" }}>
        {/* Target info */}
        <div>
          <strong>上传目标：</strong>
          <Tag color={targetScope === "system" ? "blue" : "green"}>
            {targetScope === "system" ? "系统文件" : "个人文件"}
          </Tag>
          <span style={{ color: "var(--text-secondary)", marginLeft: 8 }}>
            {targetFolderLabel}
          </span>
        </div>

        {/* Doc type selector */}
        <div>
          <strong>文件类型：</strong>
          <Radio.Group
            value={docType}
            onChange={(e) => setDocType(e.target.value)}
            disabled={uploading}
          >
            <Radio.Button value="other">通用文件</Radio.Button>
            <Radio.Button value="paper">医疗文献</Radio.Button>
          </Radio.Group>
        </div>

        {/* Upload buttons */}
        <Space>
          <Button
            icon={<Upload className="w-4 h-4" />}
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
          >
            选择文件
          </Button>
          <Button
            icon={<FolderOpen className="w-4 h-4" />}
            onClick={() => folderInputRef.current?.click()}
            disabled={uploading}
          >
            选择文件夹
          </Button>
        </Space>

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
            <Progress
              percent={Math.round((progress.done / Math.max(progress.total, 1)) * 100)}
              format={() => `${progress.done} / ${progress.total}`}
            />
          </div>
        )}

        {/* Results */}
        {result && (
          <div style={{ maxHeight: 300, overflow: "auto" }}>
            <div style={{ marginBottom: 8 }}>
              <Tag color="green">成功 {result.summary.uploaded}</Tag>
              {result.summary.skipped_duplicate > 0 && (
                <Tag color="orange">重复跳过 {result.summary.skipped_duplicate}</Tag>
              )}
              {result.summary.skipped_unsupported > 0 && (
                <Tag color="default">不支持 {result.summary.skipped_unsupported}</Tag>
              )}
              {result.summary.failed > 0 && (
                <Tag color="red">失败 {result.summary.failed}</Tag>
              )}
            </div>

            {allFilesRef.current.length > 0 && (
              <div style={{ marginBottom: 8 }}>
                <strong>成功文件：</strong>
                {allFilesRef.current.map((f, i) => (
                  <div key={i} style={{ fontSize: 12, color: "#52c41a" }}>
                    {f._relative_path || f.original_name}
                  </div>
                ))}
              </div>
            )}

            {result.skipped.length > 0 && (
              <div style={{ marginBottom: 8 }}>
                <strong>跳过文件：</strong>
                {result.skipped.map((s, i) => (
                  <div key={i} style={{ fontSize: 12, color: "#888" }}>
                    {s.relative_path || s.original_name} — {s.reason === "skipped_duplicate" ? "重复" : s.reason === "skipped_unsupported" ? "不支持" : "空文件"}
                  </div>
                ))}
              </div>
            )}

            {result.failed.length > 0 && (
              <div>
                <strong>失败文件：</strong>
                {result.failed.map((f, i) => (
                  <div key={i} style={{ fontSize: 12, color: "red" }}>
                    {f.relative_path || f.original_name} — {f.reason}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </Space>
    </Modal>
  );
}
