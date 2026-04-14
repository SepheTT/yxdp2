"use client";

import { useMemo } from "react";
import { Document, Page, pdfjs } from "react-pdf";

if (typeof window !== "undefined") {
  const basePath = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
  pdfjs.GlobalWorkerOptions.workerSrc = `${basePath}/pdfjs/pdf.worker.min.mjs`;
}

type PdfPageViewerProps = {
  url: string;
  headers: Record<string, string>;
  pageNumber: number;
  pageWidth: number;
  title: string;
  onDocumentLoadSuccess: (numPages: number) => void;
  onDocumentLoadError: (error: Error) => void;
};

export function PdfPageViewer({
  url,
  headers,
  pageNumber,
  pageWidth,
  title,
  onDocumentLoadSuccess,
  onDocumentLoadError,
}: PdfPageViewerProps) {
  const file = useMemo(() => ({ url }), [url]);
  const options = useMemo(() => ({ httpHeaders: headers }), [headers]);

  return (
    <div
      data-testid="document-source-pdf-frame"
      className="flex min-h-[520px] w-full justify-center rounded-lg bg-white p-3"
    >
      <Document
        file={file}
        options={options}
        onLoadSuccess={(pdf) => onDocumentLoadSuccess(pdf.numPages)}
        onLoadError={onDocumentLoadError}
        onSourceError={onDocumentLoadError}
        loading={
          <div className="flex h-[520px] w-full items-center justify-center text-sm text-muted-foreground">
            正在加载 PDF…
          </div>
        }
        error={null}
      >
        <Page
          pageNumber={pageNumber}
          width={pageWidth}
          renderAnnotationLayer={false}
          renderTextLayer={false}
          loading={
            <div className="flex h-[520px] w-full items-center justify-center text-sm text-muted-foreground">
              正在渲染页面…
            </div>
          }
          onLoadError={onDocumentLoadError}
          onRenderError={onDocumentLoadError}
        />
      </Document>
    </div>
  );
}
