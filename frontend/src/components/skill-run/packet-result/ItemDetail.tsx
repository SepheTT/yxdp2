import {useEffect, useRef, useState} from 'react';
import {MarkedText} from '@/components/result-view/MarkedText';
import {RecordExcerpt} from '@/components/result-view/RecordExcerpt';
import {AdminTechnicalDetails} from '@/components/shared/AdminTechnicalDetails';
import {PdfRowTable, TableRecord} from '@/components/result-view/SourcePanel';
import {citationHref, citationLocationLabel, citationTargets, hasPdfRowLocation} from '@/lib/patient-record-location';
import {downloadSupplementSource, getPatientRecordPageContent, getSupplementSource, type PatientRecordPageContent, type ResultSource} from '@/lib/api';
import type {CalculationValue, CheckItem, CheckItemsReportValue, TableSourceOwner} from '../CheckItemsReport';
import {originalSourceLinks} from '../ReportSources';
import {evidenceWarningText, isLayeredReport, isSkillRule, packetRecordFieldExcerpt, type ReportItem} from '../packet-result-model';
import {unfinishedExplanation} from '../packet-result-presentation';

type Basis = CheckItem['basis'][number];

export function CalculationValues({value, memberUrls}: {value: CalculationValue; memberUrls?: string[]}) {
  function members(day: string) {
    return value.daily_member_indices?.[day]?.map((index, number) => {
      const url = memberUrls?.[index];
      return url?.startsWith("/patient-records/") && <a key={index} href={url}
        className="ml-2 text-primary underline">查看第 {number + 1} 条原文</a>;
    });
  }
  return <>
    {Object.values(value.items || {}).map((item, index) => item.value != null &&
      <p key={index}>合计 {item.value} {item.unit}</p>)}
    {Object.values(value.comparisons || {}).map((item, index) => item.difference != null &&
      <p key={index}>差值 {item.difference}</p>)}
    {!!value.dates?.length && <details>
      <summary>逐日记录（{value.dates.length} 天）</summary>
      <ul>{value.dates.map(day => <li key={day}>{day}
        {value.occurrences_by_date?.[day] != null && ` · ${value.occurrences_by_date[day]} 次`}{members(day)}</li>)}</ul>
    </details>}
    {Object.values(value.items || {}).map((item, index) => item.by_day && <details key={index}>
      <summary>逐日计算</summary>
      <ul>{Object.entries(item.by_day).map(([day, amount]) =>
        <li key={day}>{day} · {amount} {item.unit}{members(day)}</li>)}</ul>
    </details>)}
  </>;
}

function Supplement({source}: {source: Basis}) {
  const [error, setError] = useState('');
  const [text, setText] = useState('');
  async function open(download = false) {
    if (!source.general_run_id) return;
    try {
      if (download) await downloadSupplementSource(source.general_run_id, source.source_ref);
      else setText((await getSupplementSource(source.general_run_id, source.source_ref)).excerpt);
      setError('');
    } catch (reason) {
      setText('');
      setError(reason instanceof Error ? reason.message : '无法读取补充原文');
    }
  }
  return <div>
    <button type="button" className="mr-3 text-primary underline" onClick={() => void open()}>查看补充原文</button>
    <button type="button" className="text-primary underline" onClick={() => void open(true)}>下载原文件</button>
    {text && <blockquote className="whitespace-pre-wrap">{text}</blockquote>}
    {error && <p role="alert">{error}</p>}
  </div>;
}

function sourceReview(item: CheckItem, basis: Basis) {
  const warnings = (item.evidence_warnings || []).filter(warning => !!warning.ref &&
    (warning.ref === basis.wire_ref || warning.ref === basis.source_ref));
  const status = basis.record_evidence_status || (basis.role === 'object_original' ? item.basis_status.object_original
    : basis.role === 'reference_original' ? item.basis_status.reference_original : basis.role === 'local_rule_original' ? item.basis_status.local_rule_original : undefined);
  const unchecked = ['unverified', 'blocked', 'not_found', 'partial'].includes(status || '')
    || warnings.some(warning => warning.code === 'literal_quote_unverified' || warning.code === 'quote_missing');
  const messages = warnings.map(warning => evidenceWarningText(warning.code)).filter((text): text is string => !!text);
  if (unchecked && !warnings.some(warning => ['literal_quote_unverified', 'quote_missing'].includes(warning.code))) {
    messages.push('这段引用文字尚未与原文对应，请打开原文核对。');
  }
  return {status, unchecked, messages};
}

