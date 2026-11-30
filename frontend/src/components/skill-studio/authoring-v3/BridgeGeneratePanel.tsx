"use client";
import {useEffect,useRef,useState} from 'react';
import {Plus} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {Input} from '@/components/ui/input';
import {Textarea} from '@/components/ui/textarea';
import {Dialog,DialogContent,DialogDescription,DialogFooter,DialogHeader,DialogTitle} from '@/components/ui/dialog';
import {PatientRecordPicker,type PendingRecordSelection} from '@/components/chat/PatientRecordPicker';
import {previewAuthoringBridge,type AuthoringBridge,type BridgeConfirmation,type BridgeColumn,type BridgePreview,type BridgeManualMaterialItem,type BridgeManualTargetScope} from '@/lib/api';
import {citationLocationLabel,citationTargets,citationHref} from '@/lib/patient-record-location';
import {documentTypeLabel} from '@/lib/document-types';
import {joinAspectNamesForDisplay,type CoreKey} from '@/lib/authoring-light';
import {bridgeBackground,bridgeBackgroundSources,bridgeCanUseDrugLabel,bridgeCategoryLabels,bridgeError,bridgeMaterialView,bridgeTargetCategoryPending,bridgeTargetSamplePending,bridgeTargetQuoteLines,bridgeTargetProgress,bridgeTargetSummary,bridgeMissing,bridgeSections,focusBridgeSection,type BridgeSection} from './bridge-model';
import {BridgeReferenceScopeCard} from './BridgeReferenceScopeCard';
import {BridgeMaterialCard} from './BridgeMaterialCard';
import {BridgeColumnDocumentTypes,bridgeColumnDocumentTypeError} from './BridgeColumnDocumentTypes';
import {BridgeManualMaterialDialog,BridgeManualTargetDialog} from './BridgeManualSuggestionDialogs';

