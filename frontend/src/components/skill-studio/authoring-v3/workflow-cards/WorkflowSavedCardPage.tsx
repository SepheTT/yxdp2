"use client";
import { useCallback, useEffect, useRef, useState } from 'react';
import { Header } from '@/components/layout/header';
import { Main } from '@/components/layout/main';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { ApiRequestError, getWorkflowVersionCards, getWorkflowV2Draft, getSkillDetail, getSavedVersionPreview, listWorkflowV2TestRuns, listSkillVersions, saveWorkflowVersionCards, type WorkflowCardsProjection } from '@/lib/api';
import { WorkflowCardDetail } from '../../authoring/workflow-cards/WorkflowCardDetail';
import { workflowCardEditingHref, workflowSavedVersionHref, withStudioReturnTo, normalizeStudioReturnHref } from '@/lib/skill-studio-navigation';
import type { WorkflowCards } from '../../authoring/workflow-cards/workflow-card-types';
import { formError, useAuthoringLeaveGuard } from '../use-authoring-form';
import { WorkflowCardForm } from './WorkflowCardForm';
import { WorkflowCardDraftPreview } from './WorkflowCardDraftPreview';
import { emptyWorkflowForm } from './workflow-form-model';
import { BatchFlowTrialPanel } from '../BatchFlowTrialPanel';
import {StepNav,type AbilityStep} from '../AbilitySteps';
import {AuthoringResultPreview} from '../AuthoringResultPreview';
import {AuthoringProgressStatus} from '../AuthoringProgressStatus';
import type { WorkflowV2DraftRead } from '@/lib/api';

