"use client";

import {useEffect, useRef, useState} from 'react';
import {toast} from 'sonner';
import {Button} from '@/components/ui/button';
import {Checkbox} from '@/components/ui/checkbox';
import {Textarea} from '@/components/ui/textarea';
import {Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle} from '@/components/ui/dialog';
import {getSavedVersionPreview, getSkillDetail, listSkillVersions, publishSkillVersion, getPublishGateReadinessFromError,
  type AuthoringFormApplyResult, type SavedVersionPreviewDetail as PreviewDetail} from '@/lib/api';

type SavedVersionPreviewDetail = PreviewDetail<unknown>;

export function previewMatches(detail: SavedVersionPreviewDetail | null, version: AuthoringFormApplyResult) {
  return !!detail && detail.skill_id === version.skill_id && detail.skill_version_id === version.version_id && detail.run_purpose === 'studio_eval';
}
export function previewCanPublish(detail: SavedVersionPreviewDetail | null, version: AuthoringFormApplyResult, requireFill = false) {
  const value=detail?.output_object as import('@/lib/api').CheckRunnerTrialReport | null;
  return previewMatches(detail, version) && detail?.status === 'success' && !detail.error_text && !detail.cancel_requested_at
    && !!(detail.output?.trim() || detail.output_object || detail.artifacts.length)
    && (!requireFill || value?.schema_version === 'check_runner/v1' && value.kind === 'trial'
      && value.stage === 'fill' && Array.isArray(value.objects) && value.objects.length > 0
      && !value.coverage.scope_pending.length && value.objects.every(object=>!object.completion.technical_incomplete));
}
export function PublishControls({version, name, detail, stale, disabled, noSample = false, requireFill = false, onPublishingChange, onPublished, formatError}: {
  version: AuthoringFormApplyResult; name: string; detail: SavedVersionPreviewDetail | null; stale: boolean; disabled: boolean;
  noSample?: boolean; requireFill?: boolean; formatError?: (error:unknown)=>string; onPublishingChange?: (value:boolean)=>void; onPublished?: (id:string, entry?: import('@/lib/api').RecordBatchEntry | null, message?: string | null, warnings?: string[])=>Promise<void>;
}) {
  const [open,setOpen]=useState(false), [checked,setChecked]=useState(false), [busy,setBusy]=useState(false);
  const [published,setPublished]=useState(false), [note,setNote]=useState(''), [scope,setScope]=useState('正在读取使用范围…'), [error,setError]=useState('');
  const inputKey=`${version.skill_id}:${version.version_id}:${detail?.run_id}:${stale}:${disabled}:${noSample}`;
  const epoch=useRef({key:inputKey,value:0});
  if(epoch.current.key!==inputKey)epoch.current={key:inputKey,value:epoch.current.value+1};
  const identity=`${inputKey}:${epoch.current.value}`;
  const current=useRef(identity); current.current=identity;
  const valid=!stale && !disabled && (noSample || previewCanPublish(detail,version,requireFill));
  useEffect(()=>{setChecked(false);setOpen(false);},[identity]);
  useEffect(()=>{
    let live=true;setPublished(false);
    void getSkillDetail(version.skill_id).then(s=>{if(live)setScope(({user:'仅本人',shared:'共享',system:'系统'} as Record<string,string>)[s.visibility_scope || ''] || '请核对使用范围');}).catch(()=>{if(live)setScope('暂时无法读取使用范围');});
    void listSkillVersions(version.skill_id).then(items=>{if(live)setPublished(items.some(v=>v.skill_version_id===version.version_id && v.is_published));}).catch(()=>{});
    return ()=>{live=false;};
  },[version.skill_id,version.version_id]);
  async function publish() {
    if(!checked || !valid || busy)return;
    const source=current.current;setBusy(true);onPublishingChange?.(true);setError('');
    try {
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
    } catch(reason) {setError(formatError?.(reason) || getPublishGateReadinessFromError(reason)?.message_zh || (reason instanceof Error ? `发布未完成：${reason.message}` : '暂时无法发布，请稍后重试。'));}
    finally {setBusy(false);onPublishingChange?.(false);}
  }
  return <div className="space-y-3">
    {noSample && <p role="status" className="text-sm text-muted-foreground">未经样例试做</p>}
    {published ? <p role="status">已发布。可在能力页查看和使用。</p> : <Button disabled={!valid || busy} onClick={()=>{setChecked(false);setOpen(true);}}>发布能力</Button>}
    {error && <p role="alert">{error}</p>}
    <Dialog open={open && valid} onOpenChange={value=>{if(!busy)setOpen(value);}}><DialogContent>
      <DialogHeader><DialogTitle>确认发布能力</DialogTitle><DialogDescription>发布的是当前已保存版本。平台仍会检查发布条件。</DialogDescription></DialogHeader>
      <p>{name} · 使用范围：{scope}</p>
      <label>版本说明（选填）<Textarea value={note} disabled={busy} onChange={e=>setNote(e.target.value)}/></label>
      <label className="flex items-start gap-2 text-sm"><Checkbox aria-label="我已看过检查项和试跑结果" checked={checked} disabled={busy} onCheckedChange={value=>setChecked(value===true)}/>我已看过检查项和试跑结果</label>
      <DialogFooter><Button disabled={!checked || !valid || busy} onClick={()=>void publish()}>{busy ? '正在发布…' : '确认发布'}</Button></DialogFooter>
    </DialogContent></Dialog>
  </div>;
}
