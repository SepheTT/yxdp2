"use client";

import { Badge } from "@/components/ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  formatMissingSectionLabel,
  parseMissingRequiredInputs,
} from "@/lib/missing-required-inputs";
import { ChevronRight } from "lucide-react";
import { useState } from "react";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type CheckpointOutcome = {
  unit_id: string;
  unit_name: string;
  checkpoint_id: string;
  checkpoint_text: string;
  checkpoint_metadata?: Record<string, unknown>;
  rule_id?: string;
  rule_code?: string;
  rule_name?: string;
  rule_group_code?: string;
  rule_group_name?: string;
  qc_category?: string;
  qc_lane?: string;
  deduct_points?: number;
  scoring_source?: string;
  single_reject?: boolean;
  trigger_condition?: string;
  evidence_required?: boolean;
  evidence_fields?: string[];
  applicable_when?: string;
  not_applicable_when?: string;
  requires_system_data?: boolean;
  source_row_id?: string;
  source_workbook?: string;
  rule_ref?: string;
  reference?: string;
  formal_rule_id?: string;
  raw_result: string;
  status: string;
  source: string;
  checkpoint_severity: string;
  confidence: number | null;
  clinician_visible: boolean;
  rationale: string;
  recommendation: string;
  kb_query_hints: string[];
  selected_section_ids: string[];
  selected_fact_paths: string[];
  missing_required_inputs: string[];
  batch_id: string | null;
  llm_event_id: string | null;
};

export type OutcomeSummary = {
  total_units: number;
  total_checkpoints: number;
  pass: number;
  na: number;
  issue: number;
  needs_plan: number;
  insufficient: number;
  skipped: number;
  error: number;
};

type LlmEvent = {
  task?: string;
  unit_id?: string;
  model_name?: string;
  latency_ms?: number;
  prompt_chars?: number;
  response_chars?: number;
  template_hash?: string;
  rendered_prompt_hash?: string;
  parse_ok?: boolean;
};

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const STATUS_ICON: Record<string, string> = {
  pass: "✅",
  na: "⏭️",
  issue: "❌",
  needs_plan: "⚠️",
  insufficient: "❓",
  skipped: "⏭️",
  error: "⚙️",
};

const STATUS_VARIANT: Record<string, "default" | "secondary" | "destructive" | "outline"> = {
  pass: "outline",
  na: "secondary",
  issue: "destructive",
  needs_plan: "default",
  insufficient: "secondary",
  skipped: "secondary",
  error: "secondary",
};

function formatMs(ms: number | undefined | null): string {
  if (ms == null) return "";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

type Props = {
  outcomes?: CheckpointOutcome[] | null;
  summary?: OutcomeSummary | null;
  llmEvents?: LlmEvent[] | null;
};

export function CheckpointOutcomesPanel({ outcomes, summary, llmEvents }: Props) {
  if (!outcomes?.length && !summary) return null;

  const items = outcomes ?? [];

  return (
    <div className="space-y-3">
      {/* Summary bar */}
      {summary && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span className="font-medium text-foreground">
            执行明细（{summary.total_units} units / {summary.total_checkpoints} checkpoints）
          </span>
          {summary.pass > 0 && <Badge variant="outline">✅ pass: {summary.pass}</Badge>}
          {summary.na > 0 && <Badge variant="secondary">⏭️ na: {summary.na}</Badge>}
          {summary.needs_plan > 0 && <Badge variant="default">⚠️ needs_plan: {summary.needs_plan}</Badge>}
          {summary.issue > 0 && <Badge variant="destructive">❌ issue: {summary.issue}</Badge>}
          {summary.insufficient > 0 && <Badge variant="secondary">❓ insufficient: {summary.insufficient}</Badge>}
          {summary.skipped > 0 && <Badge variant="secondary">⏭️ skipped: {summary.skipped}</Badge>}
          {summary.error > 0 && <Badge variant="secondary">⚙️ error: {summary.error}</Badge>}
        </div>
      )}

      {/* Per-checkpoint outcomes */}
      <div className="space-y-1">
        {items.map((o, i) => (
          <OutcomeRow key={`${o.unit_id}-${o.checkpoint_id}-${i}`} outcome={o} llmEvents={llmEvents} />
        ))}
      </div>
    </div>
  );
}

function OutcomeRow({ outcome: o, llmEvents }: { outcome: CheckpointOutcome; llmEvents?: LlmEvent[] | null }) {
  const [open, setOpen] = useState(false);
  const icon = STATUS_ICON[o.status] ?? "❓";
  const variant = STATUS_VARIANT[o.status] ?? "secondary";

  // Find matching LLM event for latency
  const matchingEvent = llmEvents?.find(
    (e) => e.task === "run_reasoning_units" && e.unit_id === o.unit_id
  );
  const latency = matchingEvent?.latency_ms;

  const isGray = !o.clinician_visible;

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger className={`flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-xs hover:bg-muted/50 ${isGray ? "opacity-50" : ""}`}>
        <ChevronRight className={`h-3 w-3 shrink-0 transition-transform ${open ? "rotate-90" : ""}`} />
        <span className="font-medium truncate max-w-[200px]">[{o.unit_name}]</span>
        <span className="text-muted-foreground">{o.checkpoint_id}:</span>
        <Badge variant={variant} className="text-[10px] px-1.5 py-0">
          {icon} {o.status}
        </Badge>
        {o.confidence != null && (
          <span className="text-muted-foreground">({o.confidence.toFixed(2)})</span>
        )}
        <span className="text-muted-foreground">via {o.source}</span>
        {latency != null && (
          <span className="text-muted-foreground ml-auto">[{formatMs(latency)}]</span>
        )}
      </CollapsibleTrigger>

      <CollapsibleContent className="pl-7 pr-2 pb-2 space-y-2 text-xs">
        {/* Input provenance */}
        {(o.selected_section_ids.length > 0 || o.selected_fact_paths.length > 0 || o.missing_required_inputs.length > 0) && (
          <div className="space-y-0.5 text-muted-foreground">
            {o.selected_section_ids.length > 0 && (
              <div>sections: {o.selected_section_ids.join(", ")}</div>
            )}
            {o.selected_fact_paths.length > 0 && (
              <div>facts: {o.selected_fact_paths.map((p) => `${p} ✓`).join(", ")}</div>
            )}
            {o.missing_required_inputs.length > 0 && (() => {
              const { sections, others } = parseMissingRequiredInputs(o.missing_required_inputs);
              return (
                <div className="space-y-0.5 text-warning-fg">
                  {sections.length > 0 && (
                    <div>
                      ⚠️ 缺少必看病历类别：{sections.map(formatMissingSectionLabel).join("、")}
                    </div>
                  )}
                  {others.length > 0 && (
                    <div>⚠️ missing: {others.join(", ")}</div>
                  )}
                </div>
              );
            })()}
          </div>
        )}

        {/* Rationale */}
        {o.rationale && (
          <div className="whitespace-pre-wrap text-foreground leading-relaxed">
            {o.rationale}
          </div>
        )}

        {/* Recommendation */}
        {o.recommendation && (
          <div className="text-muted-foreground">
            → {o.recommendation}
          </div>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}
