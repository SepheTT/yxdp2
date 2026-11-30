import {useState} from 'react';
import {Button} from '@/components/ui/button';
import {joinAspectNamesForDisplay} from '@/lib/authoring-light';
import type {CheckItemsReportValue} from '../CheckItemsReport';
import {discardedPreparationNotice, packetNotices} from '../packet-result-presentation';

export function NotesLine({report}: {report: CheckItemsReportValue}) {
  const [open, setOpen] = useState(false);
  const notices = packetNotices(report), background = report.preparation_coverage?.background_delivery;
  const preparation = notices.discardedCount > 0 || notices.preparationMessages.length > 0;
  if (!background && !preparation && !notices.generalCount) return null;
  return <div className="pr-notes">
    <div className="pr-notes-line">
      <div className="pr-notes-text">
        {background && <span>{background.all_retained_fallback && background.unread_count === 0 ? '这次没能完成挑选，其他记录已全部参考' : `参考了 ${background.referenced_count} 条其他记录`}</span>}
        {background && background.unread_count > 0 && <span className="text-warning-fg">还有 {background.unread_count} 条其他记录没看完，相关判断未完成</span>}
        {preparation && <span className="text-warning-fg">有整理提醒</span>}
        {notices.generalCount > 0 && <span>有 {notices.generalCount} 项结论没有引用资料或规则原文，是按通常的判断方法得出的，请核对。</span>}
      </div>
      {(background || preparation) && <Button type="button" variant="outline" size="sm" aria-expanded={open}
        onClick={() => setOpen(!open)}>{open ? '收起说明 ▴' : '更多说明 ▾'}</Button>}
    </div>
    {open && <div className="pr-notes-panel">
      {background && <section><h3>参考的记录</h3>
        <p>本次参考了 {background.referenced_count} 条其他记录，另有 {background.not_used_count} 条没用上。</p>
        <div className="pr-background-tables">{[true, false].map(used => <section key={String(used)} aria-label={used ? '本次参考' : '本次没用上'}>
          <h4>{used ? '本次参考' : '本次没用上'}</h4><table><thead><tr><th>名称</th><th>来源</th><th>时间</th><th>简短理由</th></tr></thead>
            <tbody>{background.candidates.filter(r => r.referenced === used).map(r => <tr key={r.row_id}><td>{r.name || '未命名记录'}</td><td>{r.source}</td><td>{r.time.filter(Boolean).join('、')}</td><td>{r.reason}</td></tr>)}</tbody>
          </table>
        </section>)}</div>
      </section>}
      {preparation && <section><h3>整理提醒</h3>
        {notices.discardedCount > 0 && <p>{discardedPreparationNotice(notices.discardedCount)}</p>}
        <p>{notices.preparationAspects.length > 0 ? `涉及方面：${joinAspectNamesForDisplay(notices.preparationAspects)}。` : ''}请结合原文核对。</p>
        {notices.preparationMessages.map(text => <p key={text}>{text}</p>)}
      </section>}
    </div>}
  </div>;
}
