"use client";

import React, {useEffect, useRef, useState, type CSSProperties} from "react";
import {pdfjs} from "@/components/document-distillation/SourcePdfCanvas";
import {OriginalPage, originalLocationNotice, originalPageError} from "@/components/result-view/OriginalPage";
import type {CitationLocation} from "@/lib/knowledge-source-preview";
import type {PDFDocumentProxy, RenderTask} from "pdfjs-dist";

import {boxesForViewport, type LocationPage} from "@/lib/citation-page-geometry";
import {pdfDocumentOptions} from "@/lib/pdfjs-options";

function CanvasCopy({canvas, style, className, alt}: {
  canvas: HTMLCanvasElement; style: CSSProperties; className: string; alt: string;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const target = ref.current;
    if (!target) return;
    target.width = canvas.width;
    target.height = canvas.height;
    target.getContext("2d")?.drawImage(canvas, 0, 0);
  }, [canvas]);
  return <canvas ref={ref} className={className} style={style} aria-label={alt} role="img" />;
}

function PdfPage({pdf, page, location, url, title, onOpen}: {
  pdf: PDFDocumentProxy; page: number; location?: LocationPage; url: string; title: string; onOpen: () => void;
}) {
  const [result, setResult] = useState<{canvas: HTMLCanvasElement; width: number; height: number; rotation: number; view: number[]} | null>(null);
  const [failed, setFailed] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let active = true;
    let task: RenderTask | undefined;
    setResult(null);
    setFailed(false);
    void pdf.getPage(page).then(async original => {
      if (!active) return;
      const viewport = original.getViewport({scale: 1});
      const dpr = Math.max(1, Math.min(2, window.devicePixelRatio || 1));
      const scale = Math.min(3000 / viewport.width, 3600 / viewport.height, 1400 * dpr / viewport.width);
      const renderViewport = original.getViewport({scale});
      const canvas = document.createElement("canvas");
      canvas.width = Math.ceil(renderViewport.width);
      canvas.height = Math.ceil(renderViewport.height);
      const canvasContext = canvas.getContext("2d");
      if (!canvasContext) throw new Error("canvas unavailable");
      task = original.render({canvas, canvasContext, viewport: renderViewport, background: "white"});
      await task.promise;
      if (active) setResult({canvas, width: viewport.width, height: viewport.height, rotation: viewport.rotation, view: original.view});
    }).catch(() => {if (active) setFailed(true);});
    return () => {active = false; task?.cancel();};
  }, [pdf, page]);
  const boxes = result ? boxesForViewport(location, result) : [];
  useEffect(() => {
    if (result) {
      const target = root.current?.querySelector(boxes.length ? '[data-testid="source-zoom"]' : '[data-testid="source-original-page"]');
      target?.scrollIntoView?.({block: "start"});
    }
  }, [result, boxes.length]);
  return <div ref={root}>
    <OriginalPage page={page} boxes={boxes} title={title}
      size={result ? {w: result.width, h: result.height} : null}
      openUrl={url + "#page=" + page} onOpen={onOpen}
      imageError={failed ? originalPageError : undefined}
      renderPage={result ? (style, className, alt) => <CanvasCopy canvas={result.canvas} style={style} className={className} alt={alt}/> : undefined}>
      {result && (!boxes.length || !location?.complete) && <p className="text-xs text-muted-foreground">{originalLocationNotice}</p>}
    </OriginalPage>
  </div>;
}

export function CitationPdfCanvas({url, initialPage, location, title, onOpen}: {
  url: string; initialPage?: number | null; location?: CitationLocation["citation_location"];
  title: string; onOpen: () => void;
}) {
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [error, setError] = useState(false);
  const [selected, setSelected] = useState(location?.pages[0]?.page_no || initialPage || 1);
  useEffect(() => {
    let active = true;
    const task = pdfjs.getDocument({url, ...pdfDocumentOptions});
    task.promise.then(value => {if (active) setPdf(value);}, () => {if (active) setError(true);});
    return () => {active = false; void task.destroy();};
  }, [url]);
  if (error) return <p role="status">{originalPageError}</p>;
  if (!pdf) return <p>正在加载原页…</p>;
  if (selected < 1 || selected > pdf.numPages) return <p role="status">{originalPageError}</p>;
  const page = selected;
  return <div className="space-y-2">
    <nav className="flex flex-wrap items-center gap-2 text-xs" aria-label="原文页码">
      <button type="button" disabled={page <= 1} onClick={() => setSelected(page - 1)}>上一页</button>
      {location?.pages.map(item => {
        const roles = item.roles ?? item.boxes.map(box => box.role);
        const labels = [roles.includes("citation") && "引用内容", roles.includes("header") && "表头"].filter(Boolean);
        return <button key={item.page_no} type="button" aria-current={page === item.page_no ? "page" : undefined}
          className="rounded border px-2 py-1 text-primary" onClick={() => setSelected(item.page_no)}>
          第 {item.page_no} 页／{labels.join("、") || "引用内容"}
        </button>;
      })}
      <span>{page} / {pdf.numPages}</span>
      <button type="button" disabled={page >= pdf.numPages} onClick={() => setSelected(page + 1)}>下一页</button>
    </nav>
    {location?.complete === false && location.pages.every(item => item.complete) &&
      <p className="text-xs text-muted-foreground">部分引用位置未能定位，请对照原文。</p>}
    <PdfPage key={page} pdf={pdf} page={page} location={location?.pages.find(item => item.page_no === page)}
      url={url} title={title} onOpen={onOpen} />
  </div>;
}
