"use client";
import {useCallback,useEffect,useLayoutEffect,useRef,useState} from 'react';
import {Check,Clock3,FileText,Minus,PencilLine,Trash2} from 'lucide-react';
import {Header} from '@/components/layout/header';
import {Button} from '@/components/ui/button';
import {Dialog,DialogContent,DialogDescription,DialogFooter,DialogHeader,DialogTitle} from '@/components/ui/dialog';
import {documentTypeLabel} from '@/lib/document-types';
import {draftAuthoringLightFromText,getLibraryFile,listLibraryFiles,type AbilityAuthoringFormInput,type AuthoringFormDraft,type AuthoringLightDraft,type LibraryFile,type QuestionnaireEdit} from '@/lib/api';
import {blankCore,coreCopy,coreOrder,coreDependencies,formatReadbackForDisplay,generalNotice,lightSignature,lightStatus,platformCopy,renderCore,topics,type CoreAnswer,type CoreKey,type CoreQuestion,type MethodReference,type Topic} from '@/lib/authoring-light';
import {emptyForm} from './form-content';
import {formError,useAuthoringLeaveGuard,type useAuthoringForm} from './use-authoring-form';
import {LightCoreEditor,LightText} from './LightCoreEditor';
import {ResumeFormsDialog} from './ResumeFormsDialog';
import {QuestionGroupChecklist} from './QuestionGroupEditor';
import {QuestionRegistration} from './QuestionChecklist';
import {ManualQuestionShape} from './QuestionnaireWorkspace';
import {lightAuthoringStyles} from './light-authoring-styles';
import {BridgeWorkspace} from './BridgeWorkspace';
import {StepNav} from './AbilitySteps';
import {AuthoringResultPreview} from './AuthoringResultPreview';

type State=ReturnType<typeof useAuthoringForm>;
type Answers=Partial<Record<CoreKey,CoreAnswer>>;
const requiredRecordKeys=coreOrder.slice(0,3);
const optionalRecordKeys=coreOrder.slice(3);
const defaultAppliedLabel='已按默认处理';

function hasCompleteCheckpoint(draft:AuthoringFormDraft|null|undefined):boolean {
  return draft?.questionnaire?.requirements_complete===true&&draft.authoring_checkpoint?.valid===true;
}
function syncGapScope(answer:CoreAnswer,aspects:{id:string}[],simplified:boolean):CoreAnswer {
  if(answer.key!=='C9'||simplified&&lightSignature(answer)===lightSignature(blankCore('C9')))return answer;
  return {...answer,aspect_ids:aspects.map(aspect=>aspect.id)};
}
function suggestedName(form:AbilityAuthoringFormInput,recordOnly:boolean) {
  if (form.name && form.name !== '未命名能力') return form.name;
  if (!recordOnly) return '';
  const original = (form.authoring_questions?.original_requirement || '').trim();
  const clause = original.split(/[,，。;；!?！？:：\r\n]|(?<![0-9])\.|\.(?![0-9])/u)
    .map(value => value.trim()).find(Boolean) || original;
  return Array.from(clause).slice(0, 40).join('');
}
function fileOption(f:LibraryFile):MethodReference {return {file_id:f.file_id,name:f.original_name,version:f.active_parse_run_id||f.created_at,version_label:'保存于 '+f.created_at.slice(0,19).replace('T',' ')+(f.active_parse_run_id?' · 版本 '+f.active_parse_run_id.slice(0,8):''),category:documentTypeLabel(f.doc_type||'')||'依据资料'};}
function referenceVersionLabel(label = '') {
  return label.replace(/ · 版本 prun_[\w-]*$/, '');
}
function Platform(){return <div className="bl-platform"><p>以下说明会随草稿保留，不计入确认进度。检查效果需要后续用少量材料试一试。</p>{platformCopy.map(([title,text])=><div key={title}><h3>{title}</h3><p>{text}</p></div>)}</div>;}

function ReferencePicker({open,selected,onClose,onConfirm}: {open:boolean;selected:string[];onClose:()=>void;onConfirm:(files:LibraryFile[])=>void}) {
  const [page,setPage]=useState(1),[search,setSearch]=useState(''),[rows,setRows]=useState<LibraryFile[]>([]),[total,setTotal]=useState(0),[busy,setBusy]=useState(false),[selectionBusy,setSelectionBusy]=useState(false),[error,setError]=useState('');
  const [chosen,setChosen]=useState<Record<string,LibraryFile>>({});const generation=useRef(0);
  useEffect(()=>{if(!open)return;let alive=true;setPage(1);setSearch('');setChosen({});setSelectionBusy(true);void Promise.allSettled(selected.map(id=>getLibraryFile(id))).then(results=>{if(alive)setChosen(Object.fromEntries(results.flatMap(r=>r.status==='fulfilled'?[[r.value.file_id,r.value]]:[])));}).finally(()=>{if(alive)setSelectionBusy(false);});return()=>{alive=false;};},[open]); // A cancel never changes the actual selection.
  useEffect(()=>{if(!open)return;const token=++generation.current;setBusy(true);setError('');void listLibraryFiles({reference_documents_only:true,authoring_bindable_only:true,lifecycle_status:'active',q:search,page,page_size:20}).then(result=>{if(token===generation.current){setRows(result.items);setTotal(result.total);}}).catch(err=>{if(token===generation.current)setError(formError(err));}).finally(()=>{if(token===generation.current)setBusy(false);});return()=>{generation.current++;};},[open,page,search]);
  return <Dialog open={open} onOpenChange={v=>{if(!v)onClose();}}><DialogContent className="b1-light bl-dialog" style={{width:620,minWidth:0,maxWidth:'calc(100vw - 48px)',maxHeight:'85vh',overflowY:'auto',padding:24}}><DialogHeader><DialogTitle>选择依据资料</DialogTitle><DialogDescription>选择要参考的资料；具体用在哪些方面，下一步再确认。</DialogDescription></DialogHeader>
    <LightText area={false} optional label="查找资料" value={search} onChange={v=>{setSearch(v);setPage(1);}}/>
    {error&&<p role="alert" className="bl-callout bl-error">{error}</p>}{(busy||selectionBusy)&&<p role="status">正在读取资料…</p>}
    {!busy&&!error&&!rows.length&&<p className="bl-empty">还没有可选择的依据资料。也可以使用记录中自带的标准，或自己写主要判断标准。</p>}
    <div className="bl-stack">{rows.map(f=><label className="bl-choice" key={f.file_id}><input type="checkbox" checked={!!chosen[f.file_id]} disabled={selectionBusy} onChange={e=>setChosen(current=>{const next={...current};if(e.target.checked)next[f.file_id]=f;else delete next[f.file_id];return next;})}/><span>{f.original_name}<small>{referenceVersionLabel(fileOption(f).version_label)} · 依据资料</small></span></label>)}</div>
    {total>20&&<div className="bl-between"><Button variant="outline" disabled={page===1||busy} onClick={()=>setPage(p=>p-1)}>上一页</Button><span>第 {page} 页</span><Button variant="outline" disabled={page*20>=total||busy} onClick={()=>setPage(p=>p+1)}>下一页</Button></div>}
    <DialogFooter><Button variant="outline" onClick={onClose}>取消</Button><Button disabled={busy||selectionBusy||!!error} onClick={()=>onConfirm(Object.values(chosen))}>选择这些资料</Button></DialogFooter>
  </DialogContent></Dialog>;
}

