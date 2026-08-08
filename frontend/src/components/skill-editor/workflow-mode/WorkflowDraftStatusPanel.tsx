"use client";

import { Eraser } from "lucide-react";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { SkillItem, SkillVersion } from "@/lib/api";

type WorkflowDraftStatusPanelProps = {
  isEditMode: boolean;
  skill: SkillItem | null;
  selectedVersion: SkillVersion | null;
  selectedVersionId: string;
  latestPublishedVersion: SkillVersion | null;
  isMetaOnlySave: boolean;
  draftValidationIssues: string[];
  draftWarnings: string[];
  error: string | null;
  hasUnsavedDraftChanges: boolean;
  publishBlockedByUnsavedChanges: boolean;
  onRequestRevertDraft: () => void;
};

function getSkillStatusLabel(status?: string | null): string {
  if (status === "published") return "已发布";
  if (status === "draft" || !status) return "草稿";
  return status;
}

function getRuntimeModeLabel(mode?: string | null): string | null {
  if (!mode) return null;
  if (mode === "default") return "标准";
  if (mode === "deep_agent") return "深度代理";
  if (mode === "workflow") return "流程";
  return mode;
}

export function WorkflowDraftStatusPanel({
  isEditMode,
  skill,
  selectedVersion,
  selectedVersionId,
  latestPublishedVersion,
  isMetaOnlySave,
  draftValidationIssues,
  draftWarnings,
  error,
  hasUnsavedDraftChanges,
  publishBlockedByUnsavedChanges,
  onRequestRevertDraft,
}: WorkflowDraftStatusPanelProps) {
  return (
    <PageSectionCard
      title="草稿状态"
      description="右侧优先展示当前草稿的就绪度、风险提示和可回退操作。"
    >
      <div className="space-y-4 px-6 py-5">
        {isEditMode ? (
          <>
            <div className="flex flex-wrap gap-2">
              <Badge variant={skill?.status === "published" ? "success" : "outline"}>
                技能 {getSkillStatusLabel(skill?.status)}
              </Badge>
              {selectedVersion?.is_published ? <Badge variant="success">版本已发布</Badge> : null}
              {getRuntimeModeLabel(selectedVersion?.runtime_mode) ? (
                <Badge variant="secondary">{getRuntimeModeLabel(selectedVersion?.runtime_mode)}</Badge>
              ) : null}
              {latestPublishedVersion && latestPublishedVersion.skill_version_id !== selectedVersionId ? (
                <Badge variant="outline">最新发布 {latestPublishedVersion.version_label}</Badge>
              ) : null}
            </div>

            {selectedVersion?.validation_messages?.length ? (
              <div className="rounded-lg border border-warning-border bg-warning-bg px-3 py-3 text-sm text-warning-fg">
                {selectedVersion.validation_messages
                  .map((item) => (typeof item === "string" ? item : String(item.message || item.code || "")))
                  .filter(Boolean)
                  .join("；")}
              </div>
            ) : null}
          </>
        ) : (
          <div className="rounded-lg border border-faint bg-secondary px-3 py-3 text-sm text-muted-foreground">
            第一次保存会自动创建技能和初始流程版本，然后跳转到完整的版本编辑页。
          </div>
        )}

        {isMetaOnlySave ? (
          <div className="rounded-lg border border-info-border bg-info-bg px-3 py-3 text-sm text-info-fg">
            当前只改了流程名称。保存时会直接更新技能信息，不会新建流程版本。
          </div>
        ) : draftValidationIssues.length > 0 ? (
          <div className="rounded-lg border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
            <p className="font-medium">当前草稿还不能保存，还需要补齐这些内容：</p>
            <div className="mt-2 space-y-1">
              {draftValidationIssues.slice(0, 6).map((message) => (
                <p key={message}>{message}</p>
              ))}
              {draftValidationIssues.length > 6 ? (
                <p>还有 {draftValidationIssues.length - 6} 项未展示。</p>
              ) : null}
            </div>
          </div>
        ) : (
          <div className="rounded-lg border border-success-border bg-success-bg px-3 py-3 text-sm text-success-fg">
            当前草稿已经准备好，可以保存为新版本。
          </div>
        )}

        {draftWarnings.length > 0 ? (
          <div className="rounded-lg border border-warning-border bg-warning-bg px-3 py-3 text-sm text-warning-fg">
            <p className="font-medium">保存前建议再确认这些风险：</p>
            <div className="mt-2 space-y-1">
              {draftWarnings.slice(0, 4).map((message) => (
                <p key={message}>{message}</p>
              ))}
              {draftWarnings.length > 4 ? (
                <p>还有 {draftWarnings.length - 4} 项未展示。</p>
              ) : null}
            </div>
          </div>
        ) : null}

        {error ? (
          <div className="rounded-lg border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
            {error}
          </div>
        ) : null}

        {isEditMode && hasUnsavedDraftChanges && selectedVersion ? (
          <Button variant="ghost" className="w-full" onClick={onRequestRevertDraft}>
            <Eraser className="h-4 w-4" />
            还原到 {selectedVersion.version_label}
          </Button>
        ) : null}

        {isEditMode && publishBlockedByUnsavedChanges ? (
          <div className="rounded-lg border border-warning-border bg-warning-bg px-3 py-3 text-sm text-warning-fg">
            当前编辑区还有未保存的流程修改。请先保存成新版本，再发布你刚保存的版本，避免误把旧版本当成当前草稿发布出去。
          </div>
        ) : null}
      </div>
    </PageSectionCard>
  );
}

export default WorkflowDraftStatusPanel;
