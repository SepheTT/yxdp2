"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { cleanSourceTitle } from "@/lib/result-markdown";
import { RecordExcerpt, SnapshotText } from "./RecordExcerpt";
import { getPatientRecordPageContent, patientRecordPageImage, getPatientRecordSnapshotDetail, getPatientRecordUnitExcerpt,
  getTableReviewItem, getSupplementSource, getSkillRunKnowledgeSourceMeta, getSkillRunKnowledgeSourceDownloadUrl,
  getLabelLibraryLabel,
  userHeaders, type ResultSource, type PatientRecordPageContent, type PatientRecordSnapshotDetail,
  type SupplementSource, type TableSourceDisplay } from "@/lib/api";
import { unitBoxPercent } from "@/lib/patient-record-reading";
import { hasPdfRowLocation } from "@/lib/patient-record-location";
import { PdfPageViewer } from "@/components/review-detail/PdfPageViewer";

type Location = Record<string, unknown>;
const object = (value: unknown): Location => value && typeof value === "object" && !Array.isArray(value) ? value as Location : {};
const string = (value: unknown) => typeof value === "string" ? value : undefined;
const pageNumber = (value: unknown) => Number.isInteger(Number(value)) && Number(value) > 0 ? Number(value) : undefined;

function recordIdentityConflict(source: ResultSource, bound: Location) {
  return (['version_id', 'parse_run_id'] as const).some(key =>
    [source[key], source.location?.[key], source.locator?.[key]].some(value => value != null && value !== bound[key]));
}

function locations(source: ResultSource): Location[] {
  // original_locations carries absolute HIS detail offsets; locators can span units/pages.
  const base = { ...source.location, ...source.locator, ...source };
  if (source.original_locations?.length)
    return source.original_locations.map(span => ({ ...base, ...object(span.locator), ...span, absoluteRange: true }));
  const spans = source.locators?.length ? source.locators : source.physical_spans?.length ? source.physical_spans : [base];
  const mapped = spans.flatMap(span => {
    const loc: Location = { ...base, ...object(span.locator), ...span };
    if (loc.kind !== 'snapshot_detail') return [loc];
    // A snapshot unit starts inside data_content; receipt offsets are unit/fragment-relative.
    const start = source.start, end = source.end;
    if (typeof start !== 'number' || typeof end !== 'number' || typeof loc.detail_start !== 'number')
      return [{ ...loc, start: undefined, end: undefined, absoluteRange: start !== undefined || end !== undefined }];
    const chunkStart = typeof loc.chunk_start === 'number' ? loc.chunk_start : 0;
    const chunkEnd = typeof loc.chunk_end === 'number' ? loc.chunk_end : end;
    const a = Math.max(start, chunkStart), b = Math.min(end, chunkEnd);
    const offset = loc.detail_start + (typeof loc.unit_start === 'number' ? loc.unit_start : 0);
    return a < b ? [{ ...loc, start: offset + a - chunkStart, end: offset + b - chunkStart, absoluteRange: true }] : [];
  });
  return mapped.length ? mapped : spans.map(span => ({
    ...base, ...object(span.locator), ...span, start: undefined, end: undefined, absoluteRange: true,
  }));
}

function sourceDate(source: ResultSource): string | undefined {
  return (source.source_date || string(locations(source)[0]?.source_date))?.match(/^\d{4}-\d{2}-\d{2}(?=$|[T\s])/)?.[0];
}

