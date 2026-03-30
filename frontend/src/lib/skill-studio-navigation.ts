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
  return normalizeAllowedHref(rawHref, STUDIO_RETURN_FALLBACK, ["/skill-studio"]);
}

export function normalizeStudioEditorHref(
  skillId: string,
  rawHref: string | null | undefined,
  fallbackHref?: string | null | undefined,
): string {
  const allowedPrefixes = [
    `/skill-studio/prompt/${skillId}`,
    `/skill-studio/flow/${skillId}`,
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
