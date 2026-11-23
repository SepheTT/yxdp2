"use client";
import {useEffect, useMemo, useRef, useState} from 'react';
import type {CheckItemsReportValue} from './CheckItemsReport';
import {buildPacketResultModel, filterRows, type PendingCategory} from './packet-result-model';
import {packetLabels} from './packet-result-presentation';
import {Overview} from './packet-result/Overview';
import {NotesLine} from './packet-result/NotesLine';
import {PendingList} from './packet-result/PendingList';
import {ItemDetail} from './packet-result/ItemDetail';
import {CheckedRecords} from './packet-result/CheckedRecords';

export function PacketCheckItemsReport({report, inProgress = false}: {report: CheckItemsReportValue; inProgress?: boolean}) {
  const root = useRef<HTMLDivElement>(null);
  const [filter, setFilter] = useState<PendingCategory | null>(null);
  const [selection, setSelection] = useState<string | null>(null);
  const model = useMemo(() => buildPacketResultModel(report), [report]);
  const groups = filterRows(model, filter), rows = groups.flatMap(group => group.rows.map(row => ({group, row})));
  const selected = rows.find(entry => entry.row.key === selection) || rows[0];
  const selectedKey = selected?.row.key || null;
  useEffect(() => { if (selection !== selectedKey) setSelection(selectedKey); }, [selection, selectedKey]);
  const index = rows.findIndex(entry => entry.row.key === selectedKey);
  function step(delta: number) {
    const next = rows[index + delta];
    if (next) {
      if (document.activeElement?.closest('.pr-detail')) root.current?.focus({preventScroll: true});
      setSelection(next.row.key);
    }
  }
  const zero = report.completion.expected_pairs === 0;
  const excluded = !zero && model.counts.not_applicable === report.completion.expected_pairs;
  const clear = report.completion.status === 'complete'
    && (!report.result_completion || report.result_completion.state === 'complete')
    && !model.pending && !model.counts.not_checked;
  const aliases = report.coverage_snapshot?.packet_v2?.answer_contract?.label_aliases || {};
  const filterWords = Object.keys(aliases).filter(word => aliases[word] === filter);
  const filterLabel = filter ? filter !== 'not_checked' && filterWords.length === 1 ? filterWords[0] : packetLabels[filter] : '';
  return <div ref={root} className="pr-report" data-testid="packet-check-items-report" tabIndex={0} onKeyDown={event => {
    if (!event.currentTarget.contains(document.activeElement) || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if ((event.target as HTMLElement).closest('input,textarea,select,[contenteditable="true"]')) return;
    if (event.key === 'ArrowUp' || event.key === 'ArrowDown') { event.preventDefault(); step(event.key === 'ArrowUp' ? -1 : 1); }
  }}>
    <style>{packetReportStyles}</style>
    <Overview model={model} report={report} filter={filter} onFilter={category => setFilter(current => current === category ? null : category)} inProgress={inProgress}/>
    <NotesLine report={report}/>
    {zero || excluded ? <section className="pr-empty"><h3>{zero ? '没有可展示的检查结果' : '这次没有继续判断的项目'}</h3>
      <p>{zero ? '可以更换一份病历试跑，或返回修改检查对象。没有符合的记录，不等于全部正常。' : '这些记录按已确认范围不需继续检查；不等于它们全部正常。'}</p>
    </section> : clear ? <section className="pr-empty">
      {!inProgress && <><div className="pr-empty-check" aria-hidden="true">✓</div><h3>这份记录没有需要处理的项目</h3></>}
      <p>共检查 {model.total} 项：未见问题 {model.counts.no_concern} · 不涉及 {model.counts.not_applicable}</p>
    </section> : <div className="pr-columns">
      <PendingList groups={groups} report={report} selectedKey={selectedKey} filter={filter} filterLabel={filterLabel} onClear={() => setFilter(null)} onSelect={setSelection}/>
      {selected ? <ItemDetail key={selected.row.key} group={selected.group} row={selected.row} report={report} index={index} total={rows.length} onStep={step}/>
        : <div className="pr-empty"><h3>这一类暂时没有结果</h3><p>可以切换其他类别查看；正常项只在上方计数。</p></div>}
    </div>}
    {!inProgress && <CheckedRecords report={report}/>}
  </div>;
}

const packetReportStyles = `
.pr-report{display:grid;gap:20px;min-width:0;max-width:100%;color:#0F1C2E;font-size:14px;line-height:1.6;overflow-wrap:anywhere}
.pr-report *{box-sizing:border-box;min-width:0}.pr-report:focus-visible{outline:2px solid #1B5FE0;outline-offset:4px}
.pr-report h2{font-size:18px;font-weight:650}.pr-report h3{font-size:15px;font-weight:600}.pr-report h4{font-weight:600}.pr-report p+p{margin-top:8px}
.pr-report button:focus-visible,.pr-report a:focus-visible{outline:2px solid #1B5FE0;outline-offset:2px}
.pr-report .pr-muted{color:#5A6B82;font-size:13px}.pr-report .pr-amber{color:#B45309}.pr-report .pr-green{color:#15803D}
.pr-overview{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.6fr);gap:28px;align-items:center;padding:20px 0}
.pr-report .pr-headline h2{font-size:24px}.pr-subcounts{display:flex;flex-wrap:wrap;gap:16px;color:#5A6B82;font-size:13px;margin-top:6px}
.pr-subcounts span{display:inline-flex;align-items:center;gap:6px}.pr-report .pr-unfinished-note{display:inline-block;padding:3px 9px;border-radius:6px;background:#FFFBEB;color:#B45309;font-size:13px}
.pr-composition-title{color:#5A6B82;font-size:13px;margin-bottom:16px}.pr-brackets{display:flex;gap:3px;font-size:12px;margin-bottom:8px;color:#B45309}
.pr-brackets>div{border:1px solid #D3E0EE;border-top:0;text-align:center;padding:0 2px 4px}.pr-bar{display:flex;height:16px;overflow:hidden;border-radius:5px;background:#F4F8FE}
.pr-bar>*{display:block;flex-shrink:0;border:0;padding:0}.pr-bar button{cursor:pointer}.pr-bar button:hover{filter:brightness(.9)}.pr-bar button[aria-pressed=true]{box-shadow:inset 0 0 0 2px #0F1C2E}
.pr-dot{display:inline-block;flex:none;width:8px;height:8px;border-radius:50%;background:#CBD5E1}
.pr-dot[data-category=issue],.pr-bar [data-category=issue]{background:#DC2626}.pr-dot[data-category=manual_required],.pr-bar [data-category=manual_required]{background:#F59E0B}
.pr-dot[data-category=not_checked],.pr-bar [data-category=not_checked]{background:repeating-linear-gradient(135deg,#CBD5E1 0,#CBD5E1 3px,#F3F4F6 3px,#F3F4F6 6px)}
.pr-dot[data-category=no_concern],.pr-bar [data-category=no_concern]{background:#8CC8A3}.pr-bar [data-category=not_applicable]{background:#CBD5E1}
.pr-legend{display:flex;gap:8px 14px;flex-wrap:wrap;margin-top:10px;color:#5A6B82;font-size:12px}.pr-legend>*{display:inline-flex;gap:5px;align-items:center}.pr-legend button{padding:1px 3px;border-radius:4px}.pr-legend button:hover,.pr-legend [aria-pressed=true]{background:#EAF1FE;color:#1B5FE0}
.pr-notes{border-top:1px solid #D3E0EE;border-bottom:1px solid #D3E0EE;font-size:13px;color:#5A6B82}.pr-notes-line{display:flex;gap:16px;align-items:center;padding:12px 0}.pr-notes-line>button{flex-shrink:0;margin-left:auto}
.pr-notes-text{display:flex;flex-wrap:wrap;gap:4px 0}.pr-notes-text>span+span:before{content:'·';padding:0 8px;color:#5A6B82}.pr-notes-panel{display:grid;gap:20px;padding:16px 20px 20px;background:#F4F8FE}.pr-notes-panel h3{color:#0F1C2E;margin-bottom:8px}
.pr-background-tables{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px;margin-top:12px}.pr-background-tables table{table-layout:fixed;border-collapse:collapse;width:100%;font-size:12px}.pr-background-tables th,.pr-background-tables td{text-align:left;vertical-align:top;padding:8px 6px;border-bottom:1px solid #D3E0EE}
.pr-columns{display:grid;grid-template-columns:minmax(0,min(400px,36%)) minmax(0,1fr);gap:0;align-items:start;border:1px solid #D3E0EE;border-radius:10px;background:#fff}
.pr-list{background:#F4F8FE;border-radius:10px 0 0 10px;padding-bottom:12px}.pr-list-heading{padding:14px 20px;border-bottom:1px solid #D3E0EE;color:#5A6B82;font-size:13px}.pr-filter-chip{display:flex;align-items:center;gap:6px;color:#1B5FE0}.pr-filter-chip button{width:24px;height:24px}
.pr-group{padding:16px 0 8px}.pr-group+.pr-group{border-top:1px solid #D3E0EE}.pr-group-heading{display:flex;align-items:baseline;gap:10px;padding:0 20px}.pr-group-heading h3{flex:1}.pr-group-heading>span{flex-shrink:0;font-size:12px;color:#5A6B82}.pr-group-date{padding:0 20px;margin:2px 0 10px;color:#5A6B82;font-size:12px}
.pr-row{display:flex;flex-wrap:wrap;align-items:center;text-align:left;gap:8px;width:100%;padding:12px 18px;border-left:3px solid transparent;background:transparent;cursor:pointer}.pr-row:hover{background:#EAF1FE}.pr-row[aria-pressed=true]{border-left-color:#1B5FE0;background:#EAF1FE}.pr-row-aspect{flex:1;font-weight:600}.pr-row-count{font-size:12px;color:#5A6B82}
.pr-badge{display:inline-block;border-radius:5px;padding:2px 7px;font-size:12px;line-height:1.6;font-weight:500;background:#FFF7E8;color:#B45309}.pr-badge[data-category=issue]{background:#FEF2F2;color:#B91C1C}.pr-badge[data-category=not_checked]{background:#F3F4F6;color:#B45309}.pr-rest{padding:10px 20px 0;color:#5A6B82;font-size:12px}
.pr-detail{position:sticky;top:0;align-self:start;max-height:calc(100dvh - 8rem);overflow-y:auto;padding:24px 28px;border-left:1px solid #D3E0EE;border-radius:0 10px 10px 0;background:#fff;scrollbar-gutter:stable}
.pr-detail-title{display:flex;align-items:center;gap:10px;margin:4px 0 16px}.pr-detail-title h2{flex:1}.pr-detail-title .pr-badge{font-size:13px}.pr-record-switch{padding:12px 16px;background:#F4F8FE;border:1px solid #D3E0EE;border-radius:8px;font-size:13px;margin:16px 0}.pr-record-switch>div{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}.pr-record-switch button[aria-pressed=true]{color:#1B5FE0;border-color:#1B5FE0;background:#EAF1FE}
.pr-detail-section{margin-top:22px}.pr-detail-section h3{margin-bottom:10px}.pr-preserved{white-space:pre-wrap}.pr-source{padding:12px 14px;border:1px solid #D3E0EE;border-radius:8px;margin-top:10px}.pr-source-heading{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:12px;color:#5A6B82}.pr-source-heading a{color:#1B5FE0;margin-left:auto;text-decoration:underline}.pr-source-role{background:#E7EFFA;border-radius:4px;color:#0F1C2E;padding:1px 6px}.pr-report .pr-source-description{color:#5A6B82;font-size:12px;margin-top:8px}.pr-source blockquote{white-space:pre-wrap;margin-top:10px;line-height:1.8}.pr-source mark{background:#FEF3C7;color:#0F1C2E;box-decoration-break:clone}.pr-evidence-warning{padding:8px 10px;margin-top:10px;border-radius:6px;background:#FFFBEB;color:#B45309;font-size:13px}.pr-suggestion{padding:12px 16px;background:#F4F8FE;border-radius:8px}.pr-policy{border-top:1px solid #D3E0EE;padding-top:12px;margin-top:20px;font-size:12px;color:#5A6B82}
.pr-unfinished{padding:16px;background:#F3F4F6;border-radius:8px;margin-top:20px}.pr-unfinished p{margin-top:8px}.pr-unfinished details{margin-top:12px}.pr-unfinished summary{cursor:pointer}.pr-unfinished details p{white-space:pre-wrap}
.pr-detail-nav{display:flex;align-items:center;flex-wrap:wrap;gap:8px;border-top:1px solid #D3E0EE;padding-top:16px;margin-top:24px}.pr-detail-nav>span{font-size:12px;color:#5A6B82;margin-left:auto}
.pr-empty{text-align:center;padding:36px 24px;background:#F4F8FE;border-radius:10px}.pr-empty p{color:#5A6B82;font-size:13px;margin-top:8px}.pr-empty-check{font-size:28px;color:#15803D;margin-bottom:10px}
`;
