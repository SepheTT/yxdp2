"use client";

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
import { Save, Upload, Loader2, ArrowLeft, FlaskConical } from "lucide-react";
import Link from "next/link";
import type { SkillItem, SkillVersion } from "@/lib/api";

// ─── Types ───────────────────────────────────────────────────────────

type EditorHeaderProps = {
  skill: SkillItem;
  versions: SkillVersion[];
  selectedVersionId: string;
  onVersionChange: (id: string) => void;
  onSave: () => void;
  onPublish: () => void;
  saving: boolean;
  publishing: boolean;
  skillName: string;
  onNameChange: (name: string) => void;
  backHref?: string;
};

// ─── Component ───────────────────────────────────────────────────────

export default function EditorHeader({
  skill,
  versions,
  selectedVersionId,
  onVersionChange,
  onSave,
  onPublish,
  saving,
  publishing,
  skillName,
  onNameChange,
  backHref = "/skills",
}: EditorHeaderProps) {
  const profileLabel =
    skill.execution_profile === "medical_strict" ? "医学" : "通用";
  const profileVariant =
    skill.execution_profile === "medical_strict" ? "destructive" : "secondary";

  return (
    <div className="flex items-center gap-3 px-4 py-3 border-b border-zinc-200 bg-white sticky top-0 z-10">
      <SidebarTrigger className="h-8 w-8 md:hidden shrink-0" />

      {/* Back button */}
      <Link href={backHref} className="shrink-0">
        <Button variant="ghost" size="icon" className="h-8 w-8">
          <ArrowLeft className="h-4 w-4" />
        </Button>
      </Link>

      {/* Editable name */}
      <Input
        className="h-8 text-sm font-semibold w-48 border-transparent hover:border-zinc-200 focus:border-zinc-300 transition-colors"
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
                  <span className="ml-1.5 text-green-600 text-[10px]">
                    published
                  </span>
                )}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        {/* Eval button */}
        <Link href={`/skill-studio/eval/${skill.skill_id}`}>
          <Button variant="outline" size="sm" className="h-8">
            <FlaskConical className="h-3.5 w-3.5 mr-1.5" />
            评测
          </Button>
        </Link>

        {/* Save button */}
        <Button
          variant="outline"
          size="sm"
          onClick={onSave}
          disabled={saving}
          className="h-8"
        >
          {saving ? (
            <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />
          ) : (
            <Save className="h-3.5 w-3.5 mr-1.5" />
          )}
          保存
        </Button>

        {/* Publish button */}
        <Button
          size="sm"
          onClick={onPublish}
          disabled={publishing || !selectedVersionId}
          className="h-8"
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
