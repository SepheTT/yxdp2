"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import { getPatientRecordPageContent, patientRecordPageImage, getPatientRecordSnapshotDetail, getPatientRecordUnitExcerpt,
  getTableReviewItem, getSupplementSource, getSkillRunKnowledgeSourceMeta, getSkillRunKnowledgeSourceDownloadUrl,
  getLabelLibraryLabel,
  userHeaders, type ResultSource, type PatientRecordPageContent } from "@/lib/api";
import { unitBoxPercent } from "@/lib/patient-record-reading";
import { PdfPageViewer } from "@/components/review-detail/PdfPageViewer";

type Location = Record<string, unknown>;
const object = (value: unknown): Location => value && typeof value === "object" && !Array.isArray(value) ? value as Location : {};
const string = (value: unknown) => typeof value === "string" ? value : undefined;
const pageNumber = (value: unknown) => Number.isInteger(Number(value)) && Number(value) > 0 ? Number(value) : undefined;

function locations(source: ResultSource): Location[] {
  // original_locations carries absolute HIS detail offsets; locators can span units/pages.
  const base = { ...source.location, ...source.locator, ...source };
  if (source.original_locations?.length)
    return source.original_locations.map(span => ({ ...base, ...object(span.locator), ...span, absoluteRange: true }));
  const spans = source.locators?.length ? source.locators : source.physical_spans?.length ? source.physical_spans : [base];
  return spans.flatMap(span => {
    const loc: Location = { ...base, ...object(span.locator), ...span };
    if (loc.kind !== 'snapshot_detail') return [loc];
    // A snapshot unit starts inside data_content; receipt offsets are unit/fragment-relative.
    const start = source.start, end = source.end;
    if (typeof start !== 'number' || typeof end !== 'number' || typeof loc.detail_start !== 'number')
      return [{ ...loc, start: undefined, end: undefined }];
    const chunkStart = typeof loc.chunk_start === 'number' ? loc.chunk_start : 0;
    const chunkEnd = typeof loc.chunk_end === 'number' ? loc.chunk_end : end;
    const a = Math.max(start, chunkStart), b = Math.min(end, chunkEnd);
    const offset = loc.detail_start + (typeof loc.unit_start === 'number' ? loc.unit_start : 0);
    return a < b ? [{ ...loc, start: offset + a - chunkStart, end: offset + b - chunkStart, absoluteRange: true }] : [];
  });
}

export function sourceLabel(source: ResultSource | undefined, id: string, refs?: Record<string, ResultSource>): string {
  if (!source) return id;
  if (source.source_kind === 'record_fact' && refs && source.refs?.length) {
    const labels = source.refs.filter(ref => refs[ref]?.source_kind !== 'record_fact').map(ref => sourceLabel(refs[ref], ref));
    if (labels.length) return labels.join('；');
  }
  const loc = locations(source)[0] || {};
  const page = pageNumber(loc.page_no);
  if (source.source_kind === "record" || source.source_kind === "record_fact" || source.source_kind === "mda_medcase")
    return `${source.document_name || "病历原文"}${page ? ` · 第${page}页` : ""}`;
  if (source.source_kind === "table_object") return source.row ? `原表第${source.row}行${source.column_name && source.column_name !== '对象原文' ? ` · ${source.column_name}` : ''}` : "原表";
  return `${source.document_name || (source.source_kind === 'skill_rule' ? '本院规则' : '资料出处')}${page ? ` 第${page}页` : ''}`;
}

/** Python offsets count Unicode code points. Only highlight actual text, falling back to the literal excerpt. */
function Highlight({ text, quote, start, end }: {text: string; quote: string; start?: unknown; end?: unknown}) {
  const chars = Array.from(text);
  const valid = typeof start === 'number' && typeof end === 'number' && Number.isInteger(start) && Number.isInteger(end)
    && start >= 0 && end > start && end <= chars.length;
  const fragment = valid ? chars.slice(start, end).join('') : '';
  if (valid && (!quote || fragment === quote || fragment.includes(quote))) return <>{chars.slice(0, start).join('')}<mark className="bg-yellow-200 text-foreground">{fragment}</mark>{chars.slice(end).join('')}</>;
  const index = quote ? text.indexOf(quote) : -1;
  if (index >= 0 && text.indexOf(quote, index + 1) < 0) return <>{text.slice(0, index)}<mark className="bg-yellow-200 text-foreground">{quote}</mark>{text.slice(index + quote.length)}</>;
  return <>{text}</>;
}

