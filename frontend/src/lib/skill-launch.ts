"use client";

import {
  preferredEntryShellFromLaunchContract,
  type LaunchContract,
  type PreferredEntryShell,
  type SkillRunConfigV2,
} from "@/lib/api";

type LegacyPreferredEntryShell = PreferredEntryShell | "general_run";

/**
 * Use the host-resolved shell (skill_service.resolve_preferred_entry_shell),
 * just as default_agent_capability_service.resolve_default_agent_execution_route
 * does. Ordinary `chat` contracts still use child runs. Preserve the run
 * page's case-scope branch as well.
 */
export function isDedicatedSkillRunEntry(
  config?: Pick<SkillRunConfigV2, "skill_scope" | "preferred_entry_shell"> | null,
): boolean {
  return config?.preferred_entry_shell?.trim().toLowerCase() === "case_workspace"
    || config?.skill_scope === "case";
}

function isPreferredEntryShell(value: unknown): value is LegacyPreferredEntryShell {
  return value === "chat" || value === "general_run" || value === "case_workspace";
}

export function getSkillPrimaryRunHref(
  skillId: string,
  shellOrLaunch?: PreferredEntryShell | LaunchContract | "general_run" | null,
  fallbackLaunchContract?: LaunchContract | null,
): string {
  if (skillId === "platform-default-agent-chat") return "/chat";
  if (isPreferredEntryShell(shellOrLaunch)) {
    if (shellOrLaunch === "chat" || shellOrLaunch === "general_run") {
      return `/skills/${skillId}/run`;
    }
    if (shellOrLaunch === "case_workspace") {
      return `/skills/${skillId}/case`;
    }
  }
  const resolvedShell =
    preferredEntryShellFromLaunchContract(
      isPreferredEntryShell(shellOrLaunch) ? fallbackLaunchContract : shellOrLaunch,
    ) ?? preferredEntryShellFromLaunchContract(fallbackLaunchContract);
  if (resolvedShell === "chat") {
    return `/skills/${skillId}/run`;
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
      : preferredEntryShell ?? preferredEntryShellFromLaunchContract(launchContract);

  if (resolvedShell === "chat") {
    return null;
  }
  if (resolvedShell === "case_workspace") {
    return "病历处理";
  }
  return null;
}
