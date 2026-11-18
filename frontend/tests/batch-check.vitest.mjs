import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
const mocks = vi.hoisted(() => ({ list: vi.fn(), versions: vi.fn(), summary: vi.fn(), resume: vi.fn(),
  download: vi.fn(), blob: vi.fn(), readiness: vi.fn(), create: vi.fn(), push: vi.fn(), skills: vi.fn() }));
vi.mock('@/lib/api', () => ({ listPatientRecordEncounters: mocks.list, listPatientRecordEncounterVersions: mocks.versions,
  getBatchCheckSummary: mocks.summary, continueBatchCheck: mocks.resume, downloadBatchCheck: mocks.download,
  getBatchCheckReadiness: mocks.readiness, createBatchCheck: mocks.create, listSkills: mocks.skills }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: mocks.push }) }));
vi.mock('next/link', () => ({ default: ({ href, children, ...props }) => React.createElement('a', { href, ...props }, children) }));
vi.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: { role: 'member' } }) }));
vi.mock('@/lib/artifact-export', () => ({ downloadBlob: mocks.blob }));
import { BatchEncounterSelector } from '@/components/skill-run/BatchEncounterSelector';
import { BatchCheckSummary } from '@/components/skill-run/BatchCheckSummary';
import { BatchCheckLauncher } from '@/components/skill-run/BatchCheckLauncher';
import { BatchRecordLaunch } from '@/components/patient-records/BatchRecordLaunch';
import { RunResultRenderer } from '@/components/skill-run/RunResultRenderer';

const encounter = (id) => ({ encounter_id: id, display_summary: id, identifier_summary: [], default_readable_version_id: `v-${id}`,
  hospital: null, source: null, encounter_time: null, created_at: 'fixture', voided: false });
const resource = (id) => ({ encounter_id: id, version_id: `v-${id}` });
const projection = () => ({ kind: 'encounter_batch_summary_v1', run_id: 'parent', status: 'failed', unfinished: true,
  counts: { total: 5, success: 1, partial: 1, not_completed: 1, failed: 1, not_run: 1, issue_count: 1, blocked_issue_count: 0,
    not_checked_count: 2, ledger_not_applicable: 1, counts_unknown: 2 },
  items: ['success', 'partial', 'not_completed', 'failed', 'not_run'].map((status, index) => ({ ...resource(`e${index}`),
    item_index: index, status, execution_status: index < 3 ? 'success' : index === 3 ? 'failed' : 'pending', record_label: `record-${index}`,
    report_url: index < 3 ? `/skill-runs/child-${index}` : null, issues: index ? [] : [{ issue_id: 'I1', problem: 'synthetic issue',
      trigger: 'synthetic trigger', reasoning: 'synthetic reasoning', recommendation: 'synthetic action', record_evidence_status: 'verified', basis_status: 'source_verified' }],
    issue_count: index < 3 ? 1 : null, blocked_issue_count: index < 3 ? 0 : null, not_checked_count: index < 3 ? 2 : null,
    expected_complete: false, clinical_review_status: 'pending_pharmacist_review' })) });

beforeEach(() => {
  vi.clearAllMocks();
  mocks.list.mockResolvedValue({ items: [encounter('e0')], total: 1 });
  mocks.versions.mockResolvedValue({ items: [{ version_id: 'v-e0', status: 'active', upload_sequence: 1 }] });
  mocks.summary.mockResolvedValue(projection());
  mocks.readiness.mockResolvedValue({ ready: true });
  mocks.create.mockResolvedValue({ run_id: 'parent' });
  mocks.resume.mockResolvedValue({ status: 'queued' });
  mocks.download.mockResolvedValue(new Blob(['xlsx']));
  mocks.skills.mockResolvedValue([{ skill_id: 's', skill_name: '检查', runnable_version_id: 'pin', runnable_version_label: 'v1' }]);
  sessionStorage.clear();
});
afterEach(cleanup);

