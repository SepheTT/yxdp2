import { SkillRunDetailPage } from "@/components/skill-run/SkillRunDetailPage";

export default function SkillRunDetailRoute({
  params,
}: {
  params: { runId: string };
}): JSX.Element {
  return <SkillRunDetailPage runId={params.runId} />;
}
