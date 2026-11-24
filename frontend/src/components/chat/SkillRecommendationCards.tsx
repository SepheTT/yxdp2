"use client";

import React from 'react';

import { Button } from '@/components/ui/button';
import type { SkillMaterialRequirements } from '@/lib/api';
import type { AgentActivitySelection, AgentActivitySelectionCandidate } from './agentActivity';

export function SkillMaterialRequirementsSummary({ requirements }: { requirements?: SkillMaterialRequirements }) {
  if (!requirements) return <p className="text-xs text-muted-foreground">选用后查看要准备什么</p>;
  const { fields, file_constraints: constraints } = requirements;
  const formats = constraints.accepts_file_types?.join('、');
  const limits = [
    formats ? `支持 ${formats}` : '',
    constraints.max_files_per_run ? `最多 ${constraints.max_files_per_run} 份` : '',
    constraints.max_file_size_mb ? `每份不超过 ${constraints.max_file_size_mb} MB` : '',
  ].filter(Boolean);
  return <div className="space-y-1 text-xs text-muted-foreground">
    <p>{fields.length ? fields.map(field => {
      const label = field.multiple ? `${field.label}（可多份）` : field.label;
      return field.required ? `需提供${label}。` : `${label}可补充。`;
    }).join('') : constraints.requires_upload ? '需上传文件。' : '无需另备材料'}</p>
    {limits.length ? <p>{limits.join('，')}。</p> : null}
  </div>;
}

export type SkillRecommendationCardsProps = {
  selection: AgentActivitySelection; chatStatus: string; submitting: boolean;
  onSelectCapability?: (candidate: AgentActivitySelectionCandidate, visibleUserMessage: string) => void;
  onDeclineCapability?: (selectionSourceTurnId: string) => void;
};

export function SkillRecommendationCards({ selection, chatStatus, submitting, onSelectCapability, onDeclineCapability }: SkillRecommendationCardsProps) {
  if (selection.reason === 'no_match' && selection.prepareMode && !selection.candidates.length) {
    return <div className="space-y-2 rounded-md border border-faint bg-surface-raised p-3" data-testid="skill-recommendation-cards" role="status">
      <p className="text-sm font-medium">暂无可用能力</p>
      <p className="text-sm">当前没有能处理这份材料的可用能力。可从“能力”菜单选择，或联系管理员。</p>
    </div>;
  }
  if (!selection.candidates.length) return null;
  return <div className="space-y-3" data-testid="skill-recommendation-cards">
    <p className="text-sm font-medium">请选择一个能力继续</p>
    <div className="grid gap-2">
      {selection.candidates.map(candidate => <article key={`${candidate.skillId}:${candidate.skillVersionId}`} className="space-y-2 rounded-md border border-faint bg-surface-raised p-3">
        <strong className="text-sm">{candidate.name}</strong>
        <p className="text-xs text-muted-foreground">{candidate.materialRequirements?.description || candidate.description || '用途未填写'}</p>
        <SkillMaterialRequirementsSummary requirements={candidate.materialRequirements} />
        <Button type="button" variant="secondary" size="sm"
          aria-label={`${candidate.materialRequirements?.chat_prepare_supported === false ? '打开运行页' : '用这个'}：${candidate.name}`}
          disabled={chatStatus !== 'ready' || submitting || !onSelectCapability}
          onClick={() => onSelectCapability?.(candidate, `使用能力：${candidate.name}`)}>
          {candidate.materialRequirements?.chat_prepare_supported === false ? '打开运行页' : '用这个'}
        </Button>
      </article>)}
    </div>
    {selection.moreAvailable ? <p className="text-xs text-muted-foreground">更多能力可在菜单选择。</p> : null}
    <p className="text-xs text-muted-foreground">点击“用这个”后核对材料，再发送。</p>
    {selection.prepareMode || selection.candidates.some(candidate => candidate.materialRequirements)
      ? <p className="text-xs text-muted-foreground">也可从“能力”菜单选择其他能力。</p>
      : <Button type="button" variant="ghost" size="sm"
      disabled={chatStatus !== 'ready' || submitting || !onDeclineCapability || !selection.candidates[0]?.selectionSourceTurnId}
      onClick={() => onDeclineCapability?.(selection.candidates[0].selectionSourceTurnId!)}>都不用，直接处理</Button>}
  </div>;
}
