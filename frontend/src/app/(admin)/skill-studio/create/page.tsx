import { FormPage } from "@/components/skill-studio/authoring-v3/FormPage";

export default function CreateAbilityPage({ searchParams }: { searchParams?: Record<string, string | string[] | undefined> }) {
  const skillId = searchParams?.skill_id, versionId = searchParams?.version_id;
  const savedVersion = searchParams?.mode === "workflow" && typeof skillId === "string" && typeof versionId === "string"
    ? { skillId, versionId } : undefined;
  return <FormPage savedVersion={savedVersion} />;
}
