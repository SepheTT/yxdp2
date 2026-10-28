"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ChevronDown, Filter, FolderInput, Loader2, Pencil, Search } from "lucide-react";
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
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
/* 格式图标 / 类型文字抽到公共件（用户口径 2026-09-30：切片预览面板标题前的图标要和列表对应，
   别的类型也要有对应图标）—— 两个地方共用同一份映射。
   2026-10-13：「类型」列改回显示文档类型（见下面那格注释），列表里只剩文件名前那枚格式图标用
   `FileFormatIcon`，`fileFormatOf` 的文字映射列表这边不再用（切片预览面板仍在用，映射本身没删）。 */
import { FileFormatIcon } from "@/components/library/file-format-icon";

/**
 * （格式图标与「类型」文字已抽到 `@/components/library/file-format-icon`：
 * 5 张本地 PNG（pdf / doc / xls / ppt / 通用），未知扩展名落到通用图标，显示 21×25。
 * 切片预览面板复用同一份，两个地方不会再出现图标不一致。）
 */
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
/* 标签胶囊的配色/形状是单一来源（列表两列 + 切片预览面板共用）。 */
import {
  DocumentKnowledgePrimaryChip,
  MOCK_BADGE_CLASS,
  mockBadgeTone,
} from "@/components/library/document-knowledge-chip";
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
  /* 第二参把这一行的「文档知识」标签一起交出去：切片预览面板要显示同一枚标签
     （用户口径 2026-10-12），而标签是按行算出来的，页面那边没有这份数据。 */
  onSelectFile: (file: LibraryFile, knowledgeCell?: LibraryDocumentKnowledgeCell) => void;
  onRefreshSelectedFile?: (file: LibraryFile) => void;
  onFilesChanged?: () => void;
  initialSearchText?: string;
  /** Seeds the 文档知识 filter from the URL so a deep link lands filtered. */
  initialDocumentKnowledge?: DocumentKnowledgeFilter;
  /**
   * Seeds the 文件类型 filter from the URL.
   *
   * 新建对话页那四张卡（搜指南/搜药品/搜法规/搜专家共识）就是深链进 `?doc_type=…` 的，
   * 落地时必须让筛选栏也跟着选中，否则用户看到的是"整库列表 + 空筛选"，与点进来的意图不符
   * （用户口径 2026-10-13："筛选栏文件类型也应同步选中对应类型"）。只做初值：
   * 之后用户在筛选栏里改选由组件自己的 state 接管，不回写 URL。
   */
  initialDocType?: string;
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
  /**
   * 能不能把文件行拖到左侧目录树换文件夹（用户口径 2026-09-29："曜智云的文件行能拖，抄过来"）。
   * 由页面按角色传入（admin/member 才给拖）——刻意不做成 `useAuth()`：FileTable 是纯展示组件，
   * 现有的 DOM 测试都是不带 AuthProvider 直接渲染的。
   */
  canDragFiles?: boolean;
  /**
   * 行尾「操作」列的内容（用户口径 2026-09-29："复刻这个 UI 的目录和文件板块…只复刻有的功能"
   * → 选"加「操作」列 + 行内 ⋮ 菜单"）。
   * 做成 render prop 而不是往这里塞一堆回调：回收状态、文档知识流程、角色都在页面手里，
   * 表格只负责给它留一格。不传就没有内容（现有的 DOM 测试就是不带它直接渲染的）。
   */
  renderRowActions?: (file: LibraryFile) => ReactNode;
  /**
   * 用户口径（2026-09-29）："文件列表底部共多少条，放到头部文件列表标题后面" ——
   * 总数通过这个回调交给页面，由页面渲染在面板标题旁（表格自己不画面板头）。
   */
  onTotalChange?: (total: number) => void;
  /** Reuse this table's one projection request in the selected file detail. */
  onSelectedDocumentProjection?: (
    projection: LibraryDocumentProjection | null,
    state: { loading: boolean; failed: boolean },
  ) => void;
};

