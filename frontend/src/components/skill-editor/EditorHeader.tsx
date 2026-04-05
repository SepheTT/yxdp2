"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { Save, Upload, Loader2, ArrowLeft, FlaskConical, RotateCcw, Check } from "lucide-react";
import Link from "next/link";
import type { SkillItem, SkillVersion } from "@/lib/api";
import { rollbackSkillVersion } from "@/lib/api";
import {
  buildEvalWorkbenchHref,
  normalizeStudioReturnHref,
  withStudioReturnTo,
} from "@/lib/skill-studio-navigation";

// ─── Types ───────────────────────────────────────────────────────────

type EditorHeaderProps = {
  skill: SkillItem;
  versions: SkillVersion[];
  selectedVersionId: string;
  onVersionChange: (id: string) => void;
  onSave: () => void;
  onPublish: (versionId: string) => void;
  onReload?: () => void;
  saving: boolean;
  publishing: boolean;
  skillName: string;
  onNameChange: (name: string) => void;
  backHref?: string;
  onBackClick?: () => void;
  hasUnsavedChanges?: boolean;
  isMedicalStrict?: boolean;
};

// ─── Component ───────────────────────────────────────────────────────

export default function EditorHeader({
  skill,
  versions,
  selectedVersionId,
  onVersionChange,
  onSave,
  onPublish,
  onReload,
  saving,
  publishing,
  skillName,
  onNameChange,
  backHref = "/skills",
  onBackClick,
  hasUnsavedChanges = false,
  isMedicalStrict = false,
}: EditorHeaderProps) {
  const [rollingBack, setRollingBack] = useState(false);

  const selectedVersion = versions.find((v) => v.skill_version_id === selectedVersionId);
  const publishedVersion = versions.find((v) => v.is_published);
  // Show rollback only when a non-published version is selected and there is a published version to rollback to
  const canRollback =
    selectedVersion &&
    publishedVersion &&
    !selectedVersion.is_published &&
    publishedVersion.skill_version_id !== selectedVersionId;

  async function handleRollback() {
    if (!selectedVersion) return;
    const confirmed = window.confirm(
      `确定要将发布版本回滚到 "${selectedVersion.version_label}" 吗？`
    );
    if (!confirmed) return;
    setRollingBack(true);
    try {
      await rollbackSkillVersion(
        skill.skill_id,
        selectedVersion.version_label,
        "从编辑器回滚"
      );
      onReload?.();
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "回滚失败");
    } finally {
      setRollingBack(false);
    }
  }

  const profileLabel =
    skill.execution_profile === "medical_strict" ? "医学" : "通用";
  const profileVariant =
    skill.execution_profile === "medical_strict" ? "destructive" : "secondary";
  const studioReturnHref = normalizeStudioReturnHref(backHref);
  const editorHref = backHref.startsWith("/skill-studio")
    ? withStudioReturnTo(`/skill-studio/prompt/${skill.skill_id}`, studioReturnHref)
    : `/skills/${skill.skill_id}/edit`;
  const evalHref = buildEvalWorkbenchHref(skill.skill_id, studioReturnHref, editorHref);

  return (
    <div className="flex items-center gap-3 px-4 py-3 border-b border-border bg-card sticky top-0 z-10">
      <SidebarTrigger className="h-8 w-8 md:hidden shrink-0" />

      {/* Back button */}
      {onBackClick ? (
        <Button variant="ghost" size="icon" className="h-8 w-8 shrink-0" aria-label="返回" onClick={onBackClick}>
          <ArrowLeft className="h-4 w-4" />
        </Button>
      ) : (
        <Link href={backHref} className="shrink-0">
          <Button variant="ghost" size="icon" className="h-8 w-8" aria-label="返回">
            <ArrowLeft className="h-4 w-4" />
          </Button>
        </Link>
      )}

      {/* Editable name */}
      <Input
        className="h-8 text-sm font-semibold w-48 border-transparent hover:border-border focus:border-border transition-colors"
        value={skillName}
        onChange={(e) => onNameChange(e.target.value)}
        placeholder="Skill 名称"
      />

      {/* Profile badge */}
      <Badge variant={profileVariant} className="shrink-0 text-xs">
        {profileLabel}
      </Badge>

      {/* Status badge */}
      <Badge
        variant={skill.status === "published" ? "default" : "outline"}
        className="shrink-0 text-xs"
      >
        {skill.status}
      </Badge>

      {/* Version selector */}
      <div className="ml-auto flex items-center gap-2">
        <Select value={selectedVersionId} onValueChange={onVersionChange}>
          <SelectTrigger className="h-8 w-56 text-xs">
            <SelectValue placeholder="选择版本" />
          </SelectTrigger>
          <SelectContent>
            {versions.map((v) => (
              <SelectItem
                key={v.skill_version_id}
                value={v.skill_version_id}
              >
                <span className="font-mono text-xs">
                  {v.version_label}
                </span>
                {v.is_published && (
                  <span className="ml-1.5 text-success-fg text-[10px]">
                    published
                  </span>
                )}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        {/* Rollback button (visible when selecting a non-published version) */}
        {canRollback && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleRollback}
            disabled={rollingBack}
            className="h-8 text-warning-fg border-warning-border hover:bg-warning-bg"
          >
            {rollingBack ? (
              <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />
            ) : (
              <RotateCcw className="h-3.5 w-3.5 mr-1.5" />
            )}
            回滚到此版本
          </Button>
        )}

        {/* Eval button */}
        <Link href={evalHref}>
          <Button variant="outline" size="sm" className="h-8">
            <FlaskConical className="h-3.5 w-3.5 mr-1.5" />
            评测
          </Button>
        </Link>

        {/* Save button */}
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={onSave}
          disabled={saving}
          className={`h-8 ${
            hasUnsavedChanges && !saving
              ? "border-warning-border text-warning-fg hover:bg-warning-bg"
              : ""
          }`}
          title={hasUnsavedChanges ? "有未保存的修改" : "所有修改已同步"}
        >
          {saving ? (
            <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />
          ) : hasUnsavedChanges ? (
            <Save className="h-3.5 w-3.5 mr-1.5" />
          ) : (
            <Check className="h-3.5 w-3.5 mr-1.5 text-success-fg" />
          )}
          {hasUnsavedChanges ? "保存" : "已同步"}
        </Button>

        {/* Publish button */}
        <Button
          type="button"
          size="sm"
          onClick={() => onPublish(selectedVersionId)}
          disabled={publishing || !selectedVersionId}
          className="h-8"
          data-testid="prompt-editor-publish-button"
          title={
            !selectedVersionId
              ? "请先选择一个版本"
              : isMedicalStrict
                ? "医学模式需先通过 Sandbox 验证才能发布"
                : hasUnsavedChanges
                  ? "建议先保存再发布"
                  : "发布当前版本"
          }
        >
          {publishing ? (
            <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />
          ) : (
            <Upload className="h-3.5 w-3.5 mr-1.5" />
          )}
          发布
        </Button>
      </div>
    </div>
  );
}
