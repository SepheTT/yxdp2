import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/platform-config'});
for (const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver','Event'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key], configurable:true});
Object.assign(globalThis,{React,self:dom.window,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
globalThis.fetch=async()=>{throw new Error('unexpected network');};
function mock(name:string,exports:unknown){const path=require.resolve(name);require.cache[path]={id:path,filename:path,loaded:true,exports} as never;}
const api=require('@/lib/api') as typeof import('@/lib/api');
let trialView:any=null;
let admin=true, approved=false, valid=true, previewFails=false, queueFails=false;
let approvals:unknown[][]=[];
let publicationTarget: string | null = null;
let currentReview=true;
let publications: unknown[][]=[];
mock('@/lib/api',{...api,
  getEncounterTrialReadiness:async()=>({run_id:'run',trial_valid:valid,approved,can_approve:admin&&valid,
    workspace_review_current: publicationTarget === null ? undefined : currentReview,
    review_digest: publicationTarget && currentReview ? "receipt-digest" : undefined,
    review_items: publicationTarget && currentReview ? [] : undefined,
    approval: publicationTarget ? {run_id:publicationTarget} : null,
    reason:valid?null:'encounter_trial_version_changed',message_zh:valid?null:'试跑后内容已修改，请重新试跑。',
    publish_reason:'encounter_trial_run_required',publish_message_zh:'等待管理员核对批准。'}),
  approveEncounterTrial:async(...args:unknown[])=>{approvals.push(args);approved=true;},
  publishSkillVersion:async(...args:unknown[])=>{publications.push(args);},
  getSavedVersionPreview:async()=>{if(previewFails)throw new Error('unavailable');return {result_view:trialView,result_view_source:trialView?'author':null,skill_id:'s',skill_version_id:'v',run_id:'run',run_purpose:'studio_eval',status:'success',output:'合成试跑报告',artifacts:[]};},
  listPendingEncounterTrials:async()=>{if(queueFails)throw new Error('unavailable');return {items:[{skill_id:'s',version_id:'v',run_id:'run',skill_name:'合成能力',version_label:'authoring-revise-internal',readiness_state:'needs_check',
    trial_created_at:'2026-11-25T01:22:00Z',object_display_name:'病案号 1234***'}]};},
});
mock('@/components/skill-run/RunResultRenderer',{RunResultRenderer:({detail}:any)=> <><p>合成试跑报告和出处</p>{detail.result_view && <p>统一作者结果：{detail.result_view.fields[0].value}</p>}</>});
const {render,screen,fireEvent,cleanup}=require('@testing-library/react') as typeof import('@testing-library/react');
const {EncounterTrialReview}=require('./EncounterTrialReview') as typeof import('./EncounterTrialReview');
const {PendingEncounterTrials}=require('./PendingEncounterTrials') as typeof import('./PendingEncounterTrials');
const settle=async()=>{await React.act(async()=>{await Promise.resolve();await Promise.resolve();});};
afterEach(()=>{cleanup();trialView=null;admin=true;approved=false;valid=true;previewFails=false;queueFails=false;approvals=[];publicationTarget=null;currentReview=true;publications=[];});
test('admin reads trial, adds note, approves exact version and sees refreshed status',async()=>{
  let ready=false;
  render(<EncounterTrialReview skillId="s" versionId="v" showResult onChange={value=>{ready=!!value?.approved;}}/>);await settle();
  assert.ok(screen.queryByText('合成试跑报告和出处'));
  fireEvent.change(screen.getByLabelText('核对说明'),{target:{value:'已核对原件'}});
  fireEvent.click(screen.getByRole('button',{name:'我已核对病历事实与出处，批准这一版'}));await settle();
  assert.equal(approvals.length,1);
  assert.deepEqual(approvals[0],['s','v','run','已核对原件',undefined]);
  assert.ok(screen.queryByText('管理员已批准，等待发布。'));
  assert.equal(ready,true);
});
test('member waits and refreshes approval without an approval action',async()=>{
  admin=false;render(<EncounterTrialReview skillId="s" versionId="v"/>);await settle();
  assert.ok(screen.queryByText('等待管理员核对批准。'));
  assert.equal(!!screen.queryByRole('button',{name:'我已核对病历事实与出处，批准这一版'}),false);
  approved=true;fireEvent.click(screen.getByRole('button',{name:'刷新核对状态'}));await settle();
  assert.ok(screen.queryByText('管理员已批准，等待发布。'));
});
test('stale proof shows backend explanation and cannot be approved',async()=>{
  valid=false;render(<EncounterTrialReview skillId="s" versionId="v"/>);await settle();
  assert.ok(screen.queryByText(/试跑后内容已修改/));
  assert.equal(screen.getByRole('region',{name:'试跑核对'}).textContent?.includes('encounter_'),false);
  assert.equal(!!screen.queryByRole('button',{name:'我已核对病历事实与出处，批准这一版'}),false);
});
test('detail review cannot approve when result cannot be read',async()=>{
  previewFails=true;render(<EncounterTrialReview skillId="s" versionId="v" showResult/>);await settle();
  assert.equal((screen.getByRole('button',{name:'我已核对病历事实与出处，批准这一版'}) as HTMLButtonElement).disabled,true);
  assert.ok(screen.queryByRole('alert'));
});
test('management queue links to the exact version and offers retry on failure',async()=>{
  render(<PendingEncounterTrials/>);await settle();
  assert.ok(screen.getByRole('heading', {name:'待核对的病历能力试跑'}));
  assert.match(screen.getByRole('time').textContent ?? '', /09:22:00/);
  assert.ok(screen.getByText('病案号 1234***'));
  assert.equal(screen.queryByText('authoring-revise-internal'), null);
  const url = new URL(screen.getByRole('link',{name:/合成能力/}).getAttribute('href')!, 'http://localhost');
  assert.equal(url.pathname, '/skills/s/trials/run');
  assert.equal(url.searchParams.get('version_id'), 'v');
  assert.equal(url.searchParams.get('returnTo'), '/platform-config/encounter-trials');
  queueFails=true;fireEvent.click(screen.getByRole('button',{name:'刷新待核对列表'}));await settle();
  assert.ok(screen.queryByRole('alert'));
});

test('encounter review forwards the saved author view to the unified renderer',async()=>{
 trialView={fields:[{value:'病历试跑作者视图'}]};render(<EncounterTrialReview skillId="s" versionId="v" showResult/>);await settle();
 assert.ok(screen.getByText('统一作者结果：病历试跑作者视图'));
});

test('publishes only the approved version and exact report selected for workspace review',async()=>{
  approved=true;
  publicationTarget='run';
  currentReview=false;
  const report={run_id:'run',skill_id:'s',skill_version_id:'v',run_purpose:'studio_eval'} as import('@/lib/api').SavedVersionPreviewDetail;
  render(<EncounterTrialReview skillId="s" versionId="v" runId="run" exactReport={report} workspacePublish />);
  await settle();
  assert.ok(screen.getByText('这份试跑可作为历史核对记录查看。'));
  assert.equal(screen.queryByRole('button',{name:'发布这一版'}),null);
  currentReview=true;
  publicationTarget='different-run';
  fireEvent.click(screen.getByRole('button',{name:'刷新核对状态'}));
  await settle();
  assert.equal(screen.queryByRole('button',{name:'发布这一版'}),null);
  assert.ok(screen.getByText('管理员已批准，等待发布。'));
  publicationTarget='run';
  fireEvent.click(screen.getByRole('button',{name:'刷新核对状态'}));
  await settle();
  assert.ok(screen.getByText('管理员已批准。再点“发布这一版”，大家才能用到。'));
  fireEvent.click(screen.getByRole('button',{name:'发布这一版'}));
  await settle();
  assert.deepEqual(publications,[['s','v',undefined,'run','receipt-digest']]);
  assert.ok(screen.getByText(/这一版已发布。/));
  assert.equal(screen.getByRole('link',{name:'去使用'}).getAttribute('href'),'/skills/s/run');
  assert.ok(screen.getByText('管理员已批准。'));
  assert.equal(screen.queryByText(/再点“发布这一版”/),null);
});
