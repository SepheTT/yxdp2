"use client";

import { useParams, useSearchParams } from "next/navigation";
import { SkillDetailPage } from "@/components/skills/SkillDetailPage";
import { ChartSkillWorkbenchV2 } from "@/components/chart-skill/ChartSkillWorkbenchV2";
import { normalizeStudioReturnHref, withStudioReturnTo } from "@/lib/skill-studio-navigation";

export default function ChartSkillWorkbenchPage() {
  const { skillId } = useParams<{ skillId: string }>();
  const searchParams = useSearchParams();
  const returnTo = normalizeStudioReturnHref(searchParams.get("return_to") || searchParams.get("returnTo"));
  if (searchParams.get("version_id")) return <>
    <div role="status" className="space-y-2 px-6 pt-4 text-sm">
      <p>正在只读查看所选版本。修改请打开当前工作室草稿，草稿可能是另一版本。</p>
      <a className="text-primary underline" href={withStudioReturnTo(`/skill-studio/chart/${encodeURIComponent(skillId)}`, returnTo)}>编辑当前工作室草稿</a>
    </div>
    <SkillDetailPage readOnly />
  </>;
  return (
    <ChartSkillWorkbenchV2
      skillId={skillId}
      backHref={returnTo}
    />
  );
}
