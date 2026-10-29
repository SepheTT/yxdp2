"use client";
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { BATCH_OBJECT_MAX, listSkills, type SkillItem } from '@/lib/api';
import { patientRecordNotReadyReason } from "@/lib/patient-records";
import type { BatchResource } from '@/components/skill-run/batch-check-types';

export function BatchRecordLaunch({ resources, disabled = false, unavailableReason }: { resources: BatchResource[]; disabled?: boolean; unavailableReason?: string }) {
  const router = useRouter();
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillId, setSkillId] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    void listSkills({ status: 'published', encounter_input: true, include_run_summary: true }).then((items) => {
      if (live) setSkills(items.filter((s) => Boolean(s.runnable_version_id)));
    }).catch(() => { if (live) setError('无法读取已发布的检查能力。'); });
    return () => { live = false; };
  }, []);
  function launch() {
    const skill = skills.find((s) => s.skill_id === skillId);
    if (disabled || !skill?.runnable_version_id || !resources.length || resources.length > BATCH_OBJECT_MAX) return;
    const key = crypto.randomUUID();
    try {
      sessionStorage.setItem(`batch-check-selection:${key}`, JSON.stringify(resources));
      router.push(`/skills/${encodeURIComponent(skill.skill_id)}/run?skill_version_id=${encodeURIComponent(skill.runnable_version_id)}&batch_selection=${key}`);
    } catch { setError('无法保存选择清单，请在能力运行页选择病历。'); }
  }
  return <div className="space-y-2 rounded-md border border-border p-3">
    <div className="flex flex-wrap items-center gap-3"><span className="text-sm">已选 {resources.length} / {BATCH_OBJECT_MAX} 份</span>
      <select aria-label="批量检查能力" value={skillId} onChange={(e) => setSkillId(e.target.value)} className="h-10 rounded-md border border-border bg-background px-3">
        <option value="">选择已发布的检查能力</option>
        {skills.map((s) => <option key={s.skill_id} value={s.skill_id}>{s.skill_name} · {s.runnable_version_number ? `第 ${s.runnable_version_number} 版` : "已发布"}</option>)}
      </select><Button disabled={disabled || !skillId || !resources.length || resources.length > BATCH_OBJECT_MAX} onClick={launch}>批量检查</Button></div>
    {disabled ? <p role="status">{unavailableReason || patientRecordNotReadyReason()}</p> : null}
    {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
  </div>;
}