export function BridgeGeneratePanel({draftId,data,value,disabled,attempted,onChange,onEditTarget,onSuggestTarget,onSourcePreferenceChange,onManualTarget,targetSuggesting=false,onEditWords,onSample,statusText,alreadyGenerated=false,onSuggest,suggesting=false,onSuggestMaterials,onManualMaterial,materialSuggestionError,materialChangeReason,sampleRecheckReason,suggestingMaterials=false,onEditRequirement,onPreview,workspaceMode=false,needsSampleReview=false}:{
  draftId:string;data:AuthoringBridge;value:BridgeConfirmation;disabled:boolean;attempted:boolean;
  onChange:(value:BridgeConfirmation)=>void;onEditWords:()=>void;onEditTarget:()=>void;
  onSample:(record:PendingRecordSelection)=>void|Promise<void>; statusText?:string; alreadyGenerated?:boolean;
  onSuggest?:()=>Promise<void>;suggesting?:boolean;
  onSuggestMaterials?:()=>Promise<void>;suggestingMaterials?:boolean;onEditRequirement?:(key?:CoreKey)=>void;
  onManualTarget?:(scope:BridgeManualTargetScope)=>Promise<string|null>;
  onManualMaterial?:(item:BridgeManualMaterialItem)=>Promise<string|null>;
  materialSuggestionError?:string;materialChangeReason?:string;sampleRecheckReason?:string;
  onSuggestTarget:()=>Promise<void>;targetSuggesting?:boolean;onPreview?:(sampleVersionId:string)=>Promise<BridgePreview>;
  onSourcePreferenceChange?:(sourceId:string|null)=>Promise<void>;
  workspaceMode?:boolean;
  needsSampleReview?:boolean;
}) {
  const [picker,setPicker]=useState(false),[sample,setSample]=useState<PendingRecordSelection|null>(null),[sampleError,setSampleError]=useState('');
  const [background,setBackground]=useState<string[]|null>(null),[backgroundOpen,setBackgroundOpen]=useState(false),[noBackground,setNoBackground]=useState(false),[backgroundError,setBackgroundError]=useState('');
  const [column,setColumn]=useState<BridgeColumn|null>(null),[newColumn,setNewColumn]=useState(false),[columnErrors,setColumnErrors]=useState<string[]>([]);
  const [preview,setPreview]=useState<BridgePreview|null>(null),[previewOpen,setPreviewOpen]=useState(false),[previewBusy,setPreviewBusy]=useState(false),[previewError,setPreviewError]=useState('');
  const [manualDialog,setManualDialog]=useState<'target'|'material'|null>(null);
  const [feedback,setFeedback]=useState('');const previewLock=useRef(false);
  const proposal=data.target_scope_proposal,scopeReady=proposal?.status==='suggested'&&!!proposal.source_id;
  const adopted=scopeReady&&value.target.mode==='author_scope'&&value.target.scope_proposal_hash===proposal.proposal_hash&&value.target.source_id===proposal.source_id&&value.object_unit==='source_row';
  const drugLabelTarget=!!scopeReady&&!!proposal.target_class&&bridgeCanUseDrugLabel(data,proposal.source_id);
  const scopeDescription=drugLabelTarget?proposal.description.replace('按已确认资料核实','按说明书分类核实'):proposal?.description;
  const source=data.sources.find(s=>s.id===(proposal?.source_id||value.target.source_id)),missing=bridgeMissing(data,value,needsSampleReview);
  const legacy=data.confirmation?.target.mode==='all'||data.confirmation?.target.mode==='exact_names'?data.confirmation:null;
  const material=bridgeMaterialView(data,value),backgroundSources=bridgeBackgroundSources(data);
  const targetCategoryPending=bridgeTargetCategoryPending(data,value);
  const materialRequired=missing.some(issue=>issue.section==='material');
  const materialCounted=!!material&&(!workspaceMode||materialRequired||
    (material.hasChoice&&!material.gaps.some(gap=>!gap.hasRelatedSuggestion)));
  const sections=(Object.keys(bridgeSections) as BridgeSection[]).filter(key=>(key!=='references'||data.reference_questions.length>0)&&(key!=='refscope'||!!data.reference_scope_proposal||!!data.reference_scope_unavailable||!!value.reference_scope)&&(key!=='material'||materialCounted));
  const readyCount=sections.filter(section=>!missing.some(issue=>issue.section===section)).length;
  const errors=(section:BridgeSection)=>attempted?missing.filter(e=>e.section===section):[];
  const sampleIds=value.target.sample_version_ids.join('|');
  useEffect(()=>{setPreview(null);setPreviewOpen(false);setPreviewError('');setSampleError('');setFeedback('');setPicker(false);},[value.target.source_id,value.target.scope_proposal_hash]);
  useEffect(()=>{if(sample&&value.target.sample_version_ids.includes(sample.versionId))return;
    const saved=data.samples?.filter(s=>value.target.sample_version_ids.includes(s.version_id)).at(-1);
    setSample(saved?{versionId:saved.version_id,encounterId:saved.encounter_id,label:saved.label}:null);
  },[sampleIds,sample,data.samples]);
  function adoptScope() {
    if(!scopeReady||disabled)return;
    onChange({...value,object_unit:'source_row',target:{source_id:proposal.source_id,mode:'author_scope',scope_proposal_hash:proposal.proposal_hash,exact_names:[],sample_version_ids:[...value.target.sample_version_ids]}});
    setFeedback('已采用检查范围，请用真实样例核对会检查哪些记录。');setSampleError('');
  }
  async function selectSample(record: PendingRecordSelection) {
    setSampleError('');
    try {
      const saved=onSample(record);
      if(saved)await saved;
    }
    catch(error) { setSampleError(bridgeError(error)); return; }
    setSample(record);
    onChange({...value,target:{...value.target,sample_version_ids:[record.versionId]}});
    setFeedback('已更新参考样例，已采用的检查范围仍保留。');
  }
  async function showPreview() {
    if(disabled||previewLock.current)return;
    if(!adopted){setSampleError('请先理解并采用检查范围。');focusBridgeSection('target');return;}
    if(targetCategoryPending){focusBridgeSection('material');return;}
    if(!sample){setSampleError('请先选择一份样例。');setPicker(true);return;}
    previewLock.current=true;setPreviewBusy(true);setPreviewOpen(true);setPreviewError('');setPreview(null);
    try{setPreview(await (onPreview?onPreview(sample.versionId):previewAuthoringBridge(draftId,{expected_revision:data.source_revision,confirmation:value,sample_version_id:sample.versionId})));}
    catch(error){setPreviewError(bridgeError(error));}finally{previewLock.current=false;setPreviewBusy(false);}
  }
  function saveColumn() {
    if(!column)return;const issues:string[]=[];
    if(!column.title.trim())issues.push('请填写栏目名称。');if(!column.purpose.trim())issues.push('请说明要整理哪些内容。');
    if(!column.aspect_ids.length)issues.push('请至少选择一个使用此栏目的检查方面。');
    const unavailable=bridgeColumnDocumentTypeError(data,value.target.source_id,column.document_types);
    if(unavailable)issues.push(unavailable);
    if(value.columns?.some(c=>c.id!==column.id&&c.title.trim()===column.title.trim()))issues.push('已有同名栏目，请换一个容易区分的名称。');
    setColumnErrors(issues);if(issues.length)return;
    const saved={...column,title:column.title.trim()};onChange({...value,columns:newColumn?[...(value.columns||[]),saved]:(value.columns||[]).map(c=>c.id===column.id?saved:c)});setColumn(null);setFeedback('栏目已保存；检查方面没有改变。');
  }
  function sectionStatus(section:BridgeSection){
    if(section==='target')return needsSampleReview&&adopted&&sampleIds&&!targetCategoryPending ? '范围已采用 · 待核对样例' : bridgeTargetProgress(data,value);
    if(!missing.some(issue=>issue.section===section))return '已备好';
    return section==='background'&&value.background_source_ids===null?'待确认':'待选择';
  }
  function sectionHeader(section:BridgeSection,description:string){
    const status=sectionStatus(section);
    return <div className="bl-card-head"><div className="bl-between"><h2>{bridgeSections[section]}</h2><span className={`bl-status ${status==='已备好'?'confirmed':''}`}>{status}</span></div><p>{description}</p></div>;
  }
  function sectionError(section:BridgeSection){return errors(section).length>0&&<p className="b2-required" id={`bridge-${section}-error`}>{errors(section)[0].message}</p>;}
  return <>
    <div className="b2-progress"><div className="bl-progress"><strong>已备好 {readyCount} / {sections.length} 处</strong><div className="bl-track" role="progressbar" aria-label={workspaceMode?"试跑准备":"生成准备"} aria-valuemin={0} aria-valuemax={sections.length} aria-valuenow={readyCount}><div className="bl-fill" style={{width:`${readyCount/sections.length*100}%`}}/></div></div><p>{workspaceMode?'核对好样例、依据和结果用词后，可以确认试跑材料。':alreadyGenerated?'当前内容已有保存版本；修改后才需要另生成新版本。':'建议内容已列好；点击“确认并生成”时一并确认，不需要逐块点确认。'}</p></div>
    {attempted&&missing.length>0&&<div role="alert" className="bl-callout bl-warning bl-notice"><strong>还有 {missing.length} 处需要选择，其他内容已保留</strong><div className="bl-row bl-wrap"><Button variant="ghost" onClick={()=>focusBridgeSection(missing[0].section)}>去第一处</Button>{missing.map(m=><Button key={m.section} variant="ghost" onClick={()=>focusBridgeSection(m.section)}>{bridgeSections[m.section]}</Button>)}</div></div>}
    {feedback&&<p role="status" className="bl-callout">{feedback}</p>}
    <div className="b2-generate-grid"><div className="bl-stack">
      <section id="bridge-target" tabIndex={-1} className="bl-card" aria-label="检查哪些记录" aria-invalid={errors('target').length>0} aria-describedby={errors('target').length?'bridge-target-error':undefined}>
        {sectionHeader('target','写清共同的检查范围，系统会按已有记录信息选择对象。')}<div className="bl-card-body">
          <h3>你写的要求</h3><blockquote className="b2-source-quote whitespace-pre-wrap">{bridgeTargetQuoteLines(data.object_requirement).join('\n')}</blockquote>
          <label className="bl-field mt-4"><span>要检查哪类记录（可自动理解）</span><select value={data.target_source_preference||''} disabled={disabled||!onSourcePreferenceChange} onChange={event=>void onSourcePreferenceChange?.(event.target.value||null)}><option value="">根据上面的文字自动理解</option>{data.sources.filter(source=>source.target_supported).map(source=><option key={source.id} value={source.id}>{source.label}</option>)}</select></label>
          <p className="bl-help-text">可以先选记录类别，再理解上面的检查范围。更换类别后，需要重新理解、采用并核对样例。</p>
          <div className="bl-row bl-wrap mt-4"><Button variant="outline" disabled={disabled||targetSuggesting} onClick={()=>void onSuggestTarget()}>{targetSuggesting?'正在理解检查范围…':'理解检查范围'}</Button>
            {!!data.target_manual_options?.length&&onManualTarget&&<Button variant="outline" disabled={disabled} onClick={()=>setManualDialog('target')}>手动选择检查范围</Button>}
            <Button variant="ghost" disabled={disabled} onClick={onEditTarget}>修改检查范围原话</Button>
          </div>
          {!proposal&&<p className="bl-help-text mt-4">{data.target_manual_options?.length?'可以请助手建议，也可以按原话手动选择。':'先理解你写的范围，再核对系统将选择哪些记录。'}</p>}
          {legacy&&!adopted&&<div className="bl-callout mt-4"><p>旧版检查范围：{bridgeTargetSummary(legacy,{})}</p><p>旧版本和已有结果保持原样。生成新版本前，请重新理解并采用范围。</p>{legacy.target.mode==='exact_names'&&<details><summary>查看旧版名称及样例</summary>{legacy.target.exact_names.map(name=><p key={name}>{name} · {legacyNameOrigin(data,name)}</p>)}</details>}</div>}
          {proposal&&<div className={`bl-callout mt-4 ${scopeReady?'':'bl-warning'}`} role={scopeReady?'status':'alert'}><h3>检查范围</h3><p>{scopeDescription}</p><p className="bl-help-text">对应你的原话：{proposal.author_quote}</p>{scopeReady?<><p className="bl-help-text">不确定是否符合范围的记录会保留，继续按你的要求检查。</p><Button variant="outline" disabled={disabled||adopted} className="mt-3" onClick={adoptScope}>{adopted?'已采用这个范围':'采用这个范围'}</Button></>:<>{proposal.unsupported_conditions.length>0&&<ul>{proposal.unsupported_conditions.map((condition,i)=><li key={i}>{condition}</li>)}</ul>}</>}</div>}
          <div className="bl-reference mt-4"><div><strong>参考样例</strong><p>{sample?.label||'还没有选择样例'}</p></div><Button variant="outline" disabled={disabled} onClick={()=>setPicker(true)}>{sample?'更换样例':'选择样例'}</Button></div>
          {sampleError&&<p role="alert" className="b2-required">{sampleError}</p>}
          {adopted&&source&&<p className="bl-help-text mt-4">结果单位：{source.unit_label}分别判断。<br/>同名的多条记录也会分别检查；参考背景不会多算成检查对象。</p>}
          {targetCategoryPending&&<div className="bl-callout mt-4"><p>{drugLabelTarget?'请先核对并采用用于检查范围的类别，再查看样例。':'请先核对用于检查范围的类别和出处，再查看样例。'}</p><Button variant="ghost" onClick={()=>focusBridgeSection('material')}>去核对类别</Button></div>}
          {sampleRecheckReason&&bridgeTargetSamplePending(data,value)&&<p role="status" className="bl-help-text mt-4">{sampleRecheckReason}</p>}
          {sectionError('target')}<Button variant="outline" disabled={disabled||previewBusy||!adopted||targetCategoryPending} className="mt-4" onClick={()=>void showPreview()}>用这个样例看看会查哪些记录</Button>
        </div>
      </section>
      {sections.includes('refscope')&&<BridgeReferenceScopeCard data={data} value={value} disabled={disabled} onChange={onChange} onSuggest={onSuggest} suggesting={suggesting}/>}
      <section id="bridge-background" tabIndex={-1} className="bl-card" aria-label="还要参考哪些记录">{sectionHeader('background','这些记录帮助判断，不会多算成检查对象。')}<div className="bl-card-body"><div className="bl-between"><strong>{bridgeBackground(data,value)}</strong><Button variant="outline" disabled={disabled} onClick={()=>{const ids=(value.background_source_ids??data.confirmation?.background_source_ids)?.filter(id=>backgroundSources.some(source=>source.id===id))??null;setBackground(ids);setNoBackground(ids?.length===0);setBackgroundError('');setBackgroundOpen(true);}}>{value.background_source_ids===null?'确认参考记录':'修改'}</Button></div><p className="bl-help-text mt-4">首次建议参考同类的全部记录。请对照你写的材料要求增减类别，也可以选择不额外参考其他记录。</p><blockquote className="b2-source-quote whitespace-pre-wrap">你写的材料要求：{data.records_requirement.facts}{data.records_requirement.limit&&<>{'\n'}{data.records_requirement.limit}</>}</blockquote><p className="bl-help-text">参考背景保留所选类别的全程记录，不随检查范围缩窄。</p>{sectionError('background')}</div></section>
      {material&&<BridgeMaterialCard {...material} disabled={disabled} suggesting={suggestingMaterials} onSuggest={onSuggestMaterials} error={errors('material')[0]?.message} suggestionError={materialSuggestionError} changeReason={materialChangeReason} required={targetCategoryPending} optional={workspaceMode&&!materialCounted} drugLabelTarget={drugLabelTarget&&!!adopted} onEdit={key=>onEditRequirement?.(key)}
        onManual={data.material_manual_segments&&onManualMaterial?()=>setManualDialog('material'):undefined}
        onUse={use=>{if(data.material_proposal)onChange({...value,material_selection:{proposal_hash:data.material_proposal.proposal_hash,selected_ids:use?data.material_proposal.items.map(item=>item.id):[]}});}}
        onRemove={id=>{if(value.material_selection)onChange({...value,material_selection:{...value.material_selection,selected_ids:value.material_selection.selected_ids.filter(selected=>selected!==id)}});}}
        onClear={()=>{const next={...value};delete next.material_selection;onChange(next);}}/>}
      <section id="bridge-columns" tabIndex={-1} className="bl-card" aria-label="病程先整理这些要点">{sectionHeader('columns','系统会从选定文书整理带原文出处的要点。')}<div className="bl-card-body"><p className="bl-help-text">根据你确认的检查方面、所用记录和依据资料，已列出以下栏目。可直接保留，也可删改。</p>
        <div className="mt-4">{value.columns?.map(c=><div className="bl-subcard" key={c.id}><div className="bl-between"><h3>{c.title}</h3><div className="bl-row"><Button variant="ghost" disabled={disabled} aria-label={`修改${c.title}`} onClick={()=>{setColumn(structuredClone(c));setNewColumn(false);setColumnErrors([]);}}>修改</Button><Button variant="ghost" disabled={disabled} aria-label={`删除${c.title}`} onClick={()=>{onChange({...value,columns:value.columns!.filter(row=>row.id!==c.id)});setFeedback(`已删除“${c.title}”；对应的检查方面仍会检查。`);}}>删除</Button></div></div><p className="whitespace-pre-wrap break-words">整理内容：{c.purpose}</p><p className="bl-help-text">用于：{joinAspectNamesForDisplay(c.aspect_ids.map(id=>data.aspects.find(a=>a.id===id)?.label).filter((label):label is string=>!!label))}</p>{c.document_types&&<p className="bl-help-text">所用文书：{c.document_types.join('、')}</p>}</div>)}</div>
        {value.columns?.length===0&&<div className="bl-callout"><h3>本版不整理病程</h3><p>本版不整理病程，只使用已选择的记录和依据资料。需要病程证据却没有取得时，按你写的信息不足办法处理。</p></div>}
        <Button variant="outline" disabled={disabled} onClick={()=>{setNewColumn(true);setColumn({id:crypto.randomUUID(),title:'',purpose:'',aspect_ids:[]});setColumnErrors([]);}}><Plus size={16}/>添加栏目</Button>
        <div className="bl-callout"><p>默认整理范围：{data.narrative_scope?.document_types.map(t=>documentTypeLabel(t)).join('、')||'尚未核定，请联系管理员处理。'}</p><p>每条整理要点保留原文出处。已选的逐条记录仍按原记录核对。</p><p>保留肯定与否定、时间、条件、计划与已发生的区别，以及冲突和更正。</p></div>{sectionError('columns')}
      </div></section>
      <section id="bridge-labels" tabIndex={-1} className="bl-card" aria-label="结果用词放在哪一类">{sectionHeader('labels','只决定结果怎样显示，不改变你写的词和含义。')}<div className="bl-card-body">
        {data.labels.map(l=><fieldset className="b2-label-row" key={l.id} disabled={disabled} aria-invalid={attempted&&!value.label_categories[l.id]} aria-describedby={attempted&&!value.label_categories[l.id]?'bridge-labels-error':undefined}><legend>“{l.word}”</legend><p className="bl-help-text">{l.meaning}</p><div className="b2-label-options">{(Object.keys(bridgeCategoryLabels) as (keyof typeof bridgeCategoryLabels)[]).map(code=><label className="bl-choice" key={code}><input type="radio" name={`label-${l.id}`} checked={value.label_categories[l.id]===code} onChange={()=>onChange({...value,label_categories:{...value.label_categories,[l.id]:code}})}/>{bridgeCategoryLabels[code]}</label>)}</div></fieldset>)}
        <p className="bl-help-text">正常结果只计数量；有问题和需人工的结果逐项列出。多个词可以放在同一类，不必把三类都选一遍。</p>{sectionError('labels')}<Button variant="ghost" disabled={disabled} onClick={onEditWords}>修改原来的词或含义</Button>
      </div></section>
      {data.reference_questions.length>0&&<section id="bridge-references" tabIndex={-1} className="bl-card" aria-label="这份资料怎样用">{sectionHeader('references','说明它在这里的作用，避免把补充说明当成判断标准。')}<div className="bl-card-body">
        {data.reference_questions.map(q=><div className="bl-subcard" key={`${q.file_id}:${q.aspect_id}`}><h3>《{q.name}》</h3><p className="bl-help-text">用于：{q.aspect_label}</p><blockquote className="b2-source-quote">你写的用法：{q.authored_usage}</blockquote><fieldset className="bl-choices" disabled={disabled}><legend>这份资料在“{q.aspect_label}”中怎样使用？</legend><div className="bl-choice-grid">{(['standard','supplement'] as const).map(role=><label className="bl-choice" key={role}><input type="radio" name={`reference-${q.file_id}-${q.aspect_id}`} checked={value.reference_roles.some(r=>r.file_id===q.file_id&&r.aspect_id===q.aspect_id&&r.role===role)} onChange={()=>onChange({...value,reference_roles:[...value.reference_roles.filter(r=>r.file_id!==q.file_id||r.aspect_id!==q.aspect_id),{file_id:q.file_id,aspect_id:q.aspect_id,role}]})}/>{role==='standard'?'作为判断标准':'作为补充说明'}</label>)}</div></fieldset></div>)}<p className="bl-help-text">只补这一处不明确的用法；已写清楚的其他资料沿用原来的要求。</p>{sectionError('references')}
      </div></section>}
    </div><aside className="b2-summary"><section className="bl-card"><div className="bl-card-body"><h3>这一版会做什么</h3><dl><dd>检查 {data.aspects.length} 个方面</dd><dd>{source?.unit_label||data.object_requirement.unit}分别给结果</dd><dd>{bridgeBackground(data,value)}</dd><dd>整理 {value.columns?.length||0} 个病程栏目</dd><dd>{statusText||'尚未生成版本'}</dd></dl><div className="bl-divider"/><p className="bl-help-text">这些选择随版本保存。以后修改，需要另生成一版。</p></div></section><nav aria-label="生成页目录">{sections.map(key=><button type="button" key={key} onClick={()=>focusBridgeSection(key)}>{bridgeSections[key]}<small>{sectionStatus(key)}</small></button>)}</nav></aside></div>
    <PatientRecordPicker open={picker} onClose={()=>setPicker(false)} mode="select_material" title="选择参考样例" description="用一份你有权查看的病历，核对将检查、未确定和范围外的记录。更换后只使用新样例核对，检查范围会保留。" selectActionLabel="使用这个样例" onSelect={record=>void selectSample(record)}/>
    <Dialog open={backgroundOpen} onOpenChange={open=>{if(!disabled)setBackgroundOpen(open);}}><DialogContent className="b1-light b2-dialog"><DialogHeader><DialogTitle>还要参考哪些记录</DialogTitle><DialogDescription>同一病历中，这些类别的全部记录会作为背景。</DialogDescription></DialogHeader><div className="b2-dialog-scroll"><blockquote className="b2-source-quote whitespace-pre-wrap">你写的材料要求：{data.records_requirement.facts}{data.records_requirement.limit&&<>{'\n'}{data.records_requirement.limit}</>}</blockquote><fieldset disabled={disabled}><legend>选择记录类别</legend>{backgroundSources.map(s=><label className="bl-check" key={s.id}><input type="checkbox" checked={background?.includes(s.id)||false} onChange={e=>{setBackground(e.target.checked?[...(background||[]),s.id]:(background||[]).filter(id=>id!==s.id));setNoBackground(false);}}/>{s.label}</label>)}<div className="bl-divider"/><label className="bl-check"><input type="checkbox" checked={noBackground} onChange={e=>{setNoBackground(e.target.checked);if(e.target.checked)setBackground([]);}}/>不额外参考其他记录</label></fieldset><p className="bl-help-text">背景不随检查范围缩窄，也不增加检查数量。病程文字在下一块单独整理。</p>{backgroundError&&<p role="alert" className="b2-required">{backgroundError}</p>}</div><DialogFooter><Button variant="outline" onClick={()=>setBackgroundOpen(false)}>取消</Button><Button disabled={disabled} onClick={()=>{if(!background?.length&&!noBackground){setBackgroundError('请选择记录类别，或明确选择“不额外参考其他记录”。');return;}onChange({...value,background_source_ids:noBackground?[]:background});setBackgroundOpen(false);setFeedback('参考背景已更新。');}}>保存参考背景</Button></DialogFooter></DialogContent></Dialog>
    <Dialog open={!!column} onOpenChange={open=>{if(!open)setColumn(null);}}><DialogContent className="b1-light b2-dialog"><DialogHeader><DialogTitle>{newColumn?'添加病程栏目':'修改病程栏目'}</DialogTitle><DialogDescription>只调整整理哪些要点，不改变已经确认的检查方面。</DialogDescription></DialogHeader>{column&&<div className="b2-dialog-scroll"><label>栏目名称<Input value={column.title} placeholder="填写容易辨认的栏目名称" onChange={e=>setColumn({...column,title:e.target.value})}/></label><label>整理哪些内容<Textarea value={column.purpose} placeholder="例如：保留与这个方面有关的记载、时间和更正。" onChange={e=>setColumn({...column,purpose:e.target.value})}/></label><fieldset><legend>用于哪些检查方面</legend>{data.aspects.map(a=><label className="bl-check" key={a.id}><input type="checkbox" checked={column.aspect_ids.includes(a.id)} onChange={e=>setColumn({...column,aspect_ids:e.target.checked?[...column.aspect_ids,a.id]:column.aspect_ids.filter(id=>id!==a.id)})}/>{a.label}</label>)}</fieldset><BridgeColumnDocumentTypes data={data} sourceId={value.target.source_id} value={column.document_types} disabled={disabled} onChange={document_types=>setColumn({...column,document_types})}/>{columnErrors.map(e=><p role="alert" className="b2-required" key={e}>{e}</p>)}</div>}<DialogFooter><Button variant="outline" onClick={()=>setColumn(null)}>取消</Button><Button onClick={saveColumn} disabled={disabled}>保存栏目</Button></DialogFooter></DialogContent></Dialog>
    <Dialog open={previewOpen} onOpenChange={setPreviewOpen}><DialogContent className="b1-light b2-dialog b2-source-dialog"><DialogHeader><DialogTitle>这个样例会检查哪些记录</DialogTitle><DialogDescription>核对纳入、未确定和范围外的记录样例；还没有进行专业判断。</DialogDescription></DialogHeader><div className="b2-dialog-scroll">{previewBusy&&<p role="status">正在读取材料…</p>}{previewError&&<div role="alert"><p>{previewError}</p><Button variant="outline" disabled={disabled||previewBusy} onClick={()=>void showPreview()}>重新读取样例</Button></div>}{preview&&<>{preview.sample&&<p>{preview.sample.label}</p>}<p>本次候选 {preview.candidate_count} 条；将检查 {preview.object_count} 条{preview.scope_receipt_ref ? `；范围未能确认 ${preview.unknown_count} 条` : `，其中未确定 ${preview.unknown_count} 条`}；范围外 {preview.excluded_count} 条。</p><p>将检查 {preview.check_count} 个方面，共 {preview.item_count} 项。另有 {preview.background_count} 条记录只作参考。</p>{!preview.scope_receipt_ref&&<p className="bl-help-text">将检查的记录包括已确定纳入的 {preview.included_count} 条和未确定的 {preview.unknown_count} 条。</p>}{preview.sample_suggestion_failed
      ? <div className="bl-callout bl-warning"><p>助手这次没能给出建议。未确定的记录会保留，你也可以更换样例。</p><Button variant="outline" disabled={disabled} onClick={()=>{setPreviewOpen(false);setPicker(true);}}>更换样例</Button></div>
      : preview.unknown_count>0&&<p className="bl-callout bl-warning">{preview.scope_receipt_ref ? '范围未能确认的记录会单列，请人工核对。' : '未确定的记录会保留，继续按你的要求检查，不会直接排除。'}</p>}{(['included','unknown','excluded'] as const).map(status=>{const rows=preview.selection_samples?.filter(obj=>obj.status===status)||[];return <section className="mt-4" key={status} aria-label={`${selectionLabels[status]}样例`}><h3>{selectionLabels[status]}样例</h3>{rows.length?<table className="bl-table mt-3"><thead><tr><th>记录名称</th><th>选择说明</th><th>原文位置</th></tr></thead><tbody>{rows.map(obj=><tr key={obj.object_id}><td>{obj.name}</td><td>{obj.reason}{preview.objects.find(row=>row.object_id===obj.object_id)?.background_count!==undefined&&<p>这一条还会参考 {preview.objects.find(row=>row.object_id===obj.object_id)!.background_count} 条记录</p>}</td><td>{obj.sources.map((source,i)=>{const target=citationTargets(source)[0];return <p key={i}>{target&&preview.sample?<a href={citationHref(preview.sample.encounter_id,target)} target="_blank" rel="noreferrer">{citationLocationLabel(source)} · 查看原文</a>:citationLocationLabel(source)}</p>;})}</td></tr>)}</tbody></table>:<p className="bl-help-text">这个样例中没有这类记录。</p>}</section>;})}{preview.object_count===0&&<p className="bl-callout">这个样例中没有需要检查的记录。可以更换样例，已采用的检查范围仍保留。</p>}</>}<p className="bl-help-text mt-4">这里只核对记录范围；检查结论以试跑结果为准。同名的多条记录仍分别检查。</p></div><DialogFooter><Button variant="outline" onClick={()=>setPreviewOpen(false)}>关闭</Button></DialogFooter></DialogContent></Dialog>
    {manualDialog==='target'&&onManualTarget&&<BridgeManualTargetDialog data={data} disabled={disabled} onClose={()=>setManualDialog(null)} onSubmit={onManualTarget}/>}
    {manualDialog==='material'&&onManualMaterial&&<BridgeManualMaterialDialog data={data} value={value} disabled={disabled} onClose={()=>setManualDialog(null)} onSubmit={onManualMaterial}/>}
  </>;
}

const selectionLabels={included:'将检查',unknown:'未确定',excluded:'范围外'} as const;

function legacyNameOrigin(data:AuthoringBridge,name:string) {
  const ids=Object.prototype.hasOwnProperty.call(data.selected_name_samples,name)?data.selected_name_samples[name]:[];
  const labels=ids.flatMap(id=>{const sample=data.samples.find(row=>row.version_id===id);return sample?[sample.label]:[];});
  return labels.length?`来自：${labels.join('、')}`:'名称来源待核对';
}
