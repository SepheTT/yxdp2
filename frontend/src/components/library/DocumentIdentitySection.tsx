"use client";
import { localTime } from "@/lib/local-time";

import { DOCUMENT_TYPES, documentTypeLabel } from "@/lib/document-types";

import { useEffect, useRef, useState } from 'react';
import { getDocumentIdentity, mutateDocumentIdentity, mutateDocumentSourceVersion, type SourceVersionMutation, type DocumentIdentityCard, type DocumentIdentityView, type DocumentIdentityMutation } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';

const fields: Array<[string, string]> = [
  ['generic_name','通用名'], ['brand_name','商品名'], ['manufacturer','生产厂家'],
  ['marketing_authorization_holder','上市许可持有人'], ['ingredient_qualifier','盐型 / 成分限定'],
  ['dosage_form','剂型'], ['specifications','规格（逐行）'], ['approval_number','批准文号'], ['revision_date','修订日期'],
];
function accessLabel(scope?: Record<string, string | null>) {
  const tier = scope?.kb_tier || (scope?.visibility_scope === 'system' ? 'system' : scope?.visibility_scope === 'user' ? 'personal' : 'unknown');
  if (tier === 'system') return '系统知识库';
  if (tier === 'department') return `科室知识库（${scope?.department_id || '科室待核实'}）`;
  if (tier === 'personal') return `个人资料（${scope?.owner_user_id || '所有者待核实'}）`;
  return '权限待核实';
}
function productLabel(card: DocumentIdentityCard | null) {
  return fields.filter(([key]) => card?.product[key] && (!Array.isArray(card.product[key]) || (card.product[key] as string[]).length))
    .map(([key,title]) => `${title}：${Array.isArray(card?.product[key]) ? (card!.product[key] as string[]).join('、') : card?.product[key]}`).join('；') || '未填写';
}
const stateLabels: Record<string,string> = { pending: '待核对', needs_review: '待复核', confirmed: '已确认' };
function issueLabel(issue: string) {
  const labels: Record<string,string> = { canonical_source_unavailable:'暂无可用原文解析', label_order_unreliable:'原文顺序不可确认', label_window_discontinuity:'原文片段不连续', projection_evidence_text_missing:'原文片段缺失' };
  const match = /^(missing|ambiguous)_(.+)$/.exec(issue);
  if (match) return `${fields.find(([key]) => key === match[2])?.[1] ?? '字段'}${match[1] === 'missing' ? '缺失' : '有多个候选，需核对'}`;
  return labels[issue] ?? '原文需要进一步核对';
}


