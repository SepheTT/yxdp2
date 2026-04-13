"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowLeft, Bug, Loader2, Play, Redo2, Save, Settings2, Undo2, Upload } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { SkillVersion } from "@/lib/api";
import type { WorkflowCatalogScope } from "./workflow-definition";

function packageSourceLabel(sourceType?: string | null): string | null {
  const value = String(sourceType ?? "").trim().toLowerCase();
  if (!value) return null;
  switch (value) {
    case "github":
      return "GitHub";
    case "upload_file":
      return "上传文件";
    case "studio":
      return "Studio";
    case "api":
      return "API";
    default:
      return sourceType ?? null;
  }
}

function shortSourceRef(sourceRef?: string | null): string | null {
  const value = String(sourceRef ?? "").trim();
  if (!value) return null;
  if (value.startsWith("http://") || value.startsWith("https://")) {
    return "ref:link";
  }
  return value.length > 12 ? `ref:${value.slice(0, 12)}…` : `ref:${value}`;
}

type WorkflowToolbarProps = {
  studioReturnHref: string;
  isEditMode: boolean;
  isAdmin: boolean;
  skillName: string;
  onSkillNameChange: (value: string) => void;
  createScope: WorkflowCatalogScope;
  onCreateScopeChange: (value: WorkflowCatalogScope) => void;
  workflowIntent: string;
  onWorkflowIntentChange: (value: string) => void;
  skillCode?: string | null;
  visibilityLabel: string;
  selectedVersionId: string;
  versions: SkillVersion[];
  onVersionChange: (value: string) => void;
  hasUnsavedDraftChanges: boolean;
  selectedRuntimeMode?: string | null;
  saveDisabled: boolean;
  saveBusy: boolean;
  saveLabel: string;
  saveHint?: string | null;
  onSave: () => void;
  publishDisabled: boolean;
  publishBusy: boolean;
  publishHint?: string | null;
  onPublish: () => void;
  runHref?: string | null;
  runLabel: string;
  runHint?: string | null;
  debugDisabled?: boolean;
  debugHint?: string | null;
  onOpenRuntimePanel?: () => void;
  canUndo?: boolean;
  canRedo?: boolean;
  onUndo?: () => void;
  onRedo?: () => void;
  settingsHint?: string | null;
  onOpenSettings?: () => void;
  onBackClick: () => void;
};

function ToolbarAction({
  tooltip,
  children,
}: {
  tooltip?: string | null;
  children: React.ReactNode;
}) {
  if (!tooltip) {
    return children;
  }

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span>{children}</span>
      </TooltipTrigger>
      <TooltipContent>
        <p>{tooltip}</p>
      </TooltipContent>
    </Tooltip>
  );
}

