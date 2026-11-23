import React from 'react';
import {type CheckCompletionValue} from '@/lib/check-result-completion';
import {RuntimeLimitNotice} from './RuntimeLimitNotice';

export function CheckCompletion({value,summaryOnly=false,technical=false}: {value?: CheckCompletionValue;summaryOnly?:boolean;technical?:boolean}) {
  return <section aria-label="检查完成情况" className="space-y-2 text-sm">
    <RuntimeLimitNotice technical={technical} simple={summaryOnly} value={value?.runtime_limits} />
    <p role="status" className="font-medium">{value?.label || '检查范围待核对'}</p>
    {value?.scope_note && <p>{value.scope_note}</p>}
    {!summaryOnly&&value?.stop_reasons.map((reason, i) => <p key={i}>停止原因：{reason}</p>)}
    {!summaryOnly&&!!value?.pending.length && <div><p>没查成：</p><ul>{value.pending.map((item, i) =>
      <li key={i}>{item.label}：{item.reason}；下一步：{item.next_step}</li>)}</ul></div>}
    {!summaryOnly&&!!value?.manual.length && <div><p>待人工核对：</p><ul>{value.manual.map((item, i) =>
      <li key={i}>{item.label}：{item.reason}；下一步：{item.next_step}</li>)}</ul></div>}
  </section>;
}
