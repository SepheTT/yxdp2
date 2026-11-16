"use client";
import {useEffect,useRef,useState} from 'react';
import {Plus,Search} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {Input} from '@/components/ui/input';
import {Textarea} from '@/components/ui/textarea';
import {Dialog,DialogContent,DialogDescription,DialogFooter,DialogHeader,DialogTitle} from '@/components/ui/dialog';
import {PatientRecordPicker,type PendingRecordSelection} from '@/components/chat/PatientRecordPicker';
import {listAuthoringBridgeCandidates,previewAuthoringBridge,type AuthoringBridge,type BridgeConfirmation,type BridgeColumn,type BridgeCandidates,type BridgePreview,type BridgeSample} from '@/lib/api';
import {citationLocationLabel,citationTargets,citationHref} from '@/lib/patient-record-location';
import {documentTypeLabel} from '@/lib/document-types';
import type {CoreKey} from '@/lib/authoring-light';
import {bridgeBackground,bridgeCategoryLabels,bridgeError,bridgeMaterialView,bridgeMissing,bridgeSections,focusBridgeSection,type BridgeSection} from './bridge-model';
import {BridgeReferenceScopeCard} from './BridgeReferenceScopeCard';
import {BridgeMaterialCard} from './BridgeMaterialCard';

export function BridgeGeneratePanel({draftId,data,value,disabled,attempted,onChange,onSourceChange,onEditWords,onSample,statusText,alreadyGenerated=false,onSuggest,suggesting=false,onSuggestMaterials,suggestingMaterials=false,onEditRequirement}:{
  draftId:string;data:AuthoringBridge;value:BridgeConfirmation;disabled:boolean;attempted:boolean;
  onChange:(value:BridgeConfirmation)=>void;onSourceChange:(id:string)=>Promise<void>;onEditWords:()=>void;
  onSample:(record:PendingRecordSelection)=>void; statusText?:string; alreadyGenerated?:boolean;
  onSuggest?:()=>Promise<void>;suggesting?:boolean;
  onSuggestMaterials?:()=>Promise<void>;suggestingMaterials?:boolean;onEditRequirement?:(key?:CoreKey)=>void;
}) {
  const [picker,setPicker]=useState(false),[sample,setSample]=useState<PendingRecordSelection|null>(null),[sampleError,setSampleError]=useState('');
  const [background,setBackground]=useState<string[]|null>(null),[backgroundOpen,setBackgroundOpen]=useState(false),[noBackground,setNoBackground]=useState(false),[backgroundError,setBackgroundError]=useState('');
  const [column,setColumn]=useState<BridgeColumn|null>(null),[newColumn,setNewColumn]=useState(false),[columnErrors,setColumnErrors]=useState<string[]>([]);
  const [preview,setPreview]=useState<BridgePreview|null>(null),[previewOpen,setPreviewOpen]=useState(false),[previewBusy,setPreviewBusy]=useState(false),[previewError,setPreviewError]=useState('');
  const [feedback,setFeedback]=useState('');const previewLock=useRef(false);
  const source=data.sources.find(s=>s.id===value.target.source_id),missing=bridgeMissing(data,value);
  const material=bridgeMaterialView(data,value);
  const sections=(Object.keys(bridgeSections) as BridgeSection[]).filter(key=>(key!=='references'||data.reference_questions.length>0)&&(key!=='refscope'||!!data.reference_scope_proposal||!!data.reference_scope_unavailable||!!value.reference_scope)&&(key!=='material'||!!material));
  const errors=(section:BridgeSection)=>attempted?missing.filter(e=>e.section===section):[];
  const sampleIds=value.target.sample_version_ids.join('|');
  useEffect(()=>{if(sample&&value.target.sample_version_ids.includes(sample.versionId))return;
    const saved=data.samples?.filter(s=>value.target.sample_version_ids.includes(s.version_id)).at(-1);
    setSample(saved?{versionId:saved.version_id,encounterId:saved.encounter_id,label:saved.label}:null);
  },[sampleIds,sample,data.samples]);
  function targetMode(mode:'all'|'exact_names') {
    setSampleError('');
    onChange({...value,object_unit:'source_row',target:{...value.target,mode}});
  }
  async function showPreview() {
    if(disabled||previewLock.current)return;
    if(missing.some(e=>e.section==='target')){setSampleError(missing.find(e=>e.section==='target')!.message);focusBridgeSection('target');return;}
    if(!sample){setSampleError('请先选择一份样例。');setPicker(true);return;}
    previewLock.current=true;setPreviewBusy(true);setPreviewOpen(true);setPreviewError('');setPreview(null);
    try{setPreview(await previewAuthoringBridge(draftId,{expected_revision:data.source_revision,confirmation:value,sample_version_id:sample.versionId}));}
    catch(error){setPreviewError(bridgeError(error));}finally{previewLock.current=false;setPreviewBusy(false);}
  }
  function saveColumn() {
    if(!column)return;const issues:string[]=[];
    if(!column.title.trim())issues.push('请填写栏目名称。');if(!column.purpose.trim())issues.push('请说明要整理哪些内容。');
    if(!column.aspect_ids.length)issues.push('请至少选择一个使用此栏目的检查方面。');
    if(value.columns?.some(c=>c.id!==column.id&&c.title.trim()===column.title.trim()))issues.push('已有同名栏目，请换一个容易区分的名称。');
    setColumnErrors(issues);if(issues.length)return;
    const saved={...column,title:column.title.trim()};onChange({...value,columns:newColumn?[...(value.columns||[]),saved]:(value.columns||[]).map(c=>c.id===column.id?saved:c)});setColumn(null);setFeedback('栏目已保存；检查方面没有改变。');
  }
  function sectionHeader(section:BridgeSection,description:string){return <div className="bl-card-head"><div className="bl-between"><h2>{bridgeSections[section]}</h2><span className={`bl-status ${missing.some(m=>m.section===section)?'':'confirmed'}`}>{missing.some(m=>m.section===section)?'待选择':'已备好'}</span></div><p>{description}</p></div>;}
  function sectionError(section:BridgeSection){return errors(section).length>0&&<p className="b2-required" id={`bridge-${section}-error`}>{errors(section)[0].message}</p>;}
  return <>
    <div className="b2-progress"><div className="bl-progress"><strong>已备好 {sections.length-missing.length} / {sections.length} 处</strong><div className="bl-track" role="progressbar" aria-label="生成准备" aria-valuemin={0} aria-valuemax={sections.length} aria-valuenow={sections.length-missing.length}><div className="bl-fill" style={{width:`${(sections.length-missing.length)/sections.length*100}%`}}/></div></div><p>{alreadyGenerated?'当前内容已有保存版本；修改后才需要另生成新版本。':'建议内容已列好；点击“确认并生成”时一并确认，不需要逐块点确认。'}</p></div>
    {attempted&&missing.length>0&&<div role="alert" className="bl-callout bl-warning bl-notice"><strong>还有 {missing.length} 处需要选择，其他内容已保留</strong><div className="bl-row bl-wrap"><Button variant="ghost" onClick={()=>focusBridgeSection(missing[0].section)}>去第一处</Button>{missing.map(m=><Button key={m.section} variant="ghost" onClick={()=>focusBridgeSection(m.section)}>{bridgeSections[m.section]}</Button>)}</div></div>}
    {feedback&&<p role="status" className="bl-callout">{feedback}</p>}
    <div className="b2-generate-grid"><div className="bl-stack">
      <section id="bridge-target" tabIndex={-1} className="bl-card" aria-label="检查哪些记录" aria-invalid={errors('target').length>0} aria-describedby={errors('target').length?'bridge-target-error':undefined}>
        {sectionHeader('target','选清要查的记录，每条记录才会得到自己的结果。')}<div className="bl-card-body">
          <h3>你写的要求</h3><blockquote className="b2-source-quote">{data.object_requirement.range}<br/>{data.object_requirement.unit}{data.object_requirement.note&&<><br/>{data.object_requirement.note}</>}</blockquote>
          <div className="bl-reference"><div><strong>参考样例</strong><p>{sample?.label||'还没有选择样例'}</p></div><Button variant="outline" disabled={disabled} onClick={()=>setPicker(true)}>{sample?'更换 / 补充样例':'选择样例'}</Button></div>
          {sampleError&&<p role="alert" className="b2-required">{sampleError}</p>}
          {data.sources.filter(s=>s.target_supported).length===1?<p className="bl-help-text" style={{marginTop:12}}>记录类别：{source?.label} · 来自已支持的病历记录</p>:<label className="bl-field" style={{marginTop:16}}><span>记录类别</span><select value={value.target.source_id||''} disabled={disabled} onChange={e=>void onSourceChange(e.target.value)}><option value="" disabled>请选择记录类别</option>{data.sources.filter(s=>s.target_supported).map(s=><option key={s.id} value={s.id}>{s.label}</option>)}</select></label>}
          <fieldset className="bl-choices" disabled={disabled} aria-invalid={errors('target').length>0} aria-describedby={errors('target').length?'bridge-target-error':undefined}><legend>怎样选择检查对象？</legend><div className="bl-choice-grid">
            <label className="bl-choice"><input type="radio" name="bridge-mode" checked={value.target.mode==='exact_names'} onChange={()=>targetMode('exact_names')}/><span>从样例中选择名称<small>只检查你勾选的名称</small></span></label>
            <label className="bl-choice"><input type="radio" name="bridge-mode" checked={value.target.mode==='all'} onChange={()=>targetMode('all')}/><span>这一类记录全部检查<small>以后出现的新名称也会检查</small></span></label>
          </div></fieldset>
          {value.target.mode==='exact_names'&&<><p className="bl-help-text">只检查你勾选的这些名称；没有选到的名称不会自动加入。可以再选一份样例补充。</p><NameChoices draftId={draftId} sourceId={source?.id||''} sampleId={sample?.versionId||''} selected={value.target.exact_names} samples={data.samples} nameSamples={data.confirmation?.target.source_id===value.target.source_id?data.selected_name_samples:{}} disabled={disabled} onChange={names=>onChange({...value,target:{...value.target,exact_names:names}})}/></>}
          {value.target.mode==='all'&&<p className="bl-callout">以后这一类记录中的新名称也会检查。</p>}
          {source&&<p className="bl-help-text" style={{marginTop:16}}>结果单位：{source.unit_label}分别判断。<br/>同名的多条记录也会分别检查；参考背景不会多算成检查对象。</p>}
          {sectionError('target')}<Button variant="outline" disabled={disabled||previewBusy} className="mt-4" onClick={()=>void showPreview()}>用这个样例看看会查哪些记录</Button>
        </div>
      </section>
      {sections.includes('refscope')&&<BridgeReferenceScopeCard data={data} value={value} disabled={disabled} onChange={onChange} onSuggest={onSuggest} suggesting={suggesting}/>}
      <section id="bridge-background" tabIndex={-1} className="bl-card" aria-label="还要参考哪些记录">{sectionHeader('background','这些记录帮助判断，不会多算成检查对象。')}<div className="bl-card-body"><div className="bl-between"><strong>{bridgeBackground(data,value)}</strong><Button variant="outline" disabled={disabled} onClick={()=>{setBackground(value.background_source_ids);setNoBackground(value.background_source_ids?.length===0);setBackgroundError('');setBackgroundOpen(true);}}>修改</Button></div><p className="bl-help-text mt-4">首次建议参考同类的全部记录。请对照你写的材料要求增减类别，也可以选择不额外参考其他记录。</p><blockquote className="b2-source-quote whitespace-pre-wrap">你写的材料要求：{data.records_requirement.facts}{data.records_requirement.limit&&<>{'\n'}{data.records_requirement.limit}</>}</blockquote><p className="bl-help-text">即使检查对象只选部分名称，参考背景仍保留所选类别的全程记录。</p>{sectionError('background')}</div></section>
      {material&&<BridgeMaterialCard {...material} disabled={disabled} suggesting={suggestingMaterials} onSuggest={onSuggestMaterials} error={errors('material')[0]?.message} onEdit={key=>onEditRequirement?.(key)}
        onUse={use=>{if(data.material_proposal)onChange({...value,material_selection:{proposal_hash:data.material_proposal.proposal_hash,selected_ids:use?data.material_proposal.items.map(item=>item.id):[]}});}}
        onRemove={id=>{if(value.material_selection)onChange({...value,material_selection:{...value.material_selection,selected_ids:value.material_selection.selected_ids.filter(selected=>selected!==id)}});}}
        onClear={()=>{const next={...value};delete next.material_selection;onChange(next);}}/>}
      <section id="bridge-columns" tabIndex={-1} className="bl-card" aria-label="病程先整理这些要点">{sectionHeader('columns','系统会先把病程按这些栏目整理成带原文出处的要点。')}<div className="bl-card-body"><p className="bl-help-text">根据你确认的检查方面、所用记录和依据资料，已列出以下栏目。可直接保留，也可删改。</p>
        <div className="mt-4">{value.columns?.map(c=><div className="bl-subcard" key={c.id}><div className="bl-between"><h3>{c.title}</h3><div className="bl-row"><Button variant="ghost" disabled={disabled} aria-label={`修改${c.title}`} onClick={()=>{setColumn(structuredClone(c));setNewColumn(false);setColumnErrors([]);}}>修改</Button><Button variant="ghost" disabled={disabled} aria-label={`删除${c.title}`} onClick={()=>{onChange({...value,columns:value.columns!.filter(row=>row.id!==c.id)});setFeedback(`已删除“${c.title}”；对应的检查方面仍会检查。`);}}>删除</Button></div></div><p className="whitespace-pre-wrap break-words">整理内容：{c.purpose}</p><p className="bl-help-text">用于：{c.aspect_ids.map(id=>data.aspects.find(a=>a.id===id)?.label).filter(Boolean).join('、')}</p></div>)}</div>
        {value.columns?.length===0&&<div className="bl-callout"><h3>本版不整理病程</h3><p>本版不整理病程，只使用已选择的记录和依据资料。需要病程证据却没有取得时，按你写的信息不足办法处理。</p></div>}
        <Button variant="outline" disabled={disabled} onClick={()=>{setNewColumn(true);setColumn({id:crypto.randomUUID(),title:'',purpose:'',aspect_ids:[]});setColumnErrors([]);}}><Plus size={16}/>添加栏目</Button>
        <div className="bl-callout"><p>整理范围：{data.narrative_scope?.document_types.map(t=>documentTypeLabel(t)).join('、')||'尚未核定，请联系管理员处理。'}</p><p>只整理病程文字，每条要点保留原文出处。表中已有的记录直接使用，不再整理一次。</p><p>保留肯定与否定、时间、条件、计划与已发生的区别，以及冲突和更正。</p></div>{sectionError('columns')}
      </div></section>
      <section id="bridge-labels" tabIndex={-1} className="bl-card" aria-label="结果用词放在哪一类">{sectionHeader('labels','只决定结果怎样显示，不改变你写的词和含义。')}<div className="bl-card-body">
        {data.labels.map(l=><fieldset className="b2-label-row" key={l.id} disabled={disabled} aria-invalid={attempted&&!value.label_categories[l.id]} aria-describedby={attempted&&!value.label_categories[l.id]?'bridge-labels-error':undefined}><legend>“{l.word}”</legend><p className="bl-help-text">{l.meaning}</p><div className="b2-label-options">{(Object.keys(bridgeCategoryLabels) as (keyof typeof bridgeCategoryLabels)[]).map(code=><label className="bl-choice" key={code}><input type="radio" name={`label-${l.id}`} checked={value.label_categories[l.id]===code} onChange={()=>onChange({...value,label_categories:{...value.label_categories,[l.id]:code}})}/>{bridgeCategoryLabels[code]}</label>)}</div></fieldset>)}
        <p className="bl-help-text">正常结果只计数量；有问题和需人工的结果逐项列出。多个词可以放在同一类，不必把三类都选一遍。</p>{sectionError('labels')}<Button variant="ghost" disabled={disabled} onClick={onEditWords}>修改原来的词或含义</Button>
      </div></section>
      {data.reference_questions.length>0&&<section id="bridge-references" tabIndex={-1} className="bl-card" aria-label="这份资料怎样用">{sectionHeader('references','说明它在这里的作用，避免把补充说明当成判断标准。')}<div className="bl-card-body">
        {data.reference_questions.map(q=><div className="bl-subcard" key={`${q.file_id}:${q.aspect_id}`}><h3>《{q.name}》</h3><p className="bl-help-text">用于：{q.aspect_label}</p><blockquote className="b2-source-quote">你写的用法：{q.authored_usage}</blockquote><fieldset className="bl-choices" disabled={disabled}><legend>这份资料在“{q.aspect_label}”中怎样使用？</legend><div className="bl-choice-grid">{(['standard','supplement'] as const).map(role=><label className="bl-choice" key={role}><input type="radio" name={`reference-${q.file_id}-${q.aspect_id}`} checked={value.reference_roles.some(r=>r.file_id===q.file_id&&r.aspect_id===q.aspect_id&&r.role===role)} onChange={()=>onChange({...value,reference_roles:[...value.reference_roles.filter(r=>r.file_id!==q.file_id||r.aspect_id!==q.aspect_id),{file_id:q.file_id,aspect_id:q.aspect_id,role}]})}/>{role==='standard'?'作为判断标准':'作为补充说明'}</label>)}</div></fieldset></div>)}<p className="bl-help-text">只补这一处不明确的用法；已写清楚的其他资料沿用原来的要求。</p>{sectionError('references')}
      </div></section>}
    </div><aside className="b2-summary"><section className="bl-card"><div className="bl-card-body"><h3>这一版会做什么</h3><dl><dd>检查 {data.aspects.length} 个方面</dd><dd>{source?.unit_label||data.object_requirement.unit}分别给结果</dd><dd>{bridgeBackground(data,value)}</dd><dd>整理 {value.columns?.length||0} 个病程栏目</dd><dd>{statusText||'尚未生成版本'}</dd></dl><div className="bl-divider"/><p className="bl-help-text">这些选择随版本保存。以后修改，需要另生成一版。</p></div></section><nav aria-label="生成页目录">{sections.map(key=><button type="button" key={key} onClick={()=>focusBridgeSection(key)}>{bridgeSections[key]}<small>{missing.some(m=>m.section===key)?'待选择':'已备好'}</small></button>)}</nav></aside></div>
    <PatientRecordPicker open={picker} onClose={()=>setPicker(false)} mode="select_material" title="选择参考样例" description="候选名称只来自这里选中的样例。可以换一份样例补充，已选名称会保留。" selectActionLabel="使用这个样例" onSelect={record=>{setSample(record);onSample(record);setSampleError('');onChange({...value,target:{...value.target,sample_version_ids:[...new Set([...value.target.sample_version_ids,record.versionId])]}});setFeedback('已更新参考样例，之前勾选的名称仍保留。');}}/>
    <Dialog open={backgroundOpen} onOpenChange={open=>{if(!disabled)setBackgroundOpen(open);}}><DialogContent className="b1-light b2-dialog"><DialogHeader><DialogTitle>还要参考哪些记录</DialogTitle><DialogDescription>同一病历中，这些类别的全部记录会作为背景。</DialogDescription></DialogHeader><div className="b2-dialog-scroll"><fieldset disabled={disabled}><legend>选择记录类别</legend>{data.sources.map(s=><label className="bl-check" key={s.id}><input type="checkbox" checked={background?.includes(s.id)||false} onChange={e=>{setBackground(e.target.checked?[...(background||[]),s.id]:(background||[]).filter(id=>id!==s.id));setNoBackground(false);}}/>{s.label}</label>)}<div className="bl-divider"/><label className="bl-check"><input type="checkbox" checked={noBackground} onChange={e=>{setNoBackground(e.target.checked);if(e.target.checked)setBackground([]);}}/>不额外参考其他记录</label></fieldset><p className="bl-help-text">背景不按检查对象的名称缩窄，也不增加检查数量。病程文字在下一块单独整理。</p>{backgroundError&&<p role="alert" className="b2-required">{backgroundError}</p>}</div><DialogFooter><Button variant="outline" onClick={()=>setBackgroundOpen(false)}>取消</Button><Button disabled={disabled} onClick={()=>{if(!background?.length&&!noBackground){setBackgroundError('请选择记录类别，或明确选择“不额外参考其他记录”。');return;}onChange({...value,background_source_ids:noBackground?[]:background});setBackgroundOpen(false);setFeedback('参考背景已更新。');}}>保存参考背景</Button></DialogFooter></DialogContent></Dialog>
    <Dialog open={!!column} onOpenChange={open=>{if(!open)setColumn(null);}}><DialogContent className="b1-light b2-dialog"><DialogHeader><DialogTitle>{newColumn?'添加病程栏目':'修改病程栏目'}</DialogTitle><DialogDescription>只调整整理哪些要点，不改变已经确认的检查方面。</DialogDescription></DialogHeader>{column&&<div className="b2-dialog-scroll"><label>栏目名称<Input value={column.title} placeholder="填写容易辨认的栏目名称" onChange={e=>setColumn({...column,title:e.target.value})}/></label><label>整理哪些内容<Textarea value={column.purpose} placeholder="例如：保留与这个方面有关的记载、时间和更正。" onChange={e=>setColumn({...column,purpose:e.target.value})}/></label><fieldset><legend>用于哪些检查方面</legend>{data.aspects.map(a=><label className="bl-check" key={a.id}><input type="checkbox" checked={column.aspect_ids.includes(a.id)} onChange={e=>setColumn({...column,aspect_ids:e.target.checked?[...column.aspect_ids,a.id]:column.aspect_ids.filter(id=>id!==a.id)})}/>{a.label}</label>)}</fieldset>{columnErrors.map(e=><p role="alert" className="b2-required" key={e}>{e}</p>)}</div>}<DialogFooter><Button variant="outline" onClick={()=>setColumn(null)}>取消</Button><Button onClick={saveColumn} disabled={disabled}>保存栏目</Button></DialogFooter></DialogContent></Dialog>
    <Dialog open={previewOpen} onOpenChange={setPreviewOpen}><DialogContent className="b1-light b2-dialog b2-source-dialog"><DialogHeader><DialogTitle>这个样例会检查哪些记录</DialogTitle><DialogDescription>这里只列出会检查的记录，还没有进行专业判断。</DialogDescription></DialogHeader><div className="b2-dialog-scroll">{previewBusy&&<p role="status">正在读取材料…</p>}{previewError&&<p role="alert">{previewError}</p>}{preview&&<>{preview.sample&&<p>{preview.sample.label}</p>}<p>本样例将检查 {preview.object_count} 条记录、{preview.check_count} 个方面，共 {preview.item_count} 项。</p><p>另有 {preview.background_count} 条记录只作参考</p><p className="bl-help-text">这里只预览材料范围，最终以试跑结果为准。</p>{preview.objects?.length>0&&<table className="bl-table mt-4"><thead><tr><th>记录名称</th><th>原文位置</th><th>检查单位</th></tr></thead><tbody>{preview.objects.map(obj=><tr key={obj.object_id}><td>{obj.name}{obj.issues.length>0&&<p className="b2-required">来源还需核对</p>}</td><td>{obj.sources.map((s,i)=>{const target=citationTargets(s)[0];return <p key={i}>{target&&preview.sample?<a href={citationHref(preview.sample.encounter_id,target)} target="_blank" rel="noreferrer">{citationLocationLabel(s)} · 查看原文</a>:citationLocationLabel(s)}</p>;})}</td><td>同名记录分别检查{obj.background_count!==undefined&&<p>这一条还会参考 {obj.background_count} 条记录</p>}</td></tr>)}</tbody></table>}{preview.unknown_count>0&&<p className="bl-callout bl-warning">有 {preview.unknown_count} 条记录的来源还需核对，不能直接当作已排除。</p>}{preview.object_count===0&&<p className="bl-empty">这个样例中没有符合所选名称的记录。可以更换样例，已选名称仍保留。</p>}</>}<p className="bl-help-text mt-4">这里只计算逐条检查的数量；是否按范围无需检查，要在试跑时结合你的要求与实际记录判断。</p></div><DialogFooter><Button variant="outline" onClick={()=>setPreviewOpen(false)}>关闭</Button></DialogFooter></DialogContent></Dialog>
  </>;
}

