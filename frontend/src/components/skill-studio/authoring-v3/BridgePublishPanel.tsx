"use client";
import {useEffect,useRef,useState} from 'react';
import {AuthoringProgressStatus} from './AuthoringProgressStatus';
import {Check} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {Textarea} from '@/components/ui/textarea';
import {Dialog,DialogContent,DialogDescription,DialogFooter,DialogHeader,DialogTitle} from '@/components/ui/dialog';
import {getDecisionPublishGate,getSavedVersionPreview,getSkillDetail,listSkillVersions,publishSkillVersion,type AuthoringFormApplyResult,type DecisionPublishGate,type SavedVersionPreviewDetail} from '@/lib/api';
import {previewCanPublish} from './PublishControls';
import {bridgeError} from './bridge-model';

export function BridgePublishPanel({version,versionNumber,name,detail,stale,disabled,onBusyChange,onResult,onTrial,onReloadTrial,onPublished,published=false}:{
  version:AuthoringFormApplyResult;versionNumber:number;name:string;detail:SavedVersionPreviewDetail<unknown>|null;stale:boolean;disabled:boolean;
  onBusyChange:(busy:boolean)=>void;onResult:()=>void;onTrial:()=>void;onPublished:()=>void;published?:boolean;
  onReloadTrial?:()=>Promise<unknown>;
}) {
  const [gate,setGate]=useState<DecisionPublishGate|null>(null),[checking,setChecking]=useState(true),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [confirm,setConfirm]=useState(false),[checked,setChecked]=useState(false),[note,setNote]=useState(''),[admin,setAdmin]=useState(false),[scope,setScope]=useState('正在读取使用范围…');
  const [alreadyPublished,setAlreadyPublished]=useState(published);const lock=useRef(false),alive=useRef(true);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  async function refresh() {
    if(lock.current)return;lock.current=true;setChecking(true);setError('');
    try{const value=await getDecisionPublishGate(version.skill_id,version.version_id);if(alive.current)setGate(value);}
    catch(reason){if(alive.current){setGate(null);setError('暂时无法读取发布前核对，请重试。');}}
    finally{lock.current=false;if(alive.current)setChecking(false);}
  }
  useEffect(()=>{void refresh();let live=true;
    void getSkillDetail(version.skill_id).then(s=>{if(live){const label=({user:'仅本人',shared:'共享',system:'系统'} as Record<string,string>)[s.visibility_scope||''];setScope(label||'沿用现有范围');}}).catch(()=>{if(live)setScope('暂时无法读取使用范围，请刷新核对状态。');});
    void listSkillVersions(version.skill_id).then(versions=>{if(live)setAlreadyPublished(versions.some(v=>v.skill_version_id===version.version_id&&v.is_published));}).catch(()=>{});
    return()=>{live=false;};
  },[version.skill_id,version.version_id]);
  useEffect(()=>{setChecked(false);setConfirm(false);},[detail?.run_id,stale]);
  const outstanding=gate?.items.filter(i=>!i.passed&&i.blocking!==false)||[],waiting=outstanding.length>0&&outstanding.every(i=>i.code==='record_admin_review');
  const ready=!!gate?.ready&&!outstanding.length;
  const validPreview=previewCanPublish(detail,version);
  const canPublish=ready&&!disabled&&!stale&&validPreview;
  async function publish() {
    if(lock.current||!canPublish||!checked)return;lock.current=true;setBusy(true);onBusyChange(true);setError('');
    try{
      const latest=await getDecisionPublishGate(version.skill_id,version.version_id);if(!alive.current)return;setGate(latest);
      if(!latest.ready||latest.items.some(i=>!i.passed&&i.blocking!==false)){setChecked(false);setConfirm(false);return;}
      const run=detail?await getSavedVersionPreview(detail.run_id):null;
      if(!alive.current)return;
      if(!previewCanPublish(run,version)){setChecked(false);setError('试跑结果已失效，请重新试跑并核对。');return;}
      await publishSkillVersion(version.skill_id,version.version_id,note);
      if(alive.current){setAlreadyPublished(true);setConfirm(false);onPublished();}
    }catch(reason){if(alive.current)setError('这次未能发布，当前版本和试跑结果已保留。请重新核对后再试。'+bridgeError(reason));}
    finally{lock.current=false;if(alive.current){setBusy(false);onBusyChange(false);}}
  }
  const progress=<AuthoringProgressStatus saved trial={stale?undefined:detail?['running','queued'].includes(detail.status)?'running':validPreview?'done':'failed':undefined}
    reviewed={gate?.items.find(item=>item.code==='record_admin_review')?.passed} published={alreadyPublished} scope={scope}/>;
  if(alreadyPublished)return <section className="bl-card bl-success">{progress}<div className="bl-success-icon"><Check size={28}/></div><h2>第 {versionNumber} 版已发布。</h2><p className="bl-muted">这一版已可在当前使用范围内使用。</p><dl><dt>发布内容</dt><dd>已经确认、试跑并核对的这一版</dd><dt>使用范围</dt><dd>{scope}</dd><dt>发布状态</dt><dd>已发布</dd></dl><Button asChild><a href={`/skills/${encodeURIComponent(version.skill_id)}?version_id=${encodeURIComponent(version.version_id)}`}>查看技能</a></Button></section>;
  return <>{progress}<div className="b2-generate-grid"><section className="bl-card"><div className="bl-card-head"><h2>发布前核对</h2><p>核对这一版的试跑、材料与出处，再发布给当前使用范围内的人。</p></div><div className="bl-card-body">
    {checking&&<p role="status">正在检查发布条件…</p>}{error&&<p role="alert" className="bl-callout bl-error">{error}</p>}
    <div className="b2-gate-list"><div className="b2-gate-item"><h3>完整草稿与本版内容</h3><p>主要要求和生成选择已保存到第 {versionNumber} 版。</p></div>
      <div className="b2-gate-item"><div className="bl-between"><h3>试跑记录</h3><Button variant="outline" disabled={!detail||busy} onClick={onResult}>查看本次结果</Button></div><p>{detail?'试跑结果需人工复核。':'需先有符合发布要求的试跑记录，再由管理员核对。'}</p></div>
      <div className="b2-gate-item"><div className="bl-between"><h3>材料与出处核对</h3><span className={`bl-status ${ready?'confirmed':waiting?'stale':''}`}>{ready?'已通过':waiting&&validPreview?'等待管理员核对':'尚未通过'}</span></div>
        {gate?.items.map(item=><p key={item.code}>{item.passed?'已核对：':''}{/[a-z][a-z0-9]+_[a-z0-9_]+/i.test(item.message)?'请核对这一版的材料和试跑结果。':item.message}</p>)}
        <Button variant="ghost" disabled={busy} onClick={()=>setAdmin(true)}>查看管理员核对说明</Button>
      </div><div className="b2-gate-item"><h3>使用范围</h3><p>{scope}</p><p>发布不会自动改变共享范围。</p></div></div>
    {!checking&&gate&&<div className={`bl-callout ${canPublish?'':'bl-warning'}`}><h3>{canPublish?'发布前核对已通过，可以发布这一版。':ready?'请重新读取这一版的试跑结果，再发布。':waiting?'还差材料与出处核对，暂时不能发布。':'本次试跑尚未通过发布前核对。'}</h3><p>{canPublish?'发布的是当前已经保存并核对的版本。':ready?'当前版本和已有结果仍保留。':waiting?'管理员核对后，可刷新这里的状态。':'请查看未完成原因或更换病历再次试跑。已有结果可以继续查看。'}</p></div>}
    {stale&&<p className="bl-callout bl-warning">检查要求或选择已修改，请重新生成这一版后再试跑。旧版本和结果保持原样。</p>}
    <div className="bl-row mt-6">{ready?<Button disabled={!canPublish||busy} onClick={()=>{setChecked(false);setConfirm(true);}}>发布第 {versionNumber} 版</Button>:waiting||!gate?<Button disabled={checking||busy} onClick={()=>void refresh()}>刷新核对状态</Button>:<Button disabled={disabled||busy} onClick={onTrial}>再次试跑</Button>}
      {ready&&!validPreview&&onReloadTrial&&<Button variant="outline" disabled={busy||disabled} onClick={()=>void onReloadTrial()}>重新查看试跑状态</Button>}
      {gate&&!waiting&&<Button variant="outline" disabled={checking||busy} onClick={()=>void refresh()}>刷新核对状态</Button>}</div>
  </div></section><aside className="b2-summary bl-card"><div className="bl-card-body"><h3>发布的是这一版</h3><p>第 {versionNumber} 版 · {name}</p><p className="bl-muted">发布后，将使用这一版已经确认并试跑的内容。</p><p className="bl-help-text">当前草稿后续的修改，需要另生成、试跑和核对新版本。</p></div></aside></div>
    <Dialog open={admin} onOpenChange={setAdmin}><DialogContent className="b1-light b2-dialog"><DialogHeader><DialogTitle>材料与出处由管理员核对</DialogTitle><DialogDescription>普通作者可以独立完成生成、试跑和查看结果。</DialogDescription></DialogHeader><p>请将这项能力的链接与当前版本交给管理员，在能力详情核对病历内容和原文。</p><a className="text-primary underline" href={`/skills/${encodeURIComponent(version.skill_id)}?version_id=${encodeURIComponent(version.version_id)}`}>查看已保存版本</a><DialogFooter><Button onClick={()=>setAdmin(false)}>知道了</Button></DialogFooter></DialogContent></Dialog>
    <Dialog open={confirm} onOpenChange={open=>{if(!busy)setConfirm(open);}}><DialogContent className="b1-light b2-dialog"><DialogHeader><DialogTitle>发布第 {versionNumber} 版</DialogTitle><DialogDescription>发布的是当前已保存版本。平台仍会检查发布条件。</DialogDescription></DialogHeader><p>{name} · 使用范围：{scope}</p><label>版本说明（选填）<Textarea placeholder="写一句这版的用途或变化" value={note} disabled={busy} onChange={e=>setNote(e.target.value)}/></label><label className="bl-check"><input type="checkbox" checked={checked} disabled={busy} onChange={e=>setChecked(e.target.checked)}/>我已看过检查项和试跑结果</label>{error&&<p role="alert" className="bl-callout bl-error">{error}</p>}<DialogFooter><Button variant="outline" disabled={busy} onClick={()=>setConfirm(false)}>取消</Button><Button disabled={!checked||!canPublish||busy} onClick={()=>void publish()}>{busy?'正在发布…':'确认发布'}</Button></DialogFooter></DialogContent></Dialog>
  </>;
}