export function WorkflowToolbar({
  studioReturnHref,
  isEditMode,
  isAdmin,
  skillName,
  onSkillNameChange,
  createScope,
  onCreateScopeChange,
  workflowIntent,
  onWorkflowIntentChange,
  skillCode,
  visibilityLabel,
  selectedVersionId,
  versions,
  onVersionChange,
  hasUnsavedDraftChanges,
  selectedRuntimeMode,
  saveDisabled,
  saveBusy,
  saveLabel,
  saveHint,
  onSave,
  publishDisabled,
  publishBusy,
  publishHint,
  onPublish,
  runHref,
  runLabel,
  runHint,
  debugDisabled = false,
  debugHint,
  onOpenRuntimePanel,
  canUndo = false,
  canRedo = false,
  onUndo,
  onRedo,
  settingsHint,
  onOpenSettings,
  onBackClick,
}: WorkflowToolbarProps) {
  const [metaOpen, setMetaOpen] = useState(() => !isEditMode || Boolean(workflowIntent.trim()));
  const selectedVersion = versions.find((item) => item.skill_version_id === selectedVersionId) ?? null;
  const selectedPackageSource = packageSourceLabel(selectedVersion?.package_source_type);
  const selectedPackageRef = shortSourceRef(selectedVersion?.package_source_ref);

  return (
    <div className="shrink-0 overflow-hidden rounded-[12px] border border-border-faint bg-white shadow-sm">
      <div className="flex flex-wrap items-center gap-3 px-4 py-3">
        <Button variant="ghost" size="icon" className="h-9 w-9 shrink-0" aria-label="返回创作中心" onClick={onBackClick}>
          <ArrowLeft className="h-4 w-4" />
        </Button>

        <Input
          className="h-10 min-w-[220px] flex-1 text-sm font-semibold"
          value={skillName}
          onChange={(event) => onSkillNameChange(event.target.value)}
          placeholder="输入 workflow 名称"
        />

        {isEditMode ? (
          <Select value={selectedVersionId || undefined} onValueChange={onVersionChange}>
            <SelectTrigger className="h-10 w-[210px] text-xs">
              <SelectValue placeholder="选择版本" />
            </SelectTrigger>
            <SelectContent>
              {versions.map((version) => (
                <SelectItem key={version.skill_version_id} value={version.skill_version_id}>
                  <span className="font-mono text-xs">{version.version_label}</span>
                  {version.is_published ? (
                    <span className="ml-1.5 text-[10px] text-success-fg">published</span>
                  ) : null}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : (
          <Select value={createScope} onValueChange={(value) => onCreateScopeChange(value as WorkflowCatalogScope)}>
            <SelectTrigger className="h-10 w-[160px] text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="user">个人 workflow</SelectItem>
              {isAdmin ? <SelectItem value="system">系统 workflow</SelectItem> : null}
            </SelectContent>
          </Select>
        )}

        {!isEditMode ? (
          <Button
            type="button"
            variant={metaOpen ? "secondary" : "ghost"}
            size="sm"
            className="h-10 shrink-0"
            onClick={() => setMetaOpen((open) => !open)}
          >
            <Settings2 className="h-4 w-4" />
            用途说明
          </Button>
        ) : null}

        <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
          <Badge variant="outline">Flow Beta</Badge>
          {selectedRuntimeMode ? <Badge variant="secondary">{selectedRuntimeMode}</Badge> : null}
          {selectedVersion?.package_pack_format ? (
            <Badge variant="outline">{selectedVersion.package_pack_format}</Badge>
          ) : null}
          {selectedPackageSource ? <Badge variant="outline">{selectedPackageSource}</Badge> : null}
          {selectedPackageRef ? <Badge variant="outline">{selectedPackageRef}</Badge> : null}
          {selectedVersion?.package_id ? (
            <Link
              href={`/skill-packages/${selectedVersion.package_id}`}
              className="text-xs text-info-fg hover:underline"
            >
              Package {selectedVersion.package_id.slice(0, 8)}…
            </Link>
          ) : null}
          <Badge variant={hasUnsavedDraftChanges ? "warning" : "secondary"}>
            {hasUnsavedDraftChanges ? "有未保存修改" : "已同步"}
          </Badge>

          <ToolbarAction tooltip="撤销 (Ctrl+Z)">
            <Button type="button" variant="ghost" size="icon" className="h-10 w-10" onClick={onUndo} disabled={!canUndo}>
              <Undo2 className="h-4 w-4" />
            </Button>
          </ToolbarAction>
          <ToolbarAction tooltip="重做 (Ctrl+Shift+Z)">
            <Button type="button" variant="ghost" size="icon" className="h-10 w-10" onClick={onRedo} disabled={!canRedo}>
              <Redo2 className="h-4 w-4" />
            </Button>
          </ToolbarAction>

          <ToolbarAction tooltip={saveHint}>
            <Button type="button" variant="outline" size="sm" className="h-10" onClick={onSave} disabled={saveDisabled}>
              {saveBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
              {saveLabel}
            </Button>
          </ToolbarAction>

          {isEditMode ? (
            <ToolbarAction tooltip={publishHint}>
              <Button
                type="button"
                size="sm"
                className="h-10"
                onClick={onPublish}
                disabled={publishDisabled}
                data-testid="workflow-publish-button"
              >
                {publishBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
                发布
              </Button>
            </ToolbarAction>
          ) : null}

          {isEditMode ? (
            <>
              <ToolbarAction tooltip={runHint}>
                {runHref ? (
                  <Link href={runHref}>
                    <Button type="button" variant="outline" size="sm" className="h-10">
                      <Play className="h-4 w-4" />
                      {runLabel}
                    </Button>
                  </Link>
                ) : (
                  <Button type="button" variant="outline" size="sm" className="h-10" disabled>
                    <Play className="h-4 w-4" />
                    {runLabel}
                  </Button>
                )}
              </ToolbarAction>

              <ToolbarAction tooltip={debugHint}>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-10"
                  onClick={onOpenRuntimePanel}
                  disabled={debugDisabled}
                  data-testid="workflow-runtime-button"
                >
                  <Bug className="h-4 w-4" />
                  调试
                </Button>
              </ToolbarAction>

              <ToolbarAction tooltip={settingsHint}>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-10"
                  onClick={onOpenSettings}
                  data-testid="workflow-settings-button"
                >
                  <Settings2 className="h-4 w-4" />
                  设置
                </Button>
              </ToolbarAction>
            </>
          ) : null}
        </div>
      </div>

      {!isEditMode && metaOpen ? (
        <div className="grid gap-3 border-t border-border-faint bg-secondary px-4 py-4 lg:grid-cols-[220px_minmax(0,1fr)]">
          <div className="rounded-lg border border-border-faint bg-background px-4 py-4">
            <div className="text-xs font-medium tracking-wide text-muted-foreground">
              {isEditMode ? "当前 Skill" : "当前起草范围"}
            </div>
            <div className="mt-2 text-sm font-medium text-foreground">
              {isEditMode ? (skillCode || "-") : createScope === "system" ? "系统 workflow" : "个人 workflow"}
            </div>
            <div className="mt-2 text-xs leading-5 text-muted-foreground">
              {isEditMode
                ? `可见性：${visibilityLabel}`
                : createScope === "system"
                  ? "保存后会直接使用 system 子 Skill 目录。"
                  : "保存后会使用个人可用目录。"}
            </div>
            {isEditMode ? (
              <div className="mt-2 text-xs leading-5 text-muted-foreground">
                返回入口：<code className="rounded bg-muted px-1.5 py-0.5 text-[11px]">{studioReturnHref}</code>
              </div>
            ) : null}
          </div>

          <div className="space-y-2">
            <label className="text-xs font-medium text-muted-foreground">用途说明</label>
            <Textarea
              rows={3}
              value={workflowIntent}
              onChange={(event) => onWorkflowIntentChange(event.target.value)}
              placeholder="说明这个 workflow 负责串起哪些子 Skill、适合什么输入场景。"
            />
          </div>
        </div>
      ) : null}
    </div>
  );
}
