/**
 * How a stored Version label is shown to a normal user.
 *
 * The labels the authoring host writes are internal handles
 * ("authoring-draft-v1"), and a reader has no way to tell what they mean. Only
 * the display changes here: the stored label stays exactly as written, nothing
 * is migrated, and a label this table does not know is shown as stored rather
 * than renamed into something that might be wrong.
 */
const VERSION_LABEL_DISPLAY: Record<string, string> = {
  "authoring-draft-v1": "初版",
  "authoring-revise": "修订版",
};

export function versionLabelDisplay(label: string | null | undefined): string {
  const stored = String(label ?? "").trim();
  if (!stored) return "";
  return VERSION_LABEL_DISPLAY[stored] ?? stored;
}

export type VersionDisplayInput = {
  versionNumber?: number | null;
  createdAt?: string | null;
};

const shanghaiDate = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

export function formatVersionDate(createdAt?: string | null): string | null {
  const input = createdAt?.trim() ?? "";
  const match = /^(\d{4}-\d{2}-\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$/.exec(input);
  if (!match) return null;
  const date = new Date(match[1] + "T00:00:00Z");
  if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== match[1]) return null;
  if (!match[2]) {
    // Date-only and legacy local timestamps carry a calendar date, not an offset.
    if (input.length > 10 && !Number.isFinite(Date.parse(input.replace(" ", "T") + "+08:00"))) return null;
    return match[1].replace(/-/g, "/");
  }
  const instant = new Date(input.replace(" ", "T"));
  if (!Number.isFinite(instant.getTime())) return null;
  const parts = shanghaiDate.formatToParts(instant);
  return ["year", "month", "day"].map(type => parts.find(part => part.type === type)?.value).join("/");
}

export function formatVersionDisplay({ versionNumber, createdAt }: VersionDisplayInput): string | null {
  if (typeof versionNumber !== "number" || !Number.isSafeInteger(versionNumber) || versionNumber < 1) return null;
  const date = formatVersionDate(createdAt);
  return `第 ${versionNumber} 版${date ? `（${date}）` : ""}`;
}
