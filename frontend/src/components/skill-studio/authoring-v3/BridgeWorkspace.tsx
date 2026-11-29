"use client";
import {useCallback,useEffect,useLayoutEffect,useRef,useState} from 'react';
import {Check,FileCheck2} from 'lucide-react';
import {Header} from '@/components/layout/header';
import {Button} from '@/components/ui/button';
import {Dialog,DialogContent,DialogDescription,DialogFooter,DialogHeader,DialogTitle} from '@/components/ui/dialog';
import {CheckItemsReport,type CheckItemsReportValue} from '@/components/skill-run/CheckItemsReport';
import {isCancellableSkillRunStatus,isTerminalSkillRunStatus} from '@/components/skill-run/skillRunStatus';
import {downloadBlob} from '@/lib/artifact-export';
import {citationLocationLabel} from '@/lib/patient-record-location';
import {packetAuthorWord,packetCategory,packetLabels,packetNotices,unfinishedExplanation,usesGeneralPolicy} from '@/components/skill-run/packet-result-presentation';
import {buildPacketResultModel,displayProse,evidenceRefLabels,objectHandleLabels} from '@/components/skill-run/packet-result-model';
import {ApiRequestError,previewAuthoringBridge,getAuthoringBridge,saveAuthoringBridge,getAuthoringBridgeGeneration,startAuthoringBridgeGeneration,getAuthoringForm,getPatientRecordVersion,getSavedVersionPreview,listSkillVersions,suggestAuthoringBridgeMaterials,type AuthoringBridge,type BridgeConfirmation,type BridgePreview,type AuthoringFormApplyResult,type AuthoringFormDraft,type StartBridgeGenerationRequest,type SaveAuthoringBridgeRequest,type SkillVersion,type SavedVersionPreviewDetail,type SuggestAuthoringBridgeMaterialsRequest} from '@/lib/api';
import {patientRecordEncounterLabel,patientRecordRunReady} from '@/lib/patient-records';
import type {CoreKey} from '@/lib/authoring-light';
import type {PendingRecordSelection} from '@/components/chat/PatientRecordPicker';
import {formatReadbackForDisplay,joinAspectNamesForDisplay,lightSignature} from '@/lib/authoring-light';
import {useAuthoringLeaveGuard} from './use-authoring-form';
import {lightAuthoringStyles} from './light-authoring-styles';
import {bridgeStyles} from './bridge-styles';
import {BridgeGeneratePanel} from './BridgeGeneratePanel';
import {bridgeColumnDocumentTypeError} from './BridgeColumnDocumentTypes';
import {BridgeTrialPanel,matchesBridgeTrial} from './BridgeTrialPanel';
import {BridgePublishPanel} from './BridgePublishPanel';
import {StepNav,type AbilityStep} from './AbilitySteps';
import {BRIDGE_ADMIN_TRIAL_ONLY,bridgeCategoryLabels,bridgeTargetSummary,bridgeTargetCategoryPending,bridgeTargetSamplePending,bridgeError,bridgeBackgroundPending,bridgePreviewIdentity,bridgeRetainScopeReceipts,bridgeSampleRecheckReason,focusBridgeSection,bridgeMaterialChange,bridgeRecoveryNotice,bridgeMissing,bridgeRequiresRefresh,bridgeStepFromUrl,rebaseBridgeChoices,setBridgeUrl,type BridgeStep} from './bridge-model';
import {suggestAuthoringBridgeReferences,suggestAuthoringBridgeTarget,type BridgeManualMaterialItem,type BridgeManualTargetScope,type SuggestAuthoringBridgeTargetRequest} from '@/lib/api';

