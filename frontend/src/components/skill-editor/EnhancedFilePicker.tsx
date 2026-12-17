"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Loader2, Search, Upload, X } from "lucide-react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { getFeatureFlags, getLibraryFile, listLibraryFiles } from "@/lib/api";
import type { LibraryFile, LibraryFileCategory } from "@/lib/api";
import {
  availabilityBadge,
  canQueryDocument,
  resolveAvailabilityState,
  warningMessages,
} from "@/lib/document-availability";
import FolderNav from "./FolderNav";

export type FileRole = "reference" | "data_source" | "sample";

export type SelectedFileWithRole = {
  file: LibraryFile;
  role: FileRole;
};

export const ROLE_LABELS: Record<FileRole, string> = {
  reference: "参考依据",
  data_source: "数据源",
  sample: "格式样例",
};

const ROLE_OPTIONS: { value: FileRole; label: string; hint: string }[] = [
  { value: "reference", label: "参考依据", hint: "知识库检索" },
  { value: "data_source", label: "数据源", hint: "CSV/XLSX 建表" },
  { value: "sample", label: "格式样例", hint: "输出格式参考" },
];

type EnhancedFilePickerProps = {
  /** Authoring/binding references use the server's formal-document filter. */
  referenceDocumentsOnly?: boolean;
  /** Only files the server's authoring resource binding accepts (same predicate, server-side). */
  authoringBindableOnly?: boolean;
  /** Basis picker: hide failed ingests and missing files, and offer select-all for the current page. */
  retrievalBinding?: boolean;
  open: boolean;
  onClose: () => void;
  onConfirm: (files: SelectedFileWithRole[]) => void;
  /** Already attached file IDs — shown as disabled, counted toward limit */
  excludeFileIds?: Set<string>;
  /** Max total files (including exclude), default 8 */
  maxFiles?: number;
  /** Preselect these authorized files, including files outside the current page. */
  initialFileIds?: string[];
  selectAsInput?: boolean;
  selectionIssue?: (file: LibraryFile) => string;
};

const DEFAULT_MAX_FILES = 8;
const PAGE_SIZE = 20;
const POLL_INTERVAL_MS = 5000;
const SCOPE_LABELS: Record<LibraryFile["visibility_scope"], string> = {
  system: "系统",
  shared: "共享",
  user: "个人",
};
type PickerCategory = "all" | Extract<LibraryFileCategory, "my_files" | "system_knowledge_base">;

