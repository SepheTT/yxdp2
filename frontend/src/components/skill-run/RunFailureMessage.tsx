import { interruptionMessage, serviceInterrupted } from '@/lib/run-interruption';
import { AdminTechnicalDetails } from '@/components/shared/AdminTechnicalDetails';

export const SYSTEM_ERROR_MESSAGE = '运行遇到系统错误，请稍后重新运行。';

/** Shared by the full report and its chat card; preserve the original for diagnosis. */
export function RunFailureMessage({ status, error, stage, userMessage, technicalAccess }: {
  status: string; error: string; stage?: string | null; userMessage?: string; technicalAccess?: boolean;
}) {
  // The host lists author-declared field names, which can include underscores.
  const missingFields = error.startsWith('答复缺少必填内容：');
  const technical = /^\s*[\[{]/.test(error) || !/[\u3400-\u9fff]/.test(error)
    || /Traceback|\b(?:\w*Error|Exception)\b|\bHTTP\s*\d{3}\b|\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b/.test(error);
  const message = serviceInterrupted(status, error) ? interruptionMessage
    : stage === 'provider_quota_exhausted' ? '模型账号额度不足，已暂停，充值后可继续'
    : error === 'writing_full_source_too_large' ? '这份病历太长，当前写作方式一次读不完'
    : error === 'record_writing_incomplete' ? '本次写作未完成，已生成的正文保留。'
    : technical && !missingFields ? userMessage || SYSTEM_ERROR_MESSAGE : error;
  const original = stage && stage !== error ? `${stage}：${error}` : error;
  return <div className="space-y-1 text-sm">
    <p>{message}</p>
    {message !== original ? <AdminTechnicalDetails authorized={technicalAccess === true} title="查看错误原文">
      {() => <pre className="whitespace-pre-wrap break-words">{original}</pre>}
    </AdminTechnicalDetails> : null}
  </div>;
}
