"use client";

import { useState } from 'react';
import { AnswerSources } from './AnswerSources';
import { KnowledgeSourcePreviewDialog } from './KnowledgeSourcePreviewDialog';
import { knowledgeSourceForRef, type KnowledgeGrounding } from '@/lib/knowledge-grounding';
import type { KnowledgeSourceOwner } from '@/lib/knowledge-source-preview';

interface AnswerSourcesWithPreviewProps {
  grounding: KnowledgeGrounding | null | undefined;
  owner: KnowledgeSourceOwner | null;
}

export function AnswerSourcesWithPreview({
  grounding,
  owner,
}: AnswerSourcesWithPreviewProps) {
  const [selectedRef, setSelectedRef] = useState<string | null>(null);

  const selected = selectedRef ? knowledgeSourceForRef(grounding, selectedRef) : null;

  return (
    <>
      <AnswerSources
        grounding={grounding}
        owner={owner}
        onOpenSource={owner ? (ref) => setSelectedRef(ref) : undefined}
      />
      <KnowledgeSourcePreviewDialog
        open={Boolean(selectedRef)}
        onOpenChange={(open) => {
          if (!open) setSelectedRef(null);
        }}
        owner={owner}
        sourceRef={selectedRef}
        initialPage={selected?.page_no}
        docTitle={selected?.document_name} excerpt={selected?.excerpt}
      />
    </>
  );
}
