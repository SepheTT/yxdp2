"use client";

import { Fragment, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { getPatientRecordDirectory, getPatientRecordSnapshotDetail, getPatientRecordUnitContent,
  downloadPatientRecordOriginal, type PatientRecordDirectory, type PatientRecordSnapshotDocument,
  type PatientRecordSnapshotDetail, type PatientRecordSearchHit } from "@/lib/api";
import { codePointParts, locationLabel } from "@/lib/patient-record-location";
import { patientRecordError, EMPTY_HIS_MESSAGE } from "@/lib/patient-records";
import { RecordDirectory } from "./RecordDirectory";
import { RecordSearch } from "./RecordSearch";
import { RecordFacts } from "./RecordFacts";

export function SnapshotText({ text, start = 0, end = 0 }: { text: string; start?: number; end?: number }) {
  const [prefixText, markedText, restText] = codePointParts(text, start, end);
  if (markedText.includes("\n")) return <div className="break-words whitespace-pre-wrap leading-7" aria-label="冻结原文">
    {prefixText}<mark>{markedText}</mark>{restText}
  </div>;
  let offset = 0;
  const lines = text.split("\n");
  return <div className="break-words whitespace-pre-wrap leading-7" aria-label="冻结原文">
    {lines.map((line, index) => {
      const length = Array.from(line).length;
      const heading = /^#{1,6}\s+/.exec(line);
      const field = /^[-*]\s+(?=.*[:：])/.exec(line);
      const prefix = (heading || field)?.[0].length ?? 0;
      const left = Math.max(0, start - offset), right = Math.min(length, end - offset);
      const hidden = right > left && left < prefix ? 0 : prefix;
      const visible = line.slice(hidden);
      const [before, match, after] = right > left
        ? codePointParts(visible, Math.max(0, left - hidden), right - hidden) : [visible, "", ""];
      offset += length + 1;
      const content = <>{before}{match ? <mark>{match}</mark> : null}{after}</>;
      if (heading) return <div key={index} className="font-semibold" role="heading" aria-level={3}>{content}</div>;
      if (field) return <div key={index} className="border-b border-border pl-2">{content}</div>;
      return <Fragment key={index}>{content}{index + 1 < lines.length ? "\n" : ""}</Fragment>;
    })}
  </div>;
}

export function RecordSnapshotReader({ versionId, detailId, unitId, highlightStart, highlightEnd, refreshKey,
  showEmptySourceMessage = true, canReadRaw = false, onLocation }: { versionId: string; detailId?: string | null; unitId?: string | null;
  highlightStart?: number; highlightEnd?: number; refreshKey?: number | string; showEmptySourceMessage?: boolean; canReadRaw?: boolean;
  onLocation?: (detailId: string, unitId?: string, start?: number, end?: number) => void;
}) {
  const [directory, setDirectory] = useState<PatientRecordDirectory | null>(null);
  const [document, setDocument] = useState<PatientRecordSnapshotDocument | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<PatientRecordSnapshotDetail | null>(null);
  const [range, setRange] = useState<[number, number]>([0, 0]);
  const [error, setError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [detailLimit, setDetailLimit] = useState(40);
  const [loading, setLoading] = useState(true);
  const [raw, setRaw] = useState(false);
  const [facts, setFacts] = useState(false);
  useEffect(() => {
    let active = true;
    setLoading(true); setError(""); setDirectory(null); setDocument(null);
    setDetail(null); setSelected(null); setRaw(false);
    void getPatientRecordDirectory(versionId).then(value => {
      if (active && value.version_id === versionId) setDirectory(value);
    }).catch(reason => { if (active) setError(patientRecordError(reason)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [versionId, refreshKey, attempt]);
  useEffect(() => {
    if (directory?.version_id !== versionId) return;
    let active = true;
    setDetailError("");
    async function selectLocation() {
      const nodes = directory!.items.filter((n): n is PatientRecordSnapshotDocument => n.source_kind === "mda_medcase");
      const unit = !detailId && unitId ? await getPatientRecordUnitContent(versionId, unitId) : null;
      if (!active) return;
      const target = detailId || unit?.units[0]?.source.locator.detail_id;
      const node = (target ? nodes.find(n => n.detail_ids.includes(target)) : nodes[0]) ?? null;
      if (target && !node) {
        setDocument(null); setSelected(null);
        throw new Error("指定明细不属于这个版本");
      }
      setDocument(node); setSelected(target ?? node?.detail_ids[0] ?? null);
      setRange([highlightStart ?? 0, highlightEnd ?? 0]);
    }
    void selectLocation().catch(reason => { if (active) setDetailError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [directory, versionId, detailId, unitId, highlightStart, highlightEnd]);
  useEffect(() => {
    if (directory?.version_id !== versionId || !selected) return;
    let active = true;
    setDetail(null); setDetailError("");
    void getPatientRecordSnapshotDetail(versionId, selected)
      .then(value => { if (active) setDetail(value); })
      .catch(reason => { if (active) setDetailError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [directory, versionId, selected]);
  useEffect(() => { setDetailLimit(40); }, [document?.document_id]);
  function choose(id: string, start = 0, end = 0, uid?: string) {
    const node = directory?.items.find((n): n is PatientRecordSnapshotDocument => n.source_kind === "mda_medcase" && n.detail_ids.includes(id));
    if (!node) return;
    setDocument(node); setSelected(id); setRange([start, end]); setRaw(false); setFacts(false);
    onLocation?.(id, uid, start, end);
  }
  function locate(hit: PatientRecordSearchHit) {
    if (hit.source_kind !== "mda_medcase" || hit.locator.version_id !== versionId) return;
    choose(hit.locator.detail_id, hit.detail_match_start ?? hit.locator.detail_start + hit.match_start,
      hit.detail_match_end ?? hit.locator.detail_start + hit.match_end, hit.unit_id);
  }
  return <section aria-label="院内病案阅读区" className="space-y-3">

    <Button variant={facts ? "default" : "outline"} onClick={() => setFacts(v => !v)}>分类信息与用药来源</Button>
    {facts ? <RecordFacts versionId={versionId} canReadRaw={canReadRaw} onPage={() => {}} onLocate={source => {
      const loc = source.locator;
      if (loc?.version_id === versionId) choose(loc.detail_id, loc.detail_start, loc.detail_end, source.unit_id ?? undefined);
      else if (canReadRaw && source.raw_only && source.detail_id && source.version_id === versionId) { choose(source.detail_id); setRaw(true); }
    }} /> : null}
    {canReadRaw ? <Button variant="outline" onClick={() => void downloadPatientRecordOriginal(versionId).catch(reason => setDetailError(patientRecordError(reason)))}>下载 JSON 原件</Button> : null}
    <RecordSearch versionId={versionId} sourceKind="mda_medcase" onLocate={locate} />
    {error || detailError ? <p role="alert">{error || detailError} <Button size="sm" variant="link" onClick={() => setAttempt(value => value + 1)}>重新读取</Button></p> : null}
    <div className="grid gap-3 lg:grid-cols-[240px_minmax(0,1fr)]">
      <RecordDirectory directory={directory} loading={loading} error={error}
        onLocate={node => { if (node.source_kind === "mda_medcase" && node.detail_ids[0]) choose(node.detail_ids[0]); }} />
      <div className="min-w-0 space-y-3">
        {showEmptySourceMessage && !loading && directory?.document_structure.status === "complete" && !directory.items.length ? <p>{EMPTY_HIS_MESSAGE}</p> : null}
        {document ? <>
          <h2>{document.document_type} · {locationLabel(document)}</h2>
          <nav aria-label="明细列表" className="max-h-64 space-y-1 overflow-y-auto">{document.detail_ids.slice(0, Math.max(detailLimit, document.detail_ids.indexOf(selected || "") + 1)).map((id, index) =>
            <Button key={id} variant={selected === id ? "default" : "outline"} className="h-auto w-full justify-start whitespace-normal text-left" onClick={() => choose(id)}>明细 {index + 1} · {document.detail_labels?.[id]?.title ?? "原文"}{document.detail_labels?.[id]?.date ? ` · ${document.detail_labels[id].date}` : ""}</Button>)}</nav>
          {detailLimit < document.detail_ids.length ? <Button variant="link" onClick={() => setDetailLimit(limit => limit + 40)}>显示更多明细</Button> : null}
        </> : null}
        {selected && !detail && !error && !detailError ? <p role="status">正在读取明细…</p> : null}
        {detail?.version_id === versionId && detail.detail_id === selected ? <>
          {canReadRaw ? <div role="group" aria-label="原件查看方式">
            <Button variant={!raw ? "default" : "outline"} onClick={() => setRaw(false)}>原文</Button>
            <Button variant={raw ? "default" : "outline"} onClick={() => setRaw(true)}>原始 JSON</Button>
          </div> : null}
          {canReadRaw && raw ? <pre aria-label="原始 JSON" className="overflow-auto whitespace-pre-wrap">{JSON.stringify(detail.raw, null, 2)}</pre>
            : detail.status === "empty" ? <p>这条明细原文为空{canReadRaw ? "，原始 JSON 仍可查看。" : "。"}</p>
            : <SnapshotText text={detail.data_content} start={range[0]} end={range[1]} />}
        </> : null}
      </div>
    </div>
  </section>;
}
