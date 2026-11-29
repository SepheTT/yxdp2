import { redirect } from "next/navigation";
import { NewAuthoringWorkspace } from "@/components/skill-studio/authoring-v3/NewAuthoringWorkspace";
import { FormPage } from "@/components/skill-studio/authoring-v3/FormPage";

export default function CreateAbilityPage({ searchParams }: { searchParams?: Record<string, string | string[] | undefined> }) {
  const skillId = searchParams?.skill_id, versionId = searchParams?.version_id;
  // The old flow card editor retired: a saved flow version opens read-only, and
  // "new flow" starts in the new workspace, which owns batch, per-part and chained work.
  if (searchParams?.mode === "workflow") {
    if (typeof skillId === "string" && typeof versionId === "string") {
      redirect(`/skill-studio/flow/${encodeURIComponent(skillId)}?${new URLSearchParams({ version_id: versionId })}`);
    }
    if (!searchParams?.draft_id && !searchParams?.workflow_context) return <NewAuthoringWorkspace />;
  }
  if (!searchParams?.draft_id && !searchParams?.skill_id && !searchParams?.mode
      && !searchParams?.workflow_context && searchParams?.entry !== "legacy") {
    return <NewAuthoringWorkspace />;
  }
  return <FormPage />;
}
