import type { ReviewListItem, SkillRunDetail } from "@/lib/api";

function cleanText(value: string | null | undefined): string {
  return String(value || "").trim();
}

function looksLikeMachineIdentifier(value: string): boolean {
  if (!value || /[\u4e00-\u9fff]/.test(value)) {
    return false;
  }
  return /^[a-z0-9]+(?:[_-][a-z0-9]+){2,}$/i.test(value);
}

function readableGeneralText(value: string): string {
  return looksLikeMachineIdentifier(value) ? "" : value;
}

export function getSkillRunDisplayTitle(record: ReviewListItem): string {
  const displayTitle = cleanText(record.display_title);
  if (displayTitle && (record.runner_scope !== "general" || !looksLikeMachineIdentifier(displayTitle))) {
    return displayTitle;
  }
  const caseName = cleanText(record.case_name);
  if (caseName && (record.runner_scope !== "general" || !looksLikeMachineIdentifier(caseName))) {
    return caseName;
  }
  return readableGeneralText(cleanText(record.skill_name)) || (record.runner_scope === "general" ? "能力运行" : "未命名运行");
}

export function getSkillRunDetailTitle(detail: Pick<SkillRunDetail, "capability_name" | "task_display_name">): string {
  const capability = readableGeneralText(cleanText(detail.capability_name));
  return (capability === "能力运行" ? "" : capability)
    || readableGeneralText(cleanText(detail.task_display_name))
    || "能力运行";
}

export function getSkillRunDisplaySubtitle(record: ReviewListItem): string {
  const subtitle = cleanText(record.display_subtitle);
  if (subtitle) {
    return subtitle;
  }
  if (record.runner_scope === "case") {
    return cleanText(record.patient_id_masked) || "病例运行";
  }
  return "能力运行";
}
