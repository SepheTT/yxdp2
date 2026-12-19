"use client";

import React, { useEffect, useRef, useState } from "react";
import { API_BASE, getAuthToken } from "@/lib/api";
import type { KnowledgeGroundingSource } from "@/lib/knowledge-grounding";
import type { KnowledgeSourceOwner } from "@/lib/knowledge-source-preview";

export type CitationVisualRequest = { path: string; label: string; showText?: boolean };
type Page = { image_id: string; page_no: number; kind: string; width: number; height: number; sha256: string; full_page_allowed: boolean; full_page_sha256?: string };
type Visual = { page: Page; path: string; labels: string[]; texts: string[]; url?: string; failed?: boolean };
const enc = encodeURIComponent;

export function knowledgeVisualRequests(owner: KnowledgeSourceOwner | null | undefined, sources: KnowledgeGroundingSource[], numbers?: number[]): CitationVisualRequest[] {
  if (!owner) return [];
  const base = owner.runtime === "chat"
    ? `/chat/sessions/${enc(owner.sessionId)}/messages/${enc(owner.messageId)}`
    : `/skill-runs/${enc(owner.runId)}`;
  return sources.flatMap((source, index) => source && Number.isInteger(source.page_no) && Number(source.page_no) > 0
    && typeof source.source_ref === "string" && source.source_ref
    && typeof source.document_id === "string" && !source.document_id.startsWith("label:") ? [{
    path: `${base}/knowledge-sources/${enc(source.source_ref)}/citation-visuals`,
    label: `出处 ${numbers?.[index] ?? index + 1} · ${source.document_name} · 第 ${source.page_no} 页`,
  }] : []);
}

async function read(path: string, signal: AbortSignal) {
  const response = await fetch(API_BASE + path, { headers: { Authorization: `Bearer ${getAuthToken()}` }, signal, cache: "no-store" });
  if (!response.ok) throw new Error("原图暂不可用");
  return response;
}

async function imageUrl(path: string, signal: AbortSignal, expected?: string) {
  const response = await read(path, signal);
  const blob = await response.blob();
  if (blob.type !== "image/png") throw new Error("原图暂不可用");
  if (!expected || !/^[0-9a-f]{64}$/.test(expected)) throw new Error("原图暂不可用");
  const hash = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  if (Array.from(new Uint8Array(hash), x => x.toString(16).padStart(2, "0")).join("") !== expected) throw new Error("原图暂不可用");
  return URL.createObjectURL(blob);
}

export function CitationOriginalImages({ requests }: { requests: CitationVisualRequest[] }) {
  const signature = JSON.stringify([...new Map(requests.map(r => [r.path, r])).values()]);
  const [result, setResult] = useState<{signature: string; visuals: Visual[]; unavailable: string[]} | null>(null);
  const [retry, setRetry] = useState(0);
  const anchor = useRef<HTMLDivElement>(null);
  const [nearby, setNearby] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (nearby || !anchor.current || signature === "[]") return;
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) setNearby(true);
    }, {rootMargin: "600px"});
    observer.observe(anchor.current);
    return () => observer.disconnect();
  }, [nearby, signature]);
  useEffect(() => {
    const items: CitationVisualRequest[] = JSON.parse(signature);
    if (!items.length || !nearby) return;
    const controller = new AbortController();
    const urls = new Set<string>();
    async function load() {
      const visuals = new Map<string, Visual>();
      const unavailable: string[] = [];
      // Authorize each individual reference before grouping identical images.
      for (const item of items) {
        if (controller.signal.aborted) return;
        try {
          const data = await (await read(item.path, controller.signal)).json();
          if (data.state === "not_required") continue;
          if (data.state !== "required") unavailable.push(item.label);
          for (const page of (Array.isArray(data.pages) ? data.pages : []) as Page[]) {
            const previous = visuals.get(page.image_id);
            if (previous) {
              if (!previous.labels.includes(item.label)) previous.labels.push(item.label);
              if (item.showText !== false && data.text && !previous.texts.includes(data.text)) previous.texts.push(data.text);
            } else {
              visuals.set(page.image_id, {page, path: item.path, labels: [item.label], texts: item.showText !== false && data.text ? [data.text] : []});
            }
          }
        } catch { if (!controller.signal.aborted) unavailable.push(item.label); }
      }
      if (controller.signal.aborted) return;
      setResult({signature, visuals: [...visuals.values()], unavailable});
      for (const visual of visuals.values()) {
        try {
          const url = await imageUrl(`${visual.path}/${enc(visual.page.image_id)}`, controller.signal, visual.page.sha256);
          if (controller.signal.aborted) { URL.revokeObjectURL(url); return; }
          urls.add(url);
          visual.url = url;
        } catch { if (!controller.signal.aborted) { visual.failed = true; unavailable.push(...visual.labels); } }
        if (controller.signal.aborted) return;
        setResult({signature, visuals: [...visuals.values()].map(v => ({...v})), unavailable: [...unavailable]});
      }
    }
    void load();
    return () => { controller.abort(); urls.forEach(url => URL.revokeObjectURL(url)); };
  }, [signature, retry, nearby]);
  if (signature === "[]") return null;
  if (result?.signature !== signature) return <div ref={anchor} className="not-prose my-2 h-16 rounded border border-faint bg-surface-subtle p-2 text-xs text-muted-foreground" role="status">正在核对原图…</div>;
  if (!result.visuals.length && !result.unavailable.length) return null;
  return <div className="not-prose my-2 space-y-2" aria-label="资料原图">
    {result.visuals.map(visual => <OriginalImage key={signature + visual.page.image_id} visual={visual} />)}
    {result.unavailable.length > 0 && <div className="rounded border border-warning-border bg-warning-bg p-2 text-xs text-warning-fg">
      {Array.from(new Set(result.unavailable)).join("、")} · 原图暂不可用
      <button type="button" className="ml-2 underline" onClick={() => {setResult(null); setRetry(n => n + 1);}}>重试</button>
    </div>}
  </div>;
}

