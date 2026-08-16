"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, FileText, Loader2 } from "lucide-react";
import { toast } from "sonner";

import {
  getLibraryParsedContent,
  getLibraryDocumentStructure,
  getLibraryParsedFigure,
  getLibraryParsedTable,
  fetchLibraryParsedFigureAsset,
  reviewLibraryParsedFigure,
  type LibraryFile,
  type LibraryDocumentStructurePage,
  type LibraryParsedContentItem,
  type LibraryParsedContentPage,
  type LibraryParsedFigure,
  type LibraryParsedTable,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  file: LibraryFile;
};

export function DocumentParsedContentDrawer({ open, onOpenChange, file }: Props) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="!w-full !max-w-3xl overflow-y-auto">
        {open ? <DocumentParsedContentDrawerInner key={file.file_id} file={file} /> : null}
      </SheetContent>
    </Sheet>
  );
}

function DocumentParsedContentDrawerInner({ file }: { file: LibraryFile }) {
  const [activeTab, setActiveTab] = useState<"structure" | "raw">("structure");
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState<LibraryParsedContentPage | null>(null);
  const [structure, setStructure] = useState<LibraryDocumentStructurePage | null>(null);
  const [structureUnavailable, setStructureUnavailable] = useState<string | null>(null);
  const requestId = useRef(0);

  const loadRaw = useCallback(async (nextCursor: string | null, append: boolean) => {
    const token = ++requestId.current;
    setError(null);
    append ? setLoadingMore(true) : setLoading(true);
    try {
      const result = await getLibraryParsedContent(file.file_id, { cursor: nextCursor, limit: 50 });
      if (requestId.current !== token) return;
      setPage((previous) => append && previous ? { ...result, items: [...previous.items, ...result.items] } : result);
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

  return (
    <div data-testid="document-parsed-content-drawer">
      <SheetHeader>
        <SheetTitle className="flex items-center gap-2">
          <FileText className="h-4 w-4 text-muted-foreground" />
          <span className="truncate">查看解析内容 · {file.original_name}</span>
        </SheetTitle>
        <SheetDescription>
          默认展示实际参与检索的层级结构；“解析原文”仅用于核对解析器输出，不等同于检索切片。
        </SheetDescription>
      </SheetHeader>

      <div className="space-y-3 px-4 pb-8">
        <div className="grid w-full grid-cols-2 rounded-md bg-secondary p-1" role="tablist">
          <Button role="tab" aria-selected={activeTab === "structure"} variant={activeTab === "structure" ? "secondary" : "ghost"} size="sm" onClick={() => changeTab("structure")}>检索结构</Button>
          <Button role="tab" aria-selected={activeTab === "raw"} variant={activeTab === "raw" ? "secondary" : "ghost"} size="sm" onClick={() => changeTab("raw")}>解析原文</Button>
        </div>
        {activeTab === "structure" ? <div className="space-y-3" role="tabpanel">
            {structure ? <StructureSummary page={structure} /> : null}
            {loading ? <LoadingState /> : null}
            {!loading && error ? <LoadError message={error} onRetry={() => void loadStructure(null, false)} /> : null}
            {!loading && structure && structure.nodes.length === 0 && structure.units.length === 0 ? <EmptyState /> : null}
            {structure?.nodes.map((node) => <StructureNode key={node.structure_node_id} node={node} />)}
            {structure?.units.map((unit) => <StructureUnit key={unit.source_unit_id} unit={unit} />)}
            {structure?.next_cursor ? <Button variant="outline" className="w-full" disabled={loadingMore} onClick={() => void loadStructure(structure.next_cursor, true)}>{loadingMore ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}加载更多结构</Button> : null}
          </div> : null}
        {activeTab === "raw" ? <div className="space-y-3" role="tabpanel">
            <div className="rounded-lg border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
              这里是解析器产物，不是实际召回切片。页眉、页脚、污染或未验证边界会明确标注为“不进入检索”。
            </div>
            {structureUnavailable ? <p className="text-xs text-muted-foreground">结构视图暂不可用，已回退到解析原文：{structureUnavailable}</p> : null}
            {page ? <CapabilitySummary page={page} /> : null}
            {loading ? <LoadingState /> : null}
            {!loading && error ? <LoadError message={error} onRetry={() => void loadRaw(null, false)} /> : null}
            {!loading && !error && page?.items.length === 0 ? <EmptyState /> : null}
            {page?.items.map((item) => <ParsedItem key={`${item.kind}:${item.id}`} fileId={file.file_id} item={item} />)}
            {page?.next_cursor ? <Button variant="outline" className="w-full" disabled={loadingMore} onClick={() => void loadRaw(page.next_cursor, true)}>{loadingMore ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}加载更多原文</Button> : null}
          </div> : null}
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

function StructureSummary({ page }: { page: LibraryDocumentStructurePage }) {
  const resolvedRatio = Number(
    page.metrics.structure_resolved_coverage
      ?? page.metrics.resolved_unit_ratio
      ?? page.metrics.structure_coverage_ratio
      ?? 0,
  );
  const unresolvedCount = Number(
    page.metrics.unresolved_unit_count ?? page.unresolved.length,
  );
  return <div className="space-y-2 rounded-lg border border-faint bg-secondary/40 px-3 py-2 text-xs"><div className="flex flex-wrap gap-1.5"><Badge variant="outline">章节节点 {page.total_nodes}</Badge><Badge variant="outline">内容单元 {page.total_units}</Badge><Badge variant={resolvedRatio >= 0.9 ? "success" : "warning"}>结构覆盖 {Math.round(resolvedRatio * 100)}%</Badge><Badge variant={unresolvedCount ? "warning" : "success"}>未确认结构 {unresolvedCount}</Badge></div><p className="text-muted-foreground">规则 {page.schema_versions.ruleset || "未知"} · 当前活动投影 {page.projection_id}</p></div>;
}

function StructureNode({ node }: { node: LibraryDocumentStructurePage["nodes"][number] }) {
  return <div className="rounded-lg border border-faint bg-card p-3" data-testid="document-structure-node"><div className="flex flex-wrap items-center gap-1.5"><Badge variant="secondary">{node.node_kind}</Badge><Badge variant={node.eligibility === "exhaustive_eligible" ? "success" : "outline"}>{node.eligibility || "未分级"}</Badge><span className="text-xs text-muted-foreground">子项 {node.child_count}</span></div><p className="mt-2 text-sm font-medium">{node.label || node.numbering || "未命名节点"}</p><p className="mt-1 text-xs text-muted-foreground">{node.path.join(" › ") || "根节点"} · 第 {node.start_page_no ?? "?"}–{node.end_page_no ?? "?"} 页</p>{node.span_conflicts.length ? <p className="mt-2 text-xs text-warning-fg">边界限制：{node.span_conflicts.join("、")}</p> : null}</div>;
}

function StructureUnit({ unit }: { unit: LibraryDocumentStructurePage["units"][number] }) {
  const excluded = unit.resolution_status === "unresolved" || unit.source_boundary_status === "unresolved";
  return <div className="rounded-lg border border-faint bg-card p-3" data-testid="document-structure-unit"><div className="flex flex-wrap items-center gap-1.5"><Badge variant="outline">第 {unit.page_no ?? "?"} 页</Badge><Badge variant="secondary">{unit.unit_kind}</Badge><Badge variant={excluded ? "warning" : "success"}>{excluded ? "不进入检索" : "可检索证据"}</Badge></div><p className="mt-2 text-xs text-muted-foreground">{unit.path.join(" › ") || "未归属章节"}</p>{unit.text_preview ? <p className="mt-2 whitespace-pre-wrap break-words text-sm leading-relaxed">{unit.text_preview}</p> : null}{unit.caption?.length ? <p className="mt-2 text-sm font-medium">{unit.caption.join("；")}</p> : null}{excluded ? <p className="mt-2 text-xs text-warning-fg">原因：{unit.unresolved_reason || unit.source_boundary_reason || "结构或来源边界未验证"}</p> : null}</div>;
}

function CapabilitySummary({ page }: { page: LibraryParsedContentPage }) {
  return (
    <div className="space-y-2 rounded-lg border border-faint bg-secondary/40 px-3 py-2 text-xs">
      <div className="flex flex-wrap gap-1.5">
        <Badge variant="outline">正文：{page.capabilities.text}</Badge>
        <Badge variant={page.capabilities.tables === "matrix_safe" ? "success" : "warning"}>表格：{page.capabilities.tables}</Badge>
        <Badge variant={page.capabilities.figures === "qa_eligible" ? "success" : "warning"}>图形：{page.capabilities.figures}</Badge>
      </div>
      {page.limitations.length ? <p className="text-muted-foreground">限制：{page.limitations.join("、")}</p> : null}
    </div>
  );
}

function ParsedItem({ fileId, item }: { fileId: string; item: LibraryParsedContentItem }) {
  const [detail, setDetail] = useState<LibraryParsedTable | LibraryParsedFigure | null>(null);
  const [loading, setLoading] = useState(false);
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
    <div className="rounded-lg border border-faint bg-card p-3" data-testid={`parsed-content-${item.kind}`}>
      <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[10px] text-muted-foreground">
        <Badge variant="outline">{item.page_no != null ? `第 ${item.page_no} 页` : "页码未知"}</Badge>
        <Badge variant="secondary">{item.kind === "text" ? "正文" : item.kind === "table" ? "表格" : "图形"}</Badge>
        {item.kind === "table" ? <Badge variant={item.matrix_status === "matrix_safe" ? "success" : "warning"}>{item.matrix_status}</Badge> : null}
        {item.kind === "figure" ? <Badge variant="warning">{item.graph_extraction_status} / {item.graph_review_status}</Badge> : null}
        {item.kind === "text" && (["header", "footer"].includes(item.role_hint || "") || item.source_boundary_status === "unresolved") ? <Badge variant="warning">不进入检索</Badge> : null}
      </div>
      {item.kind === "text" ? <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">{item.text}</p> : null}
      {item.kind === "table" ? <TableItem item={item} detail={detail as LibraryParsedTable | null} loading={loading} onLoad={loadDetail} /> : null}
      {item.kind === "figure" ? <FigureItem fileId={fileId} item={item} detail={detail as LibraryParsedFigure | null} loading={loading} onLoad={loadDetail} /> : null}
    </div>
  );
}

function TableItem({ item, detail, loading, onLoad }: { item: LibraryParsedContentItem; detail: LibraryParsedTable | null; loading: boolean; onLoad: () => void }) {
  const slots = detail?.slot_map ?? [];
  const legacyCells = detail?.cells ?? [];
  const rows = detail ? Array.from({ length: detail.row_count ?? 0 }, (_, index) => index + 1) : [];
  const columnCount = detail?.column_count ?? 0;
  const dimensionsKnown = rows.length > 0 && columnCount > 0;
  const matrixButtonLabel = item.matrix_status === "matrix_safe" ? "完整矩阵" : "矩阵状态";
  return <div className="space-y-2"><p className="text-sm font-medium">{item.caption?.join("；") || "未命名表格"}</p><p className="text-xs text-muted-foreground">{item.row_count ?? 0} 行 × {item.column_count ?? 0} 列 · {item.structure_status || "结构未知"}</p><Button variant="outline" size="sm" onClick={onLoad} disabled={loading}>{loading ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}{detail ? `已展开${matrixButtonLabel}` : `查看${matrixButtonLabel}`}</Button>{detail && !dimensionsKnown ? <p className="text-xs text-warning-fg">矩阵维度未知{detail.slot_map_unknown_reasons?.length ? `：${detail.slot_map_unknown_reasons.join("、")}` : ""}</p> : null}{detail && dimensionsKnown ? <div className="overflow-x-auto"><table className="w-full border-collapse text-xs"><tbody>{rows.map((row) => <tr key={row}>{Array.from({ length: columnCount }, (_, index) => index + 1).map((column) => { const slot = slots.find((value) => value.row_index === row && value.column_index === column); const legacyCell = !slot ? legacyCells.find((value) => value.row_index === row && value.column_index === column) : null; return <td key={column} className="border border-faint px-2 py-1 align-top">{slot?.cell_value_state === "merged_inherited" ? <span className="text-muted-foreground">↳ {slot.text || "合并"}</span> : slot && slot.cell_value_state !== "parse_unknown" ? slot.text || <span className="text-muted-foreground">[源为空]</span> : legacyCell?.text && legacyCell.cell_value_state !== "parse_unknown" ? <span className="text-warning-fg">[未验证] {legacyCell.text}</span> : <span className="text-warning-fg">[未知]</span>}</td>; })}</tr>)}</tbody></table></div> : null}</div>;
}

function FigureItem({ fileId, item, detail, loading, onLoad }: { fileId: string; item: LibraryParsedContentItem; detail: LibraryParsedFigure | null; loading: boolean; onLoad: () => void }) {
  const { user } = useAuth();
  const [assetUrl, setAssetUrl] = useState<string | null>(null);
  const [assetError, setAssetError] = useState<string | null>(null);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [reviewDetail, setReviewDetail] = useState<LibraryParsedFigure | null>(null);
  const activeDetail = reviewDetail ?? detail;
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
    if (!activeDetail?.parse_run_id || !activeDetail.graph_hash || user?.role !== "admin") return;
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
  return <div className="space-y-2"><p className="text-sm font-medium">{item.figure_kind || "图形"}</p>{assetUrl ? <img src={assetUrl} alt={`${item.figure_kind || "图形"} 原图裁剪`} className="max-h-80 w-full rounded border border-faint object-contain" /> : assetError ? <p className="text-xs text-muted-foreground">{assetError}</p> : null}<p className="text-xs text-muted-foreground">节点 {item.node_count ?? 0} · 边 {item.edge_count ?? 0} · {activeDetail?.qa_eligible || item.qa_eligible ? "整图结构已通过核对" : "仅可展示，尚未具备结构问答资格"}</p><Button variant="outline" size="sm" onClick={onLoad} disabled={loading}>{loading ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}{activeDetail ? "已展开结构" : "查看结构状态"}</Button>{activeDetail && !activeDetail.qa_eligible ? <p className="text-xs text-warning-fg">当前图形尚未完成“整图核对接受”，不能据此回答路径或分支问题。</p> : null}{activeDetail && user?.role === "admin" && ["structured", "needs_human_review"].includes(activeDetail.graph_extraction_status || "") && activeDetail.graph_hash ? <div className="flex gap-2"><Button variant="outline" size="sm" disabled={reviewBusy} onClick={() => void submitReview("accepted")}>接受整图结构</Button><Button variant="ghost" size="sm" disabled={reviewBusy} onClick={() => void submitReview("rejected")}>拒绝结构</Button></div> : null}{activeDetail?.nodes?.length ? <div className="space-y-1 text-xs">{activeDetail.nodes.map((node, index) => <div key={String(node.node_id || index)} className="rounded border border-faint px-2 py-1">{String(node.node_kind || "节点")}：{String(node.text || "")}</div>)}</div> : null}</div>;
}
