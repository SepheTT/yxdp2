/** Durable server responses own restoration; no localStorage or Redis session. */
import type { AuthoringFormDraft, WorkflowReturnContext } from '@/lib/api';

export type WorkflowReturnView =
  | { state: 'pending'; context: WorkflowReturnContext; parent: AuthoringFormDraft }
  | { state: 'completed'; context: WorkflowReturnContext; parent: AuthoringFormDraft; pin: { skill_id: string; skill_version_id: string } }
  | { state: 'cancelled' | 'unavailable'; parent: AuthoringFormDraft };

export function restoreWorkflowReturn(parent: AuthoringFormDraft, contextId: string): WorkflowReturnView {
  const context = parent.workflow_return_contexts?.[contextId];
  if (!context || parent.form.mode !== 'workflow' || parent.state === 'archived') return { state: 'unavailable', parent };
  if (context.state === 'cancelled') return { state: 'cancelled', parent };
  const step = parent.form.cards.steps.find(s => s.step_id === context.step_id);
  if (!step) return { state: 'unavailable', parent };
  if (context.state === 'completed') {
    if (!context.skill_id || !context.version_id || step.skill_ref?.skill_id !== context.skill_id || step.skill_ref.skill_version_id !== context.version_id) {
      return { state: 'unavailable', parent };
    }
    return { state: 'completed', context, parent, pin: step.skill_ref };
  }
  return { state: 'pending', context, parent };
}

export function acceptWorkflowReturnResponse(current: AuthoringFormDraft, returned: AuthoringFormDraft): AuthoringFormDraft {
  // An older callback cannot replace a later edit or another browser's state.
  return current.form_draft_id === returned.form_draft_id && returned.revision >= current.revision ? returned : current;
}
