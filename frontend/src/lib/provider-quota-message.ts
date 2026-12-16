// Public texts the backend sets for provider_quota_exhausted (provider_quota.py).
export const PROVIDER_QUOTA_NEUTRAL_MESSAGE = "模型服务暂时不可用，请稍后重试或联系管理员。";
const PUBLIC_MESSAGES = new Set([
  PROVIDER_QUOTA_NEUTRAL_MESSAGE,
  "模型服务暂时不可用，已自动等待仍未恢复。请稍后重试，如持续出现请联系管理员检查服务和账户额度。",
  "模型账户余额不足，请联系管理员处理后继续。",
  "模型账户已停用，请联系管理员恢复。",
]);

/** Show a backend public quota text as is; anything else gets the neutral text. */
export function providerQuotaMessage(...candidates: Array<string | null | undefined>) {
  for (const value of candidates) {
    const text = value?.trim();
    if (text && PUBLIC_MESSAGES.has(text)) return text;
  }
  return PROVIDER_QUOTA_NEUTRAL_MESSAGE;
}
