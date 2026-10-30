"use client";

import {useRef, useState} from 'react';
import {Button} from '@/components/ui/button';
import {Card, CardContent, CardHeader, CardTitle} from '@/components/ui/card';
import {previewRuleRequest, downloadRuleRequest, getAuthoringForm, type RequestPackagePreview, importDecisionPackage, waitForDecisionPackage, type AuthoringFormDraft, type AbilityAuthoringFormInput} from '@/lib/api';
import {formError} from './use-authoring-form';

export function DecisionSource({draft, dirty, disabled, onSaved, onNext}: {
  draft: AuthoringFormDraft | null; dirty: boolean; disabled: boolean;
  onSaved: (draft: AuthoringFormDraft) => Promise<void>; onNext: () => void;
}) {
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [preview,setPreview]=useState<RequestPackagePreview|null>(null);
  const [selected,setSelected]=useState<Record<string,boolean>>({});
  const [sources,setSources]=useState<Record<string,string>>({});
  const [confirmed,setConfirmed]=useState(false);
  const requestBusy=useRef(false);
  const input = useRef<HTMLInputElement>(null);
  const identity = `${draft?.form_draft_id}:${draft?.revision}`;
  const live = useRef(identity); live.current = identity;
  const locked = disabled || dirty || busy || !draft;
  const waiting = draft?.assist?.decision_package_wait;
  // 大多数技能用不到规则包：默认只占一行，等待中或出错时展开。
  const [opened, setOpened] = useState(false);
  const open = opened || !!waiting || !!error;
  const expired=!!preview && preview.revision!==draft?.revision;
  async function upload(file: File) {
    if (locked || !draft) return;
    const at = identity;
    const replacing = !!(draft.form as AbilityAuthoringFormInput).decision;
    if (replacing && !window.confirm('上传后会替换已有评分规则，需要重新核对和试跑。确定替换？')) return;
    setBusy(true); setError('');
    try {
      let rulePackage: Record<string, unknown>;
      try {
        rulePackage = JSON.parse((await file.text()).replace(/^\uFEFF/, ''));
        if (!rulePackage || typeof rulePackage !== 'object' || Array.isArray(rulePackage)) throw new Error();
      } catch { if (live.current === at) setError('文件不是有效的规则包 JSON，请开发人员检查后重新上传。'); return; }
      if (live.current !== at) return;
      const value = await importDecisionPackage(draft.form_draft_id, draft.revision, rulePackage, replacing);
      if (live.current !== at) return;
      await onSaved(value); onNext();
    } catch (reason) { if (live.current === at) setError(formError(reason)); }
    finally { setBusy(false); }
  }
  const fileInput = <input ref={input} aria-label="上传规则包文件" type="file" accept=".json,application/json" hidden disabled={locked}
    onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; if (file) void upload(file); }}/>;
  if (!open) return <div id="authoring-rule-package" tabIndex={-1} className="scroll-mt-20 text-sm">
    <Button variant="link" className="h-auto p-0" onClick={() => setOpened(true)}>需要按固定评分标准打分？上传开发人员整理的规则包</Button>{fileInput}
  </div>;
  return <Card id="authoring-rule-package" tabIndex={-1} className="scroll-mt-20">
    <CardHeader><CardTitle className="text-base">上传规则包（由开发人员整理）</CardTitle></CardHeader>
    <CardContent className="space-y-3">
      <p className="text-sm">需要按固定标准评分或判断时，可请开发人员整理规则包，再把 JSON 文件上传到这里。上传后逐章核对评分规则，并用实际材料试跑。</p>
      {waiting && <p role="status" className="text-sm">等待规则包{waiting.stale ? '：需求已有修改，之前请人整理的规则包可能过期，请与开发人员核对。' : '，拿到后在这里上传。'}</p>}
      {(!draft || dirty) && <p className="text-sm">请先等待草稿保存完成，再上传或记录等待状态。</p>}
      <Button variant="outline" disabled={locked} onClick={async()=>{
        if(!draft || requestBusy.current)return;requestBusy.current=true;setBusy(true);setError('');const at=identity;
        try{const result=await previewRuleRequest(draft.form_draft_id,draft.revision);if(live.current===at){setPreview(result);setSelected({});setSources({});setConfirmed(false);}}
        catch(reason){if(live.current===at)setError(formError(reason));}finally{setBusy(false);requestBusy.current=false;}
      }}>申请整理规则</Button>
      {preview && <section aria-label="申请文件逐文件预览" className="space-y-3 rounded border p-3">
        <p>只下载到本机。请逐文件检查并删去患者原文、运行输入、逐项判断、分数、结果和私密样例；不需要的文件不要勾选。</p>
        <p>request.json · 草稿修订 {preview.revision}</p><pre aria-label="预览 request.json">{JSON.stringify({schema_version:"rule_request/v1",draft_revision:preview.revision},null,2)}</pre>
        {expired && <p role="alert">草稿已修订，申请文件已过期，请重新预览。</p>}
        {preview.files.map((f,i)=><div key={f.name} className="space-y-2"><label><input type="checkbox" checked={!!selected[f.name]} disabled={locked || expired} onChange={e=>{setSelected(v=>({...v,[f.name]:e.target.checked}));setConfirmed(false);}}/> 包含 {f.name}</label>
          <textarea aria-label={`预览 ${f.name}`} className="block w-full rounded border p-2" rows={5} value={f.content} disabled={locked || expired} onChange={e=>{setPreview(v=>v && ({...v,files:v.files.map((item,n)=>n===i?{...item,content:e.target.value}:item)}));setConfirmed(false);}}/></div>)}
        <p>附件无法自动确认为公开标准，不附原文件。确认公开来源和授权后，只加入标题、原文哈希及来源清单。</p>
        {preview.standards.map(s=><div key={s.file_id}><label><input type="checkbox" checked={!!selected[s.file_id]} disabled={locked || expired} onChange={e=>{setSelected(v=>({...v,[s.file_id]:e.target.checked}));setConfirmed(false);}}/> 已核对公开来源和授权：{s.title}</label>
          <p className="break-all text-xs">原文 SHA256：{s.sha256}</p><input aria-label={`${s.title}的公开来源`} placeholder="https://公开原文地址" value={sources[s.file_id] || ''} disabled={locked || expired} onChange={e=>{setSources(v=>({...v,[s.file_id]:e.target.value}));setConfirmed(false);}}/></div>)}
        {preview.standards.some(s=>selected[s.file_id]) && <><p>authorized-standards.json · 所选资料清单预览</p><pre className="whitespace-pre-wrap break-all" aria-label="预览 authorized-standards.json">{JSON.stringify(preview.standards.filter(s=>selected[s.file_id]).map(s=>({title:s.title,sha256:s.sha256,public_source:sources[s.file_id] || ''})),null,2)}</pre></>}
        <label className="block"><input type="checkbox" checked={confirmed} disabled={locked || expired} onChange={e=>setConfirmed(e.target.checked)}/> 我已逐文件预览，确认所选内容无患者或机构私密信息，资料来源合法且有权提供</label>
        <Button variant="ghost" disabled={busy} onClick={()=>setPreview(null)}>取消预览</Button>
        <Button disabled={locked || expired || !confirmed || !Object.values(selected).some(Boolean) || preview.standards.some(s=>selected[s.file_id] && !/^https?:\/\/\S+$/.test(sources[s.file_id] || ''))} onClick={async()=>{
          if(!draft || requestBusy.current)return;const at=identity;requestBusy.current=true;setBusy(true);setError('');
          try{await downloadRuleRequest(draft.form_draft_id,{expected_revision:preview.revision,files:preview.files.filter(f=>selected[f.name]),standards:preview.standards.filter(s=>selected[s.file_id]).map(s=>({file_id:s.file_id,sha256:s.sha256,public_source:sources[s.file_id]})),privacy_confirmed:true});
            if(live.current===at){setPreview(null);await onSaved(await getAuthoringForm(draft.form_draft_id));}}
          catch(reason){if(live.current===at)setError(formError(reason));}finally{setBusy(false);requestBusy.current=false;}
        }}>确认并下载申请文件</Button>
      </section>}
      <div className="flex flex-wrap gap-2"><Button variant="outline" disabled={locked} onClick={() => input.current?.click()}>{busy ? '正在保存…' : '选择规则包文件'}</Button>
        {(!waiting || waiting.stale) && <Button variant="ghost" disabled={locked} onClick={async () => {
          if (locked || !draft) return;
          const at = identity; setBusy(true); setError('');
          try { const value = await waitForDecisionPackage(draft.form_draft_id, draft.revision); if (live.current === at) await onSaved(value); }
          catch (reason) { if (live.current === at) setError(formError(reason)); }
          finally { setBusy(false); }
        }}>我已找开发人员整理，稍后上传</Button>}</div>
      <p className="text-xs text-muted-foreground">等待期间仍可继续按描述创建和试跑。</p>
      {fileInput}
      {error && <p role="alert" className="text-sm">{error}</p>}
    </CardContent>
  </Card>;
}
