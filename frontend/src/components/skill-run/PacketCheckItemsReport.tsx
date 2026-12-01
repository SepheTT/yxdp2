"use client";

import {useId, useMemo, useState} from 'react';
import {Button} from '@/components/ui/button';
import {MarkedText} from '@/components/result-view/MarkedText';
import {ItemReviewControl, useHasItemReview, useScopeItemReviews} from '@/components/result-view/ItemReviews';
import {useOptionalAuth} from '@/lib/auth-context';
import type {ItemReview} from '@/lib/api';
import type {CheckItemsReportValue, TableSourceOwner} from './CheckItemsReport';
import {buildPacketResultModel, reportSummary, type Finding, type ReportItem, type PacketResultSummary} from './packet-result-model';
import {ItemDetail, reportItemExplanation} from './packet-result/ItemDetail';
import {CalculationObjects} from './packet-result/CalculationObjects';
import {packetLabel, tableCapacityAttention, tableCapacityStop} from './packet-result-presentation';
import {NotesLine} from './packet-result/NotesLine';
import {RuntimeLimitNotice} from './RuntimeLimitNotice';
import {isPlatformResultState} from '@/lib/run-result-status';
import {citationHref, citationLocationLabel, citationTargets} from '@/lib/patient-record-location';

const stateStyles = {
  issue: 'bg-danger-bg text-danger-fg', manual_required: 'bg-warning-bg text-warning-fg',
  not_checked: 'bg-warning-bg text-warning-fg', no_concern: 'text-muted-foreground', not_applicable: 'text-muted-foreground',
};
const stopReasons: Record<string, string> = {
  input_cap: '资料太多，超出一次能处理的量',
  cumulative_input_cap: '本次检查已达到使用限额',
  time_cap: '本次检查时间已用完',
};
type Selection = {itemIndex: number; sourceIndex?: number};
type Model = ReturnType<typeof buildPacketResultModel>;