function Excerpt({source}: {source: ResultSource}) {
  return <blockquote className="whitespace-pre-wrap break-words rounded-md border border-faint px-3 py-2 text-sm leading-7">
    <mark className="bg-yellow-200 text-foreground">{source.quote || source.excerpt || '（这条出处没有保存原文片段）'}</mark>
  </blockquote>;
}

function RecordPage({ version, page, parse, units }: {version: string; page: number; parse?: string; units: string[]}) {
  const [image, setImage] = useState('');
  const [content, setContent] = useState<PatientRecordPageContent | null>(null);
  const [imageError, setImageError] = useState('');
  const [contentError, setContentError] = useState('');
  useEffect(() => {
    let active = true, url = '';
    setImage(''); setContent(null); setImageError(''); setContentError('');
    // A failed coordinate read must still leave the whole original page available.
    void patientRecordPageImage(version, page).then(value => {
      url = value;
      if (active) setImage(value); else URL.revokeObjectURL(value);
    }).catch(() => { if (active) setImageError('原页读取失败，以下保留已保存的摘录。'); });
    void getPatientRecordPageContent(version, page, parse, 'all').then(value => { if (active) setContent(value); })
      .catch(() => { if (active) setContentError('定位信息读取失败，以下保留原页和摘录。'); });
    return () => { active = false; if (url) URL.revokeObjectURL(url); };
  }, [version, page, parse]);
  const [size, setSize] = useState<{w: number; h: number} | null>(null);
  const boxes = (content?.units || []).filter(unit => units.includes(unit.unit_id))
    .map(unit => ({id: unit.unit_id, box: unitBoxPercent(unit)})).filter((b): b is {id: string; box: [number, number, number, number]} => !!b.box);
  const region = zoomRegion(boxes.map(b => b.box));
  return <div className="space-y-2">
    <div className="flex items-baseline justify-between gap-2"><p className="text-sm">第 {page} 页</p>
      {image ? <a href={image} target="_blank" rel="noreferrer" className="text-sm text-primary underline">放大整页（新窗口）</a> : null}</div>
    {image && region && size ? <figure className="space-y-1" data-testid="source-zoom">
      {/* The cited part of the page at reading size; the whole page stays below for context. */}
      <div className="relative overflow-hidden rounded-md border border-faint bg-white"
        style={{aspectRatio: `${region.w * size.w} / ${region.h * size.h}`}}>
        <img src={image} alt={`病历原页 · 第${page}页 · 引用处放大`} className="absolute max-w-none"
          style={{width: `${10000 / region.w}%`, left: `${-region.x * 100 / region.w}%`, top: `${-region.y * 100 / region.h}%`}} />
        {boxes.map(({id, box}) => <span key={id} className="pointer-events-none absolute border-2 border-yellow-500 bg-yellow-300/45"
          style={{left: `${(box[0] - region.x) * 100 / region.w}%`, top: `${(box[1] - region.y) * 100 / region.h}%`,
            width: `${box[2] * 100 / region.w}%`, height: `${box[3] * 100 / region.h}%`}} />)}
      </div>
      <figcaption className="text-xs text-muted-foreground">引用处（放大）</figcaption>
    </figure> : null}
    {image ? <div className="relative"><img src={image} alt={`病历原页 · 第${page}页`} className="block h-auto w-full"
        onLoad={e => setSize({w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight})} />
        {boxes.map(({id, box}) => <span key={id} data-testid="source-unit-highlight" aria-label="引用原文单元"
            className="pointer-events-none absolute border-2 border-yellow-500 bg-yellow-300/45"
            style={{left: `${box[0]}%`, top: `${box[1]}%`, width: `${box[2]}%`, height: `${box[3]}%`}} />)}
      </div> : !imageError ? <p className="text-sm text-muted-foreground">正在加载原页…</p> : null}
    {imageError || contentError ? <p role="status" className="text-xs text-muted-foreground">{imageError || contentError}</p> : null}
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

function SnapshotRecord({loc, source}: {loc: Location; source: ResultSource}) {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState('');
  const version = string(loc.version_id), detail = string(loc.detail_id), parse = string(loc.parse_run_id);
  useEffect(() => {
    let active = true;
    setText(null); setError('');
    if (version && detail) void getPatientRecordSnapshotDetail(version, detail, parse).then(value => {if (active) setText(value.data_content);})
      .catch(() => {if (active) setError('原记录读取失败，以下保留已保存的摘录。');});
    return () => {active = false;};
  }, [version, detail, parse]);
  return <div className="space-y-2"><h4 className="text-sm font-medium">HIS 原记录</h4>
    {text !== null ? <div className="whitespace-pre-wrap break-words text-sm leading-7"><Highlight text={text} quote={loc.absoluteRange ? '' : source.quote || source.excerpt || ''} start={loc.start} end={loc.end} /></div> : null}
    {error ? <p role="status">{error}</p> : null}
    <Excerpt source={source} />
  </div>;
}

function SnapshotUnitExcerpt({source}: {source: ResultSource}) {
  const [text, setText] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const {version_id: version, parse_run_id: parse, unit_id: unit, start, end, excerpt_sha256: hash} = source;
  useEffect(() => {
    let active = true;
    setText(null); setFailed(false);
    if (!version || !parse || !unit || !hash || typeof start !== 'number' || typeof end !== 'number') {
      setFailed(true);
      return;
    }
    void getPatientRecordUnitExcerpt(version, unit, parse, start, end, hash)
      .then(value => {if (active) setText(value.text);})
      .catch(() => {if (active) setFailed(true);});
    return () => {active = false;};
  }, [version, parse, unit, start, end, hash]);
  return <div className="space-y-2"><h4 className="text-sm font-medium">HIS 原文</h4>
    {text !== null ? <div className="prose prose-sm max-w-none break-words rounded-md bg-yellow-200/30 px-3 py-2 dark:prose-invert prose-headings:text-sm [&_p]:whitespace-pre-wrap [&_pre]:overflow-x-auto">
      <ReactMarkdown components={{
        a: ({ children }) => <>{children}</>,
        img: ({ alt }) => <>{alt}</>,
        p: ({ children }) => <p><mark className="bg-transparent text-inherit">{children}</mark></p>,
      }}>{text}</ReactMarkdown>
    </div> : null}
    {failed ? <p role="status">这段原文暂时无法读取或核对。</p> : null}
  </div>;
}

function TableRecord({source, runId}: {source: ResultSource; runId?: string}) {
  const [fetchedRows, setRows] = useState<{row: number; fields: Record<string, unknown>}[]>([]);
  const rows = source.rows || (source.fields ? [{row: Number(source.row), fields: source.fields}] : fetchedRows);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setRows([]); setError('');
    if (!source.rows && !source.fields && runId && source.item_index !== undefined) void getTableReviewItem(source.parent_run_id || runId, source.item_index)
      .then(value => {if (active) setRows(Array.isArray(value.rows) ? value.rows : []);})
      .catch(() => {if (active) setError('原表行读取失败，以下保留已保存的摘录。');});
    return () => {active = false;};
  }, [source, runId]);
  const cell = object(source.cell_ref);
  const column = source.column_name !== '对象原文' ? source.column_name || cell.column : cell.column;
  const selectedRow = cell.row ?? source.row;
  return <div className="space-y-2">{rows.map((row, index) => <table key={index} aria-label={`原表第${row.row}行`} className="w-full border-collapse text-sm">
    <tbody>{Object.entries(row.fields).map(([name, value]) => <tr key={name}><th className="border p-2 text-left font-medium">{name}</th>
      <td className={`whitespace-pre-wrap break-words border p-2 ${column === name && String(row.row) === String(selectedRow) ? 'bg-yellow-200' : ''}`}>{String(value ?? '')}</td></tr>)}</tbody>
  </table>)}{error ? <p role="status">{error}</p> : null}<Excerpt source={source} /></div>;
}

