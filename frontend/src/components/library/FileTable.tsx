"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Loader2, SlidersHorizontal, X } from "lucide-react";
import { DOCUMENT_TYPES, documentTypeLabel, type DocumentType } from "@/lib/document-types";
import { batchUpdateLibraryDocType, type BatchDocumentTypeResult } from "@/lib/api";
import { cn } from "@/lib/utils";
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
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { toast } from "sonner";
import type {
  DocumentTargetActivitySummary,
  LibraryDocumentProjection,
  LibraryFile,
  LibraryFileCategory,
  LibraryFileQuery,
} from "@/lib/api";
import {
  LIBRARY_PROJECTION_MAX_DOCUMENT_IDS,
  getLibraryDocumentProjection,
  listLibraryFiles,
  type DocumentKnowledgeFilter,
} from "@/lib/api";
import {
  libraryProjectionDocumentIds,
  resolveLibraryDocumentKnowledgeCell,
  resolveLibraryQaStatus,
  type LibraryDocumentKnowledgeCell,
  type LibraryQaStatus,
} from "@/lib/library-document-knowledge-column";
import { getFileAvailabilityLabel } from "@/components/library/storage-status";
import { resolveAvailabilityState } from "@/lib/document-availability";
import { UNFILED_FOLDER_ID, systemSourceLabel } from "@/lib/library-file-navigation";
import BatchFileActions from "./BatchFileActions";
import { qualityStateLabel, isLibraryUsageIssue } from "./LibraryDocumentQuality";
import { useLibrarySearch, useLatestLibraryRequest } from "@/hooks/use-library-search";

type FileTableProps = {
  currentUserId?: string;
  isAdmin?: boolean;
  category?: LibraryFileCategory;
  folderId: string | null;
  scope: string | null;
  selectedFileId: string | null;
  onSelectFile: (file: LibraryFile) => void;
  onRefreshSelectedFile?: (file: LibraryFile) => void;
  onFilesChanged?: () => void;
  initialSearchText?: string;
  /** Seeds the 文档知识 filter from the URL so a deep link lands filtered. */
  initialDocumentKnowledge?: DocumentKnowledgeFilter;
  refreshKey: number;
  /** The selected directory node's name (全部文件 / 未归类 / a folder), shown above the toolbar. */
  locationTitle?: string;
  /**
   * Whether to request the admin-only 文档知识 projection at all.
   *
   * `false` for member/viewer: they must not fire a request that can only 403.
   * The column still shows the availability the file list already returned.
   */
  enableDocumentKnowledgeProjection?: boolean;
  /**
   * The global unfinished-task counts that came back with the same projection,
   * handed to the page so the 管理 badge does not need a second workbench scan.
   */
  onDocumentTaskActivity?: (activity: DocumentTargetActivitySummary | null) => void;
  /** Reuse this table's one projection request in the selected file detail. */
  onSelectedDocumentProjection?: (
    projection: LibraryDocumentProjection | null,
    state: { loading: boolean; failed: boolean },
  ) => void;
};

type FileLoadOptions = {
  background?: boolean;
};

