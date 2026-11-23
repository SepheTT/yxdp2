import {ItemReviewControl} from '@/components/result-view/ItemReviews';
import {useMemo, useState} from 'react';
import {Button} from '@/components/ui/button';
import {MarkedText} from '@/components/result-view/MarkedText';
import {RecordExcerpt} from '@/components/result-view/RecordExcerpt';
import {citationLocationLabel} from '@/lib/patient-record-location';
import {formatRecordFieldExcerpt} from '@/lib/record-field-labels';
import type {CheckItem, CheckItemsReportValue} from '../CheckItemsReport';
import {originalSourceLinks} from '../ReportSources';
import {displayProse, evidenceWarningText, objectHandleLabels, type PacketGroup, type PacketRow} from '../packet-result-model';
import {packetAuthorWord, unfinishedExplanation, usesGeneralPolicy} from '../packet-result-presentation';

type Basis = CheckItem['basis'][number];
const roles = {object_original: '当前对象', background: '其他记录', reference_original: '依据资料', local_rule_original: '作者规则', calculation: '计算说明'};

function warningsFor(item: CheckItem, basis: Basis) {
  return (item.evidence_warnings || []).filter(w => !!w.ref && (w.ref === basis.wire_ref || w.ref === basis.source_ref));
}
function Warning({code}: {code: string}) {
  const text = evidenceWarningText(code);
  return text ? <p className="pr-evidence-warning">{text}</p> : null;
}
export function SourceCard({basis, item, report}: {basis: Basis; item: CheckItem; report: CheckItemsReportValue}) {
  const warnings = warningsFor(item, basis), role = roles[basis.role];
  const status = basis.record_evidence_status || (basis.role === 'object_original' ? item.basis_status.object_original
    : basis.role === 'reference_original' ? item.basis_status.reference_original : basis.role === 'local_rule_original' ? item.basis_status.local_rule_original : undefined);
  const unchecked = ['unverified', 'blocked', 'not_found', 'partial'].includes(status || '') || warnings.some(w => w.code === 'literal_quote_unverified' || w.code === 'quote_missing');
  const isRecord = basis.role === 'object_original' || basis.role === 'background';
  const quote = isRecord && report.encounter_ref ? formatRecordFieldExcerpt(basis.quote) : basis.quote;
  const links = report.encounter_ref && isRecord ? originalSourceLinks({...basis, excerpt: basis.quote}, report.encounter_ref) : [];
  const description = basis.role === 'object_original' ? '这段原文属于当前检查的这条记录。'
    : basis.role === 'local_rule_original' ? '这是作者已经确认的处理办法，不是患者病历原文。'
      : basis.role === 'calculation' ? '这是根据所用记录得到的计算说明，请结合原文核对。'
        : '这段文字是参考材料，不是当前对象的原始记录，也不会多算成一个检查对象。';
  return <div className="pr-source">
    <div className="pr-source-heading"><span className="pr-source-role">{role}</span>{basis.role !== 'local_rule_original' && basis.role !== 'calculation' && <span>{basis.document_name || '相关记录'} · {citationLocationLabel(basis)}</span>}
      {links.map(({url, label}, n) => <a key={`${url}:${n}`} href={url} title={label}>打开原文{links.length > 1 ? `（${n + 1}）` : ''}</a>)}
    </div>
    <p className="pr-source-description">{description}</p>
    {unchecked && !warnings.some(w => w.code === 'literal_quote_unverified' || w.code === 'quote_missing') && <p className="pr-evidence-warning">这段引用文字尚未与原文对应，请打开原文核对。</p>}
    <blockquote>{isRecord && quote && quote === basis.quote ? <RecordExcerpt text={quote} highlighted={!unchecked}/>
      : unchecked ? quote : <mark>{quote || '本项未提供原文摘录，请结合实际来源核对。'}</mark>}</blockquote>
    {warnings.map((w, i) => <Warning key={i} code={w.code}/>)}
  </div>;
}