function LabelOriginal({source}: {source: ResultSource}) {
  const [text, setText] = useState<string | null>(null), [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setText(null); setError('');
    const identity = /^label:([^:]+):(.+)$/.exec(source.document_id || '');
    const section = identity && source.chunk_id?.startsWith(`${identity[2]}#`)
      ? source.chunk_id.slice(identity[2].length + 1) : '';
    const failed = () => {if (active) setError('说明书原文无法核对，以下保留已保存的摘录。');};
    if (!identity || !section) failed();
    else void getLabelLibraryLabel(identity[2]).then(value => {
      const part = value.sections.find(item => item.section === section);
      const items = (part?.items || []).map(item => [item.content || '',
        ...item.table_rows.map(row => row.join(' | '))].filter(line => line.trim()).join('\n')).filter(Boolean);
      const original = part?.text ?? items.map((item, index) => `${index + 1}. ${item}`).join('\n');
      const quote = source.quote || source.excerpt || '';
      const compact = (value: string) => value.replace(/\s/g, '');
      if (value.label_id !== identity[2] || value.package_version !== identity[1]
          || !quote || !compact(original).includes(compact(quote))) throw Error('source changed');
      if (active) setText(original);
    }).catch(failed);
    return () => {active = false;};
  }, [source]);
  return <div className="space-y-2"><h4 className="text-sm font-medium">说明书原文</h4>
    {text !== null ? <div className="whitespace-pre-wrap break-words text-sm leading-7"><Highlight text={text} quote={source.quote || source.excerpt || ''} /></div> : null}
    {error ? <p role="status" className="text-xs text-muted-foreground">{error}</p> : null}<Excerpt source={source} />
  </div>;
}

