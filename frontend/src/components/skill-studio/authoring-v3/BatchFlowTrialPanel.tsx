"use client";
import {AuthoringProgressStatus} from './AuthoringProgressStatus';
import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import TestRunner from '@/components/skill-editor/TestRunner';
import { TableReviewPrepare } from '@/components/skill-run/TableReviewPrepare';
import { RecordPicker, RecordSelectionSummary, type SelectedRecord } from '@/components/skill-run/RecordPicker';
import type { EncounterInput } from '@/components/skill-run/EncounterSelector';
import { BatchReportCard } from '@/components/skill-run/BatchReportCard';
import { BATCH_OBJECT_MAX, getSkillDetail, getSavedVersionPreview, getWorkflowV2Draft, getWorkflowV2PublishReadiness, listWorkflowV2TestRuns, publishSkillVersion, type BatchFlowPlan, type SavedVersionPreviewDetail, type WorkflowV2DraftRead } from '@/lib/api';
import { formError } from './use-authoring-form';

export function BatchFlowTrialPanel({ skillId, versionId, plan }: { skillId: string; versionId: string; plan: BatchFlowPlan }) {
  const [inputs, setInputs] = useState<Record<string, string | EncounterInput[]>>({});
  const [table, setTable] = useState<{ fileId: string; materialHash: string } | null>(null);
  const [savedDraft, setSavedDraft] = useState<WorkflowV2DraftRead>();
  const tablePreparation = savedDraft?.skill_id === skillId && savedDraft.version_id === versionId
    ? savedDraft.table_preparation : undefined;
  const [records, setRecords] = useState<SelectedRecord[]>([]);
  const [picker, setPicker] = useState(false);
  const [token, setToken] = useState(0);
  const [detail, setDetail] = useState<SavedVersionPreviewDetail | null>(null);
  const [executing, setExecuting] = useState(false);
  const [published, setPublished] = useState(false);
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [scope,setScope]=useState('正在读取使用范围…');
  useEffect(()=>{let live=true;void getSkillDetail(skillId).then(value=>{if(live)setScope(({user:'仅本人',shared:'现有共享范围',system:'系统范围'} as Record<string,string>)[value.visibility_scope||'']||'暂未读到使用范围');}).catch(()=>{if(live)setScope('暂时无法读取使用范围');});return()=>{live=false;};},[skillId]);
  const refresh = useCallback(async () => {
    const r = await getWorkflowV2PublishReadiness(skillId, versionId); setReady(r.publishable);
  }, [skillId, versionId]);
  useEffect(() => { let alive = true; void (async () => {
    const [draft, runs] = await Promise.all([getWorkflowV2Draft(skillId, versionId), listWorkflowV2TestRuns(skillId, versionId)]);
    if (!alive) return;
    if (plan.object_kind === 'table' && (draft.skill_id !== skillId || draft.version_id !== versionId || !draft.table_preparation)) {
      setError('无法读取当前版本的表格要求，请刷新重试。');
      return;
    }
    setSavedDraft(draft); setPublished(draft.is_published);
    if (runs.items[0]) { const d = await getSavedVersionPreview(runs.items[0].run_id); if (alive) setDetail(d); }
    if (alive) await refresh();
  })().catch(e => { if (alive) setError(formError(e)); }); return () => { alive = false; }; }, [skillId, versionId, plan.object_kind, refresh]);
  const running = executing || detail?.status === 'running' || detail?.status === 'queued';
  useEffect(() => {
    if (!detail?.run_id || !running) return;
    let alive = true;
    const timer = setInterval(() => { void getSavedVersionPreview(detail.run_id).then(d => { if (alive) setDetail(d); }).catch(e => { if (alive) setError(formError(e)); }); }, 3000);
    return () => { alive = false; clearInterval(timer); };
  }, [detail?.run_id, running, skillId, versionId]);
  const canStart = plan.object_kind === 'table' ? !!table && !!tablePreparation : records.length > 0;
  async function publish() {
    setBusy(true); setError('');
    try { const r = await getWorkflowV2PublishReadiness(skillId, versionId); if (!r.publishable) throw new Error('请先完成当前版本的整批试跑，下载并核对报告，再确认汇总与明细一致。'); await publishSkillVersion(skillId, versionId, '逐项检查再汇总：整批试跑与报告已核对'); setPublished(true); }
    catch (e) { setError(e instanceof Error && e.message.startsWith('请先完成') ? e.message : formError(e)); } finally { setBusy(false); }
  }
  return <section className="space-y-4 rounded-md border p-4" aria-label="小批试跑与发布"><h2 className="font-semibold">试一试并发布</h2><AuthoringProgressStatus saved trial={running?'running':detail?detail.status==='success'?'done':'failed':undefined} reviewed="not_required" published={published} scope={scope}/>
    <p className="text-sm">先选择少量对象，核对逐项结果、对象数及汇总数字。已完成的检查与汇总分别保存，刷新后可以继续查看。</p>
    {published ? <><p role="status">这个流程版本已发布。</p><Button asChild><a href={`/skills/${encodeURIComponent(skillId)}/run?version_id=${encodeURIComponent(versionId)}`}>正式运行：重新选择表格或病历</a></Button></> : <>
      {plan.object_kind === 'table' ? (tablePreparation ? <TableReviewPrepare skillId={skillId} versionId={versionId} preparationOnly canRun={!running}
        declaredColumns={tablePreparation.table_columns} requiredGrouping={tablePreparation.batch_grouping} inputPolicy={tablePreparation.table_input_policy}
        onPrepared={value => { setTable(value); setInputs(value ? { file: value.fileId, mapping: JSON.stringify(value.mapping) } : {}); }} />
        : !error && <p role="status">正在读取当前版本的表格要求…</p>)
      : <><RecordSelectionSummary records={records} onEdit={() => setPicker(true)} onClear={() => { setRecords([]); setInputs({}); }} /><Button variant="outline" disabled={running} onClick={() => setPicker(true)}>选择试跑病历</Button>
        <RecordPicker open={picker} onOpenChange={setPicker} skillId={plan.child_skill_id!} value={records} max={BATCH_OBJECT_MAX} onConfirm={values => { setRecords(values); setInputs({ encounters: values.map(r => ({ encounter_id: r.encounter_id, version_id: r.version_id })), focus: '' }); setPicker(false); }} /></>}
      <Button disabled={!canStart || running || busy} onClick={() => { setError(''); setDetail(null); setExecuting(true); setReady(false); setToken(v => v + 1); }}>{running ? '正在逐项检查…' : '开始整批试跑'}</Button>
      <TestRunner key={`${skillId}:${versionId}`} promptTemplate="" inputs={inputs} inputFiles={table ? [table.fileId] : []} modelConfig={{model:'',temperature:0,max_tokens:512}} skillId={skillId} skillVersionId={versionId} runtimeMode="workflow" runtimeOptions={{ workflow_v2_test_scope: 'full_workflow', ...(table ? {table_material_hash:table.materialHash} : {}) }} autoRunToken={token} hideControls savedVersionPreview onSavedVersionRunChange={state => { setExecuting(state.running); if (state.detail) setDetail(state.detail); if (state.error) setError(state.error); if (!state.running) void refresh(); }} />
      {detail?.run_id && <><p className="text-sm">逐项检查：{running ? '进行中' : detail.status === 'success' ? '已结束，请核对结果与检查限制' : '有未完成对象，请查看明细'}</p><a className="text-sm underline" target="_blank" href={`/skill-runs/${encodeURIComponent(detail.run_id)}`}>查看每份结果和原文出处</a><BatchReportCard runId={detail.run_id} runStatus={detail.status} onConfirmed={() => void refresh()} /></>}
      <p className="text-sm">发布前需要当前版本整批试跑完成、汇总生成成功，并由你核对明细和汇总。</p>
      <Button disabled={busy || running || !ready} onClick={() => void publish()}>发布此流程</Button><Button variant="ghost" onClick={() => void refresh().catch(e => setError(formError(e)))}>重新核对发布条件</Button>
    </>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
