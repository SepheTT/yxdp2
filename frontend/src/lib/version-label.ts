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