function KnowledgePage({source, runId}: {source: ResultSource; runId: string}) {
  const [open, setOpen] = useState(false), [error, setError] = useState('');
  const headers = useMemo(() => userHeaders(), []);
  const failed = useCallback(() => setError('资料原页读取失败，以下保留已保存的摘录。'), []);
  const loaded = useCallback(() => {}, []);
  const page = pageNumber(locations(source)[0]?.page_no);
  async function show() {
    setError('');
    try {
      const meta = await getSkillRunKnowledgeSourceMeta(runId, source.source_ref!);
      if (meta.preview_supported === 'pdf') setOpen(true); else setError('该资料不支持 PDF 原页预览，以下保留已保存的摘录。');
    } catch { failed(); }
  }
  return <div className="space-y-2">{page ? <p className="text-sm">第 {page} 页</p> : null}
    <button type="button" onClick={() => void show()} className="text-sm text-primary underline">{page ? '打开对应页' : '打开资料'}</button>
    {open ? <PdfPageViewer url={getSkillRunKnowledgeSourceDownloadUrl(runId, source.source_ref!)} headers={headers}
      pageNumber={page || 1} pageWidth={640} title={`${source.document_name || '资料'}${page ? ` · 第${page}页` : ''}`} onDocumentLoadSuccess={loaded} onDocumentLoadError={failed} /> : null}
    {error ? <p role="status">{error}</p> : null}<Excerpt source={source} />
  </div>;
}

