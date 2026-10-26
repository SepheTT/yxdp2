"use client";

import {useEffect, useRef, useState} from 'react';
import {Button} from '@/components/ui/button';
import {Card, CardContent, CardHeader, CardTitle} from '@/components/ui/card';
import {Textarea} from '@/components/ui/textarea';
import TestRunner from '@/components/skill-editor/TestRunner';
import {TableReviewPrepare} from '@/components/skill-run/TableReviewPrepare';
import {CheckRunnerReport} from '@/components/skill-run/CheckRunnerReport';
import {cancelSavedVersionPreview, getCheckRunnerTrialStatus, getSavedVersionPreview,
  type AbilityAuthoringFormInput, type AuthoringFormApplyResult, type CheckRunnerTrialInspection,
  type CheckRunnerTrialOptions, type CheckRunnerTrialReport, type LibraryFile, type SavedVersionPreviewDetail as PreviewDetail} from '@/lib/api';
import {PublishControls, previewMatches} from './PublishControls';

type SavedVersionPreviewDetail = PreviewDetail<unknown>;

type Prepared = {fileId: string; mapping: CheckRunnerTrialOptions['mapping']; materialHash?: string; mappingHash?: string; fileHash?: string};
function trialReport(detail: PreviewDetail<unknown> | null): CheckRunnerTrialReport | null {
  const value=detail?.output_object;
  return value && typeof value==='object' && 'schema_version' in value && value.schema_version==='check_runner/v1' && 'kind' in value && value.kind==='trial' ? value as CheckRunnerTrialReport : null;
}
export function TrialPanel({version,form,files,revision,stale,disabled,previewRunId,recordPreview,onNotesChange,onPublishingChange,onPublished}: {
  version: AuthoringFormApplyResult; form: AbilityAuthoringFormInput; files: Record<string,LibraryFile>; revision: number;
  stale: boolean; disabled: boolean; previewRunId: string | null; recordPreview: (id:string)=>Promise<void>;
  onNotesChange: (notes:string)=>void; onPublishingChange?: (value:boolean)=>void; onPublished?: (id:string)=>Promise<void>;
}) {
  const samples=form.assets.filter(a=>a.role==='input_sample');
  const [file,setFile]=useState(samples[0]?.file_id || '');
  const [prepared,setPrepared]=useState<Prepared | null>(null), [inspection,setInspection]=useState<CheckRunnerTrialInspection | null>(null);
  const [detail,setDetail]=useState<SavedVersionPreviewDetail | null>(null), [listed,setListed]=useState<SavedVersionPreviewDetail | null>(null);
  const [old,setOld]=useState(false), [running,setRunning]=useState(false), [linking,setLinking]=useState(false), [publishing,setPublishing]=useState(false);
  const [request,setRequest]=useState<{token:number; options:CheckRunnerTrialOptions; context:string} | null>(null);
  const [error,setError]=useState(''), [correction,setCorrection]=useState<string | null>(null), [corrections,setCorrections]=useState<string[]>([]), [notice,setNotice]=useState('');
  // Until the saved trials are read, the column UI would show auto-detected defaults that disagree with them.
  const [restoring,setRestoring]=useState(!stale), [restored,setRestored]=useState<Prepared | null>(null);
  const base=`${version.skill_id}:${version.version_id}:${revision}`;
  const initial=useRef(base);
  const inputKey=`${base}:${stale}:${file}:${JSON.stringify(prepared?.mapping || null)}`;
  const inputEpoch=useRef({key:inputKey, value:0});
  if(inputEpoch.current.key!==inputKey)inputEpoch.current={key:inputKey,value:inputEpoch.current.value+1};
  const context=`${inputKey}:${inputEpoch.current.value}`;
  const current=useRef(context);current.current=context;
  const runSequence=useRef(0);
  const restoredPointer=useRef(false);
  const localRun=useRef(false), mounted=useRef(true), seen=useRef<string | null>(null);
  const report=trialReport(detail), list=trialReport(listed);
  const obsolete=stale || old || base!==initial.current || !!report && report.material.file_id!==file;
  const active=running || detail?.status==='running' || detail?.status==='queued';
  useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false;};},[]);
  useEffect(()=>{
    if(base!==initial.current || stale)return;
    const source=current.current;let live=true;
    void getCheckRunnerTrialStatus(version.skill_id,version.version_id).then(value=>{
      if(!live || current.current!==source || localRun.current || value.skill_id!==version.skill_id || value.skill_version_id!==version.version_id)return;
      function restore(run: typeof value.list_run | typeof value.fill_run): SavedVersionPreviewDetail | null {
        return run ? {run_id:run.run_id, skill_id:version.skill_id,skill_version_id:version.version_id,run_purpose:'studio_eval',status:'success',runtime_mode:'deep_agent',output_object:run.output_object,artifacts:[],warnings:[]} : null;
      }
      setListed(restore(value.list_run));if(!restoredPointer.current)setDetail(restore(value.fill_run || value.list_run));
      // Continue from the exact input the latest list confirmed, so an unchanged reload can still fill.
      const material=value.list_run?.output_object.material, mapping=value.list_run?.mapping;
      if(material && mapping && samples.some(a=>a.file_id===material.file_id)) {
        const input={fileId:material.file_id,mapping,mappingHash:material.mapping_hash,fileHash:material.file_hash};
        setFile(material.file_id);setRestored(input);setPrepared(input);
      }
    }).catch(()=>{if(live && current.current===source)setError('无法恢复试做状态，请重试。');}).finally(()=>{if(mounted.current)setRestoring(false);});
    return ()=>{live=false;};
  },[base]);
  const awaitingRestore=restoring && base===initial.current && !stale;
  useEffect(()=>{
    if(!previewRunId || localRun.current || awaitingRestore)return;
    const source=current.current;let live=true;
    void getSavedVersionPreview(previewRunId).then(value=>{
      if(!live || current.current!==source || localRun.current || !previewMatches(value,version))return;
      if(trialReport(value) || ['running','queued'].includes(value.status)) {restoredPointer.current=true;setDetail(value);if(trialReport(value)?.stage==='list')setListed(value);}
    }).catch(()=>{if(live && current.current===source)setError('无法恢复保存的试做，请重试。');});
    return ()=>{live=false;};
  },[base,previewRunId,awaitingRestore]);
  useEffect(()=>{
    if(!detail || !['running','queued'].includes(detail.status) || obsolete)return;
    const source=current.current;let live=true;
    const timer=setInterval(()=>void getSavedVersionPreview(detail.run_id).then(value=>{
      if(live && current.current===source && previewMatches(value,version)) {setDetail(value);if(trialReport(value)?.stage==='list')setListed(value);}
    }).catch(()=>{if(live && current.current===source)setError('暂时无法读取试做状态，请稍后重试。');}),1000);
    return ()=>{live=false;clearInterval(timer);};
  },[detail?.run_id,detail?.status,context,obsolete]);
  const sameMaterial=!!prepared && !!list && list.material.file_id===prepared.fileId
    && (!prepared.mappingHash || list.material.mapping_hash===prepared.mappingHash)
    && (!prepared.fileHash || list.material.file_hash===prepared.fileHash);
  function start(stage:'list'|'fill') {
    if(!prepared || disabled || stale || active || linking || publishing || stage==='fill' && (obsolete || !sameMaterial || listed?.status!=='success'))return;
    localRun.current=true;setOld(false);initial.current=base;setError('');setDetail(null);if(stage==='list')setListed(null);setRunning(true);
    const options:CheckRunnerTrialOptions={stage,limit:5,mapping:prepared.mapping,file_id:prepared.fileId,...(stage==='fill'?{list_run_id:list!.list_run_id}:{})};
    setRequest({token:++runSequence.current, options, context});
  }
  function preparedChange(value:Prepared | null) {
    if(!value && prepared)setOld(true);
    if(value && (report || list) && (value.fileId!==(report || list)!.material.file_id
        || value.mappingHash && value.mappingHash!==(report || list)!.material.mapping_hash
        || value.fileHash && value.fileHash!==(report || list)!.material.file_hash))setOld(true);
    setPrepared(value);
  }
  async function runChange(snapshot:{runId:string | null; running:boolean; detail:SavedVersionPreviewDetail | null; error?:string | null}) {
    if(!mounted.current || !request || request.token!==runSequence.current || request.context!==current.current)return;
    setRunning(snapshot.running);
    if(snapshot.error)setError(snapshot.error);
    if(snapshot.runId && seen.current!==snapshot.runId) {
      seen.current=snapshot.runId;setLinking(true);
      try {await recordPreview(snapshot.runId);} catch {if(request.context===current.current)setError('试做记录未能保存到表单，刷新后可能无法继续，请重试。');}
      finally {if(mounted.current)setLinking(false);}
    }
    if(request.token!==runSequence.current || request.context!==current.current || !mounted.current)return;
    if(snapshot.detail) {
      if(!previewMatches(snapshot.detail,version)) {setError('返回的试做与当前版本不一致，请重新试做。');return;}
      setDetail(snapshot.detail);if(trialReport(snapshot.detail)?.stage==='list')setListed(snapshot.detail);
    }
  }
  function units(ids:string[]) {return report?.units.filter(u=>ids.includes(u.unit_id)).map(u=><p key={u.unit_id}>第{String(u.source.row)}行 · {u.text} · {u.reason}<Button variant="ghost" size="sm" disabled={disabled || obsolete} onClick={()=>setCorrection('')}>这里不对</Button></p>);}
  return <Card className="min-w-0" data-testid="authoring-trial"><CardHeader><CardTitle className="text-base">试做与发布</CardTitle></CardHeader><CardContent className="space-y-4">
    {obsolete && <p role="status">结果是旧的</p>}{error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {samples.length>0 && <>
      <label className="block space-y-2 text-sm">输入样例文件<select aria-label="输入样例文件" className="h-10 w-full rounded-md border bg-background px-3" value={file} disabled={disabled || active || publishing} onChange={e=>{setFile(e.target.value);setPrepared(null);setInspection(null);setOld(true);}}>
        {samples.map(a=><option key={a.file_id} value={a.file_id}>{files[a.file_id]?.original_name || '文件信息暂不可用'}</option>)}
      </select></label>
      {awaitingRestore ? <p role="status">正在恢复上次试做的设置…</p> : <TableReviewPrepare key={`${base}:${file}`} skillId={version.skill_id} versionId={version.version_id} generic trial preselectedFileId={file}
        restoredMapping={restored?.fileId===file ? restored.mapping : undefined}
        canRun={!disabled && !stale && !active && !publishing} onInspected={setInspection} onMappingChange={()=>{if(report || list)setOld(true);}} onPrepared={preparedChange}/>}
      <div className="flex flex-wrap gap-2"><Button disabled={!prepared || disabled || stale || active || linking || publishing} onClick={()=>start('list')}>列清单</Button>
        <Button disabled={!prepared || !sameMaterial || listed?.status!=='success' || obsolete || disabled || active || linking || publishing} onClick={()=>start('fill')}>试填前 5 组</Button>
        {active && <Button variant="outline" disabled={!detail?.run_id} onClick={()=>{if(detail)void cancelSavedVersionPreview(detail.run_id).catch(()=>setError('停止请求未完成，请重试。'));}}>停止试做</Button>}
      </div>
    </>}
    {request && <TestRunner key={request.token} promptTemplate="" inputs={{}} inputFiles={[request.options.file_id]} modelConfig={{model:'',temperature:0,max_tokens:0}}
      skillId={version.skill_id} skillVersionId={version.version_id} savedVersionPreview hideControls autoRunToken={request.token}
      runtimeOptions={{check_runner_trial:request.options}} beforeRun={()=>request.context===current.current && !stale && !disabled} onSavedVersionRunChange={runChange}/>}
    {active && <p role="status">正在试做…</p>}
    {detail?.status==='failed' && <p role="alert">试做未完成：{detail.error_text || '请核对结果后重试。'}</p>}
    {detail?.status==='cancelled' && <p role="status">试做已停止，请重新试做。</p>}
    {report && <section aria-label="试做结果" className="space-y-4">
      <p>{report.coverage.total} 行都看过了</p>
      {inspection?.scopes.map(scope=>{const ids=report.units.filter(u=>u.scope_ids.includes(scope.scope_id)).map(u=>u.unit_id);return <details key={scope.scope_id}><summary>{scope.text} · {report.coverage.by_scope[scope.scope_id] || 0} 行 · 看是哪些</summary>{units(ids)}</details>;})}
      <p>作参考 {report.coverage.reference} 行</p>
      <details><summary>没归属 {report.coverage.unassigned.length} 行</summary>{units(report.coverage.unassigned)}</details>
      <details><summary>没判出来 {report.coverage.scope_pending.length} 行</summary>{units(report.coverage.scope_pending)}</details>
      {Object.entries(report.coverage.reason_groups).map(([reason,ids])=><details key={reason} open={ids.length<=3}><summary>{reason}（{ids.length} 行）</summary>{units(ids)}</details>)}
      <Button variant="outline" disabled={disabled || obsolete} onClick={()=>setCorrection('')}>这里不对</Button>
      {report.stage==='fill' && <p role="status">{detail?.status==='success' ? '试填完成' : '部分试填未完成，请核对结果'}</p>}
      {report.objects.map((obj,i)=><section className="space-y-3 rounded-md border p-3" key={i}><h3 className="font-medium">{obj.group.label}</h3><CheckRunnerReport report={obj} initialView="checklist" onCorrection={!disabled && !obsolete ? ()=>setCorrection('') : undefined}/></section>)}
    </section>}
    {correction!==null && <div className="space-y-2"><label>一句话说明<Textarea aria-label="一句话说明" value={correction} onChange={e=>setCorrection(e.target.value)}/></label><Button disabled={!correction.trim() || obsolete || disabled} onClick={()=>{setCorrections(values=>[...values,correction.trim()]);setCorrection(null);}}>加入批改</Button></div>}
    {corrections.length>0 && <section className="space-y-2"><h3>批改 {corrections.length} 条</h3>{corrections.map((text,i)=><p key={i}>{text}</p>)}
      <Button disabled={disabled || active || publishing || obsolete} onClick={()=>{onNotesChange([form.notes,...corrections.map(text=>`- ${text}`)].filter(Boolean).join('\n'));setCorrections([]);setOld(true);setNotice('说明已修改，请重新生成后试做');}}>写进“注意事项和举例”</Button></section>}
    <PublishControls version={version} name={form.name} detail={detail} stale={obsolete} disabled={disabled || active || linking} requireFill noSample={!samples.length}
      onPublishingChange={value=>{setPublishing(value);onPublishingChange?.(value);}} onPublished={onPublished}/>
  </CardContent></Card>;
}
