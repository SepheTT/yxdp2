/**
 * Progress reads are sequenced, and a reconnect may re-send an event already
 * rendered. The live rail and the run page share this merge.
 * Run: node --import tsx --test src/lib/run-progress-events.test.ts
 */
import assert from "node:assert/strict";
import { mergeProgressEvents } from "./run-progress-events";
import type { SkillRunProgressEvent } from "./api";

const event = (seq: number, title: string): SkillRunProgressEvent => ({
  seq, event_type: "run_progress", status: "running", category: "run_state", group: "run_state", title,
});

const initial = [event(1, "开始执行"), event(2, "读取病历")];
assert.equal(mergeProgressEvents(initial, []), initial, "an empty batch keeps the previous list");

const merged = mergeProgressEvents(initial, [event(2, "读取病历完成"), event(3, "生成结果")]);
assert.deepEqual(merged.map((item) => [item.seq, item.title]), [
  [1, "开始执行"],
  [2, "读取病历完成"],
  [3, "生成结果"],
], "a re-sent seq replaces the old event and stays ordered");

assert.deepEqual(mergeProgressEvents([event(3, "后到")], [event(1, "先到")]).map((item) => item.seq), [1, 3],
  "events arriving out of order still render chronologically");

console.log("run progress event merge tests passed");
