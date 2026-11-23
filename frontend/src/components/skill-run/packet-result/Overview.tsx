import type {CheckItemsReportValue} from '../CheckItemsReport';
import type {PacketResultModel, PendingCategory} from '../packet-result-model';
import {packetLabels, type PacketCategory} from '../packet-result-presentation';

const categories: PacketCategory[] = ['issue', 'manual_required', 'not_checked', 'no_concern', 'not_applicable'];
export function Overview({model, report, filter, onFilter, inProgress}: {
  model: PacketResultModel; report: CheckItemsReportValue; filter: PendingCategory | null;
  onFilter: (category: PendingCategory) => void; inProgress: boolean;
}) {
  const {counts, pending, total} = model;
  const unfinished = counts.not_checked, rest = counts.no_concern + counts.not_applicable;
  const zero = report.completion.expected_pairs === 0;
  const excluded = !zero && counts.not_applicable === report.completion.expected_pairs;
  const aliases = report.coverage_snapshot?.packet_v2?.answer_contract?.label_aliases || {};
  const label = (category: PacketCategory) => {
    const words = Object.keys(aliases).filter(word => aliases[word] === category);
    return category !== 'not_checked' && category !== 'not_applicable' && words.length === 1 ? words[0] : packetLabels[category];
  };
  const complete = report.completion.status === 'complete'
    && (!report.result_completion || report.result_completion.state === 'complete');
  const heading = inProgress ? '正在检查' : zero ? '本次没有符合所选范围的记录'
    : excluded ? '按已确认范围，本次没有需要继续检查的项目' : pending ? `需要处理 ${pending} 项`
      : unfinished ? unfinished === total ? '本次检查没有完成' : `有 ${unfinished} 项未完成` : complete ? '未见需要处理的问题' : '检查范围待核对';
  const clear = complete && !inProgress && !zero && !excluded && !pending && !unfinished;
  const width = (n: number) => `${total ? n / total * 100 : 0}%`;
  return <section className="pr-overview" aria-label="检查概览">
    <div className="pr-headline">
      <h2 className={unfinished && !pending && !inProgress ? 'pr-amber' : clear ? 'pr-green' : ''}>{heading}</h2>
      {pending > 0 && <p className="pr-subcounts">{counts.issue > 0 && <span><i className="pr-dot" data-category="issue"/>{label('issue')} {counts.issue}</span>}{counts.manual_required > 0 && <span><i className="pr-dot" data-category="manual_required"/>{counts.manual_required} 项结果需人工复核</span>}</p>}
      {unfinished > 0 && (pending > 0 ? <p className="pr-unfinished-note">另有 {unfinished} 项未完成，不算正常</p> : <p className="pr-muted">未完成的项不算正常</p>)}
      {clear && <p className="pr-muted">检查已完成</p>}
    </div>
    <div className="pr-composition" aria-label="结果构成">
      <p className="pr-composition-title">共检查 {total} 项（{model.objectCount} 条记录 × {model.checkCount} 个方面）</p>
      <div className="pr-brackets">
        {pending + unfinished > 0 && <div style={{width: width(pending + unfinished)}}>需要处理 {pending}{unfinished > 0 ? ` · 未完成 ${unfinished}` : ''}</div>}
        {rest > 0 && <div className="pr-muted" style={{width: width(rest)}}>无需处理 {rest}</div>}
      </div>
      <div className="pr-bar">{categories.filter(c => counts[c] > 0).map(category => {
        const interactive = category === 'issue' || category === 'manual_required' || category === 'not_checked';
        const props = {'data-category': category, style: {width: width(counts[category])}};
        return interactive ? <button key={category} type="button" {...props} aria-label={`只看${label(category)} ${counts[category]} 项`} aria-pressed={filter === category} onClick={() => onFilter(category)}/>
          : <span key={category} {...props} title={`${label(category)} ${counts[category]} 项（只计数量）`}/>;
      })}</div>
      <div className="pr-legend">{categories.filter(c => counts[c] > 0).map(category => {
        const content = <><i className="pr-dot" data-category={category}/>{label(category)} {counts[category]}</>;
        return category === 'issue' || category === 'manual_required' || category === 'not_checked'
          ? <button type="button" key={category} aria-pressed={filter === category} onClick={() => onFilter(category)}>{content}</button>
          : <span key={category} title="只计数量">{content}</span>;
      })}</div>
    </div>
  </section>;
}
