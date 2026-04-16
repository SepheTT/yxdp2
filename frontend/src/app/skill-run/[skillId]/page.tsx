import { redirect } from "next/navigation";

type LegacySkillRunPageProps = {
  params: {
    skillId: string;
  };
};

export default function LegacySkillRunPage({ params }: LegacySkillRunPageProps) {
  redirect(`/skills/${params.skillId}/run`);
}
