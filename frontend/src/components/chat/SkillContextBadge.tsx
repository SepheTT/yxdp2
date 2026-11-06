"use client";

import React, { useState } from 'react';
import { Check } from 'lucide-react';
import { toast } from 'sonner';
import { updateSessionDefaultSkill, type ChatSession, type SkillItem } from '@/lib/api';
import { isGeneralChatSkill } from '@/lib/skills';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';

// Kept at the existing owner so the preference still uses its original PATCH.
// The independent header badge and nested dropdown have been retired.
export function SessionDefaultSkillDialog({ open, onOpenChange, session, skills, onSessionUpdate }: {
  open: boolean; onOpenChange: (open: boolean) => void; session: ChatSession;
  skills: SkillItem[]; onSessionUpdate: (session: ChatSession) => void;
}) {
  const [saving, setSaving] = useState(false);
  async function change(skillId: string | null) {
    if (saving) return;
    if (skillId === (session.default_skill_id ?? null)) { onOpenChange(false); return; }
    setSaving(true);
    try {
      const updated = await updateSessionDefaultSkill(session.session_id, skillId);
      onSessionUpdate({ ...session, ...updated });
      onOpenChange(false);
    } catch (error) { toast.error(error instanceof Error ? error.message : '更新默认技能失败'); }
    finally { setSaving(false); }
  }
  const available = skills.filter(isGeneralChatSkill).sort((a, b) => a.skill_name.localeCompare(b.skill_name, 'zh-CN'));
  return <Dialog open={open} onOpenChange={value => { if (!saving) onOpenChange(value); }}>
    <DialogContent aria-describedby={undefined}>
      <DialogHeader><DialogTitle>本会话默认技能</DialogTitle></DialogHeader>
      {session.default_skill_status === 'unavailable' && <p className="text-xs text-warning-fg">当前默认技能不可用，请重新选择或清除。</p>}
      <div className="max-h-80 space-y-1 overflow-auto">
        <Button type="button" variant="ghost" disabled={saving} className="w-full justify-start" onClick={() => void change(null)}>不设默认技能</Button>
        {!available.length && <p className="p-2 text-xs text-muted-foreground">暂无可用的通用技能</p>}
        {available.map(skill => <button key={skill.skill_id} type="button" disabled={saving} onClick={() => void change(skill.skill_id)} className="flex w-full items-center justify-between rounded-sm p-2 text-left hover:bg-surface-hover">
          <span><span className="block text-sm">{skill.skill_name}</span><span className="block text-xs text-muted-foreground">{skill.clinical_intent?.trim() || '用途未填写'}</span></span>
          {skill.skill_id === session.default_skill_id && <Check className="size-4" aria-label="当前默认技能" />}
        </button>)}
      </div>
    </DialogContent>
  </Dialog>;
}
