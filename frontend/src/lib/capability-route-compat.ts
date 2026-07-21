const CAPABILITY_RELATIONS = new Set(["created", "installed", "system", "shared"]);

function firstValue(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

export function buildAgentsRedirectHref(
  searchParams: Record<string, string | string[] | undefined> = {},
): string {
  const target = new URLSearchParams({ presentation: "agent" });
  const q = firstValue(searchParams.q)?.trim();
  const category = firstValue(searchParams.category)?.trim();
  const relation = firstValue(searchParams.relation) ?? firstValue(searchParams.filter);
  const page = Number.parseInt(firstValue(searchParams.page) ?? "", 10);

  if (q) target.set("q", q);
  if (category && category !== "all") target.set("category", category);
  if (relation && CAPABILITY_RELATIONS.has(relation)) target.set("relation", relation);
  if (Number.isFinite(page) && page > 1) target.set("page", String(page));
  return `/my-skills?${target.toString()}`;
}

export function buildWritingRedirectHref(): string {
  return "/my-skills?presentation=skill&q=%E5%86%99%E4%BD%9C";
}

export function safeCapabilityReturnTo(value: string | null | undefined): string {
  if (!value) return "/my-skills?presentation=agent";
  if (!value.startsWith("/my-skills") || value.startsWith("//")) {
    return "/my-skills?presentation=agent";
  }
  return value;
}
