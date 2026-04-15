"use client";

import { useMemo, useState } from "react";
import { AlertTriangle, Check, ChevronsUpDown, Loader2, Sparkles, X } from "lucide-react";
import { toast } from "sonner";

import {
  updateSessionDefaultSkill,
  type ChatSession,
  type SkillItem,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

function formatSkillVersionLabel(skill: SkillItem | null | undefined): string | null {
  if (!skill) return null;
  if (skill.published_version) return `v${skill.published_version}`;
  if (skill.current_version) return "草稿";
  return null;
}

type SkillContextBadgeProps = {
  sessionId: string;
  session: ChatSession;
  skills: SkillItem[];
  onSessionUpdate: (session: ChatSession) => void;
  className?: string;
};

export function SkillContextBadge({
  sessionId,
  session,
  skills,
  onSessionUpdate,
  className,
}: SkillContextBadgeProps) {
  const [saving, setSaving] = useState(false);

  const availableSkills = useMemo(() => {
    return skills
      .filter((skill) => skill.execution_profile === "general_flexible" && skill.status === "published")
      .sort((a, b) => a.skill_name.localeCompare(b.skill_name, "zh-CN"));
  }, [skills]);

  const currentSkill = useMemo(() => {
    return availableSkills.find((skill) => skill.skill_id === session.default_skill_id) ?? null;
  }, [availableSkills, session.default_skill_id]);

  const currentVersionLabel = formatSkillVersionLabel(currentSkill);
  const hasDefaultSkill = !!session.default_skill_id;
  const isUnavailable = session.default_skill_status === "unavailable";

  async function handleChange(skillId: string | null): Promise<void> {
    if (saving) return;
    if (skillId === (session.default_skill_id ?? null)) return;

    setSaving(true);
    try {
      const updated = await updateSessionDefaultSkill(sessionId, skillId);
      onSessionUpdate({
        ...session,
        ...updated,
      });
      if (skillId) {
        toast.success(`默认技能已切换为 ${updated.default_skill_name || "已选技能"}`);
      } else {
        toast.success("已清除默认技能");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新默认技能失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          disabled={saving}
          className={cn(
            "h-8 max-w-full justify-start gap-2 rounded-full border-border bg-white px-3 text-xs",
            isUnavailable && "border-warning-border bg-warning-bg text-warning-fg hover:bg-warning-bg",
            className,
          )}
        >
          {saving ? (
            <Loader2 className="size-3.5 animate-spin" />
          ) : isUnavailable ? (
            <AlertTriangle className="size-3.5" />
          ) : (
            <Sparkles className="size-3.5" />
          )}
          <span className="truncate">
            {hasDefaultSkill
              ? session.default_skill_name || "默认技能"
              : "设置默认技能"}
          </span>
          {currentVersionLabel ? (
            <span className="hidden text-[11px] text-muted-foreground sm:inline">
              {currentVersionLabel}
            </span>
          ) : null}
          {isUnavailable ? (
            <span className="hidden text-[11px] sm:inline">
              不可用
            </span>
          ) : null}
          <ChevronsUpDown className="size-3.5 opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72">
        <DropdownMenuLabel>默认技能</DropdownMenuLabel>
        {hasDefaultSkill ? (
          <DropdownMenuItem
            className="justify-between"
            onClick={() => void handleChange(null)}
          >
            <span className="flex items-center gap-2">
              <X className="size-4" />
              清除默认技能
            </span>
          </DropdownMenuItem>
        ) : (
          <DropdownMenuItem disabled>当前未设置默认技能</DropdownMenuItem>
        )}
        <DropdownMenuSeparator />
        {availableSkills.length === 0 ? (
          <DropdownMenuItem disabled>暂无可用的通用技能</DropdownMenuItem>
        ) : (
          availableSkills.map((skill) => {
            const selected = skill.skill_id === session.default_skill_id;
            return (
              <DropdownMenuItem
                key={skill.skill_id}
                className="justify-between"
                onClick={() => void handleChange(skill.skill_id)}
              >
                <span className="min-w-0">
                  <span className="block truncate">{skill.skill_name}</span>
                  <span className="block text-[11px] text-muted-foreground">
                    {formatSkillVersionLabel(skill) ?? "已发布"}
                  </span>
                </span>
                {selected ? <Check className="size-4 shrink-0" /> : null}
              </DropdownMenuItem>
            );
          })
        )}
        {isUnavailable ? (
          <>
            <DropdownMenuSeparator />
            <div className="px-2 py-1.5 text-xs text-warning-fg">
              当前默认技能已不可用。你可以重新选择一个，或清除默认设置。
            </div>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export default SkillContextBadge;
