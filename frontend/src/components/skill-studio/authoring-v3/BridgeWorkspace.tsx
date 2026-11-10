"use client";
import {useCallback,useEffect,useLayoutEffect,useRef,useState} from 'react';
import {Check,FileCheck2} from 'lucide-react';
import {Header} from '@/components/layout/header';
import {Button} from '@/components/ui/button';
import {Dialog,DialogContent,DialogDescription,DialogFooter,DialogHeader,DialogTitle} from '@/components/ui/dialog';
import {CheckItemsReport,type CheckItemsReportValue} from '@/components/skill-run/CheckItemsReport';
import {downloadBlob} from '@/lib/artifact-export';
import {citationLocationLabel} from '@/lib/patient-record-location';
import {packetAuthorWord,packetCategory,packetLabels,packetNotices,unfinishedExplanation,usesGeneralPolicy} from '@/components/skill-run/packet-result-presentation';
import {getAuthoringBridge,saveAuthoringBridge,prepareAuthoringForm,generateAuthoringForm,getAuthoringForm,getPatientRecordVersion,getSavedVersionPreview,listSkillVersions,type AuthoringBridge,type BridgeConfirmation,type AuthoringFormApplyResult,type AuthoringFormDraft,type SaveAuthoringBridgeRequest,type SkillVersion,type SavedVersionPreviewDetail} from '@/lib/api';
import {patientRecordEncounterLabel,patientRecordRunReady} from '@/lib/patient-records';
import type {CoreKey} from '@/lib/authoring-light';
import type {PendingRecordSelection} from '@/components/chat/PatientRecordPicker';
import {lightSignature} from '@/lib/authoring-light';
import {useAuthoringLeaveGuard} from './use-authoring-form';
import {lightAuthoringStyles} from './light-authoring-styles';
import {bridgeStyles} from './bridge-styles';
import {BridgeGeneratePanel} from './BridgeGeneratePanel';
import {BridgeTrialPanel,matchesBridgeTrial} from './BridgeTrialPanel';
import {BridgePublishPanel} from './BridgePublishPanel';
import {bridgeCategoryLabels,bridgeError,bridgeMissing,bridgeRequiresRefresh,bridgeStepFromUrl,rebaseBridgeChoices,setBridgeUrl,type BridgeStep} from './bridge-model';

