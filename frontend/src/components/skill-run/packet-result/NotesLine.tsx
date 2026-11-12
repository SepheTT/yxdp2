import {useState} from 'react';
import {Button} from '@/components/ui/button';
import type {CheckItemsReportValue} from '../CheckItemsReport';
import {packetNotices} from '../packet-result-presentation';

export function NotesLine({report}: {report: CheckItemsReportValue}) {
  const [open, setOpen] = useState(false);
  const notices = packetNotices(report), background = report.preparation_coverage?.background_delivery;
  const preparation = notices.discardedCount > 0 || notices.preparationMessages.length > 0;
  return <div className="pr-notes">
    <div className="pr-notes-line">
      <div className="pr-notes-text">
        {notices.generalCount > 0 && <span>{notices.generalAspects.join('、')} 按通用标准判断（未设定本院标准）</span>}
        {background && <span>{background.all_retained_fallback && background.unread_count === 0 ? '这次没能完成挑选，其他记录已全部参考' : `参考了 ${background.referenced_count} 条其他记录`}</span>}
        {background && background.unread_count > 0 && <span className="pr-amber">还有 {background.unread_count} 条其他记录没看完，相关判断未完成</span>}
        {preparation && <span className="pr-amber">有整理提醒</span>}
        <span>结果需人工复核</span>
      </div>
      <Button type="button" variant="outline" size="sm" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? '收起说明 ▴' : '更多说明 ▾'}</Button>
    </div>
    {open && <div className="pr-notes-panel">
      <section><h3>判断标准</h3>{notices.generalCount > 0 ? <>
        <p>有 {notices.generalCount} 项按通用标准判断（未设定本院标准）。</p><p>涉及方面：{notices.generalAspects.join('、')}。</p>
        {notices.generalNormalCount > 0 && <p>其中包括只计数量的正常项；提醒在这里保留。</p>}
        <p>仅对实际采用通用标准的已完成项标注。</p>
      </> : <p>本次没有按通用标准判断的项目。</p>}</section>
      {background && <section><h3>参考的记录</h3>
        <p>本次参考了 {background.referenced_count} 条其他记录，另有 {background.not_used_count} 条没用上。</p>
        <div className="pr-background-tables">{[true, false].map(used => <section key={String(used)} aria-label={used ? '本次参考' : '本次没用上'}>
          <h4>{used ? '本次参考' : '本次没用上'}</h4><table><thead><tr><th>名称</th><th>来源</th><th>时间</th><th>简短理由</th></tr></thead>
            <tbody>{background.candidates.filter(r => r.referenced === used).map(r => <tr key={r.row_id}><td>{r.name || '未命名记录'}</td><td>{r.source}</td><td>{r.time.filter(Boolean).join('、')}</td><td>{r.reason}</td></tr>)}</tbody>
          </table>
        </section>)}</div>
      </section>}
      {preparation && <section><h3>整理提醒</h3>
        {notices.discardedCount > 0 && <><p>整理提醒：有 {notices.discardedCount} 条要点找不回原文，已丢弃。</p><p>整理时有 {notices.discardedCount} 条要点无法对应到原文，已忽略。这不代表原文没有相关记载。</p></>}
        <p>{notices.preparationAspects.length > 0 ? `涉及方面：${notices.preparationAspects.join('、')}。` : ''}数量已按要点去重，正常项涉及的提醒也保留。请结合原文核对。</p>
        {notices.preparationMessages.map(text => <p key={text}>{text}</p>)}
      </section>}
      <section><h3>关于结果</h3><p>正常和不涉及的项只计数量，不逐条列出；未完成的项单独标出，不算正常。</p></section>
    </div>}
  </div>;
}
