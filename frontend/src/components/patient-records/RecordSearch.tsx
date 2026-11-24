"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogPortal } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { searchPatientRecord, type PatientRecordSearchHit, type PatientRecordSearchResult } from "@/lib/api";
import { locationLabel } from "@/lib/patient-record-location";
import { EMPTY_HIS_MESSAGE, patientRecordError } from "@/lib/patient-records";

export function RecordSearch({ versionId, onLocate, sourceKind = "pdf" }: {
  versionId: string; sourceKind?: "pdf" | "mda_medcase"; onLocate: (hit: PatientRecordSearchHit) => void;
}) {
  const searchId = useId();
  const [query, setQuery] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [includeOther, setIncludeOther] = useState(false);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [compact, setCompact] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<PatientRecordSearchResult | null>(null);
  const serial = useRef(0);
  const opener = useRef<HTMLElement | null>(null);
  const panel = useRef<HTMLElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const update = () => setCompact(window.innerWidth < 640);
    update(); window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, []);

  useEffect(() => { serial.current++; setResult(null); setSubmitted(""); setOpen(false); }, [versionId]);

  function show() {
    opener.current = document.activeElement as HTMLElement;
    setOpen(true);
    window.setTimeout(() => closeButton.current?.focus(), 0);
  }
  function close() {
    setOpen(false);
    window.setTimeout(() => opener.current?.focus(), 0);
  }
  async function load(value: string, page: number, other = includeOther) {
    const ticket = ++serial.current;
    setLoading(true); setError("");
    if (page === 1) setResult(null);
    try {
      const response = await searchPatientRecord(versionId, value, page, other);
      if (ticket === serial.current) {
        setResult(response);
        if (panel.current) panel.current.scrollTop = 0;
      }
    } catch (reason) {
      if (ticket === serial.current) setError(`搜索失败：${patientRecordError(reason)}`);
    } finally {
      if (ticket === serial.current) setLoading(false);
    }
  }
  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    setSubmitted(query);
    show();
    void load(query, 1);
  }
  function panelKey(event: React.KeyboardEvent) {
    if (event.key === "Escape") { event.preventDefault(); close(); return; }
    if (event.key !== "Tab" || !compact) return;
    const controls = Array.from(panel.current?.querySelectorAll<HTMLElement>("button:not(:disabled), input:not(:disabled)") ?? []);
    if (!controls.length) return;
    if (event.shiftKey && document.activeElement === controls[0]) {
      event.preventDefault(); controls[controls.length - 1].focus();
    } else if (!event.shiftKey && document.activeElement === controls[controls.length - 1]) {
      event.preventDefault(); controls[0].focus();
    }
  }
  const groups: Array<{ key: string; label: string; hits: PatientRecordSearchHit[] }> = [];
  for (const hit of result?.items ?? []) {
    const key = hit.document?.document_id ?? `page-${hit.page_no}`;
    let group = groups[groups.length - 1];
    if (!group || group.key !== key) {
      const document = hit.document;
      group = { key, label: document
        ? `${document.document_type} · ${hit.source_kind === "mda_medcase" ? locationLabel(hit) : `第 ${document.start_page}${document.end_page === document.start_page ? "" : `–${document.end_page}`} 页`}`
        : `尚未归入文书 · ${locationLabel(hit)}`, hits: [] };
      groups.push(group);
    }
    group.hits.push(hit);
  }
  const completeness = result?.completeness;
  const missing = (completeness?.failed_pages ?? 0) + (completeness?.processing_pages ?? 0);
  return (
    <div className="space-y-2">
      <form onSubmit={submit} role="search" className="flex flex-wrap items-center gap-2">
        <label htmlFor={searchId} className="text-sm font-medium">在本版原文中搜索</label>
        <Input id={searchId} value={query} maxLength={100} onChange={(event) => setQuery(event.target.value)}
          className="min-w-[12rem] max-w-md flex-1" placeholder="输入原文中的字" />
        <Button size="sm" type="submit" disabled={!query.trim()}>查找</Button>
        {submitted && !open ? <Button size="sm" variant="outline" type="button" onClick={show}>查看搜索结果</Button> : null}
      </form>
      {/* Portal to body so the app header/sidebar stacking context cannot cover the panel;
          force-mounted so closing keeps the query and scroll position. */}
      <Dialog open={open} modal={false}><DialogPortal forceMount><aside ref={panel} aria-label="搜索结果" aria-hidden={!open}
        role={compact ? "dialog" : undefined} aria-modal={compact || undefined} onKeyDown={panelKey}
        className={`${open ? "" : "hidden"} fixed inset-0 z-50 overflow-y-auto border-l border-border bg-background p-4 shadow-xl
          sm:inset-y-0 sm:left-auto sm:right-0 sm:w-[min(480px,90vw)] sm:resize-x`}>
        <div className="mb-3 flex items-center justify-between gap-2">
          <h2 className="font-semibold">本版搜索结果</h2>
          <Button ref={closeButton} size="sm" variant="outline" onClick={close}>关闭搜索结果</Button>
        </div>
        <form onSubmit={submit} className="mb-3 flex gap-2">
          <Input aria-label="更换搜索词" value={query} maxLength={100} onChange={(event) => setQuery(event.target.value)}
            placeholder="输入原文中的字" />
          <Button size="sm" type="submit" disabled={!query.trim()}>查找</Button>
        </form>
        {sourceKind === "pdf" ? <label className="mb-3 flex items-center gap-2 text-sm">
          <input type="checkbox" checked={includeOther} onChange={(event) => {
            setIncludeOther(event.target.checked);
            if (submitted) void load(submitted, 1, event.target.checked);
          }} />
          包含页面上的其他文字（如水印）
        </label> : null}
        {loading ? <p role="status">正在查找…</p> : null}
        {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
        {!loading && !error && result ? (
          <>
            <p className="mb-2 text-sm">找到 {result.total} 处</p>
            {missing > 0 ? <p className="mb-2 text-sm text-amber-700 dark:text-amber-300">
              另有 {missing} 页尚未识别，结果可能不完整。未识别页面中的内容可能无法搜到。
            </p> : null}
            {sourceKind === "pdf" && !completeness?.directory_complete ? <p className="mb-2 text-sm">正在整理文书目录，部分结果暂按页面显示。</p> : null}
            {sourceKind === "mda_medcase" && completeness?.status === "not_ready" ? <p>转录或目录尚未完成，暂不能搜索。</p> : null}
            {sourceKind === "mda_medcase" && completeness?.status === "partial" ? <p>目录或部分明细尚未就绪，结果不完整。</p> : null}
            {sourceKind === "mda_medcase" && completeness?.empty_details ? <p>{completeness.empty_details} 条明细原文为空。</p> : null}
            {result.total === 0 ? <p>{completeness?.empty_source ? EMPTY_HIS_MESSAGE : completeness?.status === "not_ready" || completeness?.status === "partial" ? "尚不能确认是否有匹配文字" : "没有找到匹配文字"}</p> : null}
            <ol className="space-y-4">
              {groups.map((group) => <li key={group.key}>
                <h3 className="mb-1 text-sm font-medium">{group.label}</h3>
                <ol className="space-y-1">{group.hits.map((hit) => <li key={`${hit.unit_id}:${hit.match_start}`}>
                  <button type="button" onClick={() => onLocate(hit)}
                    className="w-full rounded border border-border p-2 text-left text-sm hover:bg-muted
                      focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
                    <span className="block text-xs text-muted-foreground">{locationLabel(hit)}
                      {hit.quality_grade && hit.quality_grade !== "较可靠" ? ` · ${hit.quality_grade}` : ""}
                      {hit.source_kind !== "mda_medcase" && !hit.can_highlight ? " · 只能定位到页" : ""}
                    </span>
                    {hit.scan_origin ? <span className="block text-amber-700 dark:text-amber-300">扫描识别，关键内容请看原件</span> : null}
                    {hit.page_handwriting_signal ? <span className="block text-amber-700 dark:text-amber-300">本页疑似手写，关键内容请看原件</span> : null}
                    <span className="break-words">{hit.snippet.before}<mark className="bg-amber-200 text-foreground dark:bg-amber-700">
                      {hit.snippet.match}</mark>{hit.snippet.after}</span>
                  </button>
                </li>)}</ol>
              </li>)}
            </ol>
            {result.total > result.page_size ? <div className="mt-4 flex gap-2">
              <Button size="sm" variant="outline" disabled={result.page <= 1}
                onClick={() => void load(submitted, result.page - 1)}>上一页</Button>
              <span className="self-center text-sm">第 {result.page} / {Math.ceil(result.total / result.page_size)} 页</span>
              <Button size="sm" variant="outline" disabled={result.page * result.page_size >= result.total}
                onClick={() => void load(submitted, result.page + 1)}>下一页</Button>
            </div> : null}
          </>
        ) : null}
      </aside></DialogPortal></Dialog>
    </div>
  );
}
