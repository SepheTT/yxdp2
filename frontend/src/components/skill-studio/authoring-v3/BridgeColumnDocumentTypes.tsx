import {Button} from '@/components/ui/button';
import type {AuthoringBridge} from '@/lib/api';

type Scope = Pick<AuthoringBridge, 'narrative_scope'|'sources'>;

function scopeForSource(data: Scope, sourceId: string|null) {
  const source = data.sources.find(item=>item.id===sourceId);
  const defaults = data.narrative_scope?.document_types ?? [];
  const pdfOptions = data.narrative_scope?.pdf_document_types ?? [];
  const isPdf = source?.source_kind==='pdf';
  return {source, defaults, pdfOptions, options:isPdf ? pdfOptions : defaults, isPdf};
}

export function bridgeColumnDocumentTypeError(data: Scope, sourceId: string|null, value?: string[]) {
  if (value === undefined) return null;
  if (!value.length) return '请选择至少一种文书，或使用默认范围。';
  const {options} = scopeForSource(data, sourceId);
  const unavailable = value.filter(kind=>!options.includes(kind));
  return unavailable.length ? `当前来源无法提供${unavailable.join('、')}的正文，请调整文书选择。` : null;
}

export function BridgeColumnDocumentTypes({data, sourceId, value, onChange, disabled}: {
  data: Scope;
  sourceId: string|null;
  value?: string[];
  onChange: (value: string[]|undefined)=>void;
  disabled?: boolean;
}) {
  const {source, defaults, pdfOptions, options, isPdf} = scopeForSource(data, sourceId);
  if (!source && value === undefined) return <p className="bl-help-text">选定检查记录后，可以为这个栏目选择文书。</p>;
  const selected = value ?? options.filter(kind=>defaults.includes(kind));
  const unavailable = selected.filter(kind=>!options.includes(kind));
  const pdfOnly = pdfOptions.filter(kind=>!defaults.includes(kind));
  return <fieldset disabled={disabled}>
    <legend>使用哪些文书</legend>
    {value === undefined && <p className="bl-help-text">当前使用默认范围，调整勾选可为此栏目单独选择文书。</p>}
    {!!source && !isPdf && pdfOnly.length>0 && <p className="bl-help-text">院内系统导入的病历目前没有独立的{pdfOnly.join('、')}正文可选。</p>}
    {isPdf && !options.length && <p className="bl-help-text">当前还不能为上传病历单独选择文书。</p>}
    {options.map(kind=><label className="bl-check" key={kind}>
      <input type="checkbox" checked={selected.includes(kind)} onChange={event=>onChange(event.target.checked
        ? [...selected, kind] : selected.filter(item=>item!==kind))}/>{kind}
    </label>)}
    {unavailable.map(kind=><label className="bl-check" key={kind}>
      <input type="checkbox" checked onChange={()=>onChange(selected.filter(item=>item!==kind))}/>{kind}（当前来源不可用）
    </label>)}
    {value !== undefined && <Button type="button" variant="ghost" disabled={disabled} onClick={()=>onChange(undefined)}>使用默认范围</Button>}
  </fieldset>;
}
