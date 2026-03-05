import { notFound } from "next/navigation";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/$/, "");

export const dynamic = "force-dynamic";

async function isSkillStudioEnabled(): Promise<boolean> {
  try {
    const resp = await fetch(`${API_BASE}/features`, {
      cache: "no-store",
    });
    if (!resp.ok) return false;
    const flags = await resp.json();
    return flags.skill_studio === true;
  } catch {
    return false;
  }
}

export default async function SkillStudioLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const enabled = await isSkillStudioEnabled();
  if (!enabled) {
    notFound();
  }
  return <>{children}</>;
}
