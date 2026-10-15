import type { CapabilityLibraryItem } from './api';

export function capabilityEditorLabel(authoring: CapabilityLibraryItem['authoring']): string {
  return ({ form: '创建能力表单', conversation: '对话编辑器', prompt: '提示词编辑器', chart_studio: '病历工作室',
    workflow_v2: '流程画布', workflow_legacy: '流程画布', package_report: '能力包管理', none: '无法编辑' })[authoring.editor_kind];
}
export function capabilityEditorBlockedLabel(reason?: string | null): string | null {
  return reason === 'content_release_managed' ? '该能力由内容发布管理，请在来源环境修改后重新发布。' : null;
}
