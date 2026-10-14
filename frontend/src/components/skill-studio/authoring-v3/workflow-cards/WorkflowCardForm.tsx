"use client";
import { useState } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { AnnotatedField } from '../AnnotatedField';
import { AnnotationList } from '../AnnotationList';
import type { AuthoringAnalysisState } from '../use-authoring-analysis';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import type { WorkflowCards, WorkflowCard } from '../../authoring/workflow-cards/workflow-card-types';
import { moveWorkflowCard } from '../../authoring/workflow-cards/workflow-card-model';
import { emptyCard, cardSources, selectCardVersion, contractForPin, changeCardHandling } from './workflow-form-model';
import { SourcePicker, WorkflowCardInputMapping } from './WorkflowCardInputMapping';
import { pinKey, useWorkflowCatalog } from './use-workflow-catalog';

export function WorkflowCardForm({ cards, disabled, onChange, onCreateAbility, analysis }: {
  analysis?: AuthoringAnalysisState; cards: WorkflowCards; disabled: boolean; onChange: (cards: WorkflowCards) => void; onCreateAbility?: (stepId: string) => void;
}) {
  const [selectedAnnotation, setSelectedAnnotation] = useState<string | null>(null);
  const catalog = useWorkflowCatalog(cards);
  const [handlingNotices, setHandlingNotices] = useState<Record<string, string>>({});
  function patch(id: string, changes: Partial<WorkflowCard>) { onChange({ ...cards, steps: cards.steps.map(s => s.step_id === id ? { ...s, ...changes } : s) }); }
  function prose(step: WorkflowCard, index: number, field: 'description' | 'handoff_text', label: string) {
    const title = `步骤 ${index + 1} ${field === 'description' ? '做什么' : '交出什么'}`;
    return <div className="min-w-0 space-y-2">
      <label htmlFor={`step-${step.step_id}-${field}`} className="block text-sm">{label}</label>
      <AnnotatedField field={field} editorId={`step-${step.step_id}-${field}`} title={title} required={false}
        value={step[field]} disabled={disabled} onChange={value => patch(step.step_id, { [field]: value })}
        annotations={analysis?.annotations.filter(item => item.section === 'steps' && item.step_id === step.step_id && item.field_key === field && !analysis.ignored.has(item.id)) || []}
        stale={analysis?.stale || false} selected={selectedAnnotation} onSelect={ids => {
          const id = ids[(ids.indexOf(selectedAnnotation || '') + 1) % ids.length]; setSelectedAnnotation(id);
          const entry = document.getElementById(`annotation-${id}`); entry?.scrollIntoView({ block: 'center', behavior: 'smooth' }); entry?.focus({ preventScroll: true });
        }} />
      {analysis && <AnnotationList field={field} stepId={step.step_id} targetId={`step:${step.step_id}`} value={step[field]}
        state={analysis} selected={selectedAnnotation} onSelect={setSelectedAnnotation} />}
    </div>;
  }
  return <>
    <Card className="min-w-0"><CardHeader><CardTitle className="text-base">开始时提供什么</CardTitle>
      <p className="text-sm text-muted-foreground">明确使用时填写的文字、上传的文件或对象列表，再把它们接到各步。</p></CardHeader><CardContent className="space-y-3">
      {cards.start_fields.map((f, index) => <div key={f.key} className="grid min-w-0 gap-2 rounded-md border p-3 sm:grid-cols-[minmax(0,1fr)_160px_auto]">
        <Input aria-label={`开始输入 ${index + 1} 的名称`} disabled={disabled} value={f.label} onChange={e => onChange({ ...cards, start_fields: cards.start_fields.map(item => item.key === f.key ? { ...item, label: e.target.value || '未命名输入' } : item) })} />
        <Select value={f.type} disabled={disabled} onValueChange={type => onChange({ ...cards, start_fields: cards.start_fields.map(item => item.key === f.key ? { ...item, type } : item) })}>
          <SelectTrigger aria-label={`开始输入 ${index + 1} 的内容类型`}><SelectValue /></SelectTrigger><SelectContent className="max-w-[calc(100vw-2rem)]">
            {[['text', '文字'], ['number', '数值'], ['boolean', '是或否'], ['file', '一个文件'], ['list<file>', '多个文件'], ['encounter', '住院病历'], ['list<encounter>', '病历列表']].map(([key, label]) => <SelectItem className="min-w-0 whitespace-normal break-words" key={key} value={key}>{label}</SelectItem>)}
          </SelectContent></Select>
        <Button variant="ghost" size="sm" disabled={disabled} aria-label={`删除开始输入 ${index + 1}`} onClick={() => onChange({ ...cards, start_fields: cards.start_fields.filter(item => item.key !== f.key) })}>删除</Button>
      </div>)}
      <Button variant="outline" size="sm" disabled={disabled || cards.start_fields.length >= 20} onClick={() => onChange({ ...cards, start_fields: [...cards.start_fields, { key: 'input_' + crypto.randomUUID().replace(/-/g, ''), label: '输入材料', type: 'text', required: true }] })}>添加开始输入</Button>
    </CardContent></Card>
    <Card className="min-w-0"><CardHeader><CardTitle className="text-base">处理步骤</CardTitle>
      <p className="text-sm text-muted-foreground">每一步选一个已发布能力，说明怎么处理、交出什么。</p></CardHeader><CardContent className="min-w-0 space-y-4">
      {catalog.loading && <p role="status" className="text-sm">正在读取已发布能力…</p>}
      {catalog.error && <div role="alert" className="space-y-2 text-sm"><p>{catalog.error}</p><Button variant="outline" size="sm" onClick={catalog.retry}>重新读取能力</Button></div>}
      {cards.steps.map((step, index) => {
        const key = step.skill_ref ? pinKey(step.skill_ref.skill_id, step.skill_ref.skill_version_id) : 'none';
        const selected = catalog.choices.find(c => pinKey(c.skillId, c.versionId) === key);
        const rawContract = catalog.contracts[key];
        const contract = contractForPin(step, rawContract);
        const ownSources = (contract?.output_fields || []).map((f, i) => ({ label: f.user_label || '交付结果 ' + (i + 1), source: { scope: 'step' as const, step_id: step.step_id, output_key: f.key, path: [] } }));
        const upstream = cardSources(cards, index, false);
        return <section key={step.step_id} id={`step-${step.step_id}`} aria-label={`步骤 ${index + 1}`} className="min-w-0 space-y-3 rounded-md border p-4">
          <div id={`annotations-step:${step.step_id}`} className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-sm font-medium">步骤 {index + 1}</h3><div className="flex flex-wrap gap-1">
            <Button size="sm" variant="ghost" disabled={disabled || index === 0} aria-label={`步骤 ${index + 1} 上移`} onClick={() => onChange(moveWorkflowCard(cards, step.step_id, index - 1))}>上移</Button>
            <Button size="sm" variant="ghost" disabled={disabled || index === cards.steps.length - 1} aria-label={`步骤 ${index + 1} 下移`} onClick={() => onChange(moveWorkflowCard(cards, step.step_id, index + 1))}>下移</Button>
            <Button size="sm" variant="ghost" disabled={disabled} aria-label={`删除步骤 ${index + 1}`} onClick={() => onChange({ ...cards, steps: cards.steps.filter(s => s.step_id !== step.step_id) })}>删除</Button>
          </div></div>
          {prose(step, index, 'description', '这一步做什么')}
          <div className="min-w-0 space-y-2"><label htmlFor={`step-${step.step_id}-skill`} className="text-sm">用哪个已发布能力</label>
            <Select value={key} disabled={disabled || catalog.loading} onValueChange={value => {
              const choice = catalog.choices.find(c => pinKey(c.skillId, c.versionId) === value);
              patch(step.step_id, choice ? selectCardVersion(step, { skill_id: choice.skillId, skill_version_id: choice.versionId }) : { skill_ref: null, inputs: {}, handoff: [] });
            }}><SelectTrigger id={`step-${step.step_id}-skill`} aria-label={`步骤 ${index + 1} 的能力`} className="min-w-0"><SelectValue /></SelectTrigger><SelectContent className="max-w-[calc(100vw-2rem)]">
              <SelectItem className="min-w-0 whitespace-normal break-words" value="none">还没有对应能力</SelectItem>
              {step.skill_ref && !selected && <SelectItem className="min-w-0 whitespace-normal break-words" value={key}>原选版本 · {contract?.display_name || '正在核对可用性'}</SelectItem>}
              {catalog.choices.map(c => <SelectItem className="min-w-0 whitespace-normal break-words" key={pinKey(c.skillId, c.versionId)} value={pinKey(c.skillId, c.versionId)}>
                {c.name} · {c.version} · {c.publishedAt ? new Date(c.publishedAt).toLocaleString('zh-CN') + ' 发布' : '发布时间未记录'}
              </SelectItem>)}
            </SelectContent></Select>
          </div>
          {onCreateAbility && <div className="flex flex-wrap items-center gap-3"><Button variant="outline" size="sm" disabled={disabled} aria-label={`为步骤 ${index + 1} 新建一个能力`} onClick={() => onCreateAbility(step.step_id)}>新建一个能力</Button>
            <p className="text-xs text-muted-foreground">带着这一步的描述去创建，发布后返回；其他步骤的版本保持原选择。</p></div>}
          {step.skill_ref && !contract && <p role="status" className="text-xs text-muted-foreground">{rawContract ? '这个版本当前不能调用，请换一个已发布版本。' : '正在核对所选版本的输入要求…'}</p>}
          <div className="space-y-2"><label htmlFor={`step-${step.step_id}-handling`} className="text-sm">怎么处理</label>
            <Select value={step.handling || 'none'} disabled={disabled} onValueChange={value => {
              const result = changeCardHandling(cards, step.step_id, value === 'none' ? null : value as 'each' | 'all', Object.values(catalog.contracts));
              setHandlingNotices(n => ({ ...n, [step.step_id]: result.cleared.length
                ? `切换处理方式后，以下接线因结构变化已清空：${result.cleared.join('、')}。仍需使用的请重新选择来源；其他合法接线已保留。`
                : '处理方式已切换，原有合法接线已保留。' }));
              onChange(result.cards);
            }}>
              <SelectTrigger id={`step-${step.step_id}-handling`} aria-label={`步骤 ${index + 1} 的处理方式`}><SelectValue /></SelectTrigger><SelectContent className="max-w-[calc(100vw-2rem)]">
                <SelectItem className="min-w-0 whitespace-normal break-words" value="none">请选择处理方式</SelectItem><SelectItem className="min-w-0 whitespace-normal break-words" value="each">逐个处理</SelectItem><SelectItem className="min-w-0 whitespace-normal break-words" value="all">整体处理</SelectItem>
              </SelectContent></Select>
          </div>
          {handlingNotices[step.step_id] && <p role="status" className="text-sm text-muted-foreground">{handlingNotices[step.step_id]}</p>}
          {step.handling === 'each' && <SourcePicker id={`step-${step.step_id}-items_source`} label={`步骤 ${index + 1} 的对象列表`} value={step.items_source} sources={upstream} disabled={disabled} onChange={items_source => patch(step.step_id, { items_source })} />}
          <details className="min-w-0 text-sm"><summary className="cursor-pointer text-muted-foreground">整合多个上游结果（选填）</summary><div className="mt-3 space-y-3">
            {step.collect_sources.map((item, i) => <div key={item.key} className="space-y-2">
              <SourcePicker label={`步骤 ${index + 1} 的整合来源 ${i + 1}`} value={item.source} sources={upstream.filter(s => s.source.scope === 'step')} disabled={disabled} onChange={source => patch(step.step_id, { collect_sources: source ? step.collect_sources.map(c => c.key === item.key ? { ...c, source } : c) : step.collect_sources.filter(c => c.key !== item.key) })} />
              <Button variant="ghost" size="sm" disabled={disabled} onClick={() => patch(step.step_id, { collect_sources: step.collect_sources.filter(c => c.key !== item.key) })}>移除整合来源 {i + 1}</Button>
            </div>)}
            <Button variant="outline" size="sm" disabled={disabled || step.collect_sources.length >= 10 || !upstream.some(s => s.source.scope === 'step')} onClick={() => {
              const first = upstream.find(s => s.source.scope === 'step')!;
              patch(step.step_id, { collect_sources: [...step.collect_sources, { key: 'source_' + crypto.randomUUID().replace(/-/g, ''), source: first.source }] });
            }}>添加整合来源</Button>
          </div></details>
          {contract && <WorkflowCardInputMapping card={step} index={index} contract={contract} sources={cardSources(cards, index)} disabled={disabled} onChange={changes => patch(step.step_id, changes)} />}
          {prose(step, index, 'handoff_text', index === cards.steps.length - 1 ? '最后输出什么' : '交给下一步什么')}
          {contract && <SourcePicker id={`step-${step.step_id}-handoff`} label={`步骤 ${index + 1} 实际交出的结果`} value={step.handoff[0]?.source || null} sources={ownSources} disabled={disabled}
            onChange={source => patch(step.step_id, { handoff: source ? [{ key: 'result', label: ownSources.find(s => s.source.output_key === source.output_key)?.label || '交付结果', source }, ...step.handoff.slice(1)] : [] })} />}
        </section>;
      })}
      <Button variant="outline" disabled={disabled || cards.steps.length >= 20} onClick={() => onChange({ ...cards, steps: [...cards.steps, emptyCard('step_' + crypto.randomUUID().replace(/-/g, ''))] })}>添加步骤</Button>
    </CardContent></Card>
    <Card className="min-w-0"><CardHeader><CardTitle className="text-base">最终交付</CardTitle><p className="text-sm text-muted-foreground">不另选时，使用最后一步明确交出的结果。</p></CardHeader><CardContent>
      <SourcePicker id="workflow-output-primary" label="最终主要结果" value={cards.output_fields.find(f => f.primary)?.source || null} sources={cardSources(cards, cards.steps.length, false)} disabled={disabled}
        onChange={source => onChange({ ...cards, output_fields: source ? [{ key: 'result', label: '最终结果', source, primary: true, nullable: false }, ...cards.output_fields.filter(f => !f.primary && f.key !== 'result')] : cards.output_fields.filter(f => !f.primary) })} />
    </CardContent></Card>
  </>;
}