export function sourceIdentity(source: ResultSource, id: string, refs: Record<string, ResultSource>): string {
  const linked = linkedRecord(source, refs);
  if (linked.length) return JSON.stringify(['fact', source.quote,
    [...new Set(linked.map(ref => sourceIdentity(refs[ref], ref, refs)))].sort()]);
  const bound = locations(source).map(loc => {
    const file = loc.file_id || source.table_ref?.file_id;
    const physical = loc.version_id && loc.parse_run_id && (loc.detail_id || loc.unit_id)
      || loc.document_id && loc.chunk_id || file && loc.row;
    return [loc.version_id, loc.parse_run_id, loc.document_id, file, loc.detail_id, loc.unit_id, loc.chunk_id,
      physical ? null : loc.source_ref, loc.page_no, loc.row ?? loc.row_no, loc.column_name, loc.start, loc.end,
      source.table_ref?.sheet || loc.sheet, source.table_ref?.file_hash];
  });
  // A merged physical span can carry the whole unit's offsets, not the receipt's excerpt window.
  const {start, end} = source;
  const excerptRange = isRecordSource(source) && typeof start === 'number' && typeof end === 'number'
    && Number.isSafeInteger(start) && Number.isSafeInteger(end) && start >= 0 && end > start ? [start, end] : null;
  const excerpt = source.quote || source.excerpt || (!excerptRange ? source.excerpt_sha256 : undefined);
  return bound.some(loc => loc.slice(0, 8).some(Boolean))
    ? JSON.stringify([source.source_kind, bound, excerptRange, excerpt])
    : id;
}

const isRecordSource = (source: ResultSource) => ['record', 'record_fact', 'mda_medcase'].includes(source.source_kind || '');
const linkedRecord = (source: ResultSource, refs: Record<string, ResultSource>) => source.source_kind === 'record_fact'
  ? (source.refs || []).filter(ref => refs[ref] && refs[ref].source_kind !== 'record_fact') : [];

function recordSourceLabel(source: ResultSource, id: string, loc: Location, refs?: Record<string, ResultSource>) {
  const date = sourceDate(source);
  const crossYear = date && refs && Object.values(refs).some(ref => {
    const otherDate = sourceDate(ref);
    return otherDate && otherDate.slice(0, 4) !== date.slice(0, 4);
  });
  const row = Number.isSafeInteger(loc.row_no) && Number(loc.row_no) >= 0 ? `第${Number(loc.row_no) + 1}行` : '';
  const number = refs && loc.kind === "snapshot_detail" ? Object.entries(refs).filter(([, ref]) => ref?.source_kind === source.source_kind)
    .findIndex(([ref]) => ref === id) + 1 : 0;
  const page = pageNumber(loc.page_no);
  const name = source.document_name ? cleanSourceTitle(source.document_name) : `病历原文${number > 0 ? ` ${number}` : ""}`;
  const datedName = source.reader_label || [name, date ? (crossYear ? date : date.slice(5)) : ''].filter(Boolean).join(' · ');
  return [datedName, page ? `第${page}页` : '', row].filter(Boolean).join(' · ');
}

export function sourceLabel(source: ResultSource | undefined, id: string, refs?: Record<string, ResultSource>): string {
  if (!source) return id;
  const linked = refs ? linkedRecord(source, refs) : [];
  if (linked.length && refs) return [...new Set(linked.map(ref => sourceLabel(refs[ref], ref, refs)))].join('；');
  const loc = locations(source)[0] || {};
  const page = pageNumber(loc.page_no);
  if (isRecordSource(source)) {
    const label = recordSourceLabel(source, id, loc, refs);
    if (!refs || !page) return label;
    // Number only collisions between distinct excerpts. Aliases of one excerpt share the number.
    const identities = new Set<string>();
    for (const [key, other] of Object.entries(refs)) {
      if (!other || !isRecordSource(other) || linkedRecord(other, refs).length) continue;
      const otherLocation = locations(other)[0];
      if (otherLocation && pageNumber(otherLocation.page_no) === page && recordSourceLabel(other, key, otherLocation, refs) === label) {
        identities.add(sourceIdentity(other, key, refs));
      }
    }
    const number = [...identities].indexOf(sourceIdentity(source, id, refs)) + 1;
    return identities.size > 1 && number ? `${label} · ${number}` : label;
  }
  if (source.source_kind === "table_object") return source.row ? `原表第${source.row}行${source.column_name && source.column_name !== '对象原文' ? ` · ${source.column_name}` : ''}` : "原表";
  const location = page ? ` 第${page}页` : source.ordinal ? ` 第${source.ordinal}段` : '';
  return `${cleanSourceTitle(source.document_name || (source.source_kind === 'skill_rule' ? '本院规则' : '资料出处'))}${location}`;
}

