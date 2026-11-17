import React from 'react';
import {citationLocationLabel,citationTargets,citationHref,hasPdfRowLocation} from '@/lib/patient-record-location';
export type OriginalSource = {
  source_date?:string|null; source_ref: string; excerpt: string; page_no?: number|null; locator?:import("@/lib/api").SnapshotLocator|null;
  row_no?: number|null; representation?: string;
  locators?:(import("@/lib/api").SnapshotLocator & {start?:number;end?:number;unit_start?:number;unit_end?:number;chunk_start?:number;chunk_end?:number})[];
  original_locations?:{locator:import("@/lib/api").SnapshotLocator;start:number;end:number}[]; unit_id?: string; original_page_url?: string;
  document_name?: string; source_kind?: string; record_evidence_status?: string;
  physical_spans?: { unit_id: string; chunk_start: number; chunk_end: number }[];
  start?: number; end?: number;
};
export function originalSourceLinks(source: OriginalSource, encounterRef: {encounter_id: string; version_id: string}): {url: string; label: string}[] {
  const pdfRow = hasPdfRowLocation(source);
  const spans = (source.physical_spans || []).filter(s =>
    (source.end === undefined || s.chunk_start < source.end) && (source.start === undefined || s.chunk_end > source.start));
  const units = [...new Set(pdfRow ? [source.unit_id] : spans.length ? spans.map(s => s.unit_id) : [source.unit_id])];
  const targets = citationTargets(source);
  const links = targets.length ? targets.map(t => citationHref(encounterRef.encounter_id, t))
    : source.source_kind === 'basis' || source.source_kind === 'unlocated' ? [] : units.map(unit =>
      `/patient-records/${encodeURIComponent(encounterRef.encounter_id)}?${new URLSearchParams({
        version: encounterRef.version_id, page: String(source.page_no), ...(unit ? {unit} : {}),
        ...(pdfRow && Number.isSafeInteger(source.start) && Number.isSafeInteger(source.end) && source.start! >= 0 && source.end! > source.start!
          ? {start: String(source.start), end: String(source.end), representation: source.representation!} : {})})}`);
  if (!links.length && source.original_page_url) links.push(source.original_page_url);
  return links.map((url, n) => ({url, label: `${targets.length ? '查看原文' : '查看原页'} · ${citationLocationLabel(source)}${links.length > 1 ? ` · 来源 ${n + 1}` : ''}`}));
}
export function ReportSources({ sources, encounterRef }: { sources: OriginalSource[];
  encounterRef: { encounter_id: string; version_id: string } }) {
  if (!sources.length) return null;
  return <details className="space-y-2"><summary className="cursor-pointer font-medium">原文出处（{sources.length}）</summary>
    {sources.map((source, index) => {
      const links = originalSourceLinks(source, encounterRef);
      return <div key={index} className="space-y-1" title={source.source_ref}>
        <p>{source.document_name || '病历原文'} · {citationLocationLabel(source)}</p>
        {links.map(({url, label}) => <a key={url} className="mr-3 text-primary underline" href={url}>{label}</a>)}
        {source.record_evidence_status === 'blocked' || source.record_evidence_status === 'unverified' ? <p>此出处未通过核实</p> : null}
        <blockquote className="whitespace-pre-wrap break-words border-l-2 border-border pl-3">{source.excerpt}</blockquote>
      </div>;
    })}</details>;
}
