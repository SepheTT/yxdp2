"use client";
import {useState} from 'react';
import {Button} from '@/components/ui/button';
import {Input} from '@/components/ui/input';
import type {AuthoringBridge,BridgeConfirmation,BridgeReferenceSuggestion} from '@/lib/api';

export function BridgeReferenceScopeCard({data,value,disabled,onChange,onSuggest,suggesting=false}:{
  data:AuthoringBridge;value:BridgeConfirmation;disabled:boolean;onChange:(value:BridgeConfirmation)=>void;
  onSuggest?:()=>Promise<void>;suggesting?:boolean;
}) {
  const [all,setAll]=useState(false),[search,setSearch]=useState('');
  const proposal=data.reference_scope_proposal,choice=value.reference_scope;
  const ready=!!proposal&&(!proposal.status||proposal.status==='suggested');
  const stale=!!choice&&(!proposal||choice.proposal_hash!==proposal.proposal_hash);
  const selected=new Set(choice?.selected_ids||[]),entries=proposal?.entries||[];
  const files=[...new Set(entries.map(e=>e.file_id))];
  const emptyFiles=files.filter(fid=>!entries.some(e=>e.file_id===fid&&selected.has(e.id)));
  const groups=proposal?.aspects;
  const needsSelection=choice?.by_aspect&&groups?groups.some(a=>(a.file_ids||[]).some(fid=>!entries.some(e=>e.file_id===fid&&choice.by_aspect?.[a.aspect_id]?.includes(e.id)))):!!emptyFiles.length;
  function useSuggestion(){if(proposal)onChange({...value,reference_scope:{proposal_hash:proposal.proposal_hash,selected_ids:[...proposal.selected_ids],...(groups?{by_aspect:Object.fromEntries(groups.map(a=>[a.aspect_id,a.suggested.map(r=>r.id)]))}:{})}});}
  function toggle(id:string,checked:boolean,aspectId?:string){
    if(!proposal)return;
    if(aspectId&&groups){
      const by_aspect=structuredClone(choice?.by_aspect||Object.fromEntries(groups.map(a=>[a.aspect_id,a.suggested.map(r=>r.id)])));
      const next=new Set(by_aspect[aspectId]||[]);if(checked)next.add(id);else next.delete(id);
      by_aspect[aspectId]=entries.filter(e=>next.has(e.id)).map(e=>e.id);
      const union=new Set(Object.values(by_aspect).flat());
      onChange({...value,reference_scope:{proposal_hash:proposal.proposal_hash,selected_ids:entries.filter(e=>union.has(e.id)).map(e=>e.id),by_aspect}});
    }else{
      const next=new Set(selected);if(checked)next.add(id);else next.delete(id);
      onChange({...value,reference_scope:{proposal_hash:proposal.proposal_hash,selected_ids:entries.filter(e=>next.has(e.id)).map(e=>e.id)}});
    }
  }
  function row(entry:typeof entries[number],aspectId?:string,suggestion?:BridgeReferenceSuggestion){
    const checked=aspectId?choice?.by_aspect?.[aspectId]?.includes(entry.id)||false:selected.has(entry.id);
    const dependency=suggestion&&{none:'',definition:'需要一起看的定义',exception:'需要一起看的适用条件或例外',cross_reference:'需要一起看的关联引用'}[suggestion.dependency];
    return <div className="bl-subcard" key={entry.id}>
      <label className="bl-check"><input type="checkbox" checked={checked} disabled={disabled} aria-label={`${entry.title}（第${entry.pages.join('、')}页）`} onChange={e=>toggle(entry.id,e.target.checked,aspectId)}/><strong>{entry.title}</strong></label>
      <p className="bl-help-text">《{entry.document_name}》 · 第 {entry.pages.join('、')} 页</p>
      {suggestion&&<p className="bl-help-text">{dependency?`${dependency}：`:''}{suggestion.reason}</p>}
      <details><summary>展开原文</summary><blockquote className="b2-source-quote whitespace-pre-wrap break-words">{entry.text}</blockquote></details>
    </div>;
  }
  const matches=(entry:typeof entries[number])=>`${entry.document_name} ${entry.title} ${entry.text}`.includes(search);
  return <section id="bridge-refscope" tabIndex={-1} className="bl-card" aria-label="参考资料范围">
    <div className="bl-card-head"><div className="bl-between"><h2>参考资料范围</h2><span className={`bl-status ${choice&&!stale&&!needsSelection?'confirmed':''}`}>{choice&&!stale&&!needsSelection?'已备好':'待核对'}</span></div><p>本技能参考这些内容。请对照原文增减，生成时随这一版保存。</p></div>
    <div className="bl-card-body">
      <p className="bl-help-text">创建助手按你写的判断方法建议了范围。请核对定义、例外和关联说明是否齐全；没勾选的内容检查时不会再用到。</p>
      {data.reference_scope_unavailable&&<p role="alert" className="bl-callout bl-warning">暂时无法列出可确认的原文，请核对资料是否可用后重新查看。</p>}
      {stale&&<p role="alert" className="bl-callout bl-warning">资料或判断方法已更新，请重新查看原文并确认范围。之前保存的版本保持原样。</p>}
      {!ready&&proposal&&<><p className="bl-help-text">按你写的判断方法建议一次，之后刷新或生成都沿用这次建议。</p><Button variant="outline" disabled={disabled||suggesting||!onSuggest} onClick={()=>void onSuggest?.()}>{suggesting?'正在建议参考范围…':'建议参考范围'}</Button></>}
      {!choice&&<p className="bl-help-text">现在仍按原来的方式查资料。采用建议后，新版本只看你勾选的内容。</p>}
      {ready&&(!choice||stale)&&<Button variant="outline" disabled={disabled} onClick={useSuggestion}>查看并采用新的范围建议</Button>}
      {choice&&!stale&&ready&&<>
        <p role="status" className="mt-4">大约参考 {selected.size} 处内容（表格和图示保留完整）。</p>
        {needsSelection&&<p role="alert" className="b2-required">每个方面使用的资料请至少选择一处内容。</p>}
        <div className="bl-row mt-4"><Button variant="outline" disabled={disabled} onClick={()=>setAll(v=>!v)}>{all?'只看建议内容':'添加其他内容'}</Button><label className="bl-field bl-grow"><span className="sr-only">查找资料内容</span><Input type="search" aria-label="查找资料内容" placeholder="查找标题或原文" value={search} onChange={e=>setSearch(e.target.value)}/></label></div>
        {groups?groups.map(group=>{
          const label=data.aspects.find(a=>a.id===group.aspect_id)?.label||'检查方面';
          const selectedIds=choice.by_aspect?.[group.aspect_id]||[];
          const possible=new Set(group.possible.map(r=>r.id));
          const suggested=new Set(group.suggested.map(r=>r.id));
          const visible=entries.filter(e=>(!group.file_ids||group.file_ids.includes(e.file_id))&&matches(e)&&!possible.has(e.id)&&(all||suggested.has(e.id)||selectedIds.includes(e.id)));
          return <section className="mt-4" aria-label={`${label}的参考范围`} key={group.aspect_id}><h3>{label}</h3>
            {visible.map(e=>row(e,group.aspect_id,group.suggested.find(r=>r.id===e.id)))}
            {!visible.length&&<p className="bl-help-text">还没有选中内容，可添加其他内容。</p>}
            {group.possible.length>0&&<details className="bl-callout"><summary>可能相关（{group.possible.length} 处）</summary><p className="bl-help-text">这些内容还拿不准，默认没有勾选，请展开原文后决定。</p>{entries.filter(e=>possible.has(e.id)&&matches(e)).map(e=>row(e,group.aspect_id,group.possible.find(r=>r.id===e.id)))}</details>}
          </section>;
        }):entries.filter(e=>(all||selected.has(e.id))&&matches(e)).map(e=>row(e))}
        {!entries.some(matches)&&<p className="bl-help-text">没有找到内容。可查看其他内容后添加，查找不会取消已选内容。</p>}
      </>}
    </div>
  </section>;
}
