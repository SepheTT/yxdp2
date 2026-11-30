import React from 'react';
import {citationLocationLabel,citationTargets} from '@/lib/patient-record-location';
export type OriginalSource = {
  source_date?:string|null; source_ref: string; excerpt: string; page_no?: number|null; locator?:import("@/lib/api").SnapshotLocator|null;
  row_no?: number|null; representation?: string;
  locators?:(import("@/lib/api").SnapshotLocator & {start?:number;end?:number;unit_start?:number;unit_end?:number;chunk_start?:number;chunk_end?:number})[];
  original_locations?:{locator:import("@/lib/api").SnapshotLocator;start:number;end:number}[]; unit_id?: string; original_page_url?: string;
  document_name?: string; source_kind?: string; record_evidence_status?: string; version_id?: string;
  physical_spans?: { unit_id: string; chunk_start: number; chunk_end: number }[];
  start?: number; end?: number;
};
export function originalSourceLinks(
  source: OriginalSource, encounterRef: {encounter_id: string; version_id: string}, verifiedPdfUnit?: string,
): {url: string; label: string}[] {
  const url = `/patient-records/${encodeURIComponent(encounterRef.encounter_id)}`;
  const page = source.page_no;
  if (source.source_kind === 'pdf' || (page != null && source.source_kind !== 'mda_medcase')) {
    if (typeof page !== 'number' || !Number.isSafeInteger(page) || page < 1 || !encounterRef.version_id
        || (source.version_id && source.version_id !== encounterRef.version_id)
        || source.source_kind === 'basis' || source.source_kind === 'unlocated') return [];
    const query = new URLSearchParams({version:encounterRef.version_id, page:String(page)});
    if (verifiedPdfUnit && verifiedPdfUnit === source.unit_id) query.set('unit', verifiedPdfUnit);
    return [{
      url: `${url}?${query}`,
      label: `查看原页 · 第 ${page} 页`,
    }];
  }
  const targets = citationTargets(source);
  const details = targets.length ? targets : source.page_no == null
    ? (source.original_locations?.map(span => span.locator) || source.locators || [source.locator])
        .flatMap(loc => loc?.version_id && loc.detail_id && loc.unit_id
          ? [{version:loc.version_id, detail:loc.detail_id, unit:loc.unit_id}] : [])
    : [];
  if (details.length) {
    return details.map((t, n) => ({
      url: `${url}?${new URLSearchParams({version:t.version, detail:t.detail, unit:t.unit})}`,
      label: `查看原文 · ${citationLocationLabel(source)}${details.length > 1 ? ` · 来源 ${n + 1}` : ''}`,
    }));
  }
  return source.original_page_url ? [{url:source.original_page_url, label:`查看原页 · ${citationLocationLabel(source)}`}] : [];
}
export function ReportSources({ sources, encounterRef, expanded }: { sources: OriginalSource[];
  encounterRef: { encounter_id: string; version_id: string }; expanded?: boolean }) {
  if (!sources.length) return null;
  return <details className="space-y-2" open={expanded}><summary className="cursor-pointer font-medium">原文出处（{sources.length}）</summary>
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
