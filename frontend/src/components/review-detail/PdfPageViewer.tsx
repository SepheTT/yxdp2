"use client";

type PdfPageViewerProps = {
  objectUrl: string;
  pageNumber: number;
  title: string;
};

export function PdfPageViewer({
  objectUrl,
  pageNumber,
  title,
}: PdfPageViewerProps) {
  return (
    <iframe
      key={`${objectUrl}-${pageNumber}`}
      data-testid="document-source-pdf-frame"
      title={title}
      src={`${objectUrl}#page=${pageNumber}`}
      className="h-[calc(88vh-220px)] min-h-[520px] w-full rounded-lg border-0 bg-white"
    />
  );
}
