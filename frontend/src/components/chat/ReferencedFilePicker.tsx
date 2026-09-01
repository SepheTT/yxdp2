"use client";

import { useEffect, useState } from "react";
import { Loader2, Search } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { getFeatureFlags, listLibraryFiles } from "@/lib/api";
import type { LibraryFile, LibraryFileCategory } from "@/lib/api";
import FolderNav from "@/components/skill-editor/FolderNav";

type ReferencedFilePickerProps = {
  open: boolean;
  onClose: () => void;
  onConfirm: (files: LibraryFile[]) => void;
  alreadyReferencedIds: Set<string>;
  initialSelectedFiles?: LibraryFile[];
  selectableFileIds?: Set<string>;
  maxSelected?: number;
  selectionNotice?: string;
  unavailableSelectionCount?: number;
  requireSearchableDocument?: boolean;
  title?: string;
  description?: string;
  confirmLabel?: string;
};

const PAGE_SIZE = 24;
const EMPTY_INITIAL_SELECTED_FILES: LibraryFile[] = [];
type PickerCategory = "all" | Extract<LibraryFileCategory, "my_files" | "system_knowledge_base">;

export function ReferencedFilePicker({
  open,
  onClose,
  onConfirm,
  alreadyReferencedIds,
  initialSelectedFiles = EMPTY_INITIAL_SELECTED_FILES,
  selectableFileIds,
  maxSelected,
  selectionNotice,
  unavailableSelectionCount = 0,
  requireSearchableDocument = false,
  title = "引用资料",
  description = "当前弹窗会直接读取资料库文件。你可以按目录浏览、搜索并一次勾选多个文件后统一引用。",
  confirmLabel = "确认引用",
}: ReferencedFilePickerProps) {
  const [selectedFiles, setSelectedFiles] = useState<Map<string, LibraryFile>>(new Map());
  const [scope, setScope] = useState<string | null>(null);
  const [folderId, setFolderId] = useState<string | null>(null);
  const [category, setCategory] = useState<PickerCategory>("all");
  const [systemKbEnabled, setSystemKbEnabled] = useState(false);
  const [searchText, setSearchText] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [page, setPage] = useState(1);
  const [reloadKey, setReloadKey] = useState(0);

  const [files, setFiles] = useState<LibraryFile[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  useEffect(() => {
    if (!open) return;
    setSelectedFiles(new Map(initialSelectedFiles.map((file) => [file.file_id, file])));
    setCategory("all");
    setScope(null);
    setFolderId(null);
    setSearchText("");
    setSearchInput("");
    setPage(1);
  }, [initialSelectedFiles, open]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    void getFeatureFlags()
      .then((flags) => {
        if (!cancelled) setSystemKbEnabled(Boolean(flags.system_kb_tab));
      })
      .catch(() => {
        if (!cancelled) setSystemKbEnabled(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!systemKbEnabled && category === "system_knowledge_base") {
      setCategory("all");
      setScope(null);
      setFolderId(null);
      setPage(1);
    }
  }, [category, systemKbEnabled]);

  useEffect(() => {
    if (!open) return;

    let cancelled = false;

    async function run() {
      setLoading(true);
      setLoadError(null);
      try {
        const effectiveScope = category === "system_knowledge_base"
          ? "system"
          : category === "my_files"
            ? "user"
            : scope;
        const res = await listLibraryFiles({
          category: category === "all" ? undefined : category,
          scope: effectiveScope as "system" | "user" | undefined,
          folder_id: folderId ?? undefined,
          q: searchText || undefined,
          lifecycle_status: "active",
          storage_status: "usable",
          page,
          page_size: PAGE_SIZE,
        });
        if (cancelled) return;
        setFiles(res.items);
        setTotal(res.total);
      } catch (err) {
        if (cancelled) return;
        setFiles([]);
        setTotal(0);
        setLoadError(err instanceof Error ? err.message : "加载资料库文件失败");
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    void run();
    return () => {
      cancelled = true;
    };
  }, [open, category, scope, folderId, searchText, page, reloadKey]);

  function handleCategoryChange(nextCategory: PickerCategory) {
    setCategory(nextCategory);
    setFolderId(null);
    setScope(
      nextCategory === "system_knowledge_base"
        ? "system"
        : nextCategory === "my_files"
          ? "user"
          : null,
    );
    setPage(1);
  }

  function handleFolderSelect(nextFolderId: string | null, nextScope: string | null) {
    setFolderId(nextFolderId);
    setScope(nextScope);
    setPage(1);
  }

  function handleSearch() {
    setPage(1);
    setSearchText(searchInput.trim());
  }

  function handleToggleFile(file: LibraryFile) {
    if (alreadyReferencedIds.has(file.file_id)) return;
    if (selectableFileIds && !selectableFileIds.has(file.file_id)) return;
    // Block selecting files whose local original has already been flagged
    // missing — the chat runtime will hard-fail on send anyway.
    if (file.storage_status === "missing") return;
    if (requireSearchableDocument && (!file.doc_id || !file.is_searchable)) return;
    setSelectedFiles((prev) => {
      const next = new Map(prev);
      if (next.has(file.file_id)) {
        next.delete(file.file_id);
      } else {
        if (maxSelected !== undefined && next.size >= maxSelected) return prev;
        next.set(file.file_id, file);
      }
      return next;
    });
  }

  function handleConfirm() {
    onConfirm(Array.from(selectedFiles.values()));
  }

  function handleRemoveSelected(fileId: string) {
    setSelectedFiles((prev) => {
      const next = new Map(prev);
      next.delete(fileId);
      return next;
    });
  }

  function renderStatus(file: LibraryFile) {
    if (file.storage_status === "missing") {
      return (
        <Badge
          variant="outline"
          className="border-destructive bg-danger-bg px-1.5 py-0 text-[10px] text-destructive"
          title="该文件的本地原件已丢失，引用后后端会拒绝执行"
        >
          已丢失
        </Badge>
      );
    }
    if (file.is_searchable) {
      return (
        <Badge
          variant="outline"
          className="border-success-border bg-success-bg px-1.5 py-0 text-[10px] text-success-fg"
        >
          可检索
        </Badge>
      );
    }
    if (file.index_status === "pending" || file.index_status === "running") {
      return (
        <Badge
          variant="outline"
          className="border-warning-border bg-warning-bg px-1.5 py-0 text-[10px] text-warning-fg"
        >
          处理中
        </Badge>
      );
    }
    return (
      <Badge
        variant="outline"
        className="border-warning-border bg-warning-bg px-1.5 py-0 text-[10px] text-warning-fg"
      >
        临时回退
      </Badge>
    );
  }

  const selectedValues = Array.from(selectedFiles.values());
  const locationLabel = folderId
    ? "当前目录"
    : category === "system_knowledge_base"
      ? "系统知识库"
      : category === "my_files"
        ? "我的文件"
    : scope === "system"
      ? "系统文件"
      : scope === "user"
        ? "个人文件"
        : "全部资料库";
  const folderMode = category === "system_knowledge_base"
    ? "system_kb"
    : category === "my_files"
      ? "user_only"
      : "all";

  return (
    <Dialog open={open} onOpenChange={(value) => !value && onClose()}>
      <DialogContent className="!flex h-[min(86vh,760px)] w-[calc(100vw-2rem)] max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:w-[92vw] sm:max-w-[1120px]">
        <DialogHeader className="shrink-0 border-b border-border px-5 py-4 pr-14 text-left sm:pr-16">
          <div className="flex items-start justify-between gap-4 pr-2">
            <div className="min-w-0">
              <DialogTitle>{title}</DialogTitle>
              <DialogDescription className="mt-1">
                {description}
              </DialogDescription>
              {selectionNotice ? (
                <p className="mt-2 text-xs leading-5 text-warning-fg" data-testid="kb-scope-selection-notice">
                  {selectionNotice}
                </p>
              ) : null}
              {unavailableSelectionCount > 0 ? (
                <p className="mt-1 text-xs leading-5 text-destructive" data-testid="kb-scope-unavailable-notice">
                  原范围中有{unavailableSelectionCount}份文档当前不可用，未确认新范围前不会发送请求。
                </p>
              ) : null}
            </div>
            <Badge variant="outline" className="shrink-0 text-xs">
              已选 {selectedFiles.size}
            </Badge>
          </div>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 overflow-hidden">
          <aside className="flex w-[250px] shrink-0 flex-col border-r border-border bg-muted/20">
            <div className="border-b border-border px-4 py-3">
              <div className="text-sm font-semibold text-foreground">资料库目录</div>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">
                按分类和文件夹层级浏览。
              </p>
            </div>
            <div className="min-h-0 flex-1 overflow-y-scroll px-2 py-2">
              <FolderNav
                onSelect={handleFolderSelect}
                selectedFolderId={folderId}
                selectedScope={scope}
                mode={folderMode}
              />
            </div>
          </aside>

          <section className="flex min-w-0 flex-1 flex-col overflow-hidden">
            <div className="flex h-[53px] shrink-0 flex-nowrap items-center gap-2 overflow-x-auto border-b border-border px-4 py-2">
              {([
                ["all", "全部"],
                ["my_files", "我的文件"],
                ...(systemKbEnabled ? [["system_knowledge_base", "系统知识库"]] as const : []),
              ] as const).map(([value, label]) => (
                <Button
                  key={value}
                  type="button"
                  size="sm"
                  variant={category === value ? "default" : "outline"}
                  onClick={() => handleCategoryChange(value)}
                >
                  {label}
                </Button>
              ))}
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border px-4 py-3">
              <div className="relative min-w-[240px] flex-1">
                <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input
                  aria-label="搜索资料库文件"
                  className="pl-8"
                  placeholder="搜索文件名..."
                  value={searchInput}
                  onChange={(event) => setSearchInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      handleSearch();
                    }
                  }}
                />
              </div>
              <Button size="sm" variant="outline" onClick={handleSearch}>
                搜索
              </Button>
              {searchText ? (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setSearchInput("");
                    setSearchText("");
                    setPage(1);
                  }}
                >
                  清空
                </Button>
              ) : null}
            </div>

            <div className="flex shrink-0 items-center justify-between border-b border-border px-4 py-2 text-xs text-muted-foreground">
              <span>
                {locationLabel} · 共 {total} 个文件
              </span>
              <span>已引用的文件会保留禁用状态</span>
            </div>

            <div className="min-h-0 flex-1 overflow-y-scroll">
              {loading ? (
                <div className="flex h-full items-center justify-center">
                  <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
                </div>
              ) : loadError ? (
                <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
                  <p className="text-sm text-danger-fg">{loadError}</p>
                  <Button size="sm" variant="outline" onClick={() => setReloadKey((value) => value + 1)}>
                    重试
                  </Button>
                </div>
              ) : files.length === 0 ? (
                <div className="flex h-full items-center justify-center px-6 text-center text-sm text-muted-foreground">
                  {searchText ? "当前筛选下没有匹配文件" : "当前目录下暂无可引用文件"}
                </div>
              ) : (
                <div className="divide-y divide-border">
                  {files.map((file) => {
                    const isSelected = selectedFiles.has(file.file_id);
                    const isAlreadyReferenced = alreadyReferencedIds.has(file.file_id);
                    const isMissing = file.storage_status === "missing";
                    const outsideAllowedScope = Boolean(
                      selectableFileIds && !selectableFileIds.has(file.file_id),
                    );
                    const selectionAtLimit = Boolean(
                      maxSelected !== undefined
                      && selectedFiles.size >= maxSelected
                      && !isSelected,
                    );
                    const missingSearchIdentity = Boolean(
                      requireSearchableDocument && (!file.doc_id || !file.is_searchable),
                    );
                    const disabled = isAlreadyReferenced
                      || isMissing
                      || outsideAllowedScope
                      || selectionAtLimit
                      || missingSearchIdentity;

                    return (
                      <button
                        key={file.file_id}
                        type="button"
                        disabled={disabled}
                        onClick={() => handleToggleFile(file)}
                        className={`w-full px-4 py-3 text-left transition-colors ${
                          disabled
                            ? "cursor-not-allowed bg-muted/40 opacity-60"
                            : isSelected
                              ? "bg-info-bg hover:bg-info-bg"
                              : "hover:bg-muted/40"
                        }`}
                      >
                        <div className="flex items-start gap-3">
                          <span
                            className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border text-[10px] ${
                              isSelected
                                ? "border-primary bg-primary text-primary-foreground"
                                : "border-border bg-background text-transparent"
                            }`}
                          >
                            ✓
                          </span>

                          <div className="min-w-0 flex-1">
                            <div className="flex items-start justify-between gap-3">
                              <div className="min-w-0">
                                <div className="truncate text-sm font-medium text-foreground">
                                  {file.original_name}
                                </div>
                                {!file.is_searchable && !disabled ? (
                                  <p className="mt-1 text-xs text-warning-fg">
                                    文件尚未完成索引，引用后会以临时上下文方式参与对话。
                                  </p>
                                ) : null}
                              </div>

                              <div className="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
                                <Badge variant={file.visibility_scope === "system" ? "secondary" : "outline"} className="px-1.5 py-0 text-[10px]">
                                  {file.visibility_scope === "system" ? "系统" : "个人"}
                                </Badge>
                                {renderStatus(file)}
                                {isAlreadyReferenced ? (
                                  <Badge variant="outline" className="border-info-border px-1.5 py-0 text-[10px] text-info-fg">
                                    已引用
                                  </Badge>
                                ) : null}
                              </div>
                            </div>
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="flex h-[53px] shrink-0 items-center justify-between border-t border-border px-4 py-2 text-xs text-muted-foreground">
              <span>
                第 {page}/{totalPages} 页
              </span>
              <div className="flex items-center gap-1">
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={page <= 1}
                  onClick={() => setPage((value) => value - 1)}
                >
                  上一页
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={page >= totalPages}
                  onClick={() => setPage((value) => value + 1)}
                >
                  下一页
                </Button>
              </div>
            </div>
          </section>
        </div>

        <div className="flex shrink-0 items-center gap-3 border-t border-border bg-muted/20 px-5 py-3">
          <div className="min-w-0 flex-1">
            <div className="text-xs text-muted-foreground">
              已选择 {selectedFiles.size} 个文件
              {maxSelected !== undefined ? `（最多${maxSelected}个）` : ""}
            </div>
            {maxSelected !== undefined && selectedFiles.size > maxSelected ? (
              <div className="mt-1 text-xs text-destructive" data-testid="kb-scope-over-limit">
                请再移除{selectedFiles.size - maxSelected}份文档后确认。
              </div>
            ) : null}
            <div className="mt-1 flex flex-wrap gap-1.5">
              {selectedValues.length > 0 ? (
                selectedValues.map((file) => (
                  <Badge key={file.file_id} variant="secondary" className="max-w-[220px] gap-1 pr-1 text-xs">
                    <span className="truncate">{file.original_name}</span>
                    <button
                      type="button"
                      className="ml-0.5 rounded-full px-1 text-[11px] hover:bg-background"
                      onClick={() => handleRemoveSelected(file.file_id)}
                      aria-label={`移除 ${file.original_name}`}
                    >
                      ×
                    </button>
                  </Badge>
                ))
              ) : (
                <span className="text-xs text-muted-foreground">还没有勾选文件</span>
              )}
            </div>
          </div>
          <Button variant="outline" onClick={onClose}>
            取消
          </Button>
          <Button
            disabled={
              selectedFiles.size === 0
              || (maxSelected !== undefined && selectedFiles.size > maxSelected)
            }
            onClick={handleConfirm}
          >
            {confirmLabel}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
