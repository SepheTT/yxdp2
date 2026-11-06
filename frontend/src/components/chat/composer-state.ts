import type { ChatSession, SkillItem } from '@/lib/api';

// Q&A preferences belong to factual questions; task owners choose their own verification.
// Omission also avoids overwriting the saved Q&A preference when accepting a task.
export function composerSourceQaMode(mode: 'source_qa' | 'enhanced' | undefined, hasTask: boolean) {
  return hasTask ? undefined : mode;
}

// Explicit selection is independent of the user text; the material form pins run-config.
export type ComposerSkill = {
  skillId: string;
  name: string;
  versionId?: string;
  source: 'menu' | 'recommendation' | 'publish_handoff';
  selectionSourceTurnId?: string;
};

export function menuComposerSkill(skillId: string, skills: SkillItem[]): ComposerSkill {
  const skill = skills.find(item => item.skill_id === skillId);
  return { skillId, name: skill?.skill_name || '已选技能', versionId: skill?.runnable_version_id || undefined, source: 'menu' };
}

export function composerCanSend(session: ChatSession, readOnly = false): boolean {
  return !readOnly && session.composer_policy?.can_send !== false
    && (!session.runtime_lifecycle_state || session.runtime_lifecycle_state === 'open');
}
