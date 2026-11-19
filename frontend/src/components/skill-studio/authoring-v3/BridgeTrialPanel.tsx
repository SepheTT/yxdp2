"use client";
import {useEffect,useRef,useState} from 'react';
import {Check,LoaderCircle} from 'lucide-react';
import {Button} from '@/components/ui/button';
import TestRunner from '@/components/skill-editor/TestRunner';
import {PatientRecordPicker,type PendingRecordSelection} from '@/components/chat/PatientRecordPicker';
import {isCancellableSkillRunStatus,isTerminalSkillRunStatus} from '@/components/skill-run/skillRunStatus';
import {cancelSavedVersionPreview,type AuthoringFormApplyResult,type SavedVersionPreviewDetail,type PacketTrialStageCode,type PacketTrialStage} from '@/lib/api';
import {bridgeError,bridgeRecoveryNotice} from './bridge-model';

type Detail=SavedVersionPreviewDetail<unknown>;
export function matchesBridgeTrial(detail:Detail,version:AuthoringFormApplyResult){return detail.run_purpose==='studio_eval'&&detail.skill_id===version.skill_id&&detail.skill_version_id===version.version_id;}
export function BridgeTrialPanel({version,versionNumber,record,onRecord,columns,aspects,disabled,detail,onDetail,onBusyChange,recordPreview,onRecover,onResult,history,onHistory}:{
  version:AuthoringFormApplyResult;versionNumber:number;record:PendingRecordSelection|null;onRecord:(record:PendingRecordSelection)=>void;
  columns:number;aspects:number;disabled:boolean;detail:Detail|null;onDetail:(detail:Detail|null)=>void;onBusyChange:(busy:boolean)=>void;
  onRecover:()=>Promise<Detail|null>;
  recordPreview:(runId:string)=>Promise<void>;onResult:()=>void;history:Detail[];onHistory:(detail:Detail)=>void;
}) {
  const [picker,setPicker]=useState(false),[attempted,setAttempted]=useState(false),[running,setRunning]=useState(false),[stopping,setStopping]=useState(false),[stopRequested,setStopRequested]=useState(false);
  const [connection,setConnection]=useState(false),[uncertain,setUncertain]=useState(false),[recovering,setRecovering]=useState(false),[error,setError]=useState(''),[request,setRequest]=useState<{token:number;record:PendingRecordSelection}|null>(null);
  const sequence=useRef(0),starting=useRef(false),seen=useRef(new Set<string>()),alive=useRef(true);
  const active=isCancellableSkillRunStatus(detail?.status)||running&&!detail;
  const recoveryNotice=bridgeRecoveryNotice(detail);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  useEffect(()=>{onBusyChange(active);return()=>onBusyChange(false);},[active,onBusyChange]);
  async function change(snapshot:{runId:string|null;running:boolean;detail:Detail|null;error?:string|null}) {
    if(!alive.current)return;
    if(snapshot.detail&&!matchesBridgeTrial(snapshot.detail,version)){setError('返回的试跑与当前版本不一致，请重新读取已保存版本。');setRunning(false);return;}
    setRunning(snapshot.running);if(snapshot.error)setConnection(true);
    if(snapshot.detail){onDetail(snapshot.detail);if(isTerminalSkillRunStatus(snapshot.detail.status)){setConnection(false);starting.current=false;}}
    if(snapshot.runId&&!seen.current.has(snapshot.runId)){
      seen.current.add(snapshot.runId);
      try{await recordPreview(snapshot.runId);}catch(reason){if(alive.current){setError('试跑关联尚未保存，已有结果保留。请重试保存关联后再离开。');seen.current.delete(snapshot.runId);}}
    }
    if(!snapshot.running&&!snapshot.runId){setUncertain(true);setError('暂时无法确认试跑是否开始，请先重新查看已保存的试跑，再决定是否重试。');}
  }
  function start() {
    setAttempted(true);if(!record){document.getElementById('bridge-trial-record')?.focus();return;}
    if(disabled||active||uncertain||starting.current)return;
    starting.current=true;onDetail(null);setError('');setConnection(false);setStopRequested(false);setRunning(true);setRequest({token:++sequence.current,record});
  }
  async function recover(){if(recovering)return;setRecovering(true);try{const found=await onRecover();if(found&&alive.current){onDetail(found);setUncertain(false);setError('');setRunning(false);starting.current=false;}}catch{if(alive.current)setError('暂时无法读取已保存的试跑，请稍后重新查看。');}finally{if(alive.current)setRecovering(false);}}
  async function stop() {
    if(!detail?.run_id||stopping||stopRequested)return;setStopping(true);setError('');
    try{await cancelSavedVersionPreview(detail.run_id);if(alive.current)setStopRequested(true);}catch(reason){if(alive.current)setError(bridgeError(reason));}finally{if(alive.current)setStopping(false);}
  }
  const events=detail?.events||[];
  const projection=detail?.packet_progress?.schema_version==='packet-progress/v1'&&detail.packet_progress.basis==='persisted_execution_ledger'?detail.packet_progress:null;
  // Only durable/event evidence advances stages. Missing stage data is never replaced with a timer.
  const eventStage=events.reduce((stage,event)=>{
    const key=[event.phase,event.stage,event.event_type].filter(Boolean).join(' ');
    return /summari|report|汇总/.test(key)?Math.max(stage,3):/check_packet|packet_progress|judg|逐项/.test(key)?Math.max(stage,2):/narrative|prepar|整理/.test(key)?Math.max(stage,1):/read|读取/.test(key)?Math.max(stage,0):stage;
  },-1);
  const labels:Record<PacketTrialStageCode,[string,string]>={background_select:['正在挑选参考记录…','已挑选参考记录'],source_read:['正在读取材料…','已读取材料'],narrative:['正在整理病程…','已整理病程'],
    judgement:['正在逐项检查…','已逐项检查'],followup:['正在补充未完成项…','已返回补充结果'],summarizing:['正在汇总结果…','已汇总结果']};
  const codes:PacketTrialStageCode[]=[...(projection?.stages.some(s=>s.code==='background_select')?['background_select' as const]:[]),'source_read','narrative','judgement','followup','summarizing'];
  const stages=codes.flatMap<{code:PacketTrialStageCode;state:PacketTrialStage['state'];detail:PacketTrialStage|undefined}>((code,index)=>{
    const saved=projection?.stages.find(s=>s.code===code);
    if(projection){
      if(saved?.state==='not_required'||code==='followup'&&(!saved||saved.state==='pending'))return [];
      return [{code,state:saved?.state||'pending',detail:saved}];
    }
    if(code==='followup'||code==='narrative'&&!columns)return [];
    const legacyIndex=index>3?3:index;
    // Legacy events only establish the named active step; they do not prove earlier steps completed.
    return [{code,state:legacyIndex===eventStage?'running':'pending',detail:undefined}];
  });
  function stageCounts(stage:PacketTrialStage|undefined) {
    if(stage?.segments)return `已整理完成 ${stage.segments.completed} / ${stage.segments.total} 段${stage.segments.failed?`；${stage.segments.failed} 段未完成`:''}`;
    if(stage?.pages)return `已处理 ${stage.pages.completed+stage.pages.failed} / ${stage.pages.total} 组${stage.pages.failed?`；${stage.pages.failed} 组未完成`:''}`;
    if(stage?.code==='followup'&&stage.requested_pages)return `已返回 ${stage.response_pages||0} / ${stage.requested_pages} 组补充结果`;
    return null;
  }
  return <div className="bl-stack">
    {error&&<div className="bl-callout bl-error" role="alert"><p>{error}</p>{detail?.run_id&&<Button variant="outline" disabled={disabled} onClick={()=>void recordPreview(detail.run_id).then(()=>setError('')).catch(()=>setError('暂时未能保存关联，结果仍保留，请稍后重试。'))}>重试保存关联</Button>}{uncertain&&<Button variant="outline" disabled={recovering} onClick={()=>void recover()}>重新查看试跑状态</Button>}</div>}
    {active?<section className="bl-card"><div className="bl-card-body"><h2>正在试跑第 {versionNumber} 版</h2><p className="bl-muted">已开始检查，请稍候。结果会按已完成的项目逐项保留。</p>
      {connection&&<p className="bl-callout bl-warning" role="status">连接已断开，正在查看后台结果，请勿重复试跑。</p>}
      <ol className="b2-trial-stages" aria-label="试跑进度">{stages.map((stage,i)=><li key={stage.code} aria-current={stage.state==='running'&&(!projection||projection.stage===stage.code)?'step':undefined}><span className="b2-stage-dot">{stage.state==='completed'?<Check size={14}/>:stage.state==='running'?<LoaderCircle size={15} className="b2-busy"/>:i+1}</span><strong>{labels[stage.code][stage.state==='completed'?1:0]}</strong><span>{stage.state==='completed'?'已完成':stage.state==='running'?'正在进行':stage.state==='stopped'?'已停止':'尚未开始'}{stageCounts(stage.detail)&&<small className="block">{stageCounts(stage.detail)}</small>}</span></li>)}</ol>
      <p className="bl-help-text">只显示已经发生的阶段，不估算剩余时间。</p>{projection&&<p className="bl-help-text">阶段结束表示该步骤已返回；检查完成程度以最终报告为准。</p>}{stages.every(s=>s.state==='pending')&&<p role="status" className="bl-help-text">试跑中</p>}
      <div className="bl-divider"/><div className="bl-between"><p className="bl-help-text">已完成的结果会保留。</p><Button variant="outline" disabled={!detail?.run_id||stopping||stopRequested} onClick={()=>void stop()}>{stopRequested?'正在停止试跑…':'停止试跑'}</Button></div>
    </div></section>:<>
      {recoveryNotice?<div role="status" className="bl-callout bl-warning"><p>{recoveryNotice}</p><Button variant="outline" disabled={recovering||disabled} onClick={()=>void recover()}>{recovering?'正在读取…':'重新读取结果'}</Button></div>:<>
        {detail?.status==='cancelled'&&<p role="status" className="bl-callout">本次试跑已停止，已完成的结果保留。</p>}
        {detail?.status==='failed'&&<p role="status" className="bl-callout bl-warning">这次试跑未能全部完成，已完成的结果保留。请查看逐项原因。</p>}
      </>}
      <section className="bl-card" id="bridge-trial-record" tabIndex={-1}><div className="bl-card-head"><h2>用哪份病历试跑</h2><p>选择只用于本次试跑，不会改变这一版的检查要求。</p></div><div className="bl-card-body">
        <div className="bl-reference"><div><strong>{record?.label||'还没有选择病历'}</strong><p>从你有权查看的病历中选择一份。</p></div><Button variant="outline" disabled={disabled} onClick={()=>setPicker(true)}>{record?'更换病历':'选择病历'}</Button></div>
        {attempted&&!record&&<p role="alert" className="b2-required">请先选择一份病历，再开始试跑。</p>}
        <div className="bl-callout"><h3>本次使用已保存版本</h3><p>检查 {aspects} 个方面</p><p>{columns?'先整理病程，再逐项检查':'不整理病程，直接逐项检查'}</p></div><p className="bl-help-text mt-4">试跑结果需人工复核。生成版本不会自动开始试跑，也不会发布。</p>
        <div className="bl-between mt-6"><p className="bl-help-text">本次使用第 {versionNumber} 版；点击开始试跑后才会运行。</p><Button disabled={disabled||uncertain} onClick={start}>开始试跑</Button></div>
      </div></section>
      {detail&&<Button variant="outline" onClick={onResult}>查看结果</Button>}
    </>}
    {history.length>0&&<details className="bl-card"><summary className="p-5 cursor-pointer">查看之前的试跑（{history.length} 次）</summary><div className="bl-card-body bl-stack">{history.map(run=><div className="bl-between" key={run.run_id}><p>{run.output_object&&typeof run.output_object==='object'&&'record_identity' in run.output_object?(run.output_object as {record_identity?:{label?:string}}).record_identity?.label||'已保存的试跑':'已保存的试跑'} · 第 {versionNumber} 版 · {new Date(run.created_at||run.started_at||'').toLocaleString('zh-CN')}</p><Button variant="outline" onClick={()=>onHistory(run)}>查看结果</Button></div>)}</div></details>}
    {request&&<TestRunner key={request.token} promptTemplate="" inputs={{encounter:{encounter_id:request.record.encounterId,version_id:request.record.versionId}}} inputFiles={[]} modelConfig={{model:'',temperature:0,max_tokens:0}} skillId={version.skill_id} skillVersionId={version.version_id} savedVersionPreview hideControls autoRunToken={request.token} beforeRun={()=>!disabled&&alive.current} onSavedVersionRunChange={change}/>}
    <PatientRecordPicker open={picker} onClose={()=>setPicker(false)} mode="select_material" title="选择试跑病历" description="选择一份病历，看看这一版会给出什么结果。" selectActionLabel="选择这份病历" onSelect={onRecord}/>
  </div>;
}
