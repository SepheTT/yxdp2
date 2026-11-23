export type RuntimeLimitHit = {
  code: string; raw_codes: string[]; limit_key: string; phase: string;
  effective_value: number | null; unit: string; used: number | null;
  attempted: number | null; reserved: number | null; measurement: string;
  source: string; origin: string; enforced: boolean;
  effect: 'continued' | 'incomplete' | 'complete_before_stop' | 'unknown' | 'quote_preview';
  owner: Record<string, unknown>; constraints: Record<string, unknown>[];
  unfinished: {kind: string; known: boolean; scope_ref?: Record<string, unknown>;
    range?: Record<string, unknown>; expected?: number | null; delivered?: number | null;
    remaining?: number | null; unknown_reason?: string | null}[];
  next_step: {action: string; available: boolean; text: string}; evidence_refs: string[];
};
export type RuntimeLimitVisibility = {
  visibility_version: 1; message: string; info_messages?: string[]; hits: RuntimeLimitHit[];
  frozen_ref: Record<string, unknown> | null;
};
