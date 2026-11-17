import type { BatchCheckCreatePayload } from '@/lib/api';

export type BatchCheckSubmission = { signature: string; requestId: string };

/** Retain an unconfirmed POST's identity while its wire payload stays the same. */
export function batchCheckSubmission(payload: BatchCheckCreatePayload, previous: BatchCheckSubmission | null): BatchCheckSubmission {
  const signature = JSON.stringify(payload);
  return previous?.signature === signature ? previous : { signature, requestId: crypto.randomUUID() };
}