function formatDate(iso: string): string {
  if (!iso) return "-";
  const d = new Date(iso);
  return d.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

const QA_TONE_VARIANT = {
  success: "success",
  warning: "warning",
  info: "info",
  danger: "danger",
  secondary: "secondary",
} as const;

type FilterOption = { value: string; label: string };

/** The index filter reports processing, independently of actual question availability. */
const QA_FILTER_OPTIONS: FilterOption[] = [
  { value: "success", label: "索引已完成" },
  { value: "pending", label: "正在处理" },
  { value: "failed", label: "处理失败" },
];
const LIFECYCLE_OPTIONS: FilterOption[] = [
  { value: "active", label: "在用" },
  { value: "archived", label: "已归档" },
  { value: "deleted", label: "已删除" },
  { value: "all", label: "全部" },
];
const STORAGE_OPTIONS: FilterOption[] = [
  { value: "usable", label: "能打开" },
  { value: "missing", label: "原文件丢失" },
  { value: "unknown", label: "待确认" },
  { value: "all", label: "全部" },
];
const ALL = "__all__";
const IDENTITY_OPTIONS: FilterOption[] = [
  { value: ALL, label: "全部" },
  { value: "awaiting_review", label: "待核对" },
  { value: "confirmed", label: "已确认" },
  { value: "needs_review", label: "待复核" },
];
const KNOWLEDGE_OPTIONS: FilterOption[] = [
  { value: ALL, label: "全部" },
  { value: "available", label: "已整理" },
  { value: "none", label: "还没整理" },
];
const DEFAULT_LIFECYCLE = "active";
const DEFAULT_STORAGE = "usable";

function optionLabel(options: FilterOption[], value: string | undefined): string {
  return options.find((option) => option.value === (value ?? ALL))?.label ?? value ?? "";
}

/** One named group of pill toggles inside 更多筛选. Applies on click. */
function FilterPills({
  title,
  options,
  value,
  onChange,
}: {
  title: string;
  options: FilterOption[];
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="space-y-1.5" role="group" aria-label={title}>
      <div className="text-xs font-medium text-muted-foreground">{title}</div>
      <div className="flex flex-wrap gap-1.5">
        {options.map((option) => {
          const active = option.value === value;
          return (
            <button
              key={option.value}
              type="button"
              aria-pressed={active}
              className={cn(
                "rounded-full border px-2.5 py-0.5 text-xs transition-colors",
                active
                  ? "border-primary bg-primary/10 text-primary"
                  : "border-border text-muted-foreground hover:bg-secondary",
              )}
              onClick={() => onChange(option.value)}
            >
              {option.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** Small line under the pill when the original file itself has a problem. */
function sourceProblemLine(label: string): { text: string; className: string } | null {
  if (label === "可用") return null;
  if (label === "源文件缺失") return { text: "原文件丢失", className: "text-danger-fg" };
  if (label === "待确认") return { text: "原文件待确认", className: "text-warning-fg" };
  return { text: label, className: "text-muted-foreground" };
}

/**
 * The merged「能否问答」cell: one plain-word pill, an optional source-file
 * problem line, and a grey 文档知识 line only when there is something real to say.
 */
function QaStatusCell({
  status,
  title,
  sourceLine,
  cell,
  hasDocument,
}: {
  status: LibraryQaStatus;
  title: string;
  sourceLine: { text: string; className: string } | null;
  cell: LibraryDocumentKnowledgeCell;
  hasDocument: boolean;
}) {
  const secondary = cell.secondary;
  return (
    <div className="flex min-h-[38px] flex-col justify-center gap-1" data-testid="library-qa-cell">
      <div className="flex items-center gap-1.5">
        <Badge
          variant={QA_TONE_VARIANT[status.tone]}
          className="whitespace-nowrap text-[11px] px-1.5 py-0 h-5"
          data-testid="library-file-status"
          title={title}
        >
          {status.label}
        </Badge>
        {status.progressPercent !== null ? (
          <span className="text-[11px] tabular-nums text-muted-foreground" data-testid="library-qa-progress">
            {status.progressPercent}%
          </span>
        ) : null}
      </div>
      {sourceLine ? (
        <div className={cn("text-[10px] leading-4", sourceLine.className)} data-testid="library-source-status">
          {sourceLine.text}
        </div>
      ) : null}
      {secondary.kind === "skeleton" && hasDocument ? (
        <div className="h-4 w-20 animate-pulse rounded bg-secondary" data-testid="document-knowledge-secondary-skeleton" />
      ) : secondary.kind === "text" || (secondary.kind === "unavailable" && hasDocument) ? (
        <div className="flex items-center gap-1.5">
          <span
            className={cn(
              "whitespace-nowrap text-[11px] leading-4 text-muted-foreground",
              secondary.kind === "unavailable" && "italic",
            )}
            data-testid="document-knowledge-secondary"
          >
            {secondary.label}
          </span>
          {secondary.kind === "text" && secondary.progressPercent !== null ? (
            <div className="h-1 w-12 overflow-hidden rounded-full bg-secondary">
              <div
                className="h-full rounded-full bg-primary"
                style={{ width: `${Math.min(100, secondary.progressPercent)}%` }}
              />
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export default function FileTable({
  currentUserId,
  isAdmin = false,
  category,
  folderId,
  scope,
  selectedFileId,
  onSelectFile,
  onRefreshSelectedFile,
  onFilesChanged,
  initialSearchText,
  initialDocumentKnowledge,
  refreshKey,
  locationTitle,
  enableDocumentKnowledgeProjection = false,
  onDocumentTaskActivity,
  onSelectedDocumentProjection,
}: FileTableProps) {
  const [checked, setChecked] = useState<Map<string, LibraryFile>>(new Map());
  const [typeEditorOpen, setTypeEditorOpen] = useState(false);
  const [batchType, setBatchType] = useState<DocumentType>("guideline");
  const [batchReason, setBatchReason] = useState("");
  const [batchBusy, setBatchBusy] = useState(false);
  const [fileActionBusy, setFileActionBusy] = useState(false);
  const selectionBusy = batchBusy || fileActionBusy;
  const batchInFlight = useRef(false);
  const batchOperation = useRef<string | null>(null);
  const [batchResult, setBatchResult] = useState<BatchDocumentTypeResult | null>(null);
  const [batchError, setBatchError] = useState("");
  const canEditType = (file: LibraryFile) => Boolean(file.doc_id)
    && file.lifecycle_status !== "deleted"
    && (isAdmin || (file.visibility_scope === "user" && file.owner_user_id === currentUserId
      && !["default", "legacy_default", "system"].includes(file.owner_user_id)
      && file.source_channel !== "system_kb_upload"));
  const batchEnabled = Boolean(currentUserId || isAdmin);
  const canSelectFile = (file: LibraryFile) => file.lifecycle_status !== "deleted"
    && (isAdmin || (file.visibility_scope !== "system" && file.owner_user_id === currentUserId
      && !["default", "legacy_default"].includes(file.owner_user_id)));
  const [files, setFiles] = useState<LibraryFile[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const { searchText, setSearchText, query: searchQuery, pending: searchPending, inputProps: searchInputProps } = useLibrarySearch(initialSearchText);
  const [lifecycleFilter, setLifecycleFilter] = useState<string>(DEFAULT_LIFECYCLE);
  const [storageStatusFilter, setStorageStatusFilter] = useState<string>(DEFAULT_STORAGE);
  const [moreFiltersOpen, setMoreFiltersOpen] = useState(false);
  const [indexFilter, setIndexFilter] = useState<string | undefined>(undefined);
  const [identityFilter, setIdentityFilter] = useState<LibraryFileQuery["identity_state"]>(undefined);
  const [qualityFilter, setQualityFilter] = useState<LibraryFileQuery["quality_state"]>(undefined);
  const [docTypeFilter, setDocTypeFilter] = useState<string | undefined>(undefined);
  // 文档知识 filter. Server-side on purpose: "具备文档知识" means chat can
  // actually resolve the document, which no client-side pass over the current
  // page could decide without breaking pagination and the count.
  const [documentKnowledgeFilter, setDocumentKnowledgeFilter] = useState<DocumentKnowledgeFilter | undefined>(initialDocumentKnowledge);
  const [projections, setProjections] = useState<Record<string, LibraryDocumentProjection>>({});
  const [projectionLoading, setProjectionLoading] = useState(false);
  const [projectionFailed, setProjectionFailed] = useState(false);
  // Incremented once per completed foreground file load. It is what makes the projection
  // follow the file list exactly: no request before the first page exists (which
  // would scan the workbench twice per page load), and one request when the user
  // presses 刷新 even though the document ids did not change.
  const [fileLoadToken, setFileLoadToken] = useState(0);
  const beginFileRequest = useLatestLibraryRequest([page, pageSize, category, folderId, scope,
    searchText.trim(), searchPending, lifecycleFilter, storageStatusFilter, indexFilter, docTypeFilter,
    identityFilter, qualityFilter, documentKnowledgeFilter, isAdmin, refreshKey]);

  useEffect(() => {
    setChecked(new Map()); setTypeEditorOpen(false); setBatchResult(null); setBatchError("");
    setFileActionBusy(false);
    batchOperation.current = null;
  }, [category, folderId, scope, currentUserId, isAdmin]);

  useEffect(() => {
    setSearchText(initialSearchText ?? "");
  }, [initialSearchText]);

  const loadFiles = useCallback(async (options: FileLoadOptions = {}) => {
    if (searchPending) return;
    const isCurrent = beginFileRequest();
    const background = options.background === true;
    if (!background) setLoading(true);
    try {
      const query: LibraryFileQuery = {
        category,
        page,
        page_size: pageSize,
      };
      if ((category === "my_files" || category === "system_knowledge_base") && folderId !== null) {
        query.folder_id = folderId;
        // A folder's number in the tree includes its subfolders; so does its list.
        if (folderId !== UNFILED_FOLDER_ID) query.include_subfolders = true;
      }
      if ((category === "my_files" || category === "system_knowledge_base") && scope) {
        query.scope = scope as "system" | "user";
      }
      if (searchQuery) {
        query.q = searchQuery;
      }
      if (lifecycleFilter) {
        query.lifecycle_status = lifecycleFilter;
      }
      if (storageStatusFilter) {
        query.storage_status = storageStatusFilter;
      }
      if (indexFilter) {
        query.index_status = indexFilter;
      }
      if (isAdmin && identityFilter) query.identity_state = identityFilter;
      if (isAdmin && qualityFilter) query.quality_state = qualityFilter;
      if (docTypeFilter) {
        query.doc_type = docTypeFilter;
      }
      if (isAdmin && documentKnowledgeFilter) {
        query.document_knowledge = documentKnowledgeFilter;
      }
      const res = await listLibraryFiles(query);
      if (!isCurrent()) return;
      setFiles(res.items);
      setTotal(res.total);
    } catch (err: any) {
      if (isCurrent() && !background) {
        toast.error(err?.status === 403 ? "没有权限查看此文件夹的内容" : "加载文件列表失败");
      }
    } finally {
      if (isCurrent()) {
        setLoading(false);
        if (!background) setFileLoadToken((token) => token + 1);
      }
    }
  }, [page, pageSize, category, folderId, scope, searchQuery, searchPending, beginFileRequest, lifecycleFilter, storageStatusFilter, indexFilter, docTypeFilter, identityFilter, qualityFilter, documentKnowledgeFilter, isAdmin, refreshKey]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  // A successful upload response means "original saved + ingest queued", not
  // "document ready". While this page contains an in-flight ingest, refresh
  // the existing list projection so the row advances to its terminal result
  // without requiring a manual reload.
  const hasProcessingFiles = files.some(
    (file) => Boolean(file.doc_id) && (resolveAvailabilityState(file) === "processing" || ["queued", "running"].includes(file.latest_ingest_request_status ?? "")),
  );
  useEffect(() => {
    if (!hasProcessingFiles || searchPending || loading) return;
    const timer = window.setTimeout(() => {
      void loadFiles({ background: true });
    }, 2000);
    return () => window.clearTimeout(timer);
  }, [hasProcessingFiles, loadFiles, files, searchPending, loading]);

  useEffect(() => {
    const selected = files.find((item) => item.file_id === selectedFileId);
    if (selected) onRefreshSelectedFile?.(selected);
  }, [files, selectedFileId, onRefreshSelectedFile]);

  // Reset page when filters change
  useEffect(() => {
    setPage(1);
  }, [category, folderId, scope, searchText, lifecycleFilter, storageStatusFilter, indexFilter, docTypeFilter, identityFilter, qualityFilter, documentKnowledgeFilter]);

  // The document ids on *this* page, sorted so the key is stable across renders.
  // Deliberately not derived from the selected file: selecting a row must never
  // re-fire the projection.
  const projectionIds = useMemo(
    () =>
      enableDocumentKnowledgeProjection
        ? libraryProjectionDocumentIds(files, LIBRARY_PROJECTION_MAX_DOCUMENT_IDS)
        : [],
    [files, enableDocumentKnowledgeProjection],
  );
  const projectionKey = projectionIds.join(",");
  const activityCallback = useRef(onDocumentTaskActivity);
  activityCallback.current = onDocumentTaskActivity;
  const selectedProjectionCallback = useRef(onSelectedDocumentProjection);
  selectedProjectionCallback.current = onSelectedDocumentProjection;

  useEffect(() => {
    if (!enableDocumentKnowledgeProjection) {
      setProjections({});
      setProjectionLoading(false);
      setProjectionFailed(false);
      return;
    }
    // Nothing has been listed yet: requesting now would walk the workbench once
    // for the empty first render and again for the real page.
    if (fileLoadToken === 0) return;
    let cancelled = false;
    setProjectionLoading(true);
    setProjectionFailed(false);
    void getLibraryDocumentProjection(projectionKey ? projectionKey.split(",") : [])
      .then((result) => {
        // A response for a page the user has already left must never overwrite
        // the current one — that is how page 1's counts ended up on page 2.
        if (cancelled) return;
        setProjections(result.documents || {});
        setProjectionLoading(false);
        activityCallback.current?.(result.activity ?? null);
      })
      .catch(() => {
        if (cancelled) return;
        // The file list, its pagination, the selection and the detail panel all
        // keep working; only the second line of this column degrades.
        setProjections({});
        setProjectionLoading(false);
        setProjectionFailed(true);
        activityCallback.current?.(null);
      });
    return () => {
      cancelled = true;
    };
  }, [enableDocumentKnowledgeProjection, projectionKey, fileLoadToken]);

  useEffect(() => {
    const selected = files.find((file) => file.file_id === selectedFileId);
    const documentId = selected?.document_knowledge_summary?.document_id || "";
    selectedProjectionCallback.current?.(
      documentId ? projections[documentId] ?? null : null,
      { loading: projectionLoading, failed: projectionFailed },
    );
  }, [files, projections, projectionLoading, projectionFailed, selectedFileId]);

  async function applyBatchType() {
    if (batchInFlight.current || !checked.size || !batchReason.trim()) return;
    batchInFlight.current = true; setBatchBusy(true); setBatchError("");
    batchOperation.current ??= crypto.randomUUID();
    try {
      const result = await batchUpdateLibraryDocType({file_ids: [...checked.keys()], doc_type: batchType,
        batch_id: batchOperation.current, reason: batchReason.trim()});
      setBatchResult(result); setTypeEditorOpen(false);
      const failedIds = new Set(result.results.filter(r => r.status === "failed").map(r => r.file_id));
      setChecked(previous => new Map([...previous].filter(([id]) => failedIds.has(id))));
      batchOperation.current = null;
      await loadFiles();
    } catch (error) {
      setBatchError(error instanceof Error ? error.message : "修改失败，请重试");
    } finally {
      batchInFlight.current = false; setBatchBusy(false);
    }
  }
  const failureLabels: Record<string, string> = {
    PERMISSION_DENIED: "没有修改权限", DOCUMENT_NOT_FOUND: "文件没有可修改的资料记录",
    FILE_NOT_AVAILABLE: "文件已删除或不可用", DOCUMENT_TYPE_NOT_EDITABLE: "此类文件不支持修改资料类型",
    DOC_TYPE_CHANGE_FAILED: "修改未完成，请重试", FEATURE_DISABLED: "系统知识库未启用",
    IDENTITY_OPERATION_CONFLICT: "本次操作与已有记录冲突，请重新选择",
  };

  function resetMoreFilters() {
    setLifecycleFilter(DEFAULT_LIFECYCLE);
    setStorageStatusFilter(DEFAULT_STORAGE);
    setIdentityFilter(undefined);
    setQualityFilter(undefined);
    setDocumentKnowledgeFilter(undefined);
  }
  function clearAllFilters() {
    resetMoreFilters();
    setDocTypeFilter(undefined);
    setIndexFilter(undefined);
    setQualityFilter(undefined);
  }
  // Every non-default filter (search text excluded) is visible and removable, so
  // a narrowed list never silently looks like the whole directory.
  const filterChips: Array<{ key: string; label: string; clear: () => void }> = [];
  if (isAdmin && qualityFilter) {
    filterChips.push({ key: "quality", label: qualityStateLabel(qualityFilter), clear: () => setQualityFilter(undefined) });
  }
  if (docTypeFilter) {
    filterChips.push({ key: "doc-type", label: `资料类型：${documentTypeLabel(docTypeFilter)}`, clear: () => setDocTypeFilter(undefined) });
  }
  if (indexFilter) {
    filterChips.push({ key: "qa", label: `能否问答：${optionLabel(QA_FILTER_OPTIONS, indexFilter)}`, clear: () => setIndexFilter(undefined) });
  }
  if (lifecycleFilter !== DEFAULT_LIFECYCLE) {
    filterChips.push({ key: "lifecycle", label: `文件状态：${optionLabel(LIFECYCLE_OPTIONS, lifecycleFilter)}`, clear: () => setLifecycleFilter(DEFAULT_LIFECYCLE) });
  }
  if (storageStatusFilter !== DEFAULT_STORAGE) {
    filterChips.push({ key: "storage", label: `原文件：${optionLabel(STORAGE_OPTIONS, storageStatusFilter)}`, clear: () => setStorageStatusFilter(DEFAULT_STORAGE) });
  }
  if (isAdmin && identityFilter) {
    filterChips.push({ key: "identity", label: `身份：${optionLabel(IDENTITY_OPTIONS, identityFilter)}`, clear: () => setIdentityFilter(undefined) });
  }
  if (isAdmin && documentKnowledgeFilter) {
    filterChips.push({ key: "knowledge", label: `整理成果：${optionLabel(KNOWLEDGE_OPTIONS, documentKnowledgeFilter)}`, clear: () => setDocumentKnowledgeFilter(undefined) });
  }
  const isSystemKb = category === "system_knowledge_base";

  return (
    <div className="file-table-container">
      {/* Only while something is selected; kept mounted so its dialogs survive the selection clearing. */}
      {batchEnabled && <div className={cn("shrink-0 flex-wrap items-center gap-3 py-2",
        checked.size || typeEditorOpen || selectionBusy ? "flex" : "hidden")} data-testid="library-batch-bar">
        <span className="text-sm">已选 {checked.size} 个文件（每批最多 100 个）</span>
        <Button size="sm" variant="outline" disabled={!checked.size || selectionBusy || ![...checked.values()].some(canEditType)} onClick={() => {
          setTypeEditorOpen(true); setBatchResult(null); setBatchError("");
        }}>修改资料类型</Button>
        <BatchFileActions key={`${category}:${scope}:${folderId}:${currentUserId}:${isAdmin}`} files={[...checked.values()]} currentUserId={currentUserId}
          isAdmin={isAdmin} category={category} scope={scope} disabled={selectionBusy || typeEditorOpen}
          onBusyChange={setFileActionBusy} onComplete={async successfulIds => {
            setChecked(previous => new Map([...previous].filter(([id]) => !successfulIds.includes(id))));
            if (onFilesChanged) onFilesChanged(); else await loadFiles();
          }} />
        <Button size="sm" variant="ghost" disabled={selectionBusy || !checked.size} onClick={() => {
          setChecked(new Map()); setTypeEditorOpen(false); batchOperation.current = null;
        }}>清空选择</Button>
      </div>}
      {typeEditorOpen && <div className="shrink-0 space-y-2 rounded border p-3" role="group" aria-label="批量修改资料类型">
        <p className="text-sm">将所选 {checked.size} 个文件的资料类型改为以下类型。此操作立即生效并留存审计记录；已有身份核对将需要复核。</p>
        <label>资料类型<select aria-label="批量资料类型" disabled={batchBusy} value={batchType} onChange={e => {
          setBatchType(e.target.value as DocumentType); batchOperation.current = null;
        }}>{DOCUMENT_TYPES.map(t => <option key={t.value} value={t.value}>{t.label}</option>)}</select></label>
        <Input aria-label="修改原因" placeholder="修改原因（必填）" maxLength={500} value={batchReason} disabled={batchBusy} onChange={e => {
          setBatchReason(e.target.value); batchOperation.current = null;
        }}/>
        <Button size="sm" disabled={batchBusy || !batchReason.trim() || !checked.size} onClick={() => void applyBatchType()}>
          {batchBusy ? "正在修改…" : "确认修改"}
        </Button>
        <Button size="sm" variant="ghost" disabled={batchBusy} onClick={() => setTypeEditorOpen(false)}>取消</Button>
      </div>}
      {batchError && <p role="alert" className="text-sm text-danger-fg">{batchError}</p>}
      {batchResult && <div role="status" className="shrink-0 max-h-40 overflow-y-auto space-y-1 py-2 text-sm">
        <p>资料类型修改完成：成功 {batchResult.success_count} 个，失败 {batchResult.failed_count} 个</p>
        {batchResult.results.filter(r => r.status === "failed").map(r => <p key={r.file_id}>
          {checked.get(r.file_id)?.original_name ?? r.file_id}：{failureLabels[r.reason ?? ""] ?? "修改未完成，请重试"}
        </p>)}
      </div>}
      {locationTitle ? (
        <div className="mb-2 flex shrink-0 items-baseline gap-2" data-testid="library-location">
          <h2 className="text-[15px] font-semibold text-foreground">{locationTitle}</h2>
          <span className="text-xs tabular-nums text-muted-foreground" data-testid="library-location-count">
            {total} 份
          </span>
        </div>
      ) : null}
      <div className="file-table-toolbar">
        <Input
          placeholder="搜索文件名"
          aria-label="搜索文件名"
          className="h-8 min-w-[180px] flex-1 text-caption-light"
          {...searchInputProps}
        />
        <Select
          value={docTypeFilter ?? ALL}
          onValueChange={(v) => setDocTypeFilter(v === ALL ? undefined : v)}
        >
          <SelectTrigger
            className="h-8 w-auto min-w-[136px] text-caption-light"
            data-testid="library-doc-type-filter"
            aria-label="资料类型"
          >
            <span>资料类型：{docTypeFilter ? documentTypeLabel(docTypeFilter) : "全部"}</span>
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>全部</SelectItem>
            {DOCUMENT_TYPES.map(t => <SelectItem key={t.value} value={t.value}>{t.label}{t.value === "drug_label" ? "（含候选）" : ""}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select
          value={indexFilter ?? ALL}
          onValueChange={(v) => setIndexFilter(v === ALL ? undefined : v)}
        >
          <SelectTrigger
            className="h-8 w-auto min-w-[136px] text-caption-light"
            data-testid="library-index-filter"
            aria-label="索引处理"
          >
            <span>索引处理：{indexFilter ? optionLabel(QA_FILTER_OPTIONS, indexFilter) : "全部"}</span>
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>全部</SelectItem>
            {QA_FILTER_OPTIONS.map((option) => (
              <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
            ))}
          </SelectContent>
        </Select>
        {isAdmin ? <Button variant={qualityFilter === "needs_attention" ? "default" : "outline"} size="sm" className="h-8 whitespace-nowrap"
          aria-pressed={qualityFilter === "needs_attention"} data-testid="library-quality-filter"
          onClick={() => { setPage(1); setQualityFilter(qualityFilter === "needs_attention" ? undefined : "needs_attention"); }}>
          待处理质量问题
        </Button> : null}
        <Popover open={moreFiltersOpen} onOpenChange={setMoreFiltersOpen}>
          <PopoverTrigger asChild>
            <Button variant="outline" size="sm" className="h-8" data-testid="library-more-filters">
              <SlidersHorizontal className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
              更多筛选
            </Button>
          </PopoverTrigger>
          <PopoverContent align="end" className="w-80 space-y-3" aria-label="更多筛选"
            onOpenAutoFocus={(event) => event.preventDefault()}>
            <FilterPills title="文件状态" options={LIFECYCLE_OPTIONS} value={lifecycleFilter} onChange={setLifecycleFilter} />
            <FilterPills title="原文件" options={STORAGE_OPTIONS} value={storageStatusFilter} onChange={setStorageStatusFilter} />
            {isAdmin ? <>
            <FilterPills title="资料核对" options={[
              { value: ALL, label: "全部" }, { value: "needs_attention", label: "待处理" },
              { value: "reviewed_with_limits", label: "已核对，仍有限制" },
              { value: "clear", label: "暂无维护待办" },
            ]} value={qualityFilter ?? ALL} onChange={v => { setPage(1); setQualityFilter(v === ALL ? undefined : v as LibraryFileQuery["quality_state"]); }} />
            <FilterPills
              title="文档身份"
              options={IDENTITY_OPTIONS}
              value={identityFilter ?? ALL}
              onChange={(v) => setIdentityFilter(v === ALL ? undefined : v as LibraryFileQuery["identity_state"])}
            />
            <FilterPills
              title="整理成果"
              options={KNOWLEDGE_OPTIONS}
              value={documentKnowledgeFilter ?? ALL}
              onChange={(v) => setDocumentKnowledgeFilter(v === ALL ? undefined : v as DocumentKnowledgeFilter)}
            />
            </> : null}
            <div className="flex items-center justify-between border-t pt-3">
              <Button variant="ghost" size="sm" className="h-7 px-2" onClick={resetMoreFilters}>
                恢复默认
              </Button>
              <Button size="sm" className="h-7" onClick={() => setMoreFiltersOpen(false)}>
                完成
              </Button>
            </div>
          </PopoverContent>
        </Popover>
        <Button variant="outline" size="sm" className="h-8" onClick={() => void loadFiles()}>
          刷新
        </Button>
      </div>
      {filterChips.length > 0 ? (
        <div className="-mt-1 mb-3 flex shrink-0 flex-wrap items-center gap-1.5" data-testid="library-filter-chips">
          {filterChips.map((chip) => (
            <span
              key={chip.key}
              className="inline-flex items-center gap-1 rounded-full border border-border bg-secondary px-2 py-0.5 text-xs"
              data-testid={`library-filter-chip-${chip.key}`}
            >
              {chip.label}
              <button
                type="button"
                className="rounded-full text-muted-foreground hover:text-foreground"
                aria-label={`移除筛选 ${chip.label}`}
                onClick={chip.clear}
              >
                <X className="h-3 w-3" aria-hidden="true" />
              </button>
            </span>
          ))}
          <button
            type="button"
            className="text-xs text-primary hover:underline"
            onClick={clearAllFilters}
          >
            清除筛选
          </button>
        </div>
      ) : null}

      {loading ? (
        <div className="flex justify-center py-12">
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
        </div>
      ) : files.length === 0 ? (
        <div className="flex justify-center py-12 text-caption-light text-muted-foreground">
          暂无文件
        </div>
      ) : (
        <>
          <div className="file-table-scroll">
            <Table className="text-caption-light min-w-[600px]">
              <TableHeader>
                <TableRow>
                  {batchEnabled && <TableHead className="w-10"><input type="checkbox" aria-label="全选本页可修改文件" disabled={selectionBusy || !files.some(canSelectFile)}
                    checked={files.some(canSelectFile) && files.filter(canSelectFile).every(f => checked.has(f.file_id))}
                    onChange={e => { batchOperation.current = null; setChecked(previous => {
                      const next = new Map(previous); files.filter(canSelectFile).forEach(f => e.target.checked ? (next.size < 100 && next.set(f.file_id, f)) : next.delete(f.file_id)); return next;
                    }); }}/></TableHead>}
                  <TableHead>文件名</TableHead>
                  <TableHead className="w-[92px]">类型</TableHead>
                  {isSystemKb ? <TableHead className="w-[112px] whitespace-nowrap">来源</TableHead> : null}
                  <TableHead className="w-[176px] whitespace-nowrap">能否问答</TableHead>
                  <TableHead className="w-[200px] whitespace-nowrap">{isAdmin ? "资料核对" : "使用提示"}</TableHead>
                  <TableHead className="w-[104px] whitespace-nowrap">上传时间</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {files.map((file) => {
                  const sourceAvailability = getFileAvailabilityLabel(file);
                  const documentId = file.document_knowledge_summary?.document_id || "";
                  const cell: LibraryDocumentKnowledgeCell = resolveLibraryDocumentKnowledgeCell({
                    availability: file.document_knowledge_summary?.availability,
                    sourceQaState: file.document_source_qa_summary?.state,
                    projection: documentId ? projections[documentId] : null,
                    projectionEnabled: enableDocumentKnowledgeProjection && !file.is_authoring_attachment,
                    projectionLoading,
                    projectionFailed,
                    hasDocument: Boolean(documentId),
                  });
                  const qaStatus = resolveLibraryQaStatus(file, cell);
                  const memberUsage = file.document_quality?.state === "not_applicable"
                    ? qualityStateLabel("not_applicable")
                    : file.document_quality?.issues.filter(isLibraryUsageIssue).map(issue => issue.title).join("；");
                  const qaTitle = file.doc_id && !file.is_authoring_attachment
                    ? `原文件已上传；${qaStatus.detail ?? qaStatus.label}`
                    : sourceAvailability.detail;
                  return (
                  <TableRow
                    key={file.file_id}
                    data-testid={`library-file-row-${file.file_id}`}
                    className={cn(
                      "cursor-pointer hover:bg-secondary",
                      file.file_id === selectedFileId && "bg-secondary"
                    )}
                    onClick={() => onSelectFile(file)}
                  >
                    {batchEnabled && <TableCell onClick={e => e.stopPropagation()}>
                      <input type="checkbox" aria-label={`选择 ${file.original_name}`} checked={checked.has(file.file_id)} disabled={selectionBusy || !canSelectFile(file) || (checked.size >= 100 && !checked.has(file.file_id))} onChange={e => {
                        batchOperation.current = null; setChecked(previous => { const next = new Map(previous);
                          if (e.target.checked) next.set(file.file_id, file); else next.delete(file.file_id); return next; });
                      }}/>
                    </TableCell>}
                    <TableCell className="max-w-[240px]">
                      <span className="flex items-center gap-1.5">
                        <span className="truncate" title={file.original_name}>
                          {file.original_name}
                        </span>
                        {file.document_identity_conflict ? <Badge variant="warning" title={file.document_identity_conflict.message}>主体待核对</Badge> : null}
                        {file.visibility_scope === "system" && !isSystemKb && (
                          <Badge variant="info" className="shrink-0 text-[10px] px-1 py-0 h-4">
                            系统
                          </Badge>
                        )}
                      </span>
                    </TableCell>
                    <TableCell className="whitespace-nowrap">
                      {file.doc_type ? <Badge variant={file.doc_type === "drug_label" ? "info" : file.doc_type === "paper" ? "accent" : "secondary"} className="whitespace-nowrap text-[11px] px-1.5 py-0 h-5">{documentTypeLabel(file.doc_type)}</Badge> : <span className="text-muted-foreground">-</span>}
                    </TableCell>
                    {isSystemKb ? (
                      <TableCell className="whitespace-nowrap">
                        <Badge variant="outline" className="text-[11px] px-1.5 py-0 h-5" data-testid="library-file-source">
                          {systemSourceLabel(file.source_channel)}
                        </Badge>
                      </TableCell>
                    ) : null}
                    <TableCell>
                      <QaStatusCell
                        status={qaStatus}
                        title={qaTitle}
                        sourceLine={sourceProblemLine(sourceAvailability.label)}
                        cell={cell}
                        hasDocument={Boolean(documentId)}
                      />
                    </TableCell>
                    <TableCell data-testid="library-file-quality" className="text-xs">
                      {!isAdmin
                        ? (memberUsage || "—")
                        : file.document_quality ? <div className="space-y-1">
                        <span className={file.document_quality.state === "needs_attention" ? "text-warning-fg" : "text-muted-foreground"}>
                          {qualityStateLabel(file.document_quality.state)}
                        </span>
                        {file.document_quality.issues.length > 0 && <p className="text-muted-foreground">
                          {file.document_quality.issues.map(issue => issue.title).join("；")}
                        </p>}
                      </div> : <span className="text-muted-foreground">暂未取得核对状态</span>}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-muted-foreground">{formatDate(file.created_at)}</TableCell>
                  </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
          <DataTablePagination
            page={page}
            pageSize={pageSize}
            total={total}
            onPageChange={setPage}
            onPageSizeChange={(ps) => {
              setPageSize(ps);
              setPage(1);
            }}
            pageSizeOptions={[10, 20, 50]}
          />
        </>
      )}
    </div>
  );
}
