"use client";

import type { LaunchContract, PreferredEntryShell } from "@/lib/api";

type LegacyPreferredEntryShell = PreferredEntryShell | "general_run";

function isPreferredEntryShell(value: unknown): value is LegacyPreferredEntryShell {
  return value === "chat" || value === "general_run" || value === "case_workspace";
}

function resolveShellFromLaunchContract(
  launchContract?: LaunchContract | null,
): PreferredEntryShell | null {
  if (!launchContract) {
    return null;
  }
  if (launchContract.mode === "chat") {
    return "chat";
  }
  if (launchContract.mode === "workspace") {
    return "case_workspace";
  }
  return null;
}

export function getSkillPrimaryRunHref(
  skillId: string,
  shellOrLaunch?: PreferredEntryShell | LaunchContract | "general_run" | null,
  fallbackLaunchContract?: LaunchContract | null,
): string {
  if (isPreferredEntryShell(shellOrLaunch)) {
    if (shellOrLaunch === "chat" || shellOrLaunch === "general_run") {
      return `/skills/${skillId}/chat`;
    }
    if (shellOrLaunch === "case_workspace") {
      return `/skills/${skillId}/case`;
    }
  }
  const resolvedShell =
    resolveShellFromLaunchContract(
      isPreferredEntryShell(shellOrLaunch) ? fallbackLaunchContract : shellOrLaunch,
    ) ?? resolveShellFromLaunchContract(fallbackLaunchContract);
  if (resolvedShell === "chat") {
    return `/skills/${skillId}/chat`;
  }
  if (resolvedShell === "case_workspace") {
    return `/skills/${skillId}/case`;
  }
  return `/skills/${skillId}/run`;
}

export function getSkillEntryShellLabel(
  preferredEntryShell?: PreferredEntryShell | "general_run" | null,
  launchContract?: LaunchContract | null,
): string | null {
  const resolvedShell =
    preferredEntryShell === "general_run"
      ? "chat"
      : preferredEntryShell ?? resolveShellFromLaunchContract(launchContract);

  if (resolvedShell === "chat") {
    return "对话";
  }
  if (resolvedShell === "case_workspace") {
    return "工作台";
  }
  return null;
}
