"use client";

import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { createRecordBatchDraft, getBatchCheckReadiness, type RecordBatchEntry } from '@/lib/api';

export function RecordBatchStatus({ skillId, versionId, settingsHref }: {
  skillId: string; versionId: string; settingsHref?: string;
}) {
  const [status, setStatus] = useState<'checking' | 'ready' | 'unavailable' | 'error'>('checking');
  useEffect(() => {
    let active = true;
    setStatus('checking');
    void getBatchCheckReadiness(skillId, versionId)
      .then(result => { if (active) setStatus(result.ready ? 'ready' : 'unavailable'); })
      .catch(() => { if (active) setStatus('error'); });
    return () => { active = false; };
  }, [skillId, versionId, settingsHref]);
  return <p role="status" className="text-sm">{status === 'ready' ? <>已发布，可在运行页选择多份病历。{" "}
      <a className="underline" href={`/skills/${encodeURIComponent(skillId)}/run?skill_version_id=${encodeURIComponent(versionId)}&batch=1`}>开始批量运行</a></>
    : status === 'checking' ? '正在核对病历批量状态…'
    : status === 'error' ? '暂时无法读取批量状态，请刷新后再试。'
    : '当前没有可运行的病历批量版本。'}
    {settingsHref && <> <a className="underline" href={settingsHref}>查看批量设置</a></>}
  </p>;
}

export function RecordBatchDraft({ skillId, versionId, entry: initialEntry, message: initialMessage, disabled = false }: {
  skillId: string; versionId: string; entry?: RecordBatchEntry | null; message?: string | null; disabled?: boolean;
}) {
  const [entry, setEntry] = useState(initialEntry);
  const [message, setMessage] = useState(initialMessage);
  const [busy, setBusy] = useState(false);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  useEffect(() => { setEntry(initialEntry); setMessage(initialMessage); }, [initialEntry, initialMessage]);

  async function generate() {
    if (busy || disabled) return;
    setBusy(true);
    try {
      const result = await createRecordBatchDraft(skillId, versionId);
      if (!live.current) return;
      setEntry(result.record_batch_entry);
      setMessage(result.record_batch_message);
    } catch {
      if (live.current) setMessage('批量草稿暂未生成，请稍后重试。单份能力已发布。');
    } finally {
      if (live.current) setBusy(false);
    }
  }

  return <div className="space-y-2 text-sm">
    {entry ? <RecordBatchStatus skillId={skillId} versionId={versionId} settingsHref={entry.editor_url} />
      : <>{message && <p role="status">{message}</p>}
        <Button variant="outline" disabled={disabled || busy} onClick={() => void generate()}>{busy ? '正在生成批量草稿…' : '生成批量草稿'}</Button></>}
  </div>;
}
