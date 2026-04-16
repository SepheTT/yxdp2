import { SkillChatShellPage } from "@/components/skill-run/SkillWorkspacePage";

export default function SkillChatEntryPage({
  params,
}: {
  params: { skillId: string };
}): JSX.Element {
  return <SkillChatShellPage skillId={params.skillId} />;
}