export function PacketCheckItemsReport({report, inProgress, readOnly, tableSource, packetSummary, authorReferenceId, headerStatus, referenceReasonInAuthor, capacityReasonInAuthor, technicalAccess, countNormal = false}: {
  report: CheckItemsReportValue; inProgress: boolean; readOnly: boolean; tableSource?: TableSourceOwner;
  packetSummary?: PacketResultSummary; authorReferenceId?: string; headerStatus?: string; referenceReasonInAuthor?: boolean;
  capacityReasonInAuthor?: boolean;
  technicalAccess?: boolean;
  countNormal?: boolean;
}) {
  const model = useMemo(() => buildPacketResultModel(report), [report]);
  const summary = packetSummary || reportSummary(report, model, inProgress);
  const manualLabel = packetLabel(report, 'manual_required');
  const pendingLabel = packetLabel(report, 'not_checked');
  const referenceReason = referenceReasonInAuthor ? null : summary.referenceReason;
  const detailHeading = useId();
  const [selection, select] = useState<Selection>();
  const selected = selection && model.entries[selection.itemIndex];
  const current = selected || model.issues[0]?.items[0] || model.manual[0]?.items[0] || model.unfinished[0]
    || model.entries.find(entry => entry.referenceNotes.length);
  const table = !!report.table_review_contract;
  const c = report.completion;
  const coverage = report.result_completion;
  const scopeNote = summary.scopeReview || coverage?.scope_note;
  const completeBeforeStop = coverage?.state === 'complete' && coverage.coverage_known && coverage.pending?.length === 0;
  const stop = c?.stop_reason === 'tool_call_repeated' && completeBeforeStop ? null
    : c?.stop_reason && (stopReasons[c.stop_reason] || '本次已停止，请查看逐项未完成原因');
  const runtimeLimit = coverage?.runtime_limits;
  const capacityStop = tableCapacityStop(report);
  const capacityAttention = tableCapacityAttention(report);
  const causeShownAbove = (explanation: ReturnType<typeof reportItemExplanation>) => !!capacityStop &&
    (explanation.capacity === capacityStop || explanation.capacity === 'budget_exhausted');
  const unfinishedGroups = new Map<string, {explanation: ReturnType<typeof reportItemExplanation>; entries: ReportItem[]}>();
  for (const entry of table ? [] : model.unfinished) {
    const explanation = reportItemExplanation(entry, report);
    const key = explanation.title === '尚未形成可用的检查结果' ? `item-${entry.itemIndex}`
      : JSON.stringify([explanation.title, explanation.reason, explanation.next]);
    const group = unfinishedGroups.get(key) || {explanation, entries: []};
    group.entries.push(entry);
    unfinishedGroups.set(key, group);
  }
  const stopGrouped = !capacityStop && [...unfinishedGroups.values()].some(group => group.explanation.title === stop
    || c.stop_reason === 'time_cap' && group.explanation.title === '检查时间已用完');
  const attention = coverage?.reader_attention?.filter(item => item.text !== coverage.label && item.text !== scopeNote &&
    !(capacityReasonInAuthor && item === capacityAttention) &&
    item.text !== summary.referenceReason && item.sources.some(source => ['coverage_gap', 'runtime_limits', 'stop_reasons', 'evidence'].includes(source))
    && !(stopGrouped && (item.text === runtimeLimit?.message
      || item.text.includes(stop || '\0') || item.text.includes('检查时间已用完') && c.stop_reason === 'time_cap')));
  const limitText = runtimeLimit?.message?.replace(/^停止原因：/, "");
  const hideLimitMessage = !!capacityAttention || (limitText?.startsWith('工具和参数连续重复')
    ? completeBeforeStop || attention?.some(item => item.text === '部分内容没查完，请人工核对。'
        && item.sources.some(source => source === 'runtime_limits' || source === 'stop_reasons'))
    : limitText?.startsWith('一致性复核只查看了部分引用')
      ? attention?.some(item => item.text === '这份结果还有引用需要对照原文核对。' && item.sources.includes('evidence'))
      : stopGrouped);
  const hasProjectedStop = capacityAttention || runtimeLimit?.message || attention?.some(item => item.sources.includes('stop_reasons'));
  const stopNote = !stopGrouped && !hasProjectedStop && stop && `${stop}${table && summary.complete && !c.host_missing_pairs ? '（各项结论已全部提交）' : ''}`;
  const limitMessages = [hideLimitMessage ? undefined : runtimeLimit?.message, ...(runtimeLimit?.info_messages || [])];
  const stopNotes = [...new Set([...(attention?.map(item => item === capacityAttention
    ? item.text.replace(`还有 ${model.unfinishedCount} 项待处理。`, '') : item.text) || []), stopNote]
    .filter((note): note is string => typeof note === 'string' && !!note && !limitMessages.includes(note)))];
  const heading = [!(headerStatus && isPlatformResultState(summary.heading)) && summary.heading,
    summary.authorReferenceReview && '报告中有内容未核实'].filter(Boolean).join('，');
  return <div className="pr-report min-w-0 break-words" data-testid={model.layered ? 'packet-check-items-report' : 'patient-record-report'}>
    <style>{reportStyles}</style>
    <div className="pr-columns">
      <div className="min-w-0 space-y-5">
        <section className="space-y-1">
          {heading && <h2 className={`text-xl font-semibold ${model.issues.length ? 'text-danger-fg' : model.manual.length || model.unfinishedCount ? 'text-warning-fg' : ''}`}>{heading}</h2>}
          {!headerStatus && summary.detailNote && <p className="text-sm text-muted-foreground">{summary.detailNote}</p>}
          {(referenceReason || authorReferenceId) && <p className="text-sm text-warning-fg">
            {referenceReason}
            {authorReferenceId && <> <a className="text-primary underline" href={`#${authorReferenceId}`}>查看报告中未核实的内容</a></>}
          </p>}
          <p className="text-sm text-muted-foreground">
            <strong>检查范围</strong>　{model.objects.length} 个对象，{model.aspects.length} 个方面
            {model.unfinishedCount ? `，${model.unfinishedCount} 项未完成`
              : coverage?.state === 'incomplete' ? headerStatus ? '' : '，本次检查未完成'
                : summary.complete && !summary.empty && !summary.excluded ? '，全部已检查' : ''}
          </p>
          {countNormal && <p className="text-sm text-muted-foreground">
            {packetLabel(report, 'no_concern')} {model.entries.filter(entry => entry.category === 'no_concern').length} 项
          </p>}
          {scopeNote && <p className="text-sm text-muted-foreground">{scopeNote}</p>}
          <RuntimeLimitNotice simple value={runtimeLimit} hideMessage={hideLimitMessage}/>
          {stopNotes.map(note => <p key={note} className="text-sm text-muted-foreground">{note}</p>)}
          {report.object_scope && <section aria-label="范围核对汇总" className="text-sm text-muted-foreground">
            {report.overall_verdict && !(headerStatus && isPlatformResultState(report.overall_verdict)) && <p>{report.overall_verdict}</p>}
            <p>范围外对象 {report.object_scope.excluded_objects} 个 · 范围已核对 {c.scope_checked_pairs ?? 0} 项 · 检查已执行 {c.assessed_pairs ?? 0} 项</p>
          </section>}
          {model.layered && <NotesLine report={report}/>}
        </section>
        {report.calculation_segments && <details className="space-y-2">
          <summary className="cursor-pointer font-medium">查看分段和逐日计算</summary>
          <CalculationObjects {...report.calculation_segments}/>
        </details>}
        {!!model.objects.length && <CoverageMatrix model={model} current={current} detailHeading={detailHeading} select={select} countNormal={countNormal}/>}
        <FindingSection title="存在问题" groups={model.issues} readOnly={readOnly} select={select} table={table}/>
        <FindingSection title={manualLabel} groups={model.manual} readOnly={readOnly} select={select} table={table}/>
        {model.scopeUnconfirmed.length > 0 && <ScopeReviewSection rows={model.scopeUnconfirmed}
          encounter={report.encounter_ref?.encounter_id} readOnly={readOnly}/>}
        {report.preparation_coverage?.target_selection?.schema_version === 'target-selection/v1'
          && !!report.preparation_coverage.target_selection.counts?.unknown && <p className="text-sm text-muted-foreground">
            这份历史结果采用当时的检查范围口径，逐项结果按原记录显示。
          </p>}
        {!table && model.unfinishedCount > 0 && <section aria-label={pendingLabel + '的检查'}>
          <h3 className="mb-2 font-semibold">{pendingLabel}的检查</h3>
          <ul className="space-y-2 text-sm">
            {[...unfinishedGroups.values()].map(({explanation, entries}) => <li key={entries[0].itemIndex}>
              {!causeShownAbove(explanation) && <p>{entries.length > 1 ? `${entries.length} 项${pendingLabel} · ` : ''}{explanation.title}</p>}
              {entries.map(entry => <button type="button" key={entry.itemIndex} className="block text-primary underline"
                onClick={() => select({itemIndex: entry.itemIndex})}>
                {table && entry.object.rowLabel ? entry.object.rowLabel : `${entry.object.name} · ${entry.object.label}`} · {entry.aspect.label}
                {causeShownAbove(explanation) && ' · ' + pendingLabel}
              </button>)}
            </li>)}
          </ul>
        </section>}
        {model.unfinishedCount > model.unfinished.length && <p className="text-sm text-muted-foreground">
          还有 {model.unfinishedCount - model.unfinished.length} 项没有保存的检查结果。{model.objects
            .some(object => (model.rows.get(object.id)?.size ?? 0) < model.aspects.length) && '对应记录可在表格中查看。'}
        </p>}
      </div>
      <ItemDetail entry={current} report={report} sourceIndex={selected ? selection?.sourceIndex : undefined}
        headingId={detailHeading} tableSource={tableSource} expanded={!!selected} technicalAccess={technicalAccess}
        causeShownAbove={current?.category === 'not_checked' && causeShownAbove(reportItemExplanation(current, report))}/>
    </div>
  </div>;
}

