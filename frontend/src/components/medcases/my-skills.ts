import { listCapabilityLibrary } from "@/lib/api";
import { listAgentGroups, type AgentGroup } from "@/lib/hospital-api";

export type SkillOption = { skill_id: string; skill_name: string; description?: string | null; category?: string | null };

export async function loadMySkills({ runnableOnly = false } = {}): Promise<SkillOption[]> {
  const options: SkillOption[] = [];
  let fetched = 0;
  for (let page = 1; ; page++) {
    const res = await listCapabilityLibrary({ kind: "skill", lifecycle: "active", sort: "updated_at", page, page_size: 48 });
    fetched += res.items.length;
    const items = runnableOnly
      ? res.items.filter((item) => item.availability.can_launch && item.resolved_version_id)
      : res.items;
    options.push(...items.map((item) => ({
      skill_id: item.skill_id, skill_name: item.display.name,
      description: item.display.description, category: item.display.category,
    })));
    if (!res.items.length || fetched >= res.total) return options;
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
