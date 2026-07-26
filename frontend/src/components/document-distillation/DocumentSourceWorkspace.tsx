"use client";

import React, { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, FileText, Loader2, Search } from "lucide-react";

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

const PdfPageViewer = lazy(() =>
  import("@/components/review-detail/PdfPageViewer").then((module) => ({
    default: module.PdfPageViewer,
  })),
);

const PAGE_SIZE = 20;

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
 * 原文优先工作区: the current source file on the left, its real 原文切片 on the right.
 *
 * This is the page a document opens on, because 原文 RAG is the capability every
 * document has; 定向整理 is an optional derived result on top of it. Nothing here
 * writes, re-parses or re-indexes, and the slice list is the same text 文档问答
 * answers from — not the generic 资料库 index.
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
  const [pdfTotalPages, setPdfTotalPages] = useState<number | null>(null);
  const [file, setFile] = useState<LibraryFile | null>(null);
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);

  // Guards a slow earlier page from overwriting a newer one, and lets 重试 ask
  // for the page that actually failed rather than the last one that worked.
  const requestIdRef = useRef(0);
  const requestedRef = useRef<{ offset: number; query: string }>({ offset: 0, query: "" });

  const load = useCallback(
    async (nextOffset: number, nextQuery: string) => {
      const token = ++requestIdRef.current;
      requestedRef.current = { offset: nextOffset, query: nextQuery };
      setLoading(true);
      setError(null);
      setIndexUnavailable(false);
      try {
        const result = await getCurrentDocumentSourceChunks(documentId, nextOffset, PAGE_SIZE, nextQuery);
        if (requestIdRef.current !== token) return;
        setPage(result);
        setOffset(result.offset);
        setQuery(nextQuery);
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

  useEffect(() => {
    void load(0, "");
    return () => { requestIdRef.current = -1; };
  }, [load]);

  // The PDF is fetched once per source file, never per page turn.
  useEffect(() => {
    if (!sourceFileId) {
      setFile(null);
      setBlobUrl(null);
      return;
    }
    let active = true;
    let created = "";
    setPdfError(null);
    setPdfTotalPages(null);
    void (async () => {
      try {
        const nextFile = await getLibraryFile(sourceFileId);
        if (!active) return;
        setFile(nextFile);
        if (!nextFile.original_name.toLowerCase().endsWith(".pdf")) return;
        const blob = await fetchLibraryFileBlob(sourceFileId, { inline: true });
        if (!active) return;
        created = URL.createObjectURL(blob);
        setBlobUrl(created);
      } catch (cause) {
        if (!active) return;
        setPdfError(cause instanceof Error ? cause.message : "原文文件当前无法内嵌预览。");
      }
    })();
    return () => {
      active = false;
      setBlobUrl(null);
      if (created) URL.revokeObjectURL(created);
    };
  }, [sourceFileId]);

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
    await load(0, requestedRef.current.query);
  }

  function locate(pageNo: number | null) {
    if (pageNo == null) return;
    if (blobUrl) {
      setPdfPage(pageNo);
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
  const isPdf = Boolean(blobUrl);

  return (
    <div className="grid gap-4 px-5 py-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,26rem)]" data-testid="document-source-workspace">
      <section className="min-w-0" aria-label="原文文件">
        {isPdf ? (
          <div>
            <Suspense fallback={<div className="py-12 text-center text-sm text-muted-foreground">正在加载 PDF…</div>}>
              {/*
                A page jump only changes the `#page=` fragment, which an already
                loaded iframe ignores. Keying on the page number remounts it, so
                第 3 页 → 第 12 页 really moves.
              */}
              <PdfPageViewer
                key={pdfPage}
                url={blobUrl as string}
                headers={{}}
                pageNumber={pdfPage}
                pageWidth={900}
                title={`${documentTitle} 原文`}
                onDocumentLoadSuccess={(numPages) => setPdfTotalPages(numPages)}
                onDocumentLoadError={(cause) => setPdfError(cause.message)}
              />
            </Suspense>
            <div className="mt-2 text-xs text-muted-foreground" data-testid="document-source-pdf-page">
              {/* No `/N` unless the viewer actually reported a page count. */}
              第 {pdfPage} 页{pdfTotalPages ? ` / 共 ${pdfTotalPages} 页` : ""}
            </div>
          </div>
        ) : (
          <div
            className="flex min-h-[240px] flex-col items-center justify-center gap-3 rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground"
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

      <section className="min-w-0" aria-label="原文切片">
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
            void load(0, draftQuery.trim());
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

        <div className="mt-3 space-y-3">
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
                  onClick={() => void load(requestedRef.current.offset, requestedRef.current.query)}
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
                  className="rounded-lg border border-border-faint bg-card p-3"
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

          {!error && page ? (
            <div className="flex items-center justify-between pt-1 text-xs text-muted-foreground">
              <Button
                variant="outline"
                size="sm"
                disabled={loading || !hasPrev}
                data-testid="document-source-chunk-prev"
                onClick={() => void load(Math.max(0, offset - PAGE_SIZE), query)}
              >
                上一页
              </Button>
              <span data-testid="document-source-chunk-range">
                第 {rangeStart}-{offset + shown} 条 / 共 {matchedTotal} 条
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={loading || !hasNext}
                data-testid="document-source-chunk-next"
                onClick={() => void load(offset + PAGE_SIZE, query)}
              >
                下一页
              </Button>
            </div>
          ) : null}
        </div>
      </section>
    </div>
  );
}
