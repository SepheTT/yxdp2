"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, FileText, Loader2 } from "lucide-react";

import {
  type DocumentSourceChunkPage,
  getCurrentDocumentSourceChunks,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";

const PAGE_SIZE = 20;

type DocumentSourceChunkDrawerProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  documentId: string | null;
  documentName?: string;
};

/**
 * Read-only viewer for the 原文切片 of a document's current source run.
 *
 * These slices are what 文档问答 actually reads; 知识摘要 is an optional derived
 * result on top of them. The drawer therefore shows the source run's own text
 * and page numbers, and never the generic 资料库 index.
 */
export function DocumentSourceChunkDrawer({
  open,
  onOpenChange,
  documentId,
  documentName,
}: DocumentSourceChunkDrawerProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="!w-full !max-w-2xl overflow-y-auto">
        {/* key={documentId} drops offset/page state when the document changes. */}
        {documentId ? (
          <DocumentSourceChunkDrawerInner
            key={documentId}
            documentId={documentId}
            documentName={documentName}
          />
        ) : (
          <SheetHeader>
            <SheetTitle>原文切片</SheetTitle>
          </SheetHeader>
        )}
      </SheetContent>
    </Sheet>
  );
}

function DocumentSourceChunkDrawerInner({
  documentId,
  documentName,
}: {
  documentId: string;
  documentName?: string;
}) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState<DocumentSourceChunkPage | null>(null);
  const [offset, setOffset] = useState(0);

  // Guards against a slow earlier page overwriting a newer one.
  const requestIdRef = useRef(0);
  // `offset` only moves on success, so it still points at the last page the
  // user actually saw. Retrying must re-request the page that failed instead of
  // quietly walking back to the previous one.
  const requestedOffsetRef = useRef(0);

  const load = useCallback(
    async (nextOffset: number) => {
      const token = ++requestIdRef.current;
      requestedOffsetRef.current = nextOffset;
      setLoading(true);
      setError(null);
      try {
        const result = await getCurrentDocumentSourceChunks(documentId, nextOffset, PAGE_SIZE);
        if (requestIdRef.current !== token) return;
        setPage(result);
        setOffset(result.offset);
      } catch (err) {
        if (requestIdRef.current !== token) return;
        setError(err instanceof Error ? err.message : "加载原文切片失败");
      } finally {
        if (requestIdRef.current === token) setLoading(false);
      }
    },
    [documentId],
  );

  useEffect(() => {
    void load(0);
    return () => { requestIdRef.current = -1; };
  }, [load]);

  const total = page?.total ?? 0;
  const shown = page?.items.length ?? 0;
  const rangeStart = shown > 0 ? offset + 1 : 0;
  const rangeEnd = offset + shown;
  const hasPrev = offset > 0;
  const hasNext = offset + PAGE_SIZE < total;

  return (
    <div data-testid="document-source-chunk-drawer">
      <SheetHeader>
        <SheetTitle className="flex items-center gap-2">
          <FileText className="h-4 w-4 text-muted-foreground" />
          <span className="truncate">原文切片{documentName ? ` · ${documentName}` : ""}</span>
        </SheetTitle>
        <SheetDescription>
          <span className="flex flex-wrap items-center gap-2">
            {page ? (
              <>
                <Badge variant="secondary" className="text-[10px]">
                  共 {total} 条
                </Badge>
                <span className="text-xs" data-testid="document-source-chunk-range">
                  第 {rangeStart}-{rangeEnd} 条
                </span>
              </>
            ) : null}
          </span>
          <span className="mt-1 block text-xs leading-5 text-muted-foreground">
            这些是文档原文的处理结果，文档问答就基于它们回答；知识摘要是在原文之上的可选派生结果。
          </span>
        </SheetDescription>
      </SheetHeader>

      <div className="space-y-3 px-4 pb-6">
        {loading ? (
          <div className="flex items-center justify-center py-12" data-testid="document-source-chunk-loading">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        ) : null}

        {!loading && error ? (
          <div
            className="space-y-2 rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg"
            data-testid="document-source-chunk-error"
          >
            <div className="flex items-center gap-2 font-medium">
              <AlertTriangle className="h-3.5 w-3.5" />
              无法加载原文切片
            </div>
            <p className="pl-5">{error}</p>
            <Button
              variant="outline"
              size="sm"
              className="ml-5 h-7 text-xs"
              data-testid="document-source-chunk-retry"
              onClick={() => void load(requestedOffsetRef.current)}
            >
              重试
            </Button>
          </div>
        ) : null}

        {!loading && !error && page && shown === 0 ? (
          <div
            className="flex flex-col items-center gap-2 py-12 text-center text-muted-foreground"
            data-testid="document-source-chunk-empty"
          >
            <FileText className="h-8 w-8" />
            <p className="text-sm">这一页没有原文切片</p>
          </div>
        ) : null}

        {!loading && !error && page
          ? page.items.map((chunk) => (
              <div
                key={chunk.chunk_id}
                className="rounded-lg border border-border-faint bg-card p-3"
                data-testid="document-source-chunk-item"
              >
                <div className="mb-1.5 flex items-center gap-2 text-[10px] text-muted-foreground">
                  <Badge variant="outline" className="text-[10px]">
                    {chunk.page_no != null ? `第 ${chunk.page_no} 页` : "页码未知"}
                  </Badge>
                </div>
                <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">
                  {chunk.chunk_text}
                </p>
              </div>
            ))
          : null}

        {!error && page ? (
          <div className="flex items-center justify-between pt-2">
            <Button
              variant="outline"
              size="sm"
              disabled={loading || !hasPrev}
              data-testid="document-source-chunk-prev"
              onClick={() => void load(Math.max(0, offset - PAGE_SIZE))}
            >
              上一页
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={loading || !hasNext}
              data-testid="document-source-chunk-next"
              onClick={() => void load(offset + PAGE_SIZE)}
            >
              下一页
            </Button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