function OriginalImage({visual}: {visual: Visual}) {
  const {page, url, path, labels, texts} = visual;
  const [full, setFull] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [zoomed, setZoomed] = useState(false);
  useEffect(() => {
    if (!expanded) return;
    const controller = new AbortController();
    let objectUrl: string | undefined;
    void imageUrl(`${path}/${enc(page.image_id)}?full_page=true`, controller.signal, page.full_page_sha256).then(value => {
      if (controller.signal.aborted) URL.revokeObjectURL(value);
      else { objectUrl = value; setFull(value); }
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => {controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl);};
  }, [expanded, path, page.image_id, page.full_page_sha256]);
  return <figure className="m-0 rounded-lg border border-faint bg-surface-subtle p-2">
    <figcaption className="mb-2 flex flex-wrap gap-x-2 text-xs text-muted-foreground">
      <span className="font-medium text-foreground">{page.kind === "full_page" ? "这一处未能精确定位，已显示整页缩略" : "引用处原图"}</span>
      {labels.map(label => <span key={label}>{label}</span>)}
    </figcaption>
    {texts.length > 0 && <div className="mb-2 max-h-32 overflow-auto whitespace-pre-wrap text-xs text-muted-foreground">
      <span className="font-medium text-foreground">识别文字</span>
      {texts.map(text => <p className="my-1" key={text}>{text}</p>)}
    </div>}
    <div className="max-h-[340px] overflow-auto rounded bg-white" style={{minHeight: Math.min(340, Math.max(64, page.height / Math.max(1, page.width) * 440))}}>
      {url ? <img src={url} alt={`第 ${page.page_no} 页原文截图`} className={zoomed ? "max-w-none" : page.kind === "full_page" ? "mx-auto max-h-[260px] max-w-full object-contain" : "mx-auto max-w-full object-contain"} /> : <span className="block p-2 text-xs text-muted-foreground">{visual.failed ? "原图暂不可用" : "正在加载原图…"}</span>}
    </div>
    {url && <button type="button" className="mr-3 mt-2 text-xs text-primary underline" onClick={() => setZoomed(v => !v)}>
      {zoomed ? "适应窗口" : "看不清，放大"}
    </button>}
    {page.full_page_allowed && <button type="button" className="mt-2 text-xs text-primary underline" onClick={() => {setFull(null); setFailed(false); setExpanded(v => !v);}}>
      {expanded ? "收起整页" : "查看整页"}
    </button>}
    {expanded && (full ? <img src={full} alt={`第 ${page.page_no} 页完整原图`} className="mt-2 max-h-[600px] w-full object-contain" /> : <p className="text-xs text-muted-foreground">{failed ? "整页原图暂不可用" : "正在加载整页…"}</p>)}
  </figure>;
}