function SourceOriginal({source, runId}: {source: ResultSource; runId?: string}) {
  const locs = locations(source);
  const [supplement, setSupplement] = useState('');
  const [supplementError, setSupplementError] = useState('');
  const supplemental = source.source_kind === 'supplement' || !!source.location && !!source.file_id && !source.version_id && !source.document_id;
  useEffect(() => {
    let active = true;
    setSupplement(''); setSupplementError('');
    if (supplemental && runId && source.source_ref) void getSupplementSource(runId, source.source_ref)
      .then(value => {if (active) setSupplement(value.excerpt);})
      .catch(() => {if (active) setSupplementError('补充资料读取失败，以下保留已保存的摘录。');});
    return () => {active = false;};
  }, [source, runId, supplemental]);
  if (source.source_kind === 'table_object' || source.fields || source.rows) return <TableRecord source={source} runId={runId} />;
  if (source.document_id?.startsWith('label:')) return <LabelOriginal source={source} />;
  const snapshots = locs.filter(loc => loc.kind === 'snapshot_detail');
  if (source.checkpoint_locator_only && source.representation === 'full_text' &&
      source.locator?.kind === 'snapshot_detail') return <SnapshotUnitExcerpt source={source} />;
  if (snapshots.length) return <>{snapshots.map((loc, i) => <SnapshotRecord key={i} loc={loc} source={source} />)}</>;
  const pages = new Map<string, {version: string; page: number; parse?: string; units: string[]}>();
  for (const loc of locs) {
    const version = string(loc.version_id), page = pageNumber(loc.page_no), parse = string(loc.parse_run_id);
    if (!version || !page) continue;
    const key = `${version}:${parse}:${page}`, group = pages.get(key) || {version, page, parse, units: []};
    if (typeof loc.unit_id === 'string') group.units.push(loc.unit_id);
    pages.set(key, group);
  }
  if (pages.size) return <>{[...pages].map(([key, props]) => <RecordPage key={key} {...props} />)}<Excerpt source={source} /></>;
  if (!supplemental && source.source_kind !== 'skill_rule' && !source.rule_id && runId && source.source_ref && source.document_id)
    return <KnowledgePage source={source} runId={runId} />;
  return supplement ? <div className="whitespace-pre-wrap break-words text-sm leading-7"><Highlight text={supplement} quote={source.quote || source.excerpt || ''} start={source.start} end={source.end} /></div>
    : <>{supplementError && <p role="status" className="text-xs text-muted-foreground">{supplementError}</p>}<Excerpt source={source} /></>;
}

export function SourcePanel({id, source, refs, runId}: {id: string | null; source?: ResultSource; refs: Record<string, ResultSource>; runId?: string}) {
  if (!id || !source) return <p className="text-sm text-muted-foreground">点结果里任何一个蓝色出处，这里显示那段原文。</p>;
  const linked = (source.refs || []).map(ref => refs[ref]).filter(Boolean);
  return <div className="space-y-3"><h3 className="text-sm font-semibold">出处 · {sourceLabel(source, id, refs)}</h3>
    {source.source_kind === 'record_fact' ? <p className="text-sm">病历事实：{source.quote}</p> : null}
    {(linked.length ? linked : [source]).map((item, index) => <SourceOriginal key={`${id}:${index}`} source={item} runId={runId} />)}
  </div>;
}

export function SourceGroupPanel({ids, refs, runId}: {ids: string[]; refs: Record<string, ResultSource>; runId?: string}) {
  const [open, setOpen] = useState<string | null>(null);
  return <div className="space-y-3">
    <h3 className="text-sm font-semibold">本句引用 {ids.length} 处原文</h3>
    <ol className="space-y-4">
      {ids.map((id, index) => {
        const source = refs[id];
        if (!source) return null;
        return <li key={id} className="space-y-2 border-t border-faint pt-2">
          <h4 className="text-sm font-medium">{index + 1}. {sourceLabel(source, id, refs)}</h4>
          {open === id ? <SourcePanel id={id} source={source} refs={refs} runId={runId} />
            : source.checkpoint_locator_only ? null : <Excerpt source={source} />}
          <button type="button" className="text-sm text-primary underline" aria-expanded={open === id}
            onClick={() => setOpen(open === id ? null : id)}>{source.checkpoint_locator_only
              ? (open === id ? "收起原文" : "查看原文")
              : (open === id ? "收起完整原文" : "查看完整原文")}</button>
        </li>;
      })}
    </ol>
  </div>;
}