type FileLoadOptions = {
  background?: boolean;
  /** 追加下一页（滚动到底部自动加载）；不带就是重载第一页。 */
  append?: boolean;
};

/**
 * 每批加载条数（用户口径 2026-09-29："文件列表改成滚动到底部自动加载分页"）。
 * 原来的「每页 20 + 上一页/下一页」整块换成滚动加载，批大小固定 20。
 */
const FILE_BATCH_SIZE = 20;
/** 滚动到底部提前多少像素开始加载下一页。 */
const FILE_AUTOLOAD_THRESHOLD_PX = 120;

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

/**
 * 筛选下拉的「已改动」高亮（用户口径 2026-10-13）：
 * "知识库页面，下拉筛选，如果选中的情况下，就是在非全部的情况下，我希望它的字体可以变色，就是变蓝，
 *  然后边框也变蓝，目的就是为了让人知道这个地方被改变了"。
 *
 * 判据用「值 ≠ 该筛选的默认值」，而不是「值 ≠ 全部」：生命周期默认就是"活跃"、可用性默认就是"可用"，
 * 一进页面按"非全部"判会把这两项直接标蓝，看着像页面被筛过；按默认值比则**初始全灰、任何改动即蓝**。
 * 要改成"只要不是全部就蓝"：把各调用处的判据换成 value !== "all" 即可。
 *
 * `!` 是必须的：SelectTrigger 基类带 `border-input`，各处又都写了 `text-[#7C8A9E]`，同权重下要靠 `!` 才压得住。
 * 「更多筛选」那颗 Popover 触发器也用它 —— 索引状态藏在那层里，不标出来用户根本不知道里面被改过。
 */
function filterTone(active: boolean): string {
  return active ? "!border-[#1677ff] !text-[#1677ff]" : "";
}

/* 「文档知识 / 处理状态」两列的标签胶囊见 `document-knowledge-chip.tsx`（单一来源）。 */