type Detail=SavedVersionPreviewDetail<unknown>;
type GenerationProgress='checking'|'preparing'|'saving'|'queued'|'running'|'disconnected'|'unsubmitted';
function latestSavedGeneration(data:AuthoringBridge|null) {
  return data&&([...data.generations].reverse().find(generation=>generation.apply_result)||data.generation);
}
function regressesTrialStatus(current:Detail|null|undefined,next:Detail) {
  return current?.run_id===next.run_id&&isTerminalSkillRunStatus(current.status)&&!isTerminalSkillRunStatus(next.status);
}
function updateTrialHistory(rows:Detail[],next:Detail) {
  return regressesTrialStatus(rows.find(run=>run.run_id===next.run_id),next)
    ? rows : [...rows.filter(run=>run.run_id!==next.run_id),next];
}
export function isBridgeReport(value:unknown):value is CheckItemsReportValue {
  return !!value&&typeof value==='object'&&(value as CheckItemsReportValue).schema_version==='check_items/v1'&&Array.isArray((value as CheckItemsReportValue).items)&&!!(value as CheckItemsReportValue).completion;
}
export function BridgeWorkspace({draft,returnTo,onEdit,onDraft,onRecordPreview,onNavigate}:{onNavigate?:(step:AbilityStep)=>void;draft:AuthoringFormDraft;returnTo:string;onEdit:(key?:CoreKey)=>void;onDraft:(draft:AuthoringFormDraft)=>void;onRecordPreview:(runId:string)=>Promise<void>}) {
  const [step,setStep]=useState<BridgeStep>(bridgeStepFromUrl),[data,setData]=useState<AuthoringBridge|null>(null),[value,setValue]=useState<BridgeConfirmation|null>(null);
  const [loading,setLoading]=useState(true),[saving,setSaving]=useState(false),[operation,setOperation]=useState<'saving'|'generating'|'suggesting'|'organizing'|'target-suggesting'|'previewing'|null>(null),[trialBusy,setTrialBusy]=useState(false),[publishBusy,setPublishBusy]=useState(false);
  const [generationProgress,setGenerationProgress]=useState<GenerationProgress|null>('checking'),[generationLookup,setGenerationLookup]=useState(0);
  const [blockedGeneration,setBlockedGeneration]=useState('');
  const [error,setError]=useState(''),[notice,setNotice]=useState(''),[stale,setStale]=useState(false),[attempted,setAttempted]=useState(false),[replacement,setReplacement]=useState<AuthoringBridge|null>(null);
  const [materialSuggestionError,setMaterialSuggestionError]=useState(''),[sampleRecheckReason,setSampleRecheckReason]=useState('');
  const [selected,setSelected]=useState<AuthoringFormApplyResult|null>(null),[versions,setVersions]=useState<SkillVersion[]>([]),[versionError,setVersionError]=useState(''),[versionRetry,setVersionRetry]=useState(0);
  const [record,setRecord]=useState<PendingRecordSelection|null>(null),[detail,setDetail]=useState<Detail|null>(null),[history,setHistory]=useState<Detail[]>([]),[restoreError,setRestoreError]=useState(''),[restoring,setRestoring]=useState(false),[connectionLost,setConnectionLost]=useState(false);
  const [viewContent,setViewContent]=useState<'draft'|'version'|null>(null),[published,setPublished]=useState(false);
  const [recordLoading,setRecordLoading]=useState(false),[recordError,setRecordError]=useState('');
  const main=useRef<HTMLElement>(null),title=useRef<HTMLHeadingElement>(null),alive=useRef(true),lock=useRef(false),savePromise=useRef<Promise<AuthoringBridge>|null>(null),saveRequest=useRef<{signature:string;payload:SaveAuthoringBridgeRequest}|null>(null);
  const materialRequest=useRef<{signature:string;payload:SuggestAuthoringBridgeMaterialsRequest}|null>(null);
  const materialBasis=useRef<{hash:string;confirmation:BridgeConfirmation}|null>(null);
  const targetRequest=useRef<{signature:string;payload:SuggestAuthoringBridgeTargetRequest}|null>(null);
  const unconfirmedGeneration=useRef<StartBridgeGenerationRequest|null>(null),statusVersion=useRef<AuthoringFormApplyResult|null>(null);
  const initialCompletion=useRef<AuthoringFormApplyResult|null>(null);
  const observedGeneration=useRef(false);
  const host=useRef(data),local=useRef(value),savedSignature=useRef(''),selection=useRef(selected);host.current=data;local.current=value;selection.current=selected;
  const proposal=data?.material_proposal;
  const materialChange=proposal?.status==='suggested'&&value&&materialBasis.current?.hash===proposal.proposal_hash
    ?bridgeMaterialChange(materialBasis.current.confirmation,value,proposal.items):null;
  const displayData=data&&proposal&&materialChange?{...data,material_proposal:{...proposal,status:'outdated' as const}}:data;
  const dirty=!!value&&lightSignature(value)!==savedSignature.current;
  const generationLocked=!!generationProgress&&(step==='generate'||step==='draft');
  const busy=!!operation||trialBusy||publishBusy;
  const locked=busy||generationLocked;
  const onlyReadingInitialStatus=generationLookup===0&&!observedGeneration.current&&
    (generationProgress==='checking'||generationProgress==='disconnected');
  const earlierStepsLocked=busy||generationLocked&&!onlyReadingInitialStatus;
  useAuthoringLeaveGuard(dirty||!!operation);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  useLayoutEffect(()=>{const node=main.current;if(!node)return;const measure=()=>{const box=node.getBoundingClientRect();if(box.width){node.style.setProperty('--bl-footer-left',box.left+36+'px');node.style.setProperty('--bl-footer-width',box.width-72+'px');}};measure();const observer=typeof ResizeObserver==='undefined'?null:new ResizeObserver(measure);observer?.observe(node);window.addEventListener('resize',measure);return()=>{observer?.disconnect();window.removeEventListener('resize',measure);};},[]);
  useEffect(()=>{title.current?.focus();},[step]);
  function updateHost(next:AuthoringBridge,basis=next.confirmation??next.suggestions) {
    if(next.material_proposal?.status==='suggested')materialBasis.current={hash:next.material_proposal.proposal_hash,confirmation:basis};
    host.current=next;setData(next);
  }
  function receive(next:AuthoringBridge,replace=true) {
    updateHost(next);
    if(replace){setMaterialSuggestionError('');setSampleRecheckReason('');const choice=next.confirmation_current&&next.confirmation&&next.confirmation.target.mode!=='all'&&next.confirmation.target.mode!=='exact_names'?next.confirmation:rebaseBridgeChoices(next,draft);local.current=structuredClone(choice);setValue(local.current);savedSignature.current=lightSignature(choice);const sample=next.samples?.filter(s=>choice.target.sample_version_ids.includes(s.version_id)).at(-1);if(sample&&!new URL(window.location.href).searchParams.has('bridge_record'))setRecord({encounterId:sample.encounter_id,versionId:sample.version_id,label:sample.label});
      if(next.confirmation&&!next.confirmation_current)setNotice('检查要求或材料已更新，请重新核对调整过的内容。旧版本和结果保持原样。');}
  }
  async function read(initial=false) {
    if(!initial&&lock.current)return;setLoading(true);setError('');
    try{
      const next=await getAuthoringBridge(draft.form_draft_id);if(!alive.current)return;
      if(!initial&&dirty){setReplacement(next);return;}
      if(initial&&statusVersion.current&&host.current?.generations.some(g=>g.apply_result?.version_id===statusVersion.current?.version_id)
          &&!next.generations.some(g=>g.apply_result?.version_id===statusVersion.current?.version_id))return;
      receive(next);setStale(false);
      const url=new URL(window.location.href),requested=url.searchParams.get('bridge_version');
      const latest=latestSavedGeneration(next);
      const restored=initial&&!!initialCompletion.current&&initialCompletion.current.version_id===latest?.apply_result?.version_id;
      const generation=restored?latest:next.generations.find(g=>g.apply_result?.version_id===requested)||latest;
      if(generation?.apply_result&&(!initial||!statusVersion.current)){setSelected(generation.apply_result);selection.current=generation.apply_result;
        if(initial&&(restored||!url.searchParams.has('bridge_step')||url.searchParams.get('bridge_step')==='draft')){setStep('version');setBridgeUrl('version',generation.apply_result);}}
      if(!initial)setNotice('已重新查看保存内容。');
    }catch(reason){if(alive.current){setError(bridgeError(reason));if(bridgeRequiresRefresh(reason))setStale(true);}}
    finally{if(alive.current)setLoading(false);}
  }
  useEffect(()=>{void read(true);},[draft.form_draft_id]);
  function showGenerationError(reason:unknown){
    const message=bridgeError(reason);
    if(reason instanceof ApiRequestError&&reason.error_code===BRIDGE_ADMIN_TRIAL_ONLY)setBlockedGeneration(message);
    else setError(message);
    if(bridgeRequiresRefresh(reason))setStale(true);
  }
  useEffect(()=>{
    const draftId=draft.form_draft_id;
    const params=new URL(window.location.href).searchParams;
    const openingStep=params.get('bridge_step'),openingVersion=params.get('bridge_version');
    const resumeOnOpen=!openingStep||openingStep==='draft'||openingStep==='generate';
    let live=true,timer:ReturnType<typeof setTimeout>|undefined,sawActive=false;
    async function lookup() {
      try {
        const status=await getAuthoringBridgeGeneration(draftId);
        if(!live)return;
        if(status?.status==='queued'||status?.status==='running'){
          observedGeneration.current=true;
          if(!sawActive&&resumeOnOpen&&openingStep!=='generate'){
            setStep('generate');setBridgeUrl('generate',selection.current);
          }
          unconfirmedGeneration.current=null;sawActive=true;
          setGenerationProgress(status.phase||status.status);
        }else if(status?.status==='succeeded'){
          const result=status.apply_result;
          unconfirmedGeneration.current=null;setGenerationProgress(null);
          const revision=host.current?.source_revision??draft.revision;
          if(status.source_revision!==undefined&&status.source_revision!==revision)return;
          const recovery=generationLookup>0||sawActive&&(resumeOnOpen||bridgeStepFromUrl()==='generate');
          const reopening=openingStep==='generate'&&openingVersion!==result.version_id;
          if(!recovery&&reopening&&!host.current){initialCompletion.current=result;return;}
          const latest=latestSavedGeneration(host.current)?.apply_result;
          if(recovery||reopening&&latest?.version_id===result.version_id){
            statusVersion.current=result;selection.current=result;setSelected(result);setPublished(false);setDetail(null);setHistory([]);
            setStep('version');setBridgeUrl('version',result);
            if(recovery){
              const refreshed=await Promise.allSettled([getAuthoringBridge(draftId),getAuthoringForm(draftId)]);
              if(!live)return;
              if(refreshed[0].status==='fulfilled')receive(refreshed[0].value);else setNotice('版本已保存。暂时无法刷新生成选择，请稍后重新查看。');
              if(refreshed[1].status==='fulfilled')onDraft(refreshed[1].value);
            }
          }
          return;
        }else if(status?.status==='failed'){
          unconfirmedGeneration.current=null;setGenerationProgress(null);
          if(generationLookup||sawActive||openingStep==='generate'||status.error_code===BRIDGE_ADMIN_TRIAL_ONLY){
            const reason=new ApiRequestError(422,'',status.error_code,undefined,{message:status.message});
            showGenerationError(reason);
          }
          return;
        }else{
          setGenerationProgress(unconfirmedGeneration.current?'unsubmitted':null);
          return;
        }
      }catch{
        if(!live)return;setGenerationProgress('disconnected');
      }
      timer=setTimeout(()=>void lookup(),1600);
    }
    void lookup();
    return()=>{live=false;clearTimeout(timer);};
  },[draft.form_draft_id,generationLookup]);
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
    void listSkillVersions(skillId).then(items=>{if(live){setVersions([...items].sort((a,b)=>a.created_at.localeCompare(b.created_at)||a.skill_version_id.localeCompare(b.skill_version_id)));if(!items.some(v=>v.skill_version_id===selected?.version_id))setVersionError('暂时无法读取已保存版本，请重新查看。');}}).catch(()=>{if(live)setVersionError('暂时无法读取已保存版本，请重新查看。');});return()=>{live=false;};},[skillId,selected?.version_id,versionRetry]);
  const activeGeneration=data?.generations.find(g=>g.apply_result?.version_id===selected?.version_id);
  const savedVersion=versions.find(v=>v.skill_version_id===selected?.version_id),versionNumber=selected?.version_number||activeGeneration?.version_number||Math.max(1,versions.findIndex(v=>v.skill_version_id===selected?.version_id)+1);
  const latestGeneration=latestSavedGeneration(data);
  const latestVersion=latestGeneration?.apply_result;
  const latestNumber=latestGeneration?.version_number||latestVersion?.version_number||Math.max(1,versions.findIndex(v=>v.skill_version_id===latestVersion?.version_id)+1);
  const currentSame=!!latestVersion&&!!latestGeneration?.current&&!!data?.confirmation_current&&lightSignature(latestGeneration.confirmation)===lightSignature(value);
  const numberingReady=!selected||versions.length>0&&!versionError;
  const nextNumber=Math.max(versions.length,...(data?.generations||[]).map(g=>g.version_number||g.apply_result?.version_number||0),selected?.version_number||0)+1;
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
      if(latest&&isCancellableSkillRunStatus(latest.status)){setStep('trial');setBridgeUrl('trial',selected,latest.run_id);}
      if(results.some(r=>r.status==='rejected'))setRestoreError('暂时无法读取部分已保存的试跑。请重新查看，勿重复开始试跑。');
    }).finally(()=>{if(live&&token===runEpoch.current)setRestoring(false);});
    return()=>{live=false;};
  },[runIdentity]);
  const runtimeActive=isCancellableSkillRunStatus(detail?.status);
  useEffect(()=>{
    if(!detail||!runtimeActive||!selected)return;let live=true;const version=selected,runId=detail.run_id;
    const timer=setInterval(()=>{void getSavedVersionPreview(runId).then(result=>{if(!live||!matchesBridgeTrial(result,version))return;
      setDetail(current=>current?.run_id!==runId||regressesTrialStatus(current,result)?current:result);
      setConnectionLost(false);setRestoreError('');if(isTerminalSkillRunStatus(result.status))setHistory(rows=>updateTrialHistory(rows,result));}).catch(()=>{if(live)setConnectionLost(true);});},1600);
    return()=>{live=false;clearInterval(timer);};
  },[detail?.run_id,runtimeActive,runIdentity]);
  async function saveChoices():Promise<AuthoringBridge|null> {
    if(savePromise.current)await savePromise.current;
    const source=host.current,choice=local.current;if(!source||!choice)throw new Error('not_loaded');
    if(bridgeBackgroundPending(source,choice)){setAttempted(true);setNotice('请先对照材料要求确认参考记录，再保存这些选择。');focusBridgeSection('background');return null;}
    if(source.confirmation_current&&source.confirmation&&lightSignature(choice)===savedSignature.current)return source;
    const signature=lightSignature(choice);
    if(saveRequest.current?.signature!==signature)saveRequest.current={signature,payload:{expected_revision:source.source_revision,expected_bridge_revision:source.bridge_revision,request_id:crypto.randomUUID(),confirmation:structuredClone(choice)}};
    const request=saveRequest.current;setSaving(true);
    const promise=saveAuthoringBridge(draft.form_draft_id,request.payload);savePromise.current=promise;
    try{const next=await promise;if(alive.current){updateHost(next,next.confirmation??choice);savedSignature.current=signature;saveRequest.current=null;}return next;}
    finally{savePromise.current=null;if(alive.current)setSaving(false);}
  }
  useEffect(()=>{if(!dirty||step!=='generate'||locked||loading||stale||error||displayData&&value&&(bridgeBackgroundPending(displayData,value)||bridgeTargetSamplePending(displayData,value)||bridgeMissing(displayData,value).some(issue=>issue.section==='material'||issue.section==='columns'&&value.columns!==null)))return;const timer=setTimeout(()=>{if(lock.current)return;void (async()=>{if(savePromise.current)await savePromise.current;if(lock.current)return null;return saveChoices();})().then(saved=>{if(saved&&alive.current)setNotice('已保存，可以稍后继续。');}).catch(reason=>{if(alive.current){setError(bridgeError(reason));if(bridgeRequiresRefresh(reason))setStale(true);}});},800);return()=>clearTimeout(timer);},[data,value,step,locked,loading,stale,error,materialChange]);
  function change(next:BridgeConfirmation){
    const previous=local.current;
    next=bridgeRetainScopeReceipts(previous,next);
    const sameSample=previous&&lightSignature(previous.target.sample_version_ids)===lightSignature(next.target.sample_version_ids);
    if(previous&&sameSample&&previous.target.scope_proposal_hash===next.target.scope_proposal_hash
      &&next.target.sample_version_ids.some(id=>previous.target.scope_receipt_refs?.[id]&&!next.target.scope_receipt_refs?.[id])){
      setSampleRecheckReason(bridgeSampleRecheckReason(previous,next));
    }else if(!sameSample||next.target.scope_receipt_refs){
      setSampleRecheckReason('');
    }
    const suggestion=host.current?.material_proposal;
    if(next.material_selection?.selected_ids.length===0&&materialBasis.current?.hash===suggestion?.proposal_hash
      &&bridgeMaterialChange(materialBasis.current?.confirmation??null,next,suggestion?.items)){
      next={...next};delete next.material_selection;
    }
    local.current=next;setValue(next);setError('');setNotice('');
  }
  async function previewSample(sampleVersionId:string):Promise<BridgePreview> {
    if(lock.current||!host.current||!local.current)throw new Error('preview_busy');
    lock.current=true;setOperation('previewing');setError('');setNotice('');
    try{
      if(savePromise.current)await savePromise.current;
      if(!alive.current||!host.current||!local.current)throw new Error('preview_unmounted');
      const source=host.current,choice=structuredClone(local.current),revision=source.bridge_revision;
      const identity=bridgePreviewIdentity(source,choice);
      const targetClass=source.material_proposal?.items.some(item=>item.purpose==='target'&&choice.material_selection?.selected_ids.includes(item.id));
      const result=await previewAuthoringBridge(draft.form_draft_id,{expected_revision:source.source_revision,confirmation:choice,sample_version_id:sampleVersionId});
      if(targetClass){
        const ref=result.scope_receipt_ref,current=local.current,currentHost=host.current;
        if(!alive.current||!current||!currentHost||currentHost.bridge_revision!==revision
          ||result.bridge_revision!==revision+1||ref?.version_id!==sampleVersionId
          ||!current.target.sample_version_ids.includes(sampleVersionId)||bridgePreviewIdentity(currentHost,current)!==identity
          ||![ref?.scope_key,ref?.hash,ref?.receipt_hash].every(value=>typeof value==='string'&&/^[a-f0-9]{64}$/.test(value)))
          throw new ApiRequestError(409,'bridge_revision_conflict','bridge_revision_conflict');
        const nextHost={...currentHost,bridge_revision:result.bridge_revision};host.current=nextHost;setData(nextHost);saveRequest.current=null;
        change({...current,target:{...current.target,scope_receipt_refs:{...current.target.scope_receipt_refs,
          [sampleVersionId]:{scope_key:ref.scope_key,hash:ref.hash,receipt_hash:ref.receipt_hash}}}});
      }
      return result;
    }catch(reason){if(alive.current){setError(bridgeError(reason));if(bridgeRequiresRefresh(reason))setStale(true);}throw reason;}
    finally{lock.current=false;if(alive.current)setOperation(null);}
  }
  async function chooseTargetSource(sourceId:string|null){
    if(lock.current||locked||!host.current||!local.current)return;
    lock.current=true;setOperation('saving');setError('');setNotice('');
    try{
      if(savePromise.current)await savePromise.current;
      if(!alive.current||!host.current||!local.current)return;
      const source=host.current,choice=structuredClone(local.current);
      const incompatible=choice.columns?.find(column=>bridgeColumnDocumentTypeError(source,sourceId,column.document_types));
      if(incompatible){
        setNotice(`请先调整“${incompatible.title}”的文书选择，再更换检查记录类别。`);
        focusBridgeSection('columns');
        return;
      }
      choice.target={source_id:sourceId,mode:null,exact_names:[],sample_version_ids:[]};
      delete choice.material_selection;
      const payload:SaveAuthoringBridgeRequest={expected_revision:source.source_revision,expected_bridge_revision:source.bridge_revision,
        request_id:crypto.randomUUID(),source_id:sourceId,confirmation:choice};
      const promise=saveAuthoringBridge(draft.form_draft_id,payload);savePromise.current=promise;
      const next=await promise;if(!alive.current)return;
      receive(next);chooseRecord(null);targetRequest.current=null;saveRequest.current=null;
      setNotice('记录类别已更新，请重新理解并采用范围，再选择对应样例。');
    }catch(reason){if(alive.current){setError(bridgeError(reason));if(bridgeRequiresRefresh(reason))setStale(true);}}
    finally{savePromise.current=null;lock.current=false;if(alive.current)setOperation(null);}
  }
  function preserveSuggestionError(reason:unknown,message:string) {
    const refresh=bridgeRequiresRefresh(reason);
    if(refresh||reason instanceof ApiRequestError&&[401,403].includes(reason.status)){
      setError(message);
      if(refresh)setStale(true);
      return true;
    }
    return false;
  }
  async function suggestTarget(manualScope?:BridgeManualTargetScope):Promise<string|null>{
    if(lock.current||locked||!data||!value)return '请等当前操作完成后再试。';
    lock.current=true;setOperation('target-suggesting');setError('');setNotice('');
    try{
      if(savePromise.current)await savePromise.current;
      const source=host.current!;
      const preference=source.target_source_preference;
      const input={expected_revision:source.source_revision,expected_bridge_revision:source.bridge_revision,
        ...(manualScope?{manual_scope:manualScope}:preference?{source_id:preference}:{})};
      const signature=lightSignature(input);
      if(targetRequest.current?.signature!==signature)targetRequest.current={signature,payload:{...input,request_id:crypto.randomUUID()}};
      const next=await suggestAuthoringBridgeTarget(draft.form_draft_id,targetRequest.current.payload);
      if(!alive.current)return null;
      receive(next,false);targetRequest.current=null;saveRequest.current=null;
      const current=local.current;
      if(manualScope&&current&&[
        current.target.source_id,preference,source.confirmation?.target.source_id,source.target_scope_proposal?.source_id,
      ].some(id=>id!=null&&id!==manualScope.source_id)){
        const reset={...current,target:{source_id:manualScope.source_id,mode:null,exact_names:[],sample_version_ids:[]}};
        delete reset.material_selection;
        local.current=reset;setValue(reset);
        if(next.confirmation)savedSignature.current=lightSignature(next.confirmation);
        materialRequest.current=null;setMaterialSuggestionError('');chooseRecord(null);
      }
      if(next.target_scope_proposal?.status==='suggested'){
        setNotice(manualScope?'已保存你选的检查范围。请核对并采用，再看真实样例。':'已理解检查范围。请核对原话和范围，采用后再看真实样例。');
      }else{
        setNotice('助手这次没能给出建议。请手动选择与你的原话一致的范围，或修改原要求。');
      }
      return null;
    }catch(reason){
      const message=bridgeError(reason);
      if(alive.current&&!preserveSuggestionError(reason,message)&&!manualScope){
        setNotice('助手这次没能给出建议。请手动选择与你的原话一致的范围，或修改原要求。');
      }
      return message;
    }finally{lock.current=false;if(alive.current)setOperation(null);}
  }
  async function suggestReferences(){
    if(lock.current||locked||!data||!value)return;lock.current=true;setOperation('suggesting');setError('');setNotice('');
    try{
      if(savePromise.current)await savePromise.current;
      const source=host.current!;
      const next=await suggestAuthoringBridgeReferences(draft.form_draft_id,{expected_revision:source.source_revision,expected_bridge_revision:source.bridge_revision,request_id:crypto.randomUUID()});
      if(!alive.current)return;updateHost(next);saveRequest.current=null;
      if(!next.reference_scope_proposal)throw new Error('suggestion_missing');
      setNotice('参考范围建议已保存。请对照原文采用建议或逐项勾选；未审阅的内容请你决定。');
    }catch(reason){if(alive.current){
      if(!preserveSuggestionError(reason,bridgeError(reason)))setNotice('助手这次没能给出建议，请按需勾选');
    }}finally{lock.current=false;if(alive.current)setOperation(null);}
  }
  async function suggestMaterials(manualItem?:BridgeManualMaterialItem):Promise<string|null>{
    if(lock.current||locked||!data||!value)return '请等当前操作完成后再试。';
    lock.current=true;setOperation('organizing');setError('');setNotice('');setMaterialSuggestionError('');
    try{
      if(savePromise.current)await savePromise.current;
      const source=host.current!,confirmation=structuredClone(local.current!);
      const input={expected_revision:source.source_revision,expected_bridge_revision:source.bridge_revision,confirmation,...(manualItem?{manual_item:manualItem}:{})};
      const signature=lightSignature(input);
      if(materialRequest.current?.signature!==signature)materialRequest.current={signature,payload:{...input,request_id:crypto.randomUUID()}};
      const next=await suggestAuthoringBridgeMaterials(draft.form_draft_id,materialRequest.current.payload);
      if(!alive.current)return null;
      // The request binds current choices, but proposing does not save or adopt them.
      // Keep local edits; a returned server suggestion is never a replacement confirmation.
      updateHost(next,confirmation);materialRequest.current=null;
      setNotice(manualItem?'已保存你填写的类别。请展开原文核对，选择本版是否使用。':'类别建议已保存。请展开原文核对，选择本版是否使用，再在页底一并确认。');
      return null;
    }catch(reason){
      const message=bridgeError(reason,manualItem?.definition_basis);
      if(alive.current&&!preserveSuggestionError(reason,message)&&!manualItem){
        setMaterialSuggestionError(reason instanceof ApiRequestError&&reason.error_code==='bridge_material_suggestion_failed'
          ?message:'助手这次没能给出建议。请按原要求手动填写类别。');
      }
      return message;
    }
    finally{lock.current=false;if(alive.current)setOperation(null);}
  }
  function go(next:BridgeStep) {
    if(locked||runtimeActive)return;
    if(['version','trial','publish'].includes(next)&&!selected)return;
    if(next==='result'&&!detail)return;
    if(dirty&&next!=='generate'){void manualSave().then(ok=>{if(ok){setStep(next);setBridgeUrl(next,selection.current,detail?.run_id);}});return;}
    setStep(next);setBridgeUrl(next,selected,detail?.run_id);
  }
  async function manualSave(){if(lock.current)return false;lock.current=true;setOperation('saving');setError('');try{if(!await saveChoices())return false;setNotice('已保存，可以稍后继续。');return true;}catch(reason){setError(bridgeError(reason));if(bridgeRequiresRefresh(reason))setStale(true);return false;}finally{lock.current=false;setOperation(null);}}
  async function submitGeneration(request:StartBridgeGenerationRequest) {
    setOperation('generating');
    try{
      await startAuthoringBridgeGeneration(draft.form_draft_id,request);
      if(!alive.current)return;
      unconfirmedGeneration.current=null;setGenerationProgress('checking');
    }catch(reason){
      if(!alive.current)return;
      if(reason instanceof ApiRequestError&&reason.status>=400&&reason.status<500&&![408,429].includes(reason.status)){
        unconfirmedGeneration.current=null;setGenerationProgress(null);
        showGenerationError(reason);
        return;
      }
      unconfirmedGeneration.current=request;setGenerationProgress('disconnected');
    }
    setGenerationLookup(count=>count+1);
  }
  async function generate() {
    if(lock.current||blockedGeneration)return;
    if(generationProgress==='unsubmitted'&&unconfirmedGeneration.current){
      const request=unconfirmedGeneration.current;
      lock.current=true;setOperation('generating');
      try{
        const status=await getAuthoringBridgeGeneration(draft.form_draft_id);
        if(!alive.current)return;
        if(status===null){await submitGeneration(request);return;}
        setGenerationProgress('checking');setGenerationLookup(count=>count+1);
      }catch{
        if(alive.current){setGenerationProgress('disconnected');setGenerationLookup(count=>count+1);}
      }
      finally{lock.current=false;if(alive.current)setOperation(null);}
      return;
    }
    if(currentSame){viewLatestVersion();return;}
    if(!displayData||!value||locked||stale||!numberingReady)return;setAttempted(true);if(bridgeMissing(displayData,value).length)return;
    lock.current=true;setOperation('saving');setError('');setNotice('');
    try{
      const stored=await saveChoices();if(!stored)return;
      const storedLatest=latestSavedGeneration(stored);
      if(stored.generation?.current&&stored.generation.apply_result&&stored.generation.apply_result.version_id===storedLatest?.apply_result?.version_id&&lightSignature(stored.confirmation)===lightSignature(local.current)){
        const existing=stored.generation.apply_result;setSelected(existing);selection.current=existing;setStep('version');setBridgeUrl('version',existing);return;
      }
      await submitGeneration({expected_revision:stored.source_revision,expected_bridge_revision:stored.bridge_revision});
    }catch(reason){if(alive.current)showGenerationError(reason);}
    finally{lock.current=false;if(alive.current)setOperation(null);}
  }
  async function edit(key?:CoreKey) {
    if(earlierStepsLocked||runtimeActive)return;
    if(dirty){
      const pendingScope=data&&value&&(bridgeTargetCategoryPending(data,value)||bridgeTargetSamplePending(data,value));
      if(pendingScope){
        if(!window.confirm('类别或样例尚未核对，无法保存本页新选择。返回修改原要求会放弃这些未保存的选择，确定返回吗？'))return;
      }else if(!await manualSave())return;
    }
    setBridgeUrl('draft',selected,detail?.run_id);onEdit(key);
  }
  const recordPreview=useCallback(async(runId:string)=>{await onRecordPreview(runId);const next=await getAuthoringBridge(draft.form_draft_id);if(alive.current){host.current=next;setData(next);}},[onRecordPreview,draft.form_draft_id]);
  const receiveDetail=useCallback((next:Detail|null)=>{if(!next){setDetail(null);return;}if(!selection.current||!matchesBridgeTrial(next,selection.current))return;
    setDetail(current=>regressesTrialStatus(current,next)?current:next);
    setHistory(rows=>updateTrialHistory(rows,next));setBridgeUrl('trial',selection.current,next.run_id);},[]);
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
  const savedReport=detail?.output_object;
  const report=isBridgeReport(savedReport)?{...savedReport,result_completion:detail?.result_completion??savedReport.result_completion}:null;
  const recoveryNotice=bridgeRecoveryNotice(detail);
  const packetResult=!!report&&(report.evidence_policy==='layered_evidence/v1'||!!report.coverage_snapshot?.packet_v2);
  function download() {
    if(!report||!detail)return;
    const labels=objectHandleLabels(report);
    const c=report.completion,n=packetNotices(report),lines=[`第 ${versionNumber} 版 · 本次试跑结果`,'结果需人工复核',`共 ${c.expected_pairs} 项；已完成 ${c.resolved_pairs} 项；未完成 ${c.uncompleted_pairs??report.items.filter(i=>packetCategory(i)==='not_checked').length} 项。`];
    const counts={no_concern:0,issue:0,manual_required:0,not_checked:0,not_applicable:0};report.items.forEach(i=>counts[packetCategory(i)]++);
    lines.push(Object.entries(counts).map(([key,count])=>`${packetLabels[key as keyof typeof counts]} ${count}`).join('；'));
    if(counts.not_checked)lines.push(`已完成的 ${c.resolved_pairs} 项照常保留；未完成的 ${counts.not_checked} 项不计为正常，不能把本次结果当作全部检查完成。`);
    if(n.generalCount)lines.push(`有 ${n.generalCount} 项按通用标准判断（未设定本院标准）。涉及方面：${n.generalAspects.join('、')}。${n.generalNormalCount?'其中包括只计数量的正常项；提醒在这里保留。':''}`);
    if(n.discardedCount)lines.push(`整理提醒：有 ${n.discardedCount} 条要点找不回原文，已丢弃。这不代表原文没有相关记载。涉及方面：${n.preparationAspects.join('、')}。数量已按要点去重。`);
    lines.push(...n.preparationMessages);
    const {scopeUnconfirmed}=buildPacketResultModel(report);
    if(scopeUnconfirmed.length){
      lines.push('',`范围未能确认 ${scopeUnconfirmed.length} 条，请人工核对。`);
      for(const row of scopeUnconfirmed)lines.push([row.name,row.label,row.original,row.reason].filter(Boolean).join(' · '));
    }
    for(const item of report.items){const category=packetCategory(item);if(category==='no_concern'||category==='not_applicable')continue;
      lines.push('',`${item.object_name} · ${item.check_label} · ${packetAuthorWord(item,report).word}`);
      if(category==='not_checked'){const why=unfinishedExplanation(item,columnCount>0);lines.push(why.title,why.reason,why.next,'这不是“需人工”的判断结论，也不计为正常。');}else lines.push(displayProse(item.reason,item,report,labels),displayProse(item.recommendation,item,report,labels));
      if(usesGeneralPolicy(item))lines.push('按通用标准判断（未设定本院标准）');
      const refs=evidenceRefLabels(item);
      for(const b of item.basis){const ref=b.wire_ref&&refs.get(b.wire_ref);lines.push(`原文出处${ref?`（${ref}）`:''}：${b.document_name||'相关材料'} · ${citationLocationLabel(b)}；${b.quote}`);}
    }
    downloadBlob(new Blob([lines.join('\n')],{type:'text/plain;charset=utf-8'}),`第${versionNumber}版-本次试跑结果.txt`);setNotice('已下载本次结果，保留了未完成项和整理提醒。');
  }
  const isPublished=published||!!savedVersion?.is_published;
  const hasTrial=!!detail||!!activeGeneration?.preview_run_id||!!activeGeneration?.preview_run_ids.length;
  const versionState=isPublished?'已发布':!savedVersion?'正在读取版本状态':runtimeActive?'试跑中':hasTrial?'已试跑':restoring?'正在读取试跑状态':'尚未试跑';
  const versionHeading=`第 ${versionNumber} 版已生成${hasTrial||isPublished?'':restoring||!savedVersion?'，正在读取试跑状态':'，尚未试跑'}`;
  const latestSavedVersion=versions.find(v=>v.skill_version_id===latestVersion?.version_id);
  const latestPublished=!!latestSavedVersion?.is_published||(latestVersion?.version_id===selected?.version_id&&isPublished);
  const latestTrial=!!latestGeneration?.preview_run_id||!!latestGeneration?.preview_run_ids.length||(latestVersion?.version_id===selected?.version_id&&hasTrial);
  const generateState=currentSame?`第 ${latestNumber} 版已生成 · ${latestPublished?'已发布':!latestSavedVersion?'正在读取版本状态':latestTrial?'已试跑':restoring?'正在读取试跑状态':'尚未试跑'}`:latestVersion?'内容已修改，需另生成新版本':'尚未生成版本';
  function viewLatestVersion(){if(!latestVersion)return;setSelected(latestVersion);selection.current=latestVersion;setPublished(false);setStep('version');setBridgeUrl('version',latestVersion);}
  const generationStatusText=generationLocked&&generationProgress?{
    checking:'正在查看生成状态…',queued:'已提交，等待生成…',preparing:'正在准备生成所需内容…',
    running:`正在生成第 ${nextNumber} 版…`,saving:'正在保存版本…',disconnected:'暂时无法连接，正在核对生成状态…',
    unsubmitted:'暂未确认上次提交，可继续提交同一次生成。',
  }[generationProgress]:'';
  const generationAction=operation==='saving'?'正在保存选择…':operation==='generating'?`正在生成第 ${nextNumber} 版…`:
    generationProgress==='unsubmitted'?'继续提交生成':generationStatusText||
    (currentSame?`查看第 ${latestNumber} 版`:!numberingReady?'正在读取版本信息…':error&&!stale?'重试生成':`确认并生成第 ${nextNumber} 版`);
  const canLeave=!operation&&!trialBusy&&!publishBusy&&!runtimeActive;

  const confirmedRequirements=draft.questionnaire?.record_core_defaults?'核心 3/3 已确认':'10 件主要要求已确认';
  const titleText=step==='version'&&selected?versionHeading:!data?error?'暂时无法读取保存状态':'正在读取保存状态…':step==='draft'?selected?'完整草稿，已有生成版本':'草稿已完成，尚未生成版本':step==='generate'?currentSame?`当前内容已生成为第 ${latestNumber} 版`:!numberingReady?'正在读取版本信息':`生成第 ${nextNumber} 版`:step==='version'?versionHeading:step==='trial'?`试跑第 ${versionNumber} 版`:step==='result'?`第 ${versionNumber} 版 · 本次试跑结果`:published||savedVersion?.is_published?`第 ${versionNumber} 版已发布`:'发布前核对';
  return <><Header breadcrumbs={[{label:'能力',href:returnTo},{label:'创建能力'}]}/><style>{lightAuthoringStyles+bridgeStyles}</style><a className="bl-skip" href="#bridge-main">跳到主要内容</a><main ref={main} id="bridge-main" className="b1-light b2-bridge">
    <div className="bl-page-head"><div><h1 ref={title} tabIndex={-1}>{titleText}</h1>{!(step==='result'&&packetResult)&&<p>{!data?'正在核对草稿与已保存版本。':step==='draft'?(confirmedRequirements+'。下一步生成可以试跑的版本。'):step==='generate'?currentSame?'内容未变，可以直接查看已保存版本。':'主要要求已经保存。核对下面的修改后，可以生成新版本。':step==='trial'?'选择一份病历，看看这一版会给出什么结果。':step==='result'?'结果需人工复核':step==='publish'?'核对这一版的试跑、材料与出处，再发布给当前使用范围内的人。':isPublished?'这一版已发布。修改要求后，需要另生成新版本。':hasTrial?'这一版已试跑，可以查看结果或去发布。':'这一版内容已经保存。选择一份病历，看看实际会给出什么结果。'}</p>}</div><Button variant="ghost" disabled={!canLeave} asChild={canLeave}>{canLeave?<a href={returnTo}>返回</a>:'返回'}</Button></div>
    <StepNav step={4} states={{1:'done',2:'done',3:'done',4:isPublished?'done':'todo'}} notes={{}} onOpen={target=>{if(target!==4&&!earlierStepsLocked&&!runtimeActive)void (async()=>{if(dirty&&!await manualSave())return;onNavigate?onNavigate(target):onEdit();})();}} />
    <Button variant="outline" disabled={locked||runtimeActive} onClick={()=>go('generate')}>修改生成选择</Button>
    {error&&<div role="alert" className="bl-callout bl-error bl-notice"><p>{error}</p>{stale&&<p>请重新查看保存内容，再核对需要修改的选择。</p>}<Button variant="outline" disabled={locked||loading} onClick={()=>void read()}>重新查看</Button></div>}
    {step==='generate'&&blockedGeneration&&<p role="alert" className="bl-callout bl-error bl-notice">{blockedGeneration}</p>}
    {versionError&&<div role="alert" className="bl-callout bl-error"><p>{versionError}</p><Button variant="outline" onClick={()=>setVersionRetry(n=>n+1)}>重新读取版本</Button></div>}
    {notice&&<p role="status" className="bl-callout bl-notice">{notice}</p>}
    {step==='draft'&&<section className="bl-card bl-success"><div className="bl-success-icon"><Check size={28}/></div><h2>主要要求已经保存</h2><dl><dt>草稿名称</dt><dd>{draft.form.name}</dd><dt>检查方面</dt><dd>{formatReadbackForDisplay(draft.questionnaire?.core_questions?.find(q=>q.key==='C1')?.readback)}</dd><dt>检查单位</dt><dd>{data?.object_requirement.unit||draft.questionnaire?.core_questions?.find(q=>q.key==='C2')?.readback}</dd><dt>完成情况</dt><dd>{confirmedRequirements}</dd></dl><p className="bl-muted">未补充的细节按已选标准和通常的判断方法处理，结果中会说明。</p><div className="bl-row mt-6"><Button variant="outline" onClick={()=>setViewContent('draft')}>查看已保存内容</Button><Button variant="outline" onClick={()=>void edit()}>继续修改</Button></div><div className="bl-divider"/><h3>再确认一次，就能试跑</h3><p className="bl-muted">下一步只需确认检查对象、参考材料和结果用词，就能试跑。</p></section>}
    {step==='generate'&&(loading&&!value?<p role="status">正在读取保存内容…</p>:displayData&&value?<BridgeGeneratePanel draftId={draft.form_draft_id} data={displayData} materialChangeReason={materialChange||undefined} sampleRecheckReason={sampleRecheckReason} value={value} disabled={locked||stale} attempted={attempted} onChange={change} onPreview={previewSample} onSuggestTarget={async()=>{await suggestTarget();}} onSourcePreferenceChange={chooseTargetSource} onManualTarget={suggestTarget} targetSuggesting={operation==='target-suggesting'} onEditTarget={()=>void edit('C2')} onEditWords={()=>void edit('C10')} onSample={chooseRecord} onSuggest={suggestReferences} suggesting={operation==='suggesting'} onSuggestMaterials={async()=>{await suggestMaterials();}} onManualMaterial={suggestMaterials} materialSuggestionError={materialSuggestionError} suggestingMaterials={operation==='organizing'} onEditRequirement={key=>void edit(key)} statusText={generateState} alreadyGenerated={currentSame}/>:<div className="bl-empty"><h2>暂时无法读取生成所需的内容</h2><p>草稿已保留，请稍后重新查看。</p><Button variant="outline" disabled={loading} onClick={()=>void read()}>重新查看</Button></div>)}
    {step==='version'&&selected&&<div className="b2-generate-grid"><section className="bl-card"><div className="bl-card-body"><div className="b2-version-heading"><span className="b2-version-icon"><FileCheck2 size={22}/></span><div><h2>{versionHeading}</h2><p className="bl-help-text">{savedVersion?`生成于 ${new Date(selected.created_at||activeGeneration?.created_at||savedVersion.created_at).toLocaleString('zh-CN')}`:'正在读取已保存版本…'} · {versionState}{savedVersion&&!isPublished?' · 尚未发布':''}</p></div></div>
      {data&&selectedConfirmation&&<dl className="b2-version-summary"><dt>检查对象</dt><dd>{activeGeneration?.summary.target_label} · {bridgeTargetSummary(selectedConfirmation,activeGeneration?.summary||{})}</dd><dt>检查方面</dt><dd>{joinAspectNamesForDisplay(selectedChecks?.map(c=>c.label)??[])||'正在读取已保存的检查方面…'}</dd><dt>参考背景</dt><dd>{activeGeneration?.summary.background_labels.length?selectedConfirmation.background_mode==='author_relevant'?`按你的要求挑相关的：${activeGeneration.summary.background_labels.filter(Boolean).join('、')}。`:`同一病历的全部${activeGeneration.summary.background_labels.filter(Boolean).join('、')}作为参考背景。`:'不额外参考其他记录。'}</dd><dt>病程栏目</dt><dd>{selectedConfirmation.columns?.length?selectedConfirmation.columns.map(c=>c.title).join('、'):'本版不整理病程'}</dd><dt>结果用词</dt><dd>{Object.entries(activeGeneration?.summary.labels||{}).map(([word,code])=>`${word} → ${bridgeCategoryLabels[code]}`).join('；')}</dd><dt>资料用法</dt><dd>{selectedConfirmation.reference_roles.length?`作为判断标准 ${selectedConfirmation.reference_roles.filter(r=>r.role==='standard').length} 处；作为补充说明 ${selectedConfirmation.reference_roles.filter(r=>r.role==='supplement').length} 处`:'沿用已确认的要求'}</dd></dl>}
      {activeGeneration?.summary.reference_clauses&&<details className="bl-callout mt-6"><summary>本版参考资料范围（{activeGeneration.summary.reference_clauses.length} 处）</summary>{activeGeneration.summary.reference_clauses.map((clause,i)=><p key={i}>《{clause.document_name}》 · {clause.title} · 第 {clause.pages.join('、')} 页</p>)}</details>}
      {activeGeneration?.summary.material_items&&<details className="bl-callout mt-6"><summary>本版类别建议（{activeGeneration.summary.material_items.length} 项）</summary>{activeGeneration.summary.material_items.map(item=><section key={item.id} className="b2-material-item bl-subcard mt-4"><h3>{item.title}</h3><p className="whitespace-pre-wrap">{item.definition}</p><p>评价方面：{joinAspectNamesForDisplay(item.aspect_labels)}</p><p>参考记录：{item.source_labels.join('、')}</p>{item.author_spans.map((span,index)=><blockquote className="b2-source-quote" key={index}>{span.quote}</blockquote>)}{item.guidelines.map(guideline=><p key={guideline.id}>《{guideline.document_name}》 · {guideline.title}{guideline.pages.length?` · 第 ${guideline.pages.join('、')} 页`:''}</p>)}</section>)}</details>}
      <p className="bl-callout mt-6">这是已保存的第 {versionNumber} 版；在草稿中继续修改，不会改变这一版或已有结果。</p><div className="bl-row mt-6"><Button variant="outline" disabled={!savedVersion} onClick={()=>setViewContent('version')}>查看这一版内容</Button><Button variant="outline" disabled={locked} onClick={()=>go('generate')}>返回修改</Button></div>
      {data&&data.generations.filter(g=>g.apply_result).length>1&&<label className="bl-field mt-6"><span>查看已保存版本</span><select value={selected.version_id} onChange={e=>{const generation=data.generations.find(g=>g.apply_result?.version_id===e.target.value);if(generation?.apply_result){setSelected(generation.apply_result);setPublished(false);setBridgeUrl('version',generation.apply_result);}}}>{data.generations.filter(g=>g.apply_result).map((g,i)=><option key={g.generation_key} value={g.apply_result!.version_id}>第 {g.version_number||i+1} 版</option>)}</select></label>}
    </div></section><aside className="b2-summary bl-card"><div className="bl-card-body"><h3>{isPublished?'已发布，大家可以在“能力”里使用':!savedVersion?'正在读取版本状态':hasTrial?'已试跑，可以查看结果或去发布':!savedVersion||restoring?'正在读取试跑状态':'接下来，试跑一次'}</h3><p>{isPublished?'改要求需另生成新版本。':hasTrial?'先核对检查结果及原文出处，再决定是否发布。':'选择你有权查看的病历，核对检查结果及原文出处。'}</p>{!hasTrial&&!isPublished&&<p className="bl-help-text">核对检查范围时使用的样例，只帮助确定检查对象；以后也可以换其他病历试跑。</p>}{isPublished?<Button className="mt-6" asChild><a href="/my-skills?presentation=agent">前往能力</a></Button>:hasTrial?<><Button className="mt-6" disabled={locked||!savedVersion||!detail||restoring} onClick={()=>go('result')}>查看试跑结果</Button><Button variant="outline" disabled={locked||!savedVersion||!detail||restoring} onClick={()=>go('publish')}>去发布</Button></>:<Button className="mt-6" disabled={locked||!savedVersion||restoring} onClick={()=>go('trial')}>去试跑</Button>}</div></aside></div>}
    {step==='trial'&&selected&&<>{recordLoading&&<p role="status">正在读取上次选择的病历…</p>}{recordError&&<p role="alert" className="bl-callout bl-warning">{recordError}</p>}{restoring&&<p role="status">正在读取已保存的试跑…</p>}{restoreError&&<div role="alert" className="bl-callout bl-warning"><p>{restoreError}</p><Button variant="outline" disabled={restoring} onClick={()=>void recoverRuns()}>重新查看试跑状态</Button></div>}{connectionLost&&<p role="status" className="bl-callout bl-warning">连接已断开，正在查看后台结果，请勿重复试跑。</p>}<BridgeTrialPanel key={runIdentity} version={selected} versionNumber={versionNumber} record={record} onRecord={chooseRecord} columns={columnCount} aspects={aspectCount} disabled={!!operation||publishBusy||restoring||recordLoading||!!restoreError||!savedVersion} detail={detail} onDetail={receiveDetail} onBusyChange={busyTrial} recordPreview={recordPreview} onRecover={recoverRuns} onResult={()=>go('result')} history={history.filter(h=>h.run_id!==detail?.run_id)} onHistory={run=>{setDetail(run);setStep('result');setBridgeUrl('result',selected,run.run_id);}}/></>}
    {step==='result'&&<>{restoring?<p role="status">正在读取已保存的试跑…</p>:report?<><p className="bl-muted mb-5">{report.record_identity?.label||record?.label||'本次病历'} · {detail?.created_at?new Date(detail.created_at).toLocaleString('zh-CN'):''}{packetResult?'':' · 结果需人工复核'}</p><CheckItemsReport key={detail?.run_id} report={report} inProgress={runtimeActive} technicalAccess={detail?.technical_access}/><div className="bl-row mt-6"><Button variant="outline" onClick={download}>下载本次结果</Button><Button variant="outline" disabled={locked||runtimeActive} onClick={()=>void edit()}>返回修改要求</Button><Button variant="outline" disabled={locked||runtimeActive} onClick={()=>go('trial')}>再次试跑</Button></div></>:<div className="bl-empty"><h2>{recoveryNotice?'本次试跑尚未完成':detail?'本次尚未得到可展示的检查结果':'还没有保存的试跑结果'}</h2><p role={recoveryNotice?'status':undefined}>{recoveryNotice||(detail?'这不代表全部正常。可以返回试跑查看状态，已有内容仍保留。':'选择病历并开始试跑后，可以在这里查看结果。')}</p>{restoreError&&<p role="alert">{restoreError}</p>}{recoveryNotice&&<Button variant="outline" disabled={locked||restoring} onClick={()=>void recoverRuns()}>重新读取结果</Button>}<Button variant="outline" disabled={locked} onClick={()=>go('trial')}>返回试跑</Button></div>}</>}
    {step==='publish'&&selected&&<BridgePublishPanel key={runIdentity} version={selected} versionNumber={versionNumber} name={draft.form.name} detail={detail} stale={selectedStale} disabled={locked||runtimeActive||restoring} onBusyChange={busyPublish} onResult={()=>go('result')} onTrial={()=>go('trial')} onReloadTrial={recoverRuns} onPublished={()=>setPublished(true)} published={published}/>}
    <div className="bl-footer">{step!=='draft'&&<Button variant="outline" disabled={locked||runtimeActive} onClick={()=>go(step==='generate'?'draft':step==='trial'?'version':step==='publish'?'result':'generate')}>{step==='generate'?'返回完整草稿':step==='trial'?'返回这一版':step==='publish'?'返回结果':'返回修改'}</Button>}<div className="b2-footer-status" role="status" aria-live="polite"><p>{operation==='saving'?'正在保存选择…':operation==='generating'?`正在生成第 ${nextNumber} 版…`:generationStatusText|| (operation==='target-suggesting'?'正在理解检查范围…':operation==='previewing'?'正在读取样例…':saving?'正在保存选择…':data&&value&&bridgeBackgroundPending(data,value)?'参考记录待确认':dirty?'有更改，尚未保存':value?'已保存':'主要要求已经保存')}</p><p>{step==='generate'?'有修改时需另生成新版本；旧版本和结果保持原样。':runtimeActive?'试跑中；已完成的结果会保留。':''}</p></div>
      {step==='draft'&&<Button disabled={loading||locked||!data} onClick={()=>go(selected?'version':'generate')}>{selected?`查看第 ${versionNumber} 版`:'生成可试跑的版本'}</Button>}
      {step==='generate'&&<><Button variant="outline" disabled={locked||!value||stale} onClick={()=>void manualSave()}>保存，稍后继续</Button>{!blockedGeneration&&<Button disabled={generationProgress==='unsubmitted'?busy||stale:locked||!value||stale||loading||!currentSame&&!numberingReady} onClick={()=>void generate()}>{generationAction}</Button>}</>}
      {step==='result'&&<Button disabled={!detail||locked||runtimeActive||restoring} onClick={()=>go('publish')}>查看发布前核对</Button>}
    </div>
    <Dialog open={!!viewContent} onOpenChange={open=>{if(!open)setViewContent(null);}}><DialogContent className="b1-light b2-dialog b2-source-dialog"><DialogHeader><DialogTitle>{viewContent==='draft'?'查看已保存内容':`查看第 ${versionNumber} 版内容`}</DialogTitle><DialogDescription>{viewContent==='draft'?'以下是这份完整草稿的主要要求；生成页将沿用这些内容。':'以下是这一版已经保存的内容，后续编辑不会改变它。'}</DialogDescription></DialogHeader><div className="b2-dialog-scroll">{viewContent==='draft'?draft.questionnaire?.core_questions?.map(q=><section key={q.key}><h3>{q.title}</h3><p className="whitespace-pre-wrap break-words">{formatReadbackForDisplay(q.readback)}</p></section>):<p className="whitespace-pre-wrap break-words">{savedVersion?.logic_notes||'暂时无法读取这一版内容，请稍后重新查看。'}</p>}</div><DialogFooter><Button variant="outline" onClick={()=>setViewContent(null)}>关闭</Button></DialogFooter></DialogContent></Dialog>
    <Dialog open={!!replacement} onOpenChange={open=>{if(!open)setReplacement(null);}}><DialogContent className="b1-light b2-dialog"><DialogHeader><DialogTitle>重新查看保存内容</DialogTitle><DialogDescription>本页仍保留你的选择。采用已保存内容后，将用服务器保存的选择替换本页内容。</DialogDescription></DialogHeader><p>请先核对本页内容；如果检查要求已变化，也可以返回完整草稿继续修改。</p><DialogFooter><Button variant="outline" onClick={()=>setReplacement(null)}>保留本页内容</Button><Button onClick={()=>{if(replacement){receive(replacement);setStale(false);setError('');setReplacement(null);setNotice('已读取保存内容，请重新核对需要修改的选择。');}}}>采用已保存内容</Button></DialogFooter></DialogContent></Dialog>
  </main></>;
}
