"use client";

import type { LaunchContract, PreferredEntryShell } from "@/lib/api";

function isPreferredEntryShell(value: unknown): value is PreferredEntryShell {
  return value === "chat" || value === "general_run" || value === "case_workspace";
}

export function getSkillPrimaryRunHref(
  skillId: string,
  shellOrLaunch?: PreferredEntryShell | LaunchContract | null,
  fallbackLaunchContract?: LaunchContract | null,
): string {
  void fallbackLaunchContract;

  if (isPreferredEntryShell(shellOrLaunch)) {
    if (shellOrLaunch === "chat") {
      return `/skills/${skillId}/chat`;
    }
    if (shellOrLaunch === "case_workspace") {
      return `/skills/${skillId}/case`;
    }
    return `/skills/${skillId}/run`;
  }
  return `/skills/${skillId}/run`;
}

export function getSkillEntryShellLabel(
  preferredEntryShell?: PreferredEntryShell | null,
  launchContract?: LaunchContract | null,
): string | null {
  void launchContract;

  if (preferredEntryShell === "chat") {
    return "对话";
  }
  if (preferredEntryShell === "case_workspace") {
    return "工作台";
  }
  if (preferredEntryShell === "general_run") {
    return "分析";
  }
  return null;
}
