"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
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
  type LibraryDocumentKnowledgeCell,
} from "@/lib/library-document-knowledge-column";
import { getFileAvailabilityLabel } from "@/components/library/storage-status";
import { ingestStageBadge, resolveAvailabilityState } from "@/lib/document-availability";
import { statusBadgeVariant } from "@/lib/badge-styles";
import BatchFileActions from "./BatchFileActions";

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

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(iso: string): string {
  if (!iso) return "-";
  const d = new Date(iso);
  return d.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

const PRIMARY_TONE_VARIANT = {
  none: "secondary",
  building: "info",
  failed: "warning",
  available: "success",
} as const;

/** One row's 文档知识 cell. Structure is fixed so the two lines never jump. */
function DocumentKnowledgeCell({ cell }: { cell: LibraryDocumentKnowledgeCell }) {
  return (
    <div className="flex min-h-[38px] flex-col justify-center gap-1" data-testid="document-knowledge-cell">
      <div className="flex items-center gap-1.5">
        {cell.primary.tone === "none" ? (
          <span className="text-caption-light text-muted-foreground" data-testid="document-knowledge-primary">
            {cell.primary.label}
          </span>
        ) : (
          <Badge
            variant={PRIMARY_TONE_VARIANT[cell.primary.tone]}
            className="text-[11px] px-1.5 py-0 h-5"
            data-testid="document-knowledge-primary"
          >
            {cell.primary.label}
          </Badge>
        )}
        {cell.primary.progressPercent !== null ? (
          <span className="text-[11px] tabular-nums text-muted-foreground" data-testid="document-knowledge-primary-progress">
            {cell.primary.progressPercent}%
          </span>
        ) : null}
      </div>
      {cell.primary.progressPercent !== null ? (
        <div className="h-1 w-16 overflow-hidden rounded-full bg-secondary">
          <div
            className="h-full rounded-full bg-primary"
            style={{ width: `${Math.min(100, cell.primary.progressPercent)}%` }}
          />
        </div>
      ) : null}
      {cell.secondary.kind === "skeleton" ? (
        <div className="h-4 w-20 animate-pulse rounded bg-secondary" data-testid="document-knowledge-secondary-skeleton" />
      ) : cell.secondary.kind === "empty" ? (
        <div className="h-4" aria-hidden="true" />
      ) : (
        <div className="flex items-center gap-1.5">
          <span
            className={cn(
              "whitespace-nowrap text-[11px] leading-4",
              cell.secondary.kind === "unavailable" ? "text-muted-foreground italic" : "text-muted-foreground",
            )}
            data-testid="document-knowledge-secondary"
          >
            {cell.secondary.label}
          </span>
          {cell.secondary.kind === "text" && cell.secondary.progressPercent !== null ? (
            <div className="h-1 w-12 overflow-hidden rounded-full bg-secondary">
              <div
                className="h-full rounded-full bg-primary"
                style={{ width: `${Math.min(100, cell.secondary.progressPercent)}%` }}
              />
            </div>
          ) : null}
        </div>
      )}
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
  const [searchText, setSearchText] = useState(initialSearchText ?? "");
  const [lifecycleFilter, setLifecycleFilter] = useState<string>("active");
  const [storageStatusFilter, setStorageStatusFilter] = useState<string>("usable");
  const [indexFilter, setIndexFilter] = useState<string | undefined>(undefined);
  const [identityFilter, setIdentityFilter] = useState<LibraryFileQuery["identity_state"]>(undefined);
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

  useEffect(() => {
    setChecked(new Map()); setTypeEditorOpen(false); setBatchResult(null); setBatchError("");
    setFileActionBusy(false);
    batchOperation.current = null;
  }, [category, folderId, scope, currentUserId, isAdmin]);

  useEffect(() => {
    setSearchText(initialSearchText ?? "");
  }, [initialSearchText]);

  const loadFiles = useCallback(async (options: FileLoadOptions = {}) => {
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
      }
      if ((category === "my_files" || category === "system_knowledge_base") && scope) {
        query.scope = scope as "system" | "user";
      }
      if (searchText.trim()) {
        query.q = searchText.trim();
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
      if (identityFilter) query.identity_state = identityFilter;
      if (docTypeFilter) {
        query.doc_type = docTypeFilter;
      }
      if (documentKnowledgeFilter) {
        query.document_knowledge = documentKnowledgeFilter;
      }
      const res = await listLibraryFiles(query);
      setFiles(res.items);
      setTotal(res.total);
    } catch (err: any) {
      if (!background) {
        toast.error(err?.status === 403 ? "没有权限查看此文件夹的内容" : "加载文件列表失败");
      }
    } finally {
      if (!background) {
        setLoading(false);
        setFileLoadToken((token) => token + 1);
      }
    }
  }, [page, pageSize, category, folderId, scope, searchText, lifecycleFilter, storageStatusFilter, indexFilter, docTypeFilter, identityFilter, documentKnowledgeFilter, refreshKey]);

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
    if (!hasProcessingFiles) return;
    const timer = window.setTimeout(() => {
      void loadFiles({ background: true });
    }, 2000);
    return () => window.clearTimeout(timer);
  }, [hasProcessingFiles, loadFiles, files]);

  useEffect(() => {
    const selected = files.find((item) => item.file_id === selectedFileId);
    if (selected) onRefreshSelectedFile?.(selected);
  }, [files, selectedFileId, onRefreshSelectedFile]);

  // Reset page when filters change
  useEffect(() => {
    setPage(1);
  }, [category, folderId, scope, searchText, lifecycleFilter, storageStatusFilter, indexFilter, docTypeFilter, identityFilter, documentKnowledgeFilter]);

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

  return (
    <div className="file-table-container">
      {batchEnabled && <div className="shrink-0 flex flex-wrap items-center gap-3 py-2">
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
      <div className="file-table-toolbar">
        <Input
          placeholder="搜索文件名"
          className="h-8 w-[160px] text-caption-light"
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
        />
        <Select
          value={documentKnowledgeFilter ?? "all"}
          onValueChange={(v) => setDocumentKnowledgeFilter(v === "all" ? undefined : (v as DocumentKnowledgeFilter))}
        >
          <SelectTrigger className="h-8 w-[130px] text-caption-light" data-testid="library-document-knowledge-filter">
            <SelectValue placeholder="文档知识" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">文档知识：全部</SelectItem>
            <SelectItem value="available">具备文档知识</SelectItem>
            <SelectItem value="none">未建立</SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={lifecycleFilter}
          onValueChange={setLifecycleFilter}
        >
          <SelectTrigger className="h-8 w-[100px] text-caption-light" data-testid="library-lifecycle-filter">
            <SelectValue placeholder="生命周期" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="active">活跃</SelectItem>
            <SelectItem value="all">全部</SelectItem>
            <SelectItem value="archived">已归档</SelectItem>
            <SelectItem value="deleted">已删除</SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={storageStatusFilter}
          onValueChange={setStorageStatusFilter}
        >
          <SelectTrigger className="h-8 w-[100px] text-caption-light" data-testid="library-storage-filter">
            <SelectValue placeholder="源文件" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="usable">可用</SelectItem>
            <SelectItem value="all">全部</SelectItem>
            <SelectItem value="available">正常</SelectItem>
            <SelectItem value="missing">缺失</SelectItem>
            <SelectItem value="unknown">待确认</SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={indexFilter ?? "__all__"}
          onValueChange={(v) => setIndexFilter(v === "__all__" ? undefined : v)}
        >
          <SelectTrigger className="h-8 w-[100px] text-caption-light" data-testid="library-index-filter">
            <SelectValue placeholder="索引状态" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__all__">全部</SelectItem>
            <SelectItem value="success">成功</SelectItem>
            <SelectItem value="pending">待处理</SelectItem>
            <SelectItem value="failed">失败</SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={docTypeFilter ?? "__all__"}
          onValueChange={(v) => setDocTypeFilter(v === "__all__" ? undefined : v)}
        >
          <SelectTrigger className="h-8 w-[100px] text-caption-light" data-testid="library-doc-type-filter">
            <SelectValue placeholder="文档类型" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__all__">全部</SelectItem>
            {DOCUMENT_TYPES.map(t => <SelectItem key={t.value} value={t.value}>{t.label}{t.value === "drug_label" ? "（含候选）" : ""}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={identityFilter ?? "__all__"} onValueChange={v => setIdentityFilter(v === "__all__" ? undefined : v as LibraryFileQuery["identity_state"])}>
          <SelectTrigger className="h-8 w-[110px]" data-testid="library-identity-filter"><SelectValue placeholder="文档身份" /></SelectTrigger>
          <SelectContent><SelectItem value="__all__">全部身份</SelectItem><SelectItem value="awaiting_review">待核对</SelectItem><SelectItem value="confirmed">已确认</SelectItem><SelectItem value="needs_review">待复核</SelectItem></SelectContent>
        </Select>
        <Button variant="outline" size="sm" className="h-8" onClick={() => void loadFiles()}>
          刷新
        </Button>
      </div>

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
                  <TableHead className="w-[80px]">大小</TableHead>
                  <TableHead className="w-[96px] whitespace-nowrap">处理状态</TableHead>
                  <TableHead className="w-[124px] whitespace-nowrap">文档知识</TableHead>
                  <TableHead className="w-[104px] whitespace-nowrap">时间</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {files.map((file) => {
                  const sourceAvailability = getFileAvailabilityLabel(file);
                  const ingestAvailability = file.doc_id && !file.is_authoring_attachment ? ingestStageBadge(file) : null;
                  const documentId = file.document_knowledge_summary?.document_id || "";
                  const cell: LibraryDocumentKnowledgeCell = file.is_authoring_attachment ? {
                    primary: { label: "不进知识库", tone: "none", progressPercent: null },
                    secondary: { kind: "empty" },
                  } : resolveLibraryDocumentKnowledgeCell({
                    availability: file.document_knowledge_summary?.availability,
                    sourceQaState: file.document_source_qa_summary?.state,
                    projection: documentId ? projections[documentId] : null,
                    projectionEnabled: enableDocumentKnowledgeProjection,
                    projectionLoading,
                    projectionFailed,
                  });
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
                        {file.visibility_scope === "system" && (
                          <Badge variant="info" className="shrink-0 text-[10px] px-1 py-0 h-4">
                            系统
                          </Badge>
                        )}
                      </span>
                    </TableCell>
                    <TableCell className="whitespace-nowrap">
                      {file.doc_type ? <Badge variant={file.doc_type === "drug_label" ? "info" : file.doc_type === "paper" ? "accent" : "secondary"} className="whitespace-nowrap text-[11px] px-1.5 py-0 h-5">{documentTypeLabel(file.doc_type)}</Badge> : <span className="text-muted-foreground">-</span>}
                    </TableCell>
                    <TableCell className="whitespace-nowrap tabular-nums">{formatBytes(file.file_size_bytes)}</TableCell>
                    <TableCell className="whitespace-nowrap">
                      {/* Upload completion and content readiness are different
                          facts. Durable documents show the canonical ingest
                          result; non-ingested attachments keep the source-file
                          availability contract. Source failures remain visible
                          below an ingest badge instead of being overwritten. */}
                      <Badge
                        variant={file.is_authoring_attachment && sourceAvailability.label === "可用"
                          ? "secondary" : ingestAvailability
                          ? statusBadgeVariant(ingestAvailability.tone)
                          : sourceAvailability.tone}
                        className="text-[11px] px-1.5 py-0 h-5"
                        data-testid="library-file-status"
                        title={ingestAvailability
                          ? `原文件已上传；${ingestAvailability.label}`
                          : sourceAvailability.detail}
                      >
                        {file.is_authoring_attachment && sourceAvailability.label === "可用"
                          ? "能力随附文件" : ingestAvailability?.label ?? sourceAvailability.label}
                      </Badge>
                      {ingestAvailability && sourceAvailability.label !== "可用" ? (
                        <div className="mt-1 text-[10px] text-danger-fg" data-testid="library-source-status">
                          源文件{sourceAvailability.label}
                        </div>
                      ) : null}
                    </TableCell>
                    <TableCell>
                      <DocumentKnowledgeCell cell={cell} />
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
