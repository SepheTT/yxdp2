"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, FileText, Loader2 } from "lucide-react";
import { toast } from "sonner";

import {
  getLibraryParsedContent,
  getLibraryParsedFigure,
  getLibraryParsedTable,
  fetchLibraryParsedFigureAsset,
  reviewLibraryParsedFigure,
  type LibraryFile,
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
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState<LibraryParsedContentPage | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const requestId = useRef(0);

  const load = useCallback(async (nextCursor: string | null, append: boolean) => {
    const token = ++requestId.current;
    setError(null);
    append ? setLoadingMore(true) : setLoading(true);
    try {
      const result = await getLibraryParsedContent(file.file_id, { cursor: nextCursor, limit: 50 });
      if (requestId.current !== token) return;
      setPage((previous) => append && previous ? { ...result, items: [...previous.items, ...result.items] } : result);
      setCursor(result.next_cursor);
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

  useEffect(() => {
    void load(null, false);
    return () => { requestId.current = -1; };
  }, [load]);

  return (
    <div data-testid="document-parsed-content-drawer">
      <SheetHeader>
        <SheetTitle className="flex items-center gap-2">
          <FileText className="h-4 w-4 text-muted-foreground" />
          <span className="truncate">查看解析内容 · {file.original_name}</span>
        </SheetTitle>
        <SheetDescription>
          这里展示当前活动解析版本的正文、完整表格矩阵和图形结构状态；未验证结构不会被当作可问答事实。
        </SheetDescription>
      </SheetHeader>

      <div className="space-y-3 px-4 pb-8">
        {page ? <CapabilitySummary page={page} /> : null}
        {loading ? <div className="flex justify-center py-12"><Loader2 className="h-6 w-6 animate-spin text-muted-foreground" /></div> : null}
        {!loading && error ? (
          <div className="space-y-2 rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">
            <div className="flex items-center gap-2 font-medium"><AlertTriangle className="h-3.5 w-3.5" />无法加载解析内容</div>
            <p>{error}</p>
            <Button variant="outline" size="sm" onClick={() => void load(cursor, Boolean(cursor))}>重试</Button>
          </div>
        ) : null}
        {!loading && !error && page?.items.length === 0 ? <div className="py-12 text-center text-sm text-muted-foreground">当前解析版本没有可展示内容。</div> : null}
        {page?.items.map((item) => <ParsedItem key={`${item.kind}:${item.id}`} fileId={file.file_id} item={item} />)}
        {page?.next_cursor ? <Button variant="outline" className="w-full" disabled={loadingMore} onClick={() => void load(page.next_cursor, true)}>{loadingMore ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}加载更多</Button> : null}
      </div>
    </div>
  );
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
