import { listCapabilityLibrary } from "@/lib/api";
import { listAgentGroups, type AgentGroup } from "@/lib/hospital-api";

export type SkillOption = {
  skill_id: string; skill_name: string; description?: string | null; category?: string | null;
  version_label?: string | null; updated_at?: string | null;
};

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
      version_label: versionLabel(item.lifecycle?.runnable_version_number, item.lifecycle?.runnable_version_label),
      updated_at: item.updated_at ?? null,
    })));
    if (!res.items.length || fetched >= res.total) return options;
  }
}

/** 给药师看的版本号“vN”；作者写的内部标签（如 authoring-revise、package-…）不显示。 */
export function versionLabel(number?: number | null, label?: string | null): string | null {
  if (typeof number === "number" && number > 0) return `v${number}`;
  const text = (label || "").trim();
  return /^v?\d+(\.\d+)*$/i.test(text) ? (text.toLowerCase().startsWith("v") ? text.toLowerCase() : `v${text}`) : null;
}

/** 同名智能体的区分说明（版本、更新时间）；不同名的返回空串。 */
export function duplicateNameDetail(options: SkillOption[]): (option: SkillOption) => string {
  const counts = new Map<string, number>();
  for (const option of options) counts.set(option.skill_name, (counts.get(option.skill_name) || 0) + 1);
  return (option) => {
    if ((counts.get(option.skill_name) || 0) < 2) return "";
    const parts = [option.version_label ? `版本 ${option.version_label}` : "",
      option.updated_at ? `更新于 ${formatBeijing(option.updated_at)}` : ""].filter(Boolean);
    return parts.join(" · ") || `编号 ${option.skill_id.slice(0, 8)}`;
  };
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