/** After Apply, the exact saved graph owns editing; never write the historical PG form. */
export function WorkflowSavedCardPage({ skillId, versionId }: { skillId: string; versionId: string }) {
  const [step,setStep]=useState<AbilityStep>(4);
  const nav=<StepNav step={step} states={{1:'done',2:'done',3:'done',4:'todo'}} notes={{}} onOpen={setStep}/>;
  const [returnTo, setReturnTo] = useState('/my-skills');
  useEffect(() => {
    const params = new URL(window.location.href).searchParams;
    setReturnTo(normalizeStudioReturnHref(params.get('return_to') || params.get('returnTo') || '/my-skills'));
  }, []);
  const [projection, setProjection] = useState<WorkflowCardsProjection | null>(null);
  const [cards, setCards] = useState<WorkflowCards | null>(null);
  const [batch, setBatch] = useState<WorkflowV2DraftRead | null>(null);
  const [published, setPublished] = useState(true);
  const [readonlyVersion, setReadonlyVersion] = useState<{ snapshot?: unknown; definition?: Record<string, unknown> } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [trial, setTrial] = useState<'done'|'running'|'failed'|'unknown'|undefined>('unknown');
  const [scope, setScope] = useState('正在读取使用范围…');
  useEffect(() => { let live = true;
    void getSkillDetail(skillId).then(value => {if(live)setScope(({user:'仅本人',shared:'共享',system:'系统'} as Record<string,string>)[value.visibility_scope || ''] || '暂未读到使用范围');})
      .catch(() => {if(live)setScope('暂时无法读取使用范围');});
    void listWorkflowV2TestRuns(skillId,versionId).then(async value => {
      const detail=value.items[0] ? await getSavedVersionPreview(value.items[0].run_id) : null;
      if(live)setTrial(!detail?undefined:['running','queued'].includes(detail.status)?'running':detail.status==='success'?'done':'failed');
    }).catch(() => {if(live)setTrial('unknown');});
    return () => {live=false;};
  },[skillId,versionId]);
  const [conflict, setConflict] = useState(false);
  const lock = useRef(false);
  const dirty = !!cards && !!projection?.reversible && JSON.stringify(cards) !== JSON.stringify(projection.cards);
  useAuthoringLeaveGuard(dirty);
  const load = useCallback(async () => {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError(null);
    try {
      const draft = await getWorkflowV2Draft(skillId, versionId);
      if (draft.batch_plan) { setBatch(draft); return; }
      if (draft.is_published) {
        const version = (await listSkillVersions(skillId)).find(v => v.skill_version_id === versionId);
        if (!version) throw new Error('找不到所选精确版本');
        setReadonlyVersion({ snapshot: version.workflow_cards_display_snapshot, definition: draft.workflow_definition });
        setProjection(null); setCards(null); setPublished(true); setConflict(false); return;
      }
      const next = await getWorkflowVersionCards(skillId, versionId);
      setReadonlyVersion(null);
      setProjection(next); setCards(next.reversible ? next.cards : null); setPublished(draft.is_published); setConflict(false);
    } catch (err) { setError(formError(err)); }
    finally { lock.current = false; setBusy(false); }
  }, [skillId, versionId]);
  useEffect(() => { void load(); }, [load]);
  async function save() {
    if (lock.current || !projection?.reversible || !cards || published || conflict) return;
    lock.current = true; setBusy(true); setError(null);
    try {
      const next = await saveWorkflowVersionCards(skillId, versionId, { expected_draft_etag_hash: projection.draft_etag_hash, expected_cards_hash: projection.cards_hash, cards });
      setProjection({ ...projection, ...next }); setCards(next.cards); setTrial(undefined);
    } catch (err) {
      if (err instanceof ApiRequestError && err.status === 409) { setConflict(true); setError('已保存版本被修改或当前不能用卡片编辑。原图仍保留，请复制本页需要保留的原文后重新读取。'); }
      else setError(formError(err));
    } finally { lock.current = false; setBusy(false); }
  }
  const editorHref = withStudioReturnTo(workflowSavedVersionHref(skillId, versionId), workflowCardEditingHref(skillId, versionId));
  const testHref = withStudioReturnTo(`/skill-studio/flow/${encodeURIComponent(skillId)}?${new URLSearchParams({ version_id: versionId, screen: 'test' })}`, workflowCardEditingHref(skillId, versionId));
  if (batch?.batch_plan) return <><Header breadcrumbs={[{label:'能力',href:returnTo},{label:'逐项检查再汇总'}]} /><Main className="space-y-4"><h1 className="text-xl font-semibold">逐项检查，再汇总</h1>{nav}{step===3&&<AuthoringResultPreview batch/>}<p>每份使用已确认的单份技能版本；检查结束后生成汇总。</p><p className="whitespace-pre-wrap">{batch.batch_plan.summary_requirement}</p><div hidden={step!==4}><BatchFlowTrialPanel skillId={skillId} versionId={versionId} plan={batch.batch_plan} /></div>{batch.batch_form_draft_id && <a className="text-sm underline" href={`/skill-studio/create?draft_id=${encodeURIComponent(batch.batch_form_draft_id)}`}>回到原创建任务，修改要求并生成新版本</a>}</Main></>;
  return <><Header breadcrumbs={[{ label: '能力', href: returnTo }, { label: '流程步骤' }]} /><Main className="min-w-0 space-y-4">{nav}
    <div className="flex flex-wrap items-start justify-between gap-3"><div><h1 className="text-xl font-semibold">已保存流程 · 步骤填写</h1><p className="mt-1 text-sm text-muted-foreground">{projection && !published ? '草稿已保存。下一步：分步试跑与发布，核对每步结果后再确认发布。' : '读取当前精确版本；原填写稿保留为历史，不会覆盖画布中的修改。'}</p></div>
      {step===4 && projection && !published && !dirty && !busy && !conflict && <Button asChild><a href={testHref}>分步试跑与发布</a></Button>}
    </div>
    {busy && <p role="status">正在读取或保存流程步骤…</p>}
    {error && <div role="alert" className="space-y-3 rounded-md border p-4 text-sm"><p>{error}</p><Button variant="outline" disabled={busy} onClick={() => {
      if (!dirty || window.confirm('重新读取将替换本页未保存修改，请先复制需要保留的原文。继续？')) void load();
    }}>重新读取已保存流程</Button></div>}
    {step===1&&<p>这里保留这一版的已保存内容。原话与创建要求请从原创建草稿查看。</p>}
    {step===3&&cards&&<WorkflowCardDraftPreview form={{...emptyWorkflowForm(),cards}} prepared={null} onFocus={()=>setStep(2)}/>}
    {step===4&&(projection||readonlyVersion)&&<AuthoringProgressStatus saved={!dirty} trial={dirty?undefined:trial} reviewed="not_required" published={published} scope={scope}/>}
    {readonlyVersion && <><p role="status">这个版本已发布，只读查看；修改请在专业编辑中创建新版本。</p><WorkflowCardDetail {...readonlyVersion} /></>}
    {projection?.reversible && cards ? <>
      {published && <p role="status" className="text-sm">这个版本已发布，只读查看；修改请在专业编辑中创建新版本。</p>}
      <div style={step!==2?{display:'none'}:undefined}><WorkflowCardForm cards={cards} disabled={busy || published || conflict} onChange={setCards} /></div>
    </> : step===2 && projection && !projection.reversible && <Card><CardHeader><CardTitle className="text-base">当前流程需要专业编辑</CardTitle><p className="text-sm">当前结构不能完整还原为步骤卡片，以下保留所有步骤；请在专业编辑中继续。</p></CardHeader><CardContent>
      <ol aria-label="当前流程全部步骤" className="space-y-3">{projection.nodes.map((node, i) => <li key={node.node_id} className="break-words rounded-md border p-3 text-sm">{i + 1}. {node.label || '未命名步骤'}{node.parent_node_id ? ' · 步骤内处理' : ''}</li>)}</ol>
    </CardContent></Card>}
    <div className="sticky bottom-0 flex flex-wrap items-center justify-between gap-3 rounded-md border bg-card p-4">
      <p className="min-w-0 flex-1 text-xs text-muted-foreground">{dirty ? '有未保存的步骤修改' : '以服务器当前版本为准'}</p>
      <Button variant="outline" asChild><a href={editorHref}>专业编辑（画布）</a></Button>
      {readonlyVersion && <Button asChild><a href={`/skills/${encodeURIComponent(skillId)}?version_id=${encodeURIComponent(versionId)}`}>版本详情与运行记录</a></Button>}
      {step===2 && projection?.reversible && !published && <Button disabled={busy || conflict || !dirty} onClick={() => void save()}>保存步骤修改</Button>}
    </div>
  </Main></>;
}
