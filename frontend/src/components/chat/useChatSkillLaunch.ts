'use client';
import { useEffect, useRef, useState } from 'react';
import { createChatSession, type ChatSession } from '@/lib/api';
import { launchPreparedSkillRun, type PreparedLaunch } from '@/components/skill-run/skill-run-launch';
import { clearPendingSkillLaunch, readPendingSkillLaunch, skillLaunchPendingKey, writePendingSkillLaunch, type PendingChatSkillLaunch } from './skill-launch-pending';

export function useChatSkillLaunch(userId: string, scope: string, onSuccess: (sessionId: string) => Promise<void> | void) {
  const [busy, setBusy] = useState(false), [pending, setPending] = useState<PendingChatSkillLaunch | null>(null), [error, setError] = useState('');
  const lock = useRef(false), saved = useRef<PendingChatSkillLaunch | null>(null);
  const key = skillLaunchPendingKey(userId, scope);
  useEffect(() => {
    try { const value = readPendingSkillLaunch(window.sessionStorage, key); saved.current = value; setPending(value); }
    catch { setError('无法恢复运行信息，请保留当前页面并重试'); }
  }, [key]);
  const submit = async (prepare: () => Promise<PreparedLaunch>, userText: string, options: {
    title: string; modelName?: string; selectionSourceTurnId?: string;
  }) => {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError('');
    try {
      let value = saved.current;
      if (!value) {
        const launch = await prepare();
        const sessionId = scope === 'new' ? (await createChatSession({ title: options.title, model_name: options.modelName || undefined }) as ChatSession).session_id : scope;
        value = { schema: 'chat-skill-launch/v1', launch, origin: { session_id: sessionId,
          client_request_id: crypto.randomUUID(), user_text: userText,
          ...(options.selectionSourceTurnId ? { selection_source_turn_id: options.selectionSourceTurnId } : {}) } };
        saved.current = value; setPending(value);
      }
      // Must be recoverable before the first POST. Store failure retains the draft and same session in memory.
      writePendingSkillLaunch(window.sessionStorage, key, value);
      await launchPreparedSkillRun(value.launch, value.origin);
      await onSuccess(value.origin.session_id);
      try { clearPendingSkillLaunch(window.sessionStorage, key); } catch { /* Idempotent replay remains safe. */ }
      saved.current = null; setPending(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '运行启动未确认，请重试原请求');
      throw reason;
    } finally { lock.current = false; setBusy(false); }
  };
  return { busy, pending, error, submit };
}