type ScopeRow = Model['scopeUnconfirmed'][number];

function ScopeReviewSection({rows, encounter, readOnly}: {rows: ScopeRow[]; encounter?: string; readOnly: boolean}) {
  const scopeReviews = useScopeItemReviews();
  const role = useOptionalAuth()?.user?.role;
  const remaining = new Map(rows.map(row => [row.id, row]));
  const groups = (readOnly ? [] : scopeReviews).flatMap(review => {
    const records = review.scope.rows.flatMap(id => {
      const row = remaining.get(id);
      remaining.delete(id);
      return row ? [row] : [];
    });
    return records.length ? [{review, records}] : [];
  });
  return <section aria-label="范围未能确认" className="space-y-2">
    <h3 className="font-semibold">范围未能确认</h3>
    <p className="text-sm text-muted-foreground">请人工核对下列 {rows.length} 条原始记录是否属于检查范围。</p>
    <ul className="space-y-2 text-sm">
      {groups.map(({review, records}) => <li key={review.path} className="space-y-1 rounded-md border p-2">
        <h4 className="font-medium">{review.title}</h4>
        {records.length > 1 ? <>{review.reason && <p>{review.reason}</p>}<details>
          <summary className="cursor-pointer text-muted-foreground">查看 {records.length} 条原始记录</summary>
          <div className="space-y-2 pt-2">{records.map(row => <ScopeRecord key={row.id} row={row} encounter={encounter}/>)}</div>
        </details></> : <ScopeRecord row={records[0]} encounter={encounter}/>}
        <ScopeLibraryEntry scope={review.scope} role={role}/>
        <ItemReviewControl compact path={review.path}/>
      </li>)}
      {[...remaining.values()].map(row => <li key={row.id} className="rounded-md border p-2">
        <p className="font-medium">{row.name}</p><ScopeRecord row={row} encounter={encounter}/>
      </li>)}
    </ul>
  </section>;
}

