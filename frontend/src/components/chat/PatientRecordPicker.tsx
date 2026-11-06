"use client";
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { listPatientRecordEncounters, listPatientRecordEncounterVersions, type PatientRecordEncounter, type PatientRecordVersion } from '@/lib/api';
import { bindPatientRecord, newPatientRecordChat } from '@/lib/patient-record-chat';
import { patientRecordEncounterLabel, patientRecordUploadTime, versionStatusLabel, patientRecordRunReady } from '@/lib/patient-records';
import { Files, X } from 'lucide-react';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';

export type PendingRecordSelection = {encounterId:string;versionId:string;label:string};
export function PatientRecordPicker({open,onClose,sessionId,onBound,revision=0,mode='bind_chat',onSelect}:{open:boolean;onClose:()=>void;sessionId?:string;onBound?:()=>void;revision?:number;mode?:'bind_chat'|'select_material';onSelect?:(record:PendingRecordSelection)=>void}) {
  const router=useRouter();
  const [encounters,setEncounters]=useState<PatientRecordEncounter[]>([]);
  const [selected,setSelected]=useState<PatientRecordEncounter|null>(null);
  const [versions,setVersions]=useState<PatientRecordVersion[]>([]);
  const [error,setError]=useState(''); const [busy,setBusy]=useState(false);
  useEffect(()=>{
    if (!open) return;
    let stale=false; setSelected(null);setVersions([]);setEncounters([]);setError('');setBusy(true);
    void (async()=>{
      const items:PatientRecordEncounter[]=[];let offset=0;
      while(true) {const page=await listPatientRecordEncounters('active',undefined,200,offset); items.push(...page.items);
        if(items.length>=page.total)break;if(!page.items.length)throw new Error('病历列表未完整返回');offset+=page.items.length;}
      if(!stale)setEncounters(items);
    })().catch(e=>{if(!stale)setError(String(e.message));}).finally(()=>{if(!stale)setBusy(false);});
    return ()=>{stale=true;};
  },[open]);
  useEffect(()=>{
    if(!selected)return;let stale=false;setVersions([]);setError('');setBusy(true);
    void listPatientRecordEncounterVersions(selected.encounter_id).then(r=>{if(!stale)setVersions(r.items);})
      .catch(e=>{if(!stale)setError(String(e.message));}).finally(()=>{if(!stale)setBusy(false);});
    return()=>{stale=true;};
  },[selected]);
  async function choose(version:PatientRecordVersion) {
    if(!selected || mode==='select_material' && !patientRecordRunReady(version))return;setBusy(true);setError('');
    try {
      if(mode==='select_material') {onSelect?.({encounterId:selected.encounter_id,versionId:version.version_id,label:`${patientRecordEncounterLabel(selected)} · 第 ${version.upload_sequence} 版`});}
      else if(sessionId){await bindPatientRecord(sessionId,selected.encounter_id,version.version_id,revision);onBound?.();}
      else {const id=await newPatientRecordChat(selected.encounter_id,version.version_id);router.push(`/chat/${id}`);}
      onClose();
    }catch(e){setError(e instanceof Error?e.message:'绑定失败');}finally{setBusy(false);}
  }
  return <Dialog open={open} onOpenChange={value=>{if(!value)onClose();}}><DialogContent aria-describedby={undefined} className="max-h-[85vh] overflow-y-auto">
    <DialogHeader><DialogTitle>选择病历</DialogTitle></DialogHeader>
    <p>{mode==='select_material'?'选择固定版本。确认后保留在草稿中，不会自动运行或切换会话。':'固定本次就诊的一个版本。病历会话只读取病历；有新版时可另开对话。'}</p>
    {error?<p role="alert">{error}</p>:null}{busy?<p role="status">正在读取…</p>:null}
    {!selected?encounters.map(e=><button type="button" className="block w-full rounded border p-3 text-left" key={e.encounter_id} onClick={()=>setSelected(e)}>
      {patientRecordEncounterLabel(e)}<br/>
      {e.version_count} 个版本 · {e.default_readable_version_id?'可查阅':'处理中'}
    </button>):<><button type="button" className="underline" onClick={()=>setSelected(null)}>返回就诊列表</button>
      {versions.map(v=><div key={v.version_id} className="rounded border p-3">
        <p>第 {v.upload_sequence} 版 · {versionStatusLabel(v)} · {patientRecordUploadTime(v.created_at)} 上传</p>
        <button type="button" className="underline" disabled={busy||v.status!=='active'||mode==='select_material'&&!patientRecordRunReady(v)} onClick={()=>void choose(v)}>{mode==='select_material'?'选择此版':<>固定此版{sessionId?'':'并新建对话'}</>}</button>
      </div>)}</>}
    {!busy&&!selected&&!encounters.length?<p>没有可读取的就诊。</p>:null}
    <button type="button" onClick={onClose}>取消</button>
  </DialogContent></Dialog>;
}

/** Sending a record draft requests recommendations; choosing a skill prepares its materials. */
export function PatientRecordDraftTag({record,onRemove,disabled,skillId}:{record:PendingRecordSelection;onRemove:()=>void;disabled:boolean;skillId?:string}) {
  const router=useRouter();
  const [opening,setOpening]=useState(false);
  const [error,setError]=useState('');
  return <div className="space-y-1 text-xs text-muted-foreground">
    <span className="inline-flex items-center gap-2 rounded-sm border border-faint bg-surface-raised px-2 py-1"><Files className="size-4" />{record.label}
      <button type="button" disabled={disabled||opening} aria-label="移除所选病历" onClick={onRemove}><X className="size-4" /></button>
    </span>
    <div className="flex flex-wrap gap-2">
      <span>发送后会推荐能处理这份病历的技能，也可从“技能”菜单直接选。</span>
      {skillId && <button type="button" disabled={disabled} className="text-primary" onClick={()=>router.push(`/skills/${encodeURIComponent(skillId)}/run?encounter_id=${encodeURIComponent(record.encounterId)}&record_version_id=${encodeURIComponent(record.versionId)}`)}>打开运行页</button>}
      <button type="button" disabled={disabled||opening} className="text-primary" onClick={async()=>{
        setOpening(true);setError('');try{const id=await newPatientRecordChat(record.encounterId,record.versionId);router.push(`/chat/${id}`);}
        catch{setError('无法打开病历问答，请重试');}finally{setOpening(false);}
      }}>打开病历问答</button>
    </div>
    {error && <p role="alert" className="text-danger-fg">{error}</p>}
  </div>;
}
