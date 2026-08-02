"use client";

import React, { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, FileText, Loader2, Search, ZoomIn, ZoomOut } from "lucide-react";

import {
  ApiRequestError,
  fetchLibraryFileBlob,
  getCurrentDocumentSourceChunks,
  getLibraryFile,
  type DocumentSourceChunkPage,
  type LibraryFile,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const SourcePdfCanvas = lazy(() =>
  import("@/components/document-distillation/SourcePdfCanvas").then((module) => ({
    default: module.SourcePdfCanvas,
  })),
);

const PAGE_SIZE = 20;
/** Below this the surface stops being a comparison surface; scroll instead. */
const MIN_WORKSPACE_HEIGHT = 420;
/** Breathing room under the workspace so it does not sit on the viewport edge. */
const WORKSPACE_BOTTOM_GUTTER = 24;
/** The page/zoom control rows and the surface's own padding, above the rendered page. */
const PDF_CHROME_HEIGHT = 84;
/** The default favors readable text; `适页` returns to a full-page view. */
const DEFAULT_PDF_ZOOM = 1.5;
const MIN_PDF_ZOOM = 0.5;
const MAX_PDF_ZOOM = 2.5;
const PDF_ZOOM_STEP = 0.25;

function clampPdfZoom(value: number): number {
  return Math.max(MIN_PDF_ZOOM, Math.min(MAX_PDF_ZOOM, Math.round(value * 100) / 100));
}

type DocumentSourceWorkspaceProps = {
  documentId: string;
  /** Source file of the *current* source run, resolved by the caller from the DB. */
  sourceFileId: string | null;
  documentTitle: string;
  rebuilding?: boolean;
  /** May be async: the slice list is re-read as soon as the rebuild resolves. */
  onRebuildSourceIndex?: () => void | Promise<void>;
  /** Fallback viewer for non-PDF sources or a failed inline load. */
  onOpenFilePreview?: (page: number) => void;
};

/**
 * `pending` until the file's own metadata says whether it can be rendered here.
 * The chunk list waits for that answer rather than guessing, because only an
 * inline source gives the list a current page to follow.
 */
type SourceKind = "pending" | "inline" | "external";

/**
 * Remaining viewport height for a surface that starts at `ref`.
 *
 * The workspace is one comparison surface, so its height is what the viewport
 * still allows — never what the chunk list happens to add up to. Only its own
 * distance from the top of the viewport decides that, and that distance moves
 * whenever the page chrome above it does (an error strip, a progress banner),
 * so it is measured instead of hard-coded. The element's own height never feeds
 * back into the measurement: `top` is decided entirely above it.
 */
function useRemainingViewportHeight(ref: React.RefObject<HTMLElement>): number {
  const [height, setHeight] = useState(MIN_WORKSPACE_HEIGHT);
  useEffect(() => {
    function measure() {
      const node = ref.current;
      if (!node) return;
      const { top } = node.getBoundingClientRect();
      setHeight(Math.max(MIN_WORKSPACE_HEIGHT, window.innerHeight - top - WORKSPACE_BOTTOM_GUTTER));
    }
    measure();
    window.addEventListener("resize", measure);
    // Chrome appearing above the workspace changes where it starts, and that is
    // visible as a document height change.
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    observer?.observe(document.body);
    return () => {
      window.removeEventListener("resize", measure);
      observer?.disconnect();
    };
  }, [ref]);
  return height;
}

/**
 * 原文优先工作区: the current source file on the left, its real 原文切片 on the right.
 *
 * This is the page a document opens on, because 原文 RAG is the capability every
 * document has; 定向整理 is an optional derived result on top of it. Nothing here
 * writes, re-parses or re-indexes, and the slice list is the same text 文档问答
 * answers from — not the generic 资料库 index.
 *
 * The two sides are one surface, not two stacked blocks: the application owns
 * the current source page, the right list reads that page's slices, and each
 * side scrolls inside its own bounded box so browsing slices never scrolls the
 * source away.
 */
export function DocumentSourceWorkspace({
  documentId,
  sourceFileId,
  documentTitle,
  rebuilding = false,
  onRebuildSourceIndex,
  onOpenFilePreview,
}: DocumentSourceWorkspaceProps) {
  const [page, setPage] = useState<DocumentSourceChunkPage | null>(null);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [indexUnavailable, setIndexUnavailable] = useState(false);
  const [draftQuery, setDraftQuery] = useState("");
  const [query, setQuery] = useState("");
  const [pdfPage, setPdfPage] = useState(1);
  const [pageDraft, setPageDraft] = useState("1");
  const [pdfTotalPages, setPdfTotalPages] = useState<number | null>(null);
  const [pdfZoom, setPdfZoom] = useState(DEFAULT_PDF_ZOOM);
  const [file, setFile] = useState<LibraryFile | null>(null);
  const [sourceKind, setSourceKind] = useState<SourceKind>("pending");
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);

  const rootRef = useRef<HTMLDivElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const workspaceHeight = useRemainingViewportHeight(rootRef);

  // Guards a slow earlier page from overwriting a newer one, and lets 重试 ask
  // for the page that actually failed rather than the last one that worked.
  const requestIdRef = useRef(0);
  const requestedRef = useRef<{ offset: number; query: string }>({ offset: 0, query: "" });
  // Read inside the page-change effect, which must not re-run when it changes:
  // a running search owns the list, and moving the source page must not clear it.
  const queryRef = useRef("");

  /**
   * Only an inline source has a page the list can follow. A non-PDF or
   * unreadable source keeps the whole-document list it has always shown, so the
   * page filter can never strand the user on a page they cannot leave.
   */
  const pageSyncEnabled = sourceKind === "inline";
  const pageFilter = pageSyncEnabled ? pdfPage : null;

  const load = useCallback(
    async (nextOffset: number, nextQuery: string, nextPage: number | null) => {
      // A search is deliberately cross-page: it drops the page filter rather
      // than intersecting with it.
      const requestedPage = nextQuery ? null : nextPage;
      const token = ++requestIdRef.current;
      requestedRef.current = { offset: nextOffset, query: nextQuery };
      queryRef.current = nextQuery;
      setLoading(true);
      setError(null);
      setIndexUnavailable(false);
      try {
        const result = await getCurrentDocumentSourceChunks(
          documentId,
          nextOffset,
          PAGE_SIZE,
          nextQuery,
          requestedPage,
        );
        if (requestIdRef.current !== token) return;
        setPage(result);
        setOffset(result.offset);
        setQuery(nextQuery);
        // A new result set is read from its top, not from wherever the previous
        // one had been scrolled to.
        if (listRef.current) listRef.current.scrollTop = 0;
      } catch (cause) {
        if (requestIdRef.current !== token) return;
        setIndexUnavailable(
          cause instanceof ApiRequestError && cause.error_code === "document_source_index_unavailable",
        );
        setError(cause instanceof Error ? cause.message : "加载原文切片失败");
      } finally {
        if (requestIdRef.current === token) setLoading(false);
      }
    },
    [documentId],
  );

  /**
   * The chunk list follows the current source page. This is also the first
   * read, so there is exactly one code path deciding what the list shows.
   */
  useEffect(() => {
    if (sourceKind === "pending") return;
    if (queryRef.current) return;
    void load(0, "", pageFilter);
  }, [load, pageFilter, sourceKind]);

  useEffect(() => () => { requestIdRef.current = -1; }, []);

  // The PDF is fetched once per source file, never per page turn.
  useEffect(() => {
    if (!sourceFileId) {
      setFile(null);
      setBlobUrl(null);
      setSourceKind("external");
      return;
    }
    let active = true;
    let created = "";
    setPdfError(null);
    setPdfTotalPages(null);
    setPdfZoom(DEFAULT_PDF_ZOOM);
    setSourceKind("pending");
    void (async () => {
      try {
        const nextFile = await getLibraryFile(sourceFileId);
        if (!active) return;
        setFile(nextFile);
        if (!nextFile.original_name.toLowerCase().endsWith(".pdf")) {
          setSourceKind("external");
          return;
        }
        // Decided from the metadata alone: the list must not wait behind a
        // multi-megabyte download to learn which page it is on.
        setSourceKind("inline");
        const blob = await fetchLibraryFileBlob(sourceFileId, { inline: true });
        if (!active) return;
        created = URL.createObjectURL(blob);
        setBlobUrl(created);
      } catch (cause) {
        if (!active) return;
        setSourceKind("external");
        setPdfError(cause instanceof Error ? cause.message : "原文文件当前无法内嵌预览。");
      }
    })();
    return () => {
      active = false;
      setBlobUrl(null);
      if (created) URL.revokeObjectURL(created);
    };
  }, [sourceFileId]);

  /** Every page change goes through here, so it can never leave the document. */
  const goToPage = useCallback(
    (next: number) => {
      if (!Number.isFinite(next)) return;
      const bounded = Math.max(1, pdfTotalPages ? Math.min(Math.floor(next), pdfTotalPages) : Math.floor(next));
      setPdfPage(bounded);
      setPageDraft(String(bounded));
    },
    [pdfTotalPages],
  );

  // A slice can name a page beyond a document that turned out to be shorter.
  useEffect(() => {
    if (pdfTotalPages && pdfPage > pdfTotalPages) {
      setPdfPage(pdfTotalPages);
      setPageDraft(String(pdfTotalPages));
    }
  }, [pdfPage, pdfTotalPages]);

  /**
   * A synchronous rebuild that succeeded has already replaced the index, so the
   * error on screen is stale. Re-read immediately instead of making the user
   * press 重试 as well; a failed rebuild simply reloads into the same error.
   */
  async function rebuildThenReload() {
    if (!onRebuildSourceIndex) return;
    try {
      await onRebuildSourceIndex();
    } catch {
      return; // The rebuild itself failed; the error already on screen stands.
    }
    await load(0, requestedRef.current.query, pageFilter);
  }

  function locate(pageNo: number | null) {
    if (pageNo == null) return;
    if (pageSyncEnabled) {
      // The same app-owned state the controls drive: the viewer moves and,
      // unless a search owns the list, the slices follow.
      goToPage(pageNo);
      return;
    }
    onOpenFilePreview?.(pageNo);
  }

  const sourceTotal = page?.source_total ?? 0;
  const matchedTotal = page?.matched_total ?? page?.total ?? 0;
  const shown = page?.items.length ?? 0;
  const rangeStart = shown > 0 ? offset + 1 : 0;
  const hasPrev = offset > 0;
  const hasNext = offset + PAGE_SIZE < matchedTotal;
  const hasChunkPager = matchedTotal > PAGE_SIZE;
  const chunkRange = pageSyncEnabled && !query
    ? `本页切片第 ${rangeStart}-${offset + shown} 条 / 共 ${matchedTotal} 条`
    : `第 ${rangeStart}-${offset + shown} 条 / 共 ${matchedTotal} 条`;

  return (
    <div
      ref={rootRef}
      className="grid min-h-0 gap-4 px-5 py-4 lg:h-[var(--source-workspace-height)] lg:grid-cols-[minmax(0,1fr)_minmax(0,26rem)] lg:overflow-hidden"
      style={{ ["--source-workspace-height" as string]: `${workspaceHeight}px` }}
      data-testid="document-source-workspace"
    >
      <section className="flex min-h-0 min-w-0 flex-col" aria-label="原文文件">
        {pageSyncEnabled ? (
          <>
            {/*
              The application owns the page. There is no second, hidden page
              state inside a PDF plugin that could drift away from this one.
            */}
            <div
              className="flex shrink-0 flex-wrap items-center gap-2"
              data-testid="document-source-pdf-controls"
            >
              <Button
                variant="outline"
                size="sm"
                disabled={pdfPage <= 1}
                data-testid="document-source-pdf-prev"
                onClick={() => goToPage(pdfPage - 1)}
              >
                上一页
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={pdfTotalPages != null && pdfPage >= pdfTotalPages}
                data-testid="document-source-pdf-next"
                onClick={() => goToPage(pdfPage + 1)}
              >
                下一页
              </Button>
              <form
                className="flex items-center gap-1"
                onSubmit={(event) => {
                  event.preventDefault();
                  goToPage(Number(pageDraft));
                }}
              >
                <Input
                  className="h-8 w-16"
                  value={pageDraft}
                  inputMode="numeric"
                  aria-label="跳转到原文页码"
                  onChange={(event) => setPageDraft(event.target.value)}
                />
              </form>
              {/* No `/N` unless the document actually reported a page count. */}
              <span className="text-xs text-muted-foreground" data-testid="document-source-pdf-page">
                第 {pdfPage} 页{pdfTotalPages ? ` / 共 ${pdfTotalPages} 页` : ""}
              </span>
              <div className="flex items-center gap-1" role="group" aria-label="PDF 缩放">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={pdfZoom <= MIN_PDF_ZOOM}
                  data-testid="document-source-pdf-zoom-out"
                  aria-label="缩小 PDF"
                  onClick={() => setPdfZoom((current) => clampPdfZoom(current - PDF_ZOOM_STEP))}
                >
                  <ZoomOut className="size-4" />
                  缩小
                </Button>
                <span className="min-w-12 text-center text-xs text-muted-foreground" aria-live="polite" data-testid="document-source-pdf-zoom">
                  {Math.round(pdfZoom * 100)}%
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={pdfZoom >= MAX_PDF_ZOOM}
                  data-testid="document-source-pdf-zoom-in"
                  aria-label="放大 PDF"
                  onClick={() => setPdfZoom((current) => clampPdfZoom(current + PDF_ZOOM_STEP))}
                >
                  <ZoomIn className="size-4" />
                  放大
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  data-testid="document-source-pdf-zoom-fit"
                  onClick={() => setPdfZoom(1)}
                >
                  适页
                </Button>
              </div>
            </div>
            <div
              className="mt-2 flex min-h-0 flex-1 justify-center overflow-auto rounded-lg bg-white p-3"
              data-testid="document-source-pdf-surface"
            >
              {blobUrl ? (
                <Suspense fallback={<div className="py-12 text-center text-sm text-muted-foreground">正在加载 PDF…</div>}>
                  <SourcePdfCanvas
                    url={blobUrl}
                    pageNumber={pdfPage}
                    fitHeight={Math.max(MIN_WORKSPACE_HEIGHT - PDF_CHROME_HEIGHT, workspaceHeight - PDF_CHROME_HEIGHT)}
                    zoom={pdfZoom}
                    title={`${documentTitle} 原文`}
                    onLoadSuccess={(numPages) => setPdfTotalPages(numPages)}
                    onLoadError={(cause) => setPdfError(cause.message)}
                  />
                </Suspense>
              ) : (
                <div className="py-12 text-center text-sm text-muted-foreground">正在加载 PDF…</div>
              )}
            </div>
          </>
        ) : (
          <div
            className="flex min-h-[240px] flex-1 flex-col items-center justify-center gap-3 rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground"
            data-testid="document-source-file-fallback"
          >
            <FileText className="size-8" />
            <p>
              {pdfError
                || (!sourceFileId
                  ? "当前源没有可预览的原文文件。"
                  : file && !file.original_name.toLowerCase().endsWith(".pdf")
                    ? "这份原文不是 PDF，无法内嵌翻页。"
                    : "正在准备原文预览…")}
            </p>
            {onOpenFilePreview ? (
              <Button variant="outline" size="sm" onClick={() => onOpenFilePreview(pdfPage)}>
                打开原文文件
              </Button>
            ) : null}
          </div>
        )}
      </section>

      <section className="flex min-h-0 min-w-0 flex-col" aria-label="原文切片">
        {/* Header, search and the current-page context stay put while the list
            below them scrolls. */}
        <div className="shrink-0">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="secondary" data-testid="document-source-chunk-total">
              {sourceTotal} 个原文切片已可检索
            </Badge>
            {query ? (
              <span className="text-xs text-muted-foreground" data-testid="document-source-chunk-matched">
                命中 {matchedTotal} 条
              </span>
            ) : null}
          </div>
          <form
            className="mt-3 flex gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              // Submitting an empty box clears the search, which is the same
              // request as "show the current page".
              void load(0, draftQuery.trim(), pageFilter);
            }}
          >
            {/* Submit-only: typing must not fire a backend read per keystroke. */}
            <Input
              value={draftQuery}
              onChange={(event) => setDraftQuery(event.target.value)}
              placeholder="搜索原文内容"
              aria-label="搜索原文切片"
              maxLength={200}
            />
            <Button type="submit" variant="outline" size="sm" disabled={loading}>
              <Search className="size-4" />
              搜索
            </Button>
          </form>
          <p className="mt-2 text-xs text-muted-foreground" data-testid="document-source-chunk-scope">
            {query
              ? "全文搜索结果，跨所有页面。清空搜索可回到当前页。"
              : pageSyncEnabled
                ? `正在显示第 ${pdfPage} 页的原文切片`
                : "正在显示全文的原文切片"}
          </p>
        </div>

        <div
          ref={listRef}
          tabIndex={0}
          role="group"
          aria-label="原文切片列表"
          className="mt-3 min-h-0 flex-1 space-y-3 overflow-y-auto rounded-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2"
          data-testid="document-source-chunk-scroll"
        >
          {loading ? (
            <div className="flex items-center justify-center py-10" data-testid="document-source-chunk-loading">
              <Loader2 className="size-5 animate-spin text-muted-foreground" />
            </div>
          ) : null}

          {!loading && error ? (
            <div
              className="space-y-2 rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg"
              data-testid="document-source-chunk-error"
            >
              <div className="flex items-center gap-2 font-medium">
                <AlertTriangle className="size-3.5" />
                无法加载原文切片
              </div>
              <p className="pl-5">{error}</p>
              <div className="flex gap-2 pl-5">
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 text-xs"
                  data-testid="document-source-chunk-retry"
                  onClick={() => void load(requestedRef.current.offset, requestedRef.current.query, pageFilter)}
                >
                  重试
                </Button>
                {/* Only a genuinely missing index offers a rebuild; a query that
                    matched nothing returns an ordinary empty page instead. */}
                {indexUnavailable && onRebuildSourceIndex ? (
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 text-xs"
                    disabled={rebuilding}
                    data-testid="document-source-chunk-rebuild"
                    onClick={() => void rebuildThenReload()}
                  >
                    重新建立索引
                  </Button>
                ) : null}
              </div>
            </div>
          ) : null}

          {!loading && !error && shown === 0 ? (
            <div className="py-10 text-center text-sm text-muted-foreground" data-testid="document-source-chunk-empty">
              {query ? "没有匹配这次搜索的原文切片。" : "这一页没有原文切片。"}
            </div>
          ) : null}

          {!loading && !error
            ? (page?.items || []).map((chunk) => (
                <div
                  key={chunk.chunk_id}
                  className="rounded-lg border border-faint bg-card p-3"
                  data-testid="document-source-chunk-item"
                >
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <Badge variant="outline" className="text-[10px]">
                      {chunk.page_no != null ? `第 ${chunk.page_no} 页` : "页码未知"}
                    </Badge>
                    {chunk.page_no != null ? (
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-6 text-xs"
                        data-testid={`document-source-locate-${chunk.chunk_id}`}
                        onClick={() => locate(chunk.page_no)}
                      >
                        定位原文
                      </Button>
                    ) : null}
                  </div>
                  <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">{chunk.chunk_text}</p>
                </div>
              ))
            : null}

          {!error && page && hasChunkPager ? (
            <div className="flex items-center justify-between pt-1 text-xs text-muted-foreground">
              <Button
                variant="outline"
                size="sm"
                disabled={loading || !hasPrev}
                data-testid="document-source-chunk-prev"
                aria-label="上一组原文切片"
                onClick={() => void load(Math.max(0, offset - PAGE_SIZE), query, pageFilter)}
              >
                上一组切片
              </Button>
              <span data-testid="document-source-chunk-range">
                {chunkRange}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={loading || !hasNext}
                data-testid="document-source-chunk-next"
                aria-label="下一组原文切片"
                onClick={() => void load(offset + PAGE_SIZE, query, pageFilter)}
              >
                下一组切片
              </Button>
            </div>
          ) : !error && page && pageSyncEnabled && !query && matchedTotal > 0 ? (
            <p className="pt-1 text-right text-xs text-muted-foreground" data-testid="document-source-chunk-page-total">
              本页共 {matchedTotal} 条原文切片
            </p>
          ) : null}
        </div>
      </section>
    </div>
  );
}
