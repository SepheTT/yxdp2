import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { mock } from './entry-audit-test-support';
import type { ChatSkillRunCardData } from '@/lib/api';
const { renderToStaticMarkup } = require('react-dom/server') as { renderToStaticMarkup: (node: React.ReactElement) => string };
mock('next/link', React.forwardRef<HTMLAnchorElement, React.ComponentProps<'a'>>((props, ref) => <a {...props} ref={ref} />));
const api = require('@/lib/api');
let readStatus = 200, bare = false, networkFailure = false, stops: string[] = [], exports: string[] = [], reads = 0;
const base: ChatSkillRunCardData = { schema: 'chat_skill_run_card/v1', link_id: 'l', run_id: 'FORMAL-RUN', title: '检查任务',
  status: 'success', result_kind: 'check', counts: { issues: 3, manual: 1, unfinished: 2, unit: 'item', coverage_known: false },
  issues_preview: [{ title: '合成问题一', report_href: '/skill-runs/FORMAL-RUN' }, { title: '合成问题二', report_href: '/skill-runs/FORMAL-RUN' }],
  progress_label: '已完成', coverage_note: '尚无法确认是否全部查完，请查看完整报告。',
  report_href: '/skill-runs/FORMAL-RUN', can_cancel: false, can_export: true, can_continue: false };
let current = base;
// Exercise the real getChatSkillRunCard/requestJson path, including HTTP errors and both response shapes.
globalThis.fetch = async (url) => {
  assert.match(String(url), /\/chat\/sessions\/chat\/skill-runs\/FORMAL-RUN\/card$/);
  reads++;
  if (networkFailure) throw new TypeError('Failed to fetch');
  return new Response(JSON.stringify(readStatus === 200 ? bare ? current : { success: true, data: current, error: null } : { detail: 'read failed' }), { status: readStatus });
};
mock('@/lib/api', { ...api,
  cancelSkillRun: async (id: string) => { stops.push(id); current = { ...current, status: 'cancelled', can_cancel: false, progress_label: '已停止' }; },
  getUnifiedSkillRunDetail: async (id: string) => { assert.equal(id, 'FORMAL-RUN'); return { analysis_result: {} }; } });
