"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Download,
  FileText,
  Loader2,
} from "lucide-react";
import { toast } from "sonner";

import {
  type KbChunkItem,
  type KbChunksResponse,
  downloadKbDocument,
  getKbDocumentChunks,
} from "@/lib/api";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { classifyChunkContent } from "./classifyChunkContent";

const PARSE_STRATEGY_LABELS: Record<string, string> = {
  fast: "Fast",
  vlm_ocr: "选择性 OCR",
  force_vlm_ocr: "强制全页 OCR",
  mineru_table_first: "MinerU 精确解析（表格优先）",
};

// ─── Chunk renderer ──────────────────────────────────────────────────

const IMAGE_PLACEHOLDER_TEXT = "[图片片段，当前未识别出文本]";

function sanitizeChunkPreviewText(text: string): string {
  if (!text) return "";

  const sanitized = text
    .replace(/!\[[^\]]*\]\([^)]+\)/g, IMAGE_PLACEHOLDER_TEXT)
    .replace(/\[(?:image|Image)\s*\d+\]\([^)]+\)/g, IMAGE_PLACEHOLDER_TEXT)
    .replace(/\[(?:image|Image)\s*\d+\]/g, IMAGE_PLACEHOLDER_TEXT)
    .replace(
      new RegExp(`${IMAGE_PLACEHOLDER_TEXT.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?:\\s*${IMAGE_PLACEHOLDER_TEXT.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})+`, "g"),
      IMAGE_PLACEHOLDER_TEXT,
    );

  return sanitized;
}

function ChunkRenderer({ chunk }: { chunk: KbChunkItem }) {
  const contentType = classifyChunkContent(chunk.chunk_text);
  const displayText =
    contentType === "html"
      ? chunk.chunk_text
      : sanitizeChunkPreviewText(chunk.chunk_text);

  if (contentType === "mixed") {
    return (
      <pre className="whitespace-pre-wrap break-words rounded bg-secondary p-3 text-xs leading-relaxed font-mono">
        {displayText}
      </pre>
    );
  }

  if (contentType === "html") {
    return <HtmlIframeRenderer html={chunk.chunk_text} />;
  }

  // markdown or text → MarkdownRenderer
  return (
    <MarkdownRenderer
      content={displayText}
      className="prose prose-sm max-w-none text-sm"
    />
  );
}

function HtmlIframeRenderer({ html }: { html: string }) {
  const [error, setError] = useState(false);
  const iframeRef = useRef<HTMLIFrameElement>(null);

  const srcdoc = `<!DOCTYPE html><html><head>
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:;">
<style>body{font-family:sans-serif;font-size:13px;margin:8px;line-height:1.6}
table{border-collapse:collapse;width:100%} td,th{border:1px solid #ddd;padding:4px 8px}</style>
</head><body>${html}</body></html>`;

  if (error) {
    return (
      <pre className="whitespace-pre-wrap break-words rounded bg-secondary p-3 text-xs leading-relaxed font-mono">
        {html}
      </pre>
    );
  }

  return (
    <iframe
      ref={iframeRef}
      sandbox=""
      srcDoc={srcdoc}
      className="w-full rounded border border-faint"
      style={{ height: "200px", overflow: "auto" }}
      title="HTML chunk preview"
      onError={() => setError(true)}
    />
  );
}

// ─── Status banner ───────────────────────────────────────────────────

function StatusBanner({ data }: { data: KbChunksResponse }) {
  const { parse_status, index_status, last_parse_error_text, stale } = data;

  return (
    <div className="space-y-2">
      {parse_status === "running" && (
        <div className="flex items-center gap-2 rounded-lg border border-info-border bg-info-bg px-3 py-2 text-xs text-info-fg">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          正在解析中...
        </div>
      )}
      {parse_status === "pending" && (
        <div className="flex items-center gap-2 rounded-lg border border-faint bg-secondary px-3 py-2 text-xs text-muted-foreground">
          <FileText className="h-3.5 w-3.5" />
          等待解析
        </div>
      )}
      {parse_status === "failed" && (
        <div className="space-y-1 rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">
          <div className="flex items-center gap-2 font-medium">
            <AlertTriangle className="h-3.5 w-3.5" />
            解析失败
          </div>
          {last_parse_error_text ? (
            <p className="pl-5 text-danger-fg">{last_parse_error_text}</p>
          ) : null}
        </div>
      )}
      {stale && (
        <div className="flex items-center gap-2 rounded-lg border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
          <AlertTriangle className="h-3.5 w-3.5" />
          当前显示的内容可能不是最新解析结果
        </div>
      )}
      {parse_status === "success" && index_status !== "success" && (
        <div className="flex items-center gap-2 rounded-lg border border-faint bg-secondary px-3 py-2 text-xs text-muted-foreground">
          索引未完成，不影响预览
        </div>
      )}
    </div>
  );
}

// ─── Page separator ──────────────────────────────────────────────────

