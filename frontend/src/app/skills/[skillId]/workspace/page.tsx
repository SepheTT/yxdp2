import { redirect } from "next/navigation";

export default async function SkillWorkspaceCompatRoute({
  params,
}: {
  params: Promise<{ skillId: string }>;
}) {
  const { skillId } = await params;
  redirect(`/skills/${skillId}/chat`);
}