type Detail=SavedVersionPreviewDetail<unknown>;
export function isBridgeReport(value:unknown):value is CheckItemsReportValue {
  return !!value&&typeof value==='object'&&(value as CheckItemsReportValue).schema_version==='check_items/v1'&&Array.isArray((value as CheckItemsReportValue).items)&&!!(value as CheckItemsReportValue).completion;
}
export function BridgeWorkspace({draft,returnTo,onEdit,onDraft,onRecordPreview}:{draft:AuthoringFormDraft;returnTo:string;onEdit:(key?:CoreKey)=>void;onDraft:(draft:AuthoringFormDraft)=>void;onRecordPreview:(runId:string)=>Promise<void>}) {
  const [step,setStep]=useState<BridgeStep>(bridgeStepFromUrl),[data,setData]=useState<AuthoringBridge|null>(null),[value,setValue]=useState<BridgeConfirmation|null>(null);
  const [loading,setLoading]=useState(true),[saving,setSaving]=useState(false),[operation,setOperation]=useState<'saving'|'generating'|null>(null),[trialBusy,setTrialBusy]=useState(false),[publishBusy,setPublishBusy]=useState(false);
  const [error,setError]=useState(''),[notice,setNotice]=useState(''),[stale,setStale]=useState(false),[attempted,setAttempted]=useState(false),[replacement,setReplacement]=useState<AuthoringBridge|null>(null);
  const [selected,setSelected]=useState<AuthoringFormApplyResult|null>(null),[versions,setVersions]=useState<SkillVersion[]>([]),[versionError,setVersionError]=useState(''),[versionRetry,setVersionRetry]=useState(0);
  const [record,setRecord]=useState<PendingRecordSelection|null>(null),[detail,setDetail]=useState<Detail|null>(null),[history,setHistory]=useState<Detail[]>([]),[restoreError,setRestoreError]=useState(''),[restoring,setRestoring]=useState(false),[connectionLost,setConnectionLost]=useState(false);
  const [viewContent,setViewContent]=useState<'draft'|'version'|null>(null),[published,setPublished]=useState(false);
  const [recordLoading,setRecordLoading]=useState(false),[recordError,setRecordError]=useState('');
  const main=useRef<HTMLElement>(null),title=useRef<HTMLHeadingElement>(null),alive=useRef(true),lock=useRef(false),savePromise=useRef<Promise<AuthoringBridge>|null>(null),saveRequest=useRef<{signature:string;payload:SaveAuthoringBridgeRequest}|null>(null);
  const host=useRef(data),local=useRef(value),savedSignature=useRef(''),selection=useRef(selected);host.current=data;local.current=value;selection.current=selected;
  const dirty=!!value&&lightSignature(value)!==savedSignature.current;
  const locked=!!operation||trialBusy||publishBusy;
  useAuthoringLeaveGuard(dirty||!!operation);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  useLayoutEffect(()=>{const node=main.current;if(!node)return;const measure=()=>{const box=node.getBoundingClientRect();if(box.width){node.style.setProperty('--bl-footer-left',box.left+36+'px');node.style.setProperty('--bl-footer-width',box.width-72+'px');}};measure();const observer=typeof ResizeObserver==='undefined'?null:new ResizeObserver(measure);observer?.observe(node);window.addEventListener('resize',measure);return()=>{observer?.disconnect();window.removeEventListener('resize',measure);};},[]);
  useEffect(()=>{title.current?.focus();},[step]);
  function receive(next:AuthoringBridge,replace=true) {
    host.current=next;setData(next);
    if(replace){const choice=next.confirmation_current&&next.confirmation?next.confirmation:rebaseBridgeChoices(next,draft);local.current=structuredClone(choice);setValue(local.current);savedSignature.current=lightSignature(choice);const sample=next.samples?.filter(s=>choice.target.sample_version_ids.includes(s.version_id)).at(-1);if(sample&&!new URL(window.location.href).searchParams.has('bridge_record'))setRecord({encounterId:sample.encounter_id,versionId:sample.version_id,label:sample.label});
      if(next.confirmation&&!next.confirmation_current)setNotice('检查要求或材料已更新，请重新核对调整过的内容。旧版本和结果保持原样。');}
  }
  async function read(initial=false) {
    if(!initial&&lock.current)return;setLoading(true);setError('');
    try{
      const next=await getAuthoringBridge(draft.form_draft_id);if(!alive.current)return;
      if(!initial&&dirty){setReplacement(next);return;}
      receive(next);setStale(false);
      const url=new URL(window.location.href),requested=url.searchParams.get('bridge_version');
      const generation=next.generations.find(g=>g.apply_result?.version_id===requested)||next.generation||[...next.generations].reverse().find(g=>g.apply_result);
      if(generation?.apply_result){setSelected(generation.apply_result);selection.current=generation.apply_result;}
      if(!initial)setNotice('已重新查看保存内容。');
    }catch(reason){if(alive.current){setError(bridgeError(reason));if(bridgeRequiresRefresh(reason))setStale(true);}}
    finally{if(alive.current)setLoading(false);}
  }
  useEffect(()=>{void read(true);},[draft.form_draft_id]);
  function chooseRecord(next:PendingRecordSelection|null){
    setRecord(next);setRecordError('');const url=new URL(window.location.href);
    if(next){url.searchParams.set('bridge_record',next.versionId);url.searchParams.set('bridge_encounter',next.encounterId);}
    else{url.searchParams.delete('bridge_record');url.searchParams.delete('bridge_encounter');}
    window.history.replaceState(window.history.state,'',url);
  }
  useEffect(()=>{const url=new URL(window.location.href),versionId=url.searchParams.get('bridge_record'),encounterId=url.searchParams.get('bridge_encounter');if(!versionId)return;let live=true;setRecordLoading(true);
    void getPatientRecordVersion(versionId).then(v=>{if(!live||new URL(window.location.href).searchParams.get('bridge_record')!==versionId)return;if(!encounterId||v.encounter_id!==encounterId||!patientRecordRunReady(v)){setRecord(null);setRecordError('这份病历暂时不能试跑，请重新选择。');return;}
      setRecord({encounterId,versionId:v.version_id,label:`${patientRecordEncounterLabel(v)} · 第 ${v.upload_sequence} 版`});
    }).catch(()=>{if(live&&new URL(window.location.href).searchParams.get('bridge_record')===versionId){setRecord(null);setRecordError('暂时无法读取上次选择的病历，请重新选择。');}}).finally(()=>{if(live)setRecordLoading(false);});return()=>{live=false;};
  },[draft.form_draft_id]);
  const skillId=selected?.skill_id;
  useEffect(()=>{if(!skillId)return;let live=true;setVersionError('');setVersions([]);
    void listSkillVersions(skillId).then(items=>{if(live){setVersions([...items].sort((a,b)=>a.created_at.localeCompare(b.created_at)));if(!items.some(v=>v.skill_version_id===selected?.version_id))setVersionError('暂时无法读取已保存版本，请重新查看。');}}).catch(()=>{if(live)setVersionError('暂时无法读取已保存版本，请重新查看。');});return()=>{live=false;};},[skillId,selected?.version_id,versionRetry]);
  const activeGeneration=data?.generations.find(g=>g.apply_result?.version_id===selected?.version_id);
  const savedVersion=versions.find(v=>v.skill_version_id===selected?.version_id),versionNumber=selected?.version_number||activeGeneration?.version_number||Math.max(1,versions.findIndex(v=>v.skill_version_id===selected?.version_id)+1);
  const currentSame=!!data?.generation?.apply_result&&lightSignature(data.confirmation)===lightSignature(value)&&data.generation.current;
  const nextNumber=currentSame?versionNumber:Math.max(1,versions.length+1);
  // Old versions read their own frozen declaration. Current questionnaire text never fills a historical gap.
  const selectedConfirmation=activeGeneration?.confirmation;
  const selectedChecks=(savedVersion?.output_schema as {result_contract?:{checks?:{label:string}[]}}|undefined)?.result_contract?.checks;
  const selectedColumns=(savedVersion?.skill_config?.material_plan as {fact_preparation?:{columns?:unknown[]}}|undefined)?.fact_preparation?.columns;
  const columnCount=selectedConfirmation?.columns?.length??selectedColumns?.length??0;
  const aspectCount=selectedChecks?.length??0;
  const selectedStale=stale;
  const runIdentity=selected?`${selected.skill_id}:${selected.version_id}`:'';
  const runEpoch=useRef(0);
  useEffect(()=>{
    if(!selected)return;let live=true;const token=++runEpoch.current;setDetail(null);setHistory([]);setRestoreError('');setRestoring(true);setConnectionLost(false);
    const url=new URL(window.location.href),requested=url.searchParams.get('bridge_run');
    const generation=data?.generations.find(g=>g.apply_result?.version_id===selected.version_id);
    const draftGeneration=[draft.generation,draft.last_applied_generation].find(g=>g?.apply_result?.version_id===selected.version_id);
    const ids=[...new Set([...(generation?.preview_run_ids||[]),generation?.preview_run_id,draftGeneration?.preview_run_id,requested].filter((id):id is string=>!!id))];
    void Promise.allSettled(ids.map(id=>getSavedVersionPreview(id))).then(results=>{
      if(!live||token!==runEpoch.current)return;const valid=results.flatMap(r=>r.status==='fulfilled'&&matchesBridgeTrial(r.value,selected)?[r.value]:[]);
      const latest=valid.find(v=>v.run_id===requested)||valid.at(-1)||null;setHistory(valid);setDetail(latest);
      if(latest&&isBridgeReport(latest.output_object)&&latest.output_object.encounter_ref&&!new URL(window.location.href).searchParams.has('bridge_record')){
        const ref=latest.output_object.encounter_ref;setRecord({encounterId:ref.encounter_id,versionId:ref.version_id,label:latest.output_object.record_identity?.label||'本次病历'});
      }
      if(latest&&['running','queued'].includes(latest.status)){setStep('trial');setBridgeUrl('trial',selected,latest.run_id);}
      if(results.some(r=>r.status==='rejected'))setRestoreError('暂时无法读取部分已保存的试跑。请重新查看，勿重复开始试跑。');
    }).finally(()=>{if(live&&token===runEpoch.current)setRestoring(false);});
    return()=>{live=false;};
  },[runIdentity]);
  const runtimeActive=detail?.status==='running'||detail?.status==='queued';
  useEffect(()=>{
    if(!detail||!runtimeActive||!selected)return;let live=true;const version=selected,runId=detail.run_id;
    const timer=setInterval(()=>{void getSavedVersionPreview(runId).then(result=>{if(!live||!matchesBridgeTrial(result,version))return;setDetail(result);setConnectionLost(false);setRestoreError('');if(!['running','queued'].includes(result.status))setHistory(rows=>[...rows.filter(r=>r.run_id!==runId),result]);}).catch(()=>{if(live)setConnectionLost(true);});},1600);
    return()=>{live=false;clearInterval(timer);};
  },[detail?.run_id,runtimeActive,runIdentity]);
  async function saveChoices():Promise<AuthoringBridge> {
    if(savePromise.current)await savePromise.current;
    const source=host.current,choice=local.current;if(!source||!choice)throw new Error('not_loaded');
    if(source.confirmation_current&&source.confirmation&&lightSignature(choice)===savedSignature.current)return source;
    const signature=lightSignature(choice);
    if(saveRequest.current?.signature!==signature)saveRequest.current={signature,payload:{expected_revision:source.source_revision,expected_bridge_revision:source.bridge_revision,request_id:crypto.randomUUID(),confirmation:structuredClone(choice)}};
    const request=saveRequest.current;setSaving(true);
    const promise=saveAuthoringBridge(draft.form_draft_id,request.payload);savePromise.current=promise;
    try{const next=await promise;if(alive.current){host.current=next;setData(next);savedSignature.current=signature;saveRequest.current=null;}return next;}
    finally{savePromise.current=null;if(alive.current)setSaving(false);}
  }
  useEffect(()=>{if(!dirty||step!=='generate'||locked||loading||stale||error)return;const timer=setTimeout(()=>{void saveChoices().then(()=>{if(alive.current)setNotice('已保存，可以稍后继续。');}).catch(reason=>{if(alive.current){setError(bridgeError(reason));if(bridgeRequiresRefresh(reason))setStale(true);}});},800);return()=>clearTimeout(timer);},[value,step,locked,loading,stale,error]);
  function change(next:BridgeConfirmation){local.current=next;setValue(next);setError('');setNotice('');}
  function go(next:BridgeStep) {
    if(locked||runtimeActive)return;
    if(['version','trial','publish'].includes(next)&&!selected)return;
    if(next==='result'&&!detail)return;
    if(dirty&&next!=='generate'){void manualSave().then(ok=>{if(ok){setStep(next);setBridgeUrl(next,selection.current,detail?.run_id);}});return;}
    setStep(next);setBridgeUrl(next,selected,detail?.run_id);
  }
  async function manualSave(){if(lock.current)return false;lock.current=true;setOperation('saving');setError('');try{await saveChoices();setNotice('已保存，可以稍后继续。');return true;}catch(reason){setError(bridgeError(reason));if(bridgeRequiresRefresh(reason))setStale(true);return false;}finally{lock.current=false;setOperation(null);}}
  async function generate() {
    if(!data||!value||locked||lock.current||stale)return;setAttempted(true);if(bridgeMissing(data,value).length)return;
    lock.current=true;setOperation('saving');setError('');setNotice('');
    try{
      const stored=await saveChoices();setOperation('generating');
      const prepared=await prepareAuthoringForm(draft.form_draft_id,{expected_revision:stored.source_revision});
      if(prepared.checks_status!=='deterministic'||!prepared.prepared_hash||!prepared.checks_review_hash||prepared.issues.length)throw new Error('not_prepared');
      const result=await generateAuthoringForm(draft.form_draft_id,{expected_revision:stored.source_revision,prepared_hash:prepared.prepared_hash,checks_review_hash:prepared.checks_review_hash,review_mode:'organized'});
      if(!alive.current)return;setSelected(result);selection.current=result;setPublished(false);setDetail(null);setHistory([]);setStep('version');setBridgeUrl('version',result);
      // A failed refresh cannot turn a successful generation into a failed generation or lose its identity.
      const refreshed=await Promise.allSettled([getAuthoringBridge(draft.form_draft_id),getAuthoringForm(draft.form_draft_id)]);
      if(!alive.current)return;if(refreshed[0].status==='fulfilled')receive(refreshed[0].value);else setNotice('版本已保存。暂时无法刷新生成选择，请稍后重新查看。');
      if(refreshed[1].status==='fulfilled')onDraft(refreshed[1].value);
    }catch(reason){if(alive.current){setError('这次未能生成版本，你的选择已保留。'+bridgeError(reason));if(bridgeRequiresRefresh(reason))setStale(true);}}
    finally{lock.current=false;if(alive.current)setOperation(null);}
  }
  async function sourceChange(id:string) {
    if(locked||lock.current||!value)return;lock.current=true;setOperation('saving');setError('');
    try{const next=await getAuthoringBridge(draft.form_draft_id,id);if(!alive.current)return;host.current=next;setData(next);
      const proposed=next.suggestions;change({...value,capabilities_hash:proposed.capabilities_hash,target:{source_id:id,mode:null,exact_names:[],sample_version_ids:[...value.target.sample_version_ids]},background_source_ids:proposed.background_source_ids,columns:proposed.columns,object_unit:null});setAttempted(false);
      setNotice('记录类别已更换，请重新核对检查对象、参考背景和病程范围。');
    }catch(reason){setError(bridgeError(reason));}finally{lock.current=false;setOperation(null);}
  }
  async function edit(key?:CoreKey) {
    if(locked||runtimeActive)return;if(dirty&&!await manualSave())return;
    setBridgeUrl('draft',selected,detail?.run_id);onEdit(key);
  }
  const recordPreview=useCallback(async(runId:string)=>{await onRecordPreview(runId);const next=await getAuthoringBridge(draft.form_draft_id);if(alive.current){host.current=next;setData(next);}},[onRecordPreview,draft.form_draft_id]);
  const receiveDetail=useCallback((next:Detail|null)=>{if(!next){setDetail(null);return;}if(!selection.current||!matchesBridgeTrial(next,selection.current))return;setDetail(next);setHistory(rows=>[...rows.filter(r=>r.run_id!==next.run_id),next]);setBridgeUrl('trial',selection.current,next.run_id);},[]);
  async function recoverRuns():Promise<Detail|null>{
    if(!selected)return null;const version=selected;setRestoring(true);setRestoreError('');
    try{const next=await getAuthoringBridge(draft.form_draft_id);const generation=next.generations.find(g=>g.apply_result?.version_id===version.version_id);
      const results=await Promise.allSettled((generation?.preview_run_ids||[]).map(id=>getSavedVersionPreview(id)));
      const valid=results.flatMap(r=>r.status==='fulfilled'&&matchesBridgeTrial(r.value,version)?[r.value]:[]);
      if(!alive.current||selection.current?.version_id!==version.version_id)return null;
      host.current=next;setData(next);setHistory(valid);const latest=valid.at(-1)||null;
      if(latest)setDetail(latest);else setRestoreError('暂时没有读到这次试跑的记录，请稍后重新查看，勿重复开始试跑。');
      if(results.some(r=>r.status==='rejected'))setRestoreError('暂时无法读取部分已保存的试跑，请稍后重新查看。');
      return latest;
    }catch(reason){if(alive.current)setRestoreError(bridgeError(reason));return null;}finally{if(alive.current)setRestoring(false);}
  }
  const busyTrial=useCallback((busy:boolean)=>setTrialBusy(busy),[]),busyPublish=useCallback((busy:boolean)=>setPublishBusy(busy),[]);
  const report=isBridgeReport(detail?.output_object)?detail.output_object:null;
  function download() {
    if(!report||!detail)return;
    const c=report.completion,n=packetNotices(report),lines=[`第 ${versionNumber} 版 · 本次试跑结果`,'结果需人工复核',`共 ${c.expected_pairs} 项；已完成 ${c.resolved_pairs} 项；未完成 ${c.uncompleted_pairs??report.items.filter(i=>packetCategory(i)==='not_checked').length} 项。`];
    const counts={no_concern:0,issue:0,manual_required:0,not_checked:0,not_applicable:0};report.items.forEach(i=>counts[packetCategory(i)]++);
    lines.push(Object.entries(counts).map(([key,count])=>`${packetLabels[key as keyof typeof counts]} ${count}`).join('；'));
    if(counts.not_checked)lines.push(`已完成的 ${c.resolved_pairs} 项照常保留；未完成的 ${counts.not_checked} 项不计为正常，不能把本次结果当作全部检查完成。`);
    if(n.generalCount)lines.push(`有 ${n.generalCount} 项使用通用判断（未定院内口径）。涉及方面：${n.generalAspects.join('、')}。${n.generalNormalCount?'其中包括只计数量的正常项；提醒在这里保留。':''}`);
    if(n.discardedCount)lines.push(`整理提醒：有 ${n.discardedCount} 条要点找不回原文，已丢弃。这不代表原文没有相关记载。涉及方面：${n.preparationAspects.join('、')}。数量已按要点去重。`);
    lines.push(...n.preparationMessages);
    for(const item of report.items){const category=packetCategory(item);if(category==='no_concern'||category==='not_applicable')continue;
      lines.push('',`${item.object_name} · ${item.check_label} · ${packetAuthorWord(item,report).word}`);
      if(category==='not_checked'){const why=unfinishedExplanation(item,columnCount>0);lines.push(why.title,why.reason,why.next,'这不是“需人工”的判断结论，也不计为正常。');}else lines.push(item.reason,item.recommendation);
      if(usesGeneralPolicy(item))lines.push('此项按通用判断（未定院内口径）');
      for(const b of item.basis)lines.push(`原文出处：${b.document_name||'相关材料'} · ${citationLocationLabel(b)}；${b.quote}`);
    }
    downloadBlob(new Blob([lines.join('\n')],{type:'text/plain;charset=utf-8'}),`第${versionNumber}版-本次试跑结果.txt`);setNotice('已下载本次结果，保留了未完成项和整理提醒。');
  }
  const stepLabels=['完整草稿','生成版本','版本与试跑','查看结果','发布'];const stepKeys:BridgeStep[]=['draft','generate','version','result','publish'];
  const titleText=step==='draft'?'草稿已完成，尚未生成版本':step==='generate'?`生成第 ${nextNumber} 版`:step==='version'?`第 ${versionNumber} 版已生成${detail?'':'，尚未试跑'}`:step==='trial'?`试跑第 ${versionNumber} 版`:step==='result'?`第 ${versionNumber} 版 · 本次试跑结果`:published||savedVersion?.is_published?`第 ${versionNumber} 版已发布`:'发布前核对';
  return <><Header breadcrumbs={[{label:'能力',href:returnTo},{label:'创建能力'}]}/><style>{lightAuthoringStyles+bridgeStyles}</style><a className="bl-skip" href="#bridge-main">跳到主要内容</a><main ref={main} id="bridge-main" className="b1-light b2-bridge">
    <div className="bl-page-head"><div><h1 ref={title} tabIndex={-1}>{titleText}</h1><p>{step==='draft'?'10 件主要要求已确认。下一步把这些要求变成可以试跑的版本。':step==='generate'?'主要要求已经保存。再看一眼下面的内容，就可以生成试跑版本。':step==='trial'?'选择一份病历，看看这一版会给出什么结果。':step==='result'?'结果需人工复核':step==='publish'?'核对这一版的试跑、材料与出处，再发布给当前使用范围内的人。':'这一版内容已经保存。选择一份病历，看看实际会给出什么结果。'}</p></div><Button variant="ghost" disabled={locked||runtimeActive} asChild={!locked&&!runtimeActive}>{locked||runtimeActive?'返回':<a href={returnTo}>返回</a>}</Button></div>
    <nav className="bl-steps" aria-label="后续步骤">{stepKeys.map((key,i)=><button type="button" key={key} aria-current={step===key||key==='version'&&step==='trial'?'step':undefined} disabled={locked||runtimeActive||i>1&&!selected||key==='result'&&!detail} onClick={()=>go(key)}><span className="bl-step-num" aria-hidden="true">{i+1}</span>{stepLabels[i]}</button>)}</nav>
    {error&&<div role="alert" className="bl-callout bl-error bl-notice"><p>{error}</p>{stale&&<p>请重新查看保存内容，再核对需要修改的选择。</p>}<Button variant="outline" disabled={locked||loading} onClick={()=>void read()}>重新查看</Button></div>}
    {notice&&<p role="status" className="bl-callout bl-notice">{notice}</p>}
    {step==='draft'&&<section className="bl-card bl-success"><div className="bl-success-icon"><Check size={28}/></div><h2>主要要求已经保存</h2><dl><dt>草稿名称</dt><dd>{draft.form.name}</dd><dt>检查方面</dt><dd>{draft.questionnaire?.core_questions?.find(q=>q.key==='C1')?.readback}</dd><dt>检查单位</dt><dd>{data?.object_requirement.unit||draft.questionnaire?.core_questions?.find(q=>q.key==='C2')?.readback}</dd><dt>完成情况</dt><dd>10 件主要要求已确认</dd></dl><p className="bl-muted">未补充的细节按已选标准和通常的判断方法处理，结果中会说明。</p><div className="bl-row mt-6"><Button variant="outline" onClick={()=>setViewContent('draft')}>查看已保存内容</Button><Button variant="outline" onClick={()=>void edit()}>继续修改</Button></div><div className="bl-divider"/><h3>再确认一次，就能试跑</h3><p className="bl-muted">下一步只需确认检查对象、参考材料和结果用词，就能试跑。</p></section>}
    {step==='generate'&&(loading&&!value?<p role="status">正在读取保存内容…</p>:data&&value?<BridgeGeneratePanel draftId={draft.form_draft_id} data={data} value={value} disabled={locked||stale} attempted={attempted} onChange={change} onSourceChange={sourceChange} onEditWords={()=>void edit('C10')} onEditRequirements={()=>void edit('C4')} onSample={chooseRecord}/>:<div className="bl-empty"><h2>暂时无法读取生成所需的内容</h2><p>草稿已保留，请稍后重新查看。</p><Button variant="outline" disabled={loading} onClick={()=>void read()}>重新查看</Button></div>)}
    {step==='version'&&selected&&<div className="b2-generate-grid"><section className="bl-card"><div className="bl-card-body"><div className="b2-version-heading"><span className="b2-version-icon"><FileCheck2 size={22}/></span><div><h2>第 {versionNumber} 版已生成{detail?'':'，尚未试跑'}</h2><p className="bl-help-text">{savedVersion?`生成于 ${new Date(selected.created_at||activeGeneration?.created_at||savedVersion.created_at).toLocaleString('zh-CN')}`:'正在读取已保存版本…'} · {published||savedVersion?.is_published?'已发布':'尚未发布'}</p></div></div>
      {versionError&&<div role="alert" className="bl-callout bl-error"><p>{versionError}</p><Button variant="outline" onClick={()=>setVersionRetry(n=>n+1)}>重新读取版本</Button></div>}
      {data&&selectedConfirmation&&<dl className="b2-version-summary"><dt>检查对象</dt><dd>{activeGeneration?.summary.target_label} · {selectedConfirmation.target.mode==='all'?'这一类记录全部检查':selectedConfirmation.target.exact_names.join('、')}</dd><dt>检查方面</dt><dd>{selectedChecks?.map(c=>c.label).join('、')||'正在读取已保存的检查方面…'}</dd><dt>参考背景</dt><dd>{activeGeneration?.summary.background_labels.length?selectedConfirmation.background_mode==='author_relevant'?`按你的要求挑相关的：${activeGeneration.summary.background_labels.filter(Boolean).join('、')}。`:`同一病历的全部${activeGeneration.summary.background_labels.filter(Boolean).join('、')}作为参考背景。`:'不额外参考其他记录。'}</dd><dt>病程栏目</dt><dd>{selectedConfirmation.columns?.length?selectedConfirmation.columns.map(c=>c.title).join('、'):'本版不整理病程'}</dd><dt>结果用词</dt><dd>{Object.entries(activeGeneration?.summary.labels||{}).map(([word,code])=>`${word} → ${bridgeCategoryLabels[code]}`).join('；')}</dd><dt>资料用法</dt><dd>{selectedConfirmation.reference_roles.length?`作为判断标准 ${selectedConfirmation.reference_roles.filter(r=>r.role==='standard').length} 处；作为补充说明 ${selectedConfirmation.reference_roles.filter(r=>r.role==='supplement').length} 处`:'沿用已确认的要求'}</dd></dl>}
      <p className="bl-callout mt-6">这是已保存的第 {versionNumber} 版；在草稿中继续修改，不会改变这一版或已有结果。</p><div className="bl-row mt-6"><Button variant="outline" disabled={!savedVersion} onClick={()=>setViewContent('version')}>查看这一版内容</Button><Button variant="outline" disabled={locked} onClick={()=>go('generate')}>返回修改</Button></div>
      {data&&data.generations.filter(g=>g.apply_result).length>1&&<label className="bl-field mt-6"><span>查看已保存版本</span><select value={selected.version_id} onChange={e=>{const generation=data.generations.find(g=>g.apply_result?.version_id===e.target.value);if(generation?.apply_result){setSelected(generation.apply_result);setPublished(false);setBridgeUrl('version',generation.apply_result);}}}>{data.generations.filter(g=>g.apply_result).map((g,i)=><option key={g.generation_key} value={g.apply_result!.version_id}>第 {g.version_number||i+1} 版</option>)}</select></label>}
    </div></section><aside className="b2-summary bl-card"><div className="bl-card-body"><h3>接下来，试跑一次</h3><p>选择你有权查看的病历，核对检查结果及原文出处。</p><p className="bl-help-text">选择名称时使用的样例，只帮助确定检查对象；以后也可以换其他病历试跑。</p><Button className="mt-6" disabled={locked||!savedVersion} onClick={()=>go('trial')}>去试跑</Button></div></aside></div>}
    {step==='trial'&&selected&&<>{recordLoading&&<p role="status">正在读取上次选择的病历…</p>}{recordError&&<p role="alert" className="bl-callout bl-warning">{recordError}</p>}{restoring&&<p role="status">正在读取已保存的试跑…</p>}{restoreError&&<div role="alert" className="bl-callout bl-warning"><p>{restoreError}</p><Button variant="outline" disabled={restoring} onClick={()=>void recoverRuns()}>重新查看试跑状态</Button></div>}{connectionLost&&<p role="status" className="bl-callout bl-warning">连接已断开，正在查看后台结果，请勿重复试跑。</p>}<BridgeTrialPanel key={runIdentity} version={selected} versionNumber={versionNumber} record={record} onRecord={chooseRecord} columns={columnCount} aspects={aspectCount} disabled={!!operation||publishBusy||restoring||recordLoading||!!restoreError||!savedVersion} detail={detail} onDetail={receiveDetail} onBusyChange={busyTrial} recordPreview={recordPreview} onRecover={recoverRuns} onResult={()=>go('result')} history={history.filter(h=>h.run_id!==detail?.run_id)} onHistory={run=>{setDetail(run);setStep('result');setBridgeUrl('result',selected,run.run_id);}}/></>}
    {step==='result'&&<>{restoring?<p role="status">正在读取已保存的试跑…</p>:report?<><p className="bl-muted mb-5">{report.record_identity?.label||record?.label||'本次病历'} · {detail?.created_at?new Date(detail.created_at).toLocaleString('zh-CN'):''} · 结果需人工复核</p><CheckItemsReport key={detail?.run_id} report={report} showDiagnostics={false} inProgress={runtimeActive}/><div className="bl-row mt-6"><Button variant="outline" onClick={download}>下载本次结果</Button><Button variant="outline" disabled={locked||runtimeActive} onClick={()=>void edit()}>返回修改要求</Button><Button variant="outline" disabled={locked||runtimeActive} onClick={()=>go('trial')}>再次试跑</Button></div></>:<div className="bl-empty"><h2>{detail?'本次尚未得到可展示的检查结果':'还没有保存的试跑结果'}</h2><p>{detail?'这不代表全部正常。可以返回试跑查看状态，已有内容仍保留。':'选择病历并开始试跑后，可以在这里查看结果。'}</p><Button variant="outline" disabled={locked} onClick={()=>go('trial')}>返回试跑</Button></div>}</>}
    {step==='publish'&&selected&&<BridgePublishPanel key={runIdentity} version={selected} versionNumber={versionNumber} name={draft.form.name} detail={detail} stale={selectedStale} disabled={locked||runtimeActive||restoring} onBusyChange={busyPublish} onResult={()=>go('result')} onTrial={()=>go('trial')} onReloadTrial={recoverRuns} onPublished={()=>setPublished(true)} published={published}/>}
    <div className="bl-footer">{step!=='draft'&&<Button variant="outline" disabled={locked||runtimeActive} onClick={()=>go(step==='generate'?'draft':step==='trial'?'version':step==='publish'?'result':'generate')}>{step==='generate'?'返回完整草稿':step==='trial'?'返回这一版':step==='publish'?'返回结果':'返回修改'}</Button>}<div className="b2-footer-status" role="status" aria-live="polite"><p>{operation==='saving'?'正在保存选择…':operation==='generating'?`正在生成第 ${nextNumber} 版…`:saving?'正在保存选择…':dirty?'有更改，尚未保存':value?'已保存':'主要要求已经保存'}</p><p>{step==='generate'?'有修改时需另生成新版本；旧版本和结果保持原样。':runtimeActive?'试跑中；已完成的结果会保留。':''}</p></div>
      {step==='draft'&&<Button disabled={loading||locked} onClick={()=>go('generate')}>生成可试跑的版本</Button>}
      {step==='generate'&&<><Button variant="outline" disabled={locked||!value||stale} onClick={()=>void manualSave()}>保存，稍后继续</Button><Button disabled={locked||!value||stale||loading} onClick={()=>void generate()}>{operation==='saving'?'正在保存选择…':operation==='generating'?`正在生成第 ${nextNumber} 版…`:error&&!stale?'重试生成':`确认并生成第 ${nextNumber} 版`}</Button></>}
      {step==='result'&&<Button disabled={!detail||locked||runtimeActive||restoring} onClick={()=>go('publish')}>查看发布前核对</Button>}
    </div>
    <Dialog open={!!viewContent} onOpenChange={open=>{if(!open)setViewContent(null);}}><DialogContent className="b1-light b2-dialog b2-source-dialog"><DialogHeader><DialogTitle>{viewContent==='draft'?'查看已保存内容':`查看第 ${versionNumber} 版内容`}</DialogTitle><DialogDescription>{viewContent==='draft'?'以下是这份完整草稿的主要要求；生成页将沿用这些内容。':'以下是这一版已经保存的内容，后续编辑不会改变它。'}</DialogDescription></DialogHeader><div className="b2-dialog-scroll">{viewContent==='draft'?draft.questionnaire?.core_questions?.map(q=><section key={q.key}><h3>{q.title}</h3><p className="whitespace-pre-wrap break-words">{q.readback}</p></section>):<p className="whitespace-pre-wrap break-words">{savedVersion?.logic_notes||'暂时无法读取这一版内容，请稍后重新查看。'}</p>}</div><DialogFooter><Button variant="outline" onClick={()=>setViewContent(null)}>关闭</Button></DialogFooter></DialogContent></Dialog>
    <Dialog open={!!replacement} onOpenChange={open=>{if(!open)setReplacement(null);}}><DialogContent className="b1-light b2-dialog"><DialogHeader><DialogTitle>重新查看保存内容</DialogTitle><DialogDescription>本页仍保留你的选择。采用已保存内容后，将用服务器保存的选择替换本页内容。</DialogDescription></DialogHeader><p>请先核对本页内容；如果检查要求已变化，也可以返回完整草稿继续修改。</p><DialogFooter><Button variant="outline" onClick={()=>setReplacement(null)}>保留本页内容</Button><Button onClick={()=>{if(replacement){receive(replacement);setStale(false);setError('');setReplacement(null);setNotice('已读取保存内容，请重新核对需要修改的选择。');}}}>采用已保存内容</Button></DialogFooter></DialogContent></Dialog>
  </main></>;
}