/** One row's 文档知识 cell. Structure is fixed so the two lines never jump. */
function DocumentKnowledgeCell({ cell }: { cell: LibraryDocumentKnowledgeCell }) {
  return (
    <div className="flex min-h-[37px] flex-col justify-center gap-0.5" data-testid="document-knowledge-cell">
      <div className="flex items-center gap-1.5">
        <DocumentKnowledgePrimaryChip cell={cell} testId="document-knowledge-primary" />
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
          {/* 用户口径（2026-09-29）："文档知识标签下面的小字别倾斜字体了，字号缩小，
              颜色浅灰和旁边时间列表颜色是一样的" —— 去掉 italic、11px → 10px、颜色取时间列同一档 #7C8A9E
              （原来是 text-muted-foreground #5A6B82，比时间列深）。 */}
          <span
            className="whitespace-nowrap text-[10px] leading-4 text-[#7C8A9E]"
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
  initialDocType,
  refreshKey,
  enableDocumentKnowledgeProjection = false,
  onDocumentTaskActivity,
  onSelectedDocumentProjection,
  canDragFiles = false,
  renderRowActions,
  onTotalChange,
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
  const [loading, setLoading] = useState(false);
  /** 追加下一页时的加载态（首屏/筛选重载用 loading）。 */
  const [loadingMore, setLoadingMore] = useState(false);
  /** 已加载到第几页；用 ref 而不是 state —— 它进了 loadFiles 依赖就会每次追加后重跑首屏 effect。 */
  const pageRef = useRef(1);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [searchText, setSearchText] = useState(initialSearchText ?? "");
  const [lifecycleFilter, setLifecycleFilter] = useState<string>("active");
  const [storageStatusFilter, setStorageStatusFilter] = useState<string>("usable");
  const [indexFilter, setIndexFilter] = useState<string | undefined>(undefined);
  const [identityFilter, setIdentityFilter] = useState<LibraryFileQuery["identity_state"]>(undefined);
  const [docTypeFilter, setDocTypeFilter] = useState<string | undefined>(initialDocType);
  // 初值只在挂载时生效；而"已经在知识库页面、再点另一个 ?doc_type=… 链接"是同路由换
  // searchParams，组件不重挂，所以再跟随一次。只在 URL 的值真的变了时才覆盖：
  // 这样用户在筛选栏里手动改选（URL 不动）不会被抢回来。
  useEffect(() => {
    if (initialDocType === undefined) return;
    setDocTypeFilter(initialDocType);
  }, [initialDocType]);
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
    const append = options.append === true;
    // 追加：取下一页；否则：回到第一页。后台刷新（处理中的文件）按"已加载的条数"一次性重取，
    // 这样用户已经滚出来的那些行会原地更新，而不是被缩回第一批。
    const targetPage = append ? pageRef.current + 1 : 1;
    const targetSize = append
      ? FILE_BATCH_SIZE
      : background
        ? Math.min(pageRef.current * FILE_BATCH_SIZE, 100)
        : FILE_BATCH_SIZE;
    if (append) setLoadingMore(true);
    else if (!background) setLoading(true);
    try {
      const query: LibraryFileQuery = {
        category,
        page: targetPage,
        page_size: targetSize,
      };
      if (category === "my_files" || category === "system_knowledge_base") {
        // 用户口径（2026-09-29）："只显示根下这一层" —— 选中虚拟根（folderId 为 null）时只列**直属**文件。
        // 后端的分支：不带 folder_id ⇒ 整个范围（含子文件夹）；`folder_id=""` ⇒ 仅根层（folder_id IS NULL）。
        query.folder_id = folderId ?? "";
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
      if (append) {
        setFiles((prev) => {
          const seen = new Set(prev.map((f) => f.file_id));
          return [...prev, ...res.items.filter((f) => !seen.has(f.file_id))];
        });
      } else {
        setFiles(res.items);
      }
      pageRef.current = targetPage;
      setTotal(res.total);
    } catch (err: any) {
      if (!background && !append) {
        toast.error(err?.status === 403 ? "没有权限查看此文件夹的内容" : "加载文件列表失败");
      }
    } finally {
      if (append) {
        setLoadingMore(false);
      } else if (!background) {
        setLoading(false);
        setFileLoadToken((token) => token + 1);
      }
    }
  // 上游把这行的依赖写成 [page, pageSize, …, identityFilter, …]；本地 UI v2 改成无限滚动（append）后
  // 已经没有 page/pageSize 状态（取上游那侧会引用不存在的 setPage），但 identityFilter 必须补进来 ——
  // 上面的查询体里有 `if (identityFilter) query.identity_state = identityFilter`。
  }, [category, folderId, scope, searchText, lifecycleFilter, storageStatusFilter, indexFilter, docTypeFilter, identityFilter, documentKnowledgeFilter, refreshKey]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  // 把总数报给页面（渲染在「文件列表」标题后面）。
  useEffect(() => {
    onTotalChange?.(total);
  }, [total, onTotalChange]);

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

  // 上游新增（2026-10 合并）：选中行的数据被刷新后回传给详情面板。
  useEffect(() => {
    const selected = files.find((item) => item.file_id === selectedFileId);
    if (selected) onRefreshSelectedFile?.(selected);
  }, [files, selectedFileId, onRefreshSelectedFile]);

  // 滚动到底部自动加载下一页（原来是「每页 20 + 上一页/下一页」）。
  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (loading || loadingMore) return;
    if (files.length >= total) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight > FILE_AUTOLOAD_THRESHOLD_PX) return;
    void loadFiles({ append: true });
  }, [files.length, total, loading, loadingMore, loadFiles]);

  // 第一批没把容器撑出滚动条时（条数少 / 面板很高），滚不动就永远触发不到 onScroll，
  // 所以在每次加载后补一次"容器还没满就继续取下一页"，直到撑满或取完。
  useEffect(() => {
    // 本地口径：加载后若容器还没撑出滚动条就继续取下一页（上游这里的「筛选项变化时 setPage(1)」
    // 属于分页版实现，本地无限滚动没有 page 状态，故不并入）。
    const el = scrollRef.current;
    if (!el || loading || loadingMore) return;
    if (files.length >= total) return;
    if (el.scrollHeight > el.clientHeight + FILE_AUTOLOAD_THRESHOLD_PX) return;
    void loadFiles({ append: true });
  }, [files.length, total, loading, loadingMore, loadFiles]);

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
        // the current one ??that is how page 1's counts ended up on page 2.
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
    FILE_NOT_AVAILABLE: "文件已删除或不可用", DOCUMENT_TYPE_NOT_EDITABLE: "此类文件不支持修改类型",
    DOC_TYPE_CHANGE_FAILED: "修改未完成，请重试", FEATURE_DISABLED: "系统知识库未启用",
    IDENTITY_OPERATION_CONFLICT: "本次操作与已有记录冲突，请重新选择",
  };

  return (
    <div className="file-table-container">
      {/* 2026-10-18 用户口径：批量操作三颗按钮（修改类型 / 移动 / 删除）放到筛选条
          「更多筛选」后面并整体居右；「修改类型」不再在筛选条下面展开内联输入区，
          改为弹窗（见本组件末尾的两个 Dialog）。 */}
      <div className="file-table-toolbar">
        <div className="relative">
          {/* 参考稿：放大镜左内距 12px、占位文字左内距 41px、文字 12px 档；我们原来是 icon left 8.75 / pl-8(28px) / 13px。 */}
          <Search
            className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <Input
            placeholder="搜索文件名、关键词…"
            className="h-[30px] w-[240px] pl-[33px] text-[11px] text-[#7C8A9E] placeholder:text-[#7C8A9E]"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
          />
        </div>
        {/* 2026-10-18 用户口径：批量操作三颗按钮从搜索框后面挪到「更多筛选」后面并居右。 */}
        <Select
          value={storageStatusFilter}
          onValueChange={setStorageStatusFilter}
        >
          <SelectTrigger className={`h-[30px] w-[108px] gap-1 px-2 text-[11px] font-medium text-[#7C8A9E] ${filterTone(storageStatusFilter !== "usable")}`} data-testid="library-storage-filter">
            <span>可用性：</span>
            <SelectValue placeholder="全部" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="usable">可用</SelectItem>
            <SelectItem value="all">全部</SelectItem>
            <SelectItem value="available">正常</SelectItem>
            <SelectItem value="missing">缺失</SelectItem>
            <SelectItem value="unknown">待确认</SelectItem>
          </SelectContent>
        </Select>
        {/* 稿子这一排是「4 个筛选 + 更多筛选」。我们比稿子多一个筛选（索引状态），把它放进「更多筛选」里。 */}
        <Select
          value={docTypeFilter ?? "__all__"}
          onValueChange={(v) => setDocTypeFilter(v === "__all__" ? undefined : v)}
        >
          <SelectTrigger className={`h-[30px] w-[112px] gap-1 px-2 text-[11px] font-medium text-[#7C8A9E] ${filterTone(Boolean(docTypeFilter))}`} data-testid="library-doc-type-filter">
            <span>文件类型：</span>
            <SelectValue placeholder="全部" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__all__">全部</SelectItem>
            {DOCUMENT_TYPES.map(t => <SelectItem key={t.value} value={t.value}>{t.label}{t.value === "drug_label" ? "（含候选）" : ""}</SelectItem>)}
          </SelectContent>
        </Select>
        {/* 本地 UI v2 把筛选收进「更多筛选」弹层（上游把「索引状态」直接摊在筛选条上，
            并新增了「文档身份」下拉 + 刷新按钮）。这里维持本地布局；「文档身份」按上游口径
            （全部身份/待核对/已确认/待复核）也收进这个弹层 —— 它是「待核对」文档的唯一入口，
            不接进来就没有 UI 能筛出待核对的文件。 */}
        <Popover>
          <PopoverTrigger asChild>
            <Button variant="outline" className={`h-[30px] w-[105px] justify-center gap-1 px-2 text-[11px] font-medium text-[#7C8A9E] ${filterTone(Boolean(indexFilter))}`}>
              <Filter className="size-3.5" aria-hidden="true" />
              更多筛选
            </Button>
          </PopoverTrigger>
          <PopoverContent align="end" className="w-[220px] space-y-2 p-3">
            {/* 2026-10-17 用户口径：「文档知识」和「状态」两个筛选从筛选条收进这里。 */}
            <div className="text-[12px] text-muted-foreground">文档知识</div>
            <Select
              value={documentKnowledgeFilter ?? "all"}
              onValueChange={(v) => setDocumentKnowledgeFilter(v === "all" ? undefined : (v as DocumentKnowledgeFilter))}
            >
              <SelectTrigger className={`h-8 w-full text-caption-light ${filterTone(Boolean(documentKnowledgeFilter))}`} data-testid="library-document-knowledge-filter">
                <SelectValue placeholder="全部" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部</SelectItem>
                <SelectItem value="available">具备文档知识</SelectItem>
                <SelectItem value="none">未建立</SelectItem>
              </SelectContent>
            </Select>
            <div className="text-[12px] text-muted-foreground">状态</div>
            <Select
              value={lifecycleFilter}
              onValueChange={setLifecycleFilter}
            >
              <SelectTrigger className={`h-8 w-full text-caption-light ${filterTone(lifecycleFilter !== "active")}`} data-testid="library-lifecycle-filter">
                <SelectValue placeholder="全部" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="active">活跃</SelectItem>
                <SelectItem value="all">全部</SelectItem>
                <SelectItem value="archived">已归档</SelectItem>
                <SelectItem value="deleted">已删除</SelectItem>
              </SelectContent>
            </Select>
            <div className="text-[12px] text-muted-foreground">文档身份</div>
            <Select
              value={identityFilter ?? "__all__"}
              onValueChange={(v) => setIdentityFilter(v === "__all__" ? undefined : (v as LibraryFileQuery["identity_state"]))}
            >
              <SelectTrigger className={`h-8 w-full text-caption-light ${filterTone(Boolean(identityFilter))}`} data-testid="library-identity-filter">
                <SelectValue placeholder="全部身份" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">全部身份</SelectItem>
                <SelectItem value="awaiting_review">待核对</SelectItem>
                <SelectItem value="confirmed">已确认</SelectItem>
                <SelectItem value="needs_review">待复核</SelectItem>
              </SelectContent>
            </Select>
            <div className="text-[12px] text-muted-foreground">索引状态</div>
            <Select
              value={indexFilter ?? "__all__"}
              onValueChange={(v) => setIndexFilter(v === "__all__" ? undefined : v)}
            >
              <SelectTrigger className={`h-8 w-full text-caption-light ${filterTone(Boolean(indexFilter))}`} data-testid="library-index-filter">
                <SelectValue placeholder="全部" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">全部</SelectItem>
                <SelectItem value="success">成功</SelectItem>
                <SelectItem value="pending">待处理</SelectItem>
                <SelectItem value="failed">失败</SelectItem>
              </SelectContent>
            </Select>
          </PopoverContent>
        </Popover>
        {/* 2026-10-19 用户口径（参考图）：三颗按钮改成"浅色胶囊"样式 —— 修改=淡蓝底蓝字、
            移动=淡青底蓝字、删除=淡粉底红字，圆角 10、无描边；**不再有选中/未选中两种外观**
            （原来选中时描边与文字变蓝的那套去掉；无选中时仅靠 disabled 的透明度区分可点性）。 */}
        <div className="ml-auto flex items-center gap-2" data-testid="library-batch-actions">
          <Button size="sm" variant="ghost" className="h-[30px] gap-1.5 rounded-[10px] border-0 bg-[#EBF2FE] px-3 text-[12px] font-medium text-[#0B73FE] shadow-none hover:bg-[#E1EBFD] hover:text-[#0B73FE]" disabled={!checked.size || selectionBusy || ![...checked.values()].some(canEditType)} onClick={() => {
            setTypeEditorOpen(true); setBatchResult(null); setBatchError("");
          }}><Pencil className="size-3.5 shrink-0" aria-hidden="true" />修改类型</Button>
          <BatchFileActions key={`${category}:${scope}:${folderId}:${currentUserId}:${isAdmin}`} files={[...checked.values()]} currentUserId={currentUserId}
            isAdmin={isAdmin} category={category} scope={scope} disabled={selectionBusy || typeEditorOpen}
            onBusyChange={setFileActionBusy} onComplete={async successfulIds => {
              setChecked(previous => new Map([...previous].filter(([id]) => !successfulIds.includes(id))));
              if (onFilesChanged) onFilesChanged(); else await loadFiles();
            }} />
        </div>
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
          <div className="file-table-scroll" ref={scrollRef} onScroll={handleScroll}>
            {/* 横向滚动必须落在**外层**这个容器上（用户口径 2026-09-30："屏幕宽度缩小后，
                文件列表显示不全，虽然可以横向滚动，但是缺少横向滚动条"）。
                根因：shadcn 的 Table 自带一层 `div[data-slot=table-container]`，它的
                `relative w-full overflow-x-auto` 才是真正横滚的盒子，而它的高度等于整张表
                （行多则几百 px），横向滚动条被顶到表格最底端，屏幕上根本看不到；
                外层 .file-table-scroll 因为内层自己滚了，scrollWidth 等于 clientWidth，
                于是它也不出条。
                修法在内层盒子上关掉横滚（library.css 里 `.file-table-scroll > [data-slot="table-container"]`），
                overflow 交给外层：外层高度就是面板高度，横向滚动条钉在面板底边、始终可见。 */}
            <Table className="text-caption-light min-w-[600px] [&_td]:py-[6px] [&_th]:font-medium">
              <TableHeader>
                {/* 用户口径（2026-09-29）："UI 图的背景色和文件列表表头背景色都很浅，你核对下"。
                    实测（多点取中位数，_yxdp2-local/tmp/bg-compare.js）：
                      参考稿：页面底 #F2F7FD、表头行底 #F2F7FE、面板内底 #F9FCFE —— 表头 ≈ 页面底（只差 1 档），
                              面板内底最亮；
                      我们改前：页面底 #F5F9FE、表头行底 #F1F5FD、面板内底 #FFFFFF —— 表头比页面底**暗 4 档**，
                              所以看起来是一条深带子。
                    按稿子的相对关系修正：表头底改为比本页页面底再深 1 档 ⇒ #F4F8FE。
                    合并取舍：底色/注释按本地 UI v2；勾选框的判据与 busy 用上游改名后的
                    canSelectFile / selectionBusy（与下表逐行勾选框同一套谓词）。 */}
                <TableRow className="bg-[#F4F8FE] hover:bg-[#F4F8FE]">
                  {batchEnabled && <TableHead className="w-10"><input type="checkbox" aria-label="全选本页可修改文件" disabled={selectionBusy || !files.some(canSelectFile)}
                    checked={files.some(canSelectFile) && files.filter(canSelectFile).every(f => checked.has(f.file_id))}
                    onChange={e => { batchOperation.current = null; setChecked(previous => {
                      const next = new Map(previous); files.filter(canSelectFile).forEach(f => e.target.checked ? (next.size < 100 && next.set(f.file_id, f)) : next.delete(f.file_id)); return next;
                    }); }}/></TableHead>}
                  <TableHead>文件名</TableHead>
                  <TableHead className="w-[92px]">类型</TableHead>
                  <TableHead className="w-[80px]">大小</TableHead>
                  <TableHead className="w-[118px] whitespace-nowrap">处理状态</TableHead>
                  <TableHead className="w-[150px] whitespace-nowrap">文档知识</TableHead>
                  <TableHead className="w-[104px] whitespace-nowrap">时间</TableHead>
                  <TableHead className="w-[56px] text-right">操作</TableHead>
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
                    onClick={() => onSelectFile(file, cell)}
                    /* 用户口径（2026-09-29）："曜智云的文件行能拖到左树换文件夹，抄过来" ——
                       载荷里带上该文件的 visibility_scope，树那边才能拒绝跨范围（个人 ↔ 系统）的投放；
                       只读账号（viewer）不给拖。 */
                    draggable={canDragFiles}
                    title={canDragFiles ? "拖到左侧目录可移动文件" : file.original_name}
                    onDragStart={(e) => {
                      e.dataTransfer.setData(
                        "application/x-yxdp2-library-dnd",
                        JSON.stringify({
                          kind: "file",
                          fileId: file.file_id,
                          scope: file.visibility_scope,
                        }),
                      );
                      e.dataTransfer.effectAllowed = "move";
                    }}
                  >
                    {batchEnabled && <TableCell onClick={e => e.stopPropagation()}>
                      <input type="checkbox" aria-label={`选择 ${file.original_name}`} checked={checked.has(file.file_id)} disabled={selectionBusy || !canSelectFile(file) || (checked.size >= 100 && !checked.has(file.file_id))} onChange={e => {
                        batchOperation.current = null; setChecked(previous => { const next = new Map(previous);
                          if (e.target.checked) next.set(file.file_id, file); else next.delete(file.file_id); return next; });
                      }}/>
                    </TableCell>}
                    <TableCell className="max-w-[280px]">
                    {/* 图标与文件名的间距：参考稿实测 20px（图标右缘 779 → 文字左缘 800），
                        折到我们内容区比例 ×0.805 ≈ 16px；我们原来 gap-2 只有 7px，明显偏小。 */}
                      <span className="flex items-center gap-[16px]">
                        <FileFormatIcon name={file.original_name} />
                        <span className="truncate text-[#1B2A4A]" title={file.original_name}>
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
                      {/* 用户口径（2026-10-13）："把知识库类型[列]的 PDF 去掉，只保留原始标签比如其他、
                          药品说明书……" —— 「类型」列改回上游口径：显示**文档类型**徽标
                          （指南/论文/共识/制度/其他/药品说明书 + 批量改类型支持的全部取值），
                          不再显示文件格式（PDF / DOC / XLS…）。文件格式并没有丢：文件名前那枚
                          `FileFormatIcon` 就是它，格式文字再占一列纯属重复。
                          同时删掉文件名后面那枚 doc_type 徽标 —— 那是本地为了补"列里看不到类型"
                          临时挪过去的，列里恢复之后同一行会重复显示两遍。
                          徽标写法（variant 映射 + 空值 `-`）逐字用上游 origin/main 的那一版。 */}
                      {file.doc_type ? <Badge variant={file.doc_type === "drug_label" ? "info" : file.doc_type === "paper" ? "accent" : "secondary"} className="whitespace-nowrap text-[11px] px-1.5 py-0 h-5">{documentTypeLabel(file.doc_type)}</Badge> : <span className="text-muted-foreground">-</span>}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-[#7C8A9E] tabular-nums">{formatBytes(file.file_size_bytes)}</TableCell>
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
                        className={MOCK_BADGE_CLASS}
                        style={{
                          backgroundColor: mockBadgeTone(
                            ingestAvailability
                              ? statusBadgeVariant(ingestAvailability.tone)
                              : sourceAvailability.tone,
                          ).bg,
                          color: mockBadgeTone(
                            ingestAvailability
                              ? statusBadgeVariant(ingestAvailability.tone)
                              : sourceAvailability.tone,
                          ).fg,
                        }}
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
                    <TableCell className="whitespace-nowrap text-[#7C8A9E]">{formatDate(file.created_at)}</TableCell>
                    <TableCell className="w-[56px] text-right">{renderRowActions?.(file) ?? null}</TableCell>
                  </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
          {/* 用户口径（2026-09-29）："文件列表底部共多少页，放到头部文件列表标题后面" ——
              总数已经交给页面渲染在标题旁；这里只在**真的在追加下一页**时留一条极简加载提示。 */}
          {loadingMore ? (
            <div
              className="shrink-0 border-t border-[rgba(123,151,198,0.2)] px-4 py-1 text-[11px] text-[#7C8A9E]"
              data-testid="library-load-more-hint"
            >
              正在加载…
            </div>
          ) : null}
        </>
      )}

      {/* 2026-10-18 用户口径：点「修改类型」直接弹窗选类型 + 填原因（原来是筛选条下面
          展开一条内联输入区，容易和列表挤在一起）；确认后结果也走弹窗。 */}
      <Dialog open={typeEditorOpen} onOpenChange={(open) => {
        if (!open && !batchBusy) { setTypeEditorOpen(false); setBatchError(""); }
      }}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>修改类型</DialogTitle>
            <DialogDescription>
              将所选 {checked.size} 个文件的资料类型改为以下类型。此操作立即生效并留存审计记录；已有身份核对将需要复核。
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <label className="block space-y-1">
              <span className="text-[12px] text-muted-foreground">资料类型</span>
              <select
                aria-label="批量资料类型"
                className="h-9 w-full rounded-[8px] border border-border bg-surface px-2 text-[13px] text-foreground"
                disabled={batchBusy}
                value={batchType}
                onChange={e => {
                  setBatchType(e.target.value as DocumentType);
                  batchOperation.current = null;
                }}
              >
                {DOCUMENT_TYPES.map(t => <option key={t.value} value={t.value}>{t.label}</option>)}
              </select>
            </label>
            <label className="block space-y-1">
              <span className="text-[12px] text-muted-foreground">修改原因（必填）</span>
              <Input
                aria-label="修改原因"
                placeholder="例如：纠正误标"
                maxLength={500}
                value={batchReason}
                disabled={batchBusy}
                onChange={e => { setBatchReason(e.target.value); batchOperation.current = null; }}
              />
            </label>
            {batchError ? <p role="alert" className="text-sm text-danger-fg">{batchError}</p> : null}
          </div>
          <DialogFooter>
            <Button size="sm" variant="outline" disabled={batchBusy} onClick={() => { setTypeEditorOpen(false); setBatchError(""); }}>取消</Button>
            <Button size="sm" disabled={batchBusy || !batchReason.trim() || !checked.size} onClick={() => void applyBatchType()}>
              {batchBusy ? "正在修改…" : "确认修改"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(batchResult)} onOpenChange={(open) => { if (!open) setBatchResult(null); }}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>类型修改完成</DialogTitle>
            <DialogDescription>看完点「知道了」关闭。</DialogDescription>
          </DialogHeader>
          {batchResult ? (
            <div role="status" className="max-h-60 space-y-1 overflow-y-auto text-sm">
              <p>成功 {batchResult.success_count} 个，失败 {batchResult.failed_count} 个</p>
              {batchResult.results.filter(r => r.status === "failed").map(r => <p key={r.file_id}>
                {checked.get(r.file_id)?.original_name ?? r.file_id}：{failureLabels[r.reason ?? ""] ?? "修改未完成，请重试"}
              </p>)}
            </div>
          ) : null}
          <DialogFooter>
            <Button size="sm" onClick={() => setBatchResult(null)}>知道了</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
