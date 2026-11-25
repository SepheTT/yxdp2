import React from 'react';
import type {RuntimeLimitVisibility} from '@/lib/runtime-limit-visibility';

const sources: Record<string, string> = {platform_default: '平台规则', skill_declared: '技能声明',
  frozen: '本次运行冻结值', environment: '运行配置', model_registry: '模型容量', unknown: '未知'};
const units: Record<string, string> = {tokens: 'token', chars: '字', utf8_bytes: 'UTF-8 字节',
  seconds: '秒', calls: '次', objects: '对象', rows: '行', units: '单元', files: '文件'};
const effects: Record<string, string> = {continued: '已补齐', incomplete: '未完成',
  complete_before_stop: '全部交齐后收尾', unknown: '覆盖范围待核对', quote_preview: '引文节选'};
const number = (value: number | null | undefined) => value == null ? '未知' : String(value);

export function RuntimeLimitNotice({value,simple=false, technical=false, hideMessage=false}: {
  value?: RuntimeLimitVisibility;simple?:boolean;technical?:boolean;hideMessage?:boolean;
}) {
  try {
    return renderNotice(value,simple,technical,hideMessage);
  } catch (error) {
    console.warn('runtime_limits_error', {code: 'runtime_limit_notice_failed',
      exception_type: error instanceof Error ? error.constructor.name : 'Error'});
    return null;
  }
}

function renderNotice(value?: RuntimeLimitVisibility,simple=false,technical=false,hideMessage=false) {
  const message = hideMessage ? null : value?.message;
  const showDetails = !simple && technical && !!value?.hits?.length;
  if (!value || (!message && !value.info_messages?.length && !showDetails)) return null;
  return <div className="space-y-2">
    {value.info_messages?.map(text => <p key={text} role="status" className="text-sm text-muted-foreground">{text}</p>)}
    {(message || showDetails) ? <section aria-label="运行限额说明" className="space-y-2 rounded-lg border border-warning-border bg-warning-bg p-3 text-sm">
    {message && <p role="status">{message}</p>}
    {showDetails&&<details><summary className="cursor-pointer text-xs">限额技术详情</summary>
      {renderLimitDetails(value)}
    </details>}
  </section> : null}
  </div>;
}

export function RuntimeLimitDetails({value}: {value: RuntimeLimitVisibility}) {
  try {
    return renderLimitDetails(value);
  } catch (error) {
    console.warn('runtime_limits_error', {code: 'runtime_limit_notice_failed',
      exception_type: error instanceof Error ? error.constructor.name : 'Error'});
    return null;
  }
}

function renderLimitDetails(value: RuntimeLimitVisibility) {
  return <>{value.hits?.map((entry, index) => <div key={index} className="mt-3 space-y-1 break-words text-xs">
        <p>{entry.limit_key} · {entry.code} · {entry.phase} · {effects[entry.effect]}</p>
        <p>实际上限：{number(entry.effective_value)} {units[entry.unit] || entry.unit}；已用：{number(entry.used)}；下一次申请：{number(entry.attempted)}；收尾预留：{number(entry.reserved)}</p>
        <p>数值来源：{sources[entry.source] || '未知'}；原始来源：{sources[entry.origin] || '未知'}；计量：{entry.measurement}</p>
        <p>归属：{JSON.stringify(entry.owner)}；生效约束：{JSON.stringify(entry.constraints)}</p>
        {entry.unfinished.map((scope, i) => <p key={i}>未完成范围：{JSON.stringify(scope.scope_ref || {})}
          {scope.range ? `；区间：${JSON.stringify(scope.range)}` : ''}；剩余：{number(scope.remaining)}
          {!scope.known ? '（范围尚未确定）' : ''}</p>)}
        <p>{entry.next_step.text}</p>
        <p>原始码：{entry.raw_codes.join('、')}</p>
      </div>)}
      <p className="mt-2 break-all text-xs">冻结引用：{value.frozen_ref ? JSON.stringify(value.frozen_ref) : '未知'}</p>
  </>;
}
