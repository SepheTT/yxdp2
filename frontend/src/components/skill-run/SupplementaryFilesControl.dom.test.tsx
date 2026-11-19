import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React, { useState } from 'react';
import { mock } from '../chat/entry-audit-test-support';
import type { SupplementarySelection } from './SupplementaryFilesControl';

const api = require('@/lib/api');
let uploaded: File[] = [], searched = '';
mock('@/lib/api', { ...api,
  uploadSupplementaryFiles: async (files: File[]) => { uploaded = files; return [{ file_id: 'uploaded', original_name: files[0].name }]; },
  listLibraryFilesForChat: async ({ q }: { q: string }) => { searched = q; return { items: [{ file_id: 'library', original_name: '化验单.csv' }] }; },
});
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { default: SupplementaryFilesControl, supplementaryRequest } = require('./SupplementaryFilesControl') as typeof import('./SupplementaryFilesControl');
function Harness({ disabled = false }: { disabled?: boolean }) {
  const [value, setValue] = useState<SupplementarySelection[]>([]);
  return <><SupplementaryFilesControl value={value} onChange={setValue} disabled={disabled} /><output>{JSON.stringify(value)}</output></>;
}
afterEach(() => { cleanup(); uploaded = []; searched = ''; });
test('styled upload button opens a hidden file picker and retains the upload and association flow', async () => {
  render(<Harness />);
  assert.ok(screen.getByText(/查看病历的用药记录是否齐全时，只算病历里的记录。/));
  const input = screen.getByLabelText('上传补充资料') as HTMLInputElement;
  const button = screen.getByRole('button', { name: '上传补充资料' });
  assert.ok(input.classList.contains('hidden'));
  assert.ok(button.querySelector('svg'));
  let pickerOpens = 0;
  input.click = () => { pickerOpens++; };
  fireEvent.click(button); assert.equal(pickerOpens, 1);
  const file = new window.File(['synthetic'], '补充.csv', { type: 'text/csv' });
  fireEvent.change(input, { target: { files: [file] } });
  await waitFor(() => assert.ok(screen.getByText('补充.csv')));
  assert.deepEqual(uploaded, [file]);
  fireEvent.change(screen.getByLabelText('补充.csv的资料用途'), { target: { value: 'patient_data' } });
  fireEvent.click(screen.getByLabelText('我确认这份资料属于当前这位病人'));
  const value = JSON.parse(screen.getByRole('status').textContent || '[]');
  assert.deepEqual(supplementaryRequest(value), [{ file_id: 'uploaded', role: 'patient_data', association_confirmed: true }]);
});
test('library button keeps name filtering and selection; parent disablement blocks both entries', async () => {
  const view = render(<Harness />);
  fireEvent.change(screen.getByLabelText('资料名称'), { target: { value: '化验' } });
  const button = screen.getByRole('button', { name: '从资料库选择' });
  assert.ok(button.querySelector('svg'));
  fireEvent.click(button);
  fireEvent.click(await screen.findByRole('button', { name: '化验单.csv' }));
  assert.equal(searched, '化验');
  assert.ok(screen.getByLabelText('化验单.csv的资料用途'));
  view.rerender(<Harness disabled />);
  assert.equal((screen.getByRole('button', { name: '从资料库选择' }) as HTMLButtonElement).disabled, true);
  assert.equal((screen.getByRole('button', { name: '上传补充资料' }) as HTMLButtonElement).disabled, true);
});
