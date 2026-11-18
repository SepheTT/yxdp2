"use client";
import {useState} from 'react';
import {Button} from '@/components/ui/button';
import {Input} from '@/components/ui/input';
import type {AuthoringBridge,BridgeConfirmation,BridgeReferenceProposal,BridgeReferenceSuggestion} from '@/lib/api';

export function BridgeReferenceScopeCard({data,value,disabled,onChange,onSuggest,suggesting=false}:{
  data:AuthoringBridge;value:BridgeConfirmation;disabled:boolean;onChange:(value:BridgeConfirmation)=>void;
  onSuggest?:()=>Promise<void>;suggesting?:boolean;
}) {
  const [all,setAll]=useState(false),[search,setSearch]=useState('');
  const proposal=data.reference_scope_proposal,choice=value.reference_scope;
  const ready=!!proposal&&(!proposal.status||proposal.status==='suggested');
  const stale=!!choice&&(!proposal||choice.proposal_hash!==proposal.proposal_hash);
  const currentChoice=stale?undefined:choice;
  const selected=new Set(currentChoice?.selected_ids||[]),entries=proposal?.entries||[];
  const files=[...new Set(entries.map(e=>e.file_id))];
  const emptyFiles=files.filter(fid=>!entries.some(e=>e.file_id===fid&&selected.has(e.id)));
  const groups:BridgeReferenceProposal['aspects']=proposal?.aspect_files?data.aspects.filter(a=>Object.prototype.hasOwnProperty.call(proposal.aspect_files!,a.id)).map(a=>{
    const suggested=ready?proposal.aspects?.find(group=>group.aspect_id===a.id):undefined;
    return {...(suggested||{aspect_id:a.id,suggested:[],possible:[]}),file_ids:proposal.aspect_files![a.id]};
  }):ready?proposal?.aspects:undefined;
  const searching=!!search.trim(),showAll=all||!ready||searching;
  const needsSelection=currentChoice?.by_aspect&&groups?groups.some(a=>(a.file_ids||[]).some(fid=>!entries.some(e=>e.file_id===fid&&currentChoice.by_aspect?.[a.aspect_id]?.includes(e.id)))):!!emptyFiles.length;
  function unreviewedFor(aspectId?:string){
    const group=groups?.find(a=>a.aspect_id===aspectId);
    const ids=new Set([...(proposal?.unreviewed_ids||[]),...(group?.unreviewed_ids||[])]);
    return new Set(entries.filter(e=>ids.has(e.id)&&(!group?.file_ids||group.file_ids.includes(e.file_id))).map(e=>e.id));
  }
  const unreviewed=new Set(groups?groups.flatMap(group=>[...unreviewedFor(group.aspect_id)]):[...unreviewedFor()]);
  function useSuggestion(){
    if(!proposal)return;
    const by_aspect:Record<string,string[]>|undefined=groups?Object.fromEntries(groups.map(group=>{
      const pending=unreviewedFor(group.aspect_id);
      return [group.aspect_id,group.suggested.filter(r=>!pending.has(r.id)&&entries.some(e=>e.id===r.id&&(!group.file_ids||group.file_ids.includes(e.file_id)))).map(r=>r.id)];
    })):undefined;
    const ids=new Set(by_aspect?Object.values(by_aspect).flat():proposal.selected_ids.filter(id=>!unreviewed.has(id)));
    onChange({...value,reference_scope:{proposal_hash:proposal.proposal_hash,selected_ids:entries.filter(e=>ids.has(e.id)).map(e=>e.id),...(by_aspect?{by_aspect}:{})}});
  }
  function toggle(id:string,checked:boolean,aspectId?:string){
    if(!proposal)return;
    if(aspectId&&groups){
      const by_aspect=structuredClone(currentChoice?.by_aspect||Object.fromEntries(groups.map(a=>[a.aspect_id,[]])));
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
    const checked=aspectId?currentChoice?.by_aspect?.[aspectId]?.includes(entry.id)||false:selected.has(entry.id);
    const dependency=suggestion&&{none:'',definition:'需要一起看的定义',exception:'需要一起看的适用条件或例外',cross_reference:'需要一起看的关联引用'}[suggestion.dependency];
    return <div className="bl-subcard" key={entry.id}>
      <label className="bl-check"><input type="checkbox" checked={checked} disabled={disabled} aria-label={`${entry.title}（第${entry.pages.join('、')}页）`} onChange={e=>toggle(entry.id,e.target.checked,aspectId)}/><strong>{entry.title}</strong></label>
      <p className="bl-help-text">《{entry.document_name}》 · 第 {entry.pages.join('、')} 页</p>
      {suggestion&&<p className="bl-help-text">{dependency?`${dependency}：`:''}{suggestion.reason}</p>}
      <details><summary>展开原文</summary><blockquote className="b2-source-quote whitespace-pre-wrap break-words">{entry.text}</blockquote></details>
    </div>;
  }
  const matches=(entry:typeof entries[number])=>`${entry.document_name} ${entry.title} ${entry.text}`.includes(search);
  function documentRows(rows:typeof entries,aspectId?:string,suggestions:BridgeReferenceSuggestion[]=[]){
    return [...new Set(rows.map(entry=>entry.file_id))].map(fileId=><div className="mt-4" key={fileId}>
      <h4>《{rows.find(entry=>entry.file_id===fileId)!.document_name}》</h4>
      {rows.filter(entry=>entry.file_id===fileId).map(entry=>row(entry,aspectId,suggestions.find(suggestion=>suggestion.id===entry.id)))}
    </div>);
  }
  function unreviewedRows(ids:Set<string>,aspectId?:string){
    const pending=entries.filter(e=>ids.has(e.id));
    return pending.length>0&&<details className="bl-callout bl-warning mt-4" open><summary>未审阅（{pending.length} 处）</summary><p className="bl-help-text">助手尚未审阅这些内容，还没有给出建议。请展开原文后决定；需要就勾选，暂不需要可保持不选。</p>{documentRows(pending.filter(matches),aspectId)}</details>;
  }
  return <section id="bridge-refscope" tabIndex={-1} className="bl-card" aria-label="参考资料范围">
    <div className="bl-card-head"><div className="bl-between"><h2>参考资料范围</h2><span className={`bl-status ${choice&&!stale&&!needsSelection?'confirmed':''}`}>{choice&&!stale&&!needsSelection?'已备好':'待核对'}</span></div><p>本技能参考这些内容。请对照原文增减，生成时随这一版保存。</p></div>
    <div className="bl-card-body">
      <p className="bl-help-text">{ready?'创建助手按你写的判断方法建议了范围。请核对定义、例外和关联说明是否齐全；没勾选的内容检查时不会再用到。':'助手尚未给出建议。你可以按方面和资料逐项勾选，也可以请助手建议。'}</p>
      {data.reference_scope_unavailable&&<p role="alert" className="bl-callout bl-warning">暂时无法列出可确认的原文，请核对资料是否可用后重新查看。</p>}
      {stale&&<p role="alert" className="bl-callout bl-warning">资料或判断方法已更新，请重新查看原文并确认范围。之前保存的版本保持原样。</p>}
      {!ready&&proposal&&<><Button variant="outline" disabled={disabled||suggesting||!onSuggest} onClick={()=>void onSuggest?.()}>{suggesting?'正在建议参考范围…':'建议参考范围'}</Button></>}
      {unreviewed.size>0&&<p className="bl-callout bl-warning">还有 {unreviewed.size} 处内容助手尚未审阅，请展开原文后决定是否勾选。</p>}
      {!currentChoice&&<p className="bl-help-text">{ready?'建议尚未采用。你可以采用建议，也可以直接勾选需要的内容。':'请展开原文，勾选本技能需要参考的内容；不会自动采用任何内容。'}</p>}
      {ready&&(!choice||stale)&&<Button variant="outline" disabled={disabled} onClick={useSuggestion}>查看并采用新的范围建议</Button>}
      {proposal&&<>
        <p role="status" className="mt-4">大约参考 {selected.size} 处内容（表格和图示保留完整）。</p>
        {currentChoice&&needsSelection&&<p role="alert" className="b2-required">每个方面使用的资料请至少选择一处内容。</p>}
        <div className="bl-row mt-4">{ready&&<Button variant="outline" disabled={disabled} onClick={()=>setAll(v=>!v)}>{all?'只看建议内容':'添加其他内容'}</Button>}<label className="bl-field bl-grow"><span className="sr-only">查找资料内容</span><Input type="search" aria-label="查找资料内容" placeholder="查找标题或原文" value={search} onChange={e=>setSearch(e.target.value)}/></label></div>
        {groups?groups.map(group=>{
          const label=data.aspects.find(a=>a.id===group.aspect_id)?.label||'检查方面';
          const selectedIds=currentChoice?.by_aspect?.[group.aspect_id]||[];
          const pending=unreviewedFor(group.aspect_id);
          const possibleSuggestions=group.possible.filter(r=>!pending.has(r.id));
          const possible=new Set(possibleSuggestions.map(r=>r.id));
          const suggested=new Set(group.suggested.filter(r=>!pending.has(r.id)).map(r=>r.id));
          const groupEntries=entries.filter(e=>!group.file_ids||group.file_ids.includes(e.file_id));
          const visible=groupEntries.filter(e=>matches(e)&&!possible.has(e.id)&&!pending.has(e.id)&&(showAll||suggested.has(e.id)||selectedIds.includes(e.id)));
          return <section className="mt-4" aria-label={`${label}的参考范围`} key={group.aspect_id}><h3>{label}</h3>
            {documentRows(visible,group.aspect_id,group.suggested)}
            {!visible.length&&<p className="bl-help-text">还没有选中内容，可添加其他内容。</p>}
            {possibleSuggestions.length>0&&<details className="bl-callout" open={searching?true:undefined}><summary>可能相关（{possibleSuggestions.length} 处）</summary><p className="bl-help-text">这些内容还拿不准，默认没有勾选，请展开原文后决定。</p>{documentRows(groupEntries.filter(e=>possible.has(e.id)&&matches(e)),group.aspect_id,possibleSuggestions)}</details>}
            {unreviewedRows(pending,group.aspect_id)}
          </section>;
        }):<>{documentRows(entries.filter(e=>!unreviewed.has(e.id)&&(showAll||selected.has(e.id)||!currentChoice&&proposal?.selected_ids.includes(e.id))&&matches(e)))}{unreviewedRows(unreviewed)}</>}
        {!entries.some(matches)&&<p className="bl-help-text">没有找到内容。可查看其他内容后添加，查找不会取消已选内容。</p>}
      </>}
    </div>
  </section>;
}
