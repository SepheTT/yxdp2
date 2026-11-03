import type { ProductCapabilityEntry } from "@/lib/product-capabilities";

export const MANAGEMENT_NAV_GROUPS = [
  { id: "people", title: "人员与权限", entryIds: ["people.users", "people.departments"] },
  { id: "platform", title: "平台与集成", entryIds: ["platform.branding", "platform.settings", "platform.external_connections", "platform.external_apis", "platform.external_tenants", "platform.nanobot"] },
  { id: "operations", title: "运维与审计", entryIds: ["operations.audits", "operations.runtime_diagnostics", "operations.api_readiness", "operations.offline_delivery", "agent_admin.sandbox_settings"] },
];

export function managementGroupEntries(entries: ProductCapabilityEntry[], group: Pick<typeof MANAGEMENT_NAV_GROUPS[number], "id" | "entryIds">): ProductCapabilityEntry[] {
  const byId = new Map(entries.map(entry => [entry.id, entry]));
  const ordered = group.entryIds.map(id => byId.get(id)).filter((entry): entry is ProductCapabilityEntry => Boolean(entry));
  const included = new Set(ordered.map(entry => entry.id));
  return [...ordered, ...entries.filter(entry => !included.has(entry.id) && (entry.managementGroup ?? entry.ownerDomain) === group.id)];
}
