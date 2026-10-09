"use client";
import { useEffect, useState } from 'react';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import type { WorkflowV2CallContract } from '@/lib/api';
import type { CardValueRef, WorkflowCard } from '../../authoring/workflow-cards/workflow-card-types';
import type { SourceChoice } from './workflow-form-model';

const identity = (source: CardValueRef) => JSON.stringify({ ...source, path: [] });
export function SourcePicker({ label, value, sources, disabled, onChange, id }: {
  label: string; value: CardValueRef | null; sources: SourceChoice[]; disabled: boolean; id?: string; onChange: (value: CardValueRef | null) => void;
}) {
  const [pathText, setPathText] = useState(value?.path.join('.') || '');
  const pathSignature = JSON.stringify(value);
  useEffect(() => { setPathText(value?.path.join('.') || ''); }, [pathSignature]);
  const validPath = !pathText || pathText.split('.').every(p => /^[A-Za-z][A-Za-z0-9_]*$|^\d+$/.test(p));
  const found = value && sources.find(s => identity(s.source) === identity(value));
  return <div className="min-w-0 space-y-2"><label htmlFor={id} className="block text-sm">{label}</label>
    <Select value={found ? identity(found.source) : value ? 'unavailable' : 'none'} disabled={disabled}
      onValueChange={v => onChange(v === 'none' ? null : sources.find(s => identity(s.source) === v)?.source || null)}>
      <SelectTrigger id={id} aria-label={label} className="min-w-0"><SelectValue /></SelectTrigger><SelectContent className="max-w-[calc(100vw-2rem)]">
        <SelectItem className="min-w-0 whitespace-normal break-words" value="none">请选择来源</SelectItem>
        {value && !found && <SelectItem className="min-w-0 whitespace-normal break-words" value="unavailable" disabled>原来源已不可用，请重新选择</SelectItem>}
        {sources.map(s => <SelectItem className="min-w-0 whitespace-normal break-words" key={identity(s.source)} value={identity(s.source)}>{s.label}</SelectItem>)}
      </SelectContent></Select>
    {value && <label className="block text-xs text-muted-foreground">具体字段（选填，用点分隔；数字表示第几项，从 0 起）
      <Input aria-label={`${label}的具体字段`} className="mt-1 min-w-0" disabled={disabled} value={pathText} aria-invalid={!validPath}
        onBlur={() => { if (!validPath) setPathText(value.path.join('.')); }} onChange={event => {
          const text = event.target.value; setPathText(text);
          if (!text || text.split('.').every(p => /^[A-Za-z][A-Za-z0-9_]*$|^\d+$/.test(p)))
            onChange({ ...value, path: text ? text.split('.').map(p => /^\d+$/.test(p) ? Number(p) : p) : [] });
        }} />{!validPath && <span role="status">字段还未填写完整，暂未采用；离开后保留原选择。</span>}</label>}
  </div>;
}
export function WorkflowCardInputMapping({ card, contract, sources, disabled, index, onChange }: {
  card: WorkflowCard; contract: WorkflowV2CallContract; sources: SourceChoice[]; disabled: boolean; index: number; onChange: (patch: Partial<WorkflowCard>) => void;
}) {
  return <div className="min-w-0 space-y-3 rounded-md bg-secondary p-3">
    <p className="text-sm font-medium">这个能力需要的输入</p>
    {!contract.input_fields?.length && <p className="text-xs text-muted-foreground">这个版本不要求填写输入。</p>}
    {contract.input_fields?.map((f, i) => {
      const binding = card.inputs[f.key];
      const label = `步骤 ${index + 1} · ${f.label || '输入 ' + (i + 1)}${f.required ? '（必填）' : '（选填）'}`;
      return <div key={f.key} className="min-w-0 space-y-2">
        <SourcePicker label={label} id={`step-${card.step_id}-input-${f.key}`} value={binding?.source || null} sources={sources} disabled={disabled}
          onChange={source => { const inputs = { ...card.inputs }; if (source) inputs[f.key] = { source, encoding: binding?.encoding || 'native', transform: binding?.transform }; else delete inputs[f.key]; onChange({ inputs }); }} />
        {binding && <Select value={binding.transform === 'read_file_text' ? 'read_file_text' : binding.encoding} disabled={disabled}
          onValueChange={v => onChange({ inputs: { ...card.inputs, [f.key]: { ...binding, encoding: v === 'json_text' ? 'json_text' : 'native', transform: v === 'read_file_text' ? 'read_file_text' : null } } })}>
          <SelectTrigger aria-label={`${label}的交接方式`} className="min-w-0"><SelectValue /></SelectTrigger><SelectContent className="max-w-[calc(100vw-2rem)]">
            <SelectItem className="min-w-0 whitespace-normal break-words" value="native">直接交接</SelectItem><SelectItem className="min-w-0 whitespace-normal break-words" value="json_text">把数据写成 JSON 文本</SelectItem><SelectItem className="min-w-0 whitespace-normal break-words" value="read_file_text">读取文件里的文字</SelectItem>
          </SelectContent></Select>}
      </div>;
    })}
  </div>;
}
