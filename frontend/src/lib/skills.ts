import type { SkillItem } from "@/lib/api";

export function isActivePublishedSkill(
  skill: Pick<SkillItem, "status" | "archived_at"> | null | undefined,
): boolean {
  return skill?.status === "published" && !String(skill.archived_at ?? "").trim();
}

export function isGeneralChatSkill(skill: SkillItem): boolean {
  return skill.execution_profile === "general_flexible" && isActivePublishedSkill(skill);
}

export function filterActivePublishedSkills<T extends Pick<SkillItem, "status" | "archived_at">>(
  skills: T[],
): T[] {
  return skills.filter(isActivePublishedSkill);
}
