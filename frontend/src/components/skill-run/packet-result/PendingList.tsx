import {Button} from '@/components/ui/button';
import type {PacketGroup, PendingCategory} from '../packet-result-model';
import type {CheckItemsReportValue} from '../CheckItemsReport';
import {ItemReviewStatusBadge} from '@/components/result-view/ItemReviews';

export function PendingList({groups, report, selectedKey, filter, filterLabel, onClear, onSelect}: {
  report: Pick<CheckItemsReportValue, 'items'>;
  groups: PacketGroup[]; selectedKey: string | null; filter: PendingCategory | null; filterLabel: string;
  onClear: () => void; onSelect: (key: string) => void;
}) {
  return <nav className="pr-list" aria-label="需要处理的项">
    <div className="pr-list-heading">{filter ? <div className="pr-filter-chip"><span>只看：{filterLabel}</span><Button variant="outline" size="icon" aria-label="清除筛选" onClick={onClear}>×</Button></div> : '按名称列出需要处理的项'}</div>
    {groups.map(group => <section className="pr-group" key={group.key} aria-label={group.name}>
      <div className="pr-group-heading"><h3>{group.name}</h3><span>{group.objectCount} 条记录</span></div>
      {group.dateRange && <p className="pr-group-date">{group.dateRange}</p>}
      {group.rows.map(row => <button type="button" key={row.key} className="pr-row" data-category={row.category} aria-pressed={selectedKey === row.key}
        aria-label={`${group.name} · ${row.checkLabel} · ${row.word}`} onClick={() => onSelect(row.key)}>
        <i className="pr-dot" data-category={row.category}/><span className="pr-row-aspect">{row.checkLabel}</span>
        {row.records.length > 1 ? <span className="pr-row-count">{row.records.length} 条记录</span>
          : group.objectCount > 1 && row.records[0].date ? <span className="pr-row-count">{row.records[0].date.slice(5)}</span> : null}
        <span className="pr-badge" data-category={row.category}>{row.word}</span>
        <ItemReviewStatusBadge paths={row.records.map(record => `items/${report.items.indexOf(record.item)}`)}/>
      </button>)}
      {!filter && group.restCount > 0 && <p className="pr-rest">其余 {group.restCount} 项无需处理</p>}
    </section>)}
  </nav>;
}
