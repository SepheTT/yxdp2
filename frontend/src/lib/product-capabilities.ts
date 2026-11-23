import registryDocument from "./product-capability-registry.json";

export type ProductRole = "viewer" | "member" | "admin";
export type ProductAccessProfile = "standard" | "chat_first";
export type ProductResponsibility = "department_head" | "clinical_reviewer";
export type ProductOwnerDomain =
  | "home"
  | "agents"
  | "tasks"
  | "knowledge"
  | "patient_records"
  | "people"
  | "agent_admin"
  | "knowledge_admin"
  | "platform"
  | "operations";
export type FeatureFlagFailurePolicy = "fallback_legacy" | "last_known_good" | "disabled";
export type ProductEntrySurface =
  | "public"
  | "sidebar"
  | "header"
  | "profile_menu"
  | "management_directory"
  | "global_search"
  | "contextual"
  | "compatibility";

export type ProductCapabilityEntry = {
  id: string;
  label: string;
  description: string;
  route: string;
  sourceFile: string;
  ownerDomain: ProductOwnerDomain;
  audience: ProductRole[];
  requiredCapabilities?: ProductResponsibility[];
  accessProfiles?: ProductAccessProfile[];
  featureFlag?: string;
  featureFlagFailurePolicy?: FeatureFlagFailurePolicy;
  searchableKeywords: string[];
  parentId?: string;
  showInPrimaryNav: boolean;
  showInManagementDirectory: boolean;
  managementGroup?: ProductOwnerDomain;
  showInGlobalSearch: boolean;
  entrySurface: ProductEntrySurface;
  fallbackRoute?: string;
  backendPolicyRef: string;
  compatibility?: boolean;
};

type ProductCapabilityRegistryDocument = {
  schemaVersion: "product_capability_registry_v1";
  entries: ProductCapabilityEntry[];
};

export type ProductAccessContext = {
  role: ProductRole;
  accessProfile?: ProductAccessProfile;
  isDepartmentHead?: boolean;
  isClinicalReviewer?: boolean;
  featureFlags?: Record<string, boolean>;
};

export const PRODUCT_CAPABILITY_REGISTRY = registryDocument as ProductCapabilityRegistryDocument;
export const PRODUCT_CAPABILITIES = PRODUCT_CAPABILITY_REGISTRY.entries;

const CAPABILITIES_BY_ID = new Map(PRODUCT_CAPABILITIES.map((entry) => [entry.id, entry]));

function normalizePathname(pathname: string): string {
  const clean = pathname.split("?")[0]?.split("#")[0] || "/";
  if (clean === "/") return clean;
  return clean.replace(/\/+$/, "") || "/";
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function routePattern(route: string): RegExp {
  if (route === "/") return /^\/$/;
  const segments = route.split("/").filter(Boolean);
  const pattern = segments.map((segment) => {
    if (/^\[\[\.\.\..+\]\]$/.test(segment)) return "(?:/.+)?";
    if (/^\[\.\.\..+\]$/.test(segment)) return "/.+";
    if (/^\[.+\]$/.test(segment)) return "/[^/]+";
    return `/${escapeRegExp(segment)}`;
  }).join("");
  return new RegExp(`^${pattern}/?$`);
}

function routeSpecificity(route: string): number {
  return route.split("/").filter(Boolean).reduce((score, segment) => (
    score + (/^\[/.test(segment) ? 1 : 10)
  ), 0);
}

const ROUTE_MATCHERS = PRODUCT_CAPABILITIES
  .map((entry) => ({ entry, pattern: routePattern(entry.route), specificity: routeSpecificity(entry.route) }))
  .sort((a, b) => b.specificity - a.specificity || b.entry.route.length - a.entry.route.length);

export function getProductCapability(id: string): ProductCapabilityEntry | undefined {
  return CAPABILITIES_BY_ID.get(id);
}

export function matchProductCapability(pathname: string): ProductCapabilityEntry | undefined {
  const normalized = normalizePathname(pathname);
  const exact = ROUTE_MATCHERS.find(({ pattern }) => pattern.test(normalized))?.entry;
  if (exact) return exact;
  return PRODUCT_CAPABILITIES
    .filter((entry) => !entry.route.includes("[") && entry.route !== "/")
    .sort((a, b) => b.route.length - a.route.length)
    .find((entry) => normalized.startsWith(`${entry.route}/`));
}

export function canAccessProductCapability(
  entry: ProductCapabilityEntry,
  context: ProductAccessContext,
): boolean {
  if (!entry.audience.includes(context.role)) return false;
  if (["knowledge_admin.vocabulary", "knowledge.rule_assets"].includes(entry.id)
      && context.role !== "admin" && !context.isClinicalReviewer) return false;
  if (context.featureFlags && entry.featureFlag && context.featureFlags[entry.featureFlag] !== true) {
    return false;
  }
  if (entry.accessProfiles?.length && !entry.accessProfiles.includes(context.accessProfile ?? "standard")) {
    return false;
  }
  const required = entry.requiredCapabilities ?? [];
  if (required.includes("department_head") && !context.isDepartmentHead) return false;
  if (required.includes("clinical_reviewer") && !context.isClinicalReviewer) return false;
  return true;
}

export function getManagementCapabilities(context: ProductAccessContext): ProductCapabilityEntry[] {
  return PRODUCT_CAPABILITIES.filter((entry) => (
    entry.showInManagementDirectory && canAccessProductCapability(entry, context)
  ));
}

export function getSearchableProductCapabilities(
  query: string,
  context: ProductAccessContext,
  limit = 8,
): ProductCapabilityEntry[] {
  const normalized = query.trim().toLowerCase();
  if (!normalized) return [];
  return PRODUCT_CAPABILITIES
    .filter((entry) => entry.showInGlobalSearch && canAccessProductCapability(entry, context))
    .filter((entry) => [entry.label, entry.description, ...entry.searchableKeywords]
      .some((value) => value.toLowerCase().includes(normalized)))
    .slice(0, limit);
}

export function getCapabilityBreadcrumbs(entryOrId: ProductCapabilityEntry | string): ProductCapabilityEntry[] {
  const entry = typeof entryOrId === "string" ? getProductCapability(entryOrId) : entryOrId;
  if (!entry) return [];
  const chain: ProductCapabilityEntry[] = [];
  const seen = new Set<string>();
  let current: ProductCapabilityEntry | undefined = entry;
  while (current && !seen.has(current.id)) {
    chain.unshift(current);
    seen.add(current.id);
    current = current.parentId ? getProductCapability(current.parentId) : undefined;
  }
  return chain;
}

export function capabilityHasReachableEntry(entry: ProductCapabilityEntry): boolean {
  const seen = new Set<string>();
  let current: ProductCapabilityEntry | undefined = entry;
  while (current && !seen.has(current.id)) {
    seen.add(current.id);
    if (["public", "sidebar", "header", "profile_menu", "management_directory", "global_search"]
      .includes(current.entrySurface)) {
      return true;
    }
    current = current.parentId ? getProductCapability(current.parentId) : undefined;
  }
  return Boolean(entry.compatibility && entry.fallbackRoute);
}
