"use client";

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { ApiRequestError, getSkillRunConfigV2, getSkillRunsMaintenanceStatus, type SkillRunConfigV2 } from '@/lib/api';
import { useAuth } from '@/lib/auth-context';
import { isDedicatedSkillRunEntry } from '@/lib/skill-launch';
import { Header } from '@/components/layout/header';
import { Main } from '@/components/layout/main';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { CaseSkillRunPage } from './CaseSkillRunPage';
import { RunDescription } from './RunDescription';
import { formatVersionDisplay } from '@/lib/version-label';
import { hydrateRunPreselection, readRunPreselection } from './run-preselection';
import { SkillRunsMaintenanceNotice, useSkillRunsMaintenanceStatus } from './SkillRunsMaintenanceNotice';
import { SkillRunMaterialForm } from './SkillRunMaterialForm';
import { MaterialPreparationError, assignMaterialFiles, batchRecords, launchPreparedSkillRun, materialFields, newSkillMaterialDraft, prepareSkillLaunch, tableTarget, validateSkillMaterials, type SkillMaterialDraft } from './skill-run-launch';
import type { BatchResource } from './batch-check-types';
import { batchCheckSubmission, type BatchCheckSubmission } from './batch-check-submission';
import { isWorkflowV2RunConfig } from './workflow-v2-run-form';
import { takeRunAgainValues } from './runResultActions';

// Refusals of the version itself. A version the fallback lands on with one of these is not used; a block that
// depends on the chosen record is not here and is still checked after the record is chosen.
const VERSION_REFUSALS = new Set(['archived', 'install_required', 'not_published', 'no_published_version',
  'requested_version_not_runnable', 'unsupported_execution_profile', 'drift_repair_required', 'runtime_not_ready']);
