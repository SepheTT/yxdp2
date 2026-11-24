"use client";

import {AuthoringProgressStatus} from './AuthoringProgressStatus';
import {useEffect, useRef, useState, type ReactNode} from 'react';
import {toast} from 'sonner';
import {isPartialWritingCompletion} from '@/lib/check-result-completion';
import {Button} from '@/components/ui/button';
import {Checkbox} from '@/components/ui/checkbox';
import {Textarea} from '@/components/ui/textarea';
import {Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle} from '@/components/ui/dialog';
import {ApiRequestError, getSavedVersionPreview, getSkillDetail, listSkillVersions, publishSkillVersion, getPublishGateReadinessFromError, getDecisionPublishGate,
  type DecisionPublishGate,
  type AuthoringFormApplyResult, type SavedVersionPreviewDetail as PreviewDetail} from '@/lib/api';
import {bridgeError} from './bridge-model';

type SavedVersionPreviewDetail = PreviewDetail<unknown>;

export function previewMatches(detail: SavedVersionPreviewDetail | null, version: AuthoringFormApplyResult) {
  return !!detail && detail.skill_id === version.skill_id && detail.skill_version_id === version.version_id && detail.run_purpose === 'studio_eval';
}
export function previewCanPublish(detail: SavedVersionPreviewDetail | null, version: AuthoringFormApplyResult, requireFill = false) {
  const value=detail?.output_object as import('@/lib/api').CheckRunnerTrialReport | null;
  return previewMatches(detail, version) && detail?.status === 'success' && !detail.error_text && !detail.cancel_requested_at
    && !isPartialWritingCompletion(detail.result_view?.result_completion)
    && !!(detail.output?.trim() || detail.output_object || detail.artifacts.length)
    && (!requireFill || value?.schema_version === 'check_runner/v1' && value.kind === 'trial'
      && value.stage === 'fill' && Array.isArray(value.objects) && value.objects.length > 0
      && !value.coverage.scope_pending.length && value.objects.every(object=>!object.completion.technical_incomplete));
}
export function publishError(error: unknown): string {
  const gate = getPublishGateReadinessFromError(error);
  if (gate) return gate.message_zh;
  const raw = error instanceof ApiRequestError ? error.detail || error.error_code || error.message
    : error instanceof Error ? error.message : '';
  if (raw.includes('sandbox')) return '当前版本还没有通过运行环境验证，请在专业编辑器中检查并完成验证。';
  if (error instanceof ApiRequestError && error.status === 403) return '你目前没有发布这项能力的权限，请联系管理员。';
  return bridgeError(error, undefined, '这次未能发布，当前版本和试跑结果已保留，请稍后重试。');
}
export function PublishControls({version, name, detail, stale, disabled, noSample = false, requireFill = false, requiresAdmin = false, adminReviewed, blockedHelp, onPublishingChange, onPublished}: {
  version: AuthoringFormApplyResult; name: string; detail: SavedVersionPreviewDetail | null; stale: boolean; disabled: boolean;
  adminReviewed?: boolean; requiresAdmin?: boolean; noSample?: boolean; requireFill?: boolean; blockedHelp?: ReactNode;
  onPublishingChange?: (value:boolean)=>void; onPublished?: (id:string, entry?: import('@/lib/api').RecordBatchEntry | null, message?: string | null, warnings?: string[])=>Promise<void>;
}) {
  const [open,setOpen]=useState(false), [checked,setChecked]=useState(false), [busy,setBusy]=useState(false);
  const [published,setPublished]=useState(false), [note,setNote]=useState(''), [scope,setScope]=useState('正在读取使用范围…'), [error,setError]=useState('');
  const [gate,setGate]=useState<DecisionPublishGate|null>(null), [checking,setChecking]=useState(false), [gateError,setGateError]=useState(''), [reminder,setReminder]=useState(false);
  const inputKey=`${version.skill_id}:${version.version_id}:${detail?.run_id}:${stale}:${disabled}:${noSample}`;
  const epoch=useRef({key:inputKey,value:0});
  if(epoch.current.key!==inputKey)epoch.current={key:inputKey,value:epoch.current.value+1};
  const identity=`${inputKey}:${epoch.current.value}`;
  const current=useRef(identity); current.current=identity;
  const valid=!stale && !disabled && (noSample || previewCanPublish(detail,version,requireFill));
  useEffect(()=>{setChecked(false);setOpen(false);},[identity]);
  useEffect(()=>{
    if(!open)return;
    let live=true;setGate(null);setChecking(true);setGateError('');setReminder(false);
    void getDecisionPublishGate(version.skill_id,version.version_id).then(value=>{if(live)setGate(value);})
      .catch(()=>{if(live)setGateError('暂时无法读取发布检查，请重试。');}).finally(()=>{if(live)setChecking(false);});
    return ()=>{live=false;};
  },[open,identity,version.skill_id,version.version_id]);
  const outstanding=gate?.items.filter(i=>!i.passed && i.blocking!==false) || [];
  const completed=gate?.items.filter(i=>i.passed) || [];
  const gateReady=!!gate && !outstanding.length && gate.ready;
  function actionHref(code:string) {
    const url=new URL(window.location.href);
    if(url.searchParams.has('draft_id')) {
      url.searchParams.set('authoring_step',['rules_valid','rules_confirmed','questions_answered'].includes(code)?'3':'4');
      return url.pathname+url.search+'#'+(['rules_valid','rules_confirmed','questions_answered'].includes(code)?'authoring-rules':'authoring-trial');
    }
    return `/skills/${encodeURIComponent(version.skill_id)}?version_id=${encodeURIComponent(version.version_id)}`;
  }
  useEffect(()=>{
    let live=true;setPublished(false);
    void getSkillDetail(version.skill_id).then(s=>{if(live)setScope(({user:'仅本人',shared:'共享',system:'系统'} as Record<string,string>)[s.visibility_scope || ''] || '请核对使用范围');}).catch(()=>{if(live)setScope('暂时无法读取使用范围');});
    void listSkillVersions(version.skill_id).then(items=>{if(live)setPublished(items.some(v=>v.skill_version_id===version.version_id && v.is_published));}).catch(()=>{});
    return ()=>{live=false;};
  },[version.skill_id,version.version_id]);
  async function publish() {
    if(!checked || !valid || !gateReady || busy)return;
    const source=current.current;setBusy(true);onPublishingChange?.(true);setError('');
    try {
      const latestGate=await getDecisionPublishGate(version.skill_id,version.version_id);
      if(current.current!==source)return;
      setGate(latestGate);
      if(!latestGate.ready || latestGate.items.some(i=>!i.passed && i.blocking!==false)){setChecked(false);return;}
      if(!noSample) {
        const latest=await getSavedVersionPreview(detail!.run_id);
        if(!previewCanPublish(latest,version,requireFill) || current.current!==source) {setError('试跑结果已失效，请重新试跑并核对。');return;}
      }
      if(current.current!==source)return;
      const result=await publishSkillVersion(version.skill_id,version.version_id,note);
      if(current.current!==source)return;
      setPublished(true);setOpen(false);toast.success(result.record_batch_entry ? '能力已发布；已生成批量草稿，由管理员试跑后发布' : '能力已发布');
      if(result.warnings?.length)setError(result.warnings.join('；'));
      await onPublished?.(version.version_id, result.record_batch_entry, result.record_batch_message, result.warnings);
    } catch(reason) {setError(publishError(reason));}
    finally {setBusy(false);onPublishingChange?.(false);}
  }
  return <div className="space-y-3">
    <AuthoringProgressStatus saved trial={stale?undefined:detail?['queued','running'].includes(detail.status)?'running':previewCanPublish(detail,version,requireFill)?'done':'failed':undefined}
      reviewed={requiresAdmin?adminReviewed ?? gate?.items.find(item=>item.code==='record_admin_review')?.passed:'not_required'} published={published} scope={scope}/>
    {stale&&<p role="status">要求已改动，请按新要求再试一次。</p>}
    {noSample && <p role="status" className="text-sm text-muted-foreground">未经样例试做</p>}
    {published ? <p role="status">已发布。可在能力页查看和使用。</p> : <div className="flex flex-wrap items-center gap-2">
      <Button disabled={!valid || busy} onClick={()=>{setChecked(false);setOpen(true);}}>发布能力</Button>
      {!valid && blockedHelp}
    </div>}
    {error && <p role="alert">{error}</p>}
    <Dialog open={open && valid} onOpenChange={value=>{if(!busy)setOpen(value);}}><DialogContent>
      <DialogHeader><DialogTitle>确认发布能力</DialogTitle><DialogDescription>发布的是当前已保存版本。平台仍会检查发布条件。</DialogDescription></DialogHeader>
      <p>{name} · 使用范围：{scope}</p>
      <label>版本说明（选填）<Textarea value={note} disabled={busy} onChange={e=>setNote(e.target.value)}/></label>
      <section aria-label="发布检查" className="space-y-3">
        {checking && <p role="status">正在检查发布条件…</p>}
        {gateError && <p role="alert">{gateError}<Button variant="link" onClick={()=>{setOpen(false);window.setTimeout(()=>setOpen(true),0);}}>重新检查</Button></p>}
        {!!outstanding.length && <p role="status">还有 {outstanding.length} 件事要处理才能发布</p>}
        {outstanding.map(item=><div key={item.code} className="space-y-2 rounded-md border p-3 text-sm"><p>{item.message}</p>
          {item.code==='record_admin_review'?<><Button variant="outline" size="sm" onClick={()=>setReminder(true)}>提醒管理员</Button>
            {reminder && <p role="status">请将“{name}”的能力链接与当前版本交给管理员，在能力详情核对病历内容和原文。</p>}
            <a className="ml-2 underline" href={`/skills/${encodeURIComponent(version.skill_id)}?version_id=${encodeURIComponent(version.version_id)}`}>去看管理员核对</a></>:
            <a className="underline" href={actionHref(item.code)}>去看</a>}</div>)}
        {!!completed.length && <details className="rounded-md border p-3 text-sm"><summary className="cursor-pointer">已完成 {completed.length} 项</summary>
          <ul className="mt-2 space-y-1">{completed.map(item=><li key={item.code}>{item.message}</li>)}</ul></details>}
        {gate?.items.filter(i=>!i.passed && i.blocking===false).map(i=><p key={i.code} className="text-sm text-muted-foreground">提示：{i.message}</p>)}
      </section>
      <label className="flex items-start gap-2 text-sm"><Checkbox aria-label="我已看过检查项和试跑结果" checked={checked} disabled={busy} onCheckedChange={value=>setChecked(value===true)}/>我已看过检查项和试跑结果</label>
      <DialogFooter><Button disabled={!checked || !valid || !gateReady || checking || busy} onClick={()=>void publish()}>{busy ? '正在发布…' : '确认发布'}</Button></DialogFooter>
    </DialogContent></Dialog>
  </div>;
}