export function ItemDetail({group, row, report, index, total, onStep}: {
  group: PacketGroup; row: PacketRow; report: CheckItemsReportValue; index: number; total: number; onStep: (delta: number) => void;
}) {
  const [recordIndex, setRecordIndex] = useState(0);
  const labels = useMemo(() => objectHandleLabels(report), [report]);
  const record = row.records[Math.min(recordIndex, row.records.length - 1)], item = record.item;
  const word = packetAuthorWord(item, report);
  const aliases = report.coverage_snapshot?.packet_v2?.answer_contract?.label_aliases || {};
  const authoredWord = !word.corresponding.length && aliases[word.word] === row.category;
  const reasonTitle = row.category === 'manual_required' && !authoredWord ? '为什么需要人工核对' : `为什么${word.word}`;
  const unfinished = row.category === 'not_checked';
  const columns = report.coverage_snapshot?.packet_v2?.fact_preparation as {columns?: unknown[]} | undefined;
  const explanation = unfinishedExplanation(item, columns?.columns?.length !== 0);
  const originals = item.basis.filter(b => b.role === 'object_original');
  const evidence = unfinished ? item.basis : item.basis.filter(b => b.role !== 'object_original');
  const globalWarnings = (item.evidence_warnings || []).filter(w => !w.ref || !item.basis.some(b => w.ref === b.wire_ref || w.ref === b.source_ref))
    .filter(w => !(w.code === 'object_original_basis_missing' && !unfinished && !originals.length));
  return <article className="pr-detail" aria-label="单条详情" data-category={row.category}>
    <p className="pr-muted">{group.name}{record.date ? ` · ${record.date.slice(5)}` : ''}</p>
    <div className="pr-detail-title"><h2>{row.checkLabel}</h2><span className="pr-badge" data-category={row.category}>{word.word}</span></div>
    {word.corresponding.length > 0 && <p className="pr-muted">作者对应词：{word.corresponding.join('、')}；本次未选明具体用词</p>}
    {row.records.length > 1 && <div className="pr-record-switch"><p>这 {row.records.length} 条记录在“{row.checkLabel}”上都判为{row.word}，逐条查看：</p>
      <div>{row.records.map((r, i) => <Button type="button" key={`${r.item.object_id}:${i}`} size="sm" variant="outline" aria-pressed={i === Math.min(recordIndex, row.records.length - 1)} onClick={() => setRecordIndex(i)}>{r.tabLabel}</Button>)}</div>
    </div>}
    {unfinished ? <div className="pr-unfinished">
      <h3>{explanation.title}</h3><p>{explanation.reason}</p><p>{explanation.next}</p><p>这不是需人工的判断结论，也不计为正常。</p>
      {item.origin !== 'host_missing' && (item.raw_answer?.reason || item.reason) && <details><summary>原回答（未采用）</summary><p><MarkedText text={displayProse(item.raw_answer?.reason || item.reason, item, report, labels)}/></p></details>}
    </div> : <>
      <section className="pr-detail-section" aria-label="本条引用的记录原文"><h3>本条引用的记录原文</h3>
        {originals.length ? originals.map((basis, i) => <SourceCard key={i} basis={basis} item={item} report={report}/>)
          : <p className="pr-evidence-warning">这条结论没有引用被检查记录本身的原文，请打开病历核对。</p>}
      </section>
      <section className="pr-detail-section"><h3>{reasonTitle}</h3><p className="pr-preserved"><MarkedText text={displayProse(item.reason, item, report, labels)}/></p></section>
      {item.recommendation?.trim() && <section className="pr-detail-section pr-suggestion"><h3>建议</h3><p className="pr-preserved"><MarkedText text={displayProse(item.recommendation, item, report, labels)}/></p></section>}
    </>}
    {(!unfinished || evidence.length > 0) && <section className="pr-detail-section" aria-label={`依据原文（${evidence.length}）`}><h3>依据原文（{evidence.length}）</h3>
      {evidence.length ? evidence.map((basis, i) => <SourceCard key={i} basis={basis} item={item} report={report}/>) : <p className="pr-muted">这条结论没有引用其他原文。</p>}
    </section>}
    {globalWarnings.map((w, i) => <Warning key={i} code={w.code}/>)}
    {!unfinished && usesGeneralPolicy(item) && <p className="pr-policy">判断标准：通用标准（未设定本院“{item.check_label}”的标准）</p>}
    <ItemReviewControl path={`items/${report.items.indexOf(item)}`} />
    <div className="pr-detail-nav"><Button type="button" variant="outline" size="sm" disabled={index <= 0} onClick={() => onStep(-1)}>↑ 上一条</Button>
      <Button type="button" variant="outline" size="sm" disabled={index >= total - 1} onClick={() => onStep(1)}>下一条 ↓</Button><span>第 {index + 1} / {total} 条</span></div>
  </article>;
}
