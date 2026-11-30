import type { SkillRunProgressEvent } from "@/lib/api";

/**
 * Progress reads are sequenced and may re-send an event already rendered
 * (e.g. the initial snapshot overlaps the first streamed batch). Merge by
 * `seq` and keep chronological order so a live view never duplicates a step.
 */
export function mergeProgressEvents(
  previous: SkillRunProgressEvent[],
  incoming: SkillRunProgressEvent[],
): SkillRunProgressEvent[] {
  if (!incoming.length) return previous;
  const bySeq = new Map(previous.map((event) => [event.seq, event]));
  for (const event of incoming) bySeq.set(event.seq, event);
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}
