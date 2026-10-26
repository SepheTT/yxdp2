import type { CapabilityLibraryItem } from './api';

export function capabilityEditorLabel(authoring: CapabilityLibraryItem['authoring']): string {
  return ({ form: '创建能力表单',
    workflow_v2: '流程画布', package_report: '能力包管理', none: '无法编辑' })[authoring.editor_kind];
}
export function capabilityEditorBlockedLabel(reason?: string | null): string | null {
  return ({content_release_managed: '该能力由内容发布管理，请在来源环境修改后重新发布。',
    non_form_authoring_unsupported: '这个能力不是用创建页做的，暂不支持在线编辑',
     workflow_format_unsupported: '这个流程版本已停用，请从创建页新建工作流。'} as Record<string,string>)[reason || ''] || null;
}
