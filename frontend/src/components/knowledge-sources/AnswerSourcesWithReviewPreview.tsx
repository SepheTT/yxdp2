"use client";

import { useState } from "react";
import { AnswerSources } from "@/components/knowledge-sources/AnswerSources";
import { DocumentSourcePreviewDialog } from "@/components/review-detail/DocumentSourcePreviewDialog";
import {
  knowledgeSourceForRef,
  type KnowledgeGrounding,
} from "@/lib/knowledge-grounding";

type Props = {
  grounding: KnowledgeGrounding | null | undefined;
  runId: string;
};

export function AnswerSourcesWithReviewPreview({ grounding, runId }: Props) {
  const [selectedRef, setSelectedRef] = useState<string | null>(null);
  const selected = knowledgeSourceForRef(grounding, selectedRef ?? "");

  const handleOpenSource = runId ? (ref: string) => {
    setSelectedRef(ref);
  } : undefined;

  return (
    <>
      <AnswerSources grounding={grounding} onOpenSource={handleOpenSource} />
      {selectedRef && selected ? (
        <DocumentSourcePreviewDialog
          open={true}
          onOpenChange={(open) => {
            if (!open) {
              setSelectedRef(null);
            }
          }}
          runId={runId}
          sourceKind="kb"
          sourceId={selected.document_id ?? null}
          initialPage={selected.page_no}
          docTitle={selected.document_name}
        />
      ) : null}
    </>
  );
}
