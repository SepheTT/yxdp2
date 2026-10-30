import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';

type Field = Record<string, unknown>;
export type GeneralValues = Record<string, string | boolean>;
const selectClass = 'h-10 w-full rounded-md border border-input bg-background px-3 text-sm';

/** The existing input_schema.fields controls, shared by trial and formal entry. */
export function RunValueInput({ field, id, value, disabled, onChange }: {
  field: Field; id: string; value: string | boolean | undefined; disabled?: boolean;
  onChange: (value: string | boolean) => void;
}) {
  const type = String(field.format || field.type);
  const options = Array.isArray(field.options) ? field.options : [];
  if (type === 'boolean' || type === 'switch') return <select id={id} disabled={disabled} className={selectClass}
    value={String(value ?? false)} onChange={e => onChange(type === 'switch' ? e.target.value === 'true' : e.target.value)}>
    <option value="false">否</option><option value="true">是</option></select>;
  if (type === 'enum' || type === 'select') return <select id={id} disabled={disabled} className={selectClass}
    value={String(value ?? '')} onChange={e => onChange(e.target.value)}><option value="">请选择</option>
    {options.map(option => typeof option === 'object' ? <option key={String(option.value)} value={String(option.value)}>{option.label}</option>
      : <option key={String(option)}>{String(option)}</option>)}</select>;
  if (['number', 'date', 'datetime-local', 'text'].includes(type)) return <Input id={id} disabled={disabled}
    type={type} step={field.step as string | number | undefined} value={String(value ?? '')} onChange={e => onChange(e.target.value)} />;
  return <Textarea id={id} disabled={disabled} rows={4} value={String(value ?? '')} onChange={e => onChange(e.target.value)} />;
}

export function decisionUserFields(fields: Field[] | undefined): Field[] {
  return (fields || []).filter(field => Boolean(field.decision_input));
}

export function GeneralInputFields({ fields, values, onChange, disabled }: {
  fields: Field[]; values: GeneralValues; onChange: (key: string, value: string | boolean) => void; disabled?: boolean;
}) {
  return <div className="space-y-4">{fields.map(field => {
    const key = String(field.key);
    return <div className="space-y-2" key={key}><Label htmlFor={`run-field-${key}`}>{String(field.label || key)}{field.required ? ' *' : ''}</Label>
      <RunValueInput id={`run-field-${key}`} field={field} value={values[key]} disabled={disabled} onChange={value => onChange(key, value)} />
      {field.description ? <p className="text-xs text-muted-foreground">{String(field.description)}</p> : null}
    </div>;
  })}</div>;
}
