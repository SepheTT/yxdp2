"use client";
import { useEffect, useRef, useState } from 'react';
import { ApiRequestError, completeWorkflowReturnContext, createWorkflowReturnContext, getAuthoringForm, listSkillVersions, type AuthoringFormDraft } from '@/lib/api';
import { workflowChildFormHref, workflowParentFormHref } from '@/lib/skill-studio-navigation';
import { restoreWorkflowReturn } from '../../authoring/workflow-cards/workflow-return-adapter';
import { formError } from '../use-authoring-form';

export function useWorkflowReturn(draft: AuthoringFormDraft | null, save: () => Promise<AuthoringFormDraft | undefined>, navigate: (href: string) => void,
                                  onPublication?: (versionId: string, published: boolean) => void) {
  const [parent, setParent] = useState<AuthoringFormDraft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [childContext, setChildContext] = useState<{ parentId: string; contextId: string } | null>(null);
  const locked = useRef(false);
  const requests = useRef<Record<string, string>>({});
  useEffect(() => {
    const params = new URL(window.location.href).searchParams;
    const parentId = params.get('workflow_parent'), contextId = params.get('workflow_context');
    if (!parentId || !contextId || !draft) return;
    let live = true; setChildContext({ parentId, contextId }); setError(null);
    void getAuthoringForm(parentId).then(value => {
      if (!live) return;
      const view = restoreWorkflowReturn(value, contextId);
      const context = value.workflow_return_contexts?.[contextId];
      if (view.state === 'unavailable' || !context || context.child_form_draft_id !== draft.form_draft_id) { setParent(null); setError('无法关联原流程，请从已保存的流程原稿重新打开；本页能力原稿仍保留。'); return; }
      setParent(value);
    }).catch(err => { if (live) setError(formError(err)); });
    return () => { live = false; };
  }, [draft?.form_draft_id, refresh]);

  async function create(stepId: string) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError(null);
    try {
      const saved = await save();
      if (!saved || saved.form.mode !== 'workflow' || !saved.form.cards.steps.some(s => s.step_id === stepId)) return;
      requests.current[`${saved.form_draft_id}:${stepId}`] ||= crypto.randomUUID();
      const context = await createWorkflowReturnContext(saved.form_draft_id, { expected_revision: saved.revision, request_id: requests.current[`${saved.form_draft_id}:${stepId}`], step_id: stepId });
      navigate(workflowChildFormHref(saved.form_draft_id, context.context_id, context.child_form_draft_id));
    } catch (err) { setError(formError(err)); }
    finally { locked.current = false; setBusy(false); }
  }
  async function finish(action: 'cancel' | 'complete', versionId?: string) {
    if (locked.current || !childContext || !parent || !draft) return;
    locked.current = true; setBusy(true); setError(null);
    try {
      const saved = await save();
      if (!saved) return;
      const latest = await getAuthoringForm(childContext.parentId);
      const context = latest.workflow_return_contexts?.[childContext.contextId];
      if (!context || context.child_form_draft_id !== saved.form_draft_id) {
        if (action === 'complete' && versionId) onPublication?.(versionId, false);
        setError('无法关联原流程，请从已保存的流程原稿重新打开；本页能力原稿仍保留。');
        return;
      }
      if (action === 'complete') {
        const result = saved.generation?.apply_result;
        if (!result || result.version_id !== versionId) {
          if (versionId) onPublication?.(versionId, false);
          setError('请先生成并发布本次能力，再返回原流程。'); return;
        }
        let published: boolean;
        try {
          const versions = await listSkillVersions(result.skill_id);
          published = versions.some(v => v.skill_version_id === versionId && v.is_published);
        } catch {
          onPublication?.(versionId, false);
          setError('暂时无法确认发布状态，请稍后重试');
          return;
        }
        onPublication?.(versionId, published);
        if (!published) { setError('能力草稿还未发布，请发布后再返回；原流程仍保留。'); return; }
      }
      await completeWorkflowReturnContext(latest.form_draft_id, childContext.contextId, { expected_revision: latest.revision, action, ...(versionId ? { version_id: versionId } : {}) });
      navigate(workflowParentFormHref(latest.form_draft_id));
    } catch (err) {
      if (action === 'complete' && versionId && err instanceof ApiRequestError && [404, 409, 422].includes(err.status)) {
        onPublication?.(versionId, false);
      }
      setError(formError(err));
    } finally { locked.current = false; setBusy(false); }
  }
  return { parent, childContext, busy, error, create, finish, retry: () => setRefresh(n => n + 1) };
}