type TextRange = [number, number];
const savedQuote = (source: ResultSource) => source.quote || source.excerpt || '';
const originalLocationNotice = '这段摘录无法定位到原文中的唯一位置。';

/** The source's stored windows use Python code-point offsets. Render with JS offsets. */
function windowRange(text: string, start: unknown, end: unknown): TextRange | null {
  const chars = Array.from(text);
  if (typeof start !== 'number' || typeof end !== 'number' || !Number.isSafeInteger(start) || !Number.isSafeInteger(end)
      || start < 0 || end <= start || end > chars.length) return null;
  return [chars.slice(0, start).join('').length, chars.slice(0, end).join('').length];
}

function literalRange(text: string, quote: string, start?: unknown, end?: unknown): TextRange | null {
  if (!quote.trim()) return null;
  const window: TextRange | null = start === undefined && end === undefined ? [0, text.length] : windowRange(text, start, end);
  if (!window) return null;
  const fragment = text.slice(...window);
  const offset = fragment.indexOf(quote);
  return offset >= 0 && fragment.indexOf(quote, offset + 1) < 0
    ? [window[0] + offset, window[0] + offset + quote.length] : null;
}

function MarkedOriginal({text, range}: {text: string; range: TextRange | null}) {
  return range
    ? <>{text.slice(0, range[0])}<mark className="bg-yellow-200 text-foreground">{text.slice(...range)}</mark>{text.slice(range[1])}</>
    : text;
}

function LocatedExcerpt({text, source, start, end}: {text: string; source: ResultSource; start?: unknown; end?: unknown}) {
  const range = literalRange(text, savedQuote(source), start, end);
  return <>
    <div className="whitespace-pre-wrap break-words text-sm leading-7"><MarkedOriginal text={text} range={range} /></div>
    {!range && <><p className="text-xs text-muted-foreground">{originalLocationNotice}</p><Excerpt source={source} highlighted={false} /></>}
  </>;
}

