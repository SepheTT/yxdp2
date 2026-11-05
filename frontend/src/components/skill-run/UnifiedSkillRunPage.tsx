"use client";

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { ApiRequestError, getSkillRunConfigV2, type SkillRunConfigV2 } from '@/lib/api';
import { useAuth } from '@/lib/auth-context';
import { isDedicatedSkillRunEntry } from '@/lib/skill-launch';
import { Header } from '@/components/layout/header';
import { Main } from '@/components/layout/main';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { CaseSkillRunPage } from './CaseSkillRunPage';
import { RunDescription } from './RunDescription';
import { hydrateRunPreselection, readRunPreselection } from './run-preselection';
import { SkillRunsMaintenanceNotice, useSkillRunsMaintenanceStatus } from './SkillRunsMaintenanceNotice';
import { SkillRunMaterialForm } from './SkillRunMaterialForm';
import { MaterialPreparationError, assignMaterialFiles, batchRecords, launchPreparedSkillRun, materialFields, newSkillMaterialDraft, prepareSkillLaunch, restoreMaterialRunDraft, tableTarget, validateSkillMaterials, type SkillMaterialDraft } from './skill-run-launch';
import type { BatchResource } from './batch-check-types';

type Props = { skillId: string; versionId?: string | null; preselectedFileId?: string | null; fromRunId?: string | null; fixedEncounter?: BatchResource | null; batchSelectionKey?: string | null; batchInitiallyOpen?: boolean; materialDraftKey?: string | null };
export function UnifiedSkillRunPage(props: Props) {
  const [config, setConfig] = useState<SkillRunConfigV2 | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true; setConfig(null); setError('');
    void getSkillRunConfigV2(props.skillId, props.versionId).then(value => { if (props.versionId && value.selected_version_id !== props.versionId) throw Error('所选版本不可用，请重新选择'); if (live) setConfig(value); })
      .catch(reason => { if (live) setError(reason instanceof Error ? reason.message : '运行配置加载失败'); });
    return () => { live = false; };
  }, [props.skillId, props.versionId]);
  if (!config) return <><Header fixed /><Main>{error ? <p role="alert">{error}</p> : <Skeleton className="h-60" />}</Main></>;
  if (isDedicatedSkillRunEntry(config)) return <CaseSkillRunPage {...props} />;
  return <RunForm key={`${props.skillId}:${config.selected_version_id}:${props.preselectedFileId || ''}:${props.fixedEncounter?.encounter_id || ''}:${props.fixedEncounter?.version_id || ''}:${props.batchSelectionKey || ''}:${props.fromRunId || ''}:${props.materialDraftKey || ''}`} {...props} config={config} />;
}
function RunForm({ skillId, config, fixedEncounter = null, batchSelectionKey = null, batchInitiallyOpen = false, preselectedFileId, fromRunId, materialDraftKey }: Props & { config: SkillRunConfigV2 }) {
  const router = useRouter();
  const { user } = useAuth();
  const maintenance = useSkillRunsMaintenanceStatus();
  const [draft, setDraft] = useState<SkillMaterialDraft>(() => ({ ...newSkillMaterialDraft(config),
    files: assignMaterialFiles(config, preselectedFileId ? [{ fileId: preselectedFileId, name: '带入文件', status: 'readable', source: 'library' }] : []),
    preparing: Boolean(fixedEncounter || batchSelectionKey || materialDraftKey),
  }));
  const [tableFileId, setTableFileId] = useState(preselectedFileId || undefined);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const lock = useRef(false);
  const blocked = !['admin', 'member'].includes(user?.role || '') ? '当前账号没有运行权限。' : maintenance?.create_accept === false ? '当前处于运行维护状态，暂不接受新运行。' : '';
  const validation = validateSkillMaterials(config, draft), records = batchRecords(config, draft);
  const table = tableTarget(config);
  useEffect(() => {
    let live = true;
    void (async () => {
      try {
        if (materialDraftKey) {
          const restored = await restoreMaterialRunDraft(config, materialDraftKey);
          if (live) { setDraft(restored.draft); setTableFileId(restored.tableFileId); }
          return;
        }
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
  }, [skillId, config, fixedEncounter?.encounter_id, fixedEncounter?.version_id, batchSelectionKey, materialDraftKey]);
  async function submit() {
    if (lock.current || blocked || !validation.ready) return;
    lock.current = true; setBusy(true); setError('');
    try {
      const prepared = await prepareSkillLaunch(config, draft);
      setDraft(d => ({ ...d, refreshResults: prepared.refreshResults }));
      const result = await launchPreparedSkillRun(prepared);
      router.push(`/skill-runs/${result.run_id}`);
    } catch (reason) {
      if (reason instanceof MaterialPreparationError) setDraft(d => ({ ...(reason.materialDraft || d), refreshResults: reason.refreshResults }));
      if (reason instanceof ApiRequestError && reason.status === 503 && reason.error_code === 'skill_runs_create_disabled') router.push('/status/skill-runs-maintenance');
      else setError(reason instanceof Error ? reason.message : '运行未创建，请重试。');
    } finally { setBusy(false); lock.current = false; }
  }
  const version = config.selected_version_number ? `第 ${config.selected_version_number} 版` : '';
  return <><Header fixed /><Main><div className="mx-auto max-w-[880px] space-y-4" data-testid="unified-skill-run-page">
    <Link href="/my-skills" className="text-sm text-primary">← 我的能力</Link>
    <SkillRunsMaintenanceNotice status={maintenance} />
    <Card><CardContent className="space-y-2 p-6"><div className="flex flex-wrap items-center justify-between gap-2"><h1 className="text-page-title">{config.skill_name}</h1><span className="text-sm text-muted-foreground">{config.selected_version_published === false ? '版本' : '已发布'} {version} · <Link href={`/skills/${encodeURIComponent(skillId)}?version_id=${encodeURIComponent(config.selected_version_id || '')}`} className="text-primary">看说明</Link></span></div><RunDescription description={config.description || '请按要求选择材料并开始运行。'} /></CardContent></Card>
    <Card><CardHeader><CardTitle className="flex items-center gap-3 text-base"><Step n={1} />{records.length ? '选择要检查的病历' : table ? '上传表格' : '填写运行内容'}</CardTitle></CardHeader><CardContent>
      {fixedEncounter ? <p role="note" className="mb-3 text-xs text-muted-foreground">已带入病历详情页选定的固定版本；修改选择后将使用新选择的版本。</p> : null}
      <SkillRunMaterialForm config={config} draft={draft} onChange={setDraft} disabled={busy || Boolean(blocked)} preselectedFileId={tableFileId} fromRunId={fromRunId || undefined} initiallyPickRecords={batchInitiallyOpen} />
    </CardContent></Card>
    <Card><CardHeader><CardTitle className="flex items-center gap-3 text-base"><Step n={2} />开始运行</CardTitle></CardHeader><CardContent className="space-y-3"><p className="text-sm leading-7 text-muted-foreground">运行在后台进行，点了之后可以离开这个页面，回来在“运行记录”里看{records.length > 1 ? '；每份跑完就能先看结果，不用等全部完成' : ''}。</p>
      {blocked || error ? <p role="alert" className="text-sm text-destructive">{blocked || error}</p> : null}
      <Button size="lg" data-testid="create-run-button" disabled={busy || Boolean(blocked) || !validation.ready} onClick={() => void submit()}>{busy ? '正在创建…' : `开始运行${records.length > 1 ? `（${records.length} 份）` : ''}`}</Button>
    </CardContent></Card>
  </div></Main></>;
}
function Step({ n }: { n: number }) { return <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary text-sm text-primary-foreground">{n}</span>; }
