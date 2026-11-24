import type { CapabilityLibraryItem } from './api';

export function capabilityEditorLabel(authoring: CapabilityLibraryItem['authoring']): string {
  return ({ form: '创建能力表单',
    workflow_v2: '流程画布', package_report: '能力包管理', none: '无法编辑' })[authoring.editor_kind];
}
export function capabilityEditorBlockedLabel(reason?: string | null): string | null {
  return ({content_release_managed: '这个能力由「内容发布」统一管理。请在最初创建它的平台修改，再发布新版。',
    non_form_authoring_unsupported: '这个能力不是用创建页做的，暂不支持在线编辑',
     workflow_format_unsupported: '这个流程版本已停用，请从创建页新建工作流。'} as Record<string,string>)[reason || ''] || null;
}

export function getCapabilityCardEdit(item: CapabilityLibraryItem) {
  const href = item.lifecycle.status === "archived" || item.authoring.blocked_reason
    ? null : item.authoring.editor_url;
  const hasEditableDraft = Boolean(href && item.lifecycle.has_unpublished_changes);
  const label = item.lifecycle.has_published_version
    ? hasEditableDraft ? "继续编辑未发布的更改" : "编辑能力"
    : "继续编辑";
  return { href, hasEditableDraft, label };
}
