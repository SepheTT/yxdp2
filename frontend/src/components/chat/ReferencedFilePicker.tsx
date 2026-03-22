"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { listLibraryFilesForChat } from "@/lib/api";
import type { LibraryFile } from "@/lib/api";

type ReferencedFilePickerProps = {
  open: boolean;
  onClose: () => void;
  onSelect: (file: LibraryFile) => void;
  /** file_ids already referenced — shown as disabled */
  alreadyReferencedIds: Set<string>;
};

export function ReferencedFilePicker({
  open,
  onClose,
  onSelect,
  alreadyReferencedIds,
}: ReferencedFilePickerProps) {
  const [files, setFiles] = useState<LibraryFile[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [searchInput, setSearchInput] = useState("");

  const loadFiles = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const res = await listLibraryFilesForChat({
        q: search || undefined,
        page,
        page_size: 20,
      });
      setFiles(res.items);
      setTotal(res.total);
    } catch (err) {
      setFiles([]);
      setTotal(0);
      setLoadError(err instanceof Error ? err.message : "加载文件列表失败");
    } finally {
      setLoading(false);
    }
  }, [search, page]);

  useEffect(() => {
    if (open) {
      void loadFiles();
    }
  }, [open, loadFiles]);

  // Reset on open
  useEffect(() => {
    if (open) {
      setPage(1);
      setSearch("");
      setSearchInput("");
    }
  }, [open]);

  function handleSearch() {
    setPage(1);
    setSearch(searchInput);
  }

  const totalPages = Math.ceil(total / 20);

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-w-xl max-h-[80vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>引用资料文件</DialogTitle>
        </DialogHeader>

        {/* Search */}
        <div className="flex gap-2 mt-1">
          <div className="relative flex-1">
            <svg
              className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={2}
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <circle cx="11" cy="11" r="8" />
              <line x1="21" y1="21" x2="16.65" y2="16.65" />
            </svg>
            <input
              aria-label="搜索文件"
              className="w-full rounded-md border border-border pl-8 pr-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
              placeholder="搜索文件名..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleSearch()}
            />
          </div>
          <Button size="sm" variant="outline" onClick={handleSearch}>
            搜索
          </Button>
        </div>

        {/* File list */}
        <div className="flex-1 overflow-y-auto mt-2 -mx-1">
          {loading ? (
            <div className="flex items-center justify-center py-12">
              <span className="animate-spin text-muted-foreground">⏳</span>
            </div>
          ) : loadError ? (
            <div className="text-center py-12 space-y-2" role="alert">
              <p className="text-sm text-danger-fg">{loadError}</p>
              <Button
                size="sm"
                variant="outline"
                onClick={() => void loadFiles()}
              >
                重试
              </Button>
            </div>
          ) : files.length === 0 ? (
            <p className="text-center text-sm text-muted-foreground py-12">
              {search ? "未找到匹配文件" : "暂无可用文件"}
            </p>
          ) : (
            <div className="space-y-1 px-1">
              {files.map((file) => {
                const alreadyRef = alreadyReferencedIds.has(file.file_id);

                return (
                  <button
                    key={file.file_id}
                    className={`w-full text-left px-3 py-2.5 rounded-md text-sm transition-colors ${
                      alreadyRef
                        ? "opacity-50 cursor-not-allowed bg-muted"
                        : "hover:bg-muted cursor-pointer"
                    }`}
                    disabled={alreadyRef}
                    onClick={() => onSelect(file)}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium">
                        {file.original_name}
                      </span>
                      <div className="flex items-center gap-1.5 flex-shrink-0">
                        {file.visibility_scope === "system" ? (
                          <Badge
                            variant="secondary"
                            className="text-[10px] px-1.5 py-0"
                          >
                            系统
                          </Badge>
                        ) : (
                          <Badge
                            variant="outline"
                            className="text-[10px] px-1.5 py-0"
                          >
                            个人
                          </Badge>
                        )}
                        {file.is_searchable ? (
                          <Badge
                            variant="outline"
                            className="text-[10px] px-1.5 py-0 text-success-fg border-success-border"
                          >
                            可检索
                          </Badge>
                        ) : (
                          <Badge
                            variant="outline"
                            className="text-[10px] px-1.5 py-0 text-warning-fg border-warning-border"
                          >
                            临时回退
                          </Badge>
                        )}
                        {alreadyRef && (
                          <Badge
                            variant="outline"
                            className="text-[10px] px-1.5 py-0 text-info-fg border-info-border"
                          >
                            已引用
                          </Badge>
                        )}
                      </div>
                    </div>
                    {!file.is_searchable && !alreadyRef && (
                      <p className="text-[11px] text-warning-fg mt-0.5">
                        文件尚未完成索引，将以临时方式注入上下文
                      </p>
                    )}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Pagination */}
        {totalPages > 1 && (
          <div className="flex items-center justify-between pt-2 border-t border-border text-xs text-muted-foreground">
            <span>
              共 {total} 个文件，第 {page}/{totalPages} 页
            </span>
            <div className="flex gap-1">
              <Button
                size="sm"
                variant="ghost"
                disabled={page <= 1}
                onClick={() => setPage((p) => p - 1)}
              >
                上一页
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                下一页
              </Button>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
