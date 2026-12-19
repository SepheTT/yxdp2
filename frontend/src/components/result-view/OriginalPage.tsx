"use client";
import React, {type CSSProperties, type ReactNode} from "react";

export const originalLocationNotice = '这段摘录无法定位到原文中的唯一位置。';
export const originalPageError = '原页读取失败，以下保留已保存的摘录。';
export const originalLocationError = '定位信息读取失败，以下保留原页和摘录。';
export type PageBox = {id: string; box: [number, number, number, number]};

export function OriginalPage({page, boxes, size, renderPage, title, openUrl, imageError, contentError, onOpen, children}: {
  page: number; boxes: PageBox[]; size: {w: number; h: number} | null;
  renderPage?: (style: CSSProperties, className: string, alt: string) => ReactNode;
  title: string; openUrl?: string; imageError?: string; contentError?: string;
  onOpen?: () => void; children?: ReactNode;
}) {
  const region = zoomRegion(boxes.map(b => b.box));
  return <div className="space-y-2">
    <div className="flex items-baseline justify-between gap-2"><p className="text-sm">第 {page} 页</p>
      {openUrl ? <a href={openUrl} onClick={onOpen} target="_blank" rel="noreferrer" className="text-sm text-primary underline">放大整页（新窗口）</a> : null}</div>
    {renderPage && region && size ? <figure className="space-y-1" data-testid="source-zoom">
      {/* The cited part of the page at reading size; the whole page stays below for context. */}
      <div className="relative overflow-hidden rounded-md border border-faint bg-white"
        style={{boxSizing: "content-box", aspectRatio: `${region.w * size.w} / ${region.h * size.h}`}}>
        {renderPage({width: `${10000 / region.w}%`, height: `${10000 / region.h}%`, left: `${-region.x * 100 / region.w}%`, top: `${-region.y * 100 / region.h}%`}, "absolute max-w-none", title + " · 第" + page + "页 · 引用处放大")}
        {boxes.map(({id, box}) => <span key={id} className="pointer-events-none absolute border-2 border-yellow-500 bg-yellow-300/45"
          style={{left: `${(box[0] - region.x) * 100 / region.w}%`, top: `${(box[1] - region.y) * 100 / region.h}%`,
            width: `${box[2] * 100 / region.w}%`, height: `${box[3] * 100 / region.h}%`}} />)}
      </div>
      <figcaption className="text-xs text-muted-foreground">引用处（放大）</figcaption>
    </figure> : null}
    {renderPage ? <div className="relative" data-testid="source-original-page">{renderPage({}, "block h-auto w-full", title + " · 第" + page + "页")}
        {boxes.map(({id, box}) => <span key={id} data-testid="source-unit-highlight" aria-label="引用原文单元"
            className="pointer-events-none absolute border-2 border-yellow-500 bg-yellow-300/45"
            style={{left: `${box[0]}%`, top: `${box[1]}%`, width: `${box[2]}%`, height: `${box[3]}%`}} />)}
      </div> : !imageError ? <p className="text-sm text-muted-foreground">正在加载原页…</p> : null}
    {imageError || contentError ? <p role="status" className="text-xs text-muted-foreground">{imageError || contentError}</p> : null}
    {children}
  </div>;
}

/** Union of the cited boxes (page percent), padded and at least 30% of the page wide, kept inside the page. */
export function zoomRegion(boxes: [number, number, number, number][]): {x: number; y: number; w: number; h: number} | null {
  if (!boxes.length) return null;
  let x0 = Math.min(...boxes.map(b => b[0])) - 4, y0 = Math.min(...boxes.map(b => b[1])) - 3;
  let x1 = Math.max(...boxes.map(b => b[0] + b[2])) + 4, y1 = Math.max(...boxes.map(b => b[1] + b[3])) + 3;
  const grow = (a: number, b: number, min: number) => { const extra = Math.max(0, min - (b - a)) / 2; return [a - extra, b + extra]; };
  [x0, x1] = grow(x0, x1, 30); [y0, y1] = grow(y0, y1, 6);
  const fit = (a: number, b: number) => { const len = Math.min(100, b - a); const start = Math.min(Math.max(0, a), 100 - len); return [start, len]; };
  const [x, w] = fit(x0, x1), [y, h] = fit(y0, y1);
  return {x, y, w, h};
}
