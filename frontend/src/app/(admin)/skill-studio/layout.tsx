import { notFound } from "next/navigation";
import { getFeatureFlagsServerSide } from "@/lib/api";

export default async function SkillStudioLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const flags = await getFeatureFlagsServerSide();

  if (!flags.skill_studio) {
    notFound();
  }

  return <>{children}</>;
}
