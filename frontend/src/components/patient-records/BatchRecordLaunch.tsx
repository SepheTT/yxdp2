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
  const selectedVersions = resources.map(r => r.version_id).join('|');
  const [checkedVersions, setCheckedVersions] = useState<string | null>(null);
  const checking = checkedVersions !== selectedVersions;
  useEffect(() => {
    let live = true;
    setError('');
    void listSkills({ status: 'published', encounter_input: true, include_run_summary: true, record_version_ids: resources.map(r => r.version_id) }).then((items) => {
      if (!live) return;
      const choices = items.filter(item => Boolean(item.runnable_version_id));
      setSkills(choices);
      setSkillId(current => choices.some(item => item.skill_id === current) ? current : '');
    }).catch(() => { if (live) setError('无法读取已发布的能力。'); })
      .finally(() => { if (live) setCheckedVersions(selectedVersions); });
    return () => { live = false; };
  }, [selectedVersions]);
  const selectedSkill = skills.find(skill => skill.skill_id === skillId);
  const blocked = resources.length > 0 && selectedSkill?.run_available === false;
  const notice = error || (checking ? '正在核对可运行能力…'
    : disabled ? (unavailableReason || patientRecordNotReadyReason())
    : blocked ? selectedSkill?.run_block_message || '所选病历暂不能运行这个能力'
    : !resources.length ? '勾选病历后核对运行条件' : '');
  function launch() {
    const skill = skills.find((s) => s.skill_id === skillId);
    if (disabled || checking || !skill?.runnable_version_id || skill.run_available === false || !resources.length || resources.length > BATCH_OBJECT_MAX) return;
    const key = crypto.randomUUID();
    try {
      sessionStorage.setItem(`batch-check-selection:${key}`, JSON.stringify(resources));
      router.push(`/skills/${encodeURIComponent(skill.skill_id)}/run?skill_version_id=${encodeURIComponent(skill.runnable_version_id)}&batch_selection=${key}`);
    } catch { setError('无法保存选择清单，请在能力运行页选择病历。'); }
  }
  return <div className="space-y-2 rounded-md border border-border p-3">
    <div className="flex items-center gap-3"><span className="text-sm">已选 {resources.length} / {BATCH_OBJECT_MAX} 份</span>
      <select aria-label="选择已发布的能力" value={skillId} onChange={(e) => setSkillId(e.target.value)} className="h-10 min-w-0 max-w-[36rem] flex-1 rounded-md border border-border bg-background px-3">
        <option value="">选择已发布的能力</option>
        {skills.map((s) => <option key={s.skill_id} value={s.skill_id} disabled={resources.length > 0 && s.run_available === false}>{s.skill_name}{resources.length > 0 && s.run_available === false ? "（暂不可用）" : ""} · {s.runnable_version_number ? `第 ${s.runnable_version_number} 版` : "已发布"}</option>)}
      </select><Button disabled={disabled || checking || Boolean(error) || !selectedSkill || blocked || !resources.length || resources.length > BATCH_OBJECT_MAX} onClick={launch}>批量检查</Button></div>
    <p role={error ? "alert" : "status"} className="h-6 overflow-hidden text-ellipsis whitespace-nowrap text-sm text-muted-foreground" title={notice}>{notice}</p>
  </div>;
}
