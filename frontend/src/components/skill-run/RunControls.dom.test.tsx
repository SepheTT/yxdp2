import { React, mock } from '../../../tests/entry-audit/dom-setup';
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import type { SkillRunControls } from '@/lib/api';
let policy: SkillRunControls;
let failLoad = false, failAction = false, stopped = 0, reran = 0, refreshed = 0;
let finishAction: (() => void) | null = null;
let delay = false, retried = 0, navigated = '';
mock('next/navigation', {useRouter: () => ({push: (href: string) => { navigated = href; }})});
mock('next/link', { __esModule:true, default: ({children,...props}: any) => <a {...props}>{children}</a> });
mock('@/lib/api', {
  retrySkillRunPreparation: async () => { retried++; if (failAction) throw new Error('重试失败'); return {run_id:'recovered'}; },
  getSkillRunControls: async () => { if (failLoad) throw new Error('加载操作权限失败'); return policy; },
  cancelSkillRun: async () => { stopped++; if (failAction) throw new Error('停止失败'); if(delay) await new Promise<void>(resolve=>{finishAction=resolve;}); policy={...policy,stop_requested:true}; },
  rerunSkillRun: async () => { reran++; if (failAction) throw new Error('重跑失败'); return {run_id:'new-run'}; },
});
const { render, waitFor, fireEvent, cleanup } = require('@testing-library/react');
const { RunControls } = require('./RunControls');
afterEach(() => { cleanup(); failLoad=failAction=delay=false; stopped=reran=refreshed=retried=0; navigated=''; finishAction=null; window.history.replaceState(null,'','/'); });
function mount(terminal=false, overrides: Partial<SkillRunControls> = {}) {
  policy={status:terminal?'success':'running',can_stop:!terminal,can_rerun:terminal,stop_requested:false,...overrides};
  return render(<RunControls runId="original" status={policy.status} onRefresh={()=>refreshed++} />);
}
test('stopping disables pending action and waits for terminal refresh', async () => {
  delay=true; const v=mount();
  await waitFor(()=>assert.equal(v.getByRole('button',{name:'停止'}).disabled,false));
  fireEvent.click(v.getByRole('button',{name:'停止'}));
  await waitFor(()=>assert.equal(v.getByRole('button',{name:'正在停止…'}).disabled,true));
  finishAction!(); await waitFor(()=>assert.equal(refreshed,1));
  assert.equal(stopped,1); assert.equal(v.getByRole('button',{name:'正在停止…'}).disabled,true);
  policy={...policy,status:'cancelled',can_stop:false,can_rerun:true};
  v.rerender(<RunControls runId="original" status="cancelled" onRefresh={()=>refreshed++} />);
  await waitFor(()=>assert.equal(v.getByRole('button',{name:'重跑'}).disabled,false));
});
for (const terminal of [false,true]) test(`${terminal?'rerun':'stop'} errors explain and permit retry`, async () => {
  const v=mount(terminal); const name=terminal?'重跑':'停止';
  await waitFor(()=>assert.equal(v.getByRole('button',{name}).disabled,false));
  failAction=true; fireEvent.click(v.getByRole('button',{name}));
  await waitFor(()=>assert.match(v.getByRole('alert').textContent,new RegExp(name+'失败')));
  assert.equal(v.getByRole('button',{name}).disabled,false);
  failAction=false; fireEvent.click(v.getByRole('button',{name}));
  await waitFor(()=>assert.equal(terminal?reran:stopped,2));
});
test('rerun creates a new link carrying the original source', async () => {
  window.history.replaceState(null,'','/skill-runs/old?return_to=%2Fscheduled-tasks%2Ftask');
  const v=mount(true); await waitFor(()=>assert.equal(v.getByRole('button',{name:'重跑'}).disabled,false));
  assert.equal(v.getByRole('link',{name:'返回'}).getAttribute('href'),'/scheduled-tasks/task');
  fireEvent.click(v.getByRole('button',{name:'重跑'}));
  await waitFor(()=>assert.equal(v.getByRole('link',{name:'查看新运行'}).getAttribute('href'),'/skill-runs/new-run?returnTo=%2Fscheduled-tasks%2Ftask'));
});
for (const terminal of [true,false]) test(`denied ${terminal?'rerun':'stop'} displays backend reason and never calls mutation`,async()=>{
  const v=mount(terminal,{can_stop:false,can_rerun:false,stop_reason:'只读账号不能停止或重跑。',rerun_reason:'只读账号不能停止或重跑。'});
  await waitFor(()=>assert.ok(v.queryByText('只读账号不能停止或重跑。')));
  fireEvent.click(v.getByRole('button',{name:terminal?'重跑':'停止'})); assert.equal(stopped+reran,0);
});
test('unavailable input gives reason; external return falls back to run list',async()=>{
  window.history.replaceState(null,'','/skill-runs/old?returnTo=https://other.invalid');
  const v=mount(true,{can_rerun:false,rerun_reason:'原输入文件已删除，不能重跑。'});
  await waitFor(()=>assert.ok(v.queryByText('原输入文件已删除，不能重跑。')));
  assert.equal(v.getByRole('button',{name:'重跑'}).disabled,true);
  assert.equal(v.getByRole('link',{name:'返回'}).getAttribute('href'),'/skill-runs');
});
test('load failure disables mutation and can recover',async()=>{
  failLoad=true; const v=mount(); await waitFor(()=>assert.ok(v.queryByRole('alert')));
  assert.equal(v.getByRole('button',{name:'停止'}).disabled,true);
  failLoad=false; fireEvent.click(v.getByRole('button',{name:'重试加载操作'}));
  await waitFor(()=>assert.equal(v.getByRole('button',{name:'停止'}).disabled,false));
});

