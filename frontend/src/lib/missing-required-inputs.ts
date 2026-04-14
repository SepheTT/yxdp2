/**
 * Parse `missing_required_inputs` entries emitted by the reasoning-unit runtime.
 *
 * Current runtime format for missing section roles:
 *   "section:<semantic_role>:<display_name>"  e.g. "section:orders:医嘱单"
 *
 * Everything else (fact paths, ad-hoc keys) falls through to `others` so the
 * UI can still render it as a raw hint.
 */
export type MissingSection = {
  semanticRole: string;
  displayName: string;
};

export type ParsedMissingRequiredInputs = {
  sections: MissingSection[];
  others: string[];
};

export function parseMissingRequiredInputs(items: readonly string[]): ParsedMissingRequiredInputs {
  const sections: MissingSection[] = [];
  const others: string[] = [];

  for (const raw of items) {
    if (!raw.startsWith("section:")) {
      others.push(raw);
      continue;
    }
    // section:<role>:<display_name>  — display_name may itself contain ':'
    const rest = raw.slice("section:".length);
    const firstColon = rest.indexOf(":");
    if (firstColon <= 0 || firstColon === rest.length - 1) {
      // missing role or missing display_name → keep as-is for transparency
      others.push(raw);
      continue;
    }
    const semanticRole = rest.slice(0, firstColon);
    const displayName = rest.slice(firstColon + 1);
    if (!semanticRole || !displayName) {
      others.push(raw);
      continue;
    }
    sections.push({ semanticRole, displayName });
  }

  return { sections, others };
}

export function formatMissingSectionLabel(section: MissingSection): string {
  return `${section.displayName}(${section.semanticRole})`;
}
