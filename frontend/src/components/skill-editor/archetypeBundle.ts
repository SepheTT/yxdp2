import type { SkillVersion } from "@/lib/api";

type SkillVersionWithRawAuthoringBundle = SkillVersion & {
  authoring_bundle_json?: string | Record<string, unknown> | null;
};

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function parseJsonRecord(value: unknown): Record<string, unknown> {
  if (typeof value === "string" && value.trim()) {
    try {
      return asRecord(JSON.parse(value));
    } catch {
      return {};
    }
  }
  return asRecord(value);
}

function hasKeys(value: Record<string, unknown>): boolean {
  return Object.keys(value).length > 0;
}

export function readSkillVersionAuthoringBundle(version: SkillVersion | null | undefined): Record<string, unknown> {
  const direct = asRecord(version?.authoring_bundle);
  if (hasKeys(direct)) {
    return direct;
  }

  const raw = parseJsonRecord((version as SkillVersionWithRawAuthoringBundle | null | undefined)?.authoring_bundle_json);
  if (hasKeys(raw)) {
    return raw;
  }

  const runtimeBundle = asRecord(version?.runtime_bundle);
  const runtimeAuthoring = asRecord(runtimeBundle.authoring_bundle);
  return hasKeys(runtimeAuthoring) ? runtimeAuthoring : {};
}

export function skillVersionArchetype(version: SkillVersion | null | undefined): string {
  const bundleArchetype = String(readSkillVersionAuthoringBundle(version).archetype ?? "").trim();
  if (bundleArchetype) {
    return bundleArchetype;
  }
  return String(asRecord(version?.compiled_dsl).archetype ?? "").trim();
}