test('context-dependent rerun gives a direct link to original chat',async()=>{
  const v=mount(true,{can_rerun:false,rerun_reason:'这次运行依赖原对话上下文，请返回对话重新运行。',chat_session_id:'synthetic-chat'});
  await waitFor(()=>assert.equal(v.getByRole('link',{name:'打开原对话'}).getAttribute('href'),'/chat/synthetic-chat'));
  assert.equal(v.getByRole('button',{name:'重跑'}).disabled,true);
});
test('expired process explains recovery loss and keeps full rerun available', async () => {
  const v=mount(true,{process_cleared:true,process_notice:'过程明细已按保留期清理，结论和引用仍可查看',replay_reason:'无法补跑失败项，请整次重跑。'});
  await waitFor(()=>assert.ok(v.getByText(/结论和引用仍可查看/)));
  assert.equal(v.getByRole('button',{name:'重跑'}).disabled,false);
  fireEvent.click(v.getByRole('button',{name:'重跑'}));
  await waitFor(()=>assert.equal(reran,1));
});
test('normal terminal detail still shows expiry when controls only stop active work', async () => {
  policy={status:'success',can_stop:false,can_rerun:true,stop_requested:false,process_notice:'过程明细已按保留期清理，结论和引用仍可查看'};
  const v=render(<RunControls runId="original" status="success" onRefresh={()=>{}} stopOnly />);
  await waitFor(()=>assert.ok(v.getByText(/结论和引用仍可查看/)));
  assert.equal(v.queryByRole('button',{name:'停止'}),null);
});

test('unknown preparation needs explicit cost confirmation and navigates to the new run', async()=>{
  const v=mount(true,{can_retry_preparation:true});
  await waitFor(()=>assert.ok(v.getByRole('button',{name:'重试',exact:true})));
  fireEvent.click(v.getByRole('button',{name:'重试',exact:true}));
  assert.equal(retried,0);
  assert.ok(v.getByText('上次请求是否送达未知，重试可能产生一次重复费用。确定重试？'));
  fireEvent.click(v.getByRole('button',{name:'取消'}));
  assert.equal(retried,0);
  fireEvent.click(v.getByRole('button',{name:'重试',exact:true}));
  fireEvent.click(v.getByRole('button',{name:'确认重试'}));
  await waitFor(()=>assert.equal(retried,1));
  assert.ok(navigated.includes('recovered'));
  assert.equal(reran,0);
});
test('read-only policy hides recovery action',async()=>{
  const v=mount(true,{can_rerun:false,can_retry_preparation:false});
  await waitFor(()=>assert.ok(v.getByRole('button',{name:'重跑'})));
  assert.equal(v.queryByRole('button',{name:'重试',exact:true}),null);
});
