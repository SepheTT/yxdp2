import type { RuleCollectionOption } from "@/lib/api";

export function filterRuleCollectionsForSkill(
  collections: RuleCollectionOption[],
  capabilityType?: string | null,
): RuleCollectionOption[] {
  const normalizedCapabilityType = String(capabilityType ?? "").trim();
  return collections.filter((collection) => {
    if (String(collection.scope ?? "").trim() !== "case") {
      return false;
    }
    if (String(collection.status ?? "").trim() !== "published") {
      return false;
    }
    const collectionCapability = String(collection.capability_type ?? "").trim();
    if (!normalizedCapabilityType) {
      return collectionCapability.length === 0;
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
