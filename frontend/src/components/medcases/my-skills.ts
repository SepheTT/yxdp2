import { listAgentGroups, listCapabilityLibrary, type AgentGroup } from "@/lib/api";

export type SkillOption = { skill_id: string; skill_name: string; description?: string | null; category?: string | null };

/** Same list as /my-skills?kind=skill. */
export async function loadMySkills(): Promise<SkillOption[]> {
  const options: SkillOption[] = [];
  for (let page = 1; ; page++) {
    const res = await listCapabilityLibrary({ kind: "skill", lifecycle: "active", sort: "updated_at", page, page_size: 48 });
    options.push(...res.items.map((item) => ({
      skill_id: item.skill_id, skill_name: item.display.name,
      description: item.display.description, category: item.display.category,
    })));
    if (!res.items.length || options.length >= res.total) return options;
  }
}

export async function loadEnabledGroups(): Promise<AgentGroup[]> {
  const groups: AgentGroup[] = [];
  for (let page = 1; ; page++) {
    const res = await listAgentGroups({ status: 1, page, page_size: 100 });
    groups.push(...res.items);
    if (!res.items.length || groups.length >= res.total) return groups;
  }
}

/** "YYYY-MM-DDTHH:mm" entered as Beijing time → ISO string with timezone. */
export function beijingISO(value: string): string | null {
  if (!value) return null;
  return new Date(`${value.length === 16 ? `${value}:00` : value}+08:00`).toISOString();
}

export function formatBeijing(value: string | null): string {
  if (!value) return "-";
  return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", dateStyle: "short", timeStyle: "medium" })
    .format(new Date(value));
}
