import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
const mocks = vi.hoisted(() => ({ upload: vi.fn(), inspect: vi.fn(), preview: vi.fn(), start: vi.fn(), reuse: vi.fn(), summary: vi.fn(), resume: vi.fn(), cancel: vi.fn(), download: vi.fn(), blob: vi.fn(), push: vi.fn(), detail: vi.fn(), progress: vi.fn(), flags: vi.fn() }));
vi.mock('@/lib/api', () => ({ uploadFiles: mocks.upload, inspectTableReview: mocks.inspect, previewTableReview: mocks.preview,
  startTableReview: mocks.start, reuseTableReviewMapping: mocks.reuse, getTableReviewSummary: mocks.summary,
  getUnifiedSkillRunDetail: mocks.detail, getUnifiedSkillRunProgress: mocks.progress, getFeatureFlagsResult: mocks.flags,
  continueBatchCheck: mocks.resume, cancelSkillRun: mocks.cancel, downloadTableReview: mocks.download }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: mocks.push }) }));
vi.mock('@/lib/artifact-export', () => ({ downloadBlob: mocks.blob }));
import { TableReviewPrepare } from '@/components/skill-run/TableReviewPrepare';
import { TableReviewSummary } from '@/components/skill-run/TableReviewSummary';
vi.mock('@/components/layout/header', () => ({ Header: () => null }));
vi.mock('@/components/layout/main', () => ({ Main: ({ children }) => React.createElement('main', null, children) }));
vi.mock('@/components/skill-run/RunExecutionLog', () => ({ RunExecutionLog: () => null }));
import { SkillRunDetailPage } from '@/components/skill-run/SkillRunDetailPage';
import { RunResultRenderer } from '@/components/skill-run/RunResultRenderer';
const mapping = { sheet: 'synthetic', header_rows: [2, 3], data_start_row: 4, column_mapping: { prescription_id: 'A', 'medications.raw_name': 'B' }, mapping_version: 'coordinates/v1' };
const med = { row: 4, fields: { raw_name: '合成PPI', dose: '20mg' }, is_ppi: true, supply_days: { status: 'computed', days: '7' } };
const preview = () => ({ counts: { prescriptions: 1, drug_lines: 2, ppi_prescriptions: 1, ppi_lines: 1, supply_days_gaps: 1, blocked_prescriptions: 0 }, ready: true, material_hash: 'hash', samples: [{ rows: [4, 5], fields: { prescription_id: '001', diagnoses: '合成诊断' }, gaps: [], medications: [med, { ...med, row: 5, is_ppi: false, fields: { raw_name: '其他药' } }] }] });
const projection = () => ({ kind: 'ppi_table_review/v1', run_id: 'parent', status: 'cancelled', unfinished: true,
  counts: { total: 3, ppi_prescriptions: 3, non_ppi_prescriptions: 0, ppi_technical_failures: 1, 合理: 1, 不合理: 0, 需人工: 1, technical_failures: 1, pending: 0, skipped: 0, drug_lines: 3, ppi_lines: 3 },
  by_department: [{ label: '合成科室', total: 3, ppi_prescriptions: 3, 合理: 1, 不合理: 0, 需人工: 1, technical_failures: 1, pending: 0, skipped: 0 }],
  by_doctor: [{ label: '00123', total: 3, ppi_prescriptions: 3, 合理: 1, 不合理: 0, 需人工: 1, technical_failures: 1, pending: 0, skipped: 0 }],
  by_issue_type: [{ key: 'dose', label: '剂量', prescriptions: 1 }],
  items: [{ item_index: 0, fields: { prescription_id: '001', doctor_id: '00123' }, status: '需人工', medications: [med], gaps: [], attempt: 1, cost: { logical_calls: 1 },
    checks: [{ check_key: 'dose', issue_type: 'dose', verdict: '需人工', assessability: 'missing', reason: '合成理由', recommendation: '合成建议', gap_reasons: ['合成缺口'], basis: [{ source_ref: 'ref', document_name: '合成指南', document_id: 'doc', page_no: 7, quote: '合成引文' }] }] }] });