function NameChoices({draftId,sourceId,sampleId,selected,samples,nameSamples,disabled,onChange}:{draftId:string;sourceId:string;sampleId:string;selected:string[];samples:BridgeSample[];nameSamples:AuthoringBridge['selected_name_samples'];disabled:boolean;onChange:(names:string[])=>void}) {
  const [search,setSearch]=useState(''),[query,setQuery]=useState(''),[page,setPage]=useState(1),[selectedOnly,setSelectedOnly]=useState(false);
  const [result,setResult]=useState<BridgeCandidates|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[retry,setRetry]=useState(0),[sampleTotal,setSampleTotal]=useState<number|null>(null);
  useEffect(()=>{const timer=setTimeout(()=>{setQuery(search);setPage(1);},250);return()=>clearTimeout(timer);},[search]);
  useEffect(()=>{setPage(1);setResult(null);setSampleTotal(null);},[sourceId,sampleId]);
  useEffect(()=>{if(!sourceId||!sampleId||selectedOnly)return;let live=true;setBusy(true);setError('');setResult(null);
    void listAuthoringBridgeCandidates(draftId,{source_id:sourceId,version_id:sampleId,search:query,page,page_size:20}).then(r=>{if(live){setResult(r);if(!query)setSampleTotal(r.total);}}).catch(e=>{if(live)setError(bridgeError(e));}).finally(()=>{if(live)setBusy(false);});return()=>{live=false;};
  },[draftId,sourceId,sampleId,query,page,selectedOnly,retry]);
  const selectedRows=selected.filter(n=>n.includes(query));const total=selectedOnly?selectedRows.length:result?.total||0;
  const rows=selectedOnly?selectedRows.slice((page-1)*20,page*20).map(name=>({name,count:undefined})):result?.items||[];
  function provenance(name:string) {
    const versions=nameSamples&&Object.prototype.hasOwnProperty.call(nameSamples,name)?nameSamples[name]:[];
    const origins=versions.flatMap(id=>{const sample=samples.find(s=>s.version_id===id);return sample?[sample]:[];});
    if(!origins.length)return '名称来源待核对';
    return `${origins.some(s=>s.version_id===sampleId)?'来自':'来自其他已选样例'}：${origins.map(s=>s.label).join('、')}`;
  }
  return <div className="mt-4"><div className="bl-between"><label className="bl-field bl-grow" style={{marginBottom:0}}><span className="sr-only">查找名称</span><div className="relative"><Search size={16} className="absolute left-3 top-3 text-muted-foreground"/><Input type="search" aria-label="查找名称" value={search} disabled={disabled} placeholder="查找名称" className="pl-9" onChange={e=>setSearch(e.target.value)}/></div></label><Button variant="outline" disabled={disabled} onClick={()=>{setSelectedOnly(v=>!v);setPage(1);}}>{selectedOnly?'查看样例名称':`查看已选（${selected.length}）`}</Button></div>
    <p role="status" className="bl-help-text mt-3">已选 {selected.length} 个名称{selectedOnly?` · 已选名称共 ${selected.length} 个`:sampleTotal===null?'':` · 本样例共 ${sampleTotal} 个`}</p>
    {busy&&<p role="status">正在读取…</p>}{error&&<p role="alert" className="bl-callout bl-error">{error}<Button variant="ghost" onClick={()=>setRetry(v=>v+1)}>重试</Button></p>}
    {!sampleId&&!selectedOnly?<div className="bl-empty"><h3>先选一份样例，才能看到实际名称</h3><p>先选一份你有权查看的样例，才能列出实际名称。</p></div>:!busy&&!error&&!rows.length?<div className="bl-empty"><h3>{selectedOnly?'还没有选择名称':query?'没有找到这个名称':'这份样例没有这类记录'}</h3><p>{selectedOnly?'从样例里勾选要检查的名称。':query?'试试更短的名称；搜索不会取消已选名称。':'可以换一份样例，或选择这一类记录全部检查。'}</p></div>:null}
    <div className="b2-name-list">{rows.map(row=><label key={row.name} className="bl-choice"><input type="checkbox" aria-label={selectedOnly?row.name:undefined} checked={selected.includes(row.name)} disabled={disabled||busy} onChange={e=>onChange(e.target.checked?[...selected,row.name]:selected.filter(n=>n!==row.name))}/><span>{row.name}{selectedOnly&&<small className="block">{provenance(row.name)}</small>}</span>{row.count!==undefined&&<small>{row.count} 条记录</small>}</label>)}</div>
    {!!result?.unknown_rows&&!selectedOnly&&<p className="bl-callout bl-warning">有 {result.unknown_rows} 条记录的名称或来源还需核对，未列入可选名称；不会自动按全部检查。</p>}
    {total>20&&<div className="bl-between"><Button variant="outline" disabled={page===1||busy||disabled} onClick={()=>setPage(p=>p-1)}>上一页</Button><span className="bl-help-text">第 {page} / {Math.ceil(total/20)} 页</span><Button variant="outline" disabled={page*20>=total||busy||disabled} onClick={()=>setPage(p=>p+1)}>下一页</Button></div>}
  </div>;
}
