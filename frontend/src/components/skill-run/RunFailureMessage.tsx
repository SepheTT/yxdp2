import { interruptionMessage, serviceInterrupted } from '@/lib/run-interruption';

/** Shared by the full report and its chat card; preserve the original for diagnosis. */
export function RunFailureMessage({ status, error, stage }: { status: string; error: string; stage?: string | null }) {
  const technical = !/[\u3400-\u9fff]/.test(error)
    || /Traceback|\b(?:\w*Error|Exception)\b|\bHTTP\s*\d{3}\b|\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b/.test(error);
  const message = serviceInterrupted(status, error) ? interruptionMessage
    : stage === 'provider_quota_exhausted' ? '模型账号额度不足，已暂停，充值后可继续'
    : technical ? '运行遇到系统错误，请稍后重新运行。' : error;
  const original = stage && stage !== error ? `${stage}：${error}` : error;
  return <div className="space-y-1 text-sm">
    <p>{message}</p>
    {message !== original ? <details><summary className="cursor-pointer">查看错误原文</summary>
      <pre className="whitespace-pre-wrap break-words">{original}</pre></details> : null}
  </div>;
}
