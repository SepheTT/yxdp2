"use client";
import { localTime } from "@/lib/local-time";
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { ENCOUNTER_BATCH_MAX, listPatientRecordEncounters, listPatientRecordEncounterVersions,
  type PatientRecordEncounter, type PatientRecordVersion } from '@/lib/api';
import { patientRecordDisplay, patientRecordError, patientRecordRunReady, PATIENT_RECORD_FACTS_NOT_READY } from '@/lib/patient-records';
import type { BatchResource } from './batch-check-types';

export function BatchEncounterSelector({ value, onChange, onReadinessChange }: { value: BatchResource[]; onChange: (value: BatchResource[]) => void; onReadinessChange?: (ready: boolean) => void }) {
  const readinessChanged = useRef(onReadinessChange);
  readinessChanged.current = onReadinessChange;
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  const [result, setResult] = useState<{ items: PatientRecordEncounter[]; total: number }>({ items: [], total: 0 });
  const [versions, setVersions] = useState<Record<string, PatientRecordVersion[]>>({});
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const ready = value.length > 0 && value.every((item) => patientRecordRunReady(versions[item.encounter_id]?.find((v) => v.version_id === item.version_id)));
  useEffect(() => { readinessChanged.current?.(ready); }, [ready, value, versions]);
  useEffect(() => {
    let live = true;
    setLoading(true); setError('');
    const timer = setTimeout(() => {
      void listPatientRecordEncounters('active', undefined, 50, page * 50, query).then((data) => {
        if (!live) return;
        setResult(data);
        setLabels((prev) => ({ ...prev, ...Object.fromEntries(data.items.map((r) => [r.encounter_id, patientRecordDisplay(r).title])) }));
      }).catch((e) => { if (live) { setResult({ items: [], total: 0 }); setError(patientRecordError(e)); } })
        .finally(() => { if (live) setLoading(false); });
    }, 250);
    return () => { live = false; clearTimeout(timer); };
  }, [query, page]);
  useEffect(() => {
    let live = true;
    const missing = value.filter((item) => !versions[item.encounter_id]);
    void Promise.all(missing.map(async (item) => {
      const data = await listPatientRecordEncounterVersions(item.encounter_id);
      return [item.encounter_id, data.items.filter((v) => v.status === 'active')] as const;
    })).then((entries) => {
      if (live && entries.length) setVersions((prev) => ({ ...prev, ...Object.fromEntries(entries) }));
    }).catch((e) => { if (live) setError(patientRecordError(e)); });
    return () => { live = false; };
  }, [value]);
  return <div className="space-y-3" data-testid="batch-encounter-selector">
    <label className="block text-sm">搜索姓名、医院或号码<Input aria-label="搜索批量病历" value={query}
      onChange={(e) => { setQuery(e.target.value); setPage(0); }} /></label>
    <p role="status" className="text-sm">已选 {value.length} / {ENCOUNTER_BATCH_MAX} 份 · 每份固定一个病历版本</p>
    {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
    {loading ? <p role="status">正在读取病历…</p> : result.items.map((r) => {
      const selected = value.some((v) => v.encounter_id === r.encounter_id);
      return <label key={r.encounter_id} className="flex items-center gap-2 rounded-md border border-border p-2 text-sm">
        <input type="checkbox" aria-label={`选择 ${patientRecordDisplay(r).title}`} checked={selected}
          disabled={r.default_run_ready !== true || !r.default_readable_version_id || (!selected && value.length >= ENCOUNTER_BATCH_MAX)}
          onChange={() => onChange(selected ? value.filter((v) => v.encounter_id !== r.encounter_id)
            : [...value, { encounter_id: r.encounter_id, version_id: r.default_readable_version_id! }])} />
        {patientRecordDisplay(r).title}{r.default_run_ready !== true ? ` · ${PATIENT_RECORD_FACTS_NOT_READY}` : ''}
      </label>;
    })}
    <div className="flex items-center gap-2"><Button type="button" variant="outline" disabled={loading || page === 0} onClick={() => setPage(page - 1)}>上一页</Button>
      <span className="text-sm">第 {page + 1} 页 · 共 {result.total} 份</span>
      <Button type="button" variant="outline" disabled={loading || (page + 1) * 50 >= result.total} onClick={() => setPage(page + 1)}>下一页</Button></div>
    {value.length > 0 && !ready ? <p role="status">{PATIENT_RECORD_FACTS_NOT_READY}</p> : null}
    {value.map((item) => <div key={item.encounter_id} className="flex flex-wrap items-center gap-2 text-sm">
      <span>{labels[item.encounter_id] || '所选就诊'}</span>
      <select aria-label={`固定版本 ${item.encounter_id}`} className="h-9 max-w-full rounded-md border border-border bg-background px-2" value={item.version_id}
        onChange={(e) => onChange(value.map((v) => v.encounter_id === item.encounter_id ? { ...v, version_id: e.target.value } : v))}>
        <option value={item.version_id}>{(versions[item.encounter_id] || []).find((v) => v.version_id === item.version_id)
          ? `第 ${(versions[item.encounter_id] || []).find((v) => v.version_id === item.version_id)!.upload_sequence} 版`
          : item.version_id}</option>
        {(versions[item.encounter_id] || []).filter((v) => v.version_id !== item.version_id).map((v) =>
          <option key={v.version_id} value={v.version_id}>第 {v.upload_sequence} 版 · {localTime(v.created_at)}</option>)}
      </select>
      <Button type="button" size="sm" variant="ghost" onClick={() => onChange(value.filter((v) => v.encounter_id !== item.encounter_id))}>移除</Button>
    </div>)}
  </div>;
}
