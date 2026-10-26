"use client";

import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { RunResultRenderer } from '@/components/skill-run/RunResultRenderer';
import { generalRunKnowledgeSourceOwner } from '@/lib/knowledge-source-preview';
import { approveEncounterTrial, getEncounterTrialReadiness, getPublishGateReadinessFromError, getSavedVersionPreview,
  type EncounterTrialReadiness, type SavedVersionPreviewDetail } from '@/lib/api';

export function EncounterTrialReview({ skillId, versionId, runId, revision, disabled = false, showResult = false, onChange }: {
  skillId: string; versionId: string; runId?: string | null; revision?: string;
  disabled?: boolean; showResult?: boolean; onChange?: (value: EncounterTrialReadiness | null) => void;
}) {
  const [state, setState] = useState<EncounterTrialReadiness | null>(null);
  const [result, setResult] = useState<SavedVersionPreviewDetail | null>(null);
  const [note, setNote] = useState(''), [error, setError] = useState('');
  const [busy, setBusy] = useState(false), [refresh, setRefresh] = useState(0);
  const changed = useRef(onChange); changed.current = onChange;
  const identity = `${skillId}:${versionId}:${runId}:${revision}`;
  const current = useRef(identity); current.current = identity;
  useEffect(() => {
    let live = true;
    setState(null); setResult(null); setError(''); setBusy(false); changed.current?.(null);
    void getEncounterTrialReadiness(skillId, versionId, runId).then(async value => {
      if (!live) return;
      setState(value); changed.current?.(value);
      if (showResult && value.run_id) {
        try {
          const detail = await getSavedVersionPreview(value.run_id);
          if (live && detail.skill_id === skillId && detail.skill_version_id === versionId && detail.run_purpose === 'studio_eval') setResult(detail);
        } catch { if (live) setError('无法读取试跑结果，请重试；核对完整结果后再批准。'); }
      }
    }).catch(() => { if (live) setError('暂时无法读取试跑核对状态，请重试。'); });
    return () => { live = false; };
  }, [skillId, versionId, runId, revision, refresh, showResult]);
  async function approve() {
    if (!state?.can_approve || !state.run_id || disabled || busy || (showResult && !result)) return;
    const source = identity; setBusy(true); setError('');
    try {
      await approveEncounterTrial(skillId, versionId, state.run_id, note);
      if (source === current.current) setRefresh(value => value + 1);
    } catch (reason) {
      if (source === current.current) setError(getPublishGateReadinessFromError(reason)?.message_zh || '核对批准未完成，请刷新状态后重试。');
    } finally { if (source === current.current) setBusy(false); }
  }
  return <section aria-label="试跑核对" className="space-y-3 rounded-md border p-3">
    <h3 className="font-medium">试跑核对</h3>
    {result && <RunResultRenderer markdownOutput sourceOwner={generalRunKnowledgeSourceOwner(result.run_id)} detail={{
      run_id: result.run_id, runner_scope: 'general', status: result.status, events: [],
      warnings: result.warnings, knowledge_grounding: result.knowledge_grounding,
      analysis_result: { output: result.output, output_object: result.output_object, artifacts: result.artifacts,
        ...((result.output_object as {encounter_ref?: unknown; facts?: unknown})?.encounter_ref
          && Array.isArray((result.output_object as {facts?: unknown}).facts) ? {patient_record_report: {}} : {}) },
    }} />}
    {error && <p role="alert">{error}</p>}
    {!state ? <p role="status">正在读取核对状态…</p> : <>
      <p role="status">{state.approved ? '管理员已核对批准，可以发布。' : !state.trial_valid ? state.message_zh
        : state.can_approve ? '请核对试跑报告中的病历事实与出处，再批准用于发布。' : '等待管理员核对批准。'}</p>
      {state.trial_valid && !state.approved && state.publish_reason !== 'encounter_trial_run_required' && state.publish_message_zh && <p>{state.publish_message_zh}</p>}
      {state.can_approve && !state.approved && <>
        <label className="block text-sm">核对说明（选填）<Textarea aria-label="核对说明" maxLength={2000} value={note} disabled={busy || disabled} onChange={e => setNote(e.target.value)} /></label>
        <Button disabled={busy || disabled || (showResult && !result)} onClick={() => void approve()}>我已核对病历事实与出处，批准用于发布</Button>
      </>}
    </>}
    <Button variant="outline" size="sm" disabled={busy} onClick={() => setRefresh(value => value + 1)}>刷新核对状态</Button>
  </section>;
}
