"use client";

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { previewRunResultDetail } from "@/components/skill-run/runResultDetail";
import { RunResultRenderer } from '@/components/skill-run/RunResultRenderer';
import { ReviewChecklist } from '@/components/skill-studio/authoring-v3/WorkspaceReviewLoop';
import { generalRunKnowledgeSourceOwner } from '@/lib/knowledge-source-preview';
import { getSkillPrimaryRunHref } from '@/lib/skill-launch';
import { approveEncounterTrial, getEncounterTrialReadiness, getPublishGateReadinessFromError, getSavedVersionPreview, publishSkillVersion,
  type EncounterTrialReadiness, type SavedVersionPreviewDetail } from '@/lib/api';

export function EncounterTrialReview({ id, skillId, versionId, runId, revision, disabled = false, showResult = false, summaryOnly = false, pendingOnly = false, reportHref, exactReport, workspacePublish = false, isPublished = false, onChange }: {
  id?: string;
  skillId: string; versionId: string; runId?: string | null; revision?: string;
  disabled?: boolean; showResult?: boolean; summaryOnly?: boolean; pendingOnly?: boolean;
  reportHref?: (runId: string) => string; exactReport?: SavedVersionPreviewDetail | null;
  workspacePublish?: boolean; isPublished?: boolean;
  onChange?: (value: EncounterTrialReadiness | null) => void;
}) {
  const [state, setState] = useState<EncounterTrialReadiness | null>(null);
  const [result, setResult] = useState<SavedVersionPreviewDetail | null>(null);
  const [note, setNote] = useState(''), [error, setError] = useState('');
  const [busy, setBusy] = useState(false), [refresh, setRefresh] = useState(0);
  const [published, setPublished] = useState(false);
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
    }).catch(reason => {
      if (live) setError(getPublishGateReadinessFromError(reason)?.message_zh || '暂时无法读取试跑核对状态，请重试。');
    });
    return () => { live = false; };
  }, [skillId, versionId, runId, revision, refresh, showResult]);
  const exactApproval = exactReport === undefined || (exactReport !== null && state?.trial_valid
    && exactReport.run_purpose === 'studio_eval'
    && exactReport.skill_id === skillId && exactReport.skill_version_id === versionId
    && exactReport.run_id === state.run_id && exactReport.run_id === runId);

  async function approve() {
    if (!state?.trial_valid || !state.can_approve || !state.run_id || disabled || busy || summaryOnly || !exactApproval || (showResult && !result)) return;
    const source = identity; setBusy(true); setError('');
    try {
      await approveEncounterTrial(skillId, versionId, state.run_id, note, state.review_digest);
      if (source === current.current) setRefresh(value => value + 1);
    } catch (reason) {
      if (source === current.current) setError(getPublishGateReadinessFromError(reason)?.message_zh || '核对批准未完成，请刷新状态后重试。');
    } finally { if (source === current.current) setBusy(false); }
  }
  async function publish() {
    if (!workspacePublish || !exactApproval || !state?.workspace_review_current
      || !state.approved || !state.review_digest || !state.run_id || state.run_id !== runId || state.approval?.run_id !== runId
      || disabled || busy || isPublished || published) return;
    const source = identity;
    setBusy(true); setError('');
    try {
      await publishSkillVersion(skillId, versionId, undefined, state.run_id, state.review_digest);
      if (source === current.current) setPublished(true);
    } catch (reason) {
      if (source === current.current) setError(getPublishGateReadinessFromError(reason)?.message_zh || '发布未完成，请刷新核对状态后重试。');
    } finally { if (source === current.current) setBusy(false); }
  }
  if (summaryOnly) {
    if (pendingOnly && !error && (!state?.trial_valid || !state.run_id || state.approved)) return null;
    return <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-md border bg-surface p-3 text-sm">
      {error ? <p role="alert">{error}</p> : <p role="status">{!state ? '正在读取试跑核对状态…'
        : state.approved ? '管理员已核对试跑。'
        : state.trial_valid ? '这份试跑等待管理员核对。' : state.message_zh || '这版还没有可核对的试跑。'}</p>}
      {error ? <Button variant="outline" size="sm" onClick={() => setRefresh(value => value + 1)}>重试</Button>
        : state?.run_id && reportHref && <Link className="text-primary underline" href={reportHref(state.run_id)}>
          {state.can_approve && !state.approved ? '去核对试跑' : '查看试跑'}
        </Link>}
    </div>;
  }
  const publishHere = Boolean(workspacePublish && state?.workspace_review_current && exactApproval && state.approved
    && state.review_digest && state.approval?.run_id === runId && !disabled);
  return <section id={id} tabIndex={id ? -1 : undefined} aria-label="试跑核对" className="scroll-mt-20 space-y-3 rounded-md border p-3">
    <h3 className="font-medium">试跑核对</h3>
    {result && <RunResultRenderer markdownOutput sourceOwner={generalRunKnowledgeSourceOwner(result.run_id)} detail={previewRunResultDetail(result)} />}
    {exactApproval && state?.review_items && <ReviewChecklist items={state.review_items} />}
    {error && <p role="alert">{error}</p>}
    {!state ? !error && <p role="status">正在读取核对状态…</p> : <>
      {(!state.trial_valid || exactApproval) && <p role="status">{!state.trial_valid ? state.message_zh || '这次试跑未通过核对。'
        : state.workspace_review_current === false ? '这份试跑可作为历史核对记录查看。'
          : state.approved ? (isPublished || published ? '管理员已批准。' : publishHere ? '管理员已批准。再点“发布这一版”，大家才能用到。' : '管理员已批准，等待发布。') : state.can_approve ? '请核对试跑报告中的病历事实与出处。批准后再点“发布这一版”，大家才能用到。' : '等待管理员核对批准。'}</p>}
      {state.trial_valid && exactApproval && !state.approved && state.publish_reason !== 'encounter_trial_run_required' && state.publish_message_zh && <p>{state.publish_message_zh}</p>}
      {state.trial_valid && state.can_approve && !state.approved && exactApproval && <>
        <label className="block text-sm">核对说明（选填）<Textarea aria-label="核对说明" maxLength={2000} value={note} disabled={busy || disabled} onChange={e => setNote(e.target.value)} /></label>
        <Button disabled={busy || disabled || (showResult && !result)} onClick={() => void approve()}>我已核对病历事实与出处，批准这一版</Button>
      </>}
      {publishHere && (
        isPublished || published ? <p role="status">这一版已发布。
          <Link className="ml-2 text-primary underline" href={getSkillPrimaryRunHref(skillId)}>去使用</Link></p>
          : <Button disabled={busy} onClick={() => void publish()}>发布这一版</Button>)}
    </>}
    <Button variant="outline" size="sm" disabled={busy} onClick={() => setRefresh(value => value + 1)}>刷新核对状态</Button>
  </section>;
}
