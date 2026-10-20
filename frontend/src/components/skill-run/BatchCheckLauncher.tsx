"use client";
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { ENCOUNTER_BATCH_MAX, getBatchCheckReadiness, createBatchCheck } from '@/lib/api';
import { BatchEncounterSelector } from './BatchEncounterSelector';
import { useAuth } from '@/lib/auth-context';
import type { BatchResource } from './batch-check-types';
import { prepareRecordInputs, refreshNotice } from '@/lib/patient-record-refresh';
import { RecordRefreshNotice } from '@/components/patient-records/RecordRefreshNotice';
import type { PatientRecordRefresh } from '@/lib/api';

export function BatchCheckLauncher({ skillId, versionId, selectionKey, initiallyOpen = false }: {
  skillId: string; versionId: string | null; selectionKey?: string | null; initiallyOpen?: boolean;
}) {
  const router = useRouter();
  const { user } = useAuth();
  const [trial, setTrial] = useState(false);
  const [open, setOpen] = useState(initiallyOpen || Boolean(selectionKey));
  const [recordsReady, setRecordsReady] = useState(false);
  const [resources, setResources] = useState<BatchResource[]>([]);
  const [focus, setFocus] = useState('');
  const [readiness, setReadiness] = useState<{ ready: boolean; reason?: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [refreshResults, setRefreshResults] = useState<PatientRecordRefresh[]>([]);
  useEffect(() => {
    if (!selectionKey) return;
    try {
      const saved: unknown = JSON.parse(sessionStorage.getItem(`batch-check-selection:${selectionKey}`) || '[]');
      if (Array.isArray(saved) && saved.length <= ENCOUNTER_BATCH_MAX && saved.every((v) => v && typeof v.encounter_id === 'string' && typeof v.version_id === 'string')) {
        setResources(saved.map((v) => ({ encounter_id: v.encounter_id, version_id: v.version_id })));
      }
    } catch { setError('所选病历清单不可用，请重新选择。'); }
  }, [selectionKey]);
  useEffect(() => {
    if (!open) return;
    let live = true;
    setReadiness(null);
    if (!versionId) { setReadiness({ ready: false, reason: '请先选定可运行的已发布版本。' }); return; }
    void getBatchCheckReadiness(skillId, versionId, trial).then((result) => { if (live) setReadiness(result); })
      .catch(() => { if (live) setReadiness({ ready: false, reason: '暂时无法确认批量检查资格。' }); });
    return () => { live = false; };
  }, [open, skillId, versionId, trial]);
  async function submit() {
    if (!recordsReady || !versionId || !readiness?.ready || resources.length === 0 || resources.length > ENCOUNTER_BATCH_MAX) return;
    setBusy(true); setError('');
    try {
      const checked = await prepareRecordInputs(resources);
      setRefreshResults(checked);
      if (checked.some(r => r.status === 'updated')) return;
      const result = await createBatchCheck({ skill_id: skillId, skill_version_id: versionId, encounters: resources, focus, trial });
      for (const checkedResult of checked) {
        if (checkedResult.status === 'failed') toast.warning(refreshNotice(checkedResult), {duration:10000});
      }
      router.push(`/skill-runs/${result.run_id}`);
    } catch (reason) { setError(reason instanceof Error ? reason.message : '批次未创建，请核对病历权限、固定版本及已发布批量流程。'); }
    finally { setBusy(false); }
  }
  return <section className="space-y-4 rounded-md border border-border bg-card p-4">
    <Button type="button" variant="outline" onClick={() => setOpen(!open)}>{open ? '收起批量检查' : '批量检查'}</Button>
    {open ? <>
      <p className="text-sm text-muted-foreground">使用同一固定能力版本逐份检查，最多 {ENCOUNTER_BATCH_MAX} 份。正式检查需已发布能力和对应批量流程。</p>
      {user?.role === 'admin' ? <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={trial}
        onChange={(e) => setTrial(e.target.checked)} />管理员流程试跑（允许未发布的批量流程，子能力仍须已发布）</label> : null}
      {readiness && !readiness.ready ? <p role="status">{readiness.reason}</p> : null}
      {error ? <p role="alert" className="text-destructive">{error}</p> : null}
      <RecordRefreshNotice results={refreshResults} />
      <BatchEncounterSelector value={resources} onChange={(value) => { setRecordsReady(false); setResources(value); }} onReadinessChange={setRecordsReady} />
      <label className="block text-sm">关注范围<Textarea aria-label="批量关注范围" value={focus} maxLength={4000} onChange={(e) => setFocus(e.target.value)} /></label>
      <Button disabled={busy || !recordsReady || !readiness?.ready || resources.length === 0 || resources.length > ENCOUNTER_BATCH_MAX} onClick={() => void submit()}>{busy ? '正在创建…' : '开始批量检查'}</Button>
    </> : null}
  </section>;
}
