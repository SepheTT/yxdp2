"use client";
import {useState} from 'react';
import {Button} from '@/components/ui/button';
import {Dialog,DialogContent,DialogDescription,DialogFooter,DialogHeader,DialogTitle} from '@/components/ui/dialog';
import {ReportSources} from './ReportSources';
import {citationLocationLabel} from '@/lib/patient-record-location';
import {UnfinishedCheckItems} from './UnfinishedCheckItems';
import {MarkedText} from '@/components/result-view/MarkedText';
import type {CheckItem,CheckItemsReportValue} from './CheckItemsReport';
import {packetAuthorWord,packetCategory,packetLabels,packetNotices,usesGeneralPolicy,type PacketCategory} from './packet-result-presentation';

type Filter='pending'|'issue'|'manual_required'|'not_checked';
const filterLabels:Record<Filter,string>={pending:'待处理',issue:'有问题',manual_required:'需人工',not_checked:'未完成'};
const evidenceMessages:Record<string,string>={object_original_basis_missing:'本项尚无可核对的对象原文引文。',reference_original_basis_missing:'本项尚无可核对的依据资料或作者规则引文。',literal_claim_unverified:'部分说明还需结合原文核对。',cross_check_reference:'本项使用了其他检查方面的依据，请结合原文核对。',background_role_normalized:'部分引用来自其他记录，已作为参考材料展示。'};
function frozenColumns(report:CheckItemsReportValue) {
  const preparation=report.coverage_snapshot?.packet_v2?.fact_preparation as {columns?:unknown[]}|undefined;
  return preparation?.columns?.length !== 0;
}
export function PacketCheckItemsReport({report,inProgress=false}:{report:CheckItemsReportValue;inProgress?:boolean}) {
  const [filter,setFilter]=useState<Filter>('pending'),[sourceItem,setSourceItem]=useState<CheckItem|null>(null);
  const c=report.completion,notices=packetNotices(report);
  const background=report.preparation_coverage?.background_delivery;
  const counts:Record<PacketCategory,number>={no_concern:0,issue:0,manual_required:0,not_checked:0,not_applicable:0};
  report.items.forEach(i=>counts[packetCategory(i)]++);
  const unfinished=c.uncompleted_pairs ?? counts.not_checked;
  const objects=report.coverage_snapshot?.object_ids?.length??new Set(report.items.map(i=>i.object_id)).size;
  const checks=report.coverage_snapshot?.check_ids?.length??new Set(report.items.map(i=>i.check_id)).size;
  const zero=c.expected_pairs===0,excluded=!zero&&counts.not_applicable===c.expected_pairs;
  const complete=c.status==='complete'&&c.resolved_pairs===c.expected_pairs&&unfinished===0;
  const visible=report.items.filter(i=>filter==='pending'?['issue','manual_required','not_checked'].includes(packetCategory(i)):packetCategory(i)===filter);
  const heading=zero?'本次没有符合所选范围的记录':excluded?'按已确认范围，本次没有需要继续检查的项目':unfinished?
    c.resolved_pairs?`有需要处理的结果，另有 ${unfinished} 项未完成`:'本次检查尚未完成':complete?
      counts.issue||counts.manual_required?'本次检查已完成，有需要处理的结果':'本次检查已完成，未见需要处理的结果':'本次检查尚未完成';
  return <div className="b2-report bl-stack" data-testid="packet-check-items-report"><style>{packetReportStyles}</style>
    <section aria-label="检查完成情况" className={`bl-callout ${unfinished?'bl-warning':''}`}>
      <h2>{inProgress?'试跑中':heading}</h2><p>检查 {objects} 条记录、{checks} 个方面，共 {c.expected_pairs} 项；已完成 {c.resolved_pairs} 项。</p>
      {!inProgress&&unfinished>0&&<p>{c.resolved_pairs>0?`已完成的 ${c.resolved_pairs} 项照常保留；`:""}未完成的 {unfinished} 项不计为正常，不能把本次结果当作全部检查完成。</p>}
      <p>结果需人工复核</p>
    </section>
    <div className="b2-counts" aria-label="结果数量">{(['no_concern','issue','manual_required','not_checked'] as const).map(code=><div key={code} data-category={code}><span>{packetLabels[code]}</span><strong>{code==='not_checked'?unfinished:counts[code]}</strong></div>)}</div>
    <p className="bl-help-text">按范围无需检查 {counts.not_applicable} 项 · 正常结果只计数量</p>
    {background&&<section className="bl-callout" aria-label="背景记录">
      <p>{background.all_retained_fallback&&background.unread_count===0?'这次没能完成挑选，背景记录已全部参考。':`背景按你的要求参考了 ${background.referenced_count} 条，另有 ${background.not_used_count} 条没用上。`}</p>
      {background.unread_count>0&&<p>还有 {background.unread_count} 条背景记录没看完，相关判断未完成。</p>}
      <details><summary>查看这些记录</summary><div className="grid gap-4 md:grid-cols-2">{[true,false].map(used=><section key={String(used)} aria-label={used?'本次参考':'本次没用上'}><h3>{used?'本次参考':'本次没用上'}</h3><table className="bl-table"><thead><tr><th>名称</th><th>来源</th><th>时间</th><th>简短理由</th></tr></thead><tbody>{background.candidates.filter(r=>r.referenced===used).map(r=><tr key={r.row_id}><td>{r.name||'未命名记录'}</td><td>{r.source}</td><td>{r.time.filter(Boolean).join('、')}</td><td>{r.reason}</td></tr>)}</tbody></table></section>)}</div></details>
    </section>}
    {notices.generalCount>0&&<details className="bl-callout" aria-label="通用判断提醒"><summary>有 {notices.generalCount} 项使用通用判断（未定院内口径）。</summary><p>涉及方面：{notices.generalAspects.join('、')}。</p>{notices.generalNormalCount>0&&<p>其中包括只计数量的正常项；提醒在这里保留。</p>}<p>仅对实际采用通用判断的已完成项标注。</p></details>}
    {(notices.discardedCount>0||notices.preparationMessages.length>0)&&<details className="bl-callout bl-warning" aria-label="整理提醒"><summary>{notices.discardedCount>0?`整理提醒：有 ${notices.discardedCount} 条要点找不回原文，已丢弃。`:'整理提醒'}</summary>
      {notices.discardedCount>0&&<p>整理时有 {notices.discardedCount} 条要点无法对应到原文，已忽略。这不代表原文没有相关记载。</p>}<p>{notices.preparationAspects.length>0?`涉及方面：${notices.preparationAspects.join('、')}。`:''}数量已按要点去重，正常项涉及的提醒也保留。请结合原文核对。</p>
      {notices.preparationMessages.map(text=><p key={text}>{text}</p>)}</details>}
    {zero||excluded?<section className="bl-empty"><h3>{zero?'没有可展示的检查结果':'这次没有继续判断的项目'}</h3><p>{zero?'可以更换一份病历试跑，或返回修改检查对象。没有符合的记录，不等于全部正常。':'这些记录按已确认范围不需继续检查；不等于它们全部正常。'}</p></section>:<>
      <div className="b2-filters" role="group" aria-label="按结果类别筛选">{(Object.keys(filterLabels) as Filter[]).map(key=><Button key={key} variant="outline" aria-pressed={filter===key} onClick={()=>setFilter(key)}>{filterLabels[key]} {key==='pending'?counts.issue+counts.manual_required+unfinished:key==='not_checked'?unfinished:counts[key]}</Button>)}</div>
      <section aria-label="逐项检查结果" className="bl-stack">{!visible.length&&<div className="bl-empty"><h3>这一类暂时没有结果</h3><p>可以切换其他类别查看；正常项只在上方计数。</p></div>}
      {visible.filter(i=>packetCategory(i)!=='not_checked').map(item=>{const category=packetCategory(item),word=packetAuthorWord(item,report);return <article key={`${item.object_id}:${item.check_id}`} className="b2-result-item" data-category={category}>
        <div className="bl-between"><h3>{item.object_name}{item.basis.find(b=>b.role==='object_original')?.source_date?` · ${item.basis.find(b=>b.role==='object_original')?.source_date}`:''} · {item.check_label} · {word.word}</h3><span className="bl-chip">{packetLabels[category]}</span></div>
        <>
          {word.corresponding.length>0&&<p className="bl-help-text">作者对应词：{word.corresponding.join('、')}；本次未选明具体用词</p>}
          <p>问题：<MarkedText text={word.word}/></p><p>理由：<MarkedText text={item.reason}/></p><p>建议：<MarkedText text={item.recommendation||'请结合原文核对。'}/></p>
          {usesGeneralPolicy(item)&&<p className="b2-general">此项按通用判断（未定院内口径）</p>}
        </>
        {!!item.evidence_warnings?.length&&<details className="bl-help"><summary>部分说明还需结合原文核对。</summary><div>{item.evidence_warnings.map((w,i)=><p key={i}>{evidenceMessages[w.code]||'部分说明还需结合原文核对。'}</p>)}</div></details>}
        {item.basis.length>0&&<div className="bl-between"><p className="bl-help-text">原文出处：{item.basis[0].document_name||'相关记录'} · {citationLocationLabel(item.basis[0])}</p><Button variant="outline" onClick={()=>setSourceItem(item)}>查看出处</Button></div>}
      </article>;})}
      <UnfinishedCheckItems items={visible.filter(i=>packetCategory(i)==='not_checked')} hasColumns={frozenColumns(report)} renderSources={item=>item.basis.length>0?<Button variant="outline" onClick={()=>setSourceItem(item)}>查看出处</Button>:null}/>
      </section>
    </>}
    <Dialog open={!!sourceItem} onOpenChange={open=>{if(!open)setSourceItem(null);}}><DialogContent className="b1-light b2-dialog b2-source-dialog"><DialogHeader><DialogTitle>查看原文出处</DialogTitle><DialogDescription>{sourceItem?.object_name} · {sourceItem?.check_label}</DialogDescription></DialogHeader>
      <div className="b2-dialog-scroll">{sourceItem?.basis.map((b,i)=>{const background=b.role==='background';
        const unchecked=sourceItem.evidence_warnings?.some(w=>['literal_quote_unverified','quote_missing'].includes(w.code)&&w.ref===b.wire_ref);
        const role=b.role==='local_rule_original'?'作者规则':b.role==='calculation'?'计算说明':background?'其他记录':b.role==='object_original'?'当前对象':'依据资料';
        return <section key={i} className="bl-subcard"><h3>原文类别：{role}</h3><p className="bl-help-text">{role==='当前对象'?'这段原文属于当前检查的这条记录。':role==='作者规则'?'这是作者已经确认的处理办法，不是患者病历原文。':role==='计算说明'?'这是根据所用记录得到的计算说明，请结合原文核对。':'这段文字是参考材料，不是当前对象的原始记录，也不会多算成一个检查对象。'}</p>
          <p>{b.document_name}{role==='当前对象'||role==='其他记录'||role==='依据资料'?` · ${citationLocationLabel(b)}`:''}</p>{unchecked&&<p className="bl-help-text">这段引用文字尚未与原文对应，请打开原文核对。</p>}<blockquote className="b2-quote">{unchecked?b.quote:<mark>{b.quote||'本项未提供原文摘录，请结合实际来源核对。'}</mark>}</blockquote>
          {report.encounter_ref&&(role==='当前对象'||role==='其他记录')&&<ReportSources sources={[{...b,excerpt:b.quote,...(unchecked?{record_evidence_status:'unverified'}:{})}]} encounterRef={report.encounter_ref}/>}
        </section>;})}</div><DialogFooter><Button variant="outline" onClick={()=>setSourceItem(null)}>关闭</Button></DialogFooter>
    </DialogContent></Dialog>
  </div>;
}

