"use client";

import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { createRecordBatchDraft, type RecordBatchEntry } from '@/lib/api';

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
    {entry ? <p role="status">已生成批量草稿，由管理员试跑后发布。<a className="underline" href={entry.editor_url}>打开逐份病历检查草稿</a></p>
      : <>{message && <p role="status">{message}</p>}
        <Button variant="outline" disabled={disabled || busy} onClick={() => void generate()}>{busy ? '正在生成批量草稿…' : '生成批量草稿'}</Button></>}
  </div>;
}