beforeEach(() => {
  vi.clearAllMocks(); mocks.upload.mockResolvedValue(['f']);
  mocks.inspect.mockResolvedValue({ sheets: ['synthetic'], columns: [{ column: 'A', label: '处方号' }, { column: 'B', label: '药名' }, { column: 'C', label: '别名' }], fields: { prescription_id: '处方号', 'medications.raw_name': '药名' }, mapping });
  mocks.preview.mockResolvedValue(preview()); mocks.start.mockResolvedValue({ run_id: 'parent' }); mocks.reuse.mockResolvedValue(mapping);
  mocks.detail.mockResolvedValue({ run_id: 'parent', runner_scope: 'general', status: 'cancelled', analysis_result: { table_review_summary: projection() } });
  mocks.progress.mockResolvedValue({ events: [], event_count: 0 }); mocks.flags.mockResolvedValue({ flags: { execution_view_v1: false } });
  mocks.summary.mockResolvedValue(projection()); mocks.resume.mockResolvedValue({ status: 'queued' }); mocks.cancel.mockResolvedValue({ status: 'cancelled' }); mocks.download.mockResolvedValue(new Blob(['xlsx']));
});
afterEach(cleanup);
async function upload() {
  fireEvent.change(screen.getByLabelText('上传处方表'), { target: { files: [new File(['synthetic'], 'synthetic.xlsx')] } });
  await screen.findByLabelText('列对应：药名');
}
describe('PPI S5', () => {
  it('uploads on the run page, automaps editable fields, previews whole prescriptions, confirms before run', async () => {
    render(React.createElement(TableReviewPrepare, { skillId: 's', versionId: 'pin' })); await upload();
    expect(screen.getByLabelText('列对应：药名').value).toBe('B');
    fireEvent.change(screen.getByLabelText('列对应：药名'), { target: { value: 'C' } });
    fireEvent.click(screen.getByText('预览还原处方')); await screen.findByText(/供药天数缺口 1/);
    expect(screen.getByText(/其他药/)).toBeTruthy(); expect(screen.getByText('开始PPI点评').disabled).toBe(true);
    fireEvent.click(screen.getByLabelText('我已核对列对应、处方分组、完整药品和供药天数'));
    fireEvent.click(screen.getByText('开始PPI点评'));
    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith('/skill-runs/parent'));
    expect(mocks.start.mock.calls[0][0]).toEqual({ skill_id: 's', skill_version_id: 'pin', file_id: 'f', mapping: { ...mapping, column_mapping: { ...mapping.column_mapping, 'medications.raw_name': 'C' } }, material_hash: 'hash' });
  });
  it('editing any mapping invalidates prior confirmation; structural failures cannot run; no native dialogs', async () => {
    const alert = vi.spyOn(window, 'alert'); const confirm = vi.spyOn(window, 'confirm');
    render(React.createElement(TableReviewPrepare, { skillId: 's', versionId: 'pin' })); await upload();
    fireEvent.click(screen.getByText('预览还原处方')); await screen.findByText('开始PPI点评');
    fireEvent.click(screen.getByLabelText('我已核对列对应、处方分组、完整药品和供药天数'));
    fireEvent.change(screen.getByLabelText('数据起始行'), { target: { value: '5' } });
    expect(screen.queryByText('开始PPI点评')).toBeNull();
    mocks.preview.mockResolvedValue({ ...preview(), ready: false });
    fireEvent.click(screen.getByText('预览还原处方')); await screen.findByRole('alert');
    expect(screen.getByText('开始PPI点评').disabled).toBe(true); expect(alert).not.toHaveBeenCalled(); expect(confirm).not.toHaveBeenCalled();
    alert.mockRestore(); confirm.mockRestore();
  });
  it('reuse mapping is ACL checked and errors clear preview', async () => {
    render(React.createElement(TableReviewPrepare, { skillId: 's', versionId: 'pin' })); await upload();
    fireEvent.change(screen.getByLabelText('之前的运行ID'), { target: { value: 'prior' } });
    fireEvent.click(screen.getByText('复用列对应')); await waitFor(() => expect(mocks.reuse).toHaveBeenCalledWith('prior'));
    mocks.preview.mockRejectedValue(new Error('403')); fireEvent.click(screen.getByText('预览还原处方'));
    await screen.findByRole('alert'); expect(screen.queryByText('开始PPI点评')).toBeNull();
  });
  it('restores persisted summary through renderer, cites guidelines, preserves doctor IDs, exports and resumes', async () => {
    render(React.createElement(RunResultRenderer, { detail: { run_id: 'parent', status: 'cancelled', analysis_result: { table_review_summary: projection() } } }));
    await screen.findByText('理由：合成理由'); expect(screen.getByText('合成指南 第7页')).toBeTruthy(); expect(screen.getByText('合成引文')).toBeTruthy();
    expect(screen.getByText('00123')).toBeTruthy(); expect(screen.getByText(/技术失败 1/)).toBeTruthy();
    fireEvent.click(screen.getByText('下载 Excel')); await waitFor(() => expect(mocks.blob).toHaveBeenCalled());
    fireEvent.click(screen.getByText('继续点评')); await waitFor(() => expect(mocks.resume).toHaveBeenCalledWith('parent'));
  });
  it('reopens the persisted run with the shared execution-view rollout disabled', async () => {
    render(React.createElement(SkillRunDetailPage, { runId: 'parent' }));
    await screen.findByText('理由：合成理由');
    expect(screen.getByTestId('table-review-summary')).toBeTruthy();
    expect(mocks.detail).toHaveBeenCalledWith('parent');
  });
  it('stops the same running parent through the existing cancel endpoint', async () => {
    mocks.summary.mockResolvedValueOnce({ ...projection(), status: 'running' }).mockResolvedValue(projection());
    render(React.createElement(TableReviewSummary, { runId: 'parent' })); await screen.findByText('停止点评');
    expect(screen.getByText('继续点评').disabled).toBe(true); fireEvent.click(screen.getByText('停止点评'));
    await waitFor(() => expect(mocks.cancel).toHaveBeenCalledWith('parent'));
    await waitFor(() => expect(screen.queryByText('停止点评')).toBeNull());
    expect(screen.getByText('理由：合成理由')).toBeTruthy();
  });
  it('refresh and remount reread live ACL and remove details after revocation', async () => {
    const mounted = render(React.createElement(TableReviewSummary, { runId: 'parent' })); await screen.findByText('理由：合成理由');
    mocks.summary.mockRejectedValue(new Error('403')); fireEvent.click(screen.getByText('刷新结果')); await screen.findByRole('alert');
    expect(screen.queryByText('理由：合成理由')).toBeNull(); mounted.unmount();
    render(React.createElement(TableReviewSummary, { runId: 'parent' })); await screen.findByRole('alert'); expect(mocks.summary).toHaveBeenCalledTimes(3);
  });
});
