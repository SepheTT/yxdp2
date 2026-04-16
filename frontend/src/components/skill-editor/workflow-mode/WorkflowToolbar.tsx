"use client";

import Link from "next/link";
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
      return "创作中心";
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
  isEditMode: boolean;
  isAdmin: boolean;
  skillName: string;
  onSkillNameChange: (value: string) => void;
  createScope: WorkflowCatalogScope;
  onCreateScopeChange: (value: WorkflowCatalogScope) => void;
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
  isEditMode,
  isAdmin,
  skillName,
  onSkillNameChange,
  createScope,
  onCreateScopeChange,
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
  const selectedVersion = versions.find((item) => item.skill_version_id === selectedVersionId) ?? null;
  const selectedPackageSource = packageSourceLabel(selectedVersion?.package_source_type) ?? null;
  const selectedPackageRef = shortSourceRef(selectedVersion?.package_source_ref) ?? null;
  const compactMeta = [selectedPackageSource, selectedPackageRef].filter(Boolean).join(" · ");

  return (
    <div className="shrink-0 overflow-hidden rounded-[12px] border border-border-faint bg-white shadow-sm">
      <div className="flex flex-wrap items-center gap-2 px-3 py-2.5 xl:flex-nowrap">
        <Button variant="ghost" size="icon" className="h-8 w-8 shrink-0" aria-label="返回创作中心" onClick={onBackClick}>
          <ArrowLeft className="h-4 w-4" />
        </Button>

        <Input
          className="h-9 min-w-[220px] flex-[1_1_280px] text-sm font-semibold"
          value={skillName}
          onChange={(event) => onSkillNameChange(event.target.value)}
          placeholder="输入流程名称"
        />

        {isEditMode ? (
          <Select value={selectedVersionId || undefined} onValueChange={onVersionChange}>
            <SelectTrigger className="h-9 w-[186px] text-xs">
              <SelectValue placeholder="选择版本" />
            </SelectTrigger>
            <SelectContent>
              {versions.map((version) => (
                <SelectItem key={version.skill_version_id} value={version.skill_version_id}>
                  <span className="font-mono text-xs">{version.version_label}</span>
                  {version.is_published ? (
                    <span className="ml-1.5 text-[10px] text-success-fg">已发布</span>
                  ) : null}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : (
          <Select value={createScope} onValueChange={(value) => onCreateScopeChange(value as WorkflowCatalogScope)}>
            <SelectTrigger className="h-9 w-[146px] text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="user">个人流程</SelectItem>
              {isAdmin ? <SelectItem value="system">系统流程</SelectItem> : null}
            </SelectContent>
          </Select>
        )}

        <div className="hidden min-w-0 flex-1 items-center gap-2 text-[11px] text-muted-foreground xl:flex">
          {compactMeta ? <span className="truncate">{compactMeta}</span> : <span className="truncate">编排区会自动随窗口扩展，更多说明已收进设置。</span>}
        </div>

        <div className="ml-auto flex flex-wrap items-center justify-end gap-1.5">
          {selectedRuntimeMode && selectedRuntimeMode !== "workflow" ? (
            <Badge variant="outline" className="h-6 px-2 text-[11px]">
              {selectedRuntimeMode}
            </Badge>
          ) : null}
          <Badge variant={hasUnsavedDraftChanges ? "warning" : "secondary"} className="h-6 px-2 text-[11px]">
            {hasUnsavedDraftChanges ? "有未保存修改" : "已同步"}
          </Badge>

          <ToolbarAction tooltip="撤销 (Ctrl+Z)">
            <Button type="button" variant="ghost" size="icon" className="h-8 w-8" onClick={onUndo} disabled={!canUndo}>
              <Undo2 className="h-4 w-4" />
            </Button>
          </ToolbarAction>
          <ToolbarAction tooltip="重做 (Ctrl+Shift+Z)">
            <Button type="button" variant="ghost" size="icon" className="h-8 w-8" onClick={onRedo} disabled={!canRedo}>
              <Redo2 className="h-4 w-4" />
            </Button>
          </ToolbarAction>

          <ToolbarAction tooltip={saveHint}>
            <Button type="button" variant="outline" size="sm" className="h-9 px-3" onClick={onSave} disabled={saveDisabled}>
              {saveBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
              {saveLabel}
            </Button>
          </ToolbarAction>

          {isEditMode ? (
            <ToolbarAction tooltip={publishHint}>
              <Button
                type="button"
                size="sm"
                className="h-9 px-3"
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
                    <Button type="button" variant="outline" size="sm" className="h-9 px-3">
                      <Play className="h-4 w-4" />
                      {runLabel}
                    </Button>
                  </Link>
                ) : (
                  <Button type="button" variant="outline" size="sm" className="h-9 px-3" disabled>
                    <Play className="h-4 w-4" />
                    {runLabel}
                  </Button>
                )}
              </ToolbarAction>

              <ToolbarAction tooltip={debugHint}>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="h-8 w-8"
                  onClick={onOpenRuntimePanel}
                  disabled={debugDisabled}
                  data-testid="workflow-runtime-button"
                >
                  <Bug className="h-4 w-4" />
                </Button>
              </ToolbarAction>
            </>
          ) : null}

          <ToolbarAction tooltip={settingsHint}>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              onClick={onOpenSettings}
              data-testid="workflow-settings-button"
            >
              <Settings2 className="h-4 w-4" />
            </Button>
          </ToolbarAction>
        </div>
      </div>
    </div>
  );
}
