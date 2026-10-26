// Shared stylesheet for the workflow canvas routes in Skill Studio.
import "@xyflow/react/dist/style.css";

import { notFound } from "next/navigation";
import { getFeatureFlagsServerSide } from "@/lib/api";

export default async function SkillStudioLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  // Playwright/local workflow-editor smoke runs can force-open Skill Studio
  // without depending on remote feature-flag state.
  if (
    process.env.FORCE_SKILL_STUDIO === "true"
    || process.env.AUTH_DEBUG_MODE === "true"
  ) {
    return <>{children}</>;
  }

  const flags = await getFeatureFlagsServerSide();

  if (!flags.skill_studio) {
    notFound();
  }

  return <>{children}</>;
}
