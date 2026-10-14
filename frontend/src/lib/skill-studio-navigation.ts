import type { SkillItem } from "@/lib/api";

const STUDIO_RETURN_FALLBACK = "/skill-studio";
const STUDIO_CONTEXT_PARAMS = ["returnTo", "editorHref", "from", "scope", "skill"];

function normalizeAllowedHref(
  rawHref: string | null | undefined,
  fallbackHref: string,
  allowedPrefixes: string[],
): string {
  if (!rawHref) {
    return fallbackHref;
  }

  if (!rawHref.startsWith("/")) {
    return fallbackHref;
  }

  try {
    const url = new URL(rawHref, "https://codex.local");
    const normalized = `${url.pathname}${url.search}${url.hash}`;
    if (allowedPrefixes.some((prefix) => url.pathname === prefix || url.pathname.startsWith(`${prefix}/`))) {
      return normalized;
    }
  } catch {
    // ignore parse error and fall back below
  }

  return fallbackHref;
}

export function normalizeStudioReturnHref(rawHref: string | null | undefined): string {
  return normalizeAllowedHref(rawHref, STUDIO_RETURN_FALLBACK, [
    "/skill-studio",
    "/skills",
    "/my-skills",
    "/skill-packages",
    "/agents",
    "/releases",
    "/skill-platform/capabilities",
  ]);
}

export function normalizeStudioEditorHref(
  skillId: string,
  rawHref: string | null | undefined,
  fallbackHref?: string | null | undefined,
): string {
  const allowedPrefixes = [
    `/skill-studio/prompt/${skillId}`,
    `/skill-studio/flow/${skillId}`,
    `/skill-studio/chart/${skillId}`,
    `/skills/${skillId}/edit`,
  ];
  const defaultFallback = `/skills/${skillId}/edit`;
  const fallback = normalizeAllowedHref(fallbackHref, defaultFallback, allowedPrefixes);
  return normalizeAllowedHref(rawHref, fallback, allowedPrefixes);
}

export function withStudioReturnTo(
  href: string,
  studioReturnHref: string,
): string {
  const normalizedStudioReturnHref = normalizeStudioReturnHref(studioReturnHref);
  const url = new URL(href, "https://codex.local");
  url.searchParams.set("returnTo", normalizedStudioReturnHref);
  return `${url.pathname}${url.search}${url.hash}`;
}

export function buildEvalWorkbenchHref(
  skillId: string,
  studioReturnHref: string | null | undefined,
  editorHref: string | null | undefined,
): string {
  return withStudioEvalContext(
    `/skill-studio/eval/${skillId}`,
    skillId,
    studioReturnHref,
    editorHref,
  );
}

export function withStudioEvalContext(
  href: string,
  skillId: string,
  studioReturnHref: string | null | undefined,
  editorHref: string | null | undefined,
): string {
  const url = new URL(href, "https://codex.local");
  const params = new URLSearchParams(url.search);
  params.set("returnTo", normalizeStudioReturnHref(studioReturnHref));
  params.set("editorHref", normalizeStudioEditorHref(skillId, editorHref));
  url.search = params.toString();
  return `${url.pathname}${url.search}${url.hash}`;
}

export function buildStudioReturnView(
  pathname: string,
  rawSearchParams: string | URLSearchParams,
): string {
  const params = new URLSearchParams(
    typeof rawSearchParams === "string" ? rawSearchParams : rawSearchParams.toString(),
  );

  for (const key of STUDIO_CONTEXT_PARAMS) {
    params.delete(key);
  }

  const query = params.toString();
  return query ? `${pathname}?${query}` : pathname;
}

export function isWorkflowStudioSkill(skill: SkillItem): boolean {
  return skill.skill_category === "workflow";
}

export function isChartStudioSkill(skill: SkillItem): boolean {
  return (skill.execution_profile === "medical_strict"
      && (skill.runtime_adapter === "clinical_case"
        || skill.runtime_adapter === "clinical_event"
        || skill.runtime_adapter === "clinical_table_batch"));
}

export function getSkillStudioEditorHref(skill: SkillItem): string {
  if (isWorkflowStudioSkill(skill)) {
    return `/skill-studio/flow/${skill.skill_id}`;
  }
  if (isChartStudioSkill(skill)) {
    return `/skill-studio/chart/${skill.skill_id}`;
  }
  return `/skill-studio/prompt/${skill.skill_id}`;
}

export function getSkillStudioProductProfileHref(skillId: string): string {
  return `/skill-studio/prompt/${skillId}?tab=product`;
}

export function getLegacySkillStudioEntryHref(
  skill: SkillItem,
  requestedTab: string | null | undefined,
): string {
  if (requestedTab === "product") {
    return getSkillStudioProductProfileHref(skill.skill_id);
  }
  if (requestedTab === "external-api") {
    return `/skill-studio/prompt/${skill.skill_id}?tab=external-api`;
  }
  return getSkillStudioEditorHref(skill);
}

export function getSkillStudioEditorLabel(skill: SkillItem): string {
  if (isWorkflowStudioSkill(skill)) {
    return "流程";
  }
  if (isChartStudioSkill(skill)) {
    return "工作台";
  }
  return "编辑";
}

/** Identifiers come from the durable host context, never from a free return URL. */
export function workflowChildFormHref(parentId: string, contextId: string, childId: string): string {
  const params = new URLSearchParams({ draft_id: childId, workflow_parent: parentId, workflow_context: contextId });
  return `/skill-studio/create?${params}`;
}
export function workflowParentFormHref(parentId: string): string {
  return `/skill-studio/create?${new URLSearchParams({ draft_id: parentId })}`;
}
export function workflowSavedVersionHref(skillId: string, versionId: string): string {
  return `/skill-studio/flow/${encodeURIComponent(skillId)}?${new URLSearchParams({ version_id: versionId })}`;
}

export function workflowCardEditingHref(skillId: string, versionId: string): string {
  return `/skill-studio/create?${new URLSearchParams({ mode: 'workflow', skill_id: skillId, version_id: versionId })}`;
}

/** Same local-route normalization used by Studio, with run-entry destinations. */
export function normalizeRunReturnHref(rawHref: string | null | undefined): string {
  if (rawHref?.startsWith('//') || rawHref?.includes('\\')) return '/skill-runs';
  return normalizeAllowedHref(rawHref, '/skill-runs', [
    '/', '/skill-runs', '/chat', '/skills', '/my-skills', '/agents', '/scheduled-tasks',
    '/external-apis', '/skill-studio', '/patient-records', '/general-tasks', '/audits',
  ]);
}

export function skillRunDetailHref(runId: string, returnTo: string): string {
  return `/skill-runs/${encodeURIComponent(runId)}?returnTo=${encodeURIComponent(normalizeRunReturnHref(returnTo))}`;
}
