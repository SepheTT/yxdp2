/**
 * Run with: npx tsx src/lib/default-agent-activity.test.ts
 */
import assert from "node:assert/strict";
import { isSafeToCompactDefaultAgentActivity } from "./default-agent-activity";
import type { RunProgressState } from "./run-progress";

let passed = 0;
let failed = 0;

async function test(name: string, fn: () => void | Promise<void>) {
  try {
    await fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (error) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${error}`);
    failed++;
  }
}

function progress(overrides: Partial<RunProgressState> = {}): RunProgressState {
  return {
    runId: "run-default-agent",
    status: "success",
    events: [
      {
        seq: 1,
        event_type: "done",
        status: "success",
        label: "已完成",
        payload: {},
      },
    ],
    ...overrides,
  };
}

console.log("default-agent-activity tests:");

async function run() {
  await test("allows compacting complete successful activity without warnings", () => {
    assert.equal(
      isSafeToCompactDefaultAgentActivity({
        isComplete: true,
        parsedResult: { run_id: "run-default-agent", output: "done" },
        runProgress: progress(),
      }),
      true,
    );
  });

  await test("does not compact incomplete activity", () => {
    assert.equal(
      isSafeToCompactDefaultAgentActivity({
        isComplete: false,
        parsedResult: { run_id: "run-default-agent", output: "done" },
        runProgress: progress(),
      }),
      false,
    );
  });

  await test("does not compact parsed result warnings", () => {
    assert.equal(
      isSafeToCompactDefaultAgentActivity({
        isComplete: true,
        parsedResult: { run_id: "run-default-agent", warnings: ["需要人工复核"] },
        runProgress: progress(),
      }),
      false,
    );
  });

  await test("does not compact parsed warning counts or blocked results", () => {
    for (const parsedResult of [
      { run_id: "run-default-agent", warnings: 2 },
      { run_id: "run-default-agent", warnings: { count: 1 } },
      { run_id: "run-default-agent", blocked: true },
    ]) {
      assert.equal(
        isSafeToCompactDefaultAgentActivity({
          isComplete: true,
          parsedResult: parsedResult as any,
          runProgress: progress(),
        }),
        false,
        JSON.stringify(parsedResult),
      );
    }
  });

  await test("does not compact warning run status or warning event type", () => {
    assert.equal(
      isSafeToCompactDefaultAgentActivity({
        isComplete: true,
        parsedResult: { run_id: "run-default-agent" },
        runProgress: progress({ status: "warning" }),
      }),
      false,
    );
    assert.equal(
      isSafeToCompactDefaultAgentActivity({
        isComplete: true,
        parsedResult: { run_id: "run-default-agent" },
        runProgress: progress({
          events: [
            {
              seq: 1,
              event_type: "warn",
              status: "success",
              label: "有警告",
              payload: {},
            },
          ],
        }),
      }),
      false,
    );
  });

  await test("does not compact warning payload signals", () => {
    for (const payload of [
      { status: "warning" },
      { state: "warn" },
      { warning: "部分内容无法校验" },
      { warn: true },
      { warnings: ["fallback used"] },
      { warnings: 1 },
    ]) {
      assert.equal(
        isSafeToCompactDefaultAgentActivity({
          isComplete: true,
          parsedResult: { run_id: "run-default-agent" },
          runProgress: progress({
            events: [
              {
                seq: 1,
                event_type: "done",
                status: "success",
                label: "已完成",
                payload,
              },
            ],
          }),
        }),
        false,
        JSON.stringify(payload),
      );
    }
  });

  await test("allows compacting explicit zero warning counts", () => {
    assert.equal(
      isSafeToCompactDefaultAgentActivity({
        isComplete: true,
        parsedResult: { run_id: "run-default-agent" },
        runProgress: progress({
          events: [
            {
              seq: 1,
              event_type: "completed",
              status: "done",
              label: "执行完成",
              payload: { warnings: 0 },
            },
          ],
        }),
      }),
      true,
    );
  });

  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed > 0 ? 1 : 0);
}

void run();
