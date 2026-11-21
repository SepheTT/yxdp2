"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { getPatientRecordDirectory, getPatientRecordDocument, getPatientRecordSnapshotDetail, getPatientRecordUnitContent,
  downloadPatientRecordOriginal, type PatientRecordDirectory, type PatientRecordSnapshotDocument,
  type PatientRecordSnapshotDetail, type PatientRecordSearchHit } from "@/lib/api";
import { codePointParts, locationLabel } from "@/lib/patient-record-location";
import { patientRecordError, EMPTY_HIS_MESSAGE } from "@/lib/patient-records";
import { RecordDirectory } from "./RecordDirectory";
import { RecordSearch } from "./RecordSearch";
import { RecordFacts } from "./RecordFacts";

export function SnapshotText({ text, start = 0, end = 0 }: { text: string; start?: number; end?: number }) {
  const [before, match, after] = codePointParts(text, start, end);
  return <pre className="whitespace-pre-wrap break-words font-sans leading-7" aria-label="冻结原文">
    {before}{match ? <mark>{match}</mark> : null}{after}</pre>;
}

export function RecordSnapshotReader({ versionId, detailId, unitId, highlightStart, highlightEnd, refreshKey,
  showEmptySourceMessage = true, onLocation }: { versionId: string; detailId?: string | null; unitId?: string | null;
  highlightStart?: number; highlightEnd?: number; refreshKey?: number | string; showEmptySourceMessage?: boolean;
  onLocation?: (detailId: string, unitId?: string, start?: number, end?: number) => void;
}) {
  const currentVersion = useRef(versionId); currentVersion.current = versionId;
  const [directory, setDirectory] = useState<PatientRecordDirectory | null>(null);
  const [document, setDocument] = useState<PatientRecordSnapshotDocument | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<PatientRecordSnapshotDetail | null>(null);
  const [range, setRange] = useState<[number, number]>([0, 0]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [raw, setRaw] = useState(false);
  const [facts, setFacts] = useState(false);
  useEffect(() => {
    let active = true; setLoading(true); setError(""); setDirectory(null); setDocument(null); setDetail(null); setSelected(null);
    void getPatientRecordDirectory(versionId).then(async value => {
      if (!active) return;
      setDirectory(value);
      const nodes = value.items.filter((n): n is PatientRecordSnapshotDocument => n.source_kind === "mda_medcase");
      let target = detailId;
      if (!target && unitId) {
        const unit = await getPatientRecordUnitContent(versionId, unitId);
        target = unit.units[0]?.source.locator.detail_id;
      }
      if (!active) return;
      const node = (target ? nodes.find(n => n.detail_ids.includes(target!)) : nodes[0]) ?? null;
      // A stale URL must not silently jump to the first/latest detail.
      if (target && !node) throw new Error("指定明细不属于这个版本");
      setDocument(node); setSelected(target ?? node?.detail_ids[0] ?? null);
      setRange([highlightStart ?? 0, highlightEnd ?? 0]);
    }).catch(reason => { if (active) setError(patientRecordError(reason)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [versionId, refreshKey, detailId, unitId, highlightStart, highlightEnd]);
  useEffect(() => {
    let active = true; setDetail(null);
    if (selected) void getPatientRecordSnapshotDetail(versionId, selected)
      .then(value => { if (active) { setDetail(value); setError(""); } })
      .catch(reason => { if (active) setError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [versionId, selected]);
  function choose(id: string, start = 0, end = 0, uid?: string) {
    const node = directory?.items.find((n): n is PatientRecordSnapshotDocument => n.source_kind === "mda_medcase" && n.detail_ids.includes(id));
    if (!node) return;
    setDocument(node); setSelected(id); setRange([start, end]); setRaw(false); setFacts(false);
    onLocation?.(id, uid, start, end);
  }
  async function chooseDocument(node: PatientRecordSnapshotDocument) {
    try {
      // Verify the exact immutable document, even an all-empty category.
      await getPatientRecordDocument(versionId, node.document_id);
      if (currentVersion.current !== versionId) return;
      choose(node.detail_ids[0]);
    } catch (reason) { setError(patientRecordError(reason)); }
  }
  function locate(hit: PatientRecordSearchHit) {
    if (hit.source_kind !== "mda_medcase" || hit.locator.version_id !== versionId) return;
    choose(hit.locator.detail_id, hit.detail_match_start ?? hit.locator.detail_start + hit.match_start,
      hit.detail_match_end ?? hit.locator.detail_start + hit.match_end, hit.unit_id);
  }
  return <section aria-label="院内病案阅读区" className="space-y-3">

    <Button variant={facts ? "default" : "outline"} onClick={() => setFacts(v => !v)}>分类信息与用药来源</Button>
    {facts ? <RecordFacts versionId={versionId} onPage={() => {}} onLocate={source => {
      const loc = source.locator;
      if (loc?.version_id === versionId) choose(loc.detail_id, loc.detail_start, loc.detail_end, source.unit_id);
      else if (source.raw_only && source.detail_id && source.version_id === versionId) { choose(source.detail_id); setRaw(true); }
    }} /> : null}
    <Button variant="outline" onClick={() => void downloadPatientRecordOriginal(versionId).catch(reason => setError(patientRecordError(reason)))}>下载 JSON 原件</Button>
    <RecordSearch versionId={versionId} sourceKind="mda_medcase" onLocate={locate} />
    {error ? <p role="alert">{error}</p> : null}
    <div className="grid gap-3 lg:grid-cols-[240px_minmax(0,1fr)]">
      <RecordDirectory directory={directory} loading={loading} error={error}
        onLocate={node => { if (node.source_kind === "mda_medcase") void chooseDocument(node); }} />
      <div className="min-w-0 space-y-3">
        {showEmptySourceMessage && !loading && directory?.document_structure.status === "complete" && !directory.items.length ? <p>{EMPTY_HIS_MESSAGE}</p> : null}
        {document ? <>
          <h2>{document.document_type} · {locationLabel(document)}</h2>
          <nav aria-label="明细列表" className="max-h-64 space-y-1 overflow-y-auto">{document.detail_ids.map((id, index) =>
            <Button key={id} variant={selected === id ? "default" : "outline"} className="h-auto w-full justify-start whitespace-normal text-left" onClick={() => choose(id)}>明细 {index + 1} · {document.detail_labels?.[id]?.title ?? "原文"}{document.detail_labels?.[id]?.date ? ` · ${document.detail_labels[id].date}` : ""}</Button>)}</nav>
        </> : null}
        {selected && !detail && !error ? <p role="status">正在读取明细…</p> : null}
        {detail?.version_id === versionId && detail.detail_id === selected ? <>
          <div role="group" aria-label="原件查看方式">
            <Button variant={!raw ? "default" : "outline"} onClick={() => setRaw(false)}>原文</Button>
            <Button variant={raw ? "default" : "outline"} onClick={() => setRaw(true)}>原始 JSON</Button>
          </div>
          {raw ? <pre aria-label="原始 JSON" className="overflow-auto whitespace-pre-wrap">{JSON.stringify(detail.raw, null, 2)}</pre>
            : detail.status === "empty" ? <p>这条明细原文为空，原始 JSON 仍可查看。</p>
            : <SnapshotText text={detail.data_content} start={range[0]} end={range[1]} />}
        </> : null}
      </div>
    </div>
  </section>;
}
