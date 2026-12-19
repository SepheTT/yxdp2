"use client";

import { useMemo } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import { pdfDocumentOptions } from "@/lib/pdfjs-options";

if (typeof window !== "undefined") {
  const basePath = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
  pdfjs.GlobalWorkerOptions.workerSrc = `${basePath}/pdfjs/pdf.worker.min.mjs`;
}

type SourcePdfCanvasProps = {
  /** Object URL of the already-fetched source file. */
  url: string;
  /** The single page to render. The app owns it; nothing here changes it. */
  pageNumber: number;
  /** Base fit height in CSS pixels; the page is scaled from it. */
  fitHeight: number;
  /** App-owned zoom multiplier. It never changes the selected PDF page. */
  zoom: number;
  title: string;
  onLoadSuccess: (numPages: number) => void;
  onLoadError: (error: Error) => void;
};

/**
 * The 原文 workbench's own PDF surface: exactly one rendered page, chosen by
 * the application.
 *
 * The shared `PdfPageViewer` embeds the browser's PDF plugin in an iframe,
 * where the user scrolls the document to another page and React never learns
 * about it — the workbench's current page would silently stop matching what is
 * on screen, and the page count is never reported at all. Rendering one page to
 * a canvas removes both: there is no other page to move to inside the frame,
 * and `numPages` comes from the document itself.
 *
 * It stays a separate component from `PdfPageViewer` because the other three
 * call sites are one-off previews that do want the plugin's own scrolling, and
 * because `react-pdf` must not be pulled into their bundles or into this
 * workspace's test harness.
 */
export function SourcePdfCanvas({
  url,
  pageNumber,
  fitHeight,
  zoom,
  title,
  onLoadSuccess,
  onLoadError,
}: SourcePdfCanvasProps) {
  // `react-pdf` reloads the document whenever `file`/`options` change identity.
  const file = useMemo(() => ({ url }), [url]);

  return (
    <Document
      file={file}
      options={pdfDocumentOptions}
      onLoadSuccess={(pdf) => onLoadSuccess(pdf.numPages)}
      onLoadError={onLoadError}
      onSourceError={onLoadError}
      loading={<div className="py-10 text-center text-sm text-muted-foreground">正在加载 PDF…</div>}
      error={null}
      // The title belongs to the rendered page, which has no frame of its own.
      aria-label={title}
    >
      <Page
        pageNumber={pageNumber}
        height={Math.round(fitHeight * zoom)}
        renderAnnotationLayer={false}
        renderTextLayer={false}
        loading={<div className="py-10 text-center text-sm text-muted-foreground">正在渲染页面…</div>}
        onLoadError={onLoadError}
        onRenderError={onLoadError}
      />
    </Document>
  );
}

// The citation reader shares the same local worker and physical-page rendering.
export {pdfjs};