function PageSeparator({ pageNo }: { pageNo: number }) {
  return (
    <div className="flex items-center gap-3 py-1">
      <div className="h-px flex-1 bg-border-faint" />
      <span className="text-[10px] font-medium tracking-wider text-muted-foreground">
        Page {pageNo}
      </span>
      <div className="h-px flex-1 bg-border-faint" />
    </div>
  );
}

// ─── Main drawer component ───────────────────────────────────────────

type KbPreviewDrawerProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  docId: string | null;
};

export function KbPreviewDrawer({ open, onOpenChange, docId }: KbPreviewDrawerProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="!w-full !max-w-2xl overflow-y-auto">
        {/* key={docId} resets all inner state on doc switch without
            touching SheetContent / its Portal — no stale-content frame. */}
        {docId ? (
          <KbPreviewDrawerInner key={docId} docId={docId} />
        ) : (
          <SheetHeader>
            <SheetTitle>文档预览</SheetTitle>
          </SheetHeader>
        )}
      </SheetContent>
    </Sheet>
  );
}

function KbPreviewDrawerInner({ docId }: { docId: string }) {
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [data, setData] = useState<KbChunksResponse | null>(null);
  const [allChunks, setAllChunks] = useState<KbChunkItem[]>([]);
  const [currentPage, setCurrentPage] = useState(1);
  const [downloading, setDownloading] = useState(false);

  // Monotonically increasing token — guards against stale responses when
  // re-opening the same doc while a prior request is still in flight.
  const requestIdRef = useRef(0);

  const loadChunks = useCallback(
    async (page: number, append: boolean, token: number) => {
      if (append) {
        setLoadingMore(true);
      } else {
        setLoading(true);
      }
      try {
        const result = await getKbDocumentChunks(docId, page, 50);
        if (requestIdRef.current !== token) return;
        setData(result);
        setAllChunks((prev) => (append ? [...prev, ...result.chunks] : result.chunks));
        setCurrentPage(page);
      } catch (err) {
        if (requestIdRef.current !== token) return;
        toast.error(err instanceof Error ? err.message : "加载失败");
      } finally {
        if (requestIdRef.current === token) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [docId],
  );

  useEffect(() => {
    const token = ++requestIdRef.current;
    void loadChunks(1, false, token);
    // Invalidate token on unmount so in-flight requests don't toast/setState
    return () => { requestIdRef.current = -1; };
  }, [loadChunks]);

  async function handleDownload() {
    setDownloading(true);
    try {
      await downloadKbDocument(docId);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "下载失败");
    } finally {
      setDownloading(false);
    }
  }

  // Track page_no across chunks for page separators
  let lastPageNo: number | null | undefined = undefined;

  return (
    <>
      <SheetHeader>
        <SheetTitle className="flex items-center gap-2">
          <FileText className="h-4 w-4 text-muted-foreground" />
          <span className="truncate">{data?.doc_title || "文档预览"}</span>
        </SheetTitle>
        <SheetDescription>
          {data ? (
            <span className="flex flex-wrap items-center gap-2">
              <Badge variant="secondary" className="text-[10px]">
                {data.total_chunks} chunks
              </Badge>
              {data.parse_strategy ? (
                <Badge variant="outline" className="text-[10px]">
                  {PARSE_STRATEGY_LABELS[data.parse_strategy] || data.parse_strategy}
                </Badge>
              ) : null}
              <Button
                variant="ghost"
                size="sm"
                className="ml-auto h-7 text-xs"
                disabled={downloading}
                onClick={() => void handleDownload()}
              >
                {downloading ? (
                  <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                ) : (
                  <Download className="mr-1 h-3 w-3" />
                )}
                下载原文件
              </Button>
            </span>
          ) : null}
        </SheetDescription>
      </SheetHeader>

      <div className="space-y-3 px-4 pb-6">
        {/* Loading state */}
        {loading && (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        )}

        {/* Data loaded */}
        {!loading && data && (
          <>
            <StatusBanner data={data} />

            {/* Empty state */}
            {allChunks.length === 0 && data.parse_status !== "running" && (
              <div className="flex flex-col items-center gap-2 py-12 text-center text-muted-foreground">
                <FileText className="h-8 w-8" />
                <p className="text-sm">暂无解析内容</p>
              </div>
            )}

            {/* Chunks */}
            {allChunks.map((chunk, idx) => {
              const showPageSep =
                chunk.page_no != null && chunk.page_no !== lastPageNo;
              lastPageNo = chunk.page_no;
              return (
                <div key={`${chunk.chunk_order}-${idx}`}>
                  {showPageSep && <PageSeparator pageNo={chunk.page_no!} />}
                  <div className="rounded-lg border border-faint bg-card p-3">
                    <ChunkRenderer chunk={chunk} />
                  </div>
                </div>
              );
            })}

            {/* Load more */}
            {data.has_more && (
              <div className="flex justify-center pt-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={loadingMore}
                  onClick={() => void loadChunks(currentPage + 1, true, requestIdRef.current)}
                >
                  {loadingMore ? (
                    <Loader2 className="mr-2 h-3 w-3 animate-spin" />
                  ) : null}
                  加载更多
                </Button>
              </div>
            )}
          </>
        )}
      </div>
    </>
  );
}
