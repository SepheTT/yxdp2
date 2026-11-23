"use client";

import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  ChevronRight,
  FileText,
  Info,
  ListTree,
  Loader2,
  MessageCircleQuestion,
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
  onAskDocument?: () => void;
  askDocumentBusy?: boolean;
};

export function DocumentParsedContentDrawer({ open, onOpenChange, file, onAskDocument, askDocumentBusy = false, onChanged }: Props) {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const [supplementRevision, setSupplementRevision] = useState(0);
  const sourceKey = JSON.stringify([file.file_id, file.active_parse_run_id, file.active_retrieval_projection_id]);
  const content = open ? <DocumentParsedContentDrawerInner
    key={sourceKey}
    supplementRevision={supplementRevision}
    file={file}
    onAskDocument={onAskDocument}
    askDocumentBusy={askDocumentBusy}
    onChanged={onChanged}
  /> : null;
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="!w-full !max-w-5xl overflow-hidden">
        {content && isAdmin
          ? <LibrarySupplements key={sourceKey} file={file} onChanged={() => { setSupplementRevision(v => v + 1); onChanged?.(); }}>
            {content}
          </LibrarySupplements>
          : content}
      </SheetContent>
    </Sheet>
  );
}

function DocumentParsedContentDrawerInner({ file, onAskDocument, askDocumentBusy, supplementRevision, onChanged }: { file: LibraryFile; onAskDocument?: () => void; askDocumentBusy: boolean; supplementRevision: number; onChanged?: () => void }) {
  const parentChanged = useRef(onChanged);
  parentChanged.current = onChanged;
  const { user } = useAuth();
  const showTechnical = user?.role === "admin";
  const [activeTab, setActiveTab] = useState<"structure" | "raw">("structure");
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState<LibraryParsedContentPage | null>(null);
  const [structure, setStructure] = useState<LibraryDocumentStructurePage | null>(null);
  const [structureUnavailable, setStructureUnavailable] = useState<string | null>(null);
  const [showDecorations, setShowDecorations] = useState(false);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [structureQuery, setStructureQuery] = useState("");
  const [jumpTarget, setJumpTarget] = useState<string | null>(null);
  const [rawKind, setRawKind] = useState<"all" | "text" | "table" | "figure">("all");
  const requestId = useRef(0);

  const loadRaw = useCallback(async (nextCursor: string | null, append: boolean) => {
    const token = ++requestId.current;
    setError(null);
    append ? setLoadingMore(true) : setLoading(true);
    try {
      const result = await getLibraryParsedContent(file.file_id, { cursor: nextCursor, limit: 50 });
      if (requestId.current !== token) return;
      setPage((previous) => append && previous ? { ...result, items: [...previous.items, ...result.items] } : result);
      return result;
    } catch (err) {
      if (requestId.current !== token) return;
      setError(err instanceof Error ? err.message : "加载解析内容失败");
    } finally {
      if (requestId.current === token) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  }, [file.file_id]);

  const loadStructure = useCallback(async (nextCursor: string | null, append: boolean) => {
    const token = ++requestId.current;
    setError(null);
    append ? setLoadingMore(true) : setLoading(true);
    try {
      const result = await getLibraryDocumentStructure(file.file_id, { cursor: nextCursor, limit: 50 });
      if (requestId.current !== token) return;
      setStructure((previous) => append && previous ? {
        ...result,
        nodes: [...previous.nodes, ...result.nodes],
        units: [...previous.units, ...result.units],
        unresolved: [...previous.unresolved, ...result.unresolved],
      } : result);
      setSelectedNodeId((current) => current ?? result.nodes[0]?.structure_node_id ?? null);
      setStructureUnavailable(null);
    } catch (err) {
      if (requestId.current !== token) return;
      const message = err instanceof Error ? err.message : "结构视图暂不可用";
      setStructureUnavailable(message);
      setActiveTab("raw");
      await loadRaw(null, false);
    } finally {
      if (requestId.current === token) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  }, [file.file_id, loadRaw]);

  useEffect(() => {
    void loadStructure(null, false);
    return () => { requestId.current = -1; };
  }, [loadStructure]);

  const changeTab = (value: string) => {
    const next = value === "raw" ? "raw" : "structure";
    setActiveTab(next);
    if (next === "raw" && !page) void loadRaw(null, false);
    if (next === "structure" && !structure && !structureUnavailable) void loadStructure(null, false);
  };

  const refreshAfterRepair = useCallback(async () => {
    parentChanged.current?.();
    requestId.current += 1;
    setPage(null);
    setStructure(null);
    setSelectedNodeId(null);
    setStructureUnavailable(null);
    await loadRaw(null, false);
    await loadStructure(null, false);
    setActiveTab("raw");
  }, [loadRaw, loadStructure]);

  useEffect(() => {
    if (supplementRevision) void refreshAfterRepair();
  }, [supplementRevision, refreshAfterRepair]);

  useEffect(() => {
    if (!jumpTarget) return;
    const target = document.getElementById(jumpTarget);
    if (target) { target.scrollIntoView({ behavior: "smooth", block: "start" }); target.focus(); setJumpTarget(null); }
  }, [jumpTarget, page, rawKind, showDecorations]);

  const jumpToItem = async (item: LibraryParsedContentItem) => {
    setRawKind("all");
    setShowDecorations(true);
    let cursor = page?.next_cursor;
    let found = page?.items.some((value) => value.kind === item.kind && value.id === item.id);
    while (!found && cursor) {
      const result = await loadRaw(cursor, true);
      if (!result) return;
      found = result.items.some((value) => value.kind === item.kind && value.id === item.id);
      cursor = result.next_cursor;
    }
    if (found) setJumpTarget(parsedItemAnchor(item));
  };

  const isSystemFile = file.visibility_scope === "system";
  const canRepairStructure = user?.role === "admin" && (isSystemFile || user.user_id === file.owner_user_id);
  const repairPermissionHint = isSystemFile ? "仅管理员可修复" : PERSONAL_REPAIR_PERMISSION_HINT;

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="document-parsed-content-drawer">
      <SheetHeader className="shrink-0 border-b border-faint pb-4 pe-12">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <SheetTitle className="flex items-center gap-2">
              <FileText className="h-5 w-5 shrink-0 text-primary" />
              <span className="truncate">文档内容 · {file.original_name}</span>
            </SheetTitle>
            <SheetDescription className="mt-1">
              查看章节层级或按页核对原文。文档整理不是原文问答的前置条件。
            </SheetDescription>
          </div>
          {onAskDocument ? (
            <Button className="shrink-0" size="sm" disabled={askDocumentBusy} data-testid="parsed-content-ask-document" onClick={onAskDocument}>
              {askDocumentBusy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <MessageCircleQuestion className="mr-2 h-4 w-4" />}
              问原文
            </Button>
          ) : null}
        </div>
      </SheetHeader>

      <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-8 pt-4">
        <div className="grid w-full grid-cols-1 gap-2 sm:grid-cols-2" role="tablist" aria-label="解析内容视图">
          <ViewTab
            active={activeTab === "structure"}
            icon={<ListTree className="h-5 w-5" />}
            label="文档结构"
            description="按章节查看层级、页码与可核对内容"
            controls="document-structure-panel"
            onClick={() => changeTab("structure")}
          />
          <ViewTab
            active={activeTab === "raw"}
            icon={<FileText className="h-5 w-5" />}
            label="原文内容"
            description="按页连续查看正文、表格和图形"
            controls="document-raw-panel"
            onClick={() => changeTab("raw")}
          />
        </div>
        {activeTab === "structure" ? <div id="document-structure-panel" className="mt-4 space-y-4" role="tabpanel" aria-label="文档结构">
            {structure ? <StructureSummary page={structure} showTechnical={showTechnical} /> : null}
            {loading ? <LoadingState /> : null}
            {!loading && error ? <LoadError message={error} onRetry={() => void loadStructure(null, false)} /> : null}
            {!loading && structure && structure.nodes.length === 0 && structure.units.length === 0 ? <EmptyState /> : null}
            {structure?.nodes.length ? <StructureExplorer showTechnical={showTechnical} nodes={structure.nodes} selectedNodeId={selectedNodeId} query={structureQuery} onQueryChange={setStructureQuery} onSelect={setSelectedNodeId} /> : null}
            {showTechnical && structure?.units.length ? <details className="rounded-xl border border-border bg-card shadow-sm"><summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 text-sm font-semibold"><span>高级信息（技术）</span><span className="text-xs font-normal text-muted-foreground">来源单元 {structure.units.length} 个</span></summary><div className="space-y-2 border-t border-faint p-3">{structure.units.map((unit) => <StructureUnit key={unit.source_unit_id} unit={unit} />)}</div></details> : null}
            {structure?.next_cursor ? <Button variant="outline" className="w-full" disabled={loadingMore} onClick={() => void loadStructure(structure.next_cursor, true)}>{loadingMore ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}加载更多结构</Button> : null}
          </div> : null}
        {activeTab === "raw" ? <div id="document-raw-panel" className="mt-4 space-y-4" role="tabpanel" aria-label="原文内容">
            {structureUnavailable ? <p className="text-xs text-muted-foreground">暂时无法按章节查看。下方显示已识别的原文。</p> : null}
            {page ? <CapabilitySummary showTechnical={showTechnical} page={page} canRepairStructure={canRepairStructure} canReviewFigures={canRepairStructure} repairPermissionHint={repairPermissionHint} onJump={(item) => void jumpToItem(item)} /> : null}
            {loading ? <LoadingState /> : null}
            {!loading && error ? <LoadError message={error} onRetry={() => void loadRaw(null, false)} /> : null}
            {!loading && !error && page?.items.length === 0 ? <EmptyState /> : null}
            {page ? <RawContentBrowser showTechnical={showTechnical} fileId={file.file_id} items={page.items} kind={rawKind} showDecorations={showDecorations} canRepairStructure={canRepairStructure} repairPermissionHint={repairPermissionHint} onRepaired={refreshAfterRepair} onKindChange={setRawKind} onToggleDecorations={() => setShowDecorations((value) => !value)} /> : null}
            {page?.next_cursor ? <Button variant="outline" className="w-full" disabled={loadingMore} onClick={() => void loadRaw(page.next_cursor, true)}>{loadingMore ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}加载更多原文</Button> : null}
          </div> : null}
      </div>
    </div>
  );
}

function ViewTab({ active, icon, label, description, controls, onClick }: { active: boolean; icon: ReactNode; label: string; description: string; controls: string; onClick: () => void }) {
  return (
    <button
      type="button"
      role="tab"
      aria-label={label}
      aria-selected={active}
      aria-controls={controls}
      className={`group flex min-h-20 items-center gap-3 rounded-xl border p-4 text-start shadow-sm transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[rgba(43,184,206,0.28)] ${active ? "border-primary bg-primary text-primary-foreground shadow-md" : "border-border bg-card text-foreground hover:border-primary/50 hover:bg-surface-subtle"}`}
      onClick={onClick}
    >
      <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-lg ${active ? "bg-white/15 text-white" : "bg-secondary text-primary"}`}>{icon}</span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2 text-sm font-semibold"><span>{label}</span>{active ? <span className="rounded-full bg-white/15 px-2 py-0.5 text-[10px] font-medium">当前视图</span> : null}</span>
        <span className={`mt-1 block text-xs leading-relaxed ${active ? "text-primary-foreground/80" : "text-muted-foreground"}`}>{description}</span>
      </span>
      <ChevronRight className={`h-4 w-4 shrink-0 transition-transform ${active ? "rotate-90 text-white" : "text-muted-foreground group-hover:translate-x-0.5"}`} />
    </button>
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

function StructureSummary({ page, showTechnical }: { page: LibraryDocumentStructurePage; showTechnical: boolean }) {
  const resolvedRatio = Number(
    page.metrics.structure_resolved_coverage
      ?? page.metrics.resolved_unit_ratio
      ?? page.metrics.structure_coverage_ratio
      ?? 0,
  );
  const unresolvedCount = Number(
    page.metrics.unresolved_unit_count ?? page.unresolved.length,
  );
  return (
    <section className="rounded-xl border border-border bg-card p-4 shadow-sm" aria-labelledby="structure-summary-title">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div><h3 id="structure-summary-title" className="text-sm font-semibold">文档结构概览</h3><p className="mt-1 text-xs text-muted-foreground">按章节查看标题和原文页码。</p></div>
        <div className="flex flex-wrap gap-1.5"><Badge variant="outline">已识别 {page.total_nodes} 个章节</Badge>{unresolvedCount ? <Badge variant="warning">{unresolvedCount} 处内容的章节范围或原文位置待核对</Badge> : <Badge variant="success">结构已确认</Badge>}</div>
      </div>
      <div className={`mt-3 flex items-start gap-2 rounded-lg border px-3 py-2.5 text-xs ${page.evidence_state === "partial_with_limits" ? "border-warning-border bg-warning-bg text-warning-fg" : "border-success-border bg-success-bg text-success-fg"}`}>
        {page.evidence_state === "partial_with_limits" ? <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" /> : <Check className="mt-0.5 h-3.5 w-3.5 shrink-0" />}
        <p>{page.evidence_state === "partial_with_limits" ? "已核对的内容仍可用于问答。部分内容的章节范围或原文位置待核对。" : "已确认章节范围和原文位置。"}</p>
      </div>
      {showTechnical ? <details className="mt-3 text-xs"><summary className="inline-flex cursor-pointer list-none items-center gap-1.5 font-medium text-muted-foreground hover:text-foreground"><Info className="h-3.5 w-3.5" />高级信息（技术）</summary><div className="mt-2 grid gap-2 rounded-lg bg-surface-subtle px-3 py-2 text-muted-foreground sm:grid-cols-2"><p>检索子切片：{page.projection_summary.child_chunk_count}</p><p>父级上下文：{page.projection_summary.semantic_parent_count}</p><p>来源单元：{page.total_units}</p><p>结构覆盖：{Math.round(resolvedRatio * 100)}%</p><p>结构规则：{page.schema_versions.ruleset || "未知"}</p><p className="break-all">活动投影：{page.projection_id}</p></div></details> : null}
    </section>
  );
}

function StructureExplorer({ nodes, selectedNodeId, query, onQueryChange, onSelect, showTechnical }: { showTechnical: boolean; nodes: LibraryDocumentStructurePage["nodes"]; selectedNodeId: string | null; query: string; onQueryChange: (value: string) => void; onSelect: (value: string) => void }) {
  const selectedNode = nodes.find((node) => node.structure_node_id === selectedNodeId) ?? nodes[0];
  return (
    <section className="overflow-hidden rounded-xl border border-border bg-card shadow-sm" aria-labelledby="structure-explorer-title">
      <div className="border-b border-faint px-4 py-3"><h3 id="structure-explorer-title" className="text-sm font-semibold">章节结构</h3><p className="mt-1 text-xs text-muted-foreground">左侧选择章节，右侧查看层级、页码和完整性状态。</p></div>
      <div className="grid min-h-[420px] lg:grid-cols-[minmax(280px,0.9fr)_minmax(0,1.35fr)]">
        <div className="border-b border-faint bg-surface-subtle/60 p-3 lg:border-b-0 lg:border-e">
          <label className="relative block"><Search className="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" /><span className="sr-only">搜索章节</span><input value={query} onChange={(event) => onQueryChange(event.target.value)} placeholder="搜索章节标题" className="h-9 w-full rounded-md border border-border bg-card ps-9 pe-3 text-sm outline-none placeholder:text-muted-foreground focus:border-primary focus:ring-2 focus:ring-[rgba(43,184,206,0.18)]" /></label>
          <div className="mt-3 max-h-[54vh] space-y-1 overflow-y-auto pe-1" role="tree" aria-label="章节目录"><StructureTree nodes={nodes} selectedNodeId={selectedNode?.structure_node_id ?? null} query={query} onSelect={onSelect} /></div>
        </div>
        <div className="min-w-0 p-4">{selectedNode ? <StructureNodeDetail node={selectedNode} showTechnical={showTechnical} /> : <p className="text-sm text-muted-foreground">请选择一个章节查看详情。</p>}</div>
      </div>
    </section>
  );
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
  const eligible = node.eligibility === "exhaustive_eligible";
  return <button type="button" role="treeitem" aria-selected={selected} className={`flex w-full items-start gap-2 rounded-lg py-2 pe-2 text-start transition-colors ${selected ? "bg-primary text-primary-foreground" : "text-foreground hover:bg-secondary"}`} style={{ paddingInlineStart: 8 + Math.min(depth, 5) * 14 }} onClick={() => onSelect(node.structure_node_id)}><span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${selected ? "bg-white" : eligible ? "bg-emerald-500" : node.eligibility === "unresolved" ? "bg-amber-500" : "bg-slate-400"}`} /><span className="min-w-0 flex-1"><span className="line-clamp-2 text-xs font-medium leading-relaxed">{node.label || node.numbering || "未命名节点"}</span><span className={`mt-0.5 block text-[10px] ${selected ? "text-primary-foreground/75" : "text-muted-foreground"}`}>第 {node.start_page_no ?? "?"}–{node.end_page_no ?? "?"} 页 · {node.child_count} 个下级小节</span></span><ChevronRight className={`mt-1 h-3.5 w-3.5 shrink-0 ${selected ? "text-white" : "text-muted-foreground"}`} /></button>;
}

function StructureNodeDetail({ node, showTechnical }: { showTechnical: boolean; node: LibraryDocumentStructurePage["nodes"][number] }) {
  const kindLabel = node.node_kind === "semantic_group" ? "语义组" : node.node_kind === "list_group" ? "列表组" : "章节";
  const eligibilityLabel = node.eligibility === "exhaustive_eligible" ? "已确认本节范围" : node.eligibility === "parent_expandable" ? "可查看相关段落" : "章节范围待核对";
  const friendlyLimits = uniqueFriendlyLimits(node.span_conflicts);
  return <div data-testid="document-structure-node"><div className="flex flex-wrap items-center gap-1.5"><Badge variant="secondary">{kindLabel}</Badge><Badge variant={node.eligibility === "exhaustive_eligible" ? "success" : node.eligibility === "unresolved" ? "warning" : "outline"}>{eligibilityLabel}</Badge><span className="text-xs text-muted-foreground">{node.child_count} 个下级小节</span></div><h4 className="mt-4 text-base font-semibold leading-relaxed">{node.label || node.numbering || "未命名节点"}</h4><div className="mt-4 space-y-3 text-sm"><div><p className="text-xs font-medium text-muted-foreground">层级路径</p><div className="mt-1 flex flex-wrap items-center gap-1 text-xs">{(node.path.length ? node.path : ["根节点"]).map((part, index) => <span key={`${part}-${index}`} className="inline-flex items-center gap-1"><span className="rounded bg-secondary px-2 py-1">{part}</span>{index < node.path.length - 1 ? <ChevronRight className="h-3 w-3 text-muted-foreground" /> : null}</span>)}</div></div><div className="grid grid-cols-2 gap-3"><div className="rounded-lg bg-surface-subtle px-3 py-2"><p className="text-xs text-muted-foreground">原文页码</p><p className="mt-1 font-medium">第 {node.start_page_no ?? "?"}–{node.end_page_no ?? "?"} 页</p></div><div className="rounded-lg bg-surface-subtle px-3 py-2"><p className="text-xs text-muted-foreground">章节范围</p><p className="mt-1 font-medium">{eligibilityLabel}</p></div></div>{friendlyLimits.length ? <div className="rounded-lg border border-warning-border bg-warning-bg px-3 py-2.5 text-warning-fg"><div className="flex items-center gap-2 text-xs font-semibold"><AlertTriangle className="h-3.5 w-3.5" />需要核对的范围或位置</div><ul className="mt-2 space-y-1 text-xs">{friendlyLimits.map((limit) => <li key={limit}>· {limit}</li>)}</ul>{showTechnical ? <details className="mt-2"><summary className="cursor-pointer text-[11px] underline underline-offset-2">查看技术原因</summary><div className="mt-1 space-y-1 break-all font-mono text-[10px] opacity-80">{node.span_conflicts.map((conflict) => <p key={conflict}>{conflict}</p>)}</div></details> : null}</div> : <div className="flex items-start gap-2 rounded-lg border border-success-border bg-success-bg px-3 py-2.5 text-xs text-success-fg"><Check className="mt-0.5 h-3.5 w-3.5 shrink-0" /><p>{node.eligibility === "exhaustive_eligible" ? "已确认本节范围，可按页码查看原件。" : "可参考相关段落。整节内容仍需对照原件。"}</p></div>}</div></div>;
}

function StructureUnit({ unit }: { unit: LibraryDocumentStructurePage["units"][number] }) {
  const excluded = unit.retrieval_status ? unit.retrieval_status !== "returned" : unit.resolution_status === "unresolved" || unit.source_boundary_status === "unresolved";
  const partial = unit.source_fragment_coverage_status === "partial";
  const reason = unit.retrieval_reason || unit.unresolved_reason || unit.source_boundary_reason;
  return (
    <div
      className="rounded-lg border border-faint bg-card p-3"
      data-testid="document-structure-unit"
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant="outline">第 {unit.page_no ?? "?"} 页</Badge>
        <Badge variant="secondary">{unitKindLabel(unit.unit_kind)}</Badge>
        <SupplementUnitTools
          page={unit.page_no ?? 1}
          unit={String(unit.unit_id || unit.source_unit_id)}
        />
        <Badge variant={excluded ? "warning" : "success"}>
          {excluded ? "不进入检索" : `检索子切片 ${unit.retrieval_chunk_count ?? 0}`}
        </Badge>
        {partial ? <Badge variant="warning">局部原文已挽救</Badge> : null}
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
            <details className="mt-1">
              <summary className="cursor-pointer text-[11px] underline underline-offset-2">
                查看技术原因
              </summary>
              <p className="mt-1 break-all font-mono text-[10px]">{reason}</p>
            </details>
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
  return (
    <section className="rounded-xl border border-border bg-card p-4 shadow-sm" aria-labelledby="raw-summary-title">
      <div><h3 id="raw-summary-title" className="text-sm font-semibold">原文内容</h3><p className="mt-1 text-xs text-muted-foreground">按原始页码连续查看系统识别到的正文、表格和图形。</p></div>
      {reviewItems.length ? <div className="mt-3 rounded-lg border border-warning-border bg-warning-bg px-3 py-2.5 text-xs text-warning-fg"><p className="font-semibold">部分内容需核对</p><ul className="mt-1 space-y-1">{reviewItems.map((item) => <li key={`${item.kind}:${item.id}`}><button type="button" className="underline underline-offset-2" onClick={() => onJump(item)}>{reviewItemLabel(item)}</button></li>)}</ul></div> : null}
      {unextracted ? <p className="mt-3 text-xs text-muted-foreground">{unextracted} 张图未提取结构，仅保存为图片，不参与问答。</p> : null}
      {permissionLimitedTables ? <p className="mt-2 text-xs text-muted-foreground">{permissionLimitedTables} 处表格存在结构限制，{repairPermissionHint}。</p> : null}
      {unavailableTables ? <p className="mt-2 text-xs text-muted-foreground">{unavailableTables} 处表格缺少可靠定位，暂不能修复。</p> : null}
      {showTechnical ? <details className="mt-3 text-xs"><summary className="inline-flex cursor-pointer list-none items-center gap-1.5 font-medium text-muted-foreground hover:text-foreground"><Info className="h-3.5 w-3.5" />高级信息（技术）</summary><div className="mt-2 grid gap-2 sm:grid-cols-3"><CapabilityCard label="正文" value={capabilityLabel("text", page.capabilities.text)} ready={page.capabilities.text === "available"} /><CapabilityCard label="表格" value={capabilityLabel("table", page.capabilities.tables)} ready={page.capabilities.tables === "matrix_safe"} /><CapabilityCard label="图形" value={capabilityLabel("figure", page.capabilities.figures)} ready={page.capabilities.figures === "qa_eligible"} /></div>{page.limitations.length ? <div className="mt-2 space-y-1 break-all font-mono text-[10px] text-muted-foreground">{page.limitations.map((limitation) => <p key={limitation}>{limitation}</p>)}</div> : null}</details> : null}
    </section>
  );
}

function CapabilityCard({ label, value, ready }: { label: string; value: string; ready: boolean }) {
  return <div className={`rounded-lg border px-3 py-2.5 ${ready ? "border-success-border bg-success-bg" : "border-warning-border bg-warning-bg"}`}><div className={`flex items-center gap-1.5 text-xs font-semibold ${ready ? "text-success-fg" : "text-warning-fg"}`}>{ready ? <Check className="h-3.5 w-3.5" /> : <AlertTriangle className="h-3.5 w-3.5" />}{label}</div><p className="mt-1 text-xs text-foreground">{value}</p></div>;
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
  const [detail, setDetail] = useState<LibraryParsedTable | LibraryParsedFigure | null>(null);
  const [loading, setLoading] = useState(false);
  const [repairOpen, setRepairOpen] = useState(false);
  const loadDetail = async () => {
    if (item.kind === "text" || detail) return;
    setLoading(true);
    try {
      setDetail(item.kind === "table" ? await getLibraryParsedTable(fileId, item.id) : await getLibraryParsedFigure(fileId, item.id));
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
        <Badge variant="secondary">
          {item.kind === "text" ? "正文" : item.kind === "table" ? "表格" : "图形"}
        </Badge>
        {item.kind === "table" ? (
          <Badge variant={item.matrix_status === "matrix_safe" ? "success" : "warning"}>
            {tableStatusLabel(item.matrix_status)}
          </Badge>
        ) : null}
        {item.kind === "figure" ? (
          <Badge variant="warning">
            {figureStatusLabel(item.graph_extraction_status)}
            {isReviewableFigure(item) ? ` / ${figureReviewLabel(item.graph_review_status)}` : ""}
          </Badge>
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

function figureStatusLabel(status?: string | null) {
  return ({ structured: "已提取结构", needs_human_review: "结构待核对", unsupported: "仅保存图片", failed: "未提取结构", unavailable: "结构不可用" } as Record<string, string>)[status || ""] || "未提取结构";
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
  return `生成新版本失败：${code}`;
}

export function TableStructureRepairSheet({ fileId, candidate, originalText, open, onOpenChange, onRepaired }: { fileId: string; candidate: LibraryStructureCandidate; originalText: string; open: boolean; onOpenChange: (open: boolean) => void; onRepaired: () => Promise<void> }) {
  const imageRepair = ["failed_table", "untrusted_table"].includes(candidate.repair_origin || "");
  const [pageAssetHash, setPageAssetHash] = useState<string | null>(null);
  const [imageConfirmed, setImageConfirmed] = useState(false);
  const [caption, setCaption] = useState("");
  const [matrix, setMatrix] = useState<string[][]>(() => createEmptyTableMatrix());
  const [footnote, setFootnote] = useState("");
  const [assetUrl, setAssetUrl] = useState<string | null>(null);
  const [assetError, setAssetError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [repair, setRepair] = useState<LibraryStructureRepair | null>(null);
  const [error, setError] = useState<string | null>(null);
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
    void fetchLibraryStructureCandidateAsset(fileId, candidate.source_item_id, imageRepair)
      .then(async (blob) => {
        const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
        if (cancelled) return;
        setPageAssetHash("sha256:" + Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join(""));
        objectUrl = URL.createObjectURL(blob);
        setAssetUrl(objectUrl);
      })
      .catch((err) => setAssetError(err instanceof Error ? err.message : "原 PDF 区域暂不可用"));
    return () => { cancelled = true; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [candidate.source_item_id, candidate.candidate_hash, fileId, open, imageRepair]);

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
    if (!nextOpen) pollGeneration.current += 1;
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
      });
      setRepair(current);
      for (let attempt = 0; attempt < 120 && ["queued", "running"].includes(current.status); attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        if (pollGeneration.current !== generation) return;
        current = await getLibraryStructureRepair(fileId, current.repair_id);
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
      <SheetContent side="right" className="!w-[96vw] !max-w-[1440px] overflow-hidden p-0">
        <div className="flex h-full min-h-0 flex-col">
        <SheetHeader className="shrink-0 border-b border-faint px-6 py-5 pe-14">
          <SheetTitle>核对表格识别结果</SheetTitle>
          <SheetDescription>左侧看原图，右侧核对识别草稿或人工录入；确认前不会进入检索和问答。</SheetDescription>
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
            {repair ? <p className="text-xs text-muted-foreground">状态：{repair.status} · 阶段：{repair.last_completed_stage || "等待处理"}</p> : null}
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
  return "正文";
}

function capabilityLabel(kind: "text" | "table" | "figure", value: string) {
  if (kind === "text") return value === "available" ? "正文可核对" : "正文存在解析限制";
  if (kind === "table") return value === "matrix_safe" ? "表格结构完整" : "表格存在结构限制";
  return value === "qa_eligible" ? "图形结构可用于问答" : "图形仅供查看，暂不用于结构问答";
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
  return <div className="space-y-2"><p className="text-sm font-medium">{item.caption?.join("；") || "未命名表格"}</p><p className="text-xs text-muted-foreground">{item.row_count ?? 0} 行 × {item.column_count ?? 0} 列 · {tableStatusLabel(item.structure_status)}</p>{footnotes.length ? <div className="rounded-lg bg-surface-subtle px-3 py-2 text-xs leading-relaxed"><p className="font-medium text-foreground">表注</p>{footnotes.map((footnote, index) => <p key={`${index}:${footnote}`} className="mt-1 whitespace-pre-wrap break-words text-muted-foreground">{footnote}</p>)}</div> : null}<Button variant="outline" size="sm" onClick={onLoad} disabled={loading}>{loading ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}{detail ? `已展开${matrixButtonLabel}` : `查看${matrixButtonLabel}`}</Button>{detail && !dimensionsKnown ? <p className="text-xs text-warning-fg">表格行列待核对{showTechnical && detail.slot_map_unknown_reasons?.length ? `：${detail.slot_map_unknown_reasons.join("、")}` : ""}</p> : null}{detail && dimensionsKnown ? <div className="overflow-x-auto"><table className="w-full border-collapse text-xs"><tbody>{rows.map((row) => <tr key={row}>{Array.from({ length: columnCount }, (_, index) => index + 1).map((column) => { const slot = slots.find((value) => value.row_index === row && value.column_index === column); const legacyCell = !slot ? legacyCells.find((value) => value.row_index === row && value.column_index === column) : null; return <td key={column} className="border border-faint px-2 py-1 align-top">{slot?.cell_value_state === "merged_inherited" ? <span className="text-muted-foreground">↳ {slot.text || "合并"}</span> : slot && slot.cell_value_state !== "parse_unknown" ? slot.text || <span className="text-muted-foreground">[源为空]</span> : legacyCell?.text && legacyCell.cell_value_state !== "parse_unknown" ? <span className="text-warning-fg">[未验证] {legacyCell.text}</span> : <span className="text-warning-fg">[未知]</span>}</td>; })}</tr>)}</tbody></table></div> : null}{showTechnical && detail?.structure_html ? <details className="rounded-lg border border-faint bg-surface-subtle p-3 text-xs"><summary className="cursor-pointer font-medium">结构原文（HTML）</summary><pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-all font-mono text-[11px] text-muted-foreground">{detail.structure_html}</pre></details> : null}</div>;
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
    void fetchLibraryParsedFigureAsset(fileId, item.id)
      .then((blob) => {
        objectUrl = URL.createObjectURL(blob);
        setAssetUrl(objectUrl);
      })
      .catch(() => setAssetError("原图裁剪暂不可用"));
    return () => { if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [activeDetail?.bbox, activeDetail?.parse_run_id, fileId, item.id]);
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
      });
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
      });
      setRepair(current);
      for (let attempt = 0; attempt < 120 && ["queued", "running"].includes(current.status); attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        if (pollGeneration.current !== generation) return;
        current = await getLibraryStructureRepair(fileId, current.repair_id);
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
  return <div className="space-y-3"><p className="text-sm font-medium">{item.figure_kind || "图形"}</p>{assetUrl ? <img src={assetUrl} alt={`${item.figure_kind || "图形"} 原图裁剪`} className="max-h-80 w-full rounded border border-faint object-contain" /> : assetError ? <p className="text-xs text-muted-foreground">{assetError}</p> : null}<p className="text-xs text-muted-foreground">节点 {activeDetail?.nodes?.length ?? item.node_count ?? 0} · 边 {activeDetail?.edges?.length ?? item.edge_count ?? 0} · {!extracted ? "这张图只保存为图片，未提取结构，不参与问答" : activeDetail?.qa_eligible || item.qa_eligible ? "整图结构已通过核对" : "结构尚未通过核对，不参与问答"}</p><Button variant="outline" size="sm" onClick={onLoad} disabled={loading}>{loading ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}{activeDetail ? "已展开结构" : "查看结构状态"}</Button>{activeDetail && extracted && !activeDetail.qa_eligible ? <p className="text-xs text-warning-fg">请逐条对照原图核对箭头方向；接受前不进入检索或结构问答。</p> : null}{activeDetail?.edges?.length && !editing ? <div className="space-y-1 rounded-lg border border-faint p-3 text-xs"><p className="font-semibold">连线路径</p>{activeDetail.edges.map((edge, index) => <p key={String(edge.edge_id || index)} className="leading-relaxed">{nodeText.get(String(edge.from_node_id || "")) || "?"} → {edge.condition_label ? `[${String(edge.condition_label)}] ` : ""}{nodeText.get(String(edge.to_node_id || "")) || "?"}</p>)}</div> : null}{editing ? <FigureGraphEditor nodes={editNodes} edges={editEdges} disabled={reviewBusy} onNodesChange={setEditNodes} onEdgesChange={setEditEdges} /> : null}{reviewable ? <div className="flex flex-wrap gap-2">{editing ? <><Button size="sm" disabled={reviewBusy} onClick={() => void submitRepair()}>{reviewBusy ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}确认修改并生成新版本</Button><Button variant="ghost" size="sm" disabled={reviewBusy} onClick={() => setEditing(false)}>取消修改</Button></> : <><Button variant="outline" size="sm" disabled={reviewBusy} onClick={() => void confirmUnchangedGraph()}>{reviewBusy ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}确认无误</Button><Button variant="outline" size="sm" disabled={reviewBusy} onClick={beginEdit}>需要修改</Button><Button variant="ghost" size="sm" disabled={reviewBusy} onClick={() => void submitReview("rejected")}>拒绝结构</Button></>}</div> : null}{repair ? <p className="text-xs text-muted-foreground">修订状态：{repair.status} · {repair.last_completed_stage || "等待处理"}</p> : null}{showTechnical && activeDetail?.structure_mermaid ? <details className="rounded-lg border border-faint bg-surface-subtle p-3 text-xs"><summary className="cursor-pointer font-medium">结构原文（Mermaid）</summary><pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-all font-mono text-[11px] text-muted-foreground">{activeDetail.structure_mermaid}</pre></details> : null}{showTechnical && activeDetail?.natural_language_paths?.length ? <details className="rounded-lg border border-faint bg-surface-subtle p-3 text-xs"><summary className="cursor-pointer font-medium">检索用自然语言</summary><div className="mt-2 space-y-1 text-muted-foreground">{activeDetail.natural_language_paths.map((path, index) => <p key={`${index}:${path}`}>{path}</p>)}</div></details> : null}</div>;
}