function ScopeLibraryEntry({scope, role}: {scope: NonNullable<ItemReview['scope']>; role?: string}) {
  const {action, search} = scope;
  if (!action || !search) return null;
  const allowed = role === 'admin' || role === 'member' && action !== 'confirm';
  if (!allowed) return <p className="text-muted-foreground">请联系管理员在说明书库处理</p>;
  const query = new URLSearchParams({label_action:action, q:search});
  const label = {upload:'上传说明书', confirm:'去确认对应说明书', search:'去说明书库核对'}[action];
  return <a className="text-primary underline" href={`/library?${query}`} target="_blank" rel="noreferrer">{label}</a>;
}

function ScopeRecord({row, encounter}: {row: ScopeRow; encounter?: string}) {
  return <div>
    {row.label && <p>{row.label}</p>}
    {row.original && row.original !== row.name && <p className="whitespace-pre-wrap">{row.original}</p>}
    <p>{row.reason}</p>
    {row.sources.map((source, index) => {
      const [target] = citationTargets(source);
      const label = citationLocationLabel(source);
      return <p key={index}>{target && encounter
        ? <a className="text-primary underline" href={citationHref(encounter, target)} target="_blank" rel="noreferrer">{label} · 查看原文</a>
        : label}</p>;
    })}
  </div>;
}

function countOnly(entry: ReportItem) {
  return !entry.referenceNotes.length && (entry.category === 'no_concern' || entry.category === 'not_applicable');
}

function CoverageMatrix({model, current, detailHeading, select, countNormal}: {
  model: Model; current?: ReportItem; detailHeading: string; select: (selection: Selection) => void; countNormal: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const quiet = countNormal || model.objects.length > 12 ? model.objects.filter(object => {
    const cells = model.rows.get(object.id);
    return cells?.size === model.aspects.length && [...cells.values()].every(countOnly);
  }) : [];
  const quietIds = new Set(quiet.map(object => object.id));
  return <section>
    <h3 className="mb-2 font-semibold">本次检查的对象</h3>
    <div className="overflow-auto rounded-md border border-faint">
      <table aria-label="本次检查的对象" className="pr-matrix w-full border-separate border-spacing-0 text-sm">
        <thead><tr><th scope="col">对象</th>
          {model.aspects.map(aspect => <th key={aspect.id} scope="col">{aspect.label}</th>)}
        </tr></thead>
        <tbody>{model.objects.map(object => (!quietIds.has(object.id) || !countNormal && expanded) && <tr key={object.id}>
          <th scope="row">{object.name}<span className="block text-xs font-normal text-muted-foreground">{object.label}</span></th>
          {model.aspects.map(aspect => {
            const entry = model.rows.get(object.id)?.get(aspect.id);
            if (!entry) return <td key={aspect.id}><span className="text-xs text-muted-foreground">没有结果</span></td>;
            const label = entry.conclusionWord;
            const referenceReview = entry.referenceNotes.length > 0;
            return <td key={aspect.id}>{countNormal && countOnly(entry)
              ? <span className="text-xs text-muted-foreground">{label}</span>
              : <button type="button"
              className={`whitespace-nowrap rounded-md px-2 py-1 text-xs hover:underline ${stateStyles[entry.category]}`}
              aria-label={`${object.name}，${object.label}，${aspect.label}，${label}${referenceReview ? '，参考资料待核对' : ''}`}
              aria-describedby={detailHeading} aria-pressed={current?.itemIndex === entry.itemIndex}
              onClick={() => select({itemIndex: entry.itemIndex})}>{label}
              {referenceReview && <span className="ml-1 text-warning-fg">参考资料待核对</span>}
            </button>}</td>;
          })}
        </tr>)}</tbody>
      </table>
    </div>
    {countNormal && quiet.length > 0 && <p className="mt-2 text-sm text-muted-foreground">
      另有 {quiet.length} 个对象的检查结论已计入汇总。
    </p>}
    {!countNormal && quiet.length > 0 && <Button type="button" variant="outline" size="sm" className="mt-2"
      aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? '收起' : '展开'}其余 {quiet.length} 个对象
    </Button>}
  </section>;
}

