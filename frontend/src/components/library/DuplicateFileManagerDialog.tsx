"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Archive, Files, Loader2, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  archiveLibraryDuplicateGroups,
  listLibraryDuplicateGroups,
} from "@/lib/api";
import type {
  LibraryDuplicateFile,
  LibraryDuplicateGroup,
} from "@/lib/api";

type DuplicateFileManagerDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onFilesArchived: () => void;
};

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(iso: string): string {
  if (!iso) return "-";
  const value = new Date(iso);
  return value.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function getSourceLabel(sourceChannel: string): string {
  switch (sourceChannel) {
    case "legacy":
      return "测试上传";
    case "library_upload":
      return "资料库上传";
    case "kb_submission":
      return "知识库申请";
    case "kb_upload":
      return "知识库导入";
    default:
      return sourceChannel;
  }
}

function renderReferenceSummary(file: LibraryDuplicateFile): string {
  if (!file.reference_count) {
    return "无引用";
  }
  const parts: string[] = [];
  if (file.skill_count) parts.push(`技能 ${file.skill_count}`);
  if (file.chat_count) parts.push(`对话 ${file.chat_count}`);
  if (file.review_count) parts.push(`分析 ${file.review_count}`);
  return `引用 ${parts.join(" / ")}`;
}

export default function DuplicateFileManagerDialog({
  open,
  onOpenChange,
  onFilesArchived,
}: DuplicateFileManagerDialogProps) {
  const [groups, setGroups] = useState<LibraryDuplicateGroup[]>([]);
  const [loading, setLoading] = useState(false);
  const [actionTarget, setActionTarget] = useState<string | null>(null);

  const totalDuplicateExtras = useMemo(
    () => groups.reduce((sum, group) => sum + group.duplicate_extra_count, 0),
    [groups],
  );

  const loadGroups = useCallback(async () => {
    setLoading(true);
    try {
      const response = await listLibraryDuplicateGroups();
      setGroups(response.groups);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载重复文件失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    void loadGroups();
  }, [open, loadGroups]);

  async function handleArchive(fileSha256?: string) {
    const target = fileSha256 ?? "__all__";
    setActionTarget(target);
    try {
      const result = await archiveLibraryDuplicateGroups(
        fileSha256 ? { file_sha256: fileSha256 } : undefined,
      );
      if (!result.archived_count) {
        toast.success("当前没有需要清理的重复文件");
      } else {
        toast.success(
          fileSha256
            ? `已归档 ${result.archived_count} 份重复文件`
            : `已批量归档 ${result.archived_count} 份重复文件`,
        );
      }
      await loadGroups();
      if (result.archived_count > 0) {
        onFilesArchived();
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "清理重复文件失败");
    } finally {
      setActionTarget(null);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="duplicate-file-manager-dialog"
        className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(780px,88vh)] sm:w-[92vw] sm:!max-w-[1100px]"
      >
        <DialogHeader className="shrink-0 border-b border-border px-5 py-3.5 pr-14 text-left sm:pr-16">
          <div className="flex flex-col gap-3 pr-2 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0">
              <DialogTitle>重复文件管理</DialogTitle>
              <DialogDescription className="mt-1">
                这里会把资料库里同一 SHA 的个人文件合并视图展示出来。清理时会保留建议版本，其余重复项改为归档，历史引用不会断开。
              </DialogDescription>
            </div>
            <Badge variant="outline" className="shrink-0 text-xs">
              {groups.length ? `${groups.length} 组` : "0 组"}
            </Badge>
          </div>
        </DialogHeader>

        <div className="flex shrink-0 flex-col gap-3 border-b border-border bg-muted/20 px-5 py-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="min-w-0">
            <div className="text-sm font-medium text-foreground">
              当前检测到 {groups.length} 组重复文件，待清理 {totalDuplicateExtras} 份
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              默认文件列表只显示活跃文件。归档后的重复项不会再占据主列表空间，但仍保留原始引用可追溯。
            </p>
          </div>
          <div className="flex min-w-0 flex-wrap items-center gap-2 lg:justify-end">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={loading}
              onClick={() => void loadGroups()}
            >
              {loading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <RefreshCw className="mr-2 h-4 w-4" />}
              刷新
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={loading || groups.length === 0 || actionTarget === "__all__"}
              onClick={() => void handleArchive()}
            >
              {actionTarget === "__all__" ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              ) : (
                <Archive className="mr-2 h-4 w-4" />
              )}
              一键清理全部
            </Button>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-hidden">
          {loading ? (
            <div className="flex h-full items-center justify-center">
              <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
            </div>
          ) : groups.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-full bg-muted text-muted-foreground">
                <Files className="h-5 w-5" />
              </div>
              <div>
                <div className="text-sm font-medium text-foreground">当前没有需要处理的重复文件</div>
                <p className="mt-1 text-xs text-muted-foreground">
                  现在同一份文件再次上传时已经会复用已有记录。这里主要用于清理历史上留下的重复项。
                </p>
              </div>
            </div>
          ) : (
            <ScrollArea className="h-full">
              <div className="space-y-4 px-5 py-4">
                {groups.map((group) => (
                  <section
                    key={group.file_sha256}
                    className="rounded-lg border border-border bg-card/95 shadow-sm"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-4 py-3">
                      <div className="min-w-0">
                        <div className="truncate text-sm font-semibold text-foreground" title={group.display_name}>
                          {group.display_name}
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                          <span>重复 {group.duplicate_count} 份</span>
                          <span>待清理 {group.duplicate_extra_count} 份</span>
                          <span>SHA {group.sha_preview}</span>
                          <span>最近上传 {formatDate(group.latest_created_at)}</span>
                        </div>
                      </div>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={actionTarget === group.file_sha256}
                        onClick={() => void handleArchive(group.file_sha256)}
                      >
                        {actionTarget === group.file_sha256 ? (
                          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                        ) : (
                          <Archive className="mr-2 h-4 w-4" />
                        )}
                        清理这一组
                      </Button>
                    </div>

                    <div className="divide-y divide-border">
                      {group.files.map((file) => (
                        <div
                          key={file.file_id}
                          className="flex flex-col gap-3 px-4 py-3 lg:flex-row lg:items-center lg:justify-between"
                        >
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <div className="truncate text-sm font-medium text-foreground" title={file.original_name}>
                                {file.original_name}
                              </div>
                              {file.recommended_keep ? (
                                <Badge variant="default" className="h-5 px-1.5 py-0 text-[10px]">
                                  建议保留
                                </Badge>
                              ) : null}
                              {file.is_searchable ? (
                                <Badge variant="outline" className="h-5 border-success-border bg-success-bg px-1.5 py-0 text-[10px] text-success-fg">
                                  可检索
                                </Badge>
                              ) : null}
                              {file.stored_file_exists === false ? (
                                <Badge variant="outline" className="h-5 border-warning-border bg-warning-bg px-1.5 py-0 text-[10px] text-warning-fg">
                                  本地文件缺失
                                </Badge>
                              ) : null}
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                              <span>{getSourceLabel(file.source_channel)}</span>
                              <span>{file.folder_name || "根目录"}</span>
                              <span>{formatBytes(file.file_size_bytes)}</span>
                              <span>{formatDate(file.created_at)}</span>
                              <span>{renderReferenceSummary(file)}</span>
                            </div>
                          </div>
                          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                            {file.doc_id ? (
                              <Badge variant="secondary" className="h-5 px-1.5 py-0 text-[10px]">
                                doc 已关联
                              </Badge>
                            ) : null}
                            {file.index_status ? (
                              <Badge variant="outline" className="h-5 px-1.5 py-0 text-[10px]">
                                索引 {file.index_status}
                              </Badge>
                            ) : null}
                            <span className="font-mono text-[11px] text-muted-foreground">
                              {file.file_id.slice(0, 8)}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  </section>
                ))}
              </div>
            </ScrollArea>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
