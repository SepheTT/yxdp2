"use client";

import React, { useMemo } from "react";
import { BookOpen, FileText } from "lucide-react";
import { Button } from "@/components/ui/button";
import { badgeVariants } from "@/components/ui/badge";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  answerSourceSelections,
  type AnswerSourceGroup,
  type AnswerSourceSelection,
  type KnowledgeGrounding,
} from "@/lib/knowledge-grounding";
import { CitationReviewNotice } from "./CitationReviewNotice";
import type { KnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { cn } from "@/lib/utils";

/**
 * The one "参考来源" surface for answers that actually adopted KB content.
 *
 * Renders nothing unless the host says a source was adopted (`status === "used"`
 * with at least one well-formed source), so a plain LLM answer keeps its current
 * look. Sources are provenance, not the answer: they collapse to a single line of
 * document chips plus a "+N" overflow trigger, and the detail — locator,
 * excerpts, "查看原文" — lives in a popover, whether opened from a chip or from
 * the overflow list.
 *
 * Opening the original is the host's job, not this component's: which ACL-checked
 * endpoint serves a given answer depends on the runtime that produced it, so the
 * caller supplies `onOpenSource`. Without it the action stays present but
 * disabled, so the popover never implies a link it cannot follow.
 *
 * `source_ref` reaches `onOpenSource` and nothing else — it is never rendered and
 * never written to an attribute, and neither is any document id, chunk id,
 * runtime owner, origin run id or score. Everything displayable comes from the
 * fail-closed display groups, which carry none of those by construction.
 */

/** One line of chips only — the rest collapse into a "+N" count. */
const MAX_VISIBLE_CHIPS = 2;
/** Keep the popover glanceable regardless of how many hits a document has. */
const MAX_EXCERPTS = 2;

export function AnswerSources({
  grounding,
  onOpenSource,
  owner,
  className,
}: {
  grounding?: KnowledgeGrounding | null;
  owner?: KnowledgeSourceOwner | null;
  onOpenSource?: (sourceRef: string) => void;
  className?: string;
}) {
  const selections = useMemo(() => answerSourceSelections(grounding), [grounding]);
  if (selections.length === 0) return null;

  const visible = selections.slice(0, MAX_VISIBLE_CHIPS);
  const overflow = selections.slice(MAX_VISIBLE_CHIPS);

  return (
    <div
      className={cn(
        "mt-3 flex flex-wrap items-center gap-1.5 border-t border-faint pt-2 text-left",
        className,
      )}
      data-testid="answer-sources"
    >
      <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
        <BookOpen className="size-3.5" aria-hidden="true" />
        参考来源
      </span>
      {visible.map((selection) => (
        <React.Fragment key={selection.group.key}><SourceChip
          group={selection.group}
          sourceRef={openableSourceRef(selection)} selection={selection} owner={owner}
          onOpenSource={onOpenSource}
        />
        {selection.sources.filter(source => !source.document_id.startsWith("label:")).map(source =>
          <CitationReviewNotice key={source.source_ref} owner={owner} sourceRef={source.source_ref} page={source.page_no}/>)}
        </React.Fragment>
      ))}
      {overflow.length > 0 ? <OverflowSources selections={overflow} onOpenSource={onOpenSource} owner={owner} /> : null}
    </div>
  );
}

function SourceChip({
  group,
  sourceRef,
  selection, owner,
  onOpenSource,
}: {
  group: AnswerSourceGroup;
  sourceRef?: string;
  selection: AnswerSourceSelection; owner?: KnowledgeSourceOwner | null;
  onOpenSource?: (sourceRef: string) => void;
}) {
  const canOpen = Boolean(onOpenSource && sourceRef);

  return (
    <Popover>
      <PopoverTrigger
        className={cn(
          badgeVariants({ variant: "secondary" }),
          "max-w-56 cursor-pointer hover:text-foreground",
        )}
        data-testid="answer-source-chip"
      >
        <FileText className="size-3 shrink-0" aria-hidden="true" />
        <span className="truncate">{group.documentName}</span>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="max-h-[min(36rem,var(--radix-popover-content-available-height))] w-80 overflow-y-auto overscroll-contain p-3"
        data-testid="answer-source-detail"
      >
        <p className="break-words text-sm font-medium text-foreground">{group.documentName}</p>
        {group.locatorLabel ? (
          <p className="mt-0.5 break-words text-xs text-muted-foreground">{group.locatorLabel}</p>
        ) : null}
        {group.excerpts.slice(0, MAX_EXCERPTS).map((excerpt, index) => (
          <blockquote
            key={`${group.key}-excerpt-${index}`}
            className="mt-2 whitespace-pre-wrap break-words border-l-2 border-border pl-2 text-[13px] leading-6 text-muted-foreground"
          >
            {excerpt}
          </blockquote>
        ))}
        {owner && selection.sources.some(source => !source.document_id.startsWith("label:")) ?
          <div className="mt-2 space-y-1">{selection.sources.map((source, index) => <div key={index}>
            <Button size="sm" variant="ghost" disabled={!onOpenSource || !source.source_ref}
              data-testid="answer-source-open" onClick={() => onOpenSource?.(source.source_ref)}>
              {source.page_no ? `查看第 ${source.page_no} 页原文` : "查看原文"}{selection.sources.filter(item => item.page_no === source.page_no).length > 1 ? `（${index + 1}）` : ""}
            </Button>{!source.document_id.startsWith("label:") && <CitationReviewNotice owner={owner} sourceRef={source.source_ref} page={source.page_no}/>}
          </div>)}</div> : <div className="mt-3 flex justify-end">
          <Button size="sm" variant="ghost" disabled={!canOpen} data-testid="answer-source-open"
            onClick={canOpen ? () => onOpenSource!(sourceRef!) : undefined}>
            {canOpen ? "查看原文" : "原文不可打开"}
          </Button>
        </div>}
      </PopoverContent>
    </Popover>
  );
}

function OverflowSources({
  selections, owner,
  onOpenSource,
}: {
  selections: AnswerSourceSelection[];
  owner?: KnowledgeSourceOwner | null;
  onOpenSource?: (sourceRef: string) => void;
}) {
  return (
    <Popover>
      <PopoverTrigger
        className={cn(
          badgeVariants({ variant: "secondary" }),
          "cursor-pointer hover:text-foreground",
        )}
        data-testid="answer-sources-overflow"
      >
        +{selections.length}
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 p-3">
        <div className="space-y-2">
          {selections.map(selection => <div key={selection.group.key}><SourceChip group={selection.group}
            selection={selection} owner={owner} sourceRef={openableSourceRef(selection)} onOpenSource={onOpenSource}/>
            {selection.sources.filter(source => !source.document_id.startsWith("label:")).map(source =>
              <CitationReviewNotice key={source.source_ref} owner={owner} sourceRef={source.source_ref} page={source.page_no}/>)}
          </div>)}
        </div>
      </PopoverContent>
    </Popover>
  );
}

/**
 * The chip's opener handle: this document's first adopted source that has one.
 *
 * `answerSourceSelections` is the single validation point — it already dropped
 * anything undisplayable — so a source the display layer rejected can never hand
 * out an openable ref, and no second copy of that validation exists here. A
 * document whose entries carry no `source_ref` yields `undefined`, which renders
 * the disabled action instead of a link that would 404.
 */
function openableSourceRef(selection: AnswerSourceSelection): string | undefined {
  return selection.sources.find((source) => source.source_ref)?.source_ref;
}
