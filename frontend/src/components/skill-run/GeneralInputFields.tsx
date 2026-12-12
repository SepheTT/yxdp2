import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import type { ReactNode } from 'react';

type Field = Record<string, unknown>;
export type GeneralValues = Record<string, string | boolean>;
const selectClass = 'h-10 w-full rounded-md border border-input bg-background px-3 text-sm';

/** A pasted name list: kept whole (no native cut-off), with its length and limit beside it. */
export function NameListInput({ id, max, value, disabled, onChange, describedBy }: {
  id: string; max: number; value: string; disabled?: boolean; onChange: (value: string) => void; describedBy?: string;
}) {
  const over = value.length > max;
  return <div className="space-y-1">
    <Textarea id={id} rows={8} disabled={disabled} aria-describedby={[describedBy, `${id}-count`].filter(Boolean).join(' ')}
      aria-invalid={over || undefined} placeholder="一行一项，可直接整段粘贴" value={value} onChange={e => onChange(e.target.value)} />
    <p id={`${id}-count`} className={over ? 'text-xs text-danger-fg' : 'text-xs text-muted-foreground'}>
      {over ? `超过 ${max} 字（现在 ${value.length} 字），请删减后再开始` : `${value.length} / ${max} 字`}</p>
  </div>;
}

/** The existing input_schema.fields controls, shared by trial and formal entry. */
export function RunValueInput({ field, id, value, disabled, onChange }: {
  field: Field; id: string; value: string | boolean | undefined; disabled?: boolean;
  onChange: (value: string | boolean) => void;
}) {
  const type = String(field.format || field.type);
  const options = Array.isArray(field.options) ? field.options : [];
  if (field.name_list === true && typeof field.maxLength === 'number') return <NameListInput id={id} disabled={disabled}
    max={field.maxLength} value={String(value ?? '')} onChange={onChange} />;
  if (type === 'boolean' || type === 'switch') return <select id={id} disabled={disabled} className={selectClass}
    value={String(value ?? false)} onChange={e => onChange(type === 'switch' ? e.target.value === 'true' : e.target.value)}>
    <option value="false">否</option><option value="true">是</option></select>;
  if (type === 'enum' || type === 'select') return <select id={id} disabled={disabled} className={selectClass}
    value={String(value ?? '')} onChange={e => onChange(e.target.value)}><option value="">请选择</option>
    {options.map(option => typeof option === 'object' ? <option key={String(option.value)} value={String(option.value)}>{option.label}</option>
      : <option key={String(option)}>{String(option)}</option>)}</select>;
  if (['number', 'date', 'datetime-local', 'text'].includes(type)) return <Input id={id} disabled={disabled}
    type={type} maxLength={field.maxLength as number | undefined} step={field.step as string | number | undefined} value={String(value ?? '')} onChange={e => onChange(e.target.value)} />;
  return <Textarea id={id} disabled={disabled} rows={4} value={String(value ?? '')} onChange={e => onChange(e.target.value)} />;
}

export function decisionUserFields(fields: Field[] | undefined): Field[] {
  return (fields || []).filter(field => Boolean(field.decision_input));
}

/** Only the package's explicit UI metadata decides which fields are costs. */
export function RunInputSections<T extends { ui_section?: unknown }>({ fields, renderField, enabled = true }: {
  fields: T[]; renderField: (field: T) => ReactNode; enabled?: boolean;
}) {
  if (!enabled) return <>{fields.map(renderField)}</>;
  const costs = fields.filter(field => field.ui_section === 'costs');
  return <div className="space-y-4">
    <section aria-label="先填本次评价" className="space-y-4"><h3 className="text-sm font-medium">先填本次评价</h3>
      {fields.filter(field => field.ui_section !== 'costs').map(renderField)}</section>
    {!!costs.length && <><p className="text-sm text-muted-foreground">不填费用可先查看其他章节，暂不形成完整总分。</p>
      <details className="space-y-4"><summary className="cursor-pointer text-sm font-medium">费用比较（可选）</summary>
        <p className="text-xs text-muted-foreground">请统一比较周期和单位，并按本次评价范围填写费用。</p>{costs.map(renderField)}</details></>}
  </div>;
}

export function GeneralInputFields({ fields, values, onChange, disabled }: {
  fields: Field[]; values: GeneralValues; onChange: (key: string, value: string | boolean) => void; disabled?: boolean;
}) {
  return <div className="space-y-4"><RunInputSections fields={fields} enabled={decisionUserFields(fields).length > 0} renderField={field => {
    const key = String(field.key);
    return <div className="space-y-2" key={key}><Label htmlFor={`run-field-${key}`}>{String(field.label || key)}{field.required ? ' *' : ''}</Label>
      <RunValueInput id={`run-field-${key}`} field={field} value={values[key]} disabled={disabled} onChange={value => onChange(key, value)} />
      {field.description ? <p className="text-xs text-muted-foreground">{String(field.description)}</p> : null}
    </div>;
  }} /></div>;
}