mock('@/components/skill-run/runResultActions', { batchResultKind: () => null, exportRunExcel: async (id: string) => exports.push(id) });
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
let diagnosticRole = 'member';
mock('../../lib/auth-context', { useOptionalAuth: () => ({ user: { role: diagnosticRole }, loading: false }) });
const { ChatSkillRunCard } = require('./ChatSkillRunCard') as typeof import('./ChatSkillRunCard');
afterEach(() => { cleanup(); current = base; diagnosticRole = 'member'; readStatus = 200; bare = networkFailure = false; reads = 0; stops = []; exports = []; });
test('card restores from durable message, shows truthful counts/previews and uses existing export', async () => {
  const initial = api.toInitialMessages([{ id: 'card', role: 'assistant', content: '技能运行', messageType: 'skill_run_card', skillRunCard: base }]);
  assert.equal(initial[0].skillRunCard.run_id, 'FORMAL-RUN');
  render(<ChatSkillRunCard sessionId="chat" initialCard={initial[0].skillRunCard} />);
  assert.ok(screen.getByText(/问题 3 · 需人工 1 · 未查完 2/));
  assert.equal(screen.getAllByText('尚无法确认是否全部查完，请查看完整报告。').length, 1);
  assert.equal(screen.queryByText(/结果追问暂不支持/), null);
  assert.equal(screen.getByRole('link', { name: '查看完整报告' }).getAttribute('href'), '/skill-runs/FORMAL-RUN');
  fireEvent.click(screen.getByRole('button', { name: '导出' }));
  await waitFor(() => assert.deepEqual(exports, ['FORMAL-RUN']));
});
test('stop targets formal run ID, never the Pi chat stop endpoint', async () => {
  current = { ...base, status: 'running', can_cancel: true };
  render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  fireEvent.click(screen.getByRole('button', { name: '停止任务' }));
  await waitFor(() => assert.deepEqual(stops, ['FORMAL-RUN']));
  await waitFor(() => assert.ok(screen.getByText('未完成')));
});
test('card badge uses the shared status, while the card keeps the coverage notice', () => {
  const markup = (initialCard: ChatSkillRunCardData) => renderToStaticMarkup(<ChatSkillRunCard sessionId="chat" initialCard={initialCard} />);
  const fallback = markup(base);
  assert.match(fallback, />已完成</);
  assert.match(fallback, /这次没有记录检查结论/);
  assert.doesNotMatch(fallback, />有问题</);
  const published: ChatSkillRunCardData = { ...base, result_status_facts: { kind: 'check', state: 'incomplete', has_issues: true, needs_manual: true } };
  assert.match(markup(published), />有问题</);
  assert.ok(markup(published).includes(base.coverage_note!));
  assert.doesNotMatch(markup(published), /这次没有记录检查结论/);
  assert.match(markup({ ...published, status: 'running' }), />进行中</);
  for (const unit of ['record', 'object'] as const) {
    const batch = markup({ ...base, counts: { ...base.counts!, unit },
      result_status_facts: { kind: 'check', state: 'unknown' } });
    assert.match(batch, />已完成</);
    assert.doesNotMatch(batch, /这次没有记录检查结论/);
  }
  const unknown = markup({ ...published, status: 'unknown', progress_label: '有问题' });
  assert.doesNotMatch(unknown, />有问题<|>未完成<|>已完成<|这次没有记录检查结论/);
  assert.match(unknown, /查看完整报告/);
});
test('revoked permission drops patient problems and disables report/export on refresh', async () => {
  readStatus = 403;
  render(<ChatSkillRunCard sessionId="chat" initialCard={base} />);
  await waitFor(() => assert.ok(!screen.queryByText('合成问题一')));
  assert.equal(screen.queryByRole('button', { name: '导出' }), null);
  assert.equal(screen.queryByRole('link', { name: '查看完整报告' }), null);
  assert.ok(screen.getByText('当前无权查看此运行'));
});
test('the exact observed bare failed response survives the real API parser and shows its report', async () => {
  current = { schema: 'chat_skill_run_card/v1', link_id: '…', run_id: 'FORMAL-RUN',
    title: '围手术期抗菌药物预防用药检查（单份住院病历）', status: 'failed', result_kind: 'other',
    counts: null, issues_preview: [], progress_label: '运行失败', report_href: '/skill-runs/…',
    can_export: false, can_cancel: false, can_continue: false };
  bare = true;
  assert.deepEqual(await api.getChatSkillRunCard('chat', 'FORMAL-RUN'), current);
  render(<ChatSkillRunCard sessionId="chat" initialCard={base} />);
  await waitFor(() => assert.ok(screen.getByText(current.title)));
  assert.ok(screen.getByText('未完成'));
  assert.equal(screen.getByRole('link', { name: '查看完整报告' }).getAttribute('href'), '/skill-runs/…');
  assert.equal(screen.queryByText(/无权查看/), null);
  assert.equal(screen.queryByRole('link', { name: '去报告重新运行' }), null);
});
test('failed cards show reason and reuse report-page rerun or continuation entries', async () => {
  current = { ...base, status: 'failed', progress_label: '覆盖未确认', failure_summary: '运行因服务中断而终止', can_rerun: true };
  const view = render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  assert.ok(screen.getByText('未完成'));
  assert.ok(screen.getByText('运行因服务中断而终止'));
  assert.equal(screen.getByRole('link', { name: '去报告重新运行' }).getAttribute('href'), base.report_href);
  current = { ...current, can_continue: true };
  view.rerender(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  assert.equal(screen.getByRole('link', { name: '去报告继续' }).getAttribute('href'), base.report_href);
  assert.ok(screen.getByRole('link', { name: '查看完整报告' }));
});
test('404 removes report details and reports a missing run instead of a permission failure', async () => {
  readStatus = 404;
  render(<ChatSkillRunCard sessionId="chat" initialCard={base} />);
  await waitFor(() => assert.ok(screen.getByText('此运行不存在或已删除')));
  assert.equal(screen.queryByText('合成问题一'), null);
  assert.equal(screen.queryByText('当前无权查看此运行'), null);
  assert.equal(screen.queryByRole('link', { name: '查看完整报告' }), null);
});
for (const failure of ['server', 'network'] as const) test(`${failure} errors offer a working retry without claiming access was revoked`, async () => {
  readStatus = failure === 'server' ? 503 : 200; networkFailure = failure === 'network';
  render(<ChatSkillRunCard sessionId="chat" initialCard={base} />);
  await waitFor(() => assert.ok(screen.getByText('暂时读取失败，请重试')));
  assert.equal(screen.queryByText('当前无权查看此运行'), null);
  const before = reads;
  readStatus = 200; networkFailure = false;
  fireEvent.click(screen.getByRole('button', { name: '重试' }));
  await waitFor(() => assert.ok(!screen.queryByRole('alert')));
  assert.ok(reads > before);
});
test('noncheck tasks have no fabricated zero counts and retain the real report entry', async () => {
  current = { ...base, result_kind: 'document', counts: null, issues_preview: [], can_export: false };
  render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  assert.equal(screen.queryByText('此类任务不提供检查项统计'), null);
  assert.equal(screen.queryByText(/问题 0/), null);
  assert.equal(screen.queryByText(/是否全部查完/), null);
  assert.ok(screen.getByRole('link', { name: '查看完整报告' }));
});
test('partial writing shows the saved page gap and its own completion label', () => {
  const notice = '本次根据可读取的病历内容整理。第 89 页有一张表未能读取，请核对原页，或重新上传清晰版本。';
  const card: ChatSkillRunCardData = { ...base, result_kind: 'other', progress_label: '部分完成',
    coverage_note: notice, counts: null, issues_preview: [] };
  const markup = renderToStaticMarkup(<ChatSkillRunCard sessionId="chat" initialCard={card} />);
  assert.match(markup, />部分完成</);
  assert.ok(markup.includes(notice));
  assert.doesNotMatch(markup, />已完成<|>未完成</);
});
test('null statistics disappear as whole phrases while zero remains visible', async () => {
  current = { ...base, counts: { ...base.counts!, issues: 0, manual: 11, unfinished: null },
    issues_preview: [{ title: '缺手术时刻', kind: 'manual', report_href: base.report_href },
      { title: '缺切口类别', kind: 'manual', report_href: base.report_href }] };
  const view = render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  assert.ok(screen.getByText('问题 0 · 需人工 11 项'));
  assert.equal(screen.queryByText(/未查完|未提供/), null);
  assert.ok(screen.getByRole('link', { name: '需人工 · 缺手术时刻' }));
  assert.ok(screen.getByRole('link', { name: '需人工 · 缺切口类别' }));
  current = { ...current, counts: { ...current.counts!, issues: null, manual: null }, coverage_note: null };
  view.rerender(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  assert.equal(screen.queryByText(/问题 \d|需人工 \d|未查完|未提供/), null);
});
for (const status of ['pending', 'queued', 'running', 'retrying', 'cancelling', 'failed', 'cancelled', 'stopped']) {
  test(`${status} cards hide counts, coverage and findings from partial or stale responses`, async () => {
    current = { ...base, status, progress_label: status };
    render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
    assert.equal(screen.queryByText(/问题 3|需人工 1|未查完 2|是否全部查完/), null);
    assert.equal(screen.queryByText('合成问题一'), null);
  });
}
test('preview keeps at most two entries and marks only manual findings', async () => {
  current = { ...base, issues_preview: [
    { title: '优先问题', kind: 'issue', report_href: base.report_href },
    { title: '待核对', kind: 'manual', report_href: base.report_href },
    { title: '第三条', kind: 'manual', report_href: base.report_href }] };
  render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  assert.ok(screen.getByRole('link', { name: '优先问题' }));
  assert.ok(screen.getByRole('link', { name: '需人工 · 待核对' }));
  assert.equal(screen.queryByText(/第三条/), null);
});
test('failed cards translate service interruptions and retain the exact original', async () => {
  const original = '服务重启或进程中断，运行已终止，可重新运行';
  current = { ...base, status: 'failed', failure_summary: original, failure_stage: original };
  render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  assert.ok(screen.getByText('服务中断，已结束，可重新运行'));
  assert.equal(screen.queryByText('技术详情'), null);
  diagnosticRole='admin';
  cleanup();
  render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  const disclosure = screen.getByText('技术详情').closest('details')!;
  assert.equal(disclosure.open, false);
  assert.equal(disclosure.querySelector('pre'), null);
  disclosure.open=true;
  fireEvent(disclosure,new window.Event('toggle'));
  assert.equal(screen.getByText(original).tagName, 'PRE');
});
test('internal failures have a plain-language message and preserve long multiline original text', async () => {
  diagnosticRole='admin';
  const original = 'RuntimeError: internal_failure\n' + 'original details\n'.repeat(40);
  current = { ...base, status: 'failed', failure_summary: original, failure_stage: 'execute' };
  render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  assert.ok(screen.getByText('这次没能完成，请稍后重试。'));
  const disclosure=screen.getByText('技术详情').closest('details')!;
  disclosure.open=true;fireEvent(disclosure,new window.Event('toggle'));
  assert.equal(disclosure.querySelector('pre')?.textContent,
    `execute：${original}`);
});
test('quota failure keeps the next step visible and hides the error code for members', async () => {
  current = { ...base, status: 'failed', failure_summary: 'HTTP 429: quota exhausted', failure_stage: 'provider_quota_exhausted' };
  render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  assert.ok(screen.getByText('模型服务暂时不可用，请稍后重试或联系管理员。'));
  assert.equal(screen.queryByText('技术详情'),null);
});
test('quota failure after an automatic wait shows the public waited text', async () => {
  const waited = '模型服务暂时不可用，已自动等待仍未恢复。请稍后重试，如持续出现请联系管理员检查服务和账户额度。';
  current = { ...base, status: 'failed', failure_summary: waited, failure_stage: 'provider_quota_exhausted' };
  render(<ChatSkillRunCard sessionId="chat" initialCard={current} />);
  assert.ok(screen.getByText(waited));
});