function FindingSection({title, groups, readOnly, select, table}: {
  title: string; groups: Finding[]; readOnly: boolean; select: (selection: Selection) => void; table: boolean;
}) {
  if (!groups.length) return null;
  return <section aria-label={title}>
    <h3 className="mb-2 font-semibold">{title}</h3>
    <ol className="space-y-3">{groups.map((group, index) =>
      <li key={group.items[0].itemIndex} className="space-y-1.5 border-t border-faint pt-3 text-sm">
        {!table && <h4 className="font-semibold">{index + 1}. {group.aspect.label} · {group.name}</h4>}
        {group.items.map(entry => <div key={entry.itemIndex} className="space-y-1">
          {table ? <><h4 className="font-semibold">{entry.object.rowLabel || entry.object.name} · {entry.aspect.label}</h4>
            {entry.reason && <p className="whitespace-pre-wrap"><MarkedText text={entry.reason}/></p>}
          </> : <p className="whitespace-pre-wrap"><span className="font-medium">{entry.object.label}</span>
            {entry.reason && <> · <MarkedText text={entry.reason}/></>}</p>}
          {(entry.category === 'manual_required' || entry.item.evidence_warnings?.length
            || entry.item.rejected_citations?.length) ? <button type="button" className="text-xs text-warning-fg underline"
              onClick={() => select({itemIndex: entry.itemIndex})}>
                {entry.category === 'manual_required' ? entry.conclusionWord : '出处待核'}
              </button> : null}
          {entry.reviewReasons.some(reason => reason !== entry.reason) && <p className="whitespace-pre-wrap text-muted-foreground">
            <strong>转人工原因 </strong><MarkedText text={entry.reviewReasons.filter(reason => reason !== entry.reason).join('；')}/>
          </p>}
          <div className="flex flex-wrap gap-1.5">
            {entry.item.basis.map((basis, sourceIndex) =>
              <button key={`${basis.source_ref}:${sourceIndex}`} type="button"
                className="rounded bg-secondary px-2 py-0.5 text-left text-xs text-primary hover:underline"
                onClick={() => select({itemIndex: entry.itemIndex, sourceIndex})}>
                {entry.sourceLabels[sourceIndex]}
              </button>)}
          </div>
        </div>)}
        {group.recommendation && <p className="whitespace-pre-wrap"><strong>建议 </strong><MarkedText text={group.recommendation}/></p>}
        {!readOnly && <FindingReviews group={group}/>}
      </li>)}</ol>
  </section>;
}

function FindingReviews({group}: {group: Finding}) {
  const paths = group.items.map(entry => `items/${entry.itemIndex}`);
  const hasReview = useHasItemReview(paths);
  if (!hasReview) return null;
  const controls = group.items.map((entry, index) =>
    <ItemReviewControl compact key={entry.itemIndex} path={paths[index]} label={group.items.length > 1 ? entry.object.label : undefined}/>);
  return group.items.length <= 3 ? <div>{controls}</div> : <details>
    <summary className="cursor-pointer text-muted-foreground">逐条复核（{group.items.length} 条记录）</summary>
    {controls}
  </details>;
}

const reportStyles = `
.pr-report{container-type:inline-size}
.pr-report .pr-columns{display:grid;align-items:start;grid-template-columns:minmax(0,1fr) minmax(260px,30%);gap:20px}
.pr-report .pr-detail{position:sticky;top:0;max-height:calc(100dvh - 8rem);overflow:auto;padding-left:14px;border-left:1px solid var(--border)}
.pr-report .pr-matrix th,.pr-report .pr-matrix td{padding:8px;border-bottom:1px solid var(--border);text-align:center}
.pr-report .pr-matrix th:first-child{position:sticky;left:0;min-width:132px;text-align:left;background:var(--surface)}
.pr-report .pr-matrix thead{background:var(--secondary)}
.pr-report .pr-matrix tr:last-child td,.pr-report .pr-matrix tbody tr:last-child th{border-bottom:0}
.pr-report button:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.pr-report button[aria-pressed=true]{outline:1px solid var(--ring)}
.pr-notes{font-size:13px}.pr-notes-line,.pr-notes-text{display:flex;align-items:center;flex-wrap:wrap;gap:8px}
.pr-notes-panel,.pr-background-tables{display:grid;gap:10px}.pr-background-tables{overflow:auto}
@container(max-width:880px){.pr-report .pr-columns{grid-template-columns:minmax(0,1fr)}.pr-report .pr-detail{position:static;max-height:none;border-left:0;padding-left:0}}
`;
