"use client";

import { Fragment, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { useCanViewTechnicalDetails } from "@/lib/technical-details-access";
import { HIS_FIELD_LABELS } from "@/lib/record-field-labels";
import { getPatientRecordDirectory, getPatientRecordSnapshotDetail, getPatientRecordUnitContent,
  downloadPatientRecordOriginal, type PatientRecordDirectory, type PatientRecordSnapshotDocument,
  type PatientRecordSnapshotDetail, type PatientRecordSearchHit, type PatientRecordFactSource, type PatientRecordProgress } from "@/lib/api";
import { codePointParts, locationLabel } from "@/lib/patient-record-location";
import { patientRecordError, EMPTY_HIS_MESSAGE } from "@/lib/patient-records";
import { RecordDirectory } from "./RecordDirectory";
import { RecordSearch } from "./RecordSearch";
import { RecordFacts } from "./RecordFacts";

function parseStructuredText(text: string): object | null {
  if (!/^\s*[\[{]/.test(text)) return null;
  try {
    const value: unknown = JSON.parse(text);
    return value !== null && typeof value === "object" ? value : null;
  } catch {
    return null;
  }
}

function JsonSnapshotText({ text, fields, start, end }: {
  text: string; fields: Record<string, unknown>; start: number; end: number;
}) {
  const tokens = [...text.matchAll(/"(?:[^"\\]|\\.)*"|[{}\[\]:,]|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null/g)];
  const positions = new Map<string, RegExpMatchArray[]>();
  let depth = 0;
  for (const [index, token] of tokens.entries()) {
    if (token[0] === "{" || token[0] === "[") depth++;
    else if (token[0] === "}" || token[0] === "]") depth--;
    else if (token[0] === ":" && depth === 1) {
      const key = JSON.parse(tokens[index - 1][0]) as string;
      const matches = positions.get(key) ?? [];
      matches.push(tokens[index + 1]);
      positions.set(key, matches);
    }
  }
  const rows = Object.entries(fields).flatMap(([key, field]) => {
    if (!Object.prototype.hasOwnProperty.call(HIS_FIELD_LABELS, key) ||
        (typeof field !== "string" && typeof field !== "number") ||
        (typeof field === "string" && parseStructuredText(field))) return [];
    const matches = positions.get(key);
    if (matches?.length !== 1) return [];
    const token = matches[0];
    const isString = typeof field === "string";
    const original = isString ? token[0].slice(1, -1) : token[0];
    const offset = Array.from(text.slice(0, token.index! + (isString ? 1 : 0))).length;
    const left = Math.max(0, start - offset);
    const right = Math.min(Array.from(original).length, end - offset);
    const parts = left < right && original === String(field)
      ? codePointParts(original, left, right) : [String(field), "", ""];
    return [{ key, parts, fieldMark: left < right && original !== String(field) }];
  });
  return rows.length ? <dl className="space-y-1 break-words" aria-label="冻结原文">
    {rows.map(({ key, parts: [before, match, after], fieldMark }) => <div key={key} className="flex gap-2">
      <dt className="font-medium">{HIS_FIELD_LABELS[key]}</dt>
      <dd className="whitespace-pre-wrap">{fieldMark ? <mark title="定位到字段">{before}</mark> : <>{before}{match ? <mark>{match}</mark> : null}{after}</>}</dd>
    </div>)}
  </dl> : <p>这段原文暂无法直接阅读。</p>;
}

export function SnapshotText({ text, start = 0, end = 0 }: { text: string; start?: number; end?: number }) {
  const parsed = parseStructuredText(text);
  if (parsed) {
    if (Array.isArray(parsed) || !Object.keys(parsed).length) return <p>这段原文暂无法直接阅读。</p>;
    return <JsonSnapshotText text={text} fields={parsed as Record<string, unknown>} start={start} end={end} />;
  }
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
  showEmptySourceMessage = true, canReadRaw = false, onLocation, hasPublished, progress, onOrganized }: { versionId: string; detailId?: string | null; unitId?: string | null;
  highlightStart?: number; highlightEnd?: number; refreshKey?: number | string; showEmptySourceMessage?: boolean; canReadRaw?: boolean;
  hasPublished?: boolean; progress?: PatientRecordProgress | null; onOrganized?: () => void;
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
  const [downloadError, setDownloadError] = useState(false);
  const [detailLimit, setDetailLimit] = useState(40);
  const [loading, setLoading] = useState(true);
  const [documentsOpen, setDocumentsOpen] = useState(Boolean(detailId || unitId));
  const [source, setSource] = useState<PatientRecordFactSource | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const allowRaw = useCanViewTechnicalDetails(canReadRaw);

  useEffect(() => { if (detailId || unitId) setDocumentsOpen(true); }, [detailId, unitId]);
  useEffect(() => { setSource(null); }, [versionId, progress?.facts?.status, progress?.updated_at]);

  useEffect(() => {
    if (!documentsOpen) return;
    let active = true;
    setLoading(true); setError(""); setDirectory(null); setDocument(null);
    setDetail(null); setSelected(null);
    void getPatientRecordDirectory(versionId).then(value => {
      if (active && value.version_id === versionId) setDirectory(value);
    }).catch(reason => { if (active) setError(patientRecordError(reason)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [versionId, refreshKey, attempt, documentsOpen]);
  useEffect(() => {
    if (!documentsOpen || directory?.version_id !== versionId) return;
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
  }, [directory, versionId, detailId, unitId, highlightStart, highlightEnd, documentsOpen]);
  useEffect(() => {
    if (!documentsOpen || directory?.version_id !== versionId || !selected) return;
    let active = true;
    setDetail(null); setDetailError("");
    void getPatientRecordSnapshotDetail(versionId, selected)
      .then(value => { if (active) setDetail(value); })
      .catch(reason => { if (active) setDetailError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [directory, versionId, selected, documentsOpen]);
  useEffect(() => { setDetailLimit(40); }, [document?.document_id]);
  function choose(id: string, start = 0, end = 0, uid?: string) {
    const node = directory?.items.find((n): n is PatientRecordSnapshotDocument => n.source_kind === "mda_medcase" && n.detail_ids.includes(id));
    if (!node) return;
    setDocument(node); setSelected(id); setRange([start, end]);
    onLocation?.(id, uid, start, end);
  }
  function locate(hit: PatientRecordSearchHit) {
    if (hit.source_kind !== "mda_medcase" || hit.locator.version_id !== versionId) return;
    choose(hit.locator.detail_id, hit.detail_match_start ?? hit.locator.detail_start + hit.match_start,
      hit.detail_match_end ?? hit.locator.detail_start + hit.match_end, hit.unit_id);
  }
  return <section aria-label="院内病案阅读区" className="space-y-3">
    <RecordFacts versionId={versionId} hasPublished={hasPublished} progress={progress} onOrganized={onOrganized}
      canReadRaw={allowRaw} onPage={() => {}} onLocate={item => {
        if (item.locator?.version_id !== versionId && !(allowRaw && item.raw_only && item.version_id === versionId)) return;
        opener.current = window.document.activeElement as HTMLElement;
        setSource(item);
      }} />
    <details open={documentsOpen} onToggle={event => setDocumentsOpen(event.currentTarget.open)}
      className="space-y-3 rounded-lg border border-border bg-card p-3">
      <summary className="cursor-pointer text-primary">文书原文</summary>
      {documentsOpen ? <>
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
            <Button key={id} variant={selected === id ? "default" : "outline"} className="h-auto w-full justify-start whitespace-normal text-left" onClick={() => choose(id)}>明细 {index + 1} · {readableDetailTitle(document.detail_labels?.[id]?.title)}{document.detail_labels?.[id]?.date ? ` · ${document.detail_labels[id].date}` : ""}</Button>)}</nav>
          {detailLimit < document.detail_ids.length ? <Button variant="link" onClick={() => setDetailLimit(limit => limit + 40)}>显示更多明细</Button> : null}
        </> : null}
        {selected && !detail && !error && !detailError ? <p role="status">正在读取明细…</p> : null}
        {detail?.version_id === versionId && detail.detail_id === selected
          ? <SnapshotDetailContent key={detail.detail_id} detail={detail} range={range} canReadRaw={allowRaw} /> : null}
      </div>
    </div>
      </> : null}
    </details>
    <AdminTechnicalDetails authorized={canReadRaw} title="原件技术详情">
      {() => <Button variant="outline" onClick={() => { setDownloadError(false); void downloadPatientRecordOriginal(versionId).catch(() => setDownloadError(true)); }}>下载 JSON 原件</Button>}
    </AdminTechnicalDetails>
    {downloadError ? <p role="alert">未能下载原件，请重试。</p> : null}
    <Dialog open={Boolean(source)} onOpenChange={open => { if (!open) setSource(null); }}>
      {source ? <DialogContent aria-describedby={undefined} className="max-h-[85vh] overflow-auto sm:max-w-2xl" onCloseAutoFocus={event => {
        event.preventDefault();
        opener.current?.focus();
      }}>
        <DialogTitle>{source.document_type || "来源原文"}</DialogTitle>
        {source.date_raw ? <p className="text-sm text-muted-foreground">{source.date_raw}</p> : null}
        <FactSnapshotDetail key={source.locator?.detail_id ?? source.detail_id} source={source} versionId={versionId} canReadRaw={allowRaw} />
      </DialogContent> : null}
    </Dialog>
  </section>;
}

function readableDetailTitle(title?: string) {
  return title && !/[{}｛｝]/.test(title) ? title : "原文";
}

function SnapshotDetailContent({ detail, range, canReadRaw }: {
  detail: PatientRecordSnapshotDetail; range: [number, number]; canReadRaw: boolean;
}) {
  return <>
    {detail.status === "empty" ? <p>这条明细原文为空。</p>
      : <SnapshotText text={detail.data_content} start={range[0]} end={range[1]} />}
    {canReadRaw && detail.raw ? <AdminTechnicalDetails title="明细技术详情">
      {() => <pre aria-label="原始 JSON" className="overflow-auto whitespace-pre-wrap">{JSON.stringify(detail.raw, null, 2)}</pre>}
    </AdminTechnicalDetails> : null}
  </>;
}

function FactSnapshotDetail({ source, versionId, canReadRaw }: {
  source: PatientRecordFactSource; versionId: string; canReadRaw: boolean;
}) {
  const locator = source.locator;
  const id = locator?.detail_id ?? source.detail_id;
  const parseRun = locator?.parse_run_id ?? source.parse_run_id;
  const [detail, setDetail] = useState<PatientRecordSnapshotDetail | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!id) return;
    let active = true;
    setDetail(null);
    setError("");
    void getPatientRecordSnapshotDetail(versionId, id, parseRun).then(value => {
      if (!active) return;
      if (value.version_id === versionId && value.detail_id === id && (!parseRun || value.parse_run_id === parseRun)) setDetail(value);
      else setError("出处与当前版本不一致，请重新核对。");
    }).catch(reason => { if (active) setError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [id, versionId, parseRun, attempt]);
  if (!id) return <p>出处暂不可用。</p>;
  if (error) return <p role="alert">{error} <Button variant="link" onClick={() => setAttempt(value => value + 1)}>重试</Button></p>;
  if (!detail) return <p role="status">正在读取原文…</p>;
  return <SnapshotDetailContent detail={detail} range={[locator?.detail_start ?? 0, locator?.detail_end ?? 0]} canReadRaw={canReadRaw} />;
}