describe('批量检查业务接线', () => {
  it('keeps fixed cross-page selections, searches server-side, prevents the 51st checkbox', async () => {
    mocks.list.mockResolvedValueOnce({ items: [encounter('e0')], total: 51 }).mockResolvedValue({ items: [encounter('e50')], total: 51 });
    const selected = Array.from({ length: 50 }, (_, n) => resource(`e${n}`));
    const change = vi.fn();
    render(React.createElement(BatchEncounterSelector, { value: selected, onChange: change }));
    await screen.findByLabelText(/选择 e0/);
    fireEvent.click(screen.getByText('下一页'));
    const next = await screen.findByLabelText(/选择 e50/);
    expect(next.disabled).toBe(true);
    expect(screen.getByText(/已选 50 \/ 50/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('搜索批量病历'), { target: { value: 'search-number' } });
    await waitFor(() => expect(mocks.list).toHaveBeenLastCalledWith('active', undefined, 50, 0, 'search-number'));
    expect(change).not.toHaveBeenCalled();
  });
  it('shows every status and all issue details, links children, exports and continues the same parent', async () => {
    render(React.createElement(BatchCheckSummary, { runId: 'parent' }));
    await screen.findByText(/问题点：synthetic issue/);
    expect(screen.getByText(/触发条件：synthetic trigger/)).toBeTruthy();
    expect(screen.getByText(/推理链路：synthetic reasoning/)).toBeTruthy();
    expect(screen.getByText(/建议动作：synthetic action/)).toBeTruthy();
    for (const label of ['成功', '部分完成', '未完成检查', '失败', '未运行']) expect(screen.getByText(label)).toBeTruthy();
    expect(screen.getAllByText('查看子报告')[0].getAttribute('href')).toBe('/skill-runs/child-0');
    fireEvent.click(screen.getByText('下载 Excel'));
    await waitFor(() => expect(mocks.blob).toHaveBeenCalledTimes(1));
    expect(mocks.download).toHaveBeenCalledWith('parent');
    fireEvent.click(screen.getByText('继续检查'));
    await waitFor(() => expect(mocks.resume).toHaveBeenCalledWith('parent'));
    await waitFor(() => expect(mocks.summary).toHaveBeenCalledTimes(2));
  });
  it('refresh/remount read live ACL, erases previously visible details after revocation', async () => {
    const mounted = render(React.createElement(BatchCheckSummary, { runId: 'parent' }));
    await screen.findByText(/问题点：synthetic issue/);
    mocks.summary.mockRejectedValue(new Error('403'));
    fireEvent.click(screen.getByText('刷新结果'));
    await screen.findByRole('alert');
    expect(screen.queryByText(/synthetic issue/)).toBeNull();
    expect(screen.getByText('下载 Excel').disabled).toBe(true);
    mounted.unmount();
    render(React.createElement(BatchCheckSummary, { runId: 'parent' }));
    await screen.findByRole('alert');
    expect(screen.queryByText(/synthetic issue/)).toBeNull();
  });
  it('host batch kind selects the business result surface', async () => {
    render(React.createElement(RunResultRenderer, { detail: { run_id: 'parent', status: 'success', runner_scope: 'general',
      analysis_result: { batch_check_summary: projection() } } }));
    await screen.findByTestId('batch-check-summary');
    await screen.findByText(/问题点：synthetic issue/);
  });
  it('uses exactly the selected child version and resource objects when creating a formal batch', async () => {
    render(React.createElement(BatchCheckLauncher, { skillId: 's', versionId: 'pin' }));
    fireEvent.click(screen.getByText('批量检查'));
    fireEvent.click(await screen.findByLabelText(/选择 e0/));
    await waitFor(() => expect(screen.getByText('开始批量检查').disabled).toBe(false));
    fireEvent.change(screen.getByLabelText('批量关注范围'), { target: { value: 'scope' } });
    fireEvent.click(screen.getByText('开始批量检查'));
    await waitFor(() => expect(mocks.create).toHaveBeenCalledWith({ skill_id: 's', skill_version_id: 'pin',
      encounters: [resource('e0')], focus: 'scope', trial: false }));
    expect(mocks.push).toHaveBeenCalledWith('/skill-runs/parent');
  });
  it('blocked readiness never submits; patient-center handoff preserves the same fixed list', async () => {
    const mounted = render(React.createElement(BatchRecordLaunch, { resources: [resource('e0'), resource('e1')] }));
    await screen.findByText('检查 · v1');
    fireEvent.change(screen.getByLabelText('选择已发布的能力'), { target: { value: 's' } });
    fireEvent.click(screen.getByText('批量检查'));
    const route = mocks.push.mock.calls[0][0];
    const key = new URL(route, 'http://local').searchParams.get('batch_selection');
    expect(JSON.parse(sessionStorage.getItem(`batch-check-selection:${key}`))).toEqual([resource('e0'), resource('e1')]);
    mounted.unmount();
    mocks.readiness.mockResolvedValue({ ready: false, reason: '需人工事实验收与发布' });
    render(React.createElement(BatchCheckLauncher, { skillId: 's', versionId: 'pin', selectionKey: key }));
    await screen.findByText('需人工事实验收与发布');
    expect(screen.getByText(/已选 2 \/ 50/)).toBeTruthy();
    expect(screen.getByText('开始批量检查').disabled).toBe(true);
    expect(mocks.create).not.toHaveBeenCalled();
  });
});

it('V2 encounter fields remain resource objects and required fields are checked', async () => {
  const form = await import('@/components/skill-run/workflow-v2-run-form');
  const fields = form.workflowV2RunFields({ workflow_format: 'general_workflow_v2', input_schema: { fields: [
    { key: 'record', type: 'encounter', required: true }, { key: 'records', type: 'list<encounter>', required: true } ] } });
  expect(fields).toHaveLength(2);
  expect(form.workflowV2MissingFields(fields, {}, {}, {})).toHaveLength(2);
  const resources = { record: resource('e0'), records: [resource('e1')] };
  expect(form.workflowV2MissingFields(fields, {}, {}, resources)).toHaveLength(0);
  expect(form.workflowV2RunInput(fields, {}, {}, [], resources)).toEqual(resources);
});
