import { SkillWorkspacePage } from "@/components/skill-run/SkillWorkspacePage";

export default async function SkillWorkspaceRoute({
  params,
}: {
  params: Promise<{ skillId: string }>;
}) {
  const { skillId } = await params;
  return <SkillWorkspacePage skillId={skillId} />;
}
