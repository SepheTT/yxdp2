import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PROVIDER_QUOTA_NEUTRAL_MESSAGE, providerQuotaMessage } from './provider-quota-message';
import { runFailurePresentation } from '../components/skill-run/RunFailureMessage';

const WAITED = '模型服务暂时不可用，已自动等待仍未恢复。请稍后重试，如持续出现请联系管理员检查服务和账户额度。';
const ARREARS = '模型账户余额不足，请联系管理员处理后继续。';
const DISABLED = '模型账户已停用，请联系管理员恢复。';

test('only public quota texts pass through; anything else is neutral', () => {
  for (const text of [PROVIDER_QUOTA_NEUTRAL_MESSAGE, WAITED, ARREARS, DISABLED]) {
    assert.equal(providerQuotaMessage(text), text);
  }
  for (const text of ['模型账号额度不足，已暂停，充值后可继续', 'HTTP 429: insufficient_quota', '', null, undefined]) {
    assert.equal(providerQuotaMessage(text), PROVIDER_QUOTA_NEUTRAL_MESSAGE);
  }
});

test('run failure shows the backend public text and never asks to top up', () => {
  const stage = 'provider_quota_exhausted';
  assert.equal(runFailurePresentation({status: 'failed', error: WAITED, stage}).message, WAITED);
  assert.equal(runFailurePresentation({status: 'failed', error: `${stage}：${ARREARS}`, stage}).message, ARREARS);
  const legacy = runFailurePresentation({status: 'failed', error: '模型账号额度不足，已暂停，充值后可继续', stage});
  assert.equal(legacy.message, PROVIDER_QUOTA_NEUTRAL_MESSAGE);
  assert.doesNotMatch(legacy.message, /充值/);
});
