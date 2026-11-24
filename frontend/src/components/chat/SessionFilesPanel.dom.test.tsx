import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { mock, notices } from './entry-audit-test-support';
import type { SessionArtifactSummary, SessionArtifactsResponse } from '@/lib/api';
import type { ArtifactPanelData } from './ArtifactPanel';

const api = require('@/lib/api') as typeof import('@/lib/api');
const image: SessionArtifactSummary = {
  artifact_id: 'image', title: '摘要图', content_type: 'svg', source_type: 'ai_generated', current_version: 3,
  has_user_edits: false, editable: false, previewable: true, size_bytes: null,
  created_at: '2026-11-23T00:00:00Z', updated_at: '2026-11-24T00:00:00Z', download_run_id: null, download_filename: null,
};
let files: SessionArtifactsResponse = { artifacts: [], uploads: [] };
const fileCalls: Array<[string, string]> = [];
mock('@/lib/api', { ...api,
  fetchSessionArtifacts: async () => files,
  fetchArtifactContent: async (id: string) => {
    assert.equal(id, image.artifact_id);
    return { version_number: 3, content_text: '<svg/>' };
  },
  downloadChatArtifact: async (run: string, file: string) => { fileCalls.push([run, file]); },
  downloadSessionUpload: async (session: string, id: string) => {
    fileCalls.push([session, id]);
    throw new api.ApiRequestError(403, 'internal_code');
  },
});
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { SessionFilesPanel } = require('./SessionFilesPanel') as typeof import('./SessionFilesPanel');
afterEach(() => { cleanup(); files = { artifacts: [], uploads: [] }; notices.length = 0; fileCalls.length = 0; });

test('file groups use Chinese labels and show only dates the summary can prove', async () => {
  files = { artifacts: [image, { ...image, artifact_id: 'pdf', title: '合成附件', previewable: false,
    content_type: 'text', download_run_id: 'run', download_filename: 'attachment.pdf' }],
    uploads: [{ file_id: 'upload', filename: '示例.txt', content_type: 'text/plain', created_at: '2026-11-23T17:00:00Z', size_bytes: null, upload_action: 'download' }] };
  const opened: ArtifactPanelData[] = [];
  render(<SessionFilesPanel sessionId="test" onClose={() => {}} onOpenArtifact={file => opened.push(file)} />);
  assert.ok(await screen.findByText('生成的文件'));
  assert.ok(screen.getByText('上传的文件'));
  assert.ok(screen.getByText('图片 · 第 3 版'));
  assert.ok(screen.getByText('PDF · 第 3 版 · 仅下载'));
  assert.equal(screen.getAllByText('2026/11/24').length, 1);
  fireEvent.click(screen.getByRole('button', { name: '预览文件' }));
  fireEvent.click(screen.getByRole('button', { name: '查看源代码' }));
  await waitFor(() => assert.deepEqual(opened.map(file => [file.type, file.code]), [['svg', '<svg/>'], ['code', '<svg/>']]));
  fireEvent.click(screen.getByRole('button', { name: '下载文件' }));
  fireEvent.click(screen.getByRole('button', { name: '下载' }));
  await waitFor(() => assert.ok(notices.includes('该文件无法下载或不存在')));
  assert.deepEqual(fileCalls, [['run', 'attachment.pdf'], ['test', 'upload']]);
});

test('both empty file groups give a short Chinese explanation', async () => {
  render(<SessionFilesPanel sessionId="test" onClose={() => {}} />);
  assert.ok(await screen.findByText('本对话暂无生成内容'));
  assert.ok(screen.getByText('未上传文件'));
});