const packetReportStyles=`
.b2-report{display:grid;gap:20px;color:#0F1C2E;font-size:14px;line-height:1.6}.b2-report h2{font-size:18px;font-weight:650}.b2-report h3{font-size:15px;font-weight:600}.b2-report p+p{margin-top:8px}.b2-report .bl-stack{display:grid;gap:16px}.b2-report .bl-callout{padding:16px 20px;border:1px solid #D3E0EE;border-radius:8px;background:#F4F8FE}.b2-report .bl-warning{background:#FFFBEB;border-color:#F2D6A9;color:#92400E}.b2-report .bl-help-text{font-size:13px;color:#5A6B82}.b2-report .bl-between{display:flex;align-items:start;justify-content:space-between;gap:16px}.b2-report .bl-chip{display:inline-flex;padding:3px 9px;border-radius:999px;background:#E7EFFA;white-space:nowrap;font-size:12px}.b2-counts{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border:1px solid #D3E0EE;border-radius:12px;background:#fff;overflow:hidden}.b2-counts>div{display:flex;justify-content:space-between;align-items:center;padding:18px 24px;border-right:1px solid #D3E0EE}.b2-counts>div:last-child{border:0}.b2-counts strong{font-size:22px}.b2-counts [data-category=issue] strong{color:#B91C1C}.b2-counts [data-category=manual_required] strong,.b2-counts [data-category=not_checked] strong{color:#B45309}.b2-filters{display:flex;gap:8px;flex-wrap:wrap}.b2-filters [aria-pressed=true]{color:#1B5FE0;border-color:#1B5FE0;background:#EAF1FE}.b2-result-item{padding:24px;border:1px solid #D3E0EE;border-left:3px solid #B45309;border-radius:12px;background:#fff;display:grid;gap:12px}.b2-result-item[data-category=issue]{border-left-color:#B91C1C}.b2-result-item p{overflow-wrap:anywhere;white-space:pre-wrap}.b2-report .bl-empty{padding:28px;border:1px dashed #9DB0CC;border-radius:12px;text-align:center;background:#FAFCFF}.b2-general{padding:8px 12px;background:#FFFBEB;border-radius:8px;color:#92400E}.b2-report details>summary{cursor:pointer}.b2-report details p{margin-top:8px}.b2-report .bl-help{padding:12px 16px;background:#F4F8FE;border-radius:8px}.b2-source-dialog{width:760px;min-width:0;max-width:calc(100vw - 48px);max-height:85vh;display:flex;flex-direction:column;padding:24px;border-radius:16px}.b2-source-dialog .b2-dialog-scroll{overflow-y:auto;min-height:0;display:grid;gap:16px;margin:8px -4px;padding:0 4px}.b2-source-dialog .bl-subcard{padding:18px;border:1px solid #D3E0EE;border-radius:8px}.b2-source-dialog .bl-help-text{font-size:13px;color:#5A6B82}.b2-source-dialog .b2-quote{white-space:pre-wrap;overflow-wrap:anywhere;padding:12px 16px;margin-top:12px;border-left:3px solid #D4A534;background:#FFFBEB}.b2-source-dialog mark{background:#FEF3C7;color:#0F1C2E}.b2-source-dialog h3{font-weight:600;margin-bottom:8px}
`;
