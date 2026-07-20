import { redirect } from "next/navigation";

import { buildAgentsRedirectHref } from "@/lib/capability-route-compat";

export default function AgentsCompatibilityPage({
  searchParams,
}: {
  searchParams?: Record<string, string | string[] | undefined>;
}) {
  redirect(buildAgentsRedirectHref(searchParams));
}
