"use client";

import { useEffect, useMemo, useRef, useState } from "react";

type PdfPageViewerProps = {
  url: string;
  headers: Record<string, string>;
  pageNumber: number;
  pageWidth: number;
  title: string;
  onDocumentLoadSuccess: (numPages: number | null) => void;
  onDocumentLoadError: (error: Error) => void;
  /** Fill the parent's height instead of the fixed 520px frame. */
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
  fillHeight = false,
}: PdfPageViewerProps) {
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
      className={fillHeight ? "flex h-full min-h-[520px] w-full justify-center rounded-lg bg-white p-3" : "flex min-h-[520px] w-full justify-center rounded-lg bg-white p-3"}
    >
      {viewerUrl ? (
        <iframe
          // The browser PDF viewer ignores a changed #page on the same document,
          // so each page change mounts a fresh frame on the cached blob.
          key={viewerUrl}
          ref={iframeRef}
          title={title}
          src={viewerUrl}
          className={fillHeight ? "h-full min-h-[520px] w-full rounded-md border border-faint bg-white" : "h-[520px] w-full rounded-md border border-faint bg-white"}
          style={{ maxWidth: `${pageWidth}px` }}
          onLoad={() => onDocumentLoadSuccess(null)}
        />
      ) : (
        <div className="flex h-[520px] w-full items-center justify-center text-sm text-muted-foreground">
          正在加载 PDF…
        </div>
      )}
    </div>
  );
}