/** The config of the version published now, for a 「再跑一次」 whose version is gone; null when it may not move on. */
async function publishedFallback(skillId: string): Promise<SkillRunConfigV2 | null> {
  // Moving on starts a run on another version: not while new runs are refused, nor when that cannot be checked.
  const maintenance = await getSkillRunsMaintenanceStatus().catch(() => null);
  if (maintenance?.create_accept !== true) return null;
  const value = await getSkillRunConfigV2(skillId).catch(() => null);
  return value?.selected_version_id && value.selected_version_published === true
    && !VERSION_REFUSALS.has(value.block_reason || '') ? value : null;
}
type Props = { skillId: string; versionId?: string | null; preselectedFileId?: string | null; fromRunId?: string | null; valuesFromRunId?: string | null; fixedEncounter?: BatchResource | null; batchSelectionKey?: string | null; batchInitiallyOpen?: boolean; runAgain?: boolean };
export function UnifiedSkillRunPage(props: Props) {
  const [loaded, setLoaded] = useState<{ config: SkillRunConfigV2; versionMoved: boolean } | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true; setLoaded(null); setError('');
    void (async () => {
      let value = await getSkillRunConfigV2(props.skillId, props.versionId);
      let versionMoved = false;
      // 「用这份材料再跑一次」 on a version that is no longer published runs the version published now.
      // Only that refusal moves on; an archived skill, a missing permission or maintenance still stops here.
      if (props.runAgain && props.versionId && !value.selected_version_id && value.block_reason === 'requested_version_not_runnable') {
        const fallback = await publishedFallback(props.skillId);
        if (fallback) { value = fallback; versionMoved = true; }
      }
      if (props.versionId && !versionMoved && value.selected_version_id !== props.versionId) throw Error('所选版本不可用，请重新选择');
      if (live) setLoaded({ config: value, versionMoved });
    })().catch(reason => { if (live) setError(reason instanceof Error ? reason.message : '运行配置加载失败'); });
    return () => { live = false; };
  }, [props.skillId, props.versionId, props.runAgain]);
  if (!loaded) return <><Header fixed /><Main>{error ? <p role="alert">{error}</p> : <Skeleton className="h-60" />}</Main></>;
  const { config, versionMoved } = loaded;
  // From here on the form, its checks and the submitted run all use the version actually selected.
  const versionId = versionMoved ? config.selected_version_id : props.versionId;
  if (isDedicatedSkillRunEntry(config)) return <CaseSkillRunPage {...props} versionId={versionId} versionMovedNotice={versionMoved ? versionMovedText(props.valuesFromRunId) : undefined} />;
  return <RunForm key={`${props.skillId}:${config.selected_version_id}:${props.preselectedFileId || ''}:${props.fixedEncounter?.encounter_id || ''}:${props.fixedEncounter?.version_id || ''}:${props.batchSelectionKey || ''}:${props.fromRunId || ''}`} {...props} versionId={versionId} config={config} versionMoved={versionMoved} />;
}
function RunForm({ skillId, config, fixedEncounter = null, batchSelectionKey = null, batchInitiallyOpen = false, preselectedFileId, fromRunId, valuesFromRunId, versionMoved = false }: Props & { config: SkillRunConfigV2; versionMoved?: boolean }) {
  const router = useRouter();
  const { user } = useAuth();
  const maintenance = useSkillRunsMaintenanceStatus();
  const [draft, setDraft] = useState<SkillMaterialDraft>(() => ({ ...newSkillMaterialDraft(config),
    files: assignMaterialFiles(config, preselectedFileId ? [{ fileId: preselectedFileId, name: '带入文件', status: 'readable', source: 'library' }] : []),
    preparing: Boolean(fixedEncounter || batchSelectionKey),
  }));
  const tableFileId = preselectedFileId || undefined;
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const lock = useRef(false);
  const batchSubmission = useRef<BatchCheckSubmission | null>(null);
  const selectedVersionIds = [...new Set(Object.values(draft.recordsByField).flat().map(r => r.version_id))];
  const [availability, setAvailability] = useState(config);
  const [checkingAvailability, setCheckingAvailability] = useState(false);
  useEffect(() => {
    if (!selectedVersionIds.length) { setAvailability(config); setCheckingAvailability(false); return; }
    let live = true; setCheckingAvailability(true);
    void getSkillRunConfigV2(skillId, config.selected_version_id, selectedVersionIds).then(value => {
      if (live) setAvailability(value);
    }).catch(() => { if (live) setAvailability({ ...config, can_run: false, block_message: '暂时无法核对所选病历是否可运行，请重新选择或刷新。' }); })
      .finally(() => { if (live) setCheckingAvailability(false); });
    return () => { live = false; };
  }, [selectedVersionIds.join('|'), skillId, config]); // eslint-disable-line react-hooks/exhaustive-deps
  const blocked = !['admin', 'member'].includes(user?.role || '') ? '当前账号没有运行权限。' : checkingAvailability ? '正在核对所选病历的运行条件…' : availability.can_run === false ? availability.block_message || availability.block_reason || '当前能力不能运行。' : maintenance?.create_accept === false ? '当前处于运行维护状态，暂不接受新运行。' : '';
  const validation = validateSkillMaterials(availability, draft), records = batchRecords(config, draft);
  const table = tableTarget(config);
  useEffect(() => {
    let live = true;
    void (async () => {
      try {
        const initial = readRunPreselection(fixedEncounter, batchSelectionKey);
        if (!initial.length) return;
        const field = materialFields(config).filter(f => f.type === 'encounter' || f.type === 'list<encounter>');
        if (field.length !== 1) throw Error('请在对应病历项重新选择材料');
        const selected = await hydrateRunPreselection(initial, skillId);
        if (live) setDraft(d => ({ ...d, recordsByField: { [String(field[0].key)]: selected } }));
      } catch (reason) { if (live) setDraft(d => ({ ...d, preparationError: reason instanceof Error ? reason.message : '预选材料加载失败，请重新选择' })); }
      finally { if (live) setDraft(d => ({ ...d, preparing: false })); }
    })();
    return () => { live = false; };
  }, [skillId, config, fixedEncounter?.encounter_id, fixedEncounter?.version_id, batchSelectionKey]);
  // 「用这份材料再跑一次」: fill this version's own questions the user has not changed yet; checks still apply.
  const [answersCarried, setAnswersCarried] = useState(false);
  useEffect(() => {
    if (!valuesFromRunId) return;
    const saved = takeRunAgainValues(valuesFromRunId, config.skill_id, config.selected_version_id);
    if (!saved) return;
    const defaults = newSkillMaterialDraft(config).values;
    const carried = Object.fromEntries(materialFields(config).flatMap(field => {
      const key = String(field.key), value = saved[key];
      const options = Array.isArray(field.options) ? field.options.map(option => String((option as { value?: unknown })?.value)) : null;
      return ['text', 'textarea', 'select'].includes(String(field.type)) && value?.trim()
        && (!options || options.includes(value)) ? [[key, value]] : [];
    }));
    if (!Object.keys(carried).length) return;
    // Only what is still at its default is filled; the note only says so when something was filled.
    const untouched = (values: SkillMaterialDraft['values']) =>
      Object.entries(carried).filter(([key]) => values[key] === defaults[key]);
    if (!untouched(draft.values).length) return;
    setDraft(d => ({ ...d, values: { ...d.values, ...Object.fromEntries(untouched(d.values)) } }));
    setAnswersCarried(true);
  }, [valuesFromRunId, config]); // eslint-disable-line react-hooks/exhaustive-deps
  async function submit() {
    if (lock.current || blocked || !validation.ready) return;
    lock.current = true; setBusy(true); setError('');
    try {
      const prepared = await prepareSkillLaunch(availability, draft);
      setDraft(d => ({ ...d, refreshResults: prepared.refreshResults }));
      if (prepared.kind === 'record_batch') {
        batchSubmission.current = batchCheckSubmission(prepared.payload, batchSubmission.current);
        prepared.payload = { ...prepared.payload, client_request_id: batchSubmission.current.requestId };
      }
      const result = await launchPreparedSkillRun(prepared);
      batchSubmission.current = null;
      router.push(`/skill-runs/${result.run_id}`);
    } catch (reason) {
      if (reason instanceof MaterialPreparationError) setDraft(d => ({ ...(reason.materialDraft || d), refreshResults: reason.refreshResults }));
      if (reason instanceof ApiRequestError && reason.status === 503 && reason.error_code === 'skill_runs_create_disabled') router.push('/status/skill-runs-maintenance');
      else setError(reason instanceof Error ? reason.message : '运行未创建，请重试。');
    } finally { setBusy(false); lock.current = false; }
  }
  const versionConfig: SkillRunConfigV2 & { selected_version_created_at?: string | null } = config;
  const version = formatVersionDisplay({ versionNumber: config.selected_version_number, createdAt: versionConfig.selected_version_created_at });
  const alternatives: Array<{ version_id: string; version_number?: number | null; created_at?: string | null }> | undefined = availability.alternative_versions;
  const detailsUrl = config.selected_version_id
    ? `/skills/${encodeURIComponent(skillId)}?version_id=${encodeURIComponent(config.selected_version_id)}&view=usage`
    : `/skills/${encodeURIComponent(skillId)}`;
  function alternativeUrl(versionId: string) {
    const query = new URLSearchParams({ skill_version_id: versionId });
    if (batchSelectionKey) query.set('batch_selection', batchSelectionKey);
    if (fixedEncounter) { query.set('encounter_id', fixedEncounter.encounter_id); query.set('record_version_id', fixedEncounter.version_id); }
    return `/skills/${encodeURIComponent(skillId)}/run?${query}`;
  }
  const workflow = isWorkflowV2RunConfig(config);
  const intent = config.skill_config_json?.creation_intent as {kind?: string} | undefined;
  const recordTitle = intent?.kind === 'writing' ? '选择要整理的病历' : '选择要检查的病历';
  const stepTitle = materialFields(config).some(f => f.type === 'encounter') && !workflow
    ? recordTitle : table ? '选择表格' : workflow ? '填写流程开始时需要的内容' : '填写运行内容';
  return <><Header fixed /><Main><div className="mx-auto max-w-[880px] space-y-4" data-testid="unified-skill-run-page">
    <Link href="/my-skills" className="text-sm text-primary">返回能力</Link>
    <SkillRunsMaintenanceNotice status={maintenance} />
    <Card><CardContent className="space-y-2 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2"><h1 className="text-page-title">{config.skill_name}</h1>
        <div className="flex gap-3 text-sm text-muted-foreground">{version && <span>{version}</span>}<Link href={detailsUrl} className="text-primary">看说明</Link></div>
      </div>
      <RunDescription description={config.description || "请按要求选择材料并开始运行。"} />
    </CardContent></Card>
    <Card><CardHeader><CardTitle className="flex items-center gap-3 text-base"><Step n={1} />{stepTitle}</CardTitle></CardHeader><CardContent>
      {fixedEncounter && Object.values(draft.recordsByField).flat().some(row => row.encounter_id === fixedEncounter.encounter_id && row.version_id === fixedEncounter.version_id) ? <p role="note" className="mb-3 text-xs text-muted-foreground">已带入你在病历详情选定的材料。</p> : null}
      {versionMoved ? <p role="note" className="mb-3 text-xs text-muted-foreground">{versionMovedText(valuesFromRunId)}</p> : null}
      {answersCarried ? <p role="note" className="mb-3 text-xs text-muted-foreground">已带入上次填写的内容，可修改。</p> : null}
      <SkillRunMaterialForm config={availability} draft={draft} onChange={setDraft} disabled={busy || !['admin', 'member'].includes(user?.role || '') || maintenance?.create_accept === false} preselectedFileId={tableFileId} fromRunId={fromRunId || undefined} initiallyPickRecords={batchInitiallyOpen} />
    </CardContent></Card>
    <Card><CardHeader><CardTitle className="flex items-center gap-3 text-base"><Step n={2} />开始运行</CardTitle></CardHeader><CardContent className="space-y-3"><p className="text-sm leading-7 text-muted-foreground">运行在后台进行，点了之后可以离开这个页面，回来在“运行记录”里看{records.length > 1 ? '；每份跑完就能先看结果，不用等全部完成' : ''}。</p>
      {blocked || error ? <p role="alert" className="text-sm text-destructive">{blocked || error}</p> : null}
      {blocked && alternatives?.map(version => <p key={version.version_id}><Link className="text-primary underline" href={alternativeUrl(version.version_id)}>改用 {formatVersionDisplay({ versionNumber: version.version_number, createdAt: version.created_at }) || '其他已发布版本'}</Link></p>)}
      <Button size="lg" data-testid="create-run-button" disabled={busy || Boolean(blocked) || !validation.ready} onClick={() => void submit()}>{busy ? '正在创建…' : `开始运行${records.length > 1 ? `（${records.length} 份）` : ''}`}</Button>
    </CardContent></Card>
  </div></Main></>;
}
function versionMovedText(valuesFromRunId?: string | null) {
  return `上次运行用的版本已更新，这次按当前版本运行${valuesFromRunId ? '；上次的填写内容请重新填写' : ''}。`;
}
function Step({ n }: { n: number }) { return <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary text-sm text-primary-foreground">{n}</span>; }
