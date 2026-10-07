"use client";
import { useEffect, useState } from 'react';
import { submitGeneralAuthoringCandidate, type GeneralAuthoringSession } from '@/lib/api';
import { generalAuthoringSessionReasonMessage } from './general-authoring-ui-state';
type Requirement = { item: string; require: 'record' | 'source_text' };
export function EvidenceRequirementsEditor({ session, onSessionChange, onDirtyChange, disabled = false }: {
  session: GeneralAuthoringSession; onSessionChange: (s: GeneralAuthoringSession) => void;
  onDirtyChange: (dirty: boolean) => void; disabled?: boolean;
}) {
  const candidate = session.current as Record<string, unknown>;
  const specKey = session.object_type === 'workflow' ? 'workflow_spec' : 'skill_spec';
  const spec = candidate?.[specKey] as Record<string, unknown> | undefined;
  const [rows, setRows] = useState<Requirement[]>([]);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { setRows((spec?.evidence_requirements || []) as Requirement[]); setDirty(false); setError(''); }, [session.revision, spec]);
  useEffect(() => { onDirtyChange(dirty || saving); }, [dirty, saving, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);
  if (!spec) return null;
  const edit = (next: Requirement[]) => { setRows(next); setDirty(true); };
  const save = async () => {
    setSaving(true); setError('');
    try {
      const next = await submitGeneralAuthoringCandidate(session.session_id, {
        expected_revision: session.revision,
        candidate: { ...candidate, [specKey]: { ...spec, evidence_requirements: rows.map(r => ({ ...r, item: r.item.trim() })) } },
      });
      onSessionChange(next); setDirty(false);
    } catch (e) { setError(generalAuthoringSessionReasonMessage(e instanceof Error ? e.message : String(e))); }
    finally { setSaving(false); }
  };
  return <fieldset className="space-y-2 rounded border p-3" disabled={saving || disabled}>
    <legend className="text-sm font-medium">依据要求</legend>
    <p className="text-xs text-muted-foreground">默认可用资料原文或审核对象原文。需要查资料才能判断的检查项，选“必须资料原文”。</p>
    {rows.map((r, i) => <div key={i} className="flex gap-2">
      <input className="min-w-0 flex-1 rounded border p-1 text-sm" aria-label={`检查项 ${i + 1}`} placeholder="例如：剂量" value={r.item}
        onChange={e => edit(rows.map((x, n) => n === i ? { ...x, item: e.target.value } : x))} />
      <select className="rounded border text-sm" aria-label={`依据要求 ${i + 1}`} value={r.require}
        onChange={e => edit(rows.map((x, n) => n === i ? { ...x, require: e.target.value as Requirement['require'] } : x))}>
        <option value="record">可用审核对象原文（默认）</option><option value="source_text">必须资料原文</option>
      </select>
      <button type="button" onClick={() => edit(rows.filter((_, n) => n !== i))}>删除</button>
    </div>)}
    <button type="button" className="text-sm underline" onClick={() => edit([...rows, { item: '', require: 'record' }])}>添加检查项</button>
    {dirty ? <button type="button" className="ml-3 text-sm underline" disabled={!rows.every(r => r.item.trim()) || new Set(rows.map(r => r.item.trim())).size !== rows.length}
      onClick={() => void save()}>保存依据要求</button> : null}
    {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
  </fieldset>;
}
