"use client";

import React, {useState} from "react";
import type {KnowledgeSourceOwner} from "@/lib/knowledge-source-preview";
import {CitationReviewNotice} from "./CitationReviewNotice";
import {KnowledgeSourcePreviewDialog} from "./KnowledgeSourcePreviewDialog";

export function CitationOpen({owner, sourceRef, page, title, excerpt, children}: {
  owner: KnowledgeSourceOwner; sourceRef: string; page?: number | null; title?: string | null;
  excerpt?: string | null; children?: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="text-sm text-primary underline" onClick={() => setOpen(true)}>
      {children || "查看原文"}
    </button>
    <CitationReviewNotice owner={owner} sourceRef={sourceRef} page={page}/>
    {open && <KnowledgeSourcePreviewDialog open onOpenChange={setOpen} owner={owner}
      sourceRef={sourceRef} initialPage={page} docTitle={title} excerpt={excerpt}/>}
  </>;
}
