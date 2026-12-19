"use client";

import React, {useEffect, useState} from "react";
import {citationLocationUrl, fetchCitationLocation, type KnowledgeSourceOwner} from "@/lib/knowledge-source-preview";

// Status-only requests are coalesced while in flight and admitted serially.
// An unknown or failed audit retains the conservative notice.
let queue: Promise<unknown> = Promise.resolve();
const pending = new Map<string, Promise<boolean>>();
function review(owner: KnowledgeSourceOwner, ref: string) {
  const key = citationLocationUrl(owner, ref);
  const existing = pending.get(key);
  if (existing) return existing;
  const result = queue.then(() => fetchCitationLocation(owner, ref))
    .then(value => value.suggest_review !== false, () => true);
  pending.set(key, result);
  queue = result;
  void result.finally(() => pending.delete(key));
  return result;
}

export function CitationReviewNotice({owner, sourceRef, page}: {
  owner?: KnowledgeSourceOwner | null;
  sourceRef?: string | null;
  page?: number | null;
}) {
  const key = owner && sourceRef && page !== null ? citationLocationUrl(owner, sourceRef) : "";
  const [result, setResult] = useState<{key: string; suggest: boolean} | null>(null);
  useEffect(() => {
    if (!key || !owner || !sourceRef) return;
    let active = true;
    void review(owner, sourceRef).then(suggest => {
      if (active) setResult({key, suggest});
    });
    return () => { active = false; };
  }, [key]); // URL names the complete immutable owner/ref identity.
  if (!key || (result?.key === key && !result.suggest)) return null;
  return <span className="ml-1 whitespace-nowrap text-xs text-warning-fg">建议核对原文</span>;
}
