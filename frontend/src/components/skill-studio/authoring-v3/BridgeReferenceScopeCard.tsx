"use client";
import {useState} from 'react';
import {Button} from '@/components/ui/button';
import {Input} from '@/components/ui/input';
import type {AuthoringBridge,BridgeConfirmation,BridgeReferenceProposal,BridgeReferenceSuggestion} from '@/lib/api';
import {AspectCopy} from './AspectCopy';

type ReferenceEntry = BridgeReferenceProposal['entries'][number];
const SMALL_UNREVIEWED_LIMIT = 8;

function pageNumberText(text:string){
  return /^(?:(?:[-–—−]\s*)?[0-9]+(?:\s*[-–—−])?|第\s*[0-9]+\s*页)$/.test(text.normalize('NFKC').trim());
}

function inFiles(entry:ReferenceEntry,fileIds?:string[]){
  return !fileIds||fileIds.includes(entry.file_id);
}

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
  const pageNumbers=new Set(entries.filter(e=>e.is_page_number??(pageNumberText(e.title)&&pageNumberText(e.text))).map(e=>e.id));
  const selectable=entries.filter(e=>!pageNumbers.has(e.id));
  const selectableFiles=new Set(selectable.map(e=>e.file_id));
  const files=[...new Set(entries.map(e=>e.file_id))];
  const emptyFiles=files.filter(fid=>!entries.some(e=>e.file_id===fid&&selected.has(e.id)));
  const groups:BridgeReferenceProposal['aspects']=proposal?.aspect_files?data.aspects.filter(a=>Object.prototype.hasOwnProperty.call(proposal.aspect_files!,a.id)).map(a=>{
    const suggested=ready?proposal.aspects?.find(group=>group.aspect_id===a.id):undefined;
    return {...(suggested||{aspect_id:a.id,suggested:[],possible:[]}),file_ids:proposal.aspect_files![a.id]};
  }):ready?proposal?.aspects:undefined;
  const filesByAspect=new Map(groups?.map(group=>[group.aspect_id,group.file_ids] as const));
  const copyAspects=data.aspects.filter(aspect=>filesByAspect.get(aspect.id)?.length);
  const byAspect=currentChoice?.by_aspect;
  const sharedLegacyChoice=!!currentChoice&&!byAspect;
  const query=search.trim(),searching=!!query,showAll=all||searching;
  const matches=(entry:ReferenceEntry)=>!query||entry.title.includes(query)||entry.text.includes(query)||entry.document_name.includes(query);
  const hasSearchResults=selectable.some(e=>matches(e)&&(!groups||groups.some(group=>inFiles(e,group.file_ids))));
  const legacyOutsideGroups=groups&&sharedLegacyChoice
    ?entries.filter(e=>selected.has(e.id)&&matches(e)&&!groups.some(group=>inFiles(e,group.file_ids))):[];
  const needsSelection=currentChoice?.by_aspect&&groups?groups.some(a=>(a.file_ids||[]).some(fid=>!entries.some(e=>e.file_id===fid&&currentChoice.by_aspect?.[a.aspect_id]?.includes(e.id)))):!!emptyFiles.length;
  function unreviewedFor(group?:NonNullable<typeof groups>[number]){
    const ids=new Set([...(proposal?.unreviewed_ids||[]),...(group?.unreviewed_ids||[])]);
    return new Set(selectable.filter(e=>ids.has(e.id)&&inFiles(e,group?.file_ids)).map(e=>e.id));
  }
  const unreviewedOccurrences=groups?groups.flatMap(group=>[...unreviewedFor(group)]):[...unreviewedFor()];
  const unreviewed=new Set(unreviewedOccurrences);
  function useSuggestion(){
    if(!proposal)return;
    const by_aspect:Record<string,string[]>|undefined=groups?Object.fromEntries(groups.map(group=>{
      const pending=unreviewedFor(group);
      return [group.aspect_id,group.suggested.filter(r=>!pending.has(r.id)&&selectable.some(e=>e.id===r.id&&inFiles(e,group.file_ids))).map(r=>r.id)];
    })):undefined;
    const ids=new Set(by_aspect?Object.values(by_aspect).flat():proposal.selected_ids.filter(id=>!unreviewed.has(id)));
    onChange({...value,reference_scope:{proposal_hash:proposal.proposal_hash,selected_ids:selectable.filter(e=>ids.has(e.id)).map(e=>e.id),...(by_aspect?{by_aspect}:{})}});
  }
  function saveAspectChoices(by_aspect:Record<string,string[]>){
    if(!proposal)return;
    const union=new Set(Object.values(by_aspect).flat());
    onChange({...value,reference_scope:{proposal_hash:proposal.proposal_hash,selected_ids:entries.filter(e=>union.has(e.id)).map(e=>e.id),by_aspect}});
  }
  function toggle(id:string,checked:boolean,aspectId?:string){
    if(!proposal||(checked&&pageNumbers.has(id)))return;
    if(aspectId&&groups&&!sharedLegacyChoice){
      const by_aspect={...(byAspect||Object.fromEntries(groups.map(group=>[group.aspect_id,[]])))};
      const next=new Set(by_aspect[aspectId]||[]);if(checked)next.add(id);else next.delete(id);
      by_aspect[aspectId]=entries.filter(e=>next.has(e.id)).map(e=>e.id);
      saveAspectChoices(by_aspect);
    }else{
      const next=new Set(selected);if(checked)next.add(id);else next.delete(id);
      onChange({...value,reference_scope:{proposal_hash:proposal.proposal_hash,selected_ids:entries.filter(e=>next.has(e.id)).map(e=>e.id)}});
    }
  }
  function selectedOriginals(aspectId:string){
    const aspectFiles=filesByAspect.get(aspectId);
    const ids=new Set(byAspect?.[aspectId]);
    return selectable.filter(entry=>ids.has(entry.id)&&aspectFiles?.includes(entry.file_id));
  }
  function copySelection(sourceId:string,targets:AuthoringBridge['aspects']){
    if(!byAspect)return [];
    const originals=selectedOriginals(sourceId);
    const updated={...byAspect};
    let changed=false;
    const notices=targets.map(target=>{
      const targetFiles=filesByAspect.get(target.id);
      const picked=new Set(updated[target.id]);
      const skipped=new Map<string,string>();
      let added=0;
      for(const original of originals){
        if(!targetFiles?.includes(original.file_id)){
          skipped.set(original.file_id,original.document_name);
        }else if(!picked.has(original.id)){
          picked.add(original.id);
          added++;
        }
      }
      if(added){
        updated[target.id]=entries.filter(entry=>picked.has(entry.id)).map(entry=>entry.id);
        changed=true;
      }
      const result=added?`新增 ${added} 处原文`:'没有新增原文';
      const omitted=[...skipped.values()].map(name=>`《${name}》`).join('、');
      return `${target.label}${result}${omitted?`，跳过未共用的${omitted}`:''}。`;
    });
    if(changed)saveAspectChoices(updated);
    return notices;
  }
  function row(entry:ReferenceEntry,aspectId?:string,suggestion?:BridgeReferenceSuggestion){
    const checked=aspectId&&byAspect?byAspect[aspectId]?.includes(entry.id)||false:selected.has(entry.id);
    const pageNumber=pageNumbers.has(entry.id),pages=entry.pages.join('、');
    const numericTitle=pageNumberText(entry.title);
    const title=pageNumber?(pages?`页码条目（第${pages}页）`:'页码条目'):numericTitle?(pages?`第 ${pages} 页原文`:'资料原文'):entry.title;
    const accessibleTitle=pageNumber||numericTitle?title:`${title}（第${pages}页）`;
    const dependency=suggestion&&{none:'',definition:'需要一起看的定义',exception:'需要一起看的适用条件或例外',cross_reference:'需要一起看的关联引用'}[suggestion.dependency];
    return <div className="bl-subcard" key={entry.id}>
      <label className="bl-check"><input type="checkbox" checked={checked} disabled={disabled} aria-label={accessibleTitle} onChange={e=>toggle(entry.id,e.target.checked,aspectId)}/><strong>{title}</strong></label>
      <p className="bl-help-text">《{entry.document_name}》 · 第 {pages} 页</p>
      {pageNumber&&<p className="bl-help-text">此前已选，可取消勾选。</p>}
      {suggestion&&<p className="bl-help-text">{dependency?`${dependency}：`:''}{suggestion.reason}</p>}
      <details><summary>展开原文</summary><blockquote className="b2-source-quote whitespace-pre-wrap break-words">{entry.text}</blockquote></details>
    </div>;
  }
  function documentRows(rows:ReferenceEntry[],aspectId?:string,suggestions:BridgeReferenceSuggestion[]=[]){
    return [...new Set(rows.map(entry=>entry.file_id))].map(fileId=><div className="mt-4" key={fileId}>
      <h4>《{rows.find(entry=>entry.file_id===fileId)!.document_name}》</h4>
      {rows.filter(entry=>entry.file_id===fileId).map(entry=>row(entry,aspectId,suggestions.find(suggestion=>suggestion.id===entry.id)))}
    </div>);
  }
  function unavailableDocuments(fileIds:string[]){
    return fileIds.filter(fileId=>!selectableFiles.has(fileId)).map(fileId=>{
      const name=entries.find(e=>e.file_id===fileId)?.document_name;
      return <p className="bl-help-text" key={fileId}>{name?`《${name}》没有可勾选的原文。`:'有资料没有可勾选的原文。'}</p>;
    });
  }
  function manualRows(matching:ReferenceEntry[],selectedIds:Set<string>,aspectId?:string){
    const manualPriority=proposal?.manual_priority_ids;
    if(!manualPriority)return documentRows(matching,aspectId);
    const entriesById=new Map(matching.map(e=>[e.id,e]));
    const priorityIds=new Set(aspectId?manualPriority[aspectId]:undefined);
    const priority=[...priorityIds].flatMap(id=>{
      const entry=entriesById.get(id);
      return entry?[entry]:[];
    });
    const shown=[...priority,...matching.filter(e=>selectedIds.has(e.id)&&!priorityIds.has(e.id))];
    const others=matching.filter(e=>!priorityIds.has(e.id)&&!selectedIds.has(e.id));
    return <>{documentRows(shown,aspectId)}
      {others.length>0&&<details key={`other-${query}`} className="bl-callout mt-4" open={searching}>
        <summary>其他目录内容（{others.length} 处）</summary>{documentRows(others,aspectId)}
      </details>}
    </>;
  }
  function unreviewedRows(ids:Set<string>,aspectId?:string){
    const pending=selectable.filter(e=>ids.has(e.id));
    const matching=pending.filter(matches);
    return matching.length>0&&<details key={`unreviewed-${query}`} className="bl-callout bl-warning mt-4" open={searching||unreviewedOccurrences.length<=SMALL_UNREVIEWED_LIMIT}><summary>未审阅（{matching.length} 处）</summary><p className="bl-help-text">助手尚未审阅这些内容，还没有给出建议。请展开原文后决定；需要就勾选，暂不需要可保持不选。</p>{documentRows(matching,aspectId)}</details>;
  }
  return <section id="bridge-refscope" tabIndex={-1} className="bl-card" aria-label="参考资料范围">
    <div className="bl-card-head"><div className="bl-between"><h2>参考资料范围</h2><span className={`bl-status ${choice&&!stale&&!needsSelection?'confirmed':''}`}>{choice&&!stale&&!needsSelection?'已备好':'待核对'}</span></div><p>本技能参考这些内容。请对照原文增减，生成时随这一版保存。</p></div>
    <div className="bl-card-body">
      <p className="bl-help-text">{ready?'创建助手按你写的判断方法建议了范围。请核对定义、例外和关联说明是否齐全；没勾选的内容检查时不会再用到。':'助手尚未给出建议。你可以按方面和资料逐项勾选，也可以请助手建议。'}</p>
      {data.reference_scope_unavailable&&<p role="alert" className="bl-callout bl-warning">暂时无法列出可确认的原文，请核对资料是否可用后重新查看。</p>}
      {stale&&<p role="alert" className="bl-callout bl-warning">资料或判断方法已更新，请重新查看原文并确认范围。之前保存的版本保持原样。</p>}
      {!ready&&proposal&&<><Button variant="outline" disabled={disabled||suggesting||!onSuggest} onClick={()=>void onSuggest?.()}>{suggesting?'正在建议参考范围…':'建议参考范围'}</Button></>}
      {ready&&unreviewed.size>0&&<p className="bl-callout bl-warning">{groups?.length
        ?'请按检查方面查看未审阅的内容，展开原文后决定是否勾选。'
        :`还有 ${unreviewed.size} 处内容助手尚未审阅，请展开原文后决定是否勾选。`}</p>}
      {!currentChoice&&<p className="bl-help-text">{ready?'建议尚未采用。你可以采用建议，也可以直接勾选需要的内容。':'请展开原文，勾选本技能需要参考的内容；不会自动采用任何内容。'}</p>}
      {ready&&(!choice||stale)&&<Button variant="outline" disabled={disabled} onClick={useSuggestion}>查看并采用新的范围建议</Button>}
      {proposal&&<>
        <p role="status" className="mt-4">大约参考 {selected.size} 处内容（表格和图示保留完整）。</p>
        {currentChoice&&needsSelection&&<p role="alert" className="b2-required">每个方面使用的资料请至少选择一处内容。</p>}
        {copyAspects.length>1&&!stale&&!data.reference_scope_unavailable&&!sharedLegacyChoice&&<AspectCopy
          key={proposal.proposal_hash}
          aspects={copyAspects}
          sources={copyAspects.filter(aspect=>selectedOriginals(aspect.id).length>0)}
          sourcePlaceholder="请选择已勾选原文的方面"
          description="先在一个方面勾选原文，再选择要应用到哪些方面。"
          help="只添加共用资料中已勾选的原文，保留目标方面已有的选择。"
          disabled={disabled}
          onApply={copySelection}
        />}
        <div className="bl-row mt-4">{ready&&<Button variant="outline" disabled={disabled} onClick={()=>setAll(v=>!v)}>{all?'只看建议内容':'添加其他内容'}</Button>}<label className="bl-field bl-grow"><span className="sr-only">查找资料内容</span><Input type="search" aria-label="查找资料内容" placeholder="查找标题或原文" value={search} onChange={e=>setSearch(e.target.value)}/></label></div>
        {!ready&&groups&&proposal.manual_priority_ids&&<p className="bl-help-text">先列与你写的检查方面有相同用词的目录内容和已选内容。展开原文后再决定。</p>}
        {groups&&sharedLegacyChoice&&<p className="bl-help-text">这份草稿的参考范围由各方面共用，勾选会同步到使用同一资料的方面。</p>}
        {groups?groups.map(group=>{
          const label=data.aspects.find(a=>a.id===group.aspect_id)?.label||'检查方面';
          const selectedIds=byAspect?new Set(byAspect[group.aspect_id]):selected;
          const matching=entries.filter(e=>inFiles(e,group.file_ids)&&matches(e)&&(!pageNumbers.has(e.id)||selectedIds.has(e.id)));
          const unavailable=unavailableDocuments(group.file_ids||files);
          if(!ready)
            return <section className="mt-4" aria-label={`${label}的参考范围`} key={group.aspect_id}><h3>{label}</h3>
              {group.file_ids?.length===0&&<p className="bl-help-text">该方面未指定参考资料。</p>}
              {manualRows(matching,selectedIds,group.aspect_id)}
              {unavailable}
            </section>;
          const pending=unreviewedFor(group);
          const possibleSuggestions=group.possible.filter(r=>!pending.has(r.id)&&!pageNumbers.has(r.id));
          const possible=new Set(possibleSuggestions.map(r=>r.id));
          const suggested=new Set(group.suggested.filter(r=>!pending.has(r.id)).map(r=>r.id));
          const visible=matching.filter(e=>!possible.has(e.id)&&!pending.has(e.id)&&(showAll||suggested.has(e.id)||selectedIds.has(e.id)));
          const possibleRows=matching.filter(e=>possible.has(e.id));
          return <section className="mt-4" aria-label={`${label}的参考范围`} key={group.aspect_id}><h3>{label}</h3>
            {unavailable}
            {documentRows(visible,group.aspect_id,group.suggested)}
            {!searching&&!visible.length&&selectable.some(e=>inFiles(e,group.file_ids))&&<p className="bl-help-text">还没有选中内容，可添加其他内容。</p>}
            {possibleRows.length>0&&<details key={`possible-${query}`} className="bl-callout" open={searching}><summary>可能相关（{possibleRows.length} 处）</summary><p className="bl-help-text">这些内容还拿不准，默认没有勾选，请展开原文后决定。</p>{documentRows(possibleRows,group.aspect_id,possibleSuggestions)}</details>}
            {unreviewedRows(pending,group.aspect_id)}
          </section>;
        }):<>
          {unavailableDocuments(files)}
          {ready?<>{documentRows(entries.filter(e=>!unreviewed.has(e.id)&&(!pageNumbers.has(e.id)||selected.has(e.id))&&(showAll||selected.has(e.id)||!currentChoice&&proposal.selected_ids.includes(e.id))&&matches(e)))}{unreviewedRows(unreviewed)}</>
            :manualRows(entries.filter(e=>matches(e)&&(!pageNumbers.has(e.id)||selected.has(e.id))),selected)}
        </>}
        {legacyOutsideGroups.length>0&&<section className="mt-4" aria-label="此前选中的其他资料"><h3>此前选中的其他资料</h3>{documentRows(legacyOutsideGroups)}</section>}
        {searching&&!hasSearchResults&&<p className="bl-help-text">没有找到可勾选的内容。查找不会取消已选内容。</p>}
        {!searching&&!entries.length&&!groups?.some(group=>group.file_ids?.length)&&<p className="bl-help-text">没有可勾选的资料原文。</p>}
      </>}
    </div>
  </section>;
}