export function LightQuestionnaireWorkspace({state,returnTo,onLoad,recordOnly=false,onReviseRequirement,onBatch,onSingle}: {state:State;returnTo:string;onLoad:(id:string)=>void;recordOnly?:boolean;onReviseRequirement?:()=>Promise<void>;onBatch?:()=>Promise<void>;onSingle?:()=>Promise<void>}) {
  const initial=state.form as AbilityAuthoringFormInput;
  const defaultMaterial=recordOnly?'record':'';
  const [page,setPage]=useState(hasCompleteCheckpoint(state.draft)?4:state.draft&&initial.name.trim()&&initial.name!=='未命名能力'&&initial.authoring_questions?.original_requirement.trim()&&state.draft.questionnaire?.light_material?2:1),[current,setCurrent]=useState<CoreKey>('C1');
  const [name,setName]=useState(suggestedName(initial,recordOnly)),[requirement,setRequirement]=useState(initial.authoring_questions?.original_requirement||''),[material,setMaterial]=useState(state.draft?.questionnaire?.light_material||defaultMaterial),[selected,setSelected]=useState(initial.basis_file_ids);
  const [suggestion,setSuggestion]=useState<AuthoringLightDraft|null>(null),[suggesting,setSuggesting]=useState(false),[suggestError,setSuggestError]=useState(''),[suggestRetry,setSuggestRetry]=useState(0);
  const [batch,setBatch]=useState<{id:string;requirement:string;serial:number;rows:{key:CoreKey;answer:CoreAnswer;readback:string;source:string;missing:{field:string;message:string}[]}[]}|null>(null);
  const suggestionAttempts=useRef(new Set<string>()),suggestionGeneration=useRef(0),requirementRef=useRef(requirement);requirementRef.current=requirement;
  const [metadataIdentity,setMetadataIdentity]=useState(state.draft?.form_draft_id);
  const [local,setLocal]=useState<Answers>({}),[extra,setExtra]=useState<Partial<Record<Topic,string>>>({}),[references,setReferences]=useState<MethodReference[]>(state.draft?.questionnaire?.reference_options||[]);
  const [picker,setPicker]=useState(false),[viewing,setViewing]=useState<MethodReference|null>(null),[resume,setResume]=useState(false),[adopting,setAdopting]=useState<Topic|null>(null);
  const [attempted,setAttempted]=useState<string[]>([]),[fieldErrors,setFieldErrors]=useState<{field:string;message:string}[]>([]),[notice,setNotice]=useState(false),[feedback,setFeedback]=useState(''),[working,setWorking]=useState(false),[tablesOpen,setTablesOpen]=useState(false),[outputOpen,setOutputOpen]=useState(false);
  const [saveFailed,setSaveFailed]=useState(false),[leaveBlocked,setLeaveBlocked]=useState(false),[leaving,setLeaving]=useState(false);
  const [stagedInput,setStagedInput]=useState(false);
  const [tablesDirty,setTablesDirty]=useState(false),[outputDirty,setOutputDirty]=useState(false),[registrationDirty,setRegistrationDirty]=useState(false),[shapeDirty,setShapeDirty]=useState(false);
  const serial=useRef(0),localRef=useRef(local),extraRef=useRef(extra),host=useRef(state.draft),operation=useRef(false),alive=useRef(true),identity=useRef(state.draft?.form_draft_id);
  const mainRef=useRef<HTMLElement>(null);
  useLayoutEffect(()=>{const main=mainRef.current;if(!main)return;
    const measure=()=>{const box=main.getBoundingClientRect();if(!box.width)return;main.style.setProperty('--bl-footer-left',box.left+36+'px');main.style.setProperty('--bl-footer-width',box.width-72+'px');};
    measure();const observer=typeof ResizeObserver==='undefined'?null:new ResizeObserver(measure);observer?.observe(main);window.addEventListener('resize',measure);
    return()=>{observer?.disconnect();window.removeEventListener('resize',measure);};},[]);
  localRef.current=local;extraRef.current=extra;host.current=state.draft;
  const tableSave=useRef<()=>Promise<boolean>>(async()=>true),outputSave=useRef<()=>Promise<boolean>>(async()=>true),registrationSave=useRef<()=>Promise<boolean>>(async()=>true);
  const registerTable=useCallback((fn:()=>Promise<boolean>)=>{tableSave.current=fn;},[]),registerOutput=useCallback((fn:()=>Promise<boolean>)=>{outputSave.current=fn;},[]),registerRegistration=useCallback((fn:()=>Promise<boolean>)=>{registrationSave.current=fn;},[]);
  const shapeDirtyRef=useRef(false);
  const reportShapeDirty=useCallback((dirty:boolean)=>{
    shapeDirtyRef.current=dirty;setShapeDirty(dirty);
  },[]);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  useEffect(()=>{const d=state.draft;if(!d)return;if(identity.current&&identity.current!==d.form_draft_id){serial.current++;suggestionGeneration.current++;setMetadataIdentity(d.form_draft_id);setSuggestion(null);setSuggestError('');setSuggesting(false);setBatch(null);const f=d.form as AbilityAuthoringFormInput;setName(suggestedName(f,recordOnly));setRequirement(f.authoring_questions?.original_requirement||'');setMaterial(d.questionnaire?.light_material||defaultMaterial);setSelected(f.basis_file_ids);setLocal({});setExtra({});setNotice(false);setFieldErrors([]);setPage(hasCompleteCheckpoint(d)?4:2);setCurrent('C1');setTablesOpen(false);setOutputOpen(false);setTablesDirty(false);setOutputDirty(false);setRegistrationDirty(false);}if(!identity.current)setMetadataIdentity(d.form_draft_id);identity.current=d.form_draft_id;setReferences(d.questionnaire?.reference_options||[]);},[state.draft?.form_draft_id,state.draft?.revision,recordOnly,defaultMaterial]);
  useEffect(()=>{if(!feedback)return;const timer=setTimeout(()=>setFeedback(''),3200);return()=>clearTimeout(timer);},[feedback]);
  const draft=state.draft,q=draft?.questionnaire;
  const simplified=q?.record_core_defaults??(recordOnly&&!draft);
  const savedComplete=hasCompleteCheckpoint(draft);
  const requiredKeys=simplified?requiredRecordKeys:coreOrder;
  const requiredCount=requiredKeys.length;
  const editingOptional=simplified&&optionalRecordKeys.includes(current);
  const visibleKeys=editingOptional?optionalRecordKeys:requiredKeys;
  function raw(key:CoreKey):CoreAnswer {return local[key]||q?.core_questions?.find(x=>x.key===key)?.core_answer||blankCore(key);}
  const aspectAnswer=raw('C1');const aspects=aspectAnswer.key==='C1'?aspectAnswer.aspects:[];const labelAnswer=raw('C10');
  const defaultLabels=q?.core_questions?.find(r=>r.key==='C10'&&r.using_general_default)?.confirmation?.core_answer;
  const labels=defaultLabels?.key==='C10'?defaultLabels.labels:labelAnswer.key==='C10'?labelAnswer.labels:[];
  function value(key:CoreKey):CoreAnswer {return syncGapScope(raw(key),aspects,simplified);}
  const values=Object.fromEntries(coreOrder.map(k=>[k,value(k)])) as Record<CoreKey,CoreAnswer>;
  const valuesRef=useRef(values);valuesRef.current=values;
  const materialDirty=material!==(q?.light_material||defaultMaterial);
  const metadataDirty=name!==suggestedName(initial,recordOnly)||requirement!==(initial.authoring_questions?.original_requirement||'')||materialDirty||lightSignature(selected)!==lightSignature(initial.basis_file_ids);
  const coreInputChanged=(key:CoreKey)=>lightSignature(raw(key))!==lightSignature(q?.core_questions?.find(x=>x.key===key)?.core_answer||blankCore(key));
  function directlyChanged(key:CoreKey):boolean {
    const a=raw(key);
    return coreInputChanged(key)
      ||((key==='C1'||key==='C2')&&requirement!==(initial.authoring_questions?.original_requirement||''))
      ||(key==='C2'&&materialDirty)
      ||(a.key==='C3'&&a.standards.some(s=>aspects.some(x=>x.id===s.aspect_id)&&(s.mode==='reference'||s.mode==='combined'&&s.parts.includes('reference'))&&s.file_ids.some(id=>!selected.includes(id))));
  }
  function changed(key:CoreKey,seen:CoreKey[]=[]):boolean {
    if(seen.includes(key))return false;
    return directlyChanged(key)||coreDependencies(values[key]).some(dep=>changed(dep,[...seen,key]));
  }
  const status=(key:CoreKey)=>{
    const row=q?.core_questions?.find(x=>x.key===key);
    return row?.using_general_default?defaultAppliedLabel:lightStatus(row?.status,changed(key));
  };
  const pending=requiredKeys.filter(k=>!['已确认','不涉及'].includes(status(k)));
  const confirmed=requiredCount-pending.length;
  const coreComplete=q?.core_complete===true&&!pending.length;
  const defaultCount=q?.core_questions?.filter(row=>row.using_general_default).length??0;
  const progressText=simplified
    ? `核心 ${confirmed}/${requiredCount} 已确认，${defaultCount===optionalRecordKeys.length?'其余按默认':'其余见进阶'}`
    : `已确认 ${confirmed}/${requiredCount}`;
  const extraChanged=Object.entries(extra).some(([t,text])=>text!==(q?.supplements?.find(s=>s.topic===t)?.text||''));
  const dirty=metadataDirty||coreOrder.some(coreInputChanged)||extraChanged||tablesDirty||outputDirty||registrationDirty||shapeDirty||state.dirty||stagedInput;
  const hasStagedInput=useCallback(()=>!!mainRef.current?.querySelector('[data-authoring-staged="pending"]'),[]);
  const editing=page!==4;
  useLayoutEffect(()=>{
    const main=mainRef.current;
    if(!main)return;
    const sync=()=>setStagedInput(hasStagedInput());
    sync();
    const observer=new MutationObserver(sync);
    observer.observe(main,{subtree:true,childList:true,attributes:true,attributeFilter:['data-authoring-staged']});
    return ()=>observer.disconnect();
  },[editing,hasStagedInput]);
  useEffect(()=>{if(!dirty)setLeaveBlocked(false);},[dirty]);
  // Input events invalidate in-flight previews. Saved comparisons determine dirtiness.
  function trackInput(){serial.current++;}
  const locked=working||state.busy||state.loading||state.conflict||state.currentLoadFailed;
  const canOpenTrial=savedComplete&&!dirty&&!locked;
  // One automatic attempt per original description in this mounted workspace.
  // Existing writing and confirmations never trigger a new model call.
  useEffect(()=>{
    if(!recordOnly||page!==2||!draft||metadataIdentity!==draft.form_draft_id||!q||locked||!requirement.trim()||draft.authoring_checkpoint||draft.creation_seed?.entry.original_text===requirement)return;
    const token=draft.form_draft_id+'\n'+requirement;
    if(suggestionAttempts.current.has(token)||requiredKeys.some(k=>{
      const row=q.core_questions?.find(r=>r.key===k);
      return row?.confirmation||lightSignature(row?.core_answer||blankCore(k))!==lightSignature(blankCore(k))||!!localRef.current[k];
    }))return;
    suggestionAttempts.current.add(token);const seq=serial.current,id=draft.form_draft_id,source=requirement,generation=++suggestionGeneration.current;
    setSuggesting(true);setSuggestError('');
    void draftAuthoringLightFromText(source,simplified).then(result=>{
      if(!alive.current||identity.current!==id||serial.current!==seq||generation!==suggestionGeneration.current||requirementRef.current!==source||result.original_text!==source)return;
      if(result.fallback){setSuggestError('没能整理好建议。原话已保留，可以直接填写，也可以重新整理。');return;}
      const candidates=Object.fromEntries(result.answers.filter(a=>requiredKeys.includes(a.key)&&lightSignature(a)!==lightSignature(blankCore(a.key))).map(a=>[a.key,a]));
      localRef.current={...localRef.current,...candidates};setLocal(localRef.current);setSuggestion(result);
    }).catch(()=>{if(alive.current&&identity.current===id&&serial.current===seq&&generation===suggestionGeneration.current&&requirementRef.current===source)setSuggestError('没能整理好建议。原话已保留，可以直接填写，也可以重新整理。');})
      .finally(()=>{if(alive.current&&identity.current===id&&generation===suggestionGeneration.current)setSuggesting(false);});
  },[recordOnly,simplified,page,draft?.form_draft_id,draft?.revision,requirement,metadataIdentity,locked,suggestRetry]);
  useEffect(()=>{setSuggestion(current=>current?.original_text===requirement?current:null);setBatch(null);},[requirement]);
  const errorRef=useRef<HTMLDivElement>(null),noticeRef=useRef<HTMLDivElement>(null),titleRef=useRef<HTMLHeadingElement>(null);
  useEffect(()=>{if(fieldErrors.length||state.error)errorRef.current?.focus();},[fieldErrors,state.error]);
  useEffect(()=>{if(notice)noticeRef.current?.focus();},[notice]);
  const [focusRequest,setFocusRequest]=useState<{id:string}|null>(null);
  // Focus after React has committed the requested row, before the next input.
  // A later request replaces an earlier one; no queued frame can steal focus.
  useLayoutEffect(()=>{if(!focusRequest)return;const target=document.getElementById(focusRequest.id);if(!target)return;
    for(let node:HTMLElement|null=target;node;node=node.parentElement)if(node.tagName==='DETAILS')(node as HTMLDetailsElement).open=true;
    target.focus();},[focusRequest]);
  const focus=(id:string)=>setFocusRequest({id});
  const canLeave=useCallback(()=>{
    if(!dirty&&!hasStagedInput()&&!shapeDirtyRef.current)return true;
    setLeaveBlocked(true);
    setFocusRequest({id:'light-leave-warning'});
    return false;
  },[dirty,hasStagedInput]);
  useAuthoringLeaveGuard(dirty,canLeave);
  function leave(action:()=>Promise<void>){
    if(!canLeave())return;
    void act(async()=>{
      setLeaving(true);
      try{await action();}finally{if(alive.current)setLeaving(false);}
    });
  }
  function selectDraft(id:string){
    setResume(false);
    if(canLeave())onLoad(id);
  }
  function edit(a:CoreAnswer){serial.current++;localRef.current={...localRef.current,[a.key]:a};setLocal(localRef.current);setFieldErrors([]);setFeedback('');}
  function editExtra(topic:Topic,text:string){serial.current++;extraRef.current={...extraRef.current,[topic]:text};setExtra(extraRef.current);}
  function meta(fn:()=>void){serial.current++;fn();setAttempted([]);}
  async function reload(id:string){
    const d=await state.load(id);if(!d||!alive.current)return;
    const f=d.form as AbilityAuthoringFormInput;
    serial.current++;suggestionGeneration.current++;setMetadataIdentity(d.form_draft_id);setSuggesting(false);setSuggestion(null);setSuggestError('');setBatch(null);
    setName(suggestedName(f,recordOnly));setRequirement(f.authoring_questions?.original_requirement||'');
    setMaterial(d.questionnaire?.light_material||defaultMaterial);setSelected(f.basis_file_ids);
    localRef.current={};extraRef.current={};setLocal({});setExtra({});setNotice(false);setFieldErrors([]);setAttempted([]);setLeaveBlocked(false);
    setTablesOpen(false);setOutputOpen(false);setTablesDirty(false);setOutputDirty(false);setRegistrationDirty(false);reportShapeDirty(false);
  }
  function go(key:CoreKey){setCurrent(key);setPage(2);setFieldErrors([]);setNotice(false);focus('light-question-title');}
  async function flush():Promise<AuthoringFormDraft|undefined> {
    const capturedLocal=structuredClone(localRef.current),capturedExtra={...extraRef.current};
    const captured={...structuredClone(valuesRef.current),...capturedLocal};
    const scope=captured.C1;
    if(scope.key==='C1')captured.C9=syncGapScope(captured.C9,scope.aspects,simplified);
    const base=(host.current?.form||state.form) as AbilityAuthoringFormInput;
    const next={...base,name,processing:material==='record'?'encounter' as const:'material' as const,basis_file_ids:selected,
      authoring_questions:base.authoring_questions||{schema_version:'authoring_questions/v3' as const,original_requirement:requirement}};
    if(lightSignature(next)!==lightSignature(state.form))state.change(next);
    const edits:QuestionnaireEdit[]=[];
    if(requirement!==(base.authoring_questions?.original_requirement||''))edits.push({action:'requirement',text:requirement});
    if(material!==(host.current?.questionnaire?.light_material||''))edits.push({action:'light_material',text:material});
    for(const key of coreOrder){const server=host.current?.questionnaire?.core_questions?.find(r=>r.key===key)?.core_answer||blankCore(key);if(lightSignature(captured[key])!==lightSignature(server))edits.push({action:'core_answer',core_answer:captured[key]});}
    for(const [topic,text] of Object.entries(capturedExtra))if(text!==(host.current?.questionnaire?.supplements?.find(s=>s.topic===topic)?.text||''))edits.push({action:'supplement',topic:topic as Topic,text});
    if(!edits.length&&host.current&&lightSignature(next)===lightSignature(base)){
      setSaveFailed(false);return host.current;
    }
    const result=await state.editQuestions(edits);
    if(!result||!alive.current)return;
    host.current=result;setSaveFailed(false);
    // Only clear inputs that are exactly the submitted values. A late response
    // cannot replace typing made while the request was in flight.
    localRef.current=Object.fromEntries(Object.entries(localRef.current).filter(([key,a])=>lightSignature(a)!==lightSignature(capturedLocal[key as CoreKey])));
    extraRef.current=Object.fromEntries(Object.entries(extraRef.current).filter(([t,text])=>text!==capturedExtra[t as Topic]));
    setLocal(localRef.current);setExtra(extraRef.current);
    return result;
  }
  async function act(fn:()=>Promise<void>){if(operation.current||state.conflict||state.currentLoadFailed)return;operation.current=true;setWorking(true);try{await fn();}finally{operation.current=false;if(alive.current)setWorking(false);}}
  async function saveDraft(){await act(async()=>{
    const saved=await flush();
    if(!saved||!await registrationSave.current()||!await tableSave.current()||!await outputSave.current()){
      if(alive.current)setSaveFailed(true);
      return;
    }
    if(!alive.current)return;
    setFeedback('草稿已保存；未确认的内容仍需逐题确认。');
  });}
  function checkIntro(){const errors=[];if(!name.trim()||name==='未命名能力')errors.push('name');if(!requirement.trim())errors.push('requirement');if(!material)errors.push('material');setAttempted(errors);if(errors.length){focus('light-intro-'+errors[0]);return false;}return true;}
  async function confirmCurrent(){await act(async()=>{const seq=serial.current,result=await flush();if(!result||seq!==serial.current)return;const row=result.questionnaire?.core_questions?.find(r=>r.key===current);if(!row)return;
    if(row.errors.length){setFieldErrors(row.errors);return;}const saved=await state.confirmQuestion(row);if(!saved||!alive.current||seq!==serial.current)return;
    setFeedback('“'+coreCopy[current].title+'”已确认'+(saved.questionnaire?.core_questions?.find(r=>r.key===current)?.status==='confirmed_not_applicable'?'为不涉及':'')+'。');
    if(editingOptional)return;
    const next=requiredKeys[requiredKeys.indexOf(current)+1];
    if(simplified&&saved.questionnaire?.core_complete || !next&&saved.questionnaire?.core_complete){setPage(3);focus('light-page-title');}
    else if(next){setCurrent(next);focus('light-question-title');}
    else setNotice(true);});}
  async function reviewSuggestions(){if(!draft||!suggestion||suggestion.original_text!==requirement)return;await act(async()=>{
    const seq=serial.current,id=draft.form_draft_id,result=await flush();if(!result||!alive.current||seq!==serial.current||identity.current!==id)return;
    setBatch({id,requirement,serial:seq,rows:requiredKeys.flatMap(key=>{const row=result.questionnaire?.core_questions?.find(r=>r.key===key);return !row||row.status.startsWith('confirmed')?[]:[{key,answer:structuredClone(row.core_answer),readback:row.readback,source:suggestion.sources?.[key]||'',missing:row.errors.filter(e=>!['dependencies','advanced_dependencies'].includes(e.field))}];})});
  });}
  async function confirmSuggestions(){if(!batch)return;const displayed=batch;await act(async()=>{
    if(displayed.serial!==serial.current||identity.current!==displayed.id||requirement!==displayed.requirement){setBatch(null);return;}
    let saved=await flush(),count=0;
    for(const item of displayed.rows){
      if(!saved||!alive.current||identity.current!==displayed.id||serial.current!==displayed.serial)break;
      const row=saved.questionnaire?.core_questions?.find(r=>r.key===item.key);
      if(!row||lightSignature(row.core_answer)!==lightSignature(item.answer)||row.readback!==item.readback){setFeedback('填写内容已有变化，请重新核对建议后确认。');break;}
      if(row.errors.length||lightSignature(item.answer)===lightSignature(blankCore(item.key)))continue;
      const confirmed=await state.confirmQuestion(row);if(!confirmed)break;saved=confirmed;host.current=confirmed;count++;
    }
    if(alive.current){setBatch(null);setFeedback(`已确认 ${count} 项；原话没说清的部分仍需补充和确认。`);}
  });}
  async function finish(){await act(async()=>{const seq=serial.current,result=await flush();if(!result||seq!==serial.current)return;if(!result.questionnaire?.requirements_complete){if(result.questionnaire?.metadata_errors?.length){setPage(1);checkIntro();}else{setNotice(true);setPage(2);}return;}const saved=await state.completeQuestions();if(hasCompleteCheckpoint(saved)&&alive.current&&seq===serial.current){setPage(5);setFeedback('完整草稿已保存。');focus('light-page-title');}});}
  function openPage(next:number){if(next>1&&(!name.trim()||!requirement.trim()||!material)){setPage(1);checkIntro();return;}if(next===4&&(!canLeave()||!canOpenTrial))return;if(next===3&&confirmed<requiredCount){setPage(2);setNotice(true);return;}setNotice(false);setFieldErrors([]);setPage(next);focus('light-page-title');}
  const available=references.filter(f=>selected.includes(f.file_id)).map(f=>({...f,category:documentTypeLabel(f.category),version_label:referenceVersionLabel(f.version_label)}));
  const readback=renderCore(values[current],aspects,labels,available,simplified);
  const activeRow=q?.core_questions?.find(r=>r.key===current);
  const suggestionSource=suggestion?.sources?.[current]||activeRow?.suggested_basis_source;
  const changedUpstream=coreDependencies(values[current]).find(k=>changed(k));
  const metadataComplete=!!name.trim()&&name!=='未命名能力'&&!!requirement.trim()&&!!material;
  const detailDirty=tablesDirty||outputDirty||registrationDirty;
  // Confirmations already account for changed core answers and dependencies.
  // Complete saves current metadata itself; an unsaved name is not a blocker.
  const extraText=(t:Topic)=>extra[t]??q?.supplements?.find(s=>s.topic===t)?.text??'';
  const extraEffective=(t:Topic)=>{const s=q?.supplements?.find(s=>s.topic===t);return s?.status==='confirmed_author'&&extraText(t)===s.text;};
  const outputPending=!!draft?.creation_seed?.sections.output&&!!extraText("T8").trim()&&
    (q?.output_confirmation_required===true||!extraEffective("T8"));
  const completeReady=coreComplete&&metadataComplete&&!detailDirty&&!outputPending;
  const completionReason=state.conflict?'这份草稿在别处改过了，请先重新读取并比较。':state.currentLoadFailed?'草稿没有读取成功，请先重新读取。':locked?'正在保存，请稍候。':!metadataComplete?'名称、检查需求或材料类型还没填完整。':pending.length?`还有 ${pending.length} 件事需要确认。`:outputPending?'请先确认输出要求。':detailDirty?'进阶中还有未保存的填写内容，请先保存草稿或回去补全。':'';
  function handleCompletionIssue(){if(state.conflict||state.currentLoadFailed){focus('light-save-error');setNotice(false);return;}if(!metadataComplete){setPage(1);checkIntro();return;}if(outputPending&&!pending.length){openPage(3);focus('light-output-requirement');return;}if(detailDirty){setPage(2);setTablesOpen(true);setOutputOpen(outputDirty);focus('light-advanced-details');return;}go(pending[0]||'C1');setNotice(true);}
  function completionHelp(){return completionReason?<div className="bl-completion-help"><p>{completionReason}</p>{!working&&!state.busy&&<Button variant="ghost" onClick={handleCompletionIssue}>去处理</Button>}</div>:null;}
  const saveState=locked?'正在保存…':dirty?'有更改未保存':draft?'已保存':'尚未保存';
  const extraCount=(Object.keys(topics) as Topic[]).filter(extraEffective).length;
  const adoptedRows=q?.advanced_readback||[];
  if(page===4&&draft&&savedComplete)return <><BridgeWorkspace key={draft.form_draft_id} draft={draft} returnTo={returnTo}
    onDraft={state.receiveSaved} onRecordPreview={state.recordPreview} onNavigate={target=>setPage(target===1?1:target===2?2:5)}
    onEdit={key=>{setPage(2);if(key)setCurrent(key);focus('light-question-title');}}/></>;

  return <><Header breadcrumbs={[{label:'能力',href:returnTo},{label:'创建能力'}]}/><style>{lightAuthoringStyles}</style><a className="bl-skip" href="#light-filling">跳到填写区域</a>
    <main ref={mainRef} className="b1-light" id="light-filling" onInputCapture={trackInput} onChangeCapture={trackInput}><div className="bl-page-head"><div><h1 id="light-page-title" tabIndex={-1}>{page===1?'先说说，你想检查什么':page===2?'核对与补充':page===3?'系统会这样理解你的要求':page===5?'看结果样子':'创建完成'}</h1>
      <p>{page===1?'一句话写清需求，再选需要参考的资料。':page===2?'把主要做法说清楚，就可以保存完整草稿。':page===3?'下面逐条列出你确认的检查要求，保存前再看一遍。':page===5?'下面是样式示例，还没有开始检查。':'主要要求已经保存，你可以随时回来修改。'}</p></div><div className="bl-row">{onReviseRequirement&&<Button variant="ghost" disabled={locked} onClick={()=>leave(onReviseRequirement)}>修改我的要求</Button>}<Button variant="ghost" asChild><a href={returnTo}>返回</a></Button><Button variant="outline" disabled={locked} onClick={()=>{if(canLeave())setResume(true);}}>继续填写</Button></div></div>
      <StepNav step={page===1?1:page===5?3:2} states={{1:draft?'done':'todo',2:coreComplete?'done':'todo',3:savedComplete?'done':'todo',4:'todo'}} notes={{}} onOpen={target=>{if(target===3)setPage(5);else openPage(target===4?4:target);}} />
      {page===2&&(recordOnly&&onBatch||onSingle)&&<div className="bl-row">
        {recordOnly&&onBatch&&<Button variant="outline" size="sm" disabled={locked} onClick={()=>leave(onBatch)}>改做批量</Button>}
        {onSingle&&<Button variant="outline" size="sm" disabled={locked} onClick={()=>leave(onSingle)}>改做单份</Button>}
        <span>会另建一份草稿，当前问卷保留在草稿列表。</span>
      </div>}
      <div role="status" aria-live="polite" className="sr-only">{saveState}</div>{feedback&&<div className="bl-toast" role="status">{feedback}</div>}
      {!!q?.upgrade_notices?.length&&<div className="bl-callout bl-warning" role="status">{q.upgrade_notices.map(text=><p key={text}>{text}</p>)}</div>}
      {leaveBlocked&&dirty&&<p id="light-leave-warning" tabIndex={-1} role="alert" className="bl-callout bl-warning">
        {shapeDirty?'结果样式还有未保存的填写。请补全后点“采用结果样式”，再离开。':
          stagedInput?'还有条款说明未放入本题候选。请放入本题候选后保存草稿，或清空暂存输入。':'还有未保存的填写。请先保存草稿，再离开。'}
      </p>}
      {saveFailed&&<p role="alert" className="bl-callout bl-error">当前填写没有保存成功，仍在这份问卷里。请重试。</p>}
      {state.error&&<div id="light-save-error" ref={errorRef} tabIndex={-1} role="alert" className="bl-callout bl-error bl-notice"><p>{state.error}</p>{state.conflict&&<p>保存内容已变化，当前填写仍保留。请先复制要保留的文字，再重新读取比较。<Button variant="outline" disabled={state.loading} onClick={()=>{if(draft&&window.confirm('重新读取会替换当前填写。请先复制要保留的文字。'))void reload(draft.form_draft_id);}}>读取服务器内容以比较</Button></p>}{state.loadFailedId&&<Button variant="outline" disabled={state.loading} onClick={()=>{const id=state.loadFailedId!;if(draft&&id!==draft.form_draft_id)selectDraft(id);else void reload(id);}}>重新读取草稿</Button>}</div>}
      {page===2&&draft?.creation_seed&&<details className="bl-callout"><summary>查看原话和已整理的内容</summary>
        <p className="whitespace-pre-wrap">{draft.creation_seed.entry.original_text}</p>
        <dl>{Object.entries({purpose:'用途',input:'输入说明',checks:'检查内容',steps:'步骤',output:'输出要求',basis:'依据',notes:'其他'}).map(([key,label])=>
          <div key={key}><dt>{label}</dt><dd className="whitespace-pre-wrap">{draft.creation_seed?.sections[key as keyof typeof draft.creation_seed.sections] || "待补充"}</dd></div>)}</dl>
        {extraText("T8").trim()&&!extraEffective("T8")&&<p>输出要求仍待确认。先核对前三项，再确认输出要求。</p>}
      </details>}
      {notice&&<div ref={noticeRef} tabIndex={-1} role="status" className="bl-callout bl-warning bl-notice"><div className="bl-between"><strong>还有 {pending.length} 件事没确认</strong><div className="bl-row"><Button variant="outline" onClick={()=>go(pending[0]||'C1')}>去第一件</Button><Button variant="ghost" disabled={locked} onClick={()=>void saveDraft()}>先保存草稿</Button></div></div><details><summary>展开查看明细</summary>{pending.map(k=><button type="button" key={k} onClick={()=>go(k)}>{coreCopy[k].title} · {status(k)==='需要重新确认'?'需要重新确认':'待确认'}</button>)}</details></div>}
      {page===5&&<><AuthoringResultPreview/><div className="bl-footer"><Button variant="outline" onClick={()=>openPage(2)}>返回核对做法</Button><Button disabled={!canOpenTrial} onClick={()=>openPage(4)}>下一步：试一试并发布</Button></div>{!savedComplete&&<p>请回到核对做法，完成确认并保存草稿。</p>}{savedComplete&&dirty&&<p>有更改尚未保存，请回到核对做法保存草稿。</p>}</>}
      <fieldset disabled={leaving||state.loading} className="contents">
      {page===1&&<><div className="bl-intro"><section className="bl-card"><div className="bl-card-head"><h2>把工作要求写下来</h2><p>{simplified?'后面只需确认检查方面、范围和判断标准。':'不必一次写全，后面会分成 10 件事核对。'}</p></div><div className="bl-card-body">
        <LightText id="light-intro-name" area={false} label="给这项工作起个名字" placeholder="填写便于辨认的名称" value={name} invalid={attempted.includes('name')} errorId="intro-name-error" onChange={v=>meta(()=>setName(v))}/>{recordOnly&&!initial.name.trim()&&name&&<p className="bl-help-text">名称根据原话建议，可以直接修改。</p>}{attempted.includes('name')&&<p id="intro-name-error" className="text-danger-fg">请给这项工作起个名字。</p>}
        <LightText id="light-intro-requirement" label="你希望完成什么检查？" placeholder="写清要查什么、希望得到什么结果。" value={requirement} invalid={attempted.includes('requirement')} errorId="intro-requirement-error" onChange={v=>meta(()=>setRequirement(v))}/>{attempted.includes('requirement')&&<p id="intro-requirement-error" className="text-danger-fg">请先写一句你希望完成的检查。</p>}
        <label className="bl-field" htmlFor="light-intro-material"><span>以后会用到什么材料？</span><select id="light-intro-material" disabled={recordOnly} value={material} aria-required="true" aria-invalid={attempted.includes('material')||undefined} aria-describedby={attempted.includes('material')?'intro-material-error':undefined} onChange={e=>meta(()=>setMaterial(e.target.value))}><option value="">请选择材料类型</option><option value="record">病历资料</option><option value="report">检验报告</option><option value="prescription">处方记录</option><option value="other">其他材料</option></select></label>{attempted.includes('material')&&<p id="intro-material-error" className="text-danger-fg">请选择以后会用到的材料类型。</p>}
        <div className="bl-divider"/><div className="bl-between"><h3>依据资料 <small>可选</small></h3><Button variant="outline" disabled={locked} onClick={()=>setPicker(true)}>选择资料</Button></div><p className="bl-help-text">先放在这里，后面再决定每个方面怎么用。</p><div className="bl-stack" style={{marginTop:16}}>{selected.length?selected.map(id=>{const f=available.find(f=>f.file_id===id);return <div className="bl-reference" key={id}><FileText size={20}/><div className="bl-grow"><strong>{f?.name||'资料当前无法读取'}</strong><p>{f?.version_label||'请重新选择可用资料'}</p></div><Button variant="ghost" onClick={()=>setViewing(f||null)} disabled={!f}>查看说明</Button><Button variant="ghost" size="icon" aria-label={'移除'+(f?.name||'所选资料')} onClick={()=>meta(()=>setSelected(v=>v.filter(x=>x!==id)))}><Trash2 size={16}/></Button></div>;}):<div className="bl-empty">还没有选择依据资料<p className="bl-help-text">也可以使用记录中自带的标准，或自己写主要判断标准。</p></div>}</div>
      </div></section><aside className="bl-card bl-aside"><h3>把熟悉的做法，变成可重复的检查</h3><ol><li>先说这次想做什么。</li><li>确认范围、标准和主要处理办法。</li><li>看一遍整理好的内容，再保存。</li></ol><p className="bl-callout">不必补齐所有细节。进阶内容可以以后再写。</p></aside></div>
        <div className="bl-footer"><div><p>{saveState}</p><p>可中途保存再继续。</p></div><div className="bl-footer-actions"><span/><Button variant="outline" disabled={locked} onClick={()=>void saveDraft()}>保存草稿</Button><Button disabled={locked} onClick={()=>{if(checkIntro())void act(async()=>{const d=await flush();if(d){setPage(2);focus('light-question-title');}});}}>下一步：核对与补充</Button></div></div></>}
      <div hidden={page!==2}>
        {recordOnly&&(!simplified||!coreComplete)&&<section className="bl-callout" aria-label="按原话整理的建议">
          <p>{suggesting?'正在按你的原话整理建议…':suggestion?'已按原话预填。助手建议，待你确认；没有提到的内容仍留空。':'已填写的内容仍需你确认。'}</p>
          {suggestError&&<p role="alert">{suggestError}</p>}
          {suggestError&&<Button variant="outline" disabled={locked||suggesting} onClick={()=>{if(draft){suggestionAttempts.current.delete(draft.form_draft_id+'\n'+requirement);setSuggestRetry(n=>n+1);}}}>重新整理建议</Button>}
          {suggestion&&<Button variant="outline" disabled={locked||suggesting} onClick={()=>void reviewSuggestions()}>确认已补全的建议</Button>}
        </section>}
        <div className="bl-progress"><strong>{progressText}</strong><div className="bl-track" role="progressbar" aria-label="已确认的主要要求" aria-valuemin={0} aria-valuemax={requiredCount} aria-valuenow={confirmed}><div className="bl-fill" style={{width:(confirmed/requiredCount*100)+'%'}}/></div><span className="bl-help-text">{simplified?'默认做法可在进阶里修改':'“不涉及”也需要确认'}</span></div>
        <div className="bl-workspace"><aside className="bl-question-nav"><div className="bl-nav-head">{simplified?'要确认的 3 件事':'要确认的 10 件事'}</div>{requiredKeys.map((k,i)=>{const s=status(k),cls=s==='已确认'?'confirmed':s==='不涉及'?'na':s==='需要重新确认'?'stale':'';return <div key={k}>{!simplified&&[0,3,8].includes(i)&&<div className="bl-nav-group">{i===0?'确定任务':i===3?'说明检查办法':'约定结果'}</div>}<button type="button" className={'bl-nav-question '+cls} aria-current={current===k?'true':undefined} aria-label={coreCopy[k].title+'，'+s} onClick={()=>go(k)}><span className="bl-nav-num">{s==='已确认'?<Check size={12}/>:s==='不涉及'?<Minus size={12}/>:s==='需要重新确认'?<Clock3 size={12}/>:String(i+1).padStart(2,'0')}</span><span className="bl-grow">{coreCopy[k].title}</span>{s!=='待填写'&&<span className="bl-nav-state">{s==='需要重新确认'?'重新确认':s}</span>}</button></div>;})}
          <div className="bl-nav-save"><Button variant={completeReady?'default':'outline'} disabled={locked||!completeReady} onClick={()=>void finish()}>{completeReady?'完成并保存':pending.length?`还差 ${pending.length} 件`:'完成并保存'}</Button><p className="bl-help-text">{completeReady?(simplified?'3 件主要要求已确认，可以完成保存。':'10 件事已确认，可以完成保存。'):'逐项确认后，就能完成保存。'}</p>{completionHelp()}<Button variant="ghost" disabled={locked} onClick={()=>openPage(3)}>查看已确认内容</Button>{pending.length>0&&<Button variant="ghost" onClick={()=>setNotice(true)}>查看未确认项</Button>}</div></aside>
          <div><section className="bl-card bl-question" key={current}><div className="bl-question-head"><div className="bl-between"><span className="bl-help-text">{coreCopy[current].title}</span><span className={'bl-status '+(['已确认',defaultAppliedLabel].includes(status(current))?'confirmed':status(current)==='不涉及'?'na':status(current)==='需要重新确认'?'stale':'')}>{['已确认',defaultAppliedLabel].includes(status(current))?<Check size={13}/>:status(current)==='不涉及'?<Minus size={13}/>:status(current)==='需要重新确认'?<Clock3 size={13}/>:<PencilLine size={13}/>} {status(current)}</span></div><h2 id="light-question-title" tabIndex={-1} ref={titleRef}>{coreCopy[current].question}</h2><p>{coreCopy[current].why}</p></div>
            <div className="bl-card-body">
              {recordOnly&&!editingOptional&&!['已确认','不涉及'].includes(status(current))&&<div className="bl-callout">
                {suggestionSource&&<><strong>助手建议，待你确认</strong><p className="whitespace-pre-wrap">对应原话：{suggestionSource}</p></>}
                {current==='C2'&&!suggestionSource&&<details><summary>查看原话</summary><p className="whitespace-pre-wrap">{requirement}</p></details>}
                {!suggestionSource&&lightSignature(values[current])!==lightSignature(blankCore(current))&&<strong>待确认内容</strong>}
                {suggestion?.missing[current]?.length&&lightSignature(raw(current))===lightSignature(suggestion.answers.find(a=>a.key===current)||blankCore(current))? <><p>{suggestion.sources?.[current]?'原话已提到这部分，还有内容需要你补充或确认。':['C5','C6','C7','C8'].includes(current)?'原话没提到，需要你补充或选“没有”':'原话没提到，需要你补充。'}</p><ul>{suggestion.missing[current].map((e,i)=><li key={i}>{e.message}</li>)}</ul>{['C5','C6','C7','C8'].includes(current)&&<p className="bl-help-text">如本项确实没有额外要求，可选择题目中的“不涉及”；仍需你确认。</p>}{current==='C3'&&<p className="bl-help-text">请补充判断依据，或选择要使用的依据资料。</p>}</>:null}
              </div>}
              <details className="bl-help"><summary>写法提示</summary><div><p>{coreCopy[current].hint}</p><p className="bl-help-text">可照着句式，用自己的话填写；提示不会填入答案。</p></div></details>
              {status(current)==='需要重新确认'&&<p className="bl-callout bl-warning">{directlyChanged(current)?'你修改了这题的内容，请重新确认。原回答已保留。':changedUpstream?'“'+coreCopy[changedUpstream].title+'”改过了，请核对这里引用的做法是否仍适用。原回答已保留。':activeRow?.stale_reason||'这题引用的内容已经变化，请重新核对。原回答已保留。'}</p>}
              {fieldErrors.length>0&&<div ref={errorRef} id="light-field-errors" role="alert" tabIndex={-1} className="bl-callout bl-error">{fieldErrors.map((e,i)=><p key={i}>{e.message}</p>)}<p>补充后，再点“确认这一题”。已填写的内容会保留。</p></div>}
              {editingOptional&&activeRow?.default_readback&&<div className="bl-callout">
                <strong>通用做法</strong><p className="whitespace-pre-wrap">{formatReadbackForDisplay(activeRow.default_readback)}</p>
                {(directlyChanged(current)||lightSignature(raw(current))!==lightSignature(blankCore(current)))&&<Button variant="outline" disabled={locked} onClick={()=>void act(async()=>{edit(blankCore(current));await flush();})}>恢复通用做法</Button>}
              </div>}
              <LightCoreEditor plainRecordSources={simplified} key={current} answer={values[current]} onChange={edit} aspects={aspects} labels={labels} files={available} confirmedScopes={coreOrder.filter(k=>['已确认','不涉及',defaultAppliedLabel].includes(status(k)))} onGo={go} onSources={()=>{setPage(1);setPicker(true);}} onAdded={focus} invalidFields={fieldErrors.map(e=>e.field)} errorId="light-field-errors"/>
              {!!values[current].advanced_question_ids.length&&<div className="bl-callout"><h3>这里引用的补充</h3>{values[current].advanced_question_ids.map(id=><div className="bl-between" key={id}><p>{q?.questions.find(r=>r.question_id===id)?.prompt||'原补充当前无法读取'}</p><Button variant="outline" onClick={()=>edit({...values[current],advanced_question_ids:values[current].advanced_question_ids.filter(x=>x!==id)})}>取消这条引用</Button></div>)}<p className="bl-help-text">取消引用后，请用自己的话把主要办法写清楚，再确认这一题。</p></div>}
            </div><div className="bl-readback"><h3>系统会这样理解你的要求</h3><p>{readback}</p></div></section>
            <p className="bl-callout bl-detail-notice">细节可以以后再补。未补充的部分按已选标准和通常的判断方法处理，结果中会说明。</p>
            <details className="bl-optional" open={editingOptional||undefined}><summary>进阶（可选） <small>{extraCount?'已补充 '+extraCount+' 类':'可留到以后'}</small></summary><div className="bl-stack"><h3>这部分以后再补，先按通常的做法。</h3><p className="bl-muted">没有填写的细节，在你确定的范围内按已选标准和通常的判断方法处理；结果会标明“{generalNotice}”。</p>
              {simplified&&<div className="bl-stack">{optionalRecordKeys.map(key=>{
                const row=q?.core_questions?.find(question=>question.key===key);
                return <div className="bl-reference" key={key}><div className="bl-grow"><strong>{coreCopy[key].title}</strong>
                  {row?.using_general_default&&<small className="bl-status confirmed">{defaultAppliedLabel}</small>}
                  <p className="whitespace-pre-wrap">{formatReadbackForDisplay(row?.confirmation?.adopted_text||row?.default_readback)}</p>
                  {(directlyChanged(key)||row?.stale_reason)&&<small>有修改待确认</small>}</div>
                  <Button variant="outline" aria-label={'修改'+coreCopy[key].title} onClick={()=>go(key)}>修改</Button></div>;
              })}</div>}
              {(Object.keys(topics) as Topic[]).filter(t=>t!=="T8"||!draft?.creation_seed?.sections.output).map(t=><details className="bl-help" key={t}><summary>{topics[t]} <small>{extraEffective(t)?'已采用补充':extraText(t)?'有修改，当前按通常的判断方法':'按通常的判断方法'}</small></summary><div><LightText label="只补充这次需要明确的做法" optional value={extraText(t)} onChange={text=>editExtra(t,text)} help="可以只写一条；不需要把这一类全部填完。补充不能改变前面已确认的范围与结论。"/>
                {q?.supplements?.find(s=>s.topic===t)?.status==='stale'&&<p className="bl-callout bl-warning">原补充已改动，当前不采用；未重新采用前，这部分按通常的判断方法。</p>}<p className="bl-help-text">适用于当前检查方面；确认采用后会出现在最后的内容页。</p><Button variant="outline" disabled={locked} onClick={()=>{if(!extraText(t).trim()){setFeedback('先写一条补充做法；不填写也可以继续完成。');return;}setAdopting(t);}}>采用这条补充</Button></div></details>)}
              {draft&&<details id="light-advanced-details" tabIndex={-1} onToggle={e=>{if(e.currentTarget.open)setTablesOpen(true);}}><summary>按表格补充细节</summary>{tablesOpen&&<div className="space-y-4"><QuestionRegistration draft={draft} busy={locked} actions={state} onDirty={setRegistrationDirty} registerSave={registerRegistration}/><QuestionGroupChecklist draft={draft} names={Object.fromEntries(references.map(f=>[f.file_id,f.name]))} busy={locked} actions={state} onShape={()=>setOutputOpen(true)} onDirty={setTablesDirty} registerSave={registerTable} canLeave={canLeave}/>
                <details open={outputOpen} onToggle={e=>setOutputOpen(e.currentTarget.open)}><summary>结果栏目与排序</summary>{<QuestionGroupChecklist output draft={draft} names={Object.fromEntries(references.map(f=>[f.file_id,f.name]))} busy={locked} actions={state} onShape={()=>{}} onDirty={setOutputDirty} registerSave={registerOutput} canLeave={canLeave}/>}<ManualQuestionShape state={state} onDirty={reportShapeDirty} outputPreview={null} outputDirty={false}/></details></div>}</details>}
            </div></details><details className="bl-optional"><summary>系统统一处理（无需填写） <small>无需填写、无需确认</small></summary><div><Platform/></div></details>
          </div></div><div className="bl-footer"><div className="bl-footer-navigation"><Button variant="outline" disabled={visibleKeys.indexOf(current)===0||locked} onClick={()=>go(visibleKeys[visibleKeys.indexOf(current)-1])}>上一题</Button><Button variant="outline" disabled={visibleKeys.indexOf(current)===visibleKeys.length-1||locked} onClick={()=>go(visibleKeys[visibleKeys.indexOf(current)+1])}>下一题</Button><p>{editingOptional?'进阶（可选）':`第 ${visibleKeys.indexOf(current)+1} / ${requiredCount} 件`}</p></div><div className="bl-footer-actions"><span className="bl-help-text">{saveState}</span><Button variant="outline" disabled={locked} onClick={()=>void saveDraft()}>保存草稿</Button><Button disabled={locked||['已确认','不涉及'].includes(status(current))||editingOptional&&lightSignature(raw(current))===lightSignature(blankCore(current))} onClick={()=>void confirmCurrent()}>{editingOptional?'采用此项设置':'确认这一题'}</Button></div></div></div>
      {page===3&&<><div className="bl-summary"><div><section className="bl-card bl-summary-card"><div className="bl-between"><h2>任务概述</h2><Button variant="ghost" onClick={()=>openPage(1)}>修改需求</Button></div><h3>{name}</h3><p>{requirement}</p><div className="bl-divider"/><h3>已选择的资料</h3>{available.length?available.map(f=><p key={f.file_id}>{f.name}（{f.version_label}）</p>):<p className="bl-muted">未选择外部依据资料；判断标准按下方确认内容执行。</p>}</section>
        <section className="bl-card bl-summary-card"><h2>{simplified?'已确认的 3 件事和进阶做法':'已确认的 10 件事'}</h2><p className="bl-help-text">{simplified?'进阶中沿用通用做法的项目已标明。':'这里只写入当前有效的确认内容。'}</p>{q?.core_questions?.filter(r=>r.status.startsWith('confirmed')).map(r=><div className="bl-summary-item" key={r.key}><div className="bl-between"><h3>{r.title} <span className={'bl-status '+(r.status==='confirmed_not_applicable'&&!r.using_general_default?'na':'confirmed')}>{r.using_general_default?defaultAppliedLabel:r.status==='confirmed_not_applicable'?'不涉及':'已确认'}</span></h3><Button variant="ghost" aria-label={'修改'+r.title} onClick={()=>go(r.key)}>修改</Button></div><p>{formatReadbackForDisplay(r.confirmation?.adopted_text||r.readback)}</p></div>)}</section>
        {draft?.creation_seed?.sections.output&&<section className="bl-card bl-summary-card">
          <h2 id="light-output-requirement" tabIndex={-1}>输出要求</h2>
          <LightText label="希望在结果里看到什么" optional value={extraText("T8")}
            onChange={text=>editExtra('T8',text)}/>
          {extraEffective("T8")?<p>输出要求已确认。</p>:<p>请核对这段输出要求。确认后会写入试跑版本。</p>}
          <Button variant="outline" disabled={locked||!extraText("T8").trim()||extraEffective("T8")}
            onClick={()=>setAdopting("T8")}>核对并采用输出要求</Button>
        </section>}
        <section className="bl-card bl-summary-card"><h2>补充做法与未定细节</h2><h3>已采用的补充</h3>{!extraCount&&!adoptedRows.length&&<p className="bl-muted">暂未补充，不影响保存完整草稿。</p>}{q?.supplements?.filter(s=>extraEffective(s.topic)).map(s=><div className="bl-summary-item" key={s.topic}><h3>{s.title}</h3><p>{s.confirmation?.adopted_text}</p></div>)}{adoptedRows.map(r=><div className="bl-summary-item" key={r.id}><h3>{r.title}</h3><p>{r.text}</p><p>适用范围：{r.scope.join('；')}</p></div>)}
          <div className="bl-divider"/><h3>以下细节按已选标准和通常的判断方法</h3><p className="bl-help-text">适用于本次全部检查方面，遵守上面已确认的范围和处理办法。</p><p>{(Object.keys(topics) as Topic[]).filter(t=>!extraEffective(t)).map(t=>topics[t]).join('、')}</p><p>已补充主题中未明确的其他细节</p>{q?.supplements?.some(s=>s.status==='stale'||!!s.text&&s.status!=='confirmed_author')&&<p className="bl-callout bl-warning">有补充改动后未重新采用，本次按通常的判断方法处理；修改文字仍留在草稿中。</p>}
          <p className="bl-callout">结果会标明：{generalNotice}。<br/>信息不足仍按你确认的办法处理，不据此补造事实或默认判正常。</p></section><section className="bl-card bl-summary-card"><h2>系统统一处理（无需填写）</h2><Platform/></section></div>
        <aside className="bl-card bl-aside bl-summary-aside"><strong>{confirmed} / {requiredCount}</strong><h3>主要要求已确认</h3><p className="bl-muted">进阶内容可以以后再补，不增加必须回答的问题。</p><div className="bl-divider"/><h3>本次保存完成后</h3><p>获得一份完整草稿，保留你确认的范围、标准和处理办法。</p><p className="bl-muted">尚未试用，也未发布使用。</p><div className="bl-divider"/><p className="bl-help-text">要改某一项，点击该项右侧的“修改”。有关联的题目会提示重新确认。</p></aside></div>
        <div className="bl-footer"><Button className="bl-footer-back" variant="outline" onClick={()=>openPage(2)}>返回核对</Button><div className="bl-footer-actions">{completionHelp()||<span className="bl-help-text">{saveState}</span>}<Button variant="outline" disabled={locked} onClick={()=>void saveDraft()}>保存草稿</Button><Button disabled={locked||!completeReady} onClick={()=>void finish()}>完成并保存</Button></div></div></>}
      </fieldset>
    </main>
    <Dialog open={!!batch} onOpenChange={v=>{if(!v)setBatch(null);}}><DialogContent className="b1-light" style={{maxWidth:760,maxHeight:'85vh',overflowY:'auto'}}><DialogHeader><DialogTitle>核对这批建议</DialogTitle><DialogDescription>下面列出尚未确认的内容。只确认已写完整、且与你原意一致的部分；空着的内容继续保留。</DialogDescription></DialogHeader>
      <p className="bl-help-text">你的原话：{batch?.requirement}</p>
      {batch?.rows.map(item=><section className="bl-subcard" key={item.key}><h3>{coreCopy[item.key].title} · {item.source?'助手建议，待你确认':'尚待补充'}</h3>{item.source&&<p>对应原话：{item.source}</p>}<p>{formatReadbackForDisplay(item.readback)}</p>{!!item.missing.length&&<><p>还有内容需要补充或确认</p><ul>{item.missing.map((e,i)=><li key={i}>{e.message}</li>)}</ul></>}</section>)}
      <DialogFooter><Button variant="outline" onClick={()=>setBatch(null)}>返回逐项修改</Button><Button disabled={locked} onClick={()=>void confirmSuggestions()}>确认以上可确认内容</Button></DialogFooter>
    </DialogContent></Dialog>
    <ReferencePicker open={picker} selected={selected} onClose={()=>setPicker(false)} onConfirm={files=>{meta(()=>{setSelected(files.map(f=>f.file_id));setReferences(files.map(fileOption));});setPicker(false);}}/>
    <Dialog open={!!viewing} onOpenChange={v=>{if(!v)setViewing(null);}}><DialogContent><DialogHeader><DialogTitle>资料说明</DialogTitle><DialogDescription>{viewing?.name}</DialogDescription></DialogHeader><p>{viewing?.version_label} · {viewing?.category}</p><p>是否作为标准、用于哪里，以“判断标准”一项为准。</p><DialogFooter><Button variant="outline" onClick={()=>setViewing(null)}>关闭</Button></DialogFooter></DialogContent></Dialog>
    <Dialog open={!!adopting} onOpenChange={v=>{if(!v)setAdopting(null);}}><DialogContent><DialogHeader><DialogTitle>采用这条补充做法</DialogTitle><DialogDescription>{adopting?topics[adopting]:''} · 用于当前全部检查方面</DialogDescription></DialogHeader><p className="whitespace-pre-wrap break-words">{adopting?extraText(adopting):''}</p><p>这条补充只细化已确认的做法。如果要改变检查范围或结论，请回对应题目修改。</p><DialogFooter><Button variant="outline" onClick={()=>setAdopting(null)}>返回修改</Button><Button disabled={locked} onClick={()=>void act(async()=>{const topic=adopting,seq=serial.current,d=await flush();if(!d||!topic||seq!==serial.current)return;const s=d.questionnaire?.supplements?.find(s=>s.topic===topic);if(!s)return;const saved=await state.confirmQuestion(s);if(saved&&alive.current){setAdopting(null);setFeedback('补充做法已采用，会列入最后的内容页。');}})}>确认采用</Button></DialogFooter></DialogContent></Dialog>
    <ResumeFormsDialog open={resume} onClose={()=>setResume(false)} onSelect={selectDraft}/>
  </>;
}