function Excerpt({source, highlighted = false}: {source: ResultSource; highlighted?: boolean}) {
  const quote = savedQuote(source) || '（这条出处没有保存原文片段）';
  const formatted = /^\s*(?:["[{]|#{1,6} |[-*] )/.test(quote);
  return <blockquote className="whitespace-pre-wrap break-words rounded-md border border-faint px-3 py-2 text-sm leading-7">
    {formatted ? (["record", "record_fact", "mda_medcase"].includes(source.source_kind || "")
      ? <SnapshotText text={quote} end={highlighted ? Array.from(quote).length : 0} />
      : <RecordExcerpt text={quote} highlighted={highlighted} />)
      : highlighted ? <mark className="bg-yellow-200 text-foreground">{quote}</mark> : quote}
  </blockquote>;
}

function isFrozenPage(content: PatientRecordPageContent, version: string | undefined, parse: string | undefined, page: number) {
  return !!version && !!parse && content.version_id === version && content.parse_run_id === parse
    && content.page?.page_no === page && content.page.parse_run_id === parse;
}

export function PdfRowTable({content, source}: {content: PatientRecordPageContent; source: ResultSource}) {
  if (recordIdentityConflict(source, source)
      || !isFrozenPage(content, source.version_id, source.parse_run_id, Number(source.page_no))) return null;
  const unit = content.units.find(item => item.unit_id === source.unit_id && item.page_no === Number(source.page_no));
  const rows = unit?.structure_defect ? null : unit?.table_rows;
  const target = source.row_no ?? -1;
  const selected = rows?.[target];
  if (!rows || !selected || selected.some(cell => cell.header || cell.row_span !== 1)) return null;
  const headingEnd = rows.findIndex(row => !row.every(cell => cell.header));
  if (headingEnd < 1 || target < headingEnd) return null;
  const headers = rows.slice(0, headingEnd);
  if (headers.some((row, i) => row.some(cell => i + cell.row_span > headingEnd))
      || rows.slice(headingEnd, target).some((row, i) => row.some(cell => headingEnd + i + cell.row_span > target))
      || headers[0].reduce((sum, cell) => sum + cell.col_span, 0) !== selected.reduce((sum, cell) => sum + cell.col_span, 0)) return null;
  const lines = rows.map(row => row.map(cell => cell.text).join(' '));
  const prefix = lines.slice(0, target).join('\n') + '\n';
  const start = Array.from(prefix).length;
  const end = start + Array.from(lines[target]).length;
  if (unit?.raw_table_text !== lines.join('\n')
      || typeof source.start !== 'number' || typeof source.end !== 'number'
      || source.start < start || source.end > end + 1 || source.end <= source.start) return null;
  const match = literalRange(unit.raw_table_text, savedQuote(source), source.start, source.end);
  if (!match || match[0] < prefix.length || match[1] > prefix.length + lines[target].length) return null;
  const fullRow = match[0] === prefix.length && match[1] === prefix.length + lines[target].length;
  let offset = prefix.length;
  const cellRanges = selected.map(cell => {
    const start = Math.max(0, match[0] - offset), end = Math.min(cell.text.length, match[1] - offset);
    offset += cell.text.length + 1;
    return start < end ? [start, end] as TextRange : null;
  });
  return <div className="overflow-auto"><table aria-label={`第 ${target + 1} 行原文`} className="w-full border-collapse text-sm">
    <thead>{headers.map((row, index) => <tr key={index}>{row.map((cell, col) =>
      <th key={col} scope={cell.col_span > 1 ? 'colgroup' : 'col'} rowSpan={cell.row_span} colSpan={cell.col_span}
        className="border border-faint px-2 py-1 text-left">{cell.text}</th>)}</tr>)}</thead>
    <tbody><tr className={fullRow ? 'bg-yellow-200 text-black' : undefined}>{selected.map((cell, col) =>
      <td key={col} colSpan={cell.col_span} className="whitespace-pre-wrap border border-faint px-2 py-1">
        <MarkedOriginal text={cell.text} range={fullRow ? null : cellRanges[col]} />
      </td>)}</tr></tbody>
  </table></div>;
}

function RecordPage({version, page, parse, locators, source, rowCitation, showExcerpt}: {
  version: string; page: number; parse?: string; locators: Location[]; source: ResultSource;
  rowCitation: boolean; showExcerpt: boolean;
}) {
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
  const frozen = content && isFrozenPage(content, version, parse, page) ? content : null;
  const table = rowCitation && frozen ? PdfRowTable({content: frozen, source}) : null;
  const locatedUnits = (frozen?.units || []).filter(unit => rowCitation
    ? !!table && unit.unit_id === source.unit_id
    : locators.some(loc => !recordIdentityConflict(source, loc) && loc.unit_id === unit.unit_id && unit.page_no === page && (
      typeof unit.full_text === 'string' && !!literalRange(unit.full_text, savedQuote(source), loc.start, loc.end)
    )));
  const matchingUnits = locatedUnits.length === 1 ? locatedUnits : [];
  const boxes = (rowCitation ? [] : matchingUnits)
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
    {table}
    {(content || contentError) && !matchingUnits.length &&
      <p className="text-xs text-muted-foreground">{rowCitation ? '这次没有能核对的表头或原句位置。' : originalLocationNotice}</p>}
    {showExcerpt && !table && (rowCitation
      ? <RecordExcerpt text={savedQuote(source)} highlighted={false} format="record-fields" />
      : <Excerpt source={source} highlighted={matchingUnits.length > 0} />)}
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

function SnapshotRecord({locators, source}: {locators: Location[]; source: ResultSource}) {
  const [loaded, setLoaded] = useState<{locators: Location[]; rows: (PatientRecordSnapshotDetail | null)[]}>();
  useEffect(() => {
    let active = true;
    void Promise.all(locators.map(loc => {
      const version = string(loc.version_id), detail = string(loc.detail_id), parse = string(loc.parse_run_id);
      return version && detail ? getPatientRecordSnapshotDetail(version, detail, parse).catch(() => null) : null;
    })).then(rows => {if (active) setLoaded({locators, rows});});
    return () => {active = false;};
  }, [locators]);
  const returned = loaded?.locators === locators ? loaded.rows : undefined;
  const rows = returned?.map((row, index) => {
    const loc = locators[index];
    return row && typeof row.data_content === 'string' && row.version_id === loc.version_id
      && row.detail_id === loc.detail_id && (!loc.parse_run_id || row.parse_run_id === loc.parse_run_id)
      && !recordIdentityConflict(source, loc)
      && (!loc.record_document_id || row.document?.document_id === loc.record_document_id) ? row : null;
  });
  const windows = rows?.map((row, index): TextRange | null => {
    const loc = locators[index];
    if (!row || recordIdentityConflict(source, loc) || !loc.parse_run_id || row.parse_run_id !== loc.parse_run_id
        || (loc.record_document_id && row.document?.document_id !== loc.record_document_id)) return null;
    return loc.absoluteRange ? windowRange(row.data_content, loc.start, loc.end) : [0, row.data_content.length];
  });
  const excerpts = windows?.every(Boolean) ? windows.map((window, index) => rows![index]!.data_content.slice(...window!)) : [];
  const match = excerpts.length ? literalRange(excerpts.join('\n'), savedQuote(source)) : null;
  let offset = 0;
  return <div className="space-y-2"><h4 className="text-sm font-medium">HIS 原记录</h4>
    {rows?.map((row, index) => {
      if (!row) return null;
      const start = match ? Math.max(0, match[0] - offset) : 0;
      const end = match ? Math.min(excerpts[index].length, match[1] - offset) : 0;
      const window = windows?.[index];
      offset += (excerpts[index]?.length || 0) + 1;
      const range: TextRange | null = window && start < end ? [window[0] + start, window[0] + end] : null;
      const [from, to] = range ? range.map(value => Array.from(row.data_content.slice(0, value)).length) : [0, 0];
      return <SnapshotText key={index} text={row.data_content} start={from} end={to} />;
    })}
    {!match && <>
      {returned?.some(row => !row) ? <p role="status">原记录读取失败，以下保留已保存的摘录。</p>
        : rows && <p className="text-xs text-muted-foreground">{originalLocationNotice}</p>}
      <Excerpt source={source} highlighted={false} />
    </>}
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
    {text !== null ? <RecordExcerpt text={text} highlighted /> : null}
    {failed ? <p role="status">这段原文暂时无法读取或核对。</p> : null}
  </div>;
}

export const LOCATED_QUOTE_UNAVAILABLE = '这段原文暂时无法读取，请在系统中打开出处查看。';

/** Fill locator-only sources with their text for a file export, reading each the way SnapshotUnitExcerpt does
 * (the server checks the saved excerpt hash). Sources that already carry text are kept as they are. */
export async function withLocatedQuotes(refs: Record<string, ResultSource>): Promise<Record<string, ResultSource>> {
  const entries = await Promise.all(Object.entries(refs).map(async ([id, source]) => {
    if (!source?.checkpoint_locator_only || source.quote || source.excerpt) return [id, source] as const;
    const {version_id: version, parse_run_id: parse, unit_id: unit, start, end, excerpt_sha256: hash} = source;
    if (source.representation === 'full_text' && source.locator?.kind === 'snapshot_detail'
        && version && parse && unit && hash && typeof start === 'number' && typeof end === 'number') {
      try {
        return [id, {...source, quote: (await getPatientRecordUnitExcerpt(version, unit, parse, start, end, hash)).text}] as const;
      } catch { /* Fall through to the notice. */ }
    }
    return [id, {...source, quote: LOCATED_QUOTE_UNAVAILABLE}] as const;
  }));
  return Object.fromEntries(entries);
}

type SourceTableCell = {text: string; anchor: string; marked?: boolean; suffix?: string};

function gridRow(grid: SourceTableCell[][], row: number, header = false) {
  return grid[row].map((cell, col) => {
    if (cell.anchor === grid[row - 1]?.[col]?.anchor || cell.anchor === grid[row][col - 1]?.anchor) return null;
    let width = 1, height = 1;
    while (grid[row][col + width]?.anchor === cell.anchor) width++;
    while (grid[row + height]?.slice(col, col + width).length === width
      && grid[row + height].slice(col, col + width).every(item => item.anchor === cell.anchor)) height++;
    const Tag = header ? 'th' : 'td';
    const marked = grid.slice(row, row + height).some(line => line.slice(col, col + width).some(item => item.marked));
    return <Tag key={col} colSpan={width} rowSpan={height} scope={header ? (width > 1 ? 'colgroup' : 'col') : undefined}
      className={`whitespace-pre-wrap break-words border border-faint px-2 py-1 text-left ${marked ? 'bg-yellow-200 text-black' : ''}`}>
      {cell.text}{cell.suffix && <span className="ml-1 text-xs text-muted-foreground">{cell.suffix}</span>}
    </Tag>;
  });
}

function matchesWorksheet(source: ResultSource, table: TableSourceDisplay, row: number) {
  const ref = source.table_ref, location = source.location;
  return !!table.file_id && !!table.file_hash && !!table.sheet && ref?.file_id === table.file_id
    && ref.file_hash === table.file_hash && ref.sheet === table.sheet
    && (source.file_id === undefined || source.file_id === table.file_id)
    && (location?.sheet === undefined || location.sheet === table.sheet)
    && (location?.row === undefined || location.row === row)
    && (ref.row_indices === undefined || Array.isArray(ref.row_indices) && ref.row_indices.includes(row));
}

type SpreadsheetRow = TableSourceDisplay['rows'][number];
type SpreadsheetCell = SpreadsheetRow['cells'][number];

function sheetMatch(source: ResultSource, table: TableSourceDisplay, row: SpreadsheetRow): 'row' | SpreadsheetCell | null {
  const quote = savedQuote(source);
  if (!matchesWorksheet(source, table, row.row) || Number(source.row) !== row.row || !quote.trim()) return null;
  if (!source.cell_ref && (!source.column_name || source.column_name === '对象原文')) {
    return literalRange(row.reference_text, quote, source.start, source.end) ? 'row' : null;
  }
  const column = table.columns.find(item => item.field === source.column_name);
  const cell = column && row.cells.find(item => item.column === column.column && item.coordinate === `${column.column}${row.row}`);
  if (!column || !cell || quote !== cell.value || cell.text.trim() !== cell.value) return null;
  if (typeof source.cell_ref === 'string') {
    return source.cell_ref === cell.cell_ref || source.cell_ref === column.field ? cell : null;
  }
  const locator = object(source.cell_ref);
  const rowKeys = ['row', '行'].filter(key => key in locator);
  const columnKeys = ['column', '列'].filter(key => key in locator);
  return rowKeys.length && columnKeys.length && rowKeys.length + columnKeys.length === Object.keys(locator).length
    && rowKeys.every(key => locator[key] === row.row) && columnKeys.every(key => locator[key] === column.field) ? cell : null;
}

function spreadsheetSource(table: TableSourceDisplay, sources: ResultSource[]) {
  const primary = sources[0];
  const primaryRow = table.rows.find(row => row.row === Number(primary.row));
  if (!primaryRow || !matchesWorksheet(primary, table, primaryRow.row)
      || !table.columns.length || !table.header_rows.length) return null;
  const confirmed = !!sheetMatch(primary, table, primaryRow);
  const rows = table.rows.flatMap(row => {
    const hits = confirmed ? sources.map(source => sheetMatch(source, table, row)).filter(Boolean) : [];
    return row === primaryRow || hits.length ? [{row, hits}] : [];
  });
  const path = (column: TableSourceDisplay['columns'][number]) => column.levels.map(level => level.text).join('\n');
  const headers = table.header_rows.map((_, index) => table.columns.map((column, c): SourceTableCell => {
    const level = column.levels[index];
    const ambiguous = index === table.header_rows.length - 1 && table.columns.some(other => other !== column && path(other) === path(column));
    const endOfMerge = ambiguous && table.columns.some(other => other !== column && other.levels[index]?.anchor === level?.anchor);
    return {text: level?.text || '', anchor: level?.anchor || `header-${index}-${c}`,
      suffix: ambiguous && !endOfMerge ? `${column.column} 列` : undefined};
  }));
  const body = rows.map(({row, hits}) => table.columns.map(column => {
    const cell = row.cells.find(item => item.column === column.column);
    const marked = !!cell && hits.includes(cell);
    return {text: cell?.unreadable_reason ? '公式值未核对' : cell?.text ?? '',
      anchor: cell?.anchor || `${column.column}${row.row}`, marked};
  }));
  return <>
    <div className="overflow-auto"><table className="w-full border-collapse text-sm" aria-label="表格原行">
      <thead>{headers.map((_, index) => <tr key={index}><th className="border border-faint px-2" scope="col">行</th>{gridRow(headers, index, true)}</tr>)}</thead>
      <tbody>{rows.map(({row, hits}, index) => <tr key={row.row} className={hits.includes('row') ? 'bg-yellow-200 text-black' : undefined}>
        <th scope="row" className="border border-faint px-2">{row.row}</th>{gridRow(body, index)}</tr>)}</tbody>
    </table></div>
    {!confirmed && <><p className="text-xs text-muted-foreground">{originalLocationNotice}</p><Excerpt source={primary} highlighted={false} /></>}
  </>;
}

export function TableRecord({source, related = [], runId, itemIndex}: {
  source: ResultSource; related?: ResultSource[]; runId?: string; itemIndex?: number | 'current';
}) {
  const owner = itemIndex === undefined ? source.parent_run_id || runId : runId;
  const index = itemIndex ?? source.item_index ?? 'current';
  const request = owner ? `${owner}:${index}` : null;
  const [response, setResponse] = useState<{request: string; table?: TableSourceDisplay; failed?: boolean}>();
  useEffect(() => {
    let active = true;
    if (owner && request) void getTableReviewItem(owner, index, true)
      .then(value => {if (active) setResponse({request, table: value.source_table});})
      .catch(() => {if (active) setResponse({request, failed: true});});
    return () => {active = false;};
  }, [owner, index, request]);
  const current = response?.request === request ? response : undefined;
  const loading = !!request && !current;
  const original = current?.table && spreadsheetSource(current.table, [source, ...related]);
  return <div className="space-y-2">{original || <>
    {loading ? <p role="status" className="text-xs text-muted-foreground">正在读取原表…</p> : <p className="text-xs text-muted-foreground">
      {current?.failed || !request ? '原表暂时无法读取。' : current?.table
        ? '这段摘录未能与原表对应。' : '这份原表没有可核对的表头。'}
    </p>}
    {savedQuote(source) && <RecordExcerpt text={savedQuote(source)} highlighted={false} format="record-fields" />}
  </>}</div>;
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
    {text !== null ? <LocatedExcerpt text={text} source={source} />
      : <>{error && <p role="status" className="text-xs text-muted-foreground">{error}</p>}<Excerpt source={source} highlighted={false} /></>}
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
    {error ? <p role="status">{error}</p> : open && <p className="text-xs text-muted-foreground">已打开资料；这段摘录在原页上的位置还未核对。</p>}
    <Excerpt source={source} />
  </div>;
}

function FileOriginal({source, runId}: {source: ResultSource; runId: string}) {
  const [unit, setUnit] = useState<{ordinal: number; text: string} | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    setUnit(null);
    setFailed(false);
    void getSkillRunKnowledgeSourceMeta(runId, source.source_ref!).then(meta => {
      if (!meta.file_unit_ordinal || !meta.file_unit_excerpt || meta.file_unit_ordinal !== source.ordinal) throw Error('source unavailable');
      if (active) setUnit({ordinal: meta.file_unit_ordinal, text: meta.file_unit_excerpt});
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [runId, source.source_ref, source.ordinal]);
  return <div className="space-y-2">{unit ? <><p>原文第 {unit.ordinal} 段</p>
    <p className="whitespace-pre-wrap break-words">{unit.text}</p></> :
    <p role="status">{failed ? '这段原文暂不可用。' : '正在核对原文…'}</p>}</div>;
}

function SourceOriginal({source, runId}: {source: ResultSource; runId?: string}) {
  const locs = locations(source);
  const [supplement, setSupplement] = useState<SupplementSource | null>(null);
  const [supplementError, setSupplementError] = useState('');
  const tableSource = source.source_kind === 'table_object' || !!source.fields || !!source.rows;
  const supplemental = !tableSource && (source.source_kind === 'supplement'
    || !!source.location && !!source.file_id && !source.version_id && !source.document_id);
  useEffect(() => {
    let active = true;
    setSupplement(null); setSupplementError('');
    if (supplemental && runId && source.source_ref) void getSupplementSource(runId, source.source_ref)
      .then(value => {
        if (!active) return;
        const location: Location = {page_no: source.page_no, row: source.row, ...source.location};
        if (value.source_ref !== source.source_ref || value.general_run_id !== runId
            || !source.file_id || value.file_id !== source.file_id
            || (['sheet', 'row', 'page_no', 'cell'] as const).some(key =>
              location[key] != null && value.location?.[key] !== location[key])) {
          setSupplementError('这段摘录的位置未能与补充资料对应。');
          return;
        }
        setSupplement(value);
      })
      .catch(() => {if (active) setSupplementError('补充资料读取失败，以下保留已保存的摘录。');});
    return () => {active = false;};
  }, [source, runId, supplemental]);
  if (tableSource) return <TableRecord source={source} runId={runId} />;
  if (source.document_id?.startsWith('label:')) return <LabelOriginal source={source} />;
  const snapshots = locs.filter(loc => loc.kind === 'snapshot_detail');
  if (source.checkpoint_locator_only && source.representation === 'full_text' &&
      source.locator?.kind === 'snapshot_detail') return <SnapshotUnitExcerpt source={source} />;
  if (snapshots.length) return <SnapshotRecord locators={snapshots} source={source} />;
  const pages = new Map<string, {version: string; page: number; parse?: string; locators: Location[]}>();
  for (const loc of locs) {
    const version = string(loc.version_id), page = pageNumber(loc.page_no), parse = string(loc.parse_run_id);
    if (!version || !page) continue;
    const key = `${version}:${parse}:${page}`, group = pages.get(key) || {version, page, parse, locators: []};
    group.locators.push(loc);
    pages.set(key, group);
  }
  if (pages.size) {
    const {source_kind, page_no, row_no, unit_id, representation} = source;
    const pdfRow = pages.size === 1 && hasPdfRowLocation({source_kind, page_no: pageNumber(page_no), row_no, unit_id, representation});
    return <>{[...pages].map(([key, props]) => <RecordPage key={key} {...props} source={source} rowCitation={pdfRow} showExcerpt={pages.size === 1} />)}
      {pages.size > 1 && <Excerpt source={source} highlighted={false} />}</>;
  }
  if (runId && source.source_ref && source.locator_kind === 'file_unit') return <FileOriginal source={source} runId={runId} />;
  if (!supplemental && source.source_kind !== 'skill_rule' && !source.rule_id && runId && source.source_ref && source.document_id)
    return <KnowledgePage source={source} runId={runId} />;
  return supplement ? <LocatedExcerpt text={supplement.excerpt} source={source}
    start={source.start === undefined ? undefined : source.start - supplement.start}
    end={source.end === undefined ? undefined : source.end - supplement.start} />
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
