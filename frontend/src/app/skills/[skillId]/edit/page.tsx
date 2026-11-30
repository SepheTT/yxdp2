"use client";

import { useEffect, useMemo, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Loader2 } from "lucide-react";
import { getSkillDetail, getCapabilityEditor } from "@/lib/api";
import { capabilityEditorBlockedLabel } from '@/lib/capability-editor';
import {
  getLegacySkillStudioEntryHref,
  importedEditorHref,
  withStudioReturnTo,
  normalizeStudioReturnHref,
} from "@/lib/skill-studio-navigation";

export default function LegacySkillEditEntryPage() {
  const { skillId } = useParams<{ skillId: string }>();
  const router = useRouter();
  const searchParams = useSearchParams();
  const [error, setError] = useState<string | null>(null);

  const returnTo = useMemo(
    () => normalizeStudioReturnHref(searchParams.get("return_to") || searchParams.get("returnTo") || "/skills"),
    [searchParams],
  );
  const requestedTab = searchParams.get("tab");
  const requestedVersionId = searchParams.get("version_id");

  useEffect(() => {
    let cancelled = false;

    async function load(): Promise<void> {
      try {
        const detail = await getSkillDetail(skillId);
        if (cancelled) {
          return;
        }
        const contract = await getCapabilityEditor(skillId, requestedVersionId || undefined);
        if (cancelled) return;
        if (contract?.trial_import_version_id) {
          const href = importedEditorHref({ skill_id: skillId, version_id: contract.trial_import_version_id }, "skill");
          router.replace(withStudioReturnTo(href, returnTo));
          return;
        }
        if (!contract?.editor_url) {
          setError(capabilityEditorBlockedLabel(contract?.blocked_reason) || '当前没有可用的编辑入口。'); return;
        }
        // Product/connection configuration tabs retain their dedicated surfaces,
        // after the common ownership and content-management boundary is checked.
        const href = ['product', 'external-api', 'advanced'].includes(requestedTab || '')
          ? getLegacySkillStudioEntryHref(detail, requestedTab) : contract.editor_url;
        const target = new URL(href, "https://codex.local");
        if (requestedVersionId) target.searchParams.set("version_id", requestedVersionId);
        const editorHref = `${target.pathname}${target.search}`;
        router.replace(withStudioReturnTo(editorHref, returnTo));
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载技能失败");
        }
      }
    }

    void load();

    return () => {
      cancelled = true;
    };
  }, [requestedTab, requestedVersionId, router, returnTo, skillId]);

  if (error) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center px-6 text-sm text-muted-foreground">
        {error}
      </div>
    );
  }

  return (
    <div className="flex min-h-[50vh] items-center justify-center px-6">
      <div className="max-w-sm text-center">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-accent text-primary">
          <Loader2 className="h-6 w-6 animate-spin" />
        </div>
        <h1 className="mt-5 text-base font-semibold text-foreground">正在进入能力编辑器</h1>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          正在确认能力信息，并为你打开编辑页面。
        </p>
      </div>
    </div>
  );
}
