import React from "react";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { chatRuntimeErrorMessage } from "@/lib/api";
import { interruptionMessage, serviceInterrupted } from "@/lib/run-interruption";
import { providerQuotaMessage } from "@/lib/provider-quota-message";

export function ChatFailureMessage({status, error, stage}: {status: string; error: string; stage?: string | null}) {
  const translated = chatRuntimeErrorMessage(new Error(error));
  const technical = /^\s*[\[{]/.test(translated) || !/[\u3400-\u9fff]/.test(translated)
    || /Traceback|\b(?:\w*Error|Exception)\b|\bHTTP\s*\d{3}\b|\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b/.test(translated);
  const message = serviceInterrupted(status, error) ? interruptionMessage
    : stage === "provider_quota_exhausted" ? providerQuotaMessage(error)
    : error === "writing_full_source_too_large" ? "这份病历太长，当前写作方式一次读不完"
    : error === "record_writing_incomplete" ? "本次写作未完成，已生成的正文保留。"
    : technical ? "这次没能完成，请稍后重试。" : translated.replace(/技能/g, "能力");
  const original = stage && stage !== error ? `${stage}：${error}` : error;
  return <div className="space-y-1 text-sm">
    <p>{message}</p>
    {message !== original && <AdminTechnicalDetails>{() => <pre className="whitespace-pre-wrap break-words">{original}</pre>}</AdminTechnicalDetails>}
  </div>;
}
