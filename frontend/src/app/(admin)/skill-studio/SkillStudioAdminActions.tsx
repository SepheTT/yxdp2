"use client";

import Link from "next/link";
import { PenLine, Workflow, Wrench } from "lucide-react";

import { Button } from "@/components/ui/button";

/**
 * Admin 流程与维护 actions of the studio landing page.
 *
 * 手工新建 Prompt is the stable owner entry for /skill-studio/prompt, which has
 * no other proactive entry once the management directory stops listing it.
 */
export function SkillStudioAdminActions({
  resolveStudioHref,
}: {
  resolveStudioHref: (href: string, source: string) => string;
}) {
  return (
    <div className="flex flex-wrap gap-2">
      <Button asChild size="sm" variant="outline" className="h-8 px-3 text-sm">
        <Link href={resolveStudioHref("/skill-studio/flow?scope=user", "studio-start")}>
          <Workflow className="mr-1.5 h-3.5 w-3.5" />
          新建流程
        </Link>
      </Button>
      <Button asChild size="sm" variant="outline" className="h-8 px-3 text-sm">
        <Link href={resolveStudioHref("/skill-studio/prompt", "studio-start")}>
          <PenLine className="mr-1.5 h-3.5 w-3.5" />
          手工新建 Prompt
        </Link>
      </Button>
      <Button asChild size="sm" variant="ghost" className="h-8 px-3 text-sm">
        <Link href="/skills/nl-author">
          <Wrench className="mr-1.5 h-3.5 w-3.5" />
          遗留临床创建/诊断
        </Link>
      </Button>
      <Button asChild size="sm" variant="ghost" className="h-8 px-3 text-sm">
        <Link href="/skills/type-registry">类型治理</Link>
      </Button>
      <Button asChild size="sm" variant="ghost" className="h-8 px-3 text-sm">
        <Link href="/skills/capability-catalog">能力治理</Link>
      </Button>
      <Button asChild size="sm" variant="ghost" className="h-8 px-3 text-sm">
        <Link href={resolveStudioHref("/skill-studio/flow?scope=system", "studio-start")}>
          系统流程
        </Link>
      </Button>
    </div>
  );
}
