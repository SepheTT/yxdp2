"use client";

import { Checkbox } from "@/components/ui/checkbox";
import type { ContentDeployment, ContentDeploymentRemoval } from "@/lib/api";

export function unresolvedRemovalBlockers(item: ContentDeploymentRemoval, replacements: Record<string, string>) {
  const replacedIds = new Set(Object.values(replacements));
  return item.blockers.filter(blocker => blocker.code !== "managed_asset_in_use_by_unmanaged_consumer" ||
    !blocker.consumer_skill_ids?.length || !blocker.consumer_skill_ids.every(id => replacedIds.has(id)));
}

export function ContentTargetDecisions({ deployment, confirmedRemovals, retainedRemovals, replacements, disabled,
  onConfirmedRemovalsChange, onRetainedRemovalsChange, onReplacementsChange }: {
  deployment: ContentDeployment;
  confirmedRemovals: string[];
  retainedRemovals: string[];
  replacements: Record<string, string>;
  disabled: boolean;
  onConfirmedRemovalsChange: (keys: string[]) => void;
  onRetainedRemovalsChange: (keys: string[]) => void;
  onReplacementsChange: (value: Record<string, string>) => void;
}) {
  return <div className="space-y-4">
    {Boolean(deployment.removals?.length) && <section className="space-y-3 rounded-md border border-amber-500/35 p-4">
      <h3 className="text-sm font-medium">新包移除的在管能力和资料</h3>
      <p className="text-xs text-muted-foreground">这些内容不在新包里，请逐项决定。能力会归档；资料可下线或保留为普通资料，保留后仍可检索和问答。复用的本机资料自动保留；历史运行记录会保留。</p>
      {deployment.removals?.map(item => <div key={item.asset_key} className="space-y-1">
        <label className="flex items-start gap-3 text-sm">
          <Checkbox aria-label={`确认下线 ${item.label}`} disabled={disabled || item.retain_by_default || unresolvedRemovalBlockers(item, replacements).length > 0}
            checked={!item.retain_by_default && confirmedRemovals.includes(item.asset_key)} onCheckedChange={checked => {
              onConfirmedRemovalsChange(checked ? [...confirmedRemovals, item.asset_key] : confirmedRemovals.filter(key => key !== item.asset_key));
              if (checked) onRetainedRemovalsChange(retainedRemovals.filter(key => key !== item.asset_key));
            }} />
          <span>{item.label}<span className="ml-2 text-xs text-muted-foreground">{item.asset_key}</span></span>
        </label>
        {item.asset_type === "knowledge" && <label className="flex items-start gap-3 text-sm">
          <Checkbox aria-label={`保留资料 ${item.label}`} disabled={disabled || item.retain_by_default || unresolvedRemovalBlockers(item, replacements).length > 0}
            checked={Boolean(item.retain_by_default) || retainedRemovals.includes(item.asset_key)} onCheckedChange={checked => {
              onRetainedRemovalsChange(checked ? [...retainedRemovals, item.asset_key] : retainedRemovals.filter(key => key !== item.asset_key));
              if (checked) onConfirmedRemovalsChange(confirmedRemovals.filter(key => key !== item.asset_key));
            }} />
          <span>保留资料{item.retain_by_default ? "（复用的本机资料，自动保留）" : "（脱离发布管理，仍可检索和问答）"}</span>
        </label>}
        {unresolvedRemovalBlockers(item, replacements).map(blocker => <p key={blocker.code} className="text-xs text-destructive">{blocker.detail}</p>)}
      </div>)}
    </section>}
    <section className="space-y-3 rounded-md border border-border p-4">
      <h3 className="text-sm font-medium">可选：让新能力取代本机已有能力</h3>
      <p className="text-xs text-muted-foreground">不选就保留各自入口。选择后，旧能力会归档并指向新能力。旧运行记录和“对话自动选用”设置不会复制；请核对新版本开关，未开启时需重新开启。</p>
      {deployment.items.filter(item => ["skill", "workflow"].includes(item.asset_type)).map(item =>
        <label key={item.asset_key} className="block space-y-1 text-sm">
          <span>{item.asset_key} 取代</span>
          <select aria-label={`${item.asset_key} 取代`} className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
            disabled={disabled} value={replacements[item.asset_key] || ""} onChange={event => {
              const next = { ...replacements };
              if (event.target.value) next[item.asset_key] = event.target.value;
              else delete next[item.asset_key];
              onReplacementsChange(next);
            }}>
            <option value="">不取代本机能力</option>
            {(deployment.replacement_candidates || []).filter(candidate => candidate.asset_type === item.asset_type).map(candidate =>
              <option key={candidate.skill_id} value={candidate.skill_id}
                disabled={Object.entries(replacements).some(([key, id]) => key !== item.asset_key && id === candidate.skill_id)}>
                {candidate.label}（{candidate.status === "draft" ? "草稿" : "已发布"} · {candidate.skill_id.slice(0, 8)}）
              </option>)}
          </select>
        </label>)}
    </section>
  </div>;
}