function usePdfPage(source: ResultSource | undefined) {
  const [page, setPage] = useState<PatientRecordPageContent | null>();
  const version = source?.version_id, pageNo = source?.page_no, parse = source?.parse_run_id;
  useEffect(() => {
    setPage(undefined);
    if (!version || !pageNo || !parse) return;
    let active = true;
    void getPatientRecordPageContent(version, Number(pageNo), parse, 'all')
      .then(value => {if (active) setPage(value);}).catch(() => {if (active) setPage(null);});
    return () => {active = false;};
  }, [version, pageNo, parse]);
  return page;
}

function SourceCard({entry, index, report, tableSource, technicalAccess, localNotice}: {
  entry: ReportItem; index: number; report: CheckItemsReportValue; tableSource?: TableSourceOwner;
  technicalAccess?: boolean; localNotice?: string;
}) {
  const [showTable, setShowTable] = useState(false);
  const {item} = entry, basis = item.basis[index];
  const recordField = packetRecordFieldExcerpt(basis, report);
  const {status, unchecked, messages} = sourceReview(item, basis);
  const recordSource = basis.role === 'object_original' || basis.role === 'background';
  const supplementary = basis.source_kind === 'supplement' || basis.channel?.startsWith('supplement');
  const location = basis.role === 'local_rule_original'
    ? ''
    : report.table_review_contract && basis.role === 'object_original' ? (basis.row ? `第 ${basis.row} 行` : '')
      // A reference package entry is located by its section in the source label, not a record page.
      : basis.role === 'calculation' || basis.reference_lookup ? '' : citationLocationLabel(basis);
  const readerTableSource = (value: Basis): ResultSource => ({
    ...value, page_no: value.page_no ?? undefined, locator: value.locator ?? undefined,
    version_id: value.version_id || report.encounter_ref?.version_id,
    table_ref: value.table_ref ?? report.table_ref,
  });
  const spreadsheet = !unchecked && !!report.table_review_contract && report.table_ref?.source_type !== 'entered_text'
    && basis.role === 'object_original' && !!basis.row;
  const pdf = !unchecked && !spreadsheet && recordSource && report.encounter_ref && hasPdfRowLocation(basis)
    && !!basis.parse_run_id && (!basis.version_id || basis.version_id === report.encounter_ref.version_id);
  const tableOpened = spreadsheet && showTable;
  const pdfSource = pdf && showTable ? readerTableSource(basis) : undefined;
  const pdfPage = usePdfPage(pdfSource);
  // The link and inline highlight must use the same quote and frozen page verification.
  const pdfTable = pdfSource && pdfPage && PdfRowTable({content: pdfPage, source: pdfSource});
  const links = !supplementary && !report.table_review_contract && report.encounter_ref && recordSource
    ? originalSourceLinks({...basis, excerpt: basis.quote}, report.encounter_ref, pdfTable ? pdfSource.unit_id : undefined) : [];
  return <>
    <div className="flex flex-wrap items-baseline gap-x-2 text-xs text-muted-foreground">
      <h4 className="font-medium text-foreground">{entry.sourceLabels[index]}</h4>
      {location && <span>{location}</span>}
      {links.map(({url, label}, n) => <a key={`${url}:${n}`} href={url} title={label} className="text-primary underline">打开原文{links.length > 1 ? `（${n + 1}）` : ''}</a>)}
      {basis.reference_lookup?.review_entry && <a className="text-primary underline"
        href={basis.reference_lookup.review_entry.href}>{basis.reference_lookup.review_entry.label}</a>}
    </div>
    {!isLayeredReport(report) && basis.role === 'local_rule_original' && ['verified', '已核对依据'].includes(status || '') &&
      <p className="text-xs text-muted-foreground">{isSkillRule(basis, report) ? '技能规则' : '本院规则'}引文：引文已核对</p>}
    {messages.length > 0 && !localNotice && <span className="text-xs text-warning-fg" title={messages.join(' ')}>出处待核</span>}
    {(spreadsheet || pdf) && <button type="button" className="text-sm text-primary underline" aria-expanded={showTable}
      onClick={() => setShowTable(!showTable)}>{showTable ? '收起原行' : '查看原行'}</button>}
    {tableOpened && <TableRecord source={readerTableSource(basis)} runId={tableSource?.runId} itemIndex={tableSource?.itemIndex}
      related={item.basis.filter((other, n) => n !== index && other.role === 'object_original'
        && !['unverified', 'blocked', 'not_found', 'partial'].includes(other.record_evidence_status || '')
        && !(item.evidence_warnings || []).some(warning => !!warning.ref &&
          (warning.ref === other.wire_ref || warning.ref === other.source_ref)
          && ['literal_quote_unverified','quote_missing'].includes(warning.code))).map(readerTableSource)} />}
    {pdfSource && (pdfTable || <>
      <p className="text-xs text-muted-foreground">{pdfPage === undefined ? '正在读取原表…' : '这次没有能核对的表头或原句位置。'}</p>
      {pdfSource.quote && <RecordExcerpt text={pdfSource.quote} highlighted={false} format="record-fields"/>}
    </>)}
    {basis.calculation_result && <CalculationValues value={basis.calculation_result}/>}
    {!!basis.calculation_witnesses?.length && <details className="space-y-2">
      <summary className="cursor-pointer text-primary">计算依据（{basis.calculation_witnesses.length} 段）</summary>
      {basis.calculation_witnesses.map((source, index) => {
        const encounter = report.encounter_ref;
        const [target] = citationTargets(source);
        return <div key={index} className="border-t border-faint pt-1">
          <p>{source.document_name || citationLocationLabel(source)}</p>
          {encounter && target && target.version === encounter.version_id &&
            <a href={citationHref(encounter.encounter_id, target)} className="text-primary underline">打开原文</a>}
          <blockquote className="whitespace-pre-wrap break-words">{source.quote}</blockquote>
        </div>;
      })}
    </details>}
    {!basis.calculation_result && !tableOpened && !pdfSource && (basis.quote ? <blockquote className="mt-1 whitespace-pre-wrap break-words rounded-md bg-secondary/50 px-3 py-2 text-sm">
      {recordField || (/^[\s]*["[{#*-]/.test(basis.quote) ? <RecordExcerpt text={basis.quote} highlighted={false}
        format="record-fields" /> : basis.quote)}
    </blockquote>
      : <p className="text-sm text-muted-foreground">本项未提供原文摘录。</p>)}
    {supplementary && <Supplement source={basis}/>}
    {localNotice && <p className="text-sm text-warning-fg">{localNotice}</p>}
    {technicalAccess === true && basis.role === 'local_rule_original' && (basis.rule_id || basis.skill_version_id) &&
      <AdminTechnicalDetails authorized title="出处技术详情">{() => <p>
        {[basis.rule_id, basis.skill_version_id && `技能版本 ${basis.skill_version_id}`].filter(Boolean).join(' · ')}
      </p>}</AdminTechnicalDetails>}
  </>;
}

export function reportItemExplanation(entry: ReportItem, report: CheckItemsReportValue) {
  const columns = report.coverage_snapshot?.packet_v2?.fact_preparation as {columns?: unknown[]} | undefined;
  return unfinishedExplanation(entry.item, columns?.columns?.length !== 0);
}

export function ItemDetail({entry, report, sourceIndex, headingId, tableSource, expanded = false, technicalAccess, causeShownAbove}: {
  entry?: ReportItem; report: CheckItemsReportValue; sourceIndex?: number; headingId: string; tableSource?: TableSourceOwner; expanded?: boolean;
  technicalAccess?: boolean; causeShownAbove?: boolean;
}) {
  const target = useRef<HTMLElement>(null);
  useEffect(() => {
    if (sourceIndex !== undefined) target.current?.scrollIntoView?.({block: 'nearest'});
  }, [entry?.itemIndex, sourceIndex]);
  return <aside className="pr-detail space-y-3" aria-labelledby={headingId}>
    <h3 id={headingId} className="font-semibold">原文</h3>
    {entry ? <DetailBody key={entry.itemIndex} entry={entry} report={report} sourceIndex={sourceIndex}
      selectedSource={target} tableSource={tableSource} expanded={expanded} technicalAccess={technicalAccess} causeShownAbove={causeShownAbove}/> :
      <p className="rounded-md border border-dashed border-faint p-3 text-sm text-muted-foreground">点表格中的状态，查看对应的理由和原文。</p>}
  </aside>;
}

function DetailBody({entry, report, sourceIndex, selectedSource, tableSource, expanded, technicalAccess, causeShownAbove}: {
  entry: ReportItem; report: CheckItemsReportValue; sourceIndex?: number; selectedSource: React.Ref<HTMLElement>;
  tableSource?: TableSourceOwner; expanded: boolean; technicalAccess?: boolean; causeShownAbove?: boolean;
}) {
  const {item, category} = entry;
  const [originalOpen, setOriginalOpen] = useState(expanded);
  useEffect(() => { setOriginalOpen(expanded); }, [expanded, sourceIndex]);
  const unfinished = category === 'not_checked';
  const layered = isLayeredReport(report);
  const explanation = unfinished ? reportItemExplanation(entry, report) : undefined;
  const raw = entry.rawReason;
  const version = report.encounter_ref?.version_id;
  const hasRecordExcerpt = item.basis.some(basis => basis.role === 'object_original' ||
    basis.role === 'background' && !!version && !!basis.quote && (basis.locator?.version_id === version ||
      basis.locators?.some(locator => locator.version_id === version)));
  const missingOriginal = !unfinished && !hasRecordExcerpt && (layered ||
    item.evidence_warnings?.some(warning => warning.code === 'object_original_basis_missing'));
  const warnings = (item.evidence_warnings || []).filter(warning => warning.code !== 'object_original_basis_missing' &&
    (!warning.ref || !item.basis.some(basis => warning.ref === basis.wire_ref || warning.ref === basis.source_ref)));
  const rejected = [...new Set((item.rejected_citations || []).map(warning => unfinishedExplanation({
    ...item, gap_reasons: [warning.code], execution_errors: [], hard_failures: [], format_errors: [], rejected_citations: [],
  }).title))].filter(title => title !== explanation?.title && !explanation?.reason.includes(title));
  const itemNotices = [
    ...(missingOriginal ? [evidenceWarningText('object_original_basis_missing')] : []),
    ...warnings.map(warning => evidenceWarningText(warning.code)),
    ...rejected.map(title => '出处需核对：' + title),
  ].filter((text): text is string => !!text);
  const sourceNotices = item.basis.map(basis => sourceReview(item, basis).messages);
  const affectedIndices = sourceNotices.flatMap((messages, index) => messages.length ? [index] : []);
  const localIndex = originalOpen && !itemNotices.length && affectedIndices.length === 1 ? affectedIndices[0] : -1;
  const messages = [...new Set([...itemNotices, ...sourceNotices.flat()])];
  const notice = messages.length > 1 ? messages.map(text => text.replace(
    /，(?:请(?:打开原文|结合原文)核对|判断标准请自行核对)。$|。$/, '',
  )).join('，') + '，请对照原文核对。' : messages[0];
  const reasonInFindings = category === 'issue' || category === 'manual_required';
  return <div className="space-y-3 break-words rounded-md border border-faint p-3 text-sm">
    <div><h4 className="font-semibold">{entry.object.name} · {entry.aspect.label}</h4>
      <p className="text-xs text-muted-foreground">{entry.object.label}</p></div>
    {entry.referenceNotes.filter(note => explanation?.reason !== `未判断：${note.notice}`).map(lookupNote => <p key={lookupNote.id} className="text-warning-fg" role="note">
      {lookupNote.notice}
      {lookupNote.entry && <> <a className="text-primary underline" href={lookupNote.entry.href} target="_blank" rel="noreferrer">{lookupNote.entry.label}</a></>}
    </p>)}
    {explanation ? <div className="space-y-1">
      {causeShownAbove ? <p>未完成</p> : <>
        {report.table_review_contract && <p className="font-medium">{explanation.title}</p>}
        {explanation.reason !== explanation.title && <p>{explanation.reason}</p>}
        <p>{explanation.next}</p>
      </>}
      {raw && <details><summary className="cursor-pointer text-muted-foreground">原回答（未采用）</summary>
        <p className="whitespace-pre-wrap"><MarkedText text={raw}/></p></details>}
    </div> : <div className="space-y-1">
      {entry.conclusionWord && <p><MarkedText text={entry.conclusionWord}/></p>}
      {!reasonInFindings && <p className="whitespace-pre-wrap"><MarkedText text={entry.reason || '这项没有记录理由。'}/></p>}
      {!reasonInFindings && entry.recommendation && <p className="whitespace-pre-wrap"><strong>建议 </strong><MarkedText text={entry.recommendation}/></p>}
    </div>}
    {item.proposed_conclusion && !entry.blockedOriginal && <p>待核原判断：<MarkedText text={item.proposed_conclusion}/></p>}
    {notice && localIndex < 0 && <p className="text-sm text-warning-fg">{notice}</p>}
    {!!item.basis.length && <details open={originalOpen} onToggle={event => setOriginalOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer text-primary">查看原文</summary>
      {item.basis.map((basis, index) => <section key={`${basis.source_ref}:${index}`}
      ref={sourceIndex === index ? selectedSource : undefined} data-source-selected={sourceIndex === index || undefined}
      className={`border-t pt-2 ${sourceIndex === index ? 'border-primary' : 'border-faint'}`}>
      <SourceCard entry={entry} index={index} report={report} tableSource={tableSource} technicalAccess={technicalAccess}
        localNotice={index === localIndex ? notice : undefined}/>
    </section>)}
    </details>}
    {!item.basis.length && <p className="text-muted-foreground">这项没有可查看的原文。</p>}
  </div>;
}
