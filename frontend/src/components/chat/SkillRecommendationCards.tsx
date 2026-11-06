"use client";

import React from 'react';

import { Button } from '@/components/ui/button';
import { CATEGORY_OPTIONS } from '@/lib/capability-library-presenter';
import type { SkillMaterialRequirements } from '@/lib/api';
import type { AgentActivitySelection, AgentActivitySelectionCandidate } from './agentActivity';

export const skillRecommendationCategory = (category?: string) =>
  CATEGORY_OPTIONS.find(option => option.value === category && option.value !== 'all')?.label || '其他';

export function SkillMaterialRequirementsSummary({ requirements }: { requirements?: SkillMaterialRequirements }) {
  if (!requirements) return <p className="text-xs text-muted-foreground">材料要求：选择后读取</p>;
  const constraints = requirements.file_constraints;
  const types: Record<string, string> = { text: '文字', number: '数值', boolean: '选项', enum: '选项', file: '文件', 'list<file>': '文件', encounter: '病历', 'list<encounter>': '病历' };
  return <div className="space-y-1 text-xs text-muted-foreground">
    <p>材料要求：{requirements.fields.length ? requirements.fields.map((field, i) => <span key={i}>{i ? '；' : ''}{field.label}（{types[field.type] || '输入项'}{field.multiple ? '，可多份' : ''}，{field.required ? '必填' : '选填'}）</span>) : '无需额外材料'}</p>
    {constraints.accepts_file_types?.length ? <p>文件格式：{constraints.accepts_file_types.join('、')}{constraints.max_files_per_run ? `；最多 ${constraints.max_files_per_run} 个` : ''}{constraints.max_file_size_mb ? `；每个不超过 ${constraints.max_file_size_mb} MB` : ''}</p> : null}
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
      <p className="text-sm font-medium">暂无可用技能</p>
      <p className="text-sm">当前没有能处理这份材料的可用技能（或你还没有可用技能）。可从“技能”菜单选择，或联系管理员安装。</p>
    </div>;
  }
  if (!selection.candidates.length) return null;
  return <div className="space-y-3" data-testid="skill-recommendation-cards">
    <p className="text-sm font-medium">请选择一个能力继续</p>
    <div className="grid gap-2">
      {selection.candidates.map(candidate => <article key={`${candidate.skillId}:${candidate.skillVersionId}`} className="space-y-2 rounded-md border border-faint bg-surface-raised p-3">
        <div className="flex items-start justify-between gap-2"><strong className="text-sm">{candidate.name}</strong><span className="text-xs text-muted-foreground">{skillRecommendationCategory(candidate.materialRequirements?.category || candidate.category)}</span></div>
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
    {selection.moreAvailable ? <p className="text-xs text-muted-foreground">更多技能可在菜单选择。</p> : null}
    <p className="text-xs text-muted-foreground">点击“用这个”后核对材料，再发送。</p>
    {selection.prepareMode || selection.candidates.some(candidate => candidate.materialRequirements)
      ? <p className="text-xs text-muted-foreground">也可从“技能”菜单选择其他技能。</p>
      : <Button type="button" variant="ghost" size="sm"
      disabled={chatStatus !== 'ready' || submitting || !onDeclineCapability || !selection.candidates[0]?.selectionSourceTurnId}
      onClick={() => onDeclineCapability?.(selection.candidates[0].selectionSourceTurnId!)}>都不用，直接处理</Button>}
  </div>;
}
