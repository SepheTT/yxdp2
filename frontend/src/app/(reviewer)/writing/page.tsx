import { redirect } from "next/navigation";

import { buildWritingRedirectHref } from "@/lib/capability-route-compat";

export default function WritingCompatibilityPage() {
  redirect(buildWritingRedirectHref());
}