export function DocumentIdentitySection({ fileId, isAdmin, onChanged, onPreviewPage }: {
  fileId: string; isAdmin: boolean; onChanged?: () => void; onPreviewPage: (page: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<DocumentIdentityView | null>(null);
  const [edit, setEdit] = useState<DocumentIdentityCard | null>(null);
  const [reason, setReason] = useState('');
  const [uncertainties, setUncertainties] = useState('');
  const [reviewer, setReviewer] = useState<'human'|'claude_delegate'>('human');
  const [hospital, setHospital] = useState('');
  const [targetFile, setTargetFile] = useState('');
  const [targetView, setTargetView] = useState<DocumentIdentityView | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const generation = useRef(0);
  useEffect(() => { generation.current++; setView(null); setEdit(null); setReason(''); setUncertainties(''); setHospital(''); setError(''); setBusy(false); setTargetFile(''); setTargetView(null); }, [fileId]);
  useEffect(() => {
    if (!open) return;
    const token = generation.current;
    let cancelled = false;
    void getDocumentIdentity(fileId).then(v => {
      if (cancelled || token !== generation.current) return;
      setView(v); setEdit(v.draft ?? v.card); setError('');
    }).catch(() => { if (!cancelled && token === generation.current) setError('身份卡加载失败，请关闭后重新打开。'); });
    return () => { cancelled = true; };
  }, [fileId, open]);
  function lines(value: string) { return value.split('\n').map(s => s.trim()).filter(Boolean); }
  function patch() {
    if (!edit || !view?.draft) return undefined;
    const p: Record<string, unknown> = {};
    for (const key of ['proposed_changes','publication_year','publisher','authority_level','applicable_departments','diseases','drugs','product'] as const) {
      if (JSON.stringify(edit[key]) !== JSON.stringify(view.draft[key])) p[key] = edit[key];
    }
    return Object.keys(p).length ? p : undefined;
  }
  async function act(action: DocumentIdentityMutation['action'], enabled = true) {
    if (!view || busy) return;
    const token = generation.current;
    setBusy(true); setError('');
    try {
      const v = await mutateDocumentIdentity(fileId, view.revision, {
        action, operation_id: crypto.randomUUID(), reason,
        patch: action === 'edit' || action === 'precheck' || action === 'confirm' ? patch() : undefined,
        reviewer_kind: reviewer, uncertainties: lines(uncertainties),
        ...(action === 'preference' ? { hospital_id: hospital, preferences_revision: view.preferences.revision, enabled } : {}),
      });
      if (token !== generation.current) return;
      setView(v); setEdit(v.draft ?? v.card); onChanged?.();
    } catch (e) {
      if (token === generation.current) setError(e instanceof Error ? e.message : '保存失败');
    } finally { if (token === generation.current) setBusy(false); }
  }
  async function checkTarget() {
    const token = generation.current;
    setBusy(true); setError(''); setTargetView(null);
    try {
      const target = await getDocumentIdentity(targetFile.trim());
      if (token === generation.current) setTargetView(target);
    } catch (e) { if (token === generation.current) setError(e instanceof Error ? e.message : '旧文档加载失败'); }
    finally { if (token === generation.current) setBusy(false); }
  }
  async function versionAct(action: SourceVersionMutation['action'], enabled = true) {
    if (!view || busy) return;
    const token = generation.current;
    setBusy(true); setError('');
    try {
      const result = await mutateDocumentSourceVersion(fileId, view.revision, {
        action, enabled, operation_id: crypto.randomUUID(), reason,
        ...(action !== 'exclude' && targetView ? { target_file_id: targetFile.trim(), target_revision: targetView.revision } : {}),
      });
      if (token !== generation.current) return;
      setView(result); setEdit(result.draft ?? result.card); setTargetView(null); onChanged?.();
    } catch (e) { if (token === generation.current) setError(e instanceof Error ? e.message : '版本操作失败，请重新核对'); }
    finally { if (token === generation.current) setBusy(false); }
  }
  const sourceChanged = Boolean(edit && view?.source_snapshot && Object.entries(edit.source_snapshot).some(([k,v]) => view.source_snapshot[k] !== v));
  const label = edit?.proposed_changes.doc_type === 'drug_label';
  const setField = <K extends keyof DocumentIdentityCard>(key: K, value: DocumentIdentityCard[K]) => setEdit(e => e ? { ...e, [key]: value } : e);
  return <details className="file-detail-subsection" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer">文档身份 {view ? `· ${stateLabels[view.state] ?? view.state}` : ''}</summary>
    {open && <div className="space-y-3 py-3 text-sm">
      {error && <p role="alert" className="text-red-600">{error}</p>}
      {!view && !error && <p>加载身份卡…</p>}
      {view && <>
        <p data-testid="source-version-status">原文状态：{({current:'当前原文',staged:'待发布新版',superseded:'已替代'} as Record<string,string>)[view.source_version_state] ?? '当前原文'}{view.default_retrieval_excluded ? ' · 默认不检索' : ''}</p>
        {view.replaced_by_doc_id && <p>新版文档编号：{view.replaced_by_doc_id}；历史出处仍指向本原文。{view.replacement_file_id && <a className="underline" href={`/library?file_id=${encodeURIComponent(view.replacement_file_id)}`}>查看新版</a>}</p>}
        {isAdmin && <details><summary>原文版本与重复副本</summary>
          <label className="block">旧文档 / 主副本的文件编号<Input aria-label="替代目标文件编号" value={targetFile} disabled={busy}
            onChange={e => {setTargetFile(e.target.value); setTargetView(null);}}/></label>
          <Button size="sm" variant="outline" disabled={busy || !targetFile.trim()} onClick={() => void checkTarget()}>核对目标身份卡</Button>
          {targetView && <p data-testid="version-target">目标：{targetView.doc_title || targetView.doc_id} · {targetView.source_version_state} · {targetView.formal.doc_type} · 版本 {targetView.formal.version_label || '未填写'} · 发行者 {(targetView.card ?? targetView.draft)?.publisher || '待核对'} · 适用范围 {(targetView.card ?? targetView.draft)?.applicable_departments.join('、') || '未填写'} / {(targetView.card ?? targetView.draft)?.diseases.join('、') || '未填写'} · 权限范围 {accessLabel(targetView.access_scope)} · 产品 {productLabel(targetView.card ?? targetView.draft)}</p>}
          {targetView && view.source_version_state === 'staged' && targetView.doc_id === view.replacement_target_doc_id && <p data-testid="version-impact">发布替代的范围预览：旧文档 {targetView.source_version_state === 'current' && !targetView.default_retrieval_excluded ? 1 : 0} 篇退出默认版次范围，新文档 {view.default_retrieval_excluded ? 0 : 1} 篇进入。实际检索仍按使用者权限、知识库绑定及索引状态确定。</p>}
          <p>先核对双方发行者、系列、产品限定、适用范围和版次。声明后新版暂停默认检索，旧版仍可用；发布会再次校验。</p>
          <Button size="sm" disabled={busy || !reason.trim() || !targetView || view.source_version_state !== 'current'} onClick={() => void versionAct('stage')}>作为新版替代…</Button>
          <Button size="sm" disabled={busy || !reason.trim() || !targetView || view.source_version_state !== 'staged' || view.state !== 'confirmed' || sourceChanged} onClick={() => void versionAct('publish')}>发布新版并替代旧版</Button>
          <Button size="sm" variant="outline" disabled={busy || !reason.trim() || !targetView || !view.replacement_target_doc_id || view.source_version_state !== 'current'} onClick={() => void versionAct('undo')}>撤销替代</Button>
          <Button size="sm" variant="outline" disabled={busy || !reason.trim() || !targetView || view.source_version_state !== 'current'} onClick={() => void versionAct('family')}>声明同一 family，作为重复副本</Button>
          <Button size="sm" variant="outline" disabled={busy || !reason.trim() || view.source_version_state !== 'current'} onClick={() => void versionAct('exclude', !view.default_retrieval_excluded)}>{view.default_retrieval_excluded ? '恢复默认检索' : '重复副本 / 内部资料，默认不检索'}</Button>
          <p>原文保留；同一 family 的副本默认不检索。每项操作均记录理由，可在核对记录查看。</p>
        </details>}
        <p>文档系列：{view.document_family_key} · 权限范围 {accessLabel(view.access_scope)}</p>
        <p>最终确认：{view.confirmed_by ? `${view.confirmed_by} · ${view.confirmed_at}` : '尚未确认'}</p>
        {view.card && view.draft && <p>当前显示待核对草稿，已确认身份仍保留在确认记录中。</p>}
        {edit?.precheck && <div data-testid="identity-precheck"><strong>{edit.precheck.label}</strong> · {edit.precheck.actor} · {edit.precheck.at}
          <p>存疑项：{edit.precheck.uncertainties.join('；') || '无标注'}</p></div>}
        {sourceChanged && <p role="status">原文解析快照已改变，现有位置已失效；请生成候选并重新核对。</p>}
        {edit && <>
          <label className="block">类别<select aria-label="身份类别" disabled={!isAdmin || !view.draft || busy} value={edit.proposed_changes.doc_type}
            onChange={e => setField('proposed_changes', { ...edit.proposed_changes, doc_type: e.target.value })}>
            {DOCUMENT_TYPES.map(t => <option key={t.value} value={t.value}>{t.label}</option>)}
          </select></label>
          {(['version_label','effective_date'] as const).map((k,i) => <label key={k} className="block">{['版本标签','生效日期'][i]}<Input aria-label={['版本标签','生效日期'][i]} type={k === 'effective_date' ? 'date' : 'text'} disabled={!isAdmin || !view.draft || busy} value={edit.proposed_changes[k] ?? ''}
            onChange={e => setField('proposed_changes', { ...edit.proposed_changes, [k]: e.target.value || null })}/></label>)}
          <label className="block">出版年份<Input aria-label="出版年份" type="number" disabled={!isAdmin || !view.draft || busy} value={edit.publication_year ?? ''} onChange={e => setField('publication_year', e.target.value ? Number(e.target.value) : null)}/></label>
          {(['publisher','authority_level'] as const).map((k,i) => <label className="block" key={k}>{['发行者','权威类别（来源治理）'][i]}<Input aria-label={['发行者','权威类别'][i]} disabled={!isAdmin || !view.draft || busy} value={edit[k] ?? ''} onChange={e => setField(k, e.target.value || (k === 'authority_level' ? 'unknown' : null))}/></label>)}
          {(['applicable_departments','diseases','drugs'] as const).map((k,i) => <label className="block" key={k}>{['适用科室','疾病标签','药物标签'][i]}<textarea aria-label={['适用科室','疾病标签','药物标签'][i]} className="w-full border rounded p-2" disabled={!isAdmin || !view.draft || busy} value={edit[k].join('\n')} onChange={e => setField(k, lines(e.target.value))}/></label>)}
          {label && fields.map(([key,title]) => <label className="block" key={key}>{title}<textarea aria-label={title} className="w-full border rounded p-2" disabled={!isAdmin || !view.draft || busy}
            value={Array.isArray(edit.product[key]) ? (edit.product[key] as string[]).join('\n') : edit.product[key] ?? ''}
            onChange={e => setField('product', { ...edit.product, [key]: key === 'specifications' ? lines(e.target.value) : e.target.value || null })}/></label>)}
          <details><summary>字段核对依据</summary>{Object.entries(edit.provenance ?? {}).map(([key,value]) => <div key={key}>{([...fields,['publisher','发行者'],['publication_year','出版年份'],['dosage_form','剂型']] as Array<[string,string]>).find(([k]) => key === k || key === 'product.'+k)?.[1] ?? (key.startsWith('drugs.') ? '药物标签 '+key.slice(6) : key.startsWith('diseases.') ? '疾病标签 '+key.slice(9) : '人工核对字段')}
            {Array.isArray(value) ? value.map((a,i) => a.page_no ? <button key={i} className="underline ml-2" disabled={sourceChanged} onClick={() => onPreviewPage(a.page_no!)}>第 {a.page_no} 页</button> : null) : <span> · {value.source ? `标题 / 文件名：${value.value}` : `${value.actor} · ${value.manual_basis}`}</span>}</div>)}</details>
          {edit.issues.length > 0 && <p>抽取提示（请逐项核对）：{edit.issues.map(issueLabel).join('；')}</p>}
          {label && <ul aria-label="说明书章节">{edit.sections.map((s,i) => <li key={i}>{s.section_name} · {sourceChanged ? '位置已失效' : ({ready:'可定位',missing:'缺章',unlocatable:'不可定位'} as Record<string,string>)[s.state] ?? s.state}
            {s.fragments.map((f,j) => f.page_no ? <button key={j} type="button" className="underline ml-2" disabled={sourceChanged} onClick={() => onPreviewPage(f.page_no!)}>第 {f.page_no} 页</button> : null)}</li>)}</ul>}
        </>}
        {isAdmin && <>
          <Button disabled={busy} size="sm" variant="outline" onClick={() => void act('extract')}>生成 / 重试候选</Button>
          <label className="block">核对依据<textarea aria-label="核对依据" className="w-full border rounded p-2" value={reason} onChange={e => setReason(e.target.value)} /></label>
          {view.card && !view.draft && <Button size="sm" variant="outline" disabled={busy || sourceChanged || !reason.trim()} onClick={() => void act('edit')}>修订身份草稿</Button>}
          {view.draft && <>
            <label className="block">预核对类型<select aria-label="预核对类型" value={reviewer} onChange={e => setReviewer(e.target.value as typeof reviewer)}><option value="human">人工预核对</option><option value="claude_delegate">Claude 代核</option></select></label>
            <label className="block">存疑项（逐行）<textarea aria-label="存疑项" className="w-full border rounded p-2" value={uncertainties} onChange={e => setUncertainties(e.target.value)}/></label>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" disabled={busy || sourceChanged || !reason.trim()} onClick={() => void act('edit')}>保存草稿</Button>
              <Button size="sm" disabled={busy || sourceChanged || !reason.trim()} onClick={() => void act('precheck')}>预核对</Button>
              <Button size="sm" disabled={busy || sourceChanged || !reason.trim()} onClick={() => void act('confirm')}>最终确认</Button>
            </div>
          </>}
          {view.card?.proposed_changes.doc_type === 'drug_label' && view.state === 'confirmed' && <>
            <label className="block">本院标识<Input aria-label="本院标识" value={hospital} onChange={e => setHospital(e.target.value)}/></label>
            <p>本院在用：{Object.values(view.preferences.products).filter(p => p.doc_id === view.doc_id).map(p => p.hospital_id).join('、') || '未设置'}</p>
            <Button size="sm" disabled={busy || !hospital.trim() || !reason.trim()} onClick={() => void act('preference')}>设为本院在用厂家</Button>
            <Button size="sm" variant="outline" disabled={busy || !hospital.trim() || !reason.trim()} onClick={() => void act('preference', false)}>取消本院在用</Button>
          </>}
        </>}
        <details><summary>核对记录</summary><ul>{view.events.map((e,i) => <li key={i}>{({extract:'系统候选',extract_reuse:'复用源快照候选',edit:'编辑草稿',precheck:'预核对',confirm:'最终确认',preference:'本院在用设置',batch_doc_type:'批量修改资料类型'} as Record<string,string>)[e.action] ?? e.action} · {e.actor} · {localTime(e.created_at)} · {e.reason}{e.action === 'batch_doc_type' && e.payload_json?.change ? ` · ${documentTypeLabel(e.payload_json.change.old_doc_type)} → ${documentTypeLabel(e.payload_json.change.new_doc_type)}` : ''}{e.action === 'precheck' && e.payload_json?.metadata?.precheck ? ` · ${e.payload_json.metadata.precheck.label} · 存疑：${e.payload_json.metadata.precheck.uncertainties.join('；') || '无标注'}` : ''}</li>)}</ul></details>
      </>}
    </div>}
  </details>;
}
