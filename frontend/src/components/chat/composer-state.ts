import { useEffect, useRef, useState } from 'react';
import { getSkillRunConfigV2, type ChatSession, type SkillItem } from '@/lib/api';

// A retains the existing explicit chat-skill entry. Material configuration and
// the exact run-config version belong to B/C, not to the base input component.
export type ComposerSkill = {
  skillId: string;
  name: string;
  versionId?: string;
  source: 'menu' | 'publish_handoff';
};

export function menuComposerSkill(skillId: string, skills: SkillItem[]): ComposerSkill {
  const skill = skills.find(item => item.skill_id === skillId);
  return { skillId, name: skill?.skill_name || '已选技能', source: 'menu' };
}

export function composerCanSend(session: ChatSession, readOnly = false): boolean {
  return !readOnly && session.composer_policy?.can_send !== false
    && (!session.runtime_lifecycle_state || session.runtime_lifecycle_state === 'open');
}

/** Cache only public display metadata; materials and run preparation stay in B. */
export function useComposerSkillDescriptions(skills: SkillItem[], userId?: string) {
  const cache = useRef(new Map<string, string>());
  const pending = useRef(new Set<string>());
  const [, refresh] = useState(0);
  const [loadRevision, requestLoad] = useState(0);
  const key = (skill: SkillItem) => `${userId || ''}:${skill.skill_id}:${skill.runnable_version_id || skill.published_version || skill.updated_at || ''}`;
  const loadDescriptions = () => requestLoad(value => value + 1);
  useEffect(() => {
    if (!loadRevision) return;
    for (const skill of skills) {
      const cacheKey = key(skill);
      if (skill.status !== 'published' || skill.clinical_intent?.trim() || cache.current.has(cacheKey) || pending.current.has(cacheKey)) continue;
      pending.current.add(cacheKey);
      void getSkillRunConfigV2(skill.skill_id, skill.runnable_version_id).then(config => {
        if (config.skill_id !== skill.skill_id || config.selected_version_published === false) return;
        cache.current.set(cacheKey, config.description?.trim() || config.clinical_intent?.trim() || '');
        refresh(value => value + 1);
      }).catch(() => { /* Unreadable descriptions retain the honest empty fallback. */ })
        .finally(() => pending.current.delete(cacheKey));
    }
  }, [skills, userId, loadRevision]);
  return {
    skills: skills.map(skill => cache.current.has(key(skill)) ? { ...skill, clinical_intent: cache.current.get(key(skill)) } : skill),
    loadDescriptions,
  };
}
