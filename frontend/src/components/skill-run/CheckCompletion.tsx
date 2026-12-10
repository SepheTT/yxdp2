import React from 'react';
import {type CheckCompletionValue} from '@/lib/check-result-completion';
import {RuntimeLimitNotice} from './RuntimeLimitNotice';
import {attentionGroups} from '@/components/result-view/resultAttention';
import {SYSTEM_ERROR_MESSAGE} from './RunFailureMessage';

const FAILURE_REPEATS = new Set([
  '部分内容没查完，请人工核对', SYSTEM_ERROR_MESSAGE.replace(/。$/, ''),
  '存在未交付原文、未完成检查或预算收尾，需人工复核', '本次没查完，已核结果保留', '部分内容没查完，已查出的问题仍保留',
]);

export function repeatsFailureNotice(text: string | null | undefined) {
  return FAILURE_REPEATS.has(text?.trim().replace(/^(?:停止原因|本次检查|检查范围)[：:]\s*/, '').replace(/。$/, '') ?? '');
}

export function CheckCompletion({value,summaryOnly=false,technical=false,showStatus=true,runFailureShown=false}: {
  value?: CheckCompletionValue;summaryOnly?:boolean;technical?:boolean;showStatus?:boolean;runFailureShown?:boolean;
}) {
  const repeatsFailure = (text: string | null | undefined) => runFailureShown && repeatsFailureNotice(text);
  const pending = value?.pending?.filter(item =>
    !(['本次检查', '检查范围'].includes(item.label) && repeatsFailure(item.reason))) ?? [];
  const attention = value?.reader_attention?.filter(item => item.text !== value.label
    && (item.group !== 'coverage' || !repeatsFailure(item.text))
    && (!summaryOnly || item.sources.some(source => ['coverage', 'runtime_limits', 'stop_reasons', 'coverage_gap'].includes(source))));
  return <section aria-label="检查完成情况" className="space-y-2 text-sm">
    <RuntimeLimitNotice technical={technical} simple={summaryOnly} value={value?.runtime_limits}
      hideMessage={!!value?.no_usable_result || repeatsFailure(value?.runtime_limits?.message) || attention?.some(item => item.sources.includes('runtime_limits'))} />
    {showStatus && <p role="status" className="font-medium">{value?.label || '检查范围待核对'}</p>}
    {attention ? attentionGroups(attention).map(group => <div key={group.title}>
      {!summaryOnly && <p>{group.title}</p>}<ul>{group.items.map(item => <li key={item.text}>{item.text}</li>)}</ul>
    </div>) : <>
    {value?.scope_note && !repeatsFailure(value.scope_note) && <p>{value.scope_note}</p>}
    {!summaryOnly&&value?.stop_reasons.filter(reason => !repeatsFailure(reason)).map((reason, i) => <p key={i}>停止原因：{reason}</p>)}
    {!summaryOnly&&!!pending.length && <div><p>没查成：</p><ul>{pending.map((item, i) =>
      <li key={i}>{item.label}：{item.reason}；下一步：{item.next_step}</li>)}</ul></div>}
    {!summaryOnly&&!!value?.manual.length && <div><p>需人工：</p><ul>{value.manual.map((item, i) =>
      <li key={i}>{item.label}：{item.reason}；下一步：{item.next_step}</li>)}</ul></div>}
    </>}
  </section>;
}
