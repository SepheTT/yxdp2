"use client";
import { useEffect, useState } from 'react';
import { getWorkflowV2CallContract, getWorkflowV2ResourceCatalog, listSkillVersions, type WorkflowV2CallContract } from '@/lib/api';
import type { WorkflowCards } from '../../authoring/workflow-cards/workflow-card-types';

export type PublishedChoice = { skillId: string; versionId: string; name: string; version: string; publishedAt: string | null };
export const pinKey = (skillId: string, versionId: string) => `${skillId}:${versionId}`;
export function useWorkflowCatalog(cards: WorkflowCards) {
  const [choices, setChoices] = useState<PublishedChoice[]>([]);
  const [contracts, setContracts] = useState<Record<string, WorkflowV2CallContract>>({});
  const [error, setError] = useState<string | null>(null);
  const [contractError, setContractError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    let live = true; setLoading(true); setError(null);
    void (async () => {
      const catalog = await getWorkflowV2ResourceCatalog();
      const capabilities = [...new Map(catalog.capabilities.filter(c => c.callable && c.selectable !== false).map(c => [c.skill_id, c])).values()];
      const results = await Promise.allSettled(capabilities.map(c => listSkillVersions(c.skill_id)));
      const options: PublishedChoice[] = [];
      results.forEach((result, index) => {
        if (result.status !== 'fulfilled') return;
        const c = capabilities[index];
        result.value.filter(v => v.is_published).forEach(v => options.push({ skillId: c.skill_id, versionId: v.skill_version_id, name: c.display_name, version: v.version_label, publishedAt: v.published_at || null }));
      });
      if (live) { setChoices(options); if (results.some(r => r.status === 'rejected')) setError('部分能力版本暂时无法读取，请重试；已选择的版本不会替换。'); }
    })().catch(() => { if (live) setError('暂时无法读取已发布能力，请重试；原稿仍保留。'); }).finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [attempt]);
  const pins = [...new Map(cards.steps.filter(s => s.skill_ref).map(s => [pinKey(s.skill_ref!.skill_id, s.skill_ref!.skill_version_id), s.skill_ref!])).values()];
  const signature = JSON.stringify(pins);
  useEffect(() => {
    let live = true; setContracts({}); setContractError(null);
    void Promise.allSettled(pins.map(pin => getWorkflowV2CallContract(pin.skill_id, pin.skill_version_id))).then(results => {
      if (!live) return;
      const next: Record<string, WorkflowV2CallContract> = {};
      results.forEach((result, i) => { if (result.status === 'fulfilled') next[pinKey(pins[i].skill_id, pins[i].skill_version_id)] = result.value; });
      setContracts(next);
      if (results.some(r => r.status === 'rejected')) setContractError('所选版本的输入要求暂时无法读取，请重试后核对。');
    });
    return () => { live = false; };
    // signature is the exact set of selected pins; descriptions don't reload contracts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature, attempt]);
  return { choices, contracts, error: error || contractError, loading, retry: () => retry(n => n + 1) };
}
