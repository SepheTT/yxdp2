import { redirect } from "next/navigation";

// Historical bookmarks only. Ordinary skill execution belongs to /run.
export default function SkillChatRedirect({ params, searchParams = {} }: {
  params: { skillId: string };
  searchParams?: Record<string, string | string[] | undefined>;
}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(searchParams)) {
    for (const item of Array.isArray(value) ? value : value === undefined ? [] : [value]) query.append(key, item);
  }
  const suffix = query.toString();
  redirect(`/skills/${encodeURIComponent(params.skillId)}/run${suffix ? `?${suffix}` : ""}`);
}
