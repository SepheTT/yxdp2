"use client";

import { ReferenceSourceContext } from "./ReferenceSourceContext";
import { useContext, type ReactNode, type RefObject, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ChevronRight,
  Loader2,
  Maximize2,
  Minimize2,
  Search,
} from "lucide-react";
import { toast } from "sonner";

import {
  getLibraryParsedContent,
  getLibraryDocumentStructure,
  getLibraryParsedFigure,
  getLibraryParsedTable,
  fetchLibraryParsedFigureAsset,
  fetchLibraryStructureCandidateAsset,
  createLibraryFigureGraphRepair,
  createLibraryStructureRepair,
  getLibraryStructureRepairSourceLocation,
  getLibraryStructureRepair,
  reviewLibraryParsedFigure,
  type LibraryFile,
  type LibraryDocumentStructurePage,
  type LibraryParsedContentItem,
  type LibraryParsedContentPage,
  type LibraryParsedFigure,
  type LibraryStructureCandidate,
  type LibraryStructureRepair,
  type LibraryStructureRepairSourceLocation,
  type LibraryParsedTable,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { DocumentTableMatrixEditor } from "./DocumentTableMatrixEditor";
import {
  TABLE_MAX_PAYLOAD_BYTES,
  TABLE_INHERIT_MARKER,
  TABLE_MAX_COLUMNS,
  TABLE_MAX_ROWS,
  TABLE_MIN_COLUMNS,
  TABLE_MIN_ROWS,
  createEmptyTableMatrix,
  normalizeRepairList,
  normalizeRepairMatrix,
  tableRepairPayloadByteLength,
  validateTableMatrix,
} from "./document-table-matrix-editor";

import {
  LibrarySupplements,
  SupplementPageTools,
  SupplementUnitTools,
  SupplementText,
} from "./text-supplement/LibrarySupplements";

type Props = {
  onChanged?: () => void;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  file: LibraryFile;
  onOpenPreview?: (page: number | undefined, trigger: HTMLElement) => void;
  originalUnavailableReason?: string;
  returnFocusTo?: RefObject<HTMLElement>;
};

export function DocumentParsedContentDrawer({ open, onOpenChange, file, onChanged, returnFocusTo, ...preview }: Props) {
  const { user } = useAuth();
  const [supplementRevision, setSupplementRevision] = useState(0);
  const sourceKey = JSON.stringify([file.file_id, file.active_parse_run_id, file.active_retrieval_projection_id]);
  const content = open ? <DocumentParsedContentDrawerInner
    key={sourceKey}
    supplementRevision={supplementRevision}
    file={file}
    onChanged={onChanged}
    {...preview}
  /> : null;

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="!w-full !max-w-5xl gap-0 overflow-hidden" aria-describedby={undefined}
        onCloseAutoFocus={event => {
          const trigger = returnFocusTo?.current;
          if (!trigger?.isConnected) return;
          event.preventDefault();
          trigger.focus();
        }}>
        <SheetHeader className="shrink-0 border-b border-faint pe-12">
          <SheetTitle>识别内容 · {file.original_name}</SheetTitle>
        </SheetHeader>
        {content && user?.role === "admin"
          ? <LibrarySupplements key={sourceKey} file={file} onChanged={() => setSupplementRevision(v => v + 1)}>
            {content}
          </LibrarySupplements>
          : content}
      </SheetContent>
    </Sheet>
  );
}

function knownPage(page: number | null | undefined): number | undefined {
  return typeof page === "number" && Number.isInteger(page) && page > 0 ? page : undefined;
}

function chapterPages(node: LibraryDocumentStructurePage["nodes"][number]) {
  const start = knownPage(node.start_page_no);
  const end = knownPage(node.end_page_no);
  return { start, end: end && start && end >= start ? end : start };
}

