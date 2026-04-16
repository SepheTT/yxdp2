import type { RuleCollectionOption } from "@/lib/api";

export function filterRuleCollectionsForSkill(
  collections: RuleCollectionOption[],
  options?: {
    capabilityFamily?: string | null;
    capabilityType?: string | null;
  },
): RuleCollectionOption[] {
  const normalizedCapabilityFamily = String(options?.capabilityFamily ?? "").trim();
  const normalizedCapabilityType = String(options?.capabilityType ?? "").trim();
  return collections.filter((collection) => {
    if (String(collection.scope ?? "").trim() !== "case") {
      return false;
    }
    if (String(collection.status ?? "").trim() !== "published") {
      return false;
    }
    const collectionFamily = String(collection.capability_family ?? "").trim();
    const collectionCapability = String(collection.capability_type ?? "").trim();
    if (normalizedCapabilityFamily) {
      if (collectionFamily) {
        return collectionFamily === normalizedCapabilityFamily;
      }
      if (normalizedCapabilityType) {
        return collectionCapability.length === 0 || collectionCapability === normalizedCapabilityType;
      }
      return collectionCapability.length === 0;
    }
    if (!normalizedCapabilityType) {
      return collectionFamily.length === 0 && collectionCapability.length === 0;
    }
    return collectionCapability.length === 0 || collectionCapability === normalizedCapabilityType;
  });
}

export function pruneSelectedRuleCollectionIds(
  selectedIds: string[],
  allowedCollections: RuleCollectionOption[],
): string[] {
  const allowedIds = new Set(allowedCollections.map((item) => item.collection_id));
  return selectedIds.filter((item) => allowedIds.has(item));
}
