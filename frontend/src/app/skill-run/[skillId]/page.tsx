import { UnifiedSkillRunPage } from "@/components/skill-run/UnifiedSkillRunPage";

type LegacySkillRunPageProps = {
  params: {
    skillId: string;
  };
};

export default function LegacySkillRunPage({ params }: LegacySkillRunPageProps) {
  return <UnifiedSkillRunPage skillId={params.skillId} />;
}
