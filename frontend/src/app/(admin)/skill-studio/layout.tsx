// React Flow's own stylesheet, loaded once for every Skill Studio route.
//
// It used to live in `flow/layout.tsx`, which covers `/skill-studio/flow/**`
// and nothing else — so the sibling `/skill-studio/ai-create` rendered the same
// canvas without it. The rule that matters is `.react-flow__viewport {
// transform-origin: 0 0 }`: `fitView` computes its translation from that
// origin, and without the stylesheet the browser scaled about the container's
// centre instead, shifting the graph ~151px sideways and pushing the last step
// out of the review frame. Every canvas in this app is under this layout, so
// this is the one place that owns the import.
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
