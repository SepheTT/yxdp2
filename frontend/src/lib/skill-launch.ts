"use client";

import type { LaunchContract } from "@/lib/api";

export function isWorkspaceLaunch(launchContract?: LaunchContract | null): boolean {
  return launchContract?.mode === "workspace";
}

export function getSkillPrimaryRunHref(
  skillId: string,
  launchContract?: LaunchContract | null,
): string {
  if (isWorkspaceLaunch(launchContract)) {
    return `/skills/${skillId}/workspace`;
  }
  return `/skills/${skillId}/run`;
}
