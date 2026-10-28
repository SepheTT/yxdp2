"use client";

import { useEffect, useMemo, useRef, useState } from "react";

type PdfPageViewerProps = {
  url: string;
  headers: Record<string, string>;
  pageNumber: number;
  /** 页宽上限（px）。不传 = 不设上限（fill 模式下由父级宽度决定）。 */
  pageWidth?: number;
  title: string;
  onDocumentLoadSuccess: (numPages: number | null) => void;
  onDocumentLoadError: (error: Error) => void;
  /**
   * 填满父级：去掉自带的白色卡片、内边距与 520px 固定高，改为跟着父级高度铺满。
   *
   * 用户口径（2026-09-28）："PDF 预览组件层次嵌套好几个 div 里，能不能直接移到最父级然后做适配"
   * —— 所以提供这个可选模式，目前只有资料问答的「查看原文」弹窗用（它把中间的 padding 层、
   * ScrollArea、居中层都去掉了，viewer 直接挂在 DialogContent 下面）。
   * **其余三个调用方不传这个参数，行为一个字都不变**（固定 520px + 白卡 + 居中）。
   */
  fill?: boolean;
  /**
   * 上游（2026-10-28 合并）的调用方把同一语义命名为 `fillHeight`，本地这套叫 `fill`。
   * 两个都收：任一为 true 即"填满父级"，避免因参数名不同把整份调用方回退。
   */
  fillHeight?: boolean;
};

function isDirectObjectUrl(url: string): boolean {
  return url.startsWith("blob:") || url.startsWith("data:");
}

export function PdfPageViewer({
  url,
  headers,
  pageNumber,
  pageWidth,
  title,
  onDocumentLoadSuccess,
  onDocumentLoadError,
  fill = false,
  fillHeight = false,
}: PdfPageViewerProps) {
  // 上游调用方传 fillHeight、本地调用方传 fill：任一为 true 都走"填满父级"分支
  const isFillMode = fill || fillHeight;
  const [objectUrl, setObjectUrl] = useState<string | null>(() => (isDirectObjectUrl(url) ? url : null));
  const iframeRef = useRef<HTMLIFrameElement | null>(null);

  useEffect(() => {
    if (isDirectObjectUrl(url)) {
      setObjectUrl(url);
      return;
    }

    let active = true;
    const controller = new AbortController();

    setObjectUrl(null);

    void fetch(url, {
      headers,
      signal: controller.signal,
      credentials: "same-origin",
    })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error(`PDF 加载失败 (${response.status})`);
        }
        return response.blob();
      })
      .then((blob) => {
        if (!active) return;
        const nextUrl = URL.createObjectURL(blob);
        setObjectUrl(nextUrl);
      })
      .catch((error: unknown) => {
        if (!active || controller.signal.aborted) return;
        onDocumentLoadError(error instanceof Error ? error : new Error("PDF 加载失败"));
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [headers, onDocumentLoadError, url]);

  useEffect(() => {
    if (!objectUrl || objectUrl === url) {
      return;
    }
    return () => URL.revokeObjectURL(objectUrl);
  }, [objectUrl, url]);

  const viewerUrl = useMemo(() => {
    if (!objectUrl) return "";
    return `${objectUrl}#page=${pageNumber}&view=FitH`;
  }, [objectUrl, pageNumber]);

  return (
    <div
      data-testid="document-source-pdf-frame"
      className={
        isFillMode
          // 用户口径（2026-09-28）："预览组件可以来点上下左右的间距" —— 填满父级时留 14px 内边距，
          // 不贴着弹窗四边；iframe 仍是 h-full/w-full，尺寸由这个盒子减去内边距决定。
          ? "flex h-full min-h-0 w-full justify-center p-4"
          : "flex min-h-[520px] w-full justify-center rounded-lg bg-white p-3"
      }
    >
      {viewerUrl ? (
        <iframe
          // The browser PDF viewer ignores a changed #page on the same document,
          // so each page change mounts a fresh frame on the cached blob.
          key={viewerUrl}
          ref={iframeRef}
          title={title}
          src={viewerUrl}
          className={
            isFillMode
              ? "h-full w-full rounded-md border border-faint bg-white"
              : "h-[520px] w-full rounded-md border border-faint bg-white"
          }
          style={isFillMode || pageWidth === undefined ? undefined : { maxWidth: `${pageWidth}px` }}
          onLoad={() => onDocumentLoadSuccess(null)}
        />
      ) : (
        <div
          className={
            isFillMode
              ? "flex h-full w-full items-center justify-center text-sm text-muted-foreground"
              : "flex h-[520px] w-full items-center justify-center text-sm text-muted-foreground"
          }
        >
          正在加载 PDF…
        </div>
      )}
    </div>
  );
}
