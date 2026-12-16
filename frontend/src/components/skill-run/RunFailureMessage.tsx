import { interruptionMessage, serviceInterrupted } from '@/lib/run-interruption';
import { AdminTechnicalDetails } from '@/components/shared/AdminTechnicalDetails';
import { providerQuotaMessage } from '@/lib/provider-quota-message';

export const SYSTEM_ERROR_MESSAGE = '运行遇到系统错误，请稍后重新运行。';

type FailureInput = {status: string; error: string; stage?: string | null; userMessage?: string};
const FAILURE_STAGES = new Set(['execution', 'admission', 'source_identity', 'lifecycle',
  'chat_session_recovery', 'convergence_input_invalid', 'output_artifact_contract', 'provider_quota_exhausted']);

export function runFailurePresentation({status, error, stage, userMessage}: FailureInput) {
  // The host lists author-declared field names, which can include underscores.
  const prefix = /^([A-Za-z][A-Za-z0-9_.-]*)[：:]\s*/.exec(error.trim());
  const core = prefix && prefix[1] === stage && FAILURE_STAGES.has(stage)
    ? error.trim().slice(prefix[0].length) : error.trim();
  const missingFields = core.startsWith('答复缺少必填内容：');
  const technical = /^\s*[\[{]/.test(core) || !/[\u3400-\u9fff]/.test(core)
    || /Traceback|\b(?:\w*Error|Exception)\b|\bHTTP\s*\d{3}\b|\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b/.test(core);
  const message = serviceInterrupted(status, error) || serviceInterrupted(status, core) ? interruptionMessage
    : stage === 'provider_quota_exhausted' ? providerQuotaMessage(core, userMessage)
    : error === 'writing_full_source_too_large' ? '这份病历太长，当前写作方式一次读不完'
    : error === 'record_writing_incomplete' ? '本次写作未完成，已生成的正文保留。'
    : technical && !missingFields ? userMessage || SYSTEM_ERROR_MESSAGE : core;
  const normalize = (value: string) => value.trim().replace(/[。.]$/, '');
  const original = normalize(message) === normalize(core) || normalize(message) === normalize(error) ? ''
    : stage && stage !== error ? `${stage}：${error}` : error;
  return {message, original};
}

export function RunFailureMessage({message, original, technicalAccess}: ReturnType<typeof runFailurePresentation> & {technicalAccess?: boolean}) {
  return <div className="space-y-1 text-sm">
    <p>{message}</p>
    {original && <AdminTechnicalDetails authorized={technicalAccess === true} title="查看错误原文">
      {() => <pre className="whitespace-pre-wrap break-words">{original}</pre>}
    </AdminTechnicalDetails>}
  </div>;
}