function DocumentParsedContentDrawerInner({ file, supplementRevision, onChanged, onOpenPreview, originalUnavailableReason }: Omit<Props, "open" | "onOpenChange" | "returnFocusTo"> & { supplementRevision: number }) {
  const referenceSource = useContext(ReferenceSourceContext);
  const parentChanged = useRef(onChanged);
  parentChanged.current = onChanged;
  const { user } = useAuth();
  const showTechnical = user?.role === "admin";
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [directoryLoading, setDirectoryLoading] = useState(true);
  const [directoryError, setDirectoryError] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState<LibraryParsedContentPage | null>(null);
  const [pageNo, setPageNo] = useState<number>();
  const [structure, setStructure] = useState<LibraryDocumentStructurePage | null>(null);
  const [showDecorations, setShowDecorations] = useState(false);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [structureQuery, setStructureQuery] = useState("");
  const [jumpTarget, setJumpTarget] = useState<string | null>(null);
  const [rawKind, setRawKind] = useState<"all" | "text" | "table" | "figure">("all");
  const rawRequest = useRef(0);
  const directoryRequest = useRef(0);

  const loadRaw = useCallback(async (number?: number, cursor?: string) => {
    const token = ++rawRequest.current;
    setError(null);
    if (cursor) setLoadingMore(true);
    else {
      setPageNo(number);
      setPage(null);
      setLoading(true);
    }
    try {
      const result = await getLibraryParsedContent(file.file_id, { cursor, limit: 50, pageNo: number, referenceSource });
      if (rawRequest.current !== token) return;
      setPage(previous => cursor && previous ? { ...result, items: [...previous.items, ...result.items] } : result);
      return result;
    } catch (failure) {
      if (rawRequest.current === token) setError((failure as { status?: number })?.status === 403
        ? "你没有权限查看这份资料的识别内容。" : "识别内容暂时无法加载，请重试。");
    } finally {
      if (rawRequest.current === token) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  }, [file.file_id, referenceSource]);

  const loadStructure = useCallback(async (cursor?: string) => {
    const token = ++directoryRequest.current;
    setDirectoryLoading(true);
    setDirectoryError(false);
    try {
      const result = await getLibraryDocumentStructure(file.file_id, { cursor, limit: 50, referenceSource });
      if (directoryRequest.current !== token) return;
      setStructure(previous => cursor && previous ? {
        ...result,
        nodes: [...previous.nodes, ...result.nodes],
        units: [...previous.units, ...result.units],
        unresolved: [...previous.unresolved, ...result.unresolved],
      } : result);
    } catch {
      if (directoryRequest.current === token) setDirectoryError(true);
    } finally {
      if (directoryRequest.current === token) setDirectoryLoading(false);
    }
  }, [file.file_id, referenceSource]);

  useEffect(() => {
    void loadStructure();
    void loadRaw();
    return () => { rawRequest.current += 1; directoryRequest.current += 1; };
  }, [loadRaw, loadStructure]);

  const refreshAfterRepair = useCallback(async () => {
    parentChanged.current?.();
    await Promise.all([loadRaw(pageNo), loadStructure()]);
  }, [loadRaw, loadStructure, pageNo]);

  const handledSupplement = useRef(supplementRevision);
  useEffect(() => {
    if (handledSupplement.current === supplementRevision) return;
    handledSupplement.current = supplementRevision;
    void refreshAfterRepair();
  }, [supplementRevision, refreshAfterRepair]);

  useEffect(() => {
    if (!jumpTarget) return;
    const target = document.getElementById(jumpTarget);
    if (target) { target.scrollIntoView({ behavior: "smooth", block: "start" }); target.focus(); setJumpTarget(null); }
  }, [jumpTarget, page, rawKind, showDecorations]);

  const jumpToItem = async (item: LibraryParsedContentItem) => {
    setRawKind("all");
    setShowDecorations(true);
    const number = knownPage(item.page_no);
    const containsItem = (result: LibraryParsedContentPage | null | undefined) =>
      result?.items.some(value => value.kind === item.kind && value.id === item.id);
    if (containsItem(page)) {
      setJumpTarget(parsedItemAnchor(item));
      return;
    }
    setSelectedNodeId(null);
    let result = await loadRaw(number);
    while (result?.next_cursor && !containsItem(result)) result = await loadRaw(number, result.next_cursor);
    if (containsItem(result)) setJumpTarget(parsedItemAnchor(item));
  };

  const selectedNode = structure?.nodes.find(node => node.structure_node_id === selectedNodeId);
  const bounds = selectedNode ? chapterPages(selectedNode) : null;
  const logicalPages = file.document_structure_summary?.page_semantics === "logical_partition";
  const isSystemFile = file.visibility_scope === "system";
  const canRepairStructure = user?.role === "admin" && (isSystemFile || user.user_id === file.owner_user_id);
  const repairPermissionHint = isSystemFile ? "仅管理员可修复" : PERSONAL_REPAIR_PERMISSION_HINT;

  function selectChapter(id: string) {
    const node = structure?.nodes.find(item => item.structure_node_id === id);
    if (!node) return;
    setSelectedNodeId(id);
    setJumpTarget(null);
    void loadRaw(chapterPages(node).start);
  }

  return (
    <div className="grid min-h-0 flex-1 grid-cols-[minmax(200px,1fr)_minmax(0,3fr)]" data-testid="document-parsed-content-drawer">
      <aside className="min-h-0 space-y-3 overflow-y-auto border-e p-4" aria-label="目录">
        <h3 className="text-sm font-semibold">目录</h3>
        <Button size="sm" variant={selectedNodeId || pageNo ? "outline" : "secondary"} onClick={() => {
          setSelectedNodeId(null);
          setJumpTarget(null);
          void loadRaw();
        }}>全部原文</Button>
        {!!structure?.nodes.length && <>
          <label className="relative block">
            <Search className="pointer-events-none absolute start-2 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <span className="sr-only">搜索章节</span>
            <input value={structureQuery} onChange={event => setStructureQuery(event.target.value)}
              placeholder="搜索章节" className="h-8 w-full rounded-md border bg-card ps-8 pe-2 text-sm" />
          </label>
          <div className="space-y-1" role="tree" aria-label="章节目录">
            <StructureTree nodes={structure.nodes} selectedNodeId={selectedNodeId} query={structureQuery} onSelect={selectChapter} />
          </div>
        </>}
        {directoryLoading && <p className="text-xs text-muted-foreground">正在读取目录…</p>}
        {directoryError && <div className="space-y-1 text-xs text-muted-foreground">
          <p>暂时无法读取目录，仍可查看原文。</p>
          <Button size="sm" variant="ghost" onClick={() => void loadStructure(structure?.next_cursor ?? undefined)}>重试目录</Button>
        </div>}
        {!directoryLoading && !directoryError && !structure?.nodes.length && <p className="text-xs text-muted-foreground">暂无可用目录，可查看全部原文。</p>}
        {structure?.next_cursor && <Button variant="outline" size="sm" disabled={directoryLoading}
          onClick={() => void loadStructure(structure.next_cursor ?? undefined)}>加载更多章节</Button>}
      </aside>

      <div className="min-w-0 space-y-4 overflow-y-auto p-4" aria-label="原文内容">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold">{pageNo ? `第 ${pageNo} 页` : "原文内容"}</h3>
          {onOpenPreview && <Button size="sm" variant="outline"
            onClick={event => onOpenPreview(logicalPages ? undefined : pageNo, event.currentTarget)}>查看原件</Button>}
        </div>
        {originalUnavailableReason && <p className="text-xs text-warning-fg">{originalUnavailableReason}</p>}
        {selectedNode && <p className="text-sm font-medium">{selectedNode.label || selectedNode.numbering || "未命名章节"}</p>}
        {selectedNode && (selectedNode.eligibility !== "exhaustive_eligible" || !bounds?.start) ? (
          <p className="text-xs text-warning-fg">{uniqueFriendlyLimits(selectedNode.span_conflicts)[0]
            || "本节范围尚待核对，可对照原文查看。"}</p>
        ) : !selectedNode && structure?.evidence_state === "partial_with_limits" ? (
          <p className="text-xs text-warning-fg">部分章节范围或位置待核对，请对照原文查看。</p>
        ) : null}
        {pageNo && bounds?.start && bounds.end && bounds.end > bounds.start && (
          <div className="flex gap-2">
            <Button size="sm" variant="ghost" disabled={pageNo <= bounds.start} onClick={() => void loadRaw(pageNo - 1)}>上一页内容</Button>
            <Button size="sm" variant="ghost" disabled={pageNo >= bounds.end} onClick={() => void loadRaw(pageNo + 1)}>下一页内容</Button>
          </div>
        )}
        {loading && <LoadingState />}
        {!loading && error && <LoadError message={error} onRetry={() => void loadRaw(pageNo)} />}
        {!loading && !error && page?.items.length === 0 && <EmptyState />}
        {page && <>
          <CapabilitySummary showTechnical={showTechnical} page={page} canRepairStructure={canRepairStructure}
            canReviewFigures={canRepairStructure} repairPermissionHint={repairPermissionHint} onJump={item => void jumpToItem(item)} />
          <RawContentBrowser showTechnical={showTechnical} fileId={file.file_id} items={page.items} kind={rawKind}
            showDecorations={showDecorations} canRepairStructure={canRepairStructure}
            repairPermissionHint={repairPermissionHint} onRepaired={refreshAfterRepair} onKindChange={setRawKind}
            onToggleDecorations={() => setShowDecorations(value => !value)} />
          {page.next_cursor && <Button variant="outline" disabled={loadingMore}
            onClick={() => void loadRaw(pageNo, page.next_cursor ?? undefined)}>加载更多原文</Button>}
        </>}
        {showTechnical && !!structure?.units.length && (
          <details>
            <summary className="cursor-pointer text-sm">按识别段落补录</summary>
            <div className="mt-2 space-y-2">{structure.units.map(unit => <StructureUnit key={unit.source_unit_id} unit={unit} />)}</div>
          </details>
        )}
        {structure && <AdminTechnicalDetails>
          <p>读取规则：{structure.schema_versions.ruleset || "未知"}</p>
          <p>活动投影：{structure.projection_id}</p>
          <p>检索切片：{structure.projection_summary.child_chunk_count}</p>
          {!!selectedNode?.span_conflicts.length && <p>{selectedNode.span_conflicts.join("、")}</p>}
        </AdminTechnicalDetails>}
      </div>
    </div>
  );
}

function LoadingState() {
  return <div className="flex justify-center py-12"><Loader2 className="h-6 w-6 animate-spin text-muted-foreground" /></div>;
}

function EmptyState() {
  return <div className="py-12 text-center text-sm text-muted-foreground">当前活动版本没有可展示内容。</div>;
}

function LoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return <div className="space-y-2 rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg"><div className="flex items-center gap-2 font-medium"><AlertTriangle className="h-3.5 w-3.5" />加载失败</div><p>{message}</p><Button variant="outline" size="sm" onClick={onRetry}>重试</Button></div>;
}

function StructureTree({ nodes, selectedNodeId, query, onSelect }: { nodes: LibraryDocumentStructurePage["nodes"]; selectedNodeId: string | null; query: string; onSelect: (value: string) => void }) {
  const normalizedQuery = query.trim().toLocaleLowerCase();
  if (normalizedQuery) {
    const matches = nodes.filter((node) => `${node.label || ""} ${node.numbering || ""} ${node.path.join(" ")}`.toLocaleLowerCase().includes(normalizedQuery));
    return <>{matches.length ? matches.map((node) => <StructureNodeButton key={node.structure_node_id} node={node} depth={Math.max(0, node.path.length - 1)} selected={node.structure_node_id === selectedNodeId} onSelect={onSelect} />) : <p className="px-2 py-8 text-center text-xs text-muted-foreground">没有匹配的章节</p>}</>;
  }
  const ids = new Set(nodes.map((node) => node.structure_node_id));
  const children = new Map<string, typeof nodes>();
  for (const node of nodes) {
    const key = node.parent_node_id && ids.has(node.parent_node_id) ? node.parent_node_id : "__root__";
    children.set(key, [...(children.get(key) || []), node]);
  }
  const renderBranch = (parentId: string, depth: number): ReactNode => (children.get(parentId) || []).map((node) => <div key={node.structure_node_id}><StructureNodeButton node={node} depth={depth} selected={node.structure_node_id === selectedNodeId} onSelect={onSelect} />{renderBranch(node.structure_node_id, depth + 1)}</div>);
  return <>{renderBranch("__root__", 0)}</>;
}

function StructureNodeButton({ node, depth, selected, onSelect }: { node: LibraryDocumentStructurePage["nodes"][number]; depth: number; selected: boolean; onSelect: (value: string) => void }) {
  const { start, end } = chapterPages(node);
  return <button type="button" role="treeitem" aria-selected={selected}
    className={`w-full rounded-md py-2 pe-2 text-start text-sm ${selected ? "bg-primary text-primary-foreground" : "hover:bg-secondary"}`}
    style={{ paddingInlineStart: 8 + Math.min(depth, 5) * 12 }} onClick={() => onSelect(node.structure_node_id)}>
    <span className="block">{node.label || node.numbering || "未命名章节"}</span>
    {start && <span className="block text-xs opacity-80">{end !== start ? `第 ${start}–${end} 页` : `第 ${start} 页`}</span>}
  </button>;
}

