"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { getResultView, type AuthorResultView } from "@/lib/api";
import { AuthorResult } from "./AuthorResult";

/** A skill run's author-shaped result inside another page (chat); nothing when the run has none. */
export function RunAuthorCard({ runId }: { runId: string }) {
  const [view, setView] = useState<AuthorResultView | null>(null);
  useEffect(() => {
    let current = true;
    setView(null);
    // Older results keep their own rendering; a failed read shows nothing extra.
    getResultView(runId).then(value => { if (current && value.source === "author") setView(value); }).catch(() => undefined);
    return () => { current = false; };
  }, [runId]);
  if (!view) return null;
  return <section className="space-y-2 rounded-[12px] border border-faint bg-surface p-4" aria-label="运行结果">
    <AuthorResult runId={runId} view={view} onChange={setView} />
    <Link className="text-xs text-primary underline" href={`/skill-runs/${encodeURIComponent(runId)}`}>打开运行详情</Link>
  </section>;
}
