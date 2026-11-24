import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { mock } from './entry-audit-test-support';

mock('next/link', React.forwardRef<HTMLAnchorElement, React.ComponentProps<'a'>>((props, ref) => <a {...props} ref={ref} />));
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { ChatView } = require('./ChatView') as typeof import('./ChatView');
afterEach(cleanup);

for (const [detail, message] of [
  ['source_qa_requires_text_only_request', '本次包含材料或处理任务，不能使用资料问答核验。请保留材料重新发送，或先选择处理能力。'],
  ['source_qa_disabled', '当前账号暂不能使用资料问答核验，请切换核验方式后重试。'],
  ['source_qa_mode_invalid', '核验方式无效，请刷新页面后重新选择。'],
  ['skill_materials_required', '请先选择能力并补齐材料，再发送处理任务。'],
  ['unknown_backend_code', '这次没能完成，请稍后重试。'],
  ['未知服务错误', '这次没能完成，请稍后重试。'],
] as const) test(`HTTP rejection ${detail} shows Chinese guidance with collapsed original`, async () => {
  const raw = JSON.stringify({ detail });
  globalThis.fetch = async () => new Response(raw, { status: 422, headers: { 'content-type': 'application/json' } });
  render(<ChatView sessionId="request-error" session={{ session_id: 'request-error', session_type: 'chat', runtime_kind: 'pi_v1' } as never}
    initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={() => {}} />);
  fireEvent.change(screen.getByRole('textbox', { name: '消息' }), { target: { value: '保留的处理要求' } });
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.ok(screen.getByRole('alert')));
  const alert = screen.getByRole('alert');
  assert.equal(alert.querySelector('p')?.textContent, message);
  const details = alert.querySelector('details')!;
  assert.ok(details);
  assert.equal(details.open, false);
  assert.equal(details.querySelector('pre'),null);
  details.open=true;
  fireEvent(details,new window.Event('toggle'));
  assert.equal(details.open, true);
  assert.equal(details.querySelector('pre')?.textContent, raw);
  assert.equal((screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement).value, '保留的处理要求');
});