export default function EnhancedFilePicker({
  open,
  onClose,
  onConfirm,
  excludeFileIds = new Set(),
  maxFiles = DEFAULT_MAX_FILES,
  referenceDocumentsOnly = false,
  authoringBindableOnly = false,
  retrievalBinding = false,
  initialFileIds = [],
  selectAsInput = false,
  selectionIssue,
}: EnhancedFilePickerProps) {
  // ── Selection state (persists across pages/folders) ──
  const [selectedFiles, setSelectedFiles] = useState<Map<string, SelectedFileWithRole>>(new Map());
  const [seeding, setSeeding] = useState(false);
  const [seedError, setSeedError] = useState('');

  // ── Navigation state ──
  const [scope, setScope] = useState<string | null>(null);
  const [folderId, setFolderId] = useState<string | null>(null);
  const [category, setCategory] = useState<PickerCategory>("all");
  const [systemKbEnabled, setSystemKbEnabled] = useState(false);
  const [searchText, setSearchText] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [page, setPage] = useState(1);
  const [folderRefreshKey, setFolderRefreshKey] = useState(0);
  const [listRefreshKey, setListRefreshKey] = useState(0);

  // ── File list state ──
  const [files, setFiles] = useState<LibraryFile[]>([]);
  const [total, setTotal] = useState(0);
  const [excludedOtherCount, setExcludedOtherCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  // ── Upload dialog ──
  const [uploadOpen, setUploadOpen] = useState(false);

  // ── Keyboard navigation ──
  const [focusedIndex, setFocusedIndex] = useState(-1);
  const listRef = useRef<HTMLDivElement>(null);
  const requestSequence = useRef(0);

  const totalSelected = excludeFileIds.size + selectedFiles.size;
  const atLimit = totalSelected >= maxFiles;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // ── Reset on open ──
  useEffect(() => {
    let cancelled = false;
    if (open) {
      setSelectedFiles(new Map());
      setSeedError('');
      const ids = [...new Set(initialFileIds)].filter(id => !excludeFileIds.has(id)).slice(0, Math.max(0, maxFiles - excludeFileIds.size));
      setSeeding(ids.length > 0);
      if (ids.length) void Promise.allSettled(ids.map(id => getLibraryFile(id))).then(results => {
        if (cancelled) return;
        const selected = new Map<string, SelectedFileWithRole>();
        for (const result of results) {
          if (result.status === 'fulfilled' && result.value.lifecycle_status === 'active') {
            selected.set(result.value.file_id, {file: result.value, role: 'reference'});
          }
        }
        setSelectedFiles(selected);
        if (selected.size < ids.length) setSeedError('部分预选文件当前无法读取，请重新选择标准文件。');
        setSeeding(false);
      });
      setCategory("all");
      setScope(null);
      setFolderId(null);
      setSearchText("");
      setSearchInput("");
      setPage(1);
    }
    return () => { cancelled = true; };
    // Seed once per opening; later navigation and deselection belong to the author.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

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

  // ── Load files ──
  const loadFiles = useCallback(async (background = false) => {
    const request = ++requestSequence.current;
    if (!background) {
      setLoading(true);
      setLoadError(null);
      setExcludedOtherCount(0);
    }
    try {
      const res = await listLibraryFiles(listQuery(page, PAGE_SIZE));
      if (request !== requestSequence.current) return;
      setFiles(res.items);
      setTotal(res.total);
      setExcludedOtherCount(res.excluded_other_count ?? 0);
    } catch (err) {
      if (request !== requestSequence.current || background) return;
      setFiles([]);
      setTotal(0);
      setLoadError(err instanceof Error ? err.message : "加载文件列表失败");
    } finally {
      if (request === requestSequence.current && !background) setLoading(false);
    }
  }, [category, scope, folderId, searchText, page, listRefreshKey, referenceDocumentsOnly, authoringBindableOnly, retrievalBinding]);

  useEffect(() => {
    if (open) void loadFiles();
    return () => { requestSequence.current += 1; };
  }, [open, loadFiles]);

  // ── Poll when pending files exist ──
  useEffect(() => {
    // Raw files have no ingest state. Keep the current rows mounted during a status refresh.
    if (!open || loading || !files.some(file => file.doc_id && resolveAvailabilityState(file) === "processing")) return;
    let active = true;
    async function refresh() {
      await loadFiles(true);
      if (active) timer = setTimeout(refresh, POLL_INTERVAL_MS);
    }
    let timer = setTimeout(refresh, POLL_INTERVAL_MS);
    return () => { active = false; clearTimeout(timer); };
  }, [open, loading, files, loadFiles]);

  // ── Reset focused index on file list change ──
  useEffect(() => {
    setFocusedIndex(-1);
  }, [files]);

  // ── Handlers ──
  function handleFolderSelect(newFolderId: string | null, newScope: string | null) {
    setFolderId(newFolderId);
    setScope(newScope);
    setSearchText("");
    setSearchInput("");
    setPage(1);
  }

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
    setSearchText("");
    setSearchInput("");
    setPage(1);
  }

  function handleSearch() {
    setPage(1);
    setSearchText(searchInput);
  }

  function listQuery(pageNum: number, pageSize: number) {
    const effectiveScope = category === "system_knowledge_base"
      ? "system"
      : category === "my_files"
        ? "user"
        : scope;
    return {
      category: category === "all" ? undefined : category,
      reference_documents_only: referenceDocumentsOnly,
      authoring_bindable_only: authoringBindableOnly || undefined,
      exclude_failed_and_missing: retrievalBinding || undefined,
      scope: effectiveScope as "system" | "user" | undefined,
      folder_id: folderId ?? undefined,
      q: searchText || undefined,
      lifecycle_status: "active" as const,
      storage_status: "usable" as const,
      page: pageNum,
      page_size: pageSize,
    };
  }

  function unavailableForRetrieval(file: LibraryFile) {
    if (file.storage_status === "missing" || file.stored_file_exists === false) return true;
    return resolveAvailabilityState(file) === "failed";
  }

  const visibleFiles = retrievalBinding ? files.filter((file) => !unavailableForRetrieval(file)) : files;

  function canToggle(file: LibraryFile) {
    return !seeding && !excludeFileIds.has(file.file_id) && !selectionIssue?.(file);
  }

  function toggleFile(file: LibraryFile) {
    if (selectionIssue?.(file) && !selectedFiles.has(file.file_id)) return;
    if (seeding) return;
    setSelectedFiles((prev) => {
      const next = new Map(prev);
      if (next.has(file.file_id)) {
        next.delete(file.file_id);
      } else if (excludeFileIds.size + next.size < maxFiles) {
        next.set(file.file_id, { file, role: "reference" });
      }
      return next;
    });
  }

  function togglePageSelection() {
    const selectable = visibleFiles.filter(canToggle);
    const allSelected = selectable.length > 0 && selectable.every((file) => selectedFiles.has(file.file_id));
    setSelectedFiles((prev) => {
      const next = new Map(prev);
      if (allSelected) {
        for (const file of selectable) next.delete(file.file_id);
        return next;
      }
      for (const file of selectable) {
        if (next.has(file.file_id)) continue;
        if (excludeFileIds.size + next.size >= maxFiles) break;
        next.set(file.file_id, { file, role: "reference" });
      }
      return next;
    });
  }

  function setFileRole(fileId: string, role: FileRole) {
    setSelectedFiles((prev) => {
      const entry = prev.get(fileId);
      if (!entry) return prev;
      const next = new Map(prev);
      next.set(fileId, { ...entry, role });
      return next;
    });
  }

  function removeSelected(fileId: string) {
    setSelectedFiles((prev) => {
      const next = new Map(prev);
      next.delete(fileId);
      return next;
    });
  }

  function handleConfirm() {
    const selection = Array.from(selectedFiles.values());
    if (!selection.some(item => selectionIssue?.(item.file))) onConfirm(selection);
  }

  function handleUploadComplete() {
    // Don't close the upload dialog — let the user review results
    // (skipped/failed files) and close manually.
    setPage(1);
    setSearchText("");
    setSearchInput("");
    setFolderRefreshKey((k) => k + 1);
    setListRefreshKey((k) => k + 1);  // force file list reload even if page/search unchanged
  }

  // ── Index status badge ──
  //
  // Driven by availability, not by `is_searchable`/`index_status` directly:
  // a deferred file must never read "已索引" (nothing was indexed) and must not
  // read "处理中" either (nothing is queued). Selection/binding semantics are
  // deliberately unchanged — the badge clarifies state, it does not forbid an
  // explicit binding the user asked for.
  function renderStatus(file: LibraryFile) {
    const badge = availabilityBadge(file);
    const warnings = warningMessages(file);
    const className: Record<string, string> = {
      ready: "bg-success-bg text-success-fg border-success-border",
      warning: "bg-warning-bg text-warning-fg border-warning-border",
      processing: "bg-warning-bg text-warning-fg border-warning-border",
      deferred: "bg-muted text-muted-foreground border-border",
      failed: "bg-danger-bg text-danger-fg border-danger-border",
    };
    if (badge.state === "processing" && !file.index_status) return null;
    return (
      <Badge
        variant="secondary"
        className={`text-[10px] px-1.5 py-0 ${className[badge.tone] ?? ""}`}
        title={warnings.length > 0 ? warnings.join("\n") : undefined}
        data-testid={`file-availability-${badge.state}`}
      >
        {badge.label}
      </Badge>
    );
  }

  // ── Keyboard navigation for file list ──
  const handleListKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (visibleFiles.length === 0) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setFocusedIndex((prev) => Math.min(prev + 1, visibleFiles.length - 1));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setFocusedIndex((prev) => Math.max(prev - 1, 0));
      } else if (e.key === " " && focusedIndex >= 0) {
        e.preventDefault();
        const file = visibleFiles[focusedIndex];
        if (file && !excludeFileIds.has(file.file_id)) {
          toggleFile(file);
        }
      }
    },
    [visibleFiles, focusedIndex, excludeFileIds, toggleFile]
  );

  // Scroll focused item into view
  useEffect(() => {
    if (focusedIndex < 0 || !listRef.current) return;
    const items = listRef.current.querySelectorAll("[data-file-row]");
    items[focusedIndex]?.scrollIntoView({ block: "nearest" });
  }, [focusedIndex]);

  // ── Upload target ──
  const uploadScope = useMemo(() => {
    if (selectAsInput) return "user";
    if (scope === "system" || scope === "user") return scope as "system" | "user";
    return "user";
  }, [scope, selectAsInput]);
  const folderMode = category === "system_knowledge_base"
    ? "system_kb"
    : category === "my_files"
      ? "user_only"
      : "all";
  const canUploadHere = category !== "system_knowledge_base";

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="!flex h-[min(86vh,760px)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:w-[92vw] sm:!max-w-[1120px]">
        {/* Header */}
        <DialogHeader className="px-4 py-3 border-b border-border shrink-0">
          <DialogTitle className="flex items-center justify-between pr-8">
            <span>选择资料文件</span>
            <Badge variant="outline" className="text-xs font-normal">
              {totalSelected}/{maxFiles}
            </Badge>
          </DialogTitle>
        </DialogHeader>

        {/* Body: sidebar + main */}
        <div className="flex flex-1 min-h-0">
          {/* Left: folder nav */}
          <div className="w-[220px] shrink-0 border-r border-border overflow-y-auto py-1">
            <FolderNav
              onSelect={handleFolderSelect}
              selectedFolderId={folderId}
              selectedScope={scope}
              refreshKey={folderRefreshKey}
              mode={folderMode}
              pickerFilters={{
                category: category === "all" ? undefined : category,
                reference_documents_only: referenceDocumentsOnly,
                authoring_bindable_only: authoringBindableOnly || undefined,
                exclude_failed_and_missing: retrievalBinding || undefined,
                q: searchText || undefined,
              }}
            />
          </div>

          {/* Right: file list */}
          <div className="flex-1 flex flex-col min-w-0 min-h-0">
            {/* Toolbar */}
            <div className="shrink-0 flex flex-wrap gap-2 px-3 py-2 border-b border-faint">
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
            <div className="shrink-0 flex items-center gap-2 px-3 py-2 border-b border-faint">
              <div className="relative flex-1">
                <Search className="absolute left-2.5 top-2 h-4 w-4 text-muted-foreground" />
                <input
                  className="w-full rounded-md border border-border pl-8 pr-3 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
                  placeholder="搜索文件名..."
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && handleSearch()}
                />
              </div>
              <Button size="sm" variant="outline" onClick={handleSearch}>
                搜索
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={atLimit || !canUploadHere}
                onClick={() => setUploadOpen(true)}
                title={canUploadHere ? "上传文件" : "请在资料库的系统知识库 Tab 中上传"}
              >
                <Upload className="h-3.5 w-3.5 mr-1" />
                上传
              </Button>
            </div>

            {referenceDocumentsOnly && (
              <p className="shrink-0 px-3 py-2 text-xs text-muted-foreground border-b border-faint">
                仅显示来自资料库上传、知识库上传或文档蒸馏，且类型为指南、论文、共识、药品说明书或制度的正式参考资料；未分类、已删除或存储缺失的文件不计入可选数量。索引未就绪的资料仍可绑定，检索前需完成索引。
                {authoringBindableOnly && "只列出当前账号可以绑定的资料（自己的文件、共享资料和系统资料）；他人的私有文件不能绑定，不会出现在这里。"}
              </p>
            )}

            {referenceDocumentsOnly && folderId !== null && excludedOtherCount > 0 && (
              <a className="shrink-0 px-3 py-2 text-xs text-primary underline border-b border-faint"
                href={`/library?${new URLSearchParams({folder_id: folderId, scope: scope ?? "user",
                  category: category === "system_knowledge_base" || scope === "system" ? "system_knowledge_base" : "my_files"})}`}
                target="_blank" rel="noopener noreferrer">
                {excludedOtherCount} 个文件资料类型为“其他”，去资料库修改类型
              </a>
            )}

            {retrievalBinding && !loading && !loadError && visibleFiles.length > 0 && (() => {
              const selectable = visibleFiles.filter(canToggle);
              const allSelected = selectable.length > 0 && selectable.every((file) => selectedFiles.has(file.file_id));
              return (
                <label className="shrink-0 flex items-center gap-2.5 px-3 py-2 text-sm border-b border-faint cursor-pointer">
                  <input
                    type="checkbox"
                    className="size-4 rounded border border-border accent-primary"
                    checked={allSelected}
                    disabled={selectable.length === 0}
                    aria-label={allSelected ? "取消全选" : "全选"}
                    onChange={togglePageSelection}
                  />
                  <span>{allSelected ? "取消全选" : "全选"}</span>
                </label>
              );
            })()}

            {/* File list */}
            <div
              ref={listRef}
              className="flex-1 min-h-0 overflow-y-auto focus:outline-none"
              data-testid="picker-file-list"
              tabIndex={0}
              onKeyDown={handleListKeyDown}
            >
              {loading ? (
                <div className="flex items-center justify-center py-12">
                  <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
                </div>
              ) : loadError ? (
                <div className="text-center py-12 space-y-2">
                  <p className="text-sm text-danger-fg">{loadError}</p>
                  <Button size="sm" variant="outline" onClick={() => void loadFiles()}>
                    重试
                  </Button>
                </div>
              ) : visibleFiles.length === 0 ? (
                <p className="text-center text-sm text-muted-foreground py-12">
                  {searchText ? "未找到匹配文件" : "暂无可用文件"}
                </p>
              ) : (
                <div className="divide-y divide-faint">
                  {visibleFiles.map((file, idx) => {
                    const isExcluded = excludeFileIds.has(file.file_id);
                    const isSelected = selectedFiles.has(file.file_id);
                    const issue = selectionIssue?.(file);
                    const canSelect = !seeding && !isExcluded && (isSelected || !atLimit && !issue);
                    const isFocused = idx === focusedIndex;
                    const availability = resolveAvailabilityState(file);
                    const notReady = !canQueryDocument(file);

                    return (
                      <div key={file.file_id} data-file-row>
                      <button
                        className={`w-full flex items-center gap-2.5 px-3 py-2 text-sm text-left transition-colors ${
                          isExcluded
                            ? "opacity-40 cursor-not-allowed"
                            : isSelected
                              ? "bg-info-bg"
                              : canSelect
                                ? "hover:bg-secondary cursor-pointer"
                                : "opacity-50 cursor-not-allowed"
                        } ${isFocused ? "ring-1 ring-inset ring-info" : ""}`}
                        disabled={!canSelect}
                        onClick={() => toggleFile(file)}
                      >
                        {/* Checkbox */}
                        <span className={`w-4 h-4 rounded border flex items-center justify-center shrink-0 ${
                          isSelected
                            ? "bg-primary border-primary text-primary-foreground"
                            : "border-border"
                        }`}>
                          {isSelected && <span className="text-[10px]">✓</span>}
                        </span>

                        {/* File name with tooltip for truncated names */}
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <span className="truncate flex-1 font-medium">{file.original_name}</span>
                          </TooltipTrigger>
                          {file.original_name.length > 30 && (
                            <TooltipContent side="top" className="max-w-xs">
                              {file.original_name}
                            </TooltipContent>
                          )}
                        </Tooltip>

                        {/* Badges + Role selector */}
                        <div className="flex items-center gap-1.5 shrink-0">
                          <Badge variant={file.visibility_scope === "system" ? "secondary" : "outline"}
                            className="text-[10px] px-1.5 py-0">{SCOPE_LABELS[file.visibility_scope]}</Badge>
                          {renderStatus(file)}
                          {issue && <span className="text-xs text-muted-foreground">{issue}</span>}
                          {isExcluded && (
                            <Badge variant="outline" className="text-[10px] px-1.5 py-0 text-success-fg border-success-border">已附加</Badge>
                          )}
                          {isSelected && !selectAsInput && (
                            <select
                              className="text-[11px] h-5 px-1 rounded border border-info-border bg-info-bg text-info-fg focus:outline-none cursor-pointer"
                              value={selectedFiles.get(file.file_id)?.role || "reference"}
                              onClick={(e) => e.stopPropagation()}
                              onChange={(e) => {
                                e.stopPropagation();
                                setFileRole(file.file_id, e.target.value as FileRole);
                              }}
                            >
                              {(referenceDocumentsOnly ? ROLE_OPTIONS.filter(o => o.value === 'reference') : ROLE_OPTIONS).map((opt) => (
                                <option key={opt.value} value={opt.value}>
                                  {opt.label}
                                </option>
                              ))}
                            </select>
                          )}
                        </div>
                      </button>
                      {/* Binding stays allowed — the user asked for it — but the
                          reason it is not yet retrievable has to be honest.
                          "暂缓" is a deployment decision, not a slow job. */}
                      {notReady && isSelected && (
                        <p className="text-[11px] text-warning-fg px-3 pb-1 -mt-1">
                          {availability === "deferred"
                            ? "文件已接收，但索引暂缓；恢复索引后才能被检索"
                            : "文件尚未完成索引，作为参考依据时可能无法检索"}
                        </p>
                      )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Pagination */}
            <div data-testid="picker-pagination" className="shrink-0 flex items-center justify-between px-3 py-1.5 border-t border-faint text-xs text-muted-foreground">
              <span>共 {total} 个文件，第 {page}/{totalPages} 页</span>
              <div className="flex gap-1">
                <Button size="sm" variant="ghost" disabled={loading || page <= 1} onClick={() => setPage((p) => p - 1)}>
                  上一页
                </Button>
                <Button size="sm" variant="ghost" disabled={loading || page >= totalPages} onClick={() => setPage((p) => p + 1)}>
                  下一页
                </Button>
              </div>
            </div>
          </div>
        </div>

        {/* Footer: selection summary */}
        <div className="px-4 py-2.5 border-t border-border flex items-center gap-2 shrink-0 bg-secondary">
          <span className="text-xs text-muted-foreground shrink-0">
            已选 {selectedFiles.size} (总 {totalSelected}/{maxFiles}):
          </span>
          <div className="flex-1 flex flex-wrap gap-1 min-w-0 max-h-[72px] overflow-y-auto">
            {Array.from(selectedFiles.values()).map((sel) => (
              <Tooltip key={sel.file.file_id}>
                <TooltipTrigger asChild>
                  <Badge variant="secondary" className="text-xs gap-1 pr-1 max-w-[250px]">
                    <span className="truncate">{sel.file.original_name}</span>
                    <span className="text-[10px] text-info-fg shrink-0">{ROLE_LABELS[sel.role]}</span>
                    <button
                      className="ml-0.5 rounded-full p-0.5 hover:bg-secondary"
                      onClick={() => removeSelected(sel.file.file_id)}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </Badge>
                </TooltipTrigger>
                {sel.file.original_name.length > 20 && (
                  <TooltipContent>{sel.file.original_name}</TooltipContent>
                )}
              </Tooltip>
            ))}
          </div>
          <Button
            size="sm"
            disabled={seeding || selectedFiles.size === 0}
            onClick={handleConfirm}
          >
            确认附加
          </Button>
        </div>

        {seedError && <p role="alert" className="text-sm">{seedError}</p>}

        {/* Upload dialog (nested) */}
        {uploadOpen && (
          <UploadDialogWrapper
            open={uploadOpen}
            onClose={() => setUploadOpen(false)}
            onComplete={handleUploadComplete}
            targetScope={uploadScope}
            targetFolderId={folderId}
            libraryCategory={category === "system_knowledge_base" ? "system_knowledge_base" : undefined}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

// Lazy-load UploadDialog to avoid circular dependency with antd
function UploadDialogWrapper({
  open,
  onClose,
  onComplete,
  targetScope,
  targetFolderId,
  libraryCategory,
}: {
  open: boolean;
  onClose: () => void;
  onComplete: () => void;
  targetScope: "system" | "user";
  targetFolderId: string | null;
  libraryCategory?: LibraryFileCategory;
}) {
  const [UploadDialog, setUploadDialog] = useState<React.ComponentType<{
    open: boolean;
    onClose: () => void;
    onUploadComplete: () => void;
    targetScope: "system" | "user";
    targetFolderId: string | null;
    libraryCategory?: LibraryFileCategory;
  }> | null>(null);

  useEffect(() => {
    import("@/components/library/UploadDialog").then((mod) => {
      setUploadDialog(() => mod.default);
    });
  }, []);

  if (!UploadDialog) return null;

  return (
    <UploadDialog
      open={open}
      onClose={onClose}
      onUploadComplete={onComplete}
      targetScope={targetScope}
      targetFolderId={targetFolderId}
      libraryCategory={libraryCategory}
    />
  );
}