function StructureUnit({ unit }: { unit: LibraryDocumentStructurePage["units"][number] }) {
  const excluded = unit.retrieval_status ? unit.retrieval_status !== "returned" : unit.resolution_status === "unresolved" || unit.source_boundary_status === "unresolved";
  const partial = unit.source_fragment_coverage_status === "partial";
  const reason = unit.retrieval_reason || unit.unresolved_reason || unit.source_boundary_reason;
  const unitLabel = unitKindLabel(unit.unit_kind);
  return (
    <div
      className="rounded-lg border border-faint bg-card p-3"
      data-testid="document-structure-unit"
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant="outline">第 {unit.page_no ?? "?"} 页</Badge>
        {unitLabel && <Badge variant="secondary">{unitLabel}</Badge>}
        <SupplementUnitTools
          page={unit.page_no ?? 1}
          unit={String(unit.unit_id || unit.source_unit_id)}
        />
        {excluded && <Badge variant="warning">此段暂不能用于问答</Badge>}
      </div>
      <p className="mt-2 text-xs text-muted-foreground">{unit.path.join(" › ") || "未归属章节"}</p>
      {unit.text_preview ? (
        <p className="mt-2 line-clamp-4 whitespace-pre-wrap break-words text-sm leading-relaxed">
          {unit.text_preview}
        </p>
      ) : null}
      {unit.caption?.length ? (
        <p className="mt-2 text-sm font-medium">{unit.caption.join("；")}</p>
      ) : null}
      {partial ? (
        <p className="mt-2 text-xs text-warning-fg">
          只保留经原 PDF 边界验证的片段，不参与“全部内容”声明。
        </p>
      ) : null}
      {excluded ? (
        <div className="mt-2 text-xs text-warning-fg">
          <p>原因：{describeLimit(reason)}</p>
          {reason ? (
            <AdminTechnicalDetails><p className="break-all font-mono text-xs">{reason}</p></AdminTechnicalDetails>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

const PERSONAL_REPAIR_PERMISSION_HINT = "仅上传该资料的管理员可修复";

export function CapabilitySummary({ page, showTechnical = false, canRepairStructure = false, canReviewFigures = false, repairPermissionHint = PERSONAL_REPAIR_PERMISSION_HINT, onJump }: { page: LibraryParsedContentPage; showTechnical?: boolean; canRepairStructure?: boolean; canReviewFigures?: boolean; repairPermissionHint?: string; onJump: (item: LibraryParsedContentItem) => void }) {
  const reviewItems = (page.review_items ?? page.items).filter((item) =>
    item.structure_candidate
      ? canRepairStructure && !item.structure_candidate.repair_unavailable_reason
      : item.kind === "figure" && canReviewFigures && isReviewableFigure(item) && Boolean(item.graph_hash) && !item.qa_eligible);
  const unextracted = page.unextracted_figure_count ?? page.items.filter((item) => item.kind === "figure" && !isReviewableFigure(item)).length;
  const permissionLimitedTables = !canRepairStructure ? (page.review_items ?? page.items).filter((item) => item.structure_candidate && !item.structure_candidate.repair_unavailable_reason).length : 0;
  const unavailableTables = (page.review_items ?? page.items).filter((item) => item.structure_candidate?.repair_unavailable_reason).length;
  if (!reviewItems.length && !unextracted && !permissionLimitedTables && !unavailableTables && !page.limitations.length) return null;
  return (
    <section className="rounded-xl border border-border bg-card p-4 shadow-sm" aria-label="内容核对提示">
      {reviewItems.length ? <div className="mt-3 rounded-lg border border-warning-border bg-warning-bg px-3 py-2.5 text-xs text-warning-fg"><p className="font-semibold">部分内容需核对</p><ul className="mt-1 space-y-1">{reviewItems.map((item) => <li key={`${item.kind}:${item.id}`}><button type="button" className="underline underline-offset-2" onClick={() => onJump(item)}>{reviewItemLabel(item)}</button></li>)}</ul></div> : null}
      {unextracted ? <p className="mt-3 text-xs text-muted-foreground">有 {unextracted} 张图可查看原图，问答时不会使用这些图。</p> : null}
      {permissionLimitedTables ? <p className="mt-2 text-xs text-muted-foreground">{permissionLimitedTables} 处表格存在结构限制，{repairPermissionHint}。</p> : null}
      {unavailableTables ? <p className="mt-2 text-xs text-muted-foreground">{unavailableTables} 处表格缺少可靠定位，暂不能修复。</p> : null}
      {!!page.limitations.length && !reviewItems.length && (
        <p className="mt-2 text-xs text-warning-fg">部分内容的位置或范围待核对，请查看原件。</p>
      )}
      {showTechnical && !!page.limitations.length && <AdminTechnicalDetails>
        <ul className="space-y-1 break-all font-mono text-xs">{page.limitations.map(limitation => <li key={limitation}>{limitation}</li>)}</ul>
      </AdminTechnicalDetails>}
    </section>
  );
}

function RawContentBrowser({ showTechnical, fileId, items, kind, showDecorations, canRepairStructure, repairPermissionHint, onRepaired, onKindChange, onToggleDecorations }: { showTechnical: boolean; fileId: string; items: LibraryParsedContentItem[]; kind: "all" | "text" | "table" | "figure"; showDecorations: boolean; canRepairStructure: boolean; repairPermissionHint: string; onRepaired: () => Promise<void>; onKindChange: (value: "all" | "text" | "table" | "figure") => void; onToggleDecorations: () => void }) {
  const visibleItems = useMemo(() => items.filter((item) => (showDecorations || item.kind !== "text" || !["header", "footer", "page_number"].includes(item.role_hint || "")) && (kind === "all" || item.kind === kind)), [items, kind, showDecorations]);
  const groups = useMemo(() => {
    const result = new Map<string, LibraryParsedContentItem[]>();
    for (const item of visibleItems) {
      const key = item.page_no == null ? "unknown" : String(item.page_no);
      result.set(key, [...(result.get(key) || []), item]);
    }
    return [...result.entries()];
  }, [visibleItems]);
  const filters: Array<{ value: "all" | "text" | "table" | "figure"; label: string }> = [{ value: "all", label: "全部" }, { value: "text", label: "正文" }, { value: "table", label: "表格" }, { value: "figure", label: "图形" }];
  return (
    <section className="space-y-3" aria-labelledby="raw-content-title">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 id="raw-content-title" className="text-sm font-semibold">
            按页查看
          </h3>
          <p className="mt-1 text-xs text-muted-foreground">
            共显示 {visibleItems.length} 段内容
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={onToggleDecorations}>
          {showDecorations ? "隐藏页眉页脚" : "显示页眉页脚"}
        </Button>
      </div>
      <div
        className="flex w-fit max-w-full gap-1 overflow-x-auto rounded-lg border border-border bg-surface-subtle p-1"
        role="group"
        aria-label="原文内容类型"
      >
        {filters.map((filter) => (
          <button
            key={filter.value}
            type="button"
            aria-pressed={kind === filter.value}
            className={`h-8 shrink-0 rounded-md px-3 text-xs font-medium transition-colors ${kind === filter.value ? "bg-card text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"}`}
            onClick={() => onKindChange(filter.value)}
          >
            {filter.label}
          </button>
        ))}
      </div>
      {groups.length ? (
        groups.map(([pageNo, groupItems]) => (
          <section
            key={pageNo}
            className="overflow-hidden rounded-xl border border-border bg-card shadow-sm"
            aria-label={pageNo === "unknown" ? "页码未知" : `第 ${pageNo} 页`}
          >
            <div className="flex items-center justify-between border-b border-faint bg-surface-subtle px-4 py-2.5">
              <div className="flex items-center gap-2">
                <span className="flex h-7 w-7 items-center justify-center rounded-md bg-secondary text-xs font-semibold text-primary">
                  {pageNo === "unknown" ? "?" : pageNo}
                </span>
                <h4 className="text-sm font-semibold">
                  {pageNo === "unknown" ? "页码未知" : `第 ${pageNo} 页`}
                </h4>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-xs text-muted-foreground">
                  {groupItems.length} 段内容
                </span>
                {pageNo !== "unknown" ? <SupplementPageTools page={Number(pageNo)} /> : null}
              </div>
            </div>
            <div className="divide-y divide-faint">
              {groupItems.map((item) => (
                <ParsedItem
                  key={`${item.kind}:${item.id}`}
                  fileId={fileId}
                  item={item}
                  grouped
                  showTechnical={showTechnical}
                  canRepairStructure={canRepairStructure}
                  repairPermissionHint={repairPermissionHint}
                  onRepaired={onRepaired}
                />
              ))}
            </div>
          </section>
        ))
      ) : (
        <div className="rounded-xl border border-dashed border-border py-10 text-center text-sm text-muted-foreground">
          当前筛选条件下没有内容。
        </div>
      )}
    </section>
  );
}

export function ParsedItem({ fileId, item, grouped = false, showTechnical = false, canRepairStructure = false, repairPermissionHint = PERSONAL_REPAIR_PERMISSION_HINT, onRepaired }: { fileId: string; item: LibraryParsedContentItem; grouped?: boolean; showTechnical?: boolean; canRepairStructure?: boolean; repairPermissionHint?: string; onRepaired?: () => Promise<void> }) {
  const referenceSource = useContext(ReferenceSourceContext);
  const [detail, setDetail] = useState<LibraryParsedTable | LibraryParsedFigure | null>(null);
  const [loading, setLoading] = useState(false);
  const [repairOpen, setRepairOpen] = useState(false);
  const loadDetail = async () => {
    if (item.kind === "text" || detail) return;
    setLoading(true);
    try {
      setDetail(item.kind === "table" ? await getLibraryParsedTable(fileId, item.id, referenceSource) : await getLibraryParsedFigure(fileId, item.id, referenceSource));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "加载结构详情失败");
    } finally {
      setLoading(false);
    }
  };
  return (
    <div
      className={grouped ? "p-4" : "rounded-lg border border-faint bg-card p-3"}
      id={parsedItemAnchor(item)}
      tabIndex={-1}
      data-testid={`parsed-content-${item.kind}`}
    >
      <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[10px] text-muted-foreground">
        {!grouped ? (
          <Badge variant="outline">
            {item.page_no != null ? `第 ${item.page_no} 页` : "页码未知"}
          </Badge>
        ) : null}
        {item.kind !== "text" && <Badge variant="secondary">{item.kind === "table" ? "表格" : "图形"}</Badge>}
        {item.kind === "table" ? (
          <Badge variant={item.matrix_status === "matrix_safe" ? "success" : "warning"}>
            {tableStatusLabel(item.matrix_status)}
          </Badge>
        ) : null}
        {item.kind === "figure" && isReviewableFigure(item) ? (
          <Badge variant="warning">{figureReviewLabel(item.graph_review_status)}</Badge>
        ) : null}
        {item.kind === "text" &&
        (["header", "footer"].includes(item.role_hint || "") ||
          item.source_boundary_status === "unresolved") ? (
          <Badge variant="warning">这段暂无法用于问答</Badge>
        ) : null}
        {item.kind === "text" && item.source_fragment_coverage_status === "partial" ? (
          <Badge variant="warning">只有部分内容能定位到原件</Badge>
        ) : null}
        {item.structure_candidate ? (
          <Badge variant="warning">
            {item.structure_candidate.repair_origin === "untrusted_table"
              ? "结构不可信 · 待原图确认"
              : item.structure_candidate.repair_origin === "failed_table"
                ? "失败表格 · 待原图确认"
                : "疑似漏识别表格"}
          </Badge>
        ) : null}
      </div>
      {item.kind === "text" ? (
        <div className="flex items-start gap-2">
          <p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm leading-relaxed">
            <SupplementText page={item.page_no ?? 1} unit={item.id} text={item.text || ""} />
          </p>
          <SupplementUnitTools page={item.page_no ?? 1} unit={item.id} />
        </div>
      ) : null}
      {item.structure_candidate ? (
        <div className="mt-3 flex flex-col gap-2 rounded-lg border border-warning-border bg-warning-bg px-3 py-2.5 text-xs text-warning-fg sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="font-semibold">
              {item.structure_candidate.repair_origin === "untrusted_table"
                ? "该表格结构未经核验，请对照原页核对后修复。修复草稿确认前不进入检索。"
                : item.structure_candidate.repair_origin === "failed_table"
                  ? "该表格校验未通过，目前不进入检索。请对照原页核对后修复。"
                  : "该区域在 PDF 中可能是表格，但解析结果目前是正文。"}
            </p>
            <p className="mt-1">人工确认前不会自动改变原文或检索内容。</p>
          </div>
          {item.structure_candidate.repair_unavailable_reason ? (
            <span>缺少可靠定位，暂不能修复</span>
          ) : canRepairStructure ? (
            <Button
              variant="outline"
              size="sm"
              className="shrink-0"
              onClick={() => setRepairOpen(true)}
            >
              核对并修复
            </Button>
          ) : (
            <span className="shrink-0 text-[11px]">{repairPermissionHint}</span>
          )}
        </div>
      ) : null}
      {item.kind === "table" &&
      (!item.structure_candidate ||
        item.structure_candidate.repair_origin === "untrusted_table") ? (
        <TableItem
          showTechnical={showTechnical}
          item={item}
          detail={detail as LibraryParsedTable | null}
          loading={loading}
          onLoad={loadDetail}
        />
      ) : null}
      {item.kind === "figure" ? (
        <FigureItem
          canReviewStructure={canRepairStructure}
          showTechnical={showTechnical}
          fileId={fileId}
          item={item}
          detail={detail as LibraryParsedFigure | null}
          loading={loading}
          onLoad={loadDetail}
          onRepaired={onRepaired}
        />
      ) : null}
      {item.structure_candidate && onRepaired ? (
        <TableStructureRepairSheet
          fileId={fileId}
          candidate={item.structure_candidate}
          originalText={structureCandidateOriginalText(item)}
          open={repairOpen}
          onOpenChange={setRepairOpen}
          onRepaired={onRepaired}
        />
      ) : null}
    </div>
  );
}


function parsedItemAnchor(item: Pick<LibraryParsedContentItem, "kind" | "id">) {
  return `parsed-item-${item.kind}-${item.id}`;
}

function reviewItemLabel(item: LibraryParsedContentItem) {
  const caption = item.caption?.join("；");
  return caption ? `第 ${item.page_no ?? "?"} 页 · ${caption}` : `第 ${item.page_no ?? "?"} 页${item.kind === "figure" ? "图形" : "表格"}`;
}

function isReviewableFigure(item: { graph_extraction_status?: string | null }) {
  return ["structured", "needs_human_review"].includes(item.graph_extraction_status || "");
}

function tableStatusLabel(status?: string | null) {
  return ({ matrix_safe: "结构可用", untrusted: "结构不可信", limited: "结构有限", needs_human_review: "结构待核对", structured: "已识别结构" } as Record<string, string>)[status || ""] || "待原图确认";
}



function figureReviewLabel(status?: string | null) {
  return ({ accepted: "已通过核对", rejected: "未通过核对", unreviewed: "尚未核对" } as Record<string, string>)[status || ""] || "尚未核对";
}

export function structureCandidateOriginalText(item: LibraryParsedContentItem): string {
  return item.structure_candidate?.text || item.text || "";
}

export type VisualTableSuggestionPrefill = {
  caption: string;
  matrix: string[][];
  footnote: string;
  rowCount: number;
  columnCount: number;
  tokenAlignment: "matched" | "review_required";
  needsHumanReview: boolean;
  suggestionStatus: "suggested" | "review_required";
};

export function visualTableSuggestionPrefill(candidate: LibraryStructureCandidate): VisualTableSuggestionPrefill | null {
  const suggestion = candidate.visual_suggestion;
  const visual = suggestion?.candidate;
  const rowCount = Number(visual?.row_count ?? 0);
  const columnCount = Number(visual?.column_count ?? 0);
  if (
    !["suggested", "review_required"].includes(suggestion?.status ?? "")
    || suggestion?.validation?.valid !== true
    || visual?.structure_kind !== "table"
    || !Number.isInteger(rowCount)
    || !Number.isInteger(columnCount)
    || rowCount < TABLE_MIN_ROWS
    || rowCount > TABLE_MAX_ROWS
    || columnCount < TABLE_MIN_COLUMNS
    || columnCount > TABLE_MAX_COLUMNS
  ) return null;
  const matrix = Array.from({ length: rowCount }, () => Array.from({ length: columnCount }, () => ""));
  const occupied = new Set<string>();
  for (const cell of visual.cells ?? []) {
    const row = Number(cell.row_index ?? 0) - 1;
    const column = Number(cell.column_index ?? 0) - 1;
    const rowspan = Number(cell.rowspan ?? 1);
    const colspan = Number(cell.colspan ?? 1);
    // The existing audited repair contract supports vertical spans. A visual
    // suggestion with horizontal spans stays visible but is not auto-filled.
    if (
      !Number.isInteger(row)
      || !Number.isInteger(column)
      || !Number.isInteger(rowspan)
      || !Number.isInteger(colspan)
      || row < 0
      || column < 0
      || rowspan < 1
      || colspan !== 1
      || row + rowspan > rowCount
      || column >= columnCount
    ) return null;
    for (let offset = 0; offset < rowspan; offset += 1) {
      const key = `${row + offset}:${column}`;
      if (occupied.has(key)) return null;
      occupied.add(key);
    }
    matrix[row][column] = cell.text ?? "";
    for (let offset = 1; offset < rowspan; offset += 1) matrix[row + offset][column] = TABLE_INHERIT_MARKER;
  }
  if (occupied.size !== rowCount * columnCount || matrix[0].some((value) => !value || value === TABLE_INHERIT_MARKER)) {
    return null;
  }
  return {
    caption: (visual.caption ?? []).map((item) => item.text?.trim() ?? "").filter(Boolean).join("\n"),
    matrix,
    footnote: (visual.footnotes ?? []).map((item) => item.text?.trim() ?? "").filter(Boolean).join("\n"),
    rowCount,
    columnCount,
    tokenAlignment: suggestion.source_token_alignment?.status === "matched" ? "matched" : "review_required",
    needsHumanReview: Boolean(
      suggestion.status === "review_required"
      || visual.needs_human_review
      || visual.ambiguities?.length
      || suggestion.validation?.warnings?.length
    ),
    suggestionStatus: suggestion.status as "suggested" | "review_required",
  };
}

export function rawOcrTableDraftPrefill(candidate: LibraryStructureCandidate) {
  const draft = ["failed_table", "untrusted_table"].includes(candidate.repair_origin || "") ? candidate.raw_ocr_draft : null;
  if (!draft || !["mineru_raw_unverified", "identified_matrix_unverified"].includes(draft.draft_origin) || !Array.isArray(draft.matrix)) return null;
  const matrix = draft.matrix.map((row) => Array.isArray(row) ? [...row] : []);
  if (validateTableMatrix(matrix).error || !Array.isArray(draft.caption) || !Array.isArray(draft.footnote)) return null;
  if (tableRepairPayloadByteLength(draft.caption.join("\n"), matrix, draft.footnote.join("\n")) > TABLE_MAX_PAYLOAD_BYTES) return null;
  return { caption: draft.caption.join("\n"), matrix, footnote: draft.footnote.join("\n"),
    rowCount: matrix.length, columnCount: matrix[0].length };
}

function repairFailureMessage(repair: LibraryStructureRepair): string {
  const code = repair.failure_code || repair.status;
  if (code.includes("stale") || code.includes("version")) return "解析版本已经变化，请刷新后重新核对。";
  if (code.includes("source_text")) return "输入内容无法在原 PDF 文本层中逐项验证，请按原文修正后重试。";
  if (repair.status === "blocked") return "新版本未通过检索投影校验，旧版本仍保持活动。";
  return "新版本未能生成，请核对资料后重试。";
}

const REPAIR_PROGRESS: Record<string, string> = {
  queued: "等待处理",
  running: "正在处理",
  active: "新版本已可使用",
};

function StructureRepairProgress({ repair }: { repair: LibraryStructureRepair }) {
  return <div className="space-y-1">
    <p className="text-xs text-muted-foreground">
      {REPAIR_PROGRESS[repair.status] ?? repairFailureMessage(repair)}
    </p>
    <AdminTechnicalDetails>
      <p>状态：{repair.status}</p>
      {repair.last_completed_stage && <p>处理阶段：{repair.last_completed_stage}</p>}
      {repair.failure_code && <p>错误码：{repair.failure_code}</p>}
    </AdminTechnicalDetails>
  </div>;
}

export function TableStructureRepairSheet({ fileId, candidate, originalText, open, onOpenChange, onRepaired }: { fileId: string; candidate: LibraryStructureCandidate; originalText: string; open: boolean; onOpenChange: (open: boolean) => void; onRepaired: () => Promise<void> }) {
  const imageRepair = ["failed_table", "untrusted_table"].includes(candidate.repair_origin || "");
  const [pageAssetHash, setPageAssetHash] = useState<string | null>(null);
  const [imageConfirmed, setImageConfirmed] = useState(false);
  const [caption, setCaption] = useState("");
  const [matrix, setMatrix] = useState<string[][]>(() => createEmptyTableMatrix());
  const [footnote, setFootnote] = useState("");
  const referenceSource = useContext(ReferenceSourceContext);
  const [assetUrl, setAssetUrl] = useState<string | null>(null);
  const [assetError, setAssetError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [repair, setRepair] = useState<LibraryStructureRepair | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const [sourceLocation, setSourceLocation] = useState<LibraryStructureRepairSourceLocation | null>(null);
  const pollGeneration = useRef(0);
  const captionRef = useRef<HTMLTextAreaElement | null>(null);
  const footnoteRef = useRef<HTMLTextAreaElement | null>(null);
  const visualPrefill = useMemo(() => visualTableSuggestionPrefill(candidate), [candidate]);
  const rawOcrPrefill = useMemo(() => rawOcrTableDraftPrefill(candidate), [candidate]);
  const editorPrefill = visualPrefill ?? rawOcrPrefill;
  const matrixValidation = useMemo(() => validateTableMatrix(matrix), [matrix]);
  const payloadBytes = useMemo(
    () => tableRepairPayloadByteLength(caption, matrix, footnote),
    [caption, footnote, matrix],
  );
  const payloadTooLarge = payloadBytes > TABLE_MAX_PAYLOAD_BYTES;
  const cellError = sourceLocation?.field === "matrix" && sourceLocation.row && sourceLocation.column
    ? {
        row: sourceLocation.row,
        column: sourceLocation.column,
        message: "此内容未能在 PDF 文本层中验证",
      }
    : matrixValidation.position
      ? {
          row: matrixValidation.position.row + 1,
          column: matrixValidation.position.column + 1,
          message: matrixValidation.error || "单元格内容无效",
        }
      : null;

  useEffect(() => {
    if (!open) return undefined;
    let objectUrl: string | null = null;
    let cancelled = false;
    setAssetError(null);
    setAssetUrl(null);
    setPageAssetHash(null);
    setImageConfirmed(false);
    void fetchLibraryStructureCandidateAsset(fileId, candidate.source_item_id, imageRepair, referenceSource)
      .then(async (blob) => {
        const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
        if (cancelled) return;
        setPageAssetHash("sha256:" + Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join(""));
        objectUrl = URL.createObjectURL(blob);
        setAssetUrl(objectUrl);
      })
      .catch((err) => setAssetError(err instanceof Error ? err.message : "原 PDF 区域暂不可用"));
    return () => { cancelled = true; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [candidate.source_item_id, candidate.candidate_hash, fileId, open, imageRepair, referenceSource]);

  useEffect(() => {
    if (!open) return;
    setRepair(null);
    setError(null);
    setSourceLocation(null);
    if (editorPrefill) {
      setCaption(editorPrefill.caption);
      setMatrix(editorPrefill.matrix);
      setFootnote(editorPrefill.footnote);
    } else {
      setCaption("");
      setMatrix(createEmptyTableMatrix());
      setFootnote("");
    }
  }, [candidate.candidate_hash, open, editorPrefill]);

  useEffect(() => { setImageConfirmed(false); }, [caption, matrix, footnote]);

  useEffect(() => () => { pollGeneration.current += 1; }, []);

  const changeOpen = (nextOpen: boolean) => {
    if (!nextOpen && submitting) return;
    if (!nextOpen) {
      pollGeneration.current += 1;
      setFullscreen(false);
    }
    onOpenChange(nextOpen);
  };

  const submit = async () => {
    if (matrixValidation.error || payloadTooLarge || submitting || (imageRepair && (!imageConfirmed || !pageAssetHash))) return;
    if (!window.confirm("将基于当前核对内容生成新的解析和检索版本。原 PDF、MinerU 原始结果和旧版本不会被修改，是否继续？")) return;
    const generation = ++pollGeneration.current;
    setSubmitting(true);
    setError(null);
    setRepair(null);
    try {
      let current = await createLibraryStructureRepair(fileId, {
        source_item_id: candidate.source_item_id,
        expected_parse_run_id: candidate.parse_run_id,
        expected_document_ir_hash: candidate.document_ir_hash,
        expected_raw_artifact_hash: candidate.raw_artifact_hash,
        expected_candidate_hash: candidate.candidate_hash,
        ...(imageRepair && pageAssetHash ? { image_confirmation: { contract_version: "table-image-confirmation/v1" as const, page_asset_hash: pageAssetHash } } : {}),
        caption: normalizeRepairList(caption),
        matrix: normalizeRepairMatrix(matrix),
        footnote: normalizeRepairList(footnote),
      }, referenceSource);
      setRepair(current);
      for (let attempt = 0; attempt < 120 && ["queued", "running"].includes(current.status); attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        if (pollGeneration.current !== generation) return;
        current = await getLibraryStructureRepair(fileId, current.repair_id, referenceSource);
        setRepair(current);
      }
      if (pollGeneration.current !== generation) return;
      if (current.status === "active") {
        toast.success("新解析版本已激活，表格结构和检索内容已更新。");
        onOpenChange(false);
        await onRepaired();
      } else if (["failed", "stale", "blocked"].includes(current.status)) {
        setError(repairFailureMessage(current));
      } else {
        setError("处理仍在继续，请稍后重新打开文档查看状态。");
      }
    } catch (err) {
      const location = getLibraryStructureRepairSourceLocation(err);
      setSourceLocation(location);
      if (location?.field === "caption") captionRef.current?.focus();
      if (location?.field === "footnote") footnoteRef.current?.focus();
      const message = err instanceof Error ? err.message : "生成新解析版本失败";
      if (location?.field === "matrix") {
        setError(`第 ${location.row} 行第 ${location.column} 列未能在 PDF 文本层中验证，请按左侧原文修正。`);
      } else if (location?.field === "caption" || location?.field === "footnote") {
        setError(`${location.field === "caption" ? "表题" : "表下注释"}第 ${location.index} 项未能在 PDF 文本层中验证。`);
      } else if (message.includes("source_text_not_verified")) {
        setError("输入内容无法在原 PDF 文本层中逐项验证，请按原文修正后重试。");
      } else {
        setError(message.includes("parsed_content_version_changed") ? "解析版本已经变化，请刷新后重新核对。" : message);
      }
    } finally {
      if (pollGeneration.current === generation) setSubmitting(false);
    }
  };

  return (
    <Sheet open={open} onOpenChange={changeOpen}>
      <SheetContent
        side="right"
        data-table-repair-sheet="true"
        data-table-repair-fullscreen={fullscreen ? "true" : undefined}
        className="!w-[96vw] !max-w-[1440px] overflow-hidden p-0"
      >
        <div className="flex h-full min-h-0 flex-col">
        <SheetHeader className="shrink-0 border-b border-faint px-6 py-5 pe-28">
          <SheetTitle>核对表格识别结果</SheetTitle>
          <SheetDescription>左侧看原图，右侧核对识别草稿或人工录入；确认前不会进入检索和问答。</SheetDescription>
          {/* 大表格核对时可铺满整屏；样式见 clinical.css 的 data-table-repair-fullscreen。 */}
          <Button type="button" variant="ghost" className="absolute end-[52px] top-4 z-10 size-8 rounded-sm p-0 text-muted-foreground hover:bg-surface-subtle hover:text-foreground" aria-label={fullscreen ? "退出全屏" : "全屏"} title={fullscreen ? "退出全屏" : "全屏"} onClick={() => setFullscreen((value) => !value)}>
            {fullscreen ? <Minimize2 className="size-4" /> : <Maximize2 className="size-4" />}
          </Button>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
        <div className="grid gap-6 xl:grid-cols-[minmax(360px,0.78fr)_minmax(660px,1.35fr)]">
          <section className="space-y-3">
            <div><h3 className="text-sm font-semibold">原 PDF 区域 · 第 {candidate.page_no ?? "?"} 页</h3><p className="mt-1 text-xs text-muted-foreground">系统仅允许修复这个已定位区域。</p></div>
            {assetUrl ? <><div className="relative"><img src={assetUrl} alt={imageRepair ? "原 PDF 整页，框内为待确认目标表格" : "疑似表格的原 PDF 区域"} className={imageRepair ? "block w-full bg-white" : "max-h-[66vh] w-full rounded-lg border border-border bg-white object-contain"} />{imageRepair && candidate.bbox?.length === 4 ? <div data-testid="repair-target-bbox" className="pointer-events-none absolute border-2 border-primary" style={{ left: `${candidate.bbox[0] / 10}%`, top: `${candidate.bbox[1] / 10}%`, width: `${(candidate.bbox[2] - candidate.bbox[0]) / 10}%`, height: `${(candidate.bbox[3] - candidate.bbox[1]) / 10}%` }} /> : null}</div>{imageRepair ? <a href={assetUrl} target="_blank" rel="noopener noreferrer" className="inline-block text-xs text-primary underline">在新窗口放大原页</a> : null}</> : assetError ? <div className="rounded-lg border border-danger-border bg-danger-bg p-3 text-xs text-danger-fg">{assetError}</div> : <LoadingState />}
            <details className="rounded-lg border border-faint bg-surface-subtle p-3 text-xs"><summary className="cursor-pointer font-medium">查看 MinerU 原解析文本</summary><pre className="mt-2 max-h-52 overflow-auto whitespace-pre-wrap break-words font-sans text-muted-foreground">{originalText}</pre></details>
          </section>
          <section className="space-y-4">
            {visualPrefill ? <div className={`rounded-lg border px-3 py-2.5 text-xs ${visualPrefill.suggestionStatus === "suggested" && !visualPrefill.needsHumanReview ? "border-success-border bg-success-bg text-success-fg" : "border-warning-border bg-warning-bg text-warning-fg"}`}><p className="font-semibold">视觉模型已预填 {visualPrefill.rowCount} 行 × {visualPrefill.columnCount} 列</p><p className="mt-1">{visualPrefill.suggestionStatus === "suggested" ? "模型草稿已完成来源 token 对账；token 对账不能证明行列对应正确，仍需逐行核对左图。" : "后端校验要求人工复核；请逐行核对数值、行列对应、合并关系和表注。"}</p></div> : rawOcrPrefill ? <div className="rounded-lg border border-warning-border bg-warning-bg px-3 py-2.5 text-xs text-warning-fg"><p className="font-semibold">未经核验的识别草稿 · 原解析草稿已预填 {rawOcrPrefill.rowCount} 行 × {rawOcrPrefill.columnCount} 列</p><p className="mt-1">这是未经核验的 OCR 草稿；请对照原图逐格核对行列、空白、合并、表题和表注。确认前不进入检索。</p></div> : <div className="rounded-lg border border-warning-border bg-warning-bg px-3 py-2.5 text-xs text-warning-fg"><p className="font-semibold">没有可预填的矩阵</p><p className="mt-1">请对照左侧原图人工录入；当前正文和检索内容保持不变。</p></div>}
            <label className="block text-sm font-medium">表题（可选，每行一项）<textarea ref={captionRef} value={caption} onChange={(event) => { setCaption(event.target.value); if (sourceLocation?.field === "caption") setSourceLocation(null); }} rows={2} className={`mt-1.5 w-full rounded-md border bg-card px-3 py-2 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-[rgba(43,184,206,0.18)] ${sourceLocation?.field === "caption" ? "border-danger" : "border-border"}`} placeholder="表4 应激性溃疡的危险因素及预防用药建议" /></label>
            <DocumentTableMatrixEditor matrix={matrix} onChange={(next) => { setMatrix(next); setSourceLocation(null); setError(null); }} cellError={cellError} />
            {matrixValidation.error ? <div className="rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">{matrixValidation.error}</div> : null}
            {payloadTooLarge ? <div className="rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">表格修复内容超过 256 KiB，请精简后再提交。</div> : null}
            <label className="block text-sm font-medium">表下注释（可选，每行一项）<textarea ref={footnoteRef} value={footnote} onChange={(event) => { setFootnote(event.target.value); if (sourceLocation?.field === "footnote") setSourceLocation(null); }} rows={3} className={`mt-1.5 w-full rounded-md border bg-card px-3 py-2 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-[rgba(43,184,206,0.18)] ${sourceLocation?.field === "footnote" ? "border-danger" : "border-border"}`} /></label>
            {repair && <StructureRepairProgress repair={repair} />}
            {error ? <div className="rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">{error}</div> : null}
          </section>
        </div>
        </div>
        <div className="flex shrink-0 items-center justify-between gap-4 border-t border-faint bg-card px-6 py-4">
          <div>{imageRepair ? <label className="flex items-start gap-2 text-xs"><input type="checkbox" checked={imageConfirmed} disabled={!pageAssetHash || submitting} onChange={(event) => setImageConfirmed(event.target.checked)} />我已对照整页原图核对目标表格的全部行、表头、数字、单位、空白及脚注。视觉建议并非已验证原文。</label> : null}
          <p className="text-xs text-muted-foreground">确认后创建新解析与检索版本；原 PDF、MinerU 原始结果和旧版本保留。</p></div>
          <div className="flex gap-2"><Button variant="ghost" disabled={submitting} onClick={() => changeOpen(false)}>取消</Button><Button disabled={Boolean(matrixValidation.error) || payloadTooLarge || submitting || (imageRepair && (!imageConfirmed || !pageAssetHash))} onClick={() => void submit()}>{submitting ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}确认并生成新版本</Button></div>
        </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}

function unitKindLabel(kind: string) {
  if (kind === "table") return "表格";
  if (kind === "figure") return "图形";
  if (kind === "list_item") return "列表项";
  return null;
}


function describeLimit(value?: string | null) {
  const limitation = value || "";
  if (limitation.includes("table_reference_unresolved")) return "关联表格未能可靠归入当前章节";
  if (limitation.includes("source_pdf_bbox_text_mismatch")) return "部分识别文字暂无法定位到原件";
  if (limitation.includes("structured_source_text_unmapped")) return "结构化内容尚未定位到可验证原文";
  if (limitation.includes("source_fragment_partial")) return "只有部分内容能定位到原件";
  if (limitation.includes("numbered_child_parent_prefix_conflict")) return "章节编号与候选父级不一致";
  if (limitation.includes("source_boundary_unresolved")) return "这段暂无法定位到原件";
  if (limitation.includes("matrix") || limitation.includes("table")) return "部分表格存在结构限制";
  if (limitation.includes("figure") || limitation.includes("graph")) return "部分图形未提供可用于问答的结构";
  return limitation ? "存在待确认的解析或结构边界" : "结构或来源边界尚未验证";
}

function uniqueFriendlyLimits(values: string[]) {
  return [...new Set(values.map((value) => describeLimit(value)))];
}

function TableItem({ item, detail, loading, onLoad, showTechnical }: { showTechnical: boolean; item: LibraryParsedContentItem; detail: LibraryParsedTable | null; loading: boolean; onLoad: () => void }) {
  const slots = detail?.slot_map ?? [];
  const legacyCells = detail?.cells ?? [];
  const footnotes = detail?.footnote?.length ? detail.footnote : item.footnote ?? [];
  const rows = detail ? Array.from({ length: detail.row_count ?? 0 }, (_, index) => index + 1) : [];
  const columnCount = detail?.column_count ?? 0;
  const dimensionsKnown = rows.length > 0 && columnCount > 0;
  const matrixButtonLabel = item.matrix_status === "matrix_safe" ? "识别表格" : "表格识别结果";
  return <div className="space-y-2"><p className="text-sm font-medium">{item.caption?.join("；") || "未命名表格"}</p><p className="text-xs text-muted-foreground">{item.row_count ?? 0} 行 × {item.column_count ?? 0} 列 · {tableStatusLabel(item.structure_status)}</p>{footnotes.length ? <div className="rounded-lg bg-surface-subtle px-3 py-2 text-xs leading-relaxed"><p className="font-medium text-foreground">表注</p>{footnotes.map((footnote, index) => <p key={`${index}:${footnote}`} className="mt-1 whitespace-pre-wrap break-words text-muted-foreground">{footnote}</p>)}</div> : null}<Button variant="outline" size="sm" onClick={onLoad} disabled={loading}>{loading ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}{detail ? `已展开${matrixButtonLabel}` : `查看${matrixButtonLabel}`}</Button>{detail && !dimensionsKnown && <>
    <p className="text-xs text-warning-fg">表格行列待核对，可查看原件。</p>
    {showTechnical && !!detail.slot_map_unknown_reasons?.length && <AdminTechnicalDetails>
      <p>{detail.slot_map_unknown_reasons.join("、")}</p>
    </AdminTechnicalDetails>}
  </>}{detail && dimensionsKnown ? <div className="overflow-x-auto"><table className="w-full border-collapse text-xs"><tbody>{rows.map((row) => <tr key={row}>{Array.from({ length: columnCount }, (_, index) => index + 1).map((column) => { const slot = slots.find((value) => value.row_index === row && value.column_index === column); const legacyCell = !slot ? legacyCells.find((value) => value.row_index === row && value.column_index === column) : null; return <td key={column} className="border border-faint px-2 py-1 align-top">{slot?.cell_value_state === "merged_inherited" ? <span className="text-muted-foreground">↳ {slot.text || "合并"}</span> : slot && slot.cell_value_state !== "parse_unknown" ? slot.text || <span className="text-muted-foreground">[源为空]</span> : legacyCell?.text && legacyCell.cell_value_state !== "parse_unknown" ? <span className="text-warning-fg">[未验证] {legacyCell.text}</span> : <span className="text-warning-fg">[未知]</span>}</td>; })}</tr>)}</tbody></table></div> : null}{showTechnical && detail?.structure_html && <AdminTechnicalDetails>
    <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all text-xs">{detail.structure_html}</pre>
  </AdminTechnicalDetails>}</div>;
}

type EditableFigureNode = {
  node_id: string;
  node_kind: "start" | "process" | "decision" | "terminal" | "annotation" | "unknown";
  text: string;
  bbox: number[] | null;
};

type EditableFigureEdge = {
  edge_id: string;
  from_node_id: string;
  to_node_id: string;
  condition_label: string;
  source_bbox: number[] | null;
};

const FIGURE_NODE_KIND_OPTIONS: Array<{ value: EditableFigureNode["node_kind"]; label: string }> = [
  { value: "start", label: "开始" },
  { value: "process", label: "处理" },
  { value: "decision", label: "判断" },
  { value: "terminal", label: "结束" },
  { value: "annotation", label: "备注" },
  { value: "unknown", label: "未分类" },
];

function numericArray(value: unknown): number[] | null {
  return Array.isArray(value) && value.length === 4 && value.every((item) => typeof item === "number")
    ? value as number[]
    : null;
}

function editableFigureNodes(detail: LibraryParsedFigure): EditableFigureNode[] {
  return (detail.nodes ?? []).map((node) => ({
    node_id: String(node.node_id || ""),
    node_kind: FIGURE_NODE_KIND_OPTIONS.some((option) => option.value === node.node_kind)
      ? node.node_kind as EditableFigureNode["node_kind"]
      : "unknown",
    text: String(node.text || ""),
    bbox: numericArray(node.bbox),
  }));
}

function editableFigureEdges(detail: LibraryParsedFigure): EditableFigureEdge[] {
  return (detail.edges ?? []).map((edge) => ({
    edge_id: String(edge.edge_id || ""),
    from_node_id: String(edge.from_node_id || ""),
    to_node_id: String(edge.to_node_id || ""),
    condition_label: String(edge.condition_label || ""),
    source_bbox: numericArray(edge.source_bbox),
  }));
}

function FigureGraphEditor({ nodes, edges, disabled, onNodesChange, onEdgesChange }: {
  nodes: EditableFigureNode[];
  edges: EditableFigureEdge[];
  disabled: boolean;
  onNodesChange: (value: EditableFigureNode[]) => void;
  onEdgesChange: (value: EditableFigureEdge[]) => void;
}) {
  const nodeOptions = nodes.map((node) => ({ value: node.node_id, label: node.text || node.node_id }));
  const newId = (kind: "node" | "edge") => {
    const suffix = typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now()}_${Math.random().toString(16).slice(2)}`;
    return `manual_${kind}_${suffix}`;
  };
  return (
    <div className="space-y-4 rounded-lg border border-warning-border bg-warning-bg/30 p-3" data-testid="figure-graph-editor">
      <div className="flex items-center justify-between gap-2"><div><p className="text-xs font-semibold">节点</p><p className="text-[11px] text-muted-foreground">逐项对照左侧原图修改文字和类型。</p></div><Button variant="outline" size="sm" disabled={disabled} onClick={() => onNodesChange([...nodes, { node_id: newId("node"), node_kind: "process", text: "新节点", bbox: null }])}>新增节点</Button></div>
      <div className="space-y-2">{nodes.map((node, index) => <div key={node.node_id} className="grid gap-2 rounded-md border border-faint bg-card p-2 sm:grid-cols-[110px_minmax(0,1fr)_auto]"><select aria-label={`节点 ${index + 1} 类型`} value={node.node_kind} disabled={disabled} className="rounded-md border border-border bg-card px-2 py-1.5 text-xs" onChange={(event) => onNodesChange(nodes.map((value) => value.node_id === node.node_id ? { ...value, node_kind: event.target.value as EditableFigureNode["node_kind"] } : value))}>{FIGURE_NODE_KIND_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select><input aria-label={`节点 ${index + 1} 文字`} value={node.text} disabled={disabled} className="rounded-md border border-border bg-card px-2 py-1.5 text-xs" onChange={(event) => onNodesChange(nodes.map((value) => value.node_id === node.node_id ? { ...value, text: event.target.value } : value))} /><Button variant="ghost" size="sm" disabled={disabled || nodes.length <= 2} onClick={() => { onNodesChange(nodes.filter((value) => value.node_id !== node.node_id)); onEdgesChange(edges.filter((edge) => edge.from_node_id !== node.node_id && edge.to_node_id !== node.node_id)); }}>删除</Button></div>)}</div>
      <div className="flex items-center justify-between gap-2"><div><p className="text-xs font-semibold">连线</p><p className="text-[11px] text-muted-foreground">方向和条件必须与箭头一致；判断节点的每条分支都要有条件。</p></div><Button variant="outline" size="sm" disabled={disabled || nodes.length < 2} onClick={() => onEdgesChange([...edges, { edge_id: newId("edge"), from_node_id: nodes[0].node_id, to_node_id: nodes[1].node_id, condition_label: "", source_bbox: null }])}>新增连线</Button></div>
      <div className="space-y-2">{edges.map((edge, index) => <div key={edge.edge_id} className="grid gap-2 rounded-md border border-faint bg-card p-2 md:grid-cols-[minmax(120px,1fr)_minmax(110px,0.8fr)_minmax(120px,1fr)_auto]"><select aria-label={`连线 ${index + 1} 起点`} value={edge.from_node_id} disabled={disabled} className="rounded-md border border-border bg-card px-2 py-1.5 text-xs" onChange={(event) => onEdgesChange(edges.map((value) => value.edge_id === edge.edge_id ? { ...value, from_node_id: event.target.value } : value))}>{nodeOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select><input aria-label={`连线 ${index + 1} 条件`} value={edge.condition_label} disabled={disabled} placeholder="条件（无条件可留空）" className="rounded-md border border-border bg-card px-2 py-1.5 text-xs" onChange={(event) => onEdgesChange(edges.map((value) => value.edge_id === edge.edge_id ? { ...value, condition_label: event.target.value } : value))} /><select aria-label={`连线 ${index + 1} 终点`} value={edge.to_node_id} disabled={disabled} className="rounded-md border border-border bg-card px-2 py-1.5 text-xs" onChange={(event) => onEdgesChange(edges.map((value) => value.edge_id === edge.edge_id ? { ...value, to_node_id: event.target.value } : value))}>{nodeOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select><Button variant="ghost" size="sm" disabled={disabled || edges.length <= 1} onClick={() => onEdgesChange(edges.filter((value) => value.edge_id !== edge.edge_id))}>删除</Button></div>)}</div>
    </div>
  );
}

export function FigureItem({ fileId, item, detail, loading, onLoad, onRepaired, showTechnical = false, canReviewStructure = false }: { showTechnical?: boolean; canReviewStructure?: boolean; fileId: string; item: LibraryParsedContentItem; detail: LibraryParsedFigure | null; loading: boolean; onLoad: () => void; onRepaired?: () => Promise<void> }) {
  const { user } = useAuth();
  const referenceSource = useContext(ReferenceSourceContext);
  const [assetUrl, setAssetUrl] = useState<string | null>(null);
  const [assetError, setAssetError] = useState<string | null>(null);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [reviewDetail, setReviewDetail] = useState<LibraryParsedFigure | null>(null);
  const [editing, setEditing] = useState(false);
  const [editNodes, setEditNodes] = useState<EditableFigureNode[]>([]);
  const [editEdges, setEditEdges] = useState<EditableFigureEdge[]>([]);
  const [repair, setRepair] = useState<LibraryStructureRepair | null>(null);
  const pollGeneration = useRef(0);
  const activeDetail = reviewDetail ?? detail;
  useEffect(() => () => { pollGeneration.current += 1; }, []);
  useEffect(() => {
    let objectUrl: string | null = null;
    if (!activeDetail?.bbox || !activeDetail.parse_run_id) {
      setAssetUrl(null);
      return undefined;
    }
    void fetchLibraryParsedFigureAsset(fileId, item.id, referenceSource)
      .then((blob) => {
        objectUrl = URL.createObjectURL(blob);
        setAssetUrl(objectUrl);
      })
      .catch(() => setAssetError("原图裁剪暂不可用"));
    return () => { if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [activeDetail?.bbox, activeDetail?.parse_run_id, fileId, item.id, referenceSource]);
  const submitReview = async (decision: "accepted" | "rejected") => {
    if (user?.role !== "admin") {
      toast.error("仅管理员可以复核流程图结构。");
      return;
    }
    if (!activeDetail?.parse_run_id || !activeDetail.graph_hash) {
      toast.error("流程图版本标识不完整，请刷新后重试。");
      return;
    }
    setReviewBusy(true);
    try {
      const updated = await reviewLibraryParsedFigure(fileId, item.id, {
        expected_parse_run_id: activeDetail.parse_run_id,
        expected_graph_hash: activeDetail.graph_hash,
        decision,
        reason: decision === "accepted" ? "管理员完成整图核对" : "管理员拒绝当前图形结构",
      }, referenceSource);
      setAssetError(null);
      setReviewDetail(updated);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "保存图形复核失败");
    } finally {
      setReviewBusy(false);
    }
  };
  const beginEdit = () => {
    if (!activeDetail) return;
    setEditNodes(editableFigureNodes(activeDetail));
    setEditEdges(editableFigureEdges(activeDetail));
    setRepair(null);
    setEditing(true);
  };
  const submitGraphRepair = async (nodes: EditableFigureNode[], edges: EditableFigureEdge[]) => {
    if (reviewBusy) return;
    if (!activeDetail?.parse_run_id || !activeDetail.document_ir_hash || !activeDetail.graph_hash || !activeDetail.asset_hash) {
      toast.error("流程图来源或版本标识不完整，请刷新后重试。");
      return;
    }
    if (!nodes.some((node) => node.node_kind === "start") || !nodes.some((node) => node.node_kind === "terminal")) {
      toast.error("修订后的流程图必须至少包含一个开始节点和一个结束节点。");
      return;
    }
    if (!window.confirm("将根据当前节点和连线创建新的解析与检索版本；旧版本保持可回滚。是否继续？")) return;
    const generation = ++pollGeneration.current;
    setReviewBusy(true);
    try {
      let current = await createLibraryFigureGraphRepair(fileId, item.id, {
        expected_parse_run_id: activeDetail.parse_run_id,
        expected_document_ir_hash: activeDetail.document_ir_hash,
        expected_graph_hash: activeDetail.graph_hash,
        expected_asset_hash: activeDetail.asset_hash,
        caption: activeDetail.caption ?? [],
        notes: Array.isArray((activeDetail as LibraryParsedFigure & { note?: string[] }).note) ? (activeDetail as LibraryParsedFigure & { note?: string[] }).note ?? [] : [],
        nodes,
        edges,
      }, referenceSource);
      setRepair(current);
      for (let attempt = 0; attempt < 120 && ["queued", "running"].includes(current.status); attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        if (pollGeneration.current !== generation) return;
        current = await getLibraryStructureRepair(fileId, current.repair_id, referenceSource);
        setRepair(current);
      }
      if (pollGeneration.current !== generation) return;
      if (current.status !== "active") throw new Error(repairFailureMessage(current));
      toast.success("流程图修订已生成新版本，并通过同一检索投影链路激活。");
      setEditing(false);
      setReviewDetail(null);
      await onRepaired?.();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "生成流程图修订版本失败");
    } finally {
      setReviewBusy(false);
    }
  };
  const submitRepair = () => submitGraphRepair(editNodes, editEdges);
  const confirmUnchangedGraph = () => {
    if (!activeDetail) {
      toast.error("流程图结构尚未加载，请先查看结构状态。");
      return;
    }
    return submitGraphRepair(editableFigureNodes(activeDetail), editableFigureEdges(activeDetail));
  };
  const nodeText = new Map((activeDetail?.nodes ?? []).map((node) => [String(node.node_id || ""), String(node.text || "")]));
  const reviewable = Boolean(canReviewStructure && activeDetail && user?.role === "admin" && isReviewableFigure(activeDetail) && activeDetail.graph_hash);
  const extracted = isReviewableFigure(activeDetail ?? item);
  return <div className="space-y-3"><p className="text-sm font-medium">{item.figure_kind || "图形"}</p>{assetUrl ? <img src={assetUrl} alt={`${item.figure_kind || "图形"} 原图裁剪`} className="max-h-80 w-full rounded border border-faint object-contain" /> : assetError ? <p className="text-xs text-muted-foreground">{assetError}</p> : null}{extracted && <p className="text-xs text-muted-foreground">{activeDetail?.qa_eligible || item.qa_eligible ? "这张图已核对" : "这张图待核对，暂不用于问答"}</p>}{(extracted || !assetUrl) && <Button variant="outline" size="sm" onClick={onLoad} disabled={loading}>{loading ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}{extracted ? activeDetail ? "已展开结构" : "查看结构状态" : "查看原图"}</Button>}{activeDetail && extracted && !activeDetail.qa_eligible ? <p className="text-xs text-warning-fg">请逐条对照原图核对箭头方向；接受前不进入检索或结构问答。</p> : null}{activeDetail?.edges?.length && !editing ? <div className="space-y-1 rounded-lg border border-faint p-3 text-xs"><p className="font-semibold">连线路径</p>{activeDetail.edges.map((edge, index) => <p key={String(edge.edge_id || index)} className="leading-relaxed">{nodeText.get(String(edge.from_node_id || "")) || "?"} → {edge.condition_label ? `[${String(edge.condition_label)}] ` : ""}{nodeText.get(String(edge.to_node_id || "")) || "?"}</p>)}</div> : null}{editing ? <FigureGraphEditor nodes={editNodes} edges={editEdges} disabled={reviewBusy} onNodesChange={setEditNodes} onEdgesChange={setEditEdges} /> : null}{reviewable ? <div className="flex flex-wrap gap-2">{editing ? <><Button size="sm" disabled={reviewBusy} onClick={() => void submitRepair()}>{reviewBusy ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}确认修改并生成新版本</Button><Button variant="ghost" size="sm" disabled={reviewBusy} onClick={() => setEditing(false)}>取消修改</Button></> : <><Button variant="outline" size="sm" disabled={reviewBusy} onClick={() => void confirmUnchangedGraph()}>{reviewBusy ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}确认无误</Button><Button variant="outline" size="sm" disabled={reviewBusy} onClick={beginEdit}>需要修改</Button><Button variant="ghost" size="sm" disabled={reviewBusy} onClick={() => void submitReview("rejected")}>拒绝结构</Button></>}</div> : null}{repair && <StructureRepairProgress repair={repair} />}{showTechnical && (activeDetail?.structure_mermaid || !!activeDetail?.natural_language_paths?.length) && <AdminTechnicalDetails>
    <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all text-xs">{activeDetail.structure_mermaid}</pre>
    {activeDetail.natural_language_paths?.map((path, index) => <p key={index}>{path}</p>)}
  </AdminTechnicalDetails>}</div>;
}
