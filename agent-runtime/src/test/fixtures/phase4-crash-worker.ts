import { getPostgresTestDsn } from "../postgres-test-utils.js";
import type { RuntimeConfig } from "../../config.js";
import { AgentRuntimeService } from "../../runtime/agent-runtime.js";
import type {
  Phase2ManualDriveAdapter,
  Phase2PreparedRun,
  Phase2RunPrepareBody,
} from "../../runtime/manual-drive-adapter.js";
import type { GatewayAuthorization } from "../../providers/yxdp-python-gateway.js";
import type { YxdpPythonToolGateway } from "../../providers/yxdp-python-tool-gateway.js";
import type { RuntimeProfile } from "../../runtime/runtime-profile.js";

interface InternalRuntimeSession {
  adapter: Phase2ManualDriveAdapter;
  authorization: { current: GatewayAuthorization | undefined };
  toolGateway?: YxdpPythonToolGateway;
}

interface InternalService {
  ensureSession(sessionId: string, create: boolean, runtimeProfile: RuntimeProfile): Promise<InternalRuntimeSession>;
}

interface InternalHarness {
  sessionStorage: {
    mutate<T>(lane: string, transaction: (mutator: unknown) => T | Promise<T>): Promise<T>;
  };
  drive(options: { operationId: string; waitForRetry: boolean; pollDeferred: boolean }): Promise<unknown>;
  peekAction(): Promise<{ kind: string } | undefined>;
  executeAction(): Promise<unknown>;
  requestAbort(operationId: string): Promise<unknown>;
}

function required(name: string): string {
  const value = process.env[name];
  if (value === undefined || value.length === 0) throw new Error(`phase4_worker_env_missing:${name}`);
  return value;
}

function output(value: unknown): void {
  process.stdout.write(`${JSON.stringify(value)}\n`);
}

const mode = required("PHASE4_WORKER_MODE");
const sessionId = required("PHASE4_SESSION_ID");
const runId = required("PHASE4_RUN_ID");
const grantId = required("PHASE4_GRANT_ID");
const grantToken = process.env.PHASE4_GRANT_TOKEN ?? "";
const grantExpiresAt = required("PHASE4_GRANT_EXPIRES_AT");
const scenario = process.env.PHASE4_SCENARIO ?? "";
const runtimeProfile = (process.env.PHASE4_RUNTIME_PROFILE ?? "effect_probe_v1") as RuntimeProfile;
if (runtimeProfile !== "effect_probe_v1" && runtimeProfile !== "authoring_revision_v1") {
  throw new Error("phase4_worker_runtime_profile_invalid");
}
const config: RuntimeConfig = {
  enabled: true,
  host: "127.0.0.1",
  port: 8091,
  serviceToken: "node-service-token-at-least-32-characters",
  pythonGatewayUrl: required("PHASE4_GATEWAY_URL"),
  pythonServiceToken: required("PHASE4_PYTHON_SERVICE_TOKEN"),
  pgDsn: getPostgresTestDsn(),
  pgDsnSource: "environment",
  pgSchema: required("PHASE4_PG_SCHEMA"),
  pgPoolMax: 4,
  leaseTtlMs: 5_000,
  leaseHeartbeatMs: 1_000,
  testOnlyEffectProbeEnabled: true,
};
const service = new AgentRuntimeService(config);
await service.initialize();

function preparedFromEnvironment(): Phase2PreparedRun {
  return JSON.parse(required("PHASE4_PREPARED")) as Phase2PreparedRun;
}

async function hold(): Promise<never> {
  return new Promise<never>(() => undefined);
}

if (mode === "seed") {
  await service.createSession(sessionId);
  const body: Phase2RunPrepareBody = {
    run_id: runId,
    session_id: sessionId,
    initial_messages: [{
      role: "user",
      content: runtimeProfile === "effect_probe_v1"
        ? `increment authorized probe ${required("PHASE4_PROBE_ID")}`
        : `revise the bound authoring draft ${required("PHASE4_PROBE_ID")}`,
      timestamp: 1_723_597_444_123,
    }],
    initial_grant_id: grantId,
    prepare_request_id: `prepare-${runId}`,
  };
  const prepared = await service.prepare(body, grantExpiresAt);
  output({ event: "prepared", prepared });
  await service.close();
} else if (mode === "resume") {
  const prepared = preparedFromEnvironment();
  const started = await service.start(
    runId,
    prepared.attempt_id,
    grantId,
    grantToken,
    grantExpiresAt,
    true,
    grantToken.length === 0 ? "receipt_only" : "authorized",
  );
  output({ event: "resume_started", started });
  let lookup = await service.lookupRun(runId);
  for (let attempt = 0; attempt < 1_000; attempt++) {
    if (["terminal", "waiting_authorization", "suspended_manual"].includes(String(lookup.engine_state))) break;
    await new Promise<void>((resolve) => setTimeout(resolve, 5));
    lookup = await service.lookupRun(runId);
  }
  output({ event: "resume_result", lookup });
  await service.close();
} else if (mode === "service") {
  const prepared = preparedFromEnvironment();
  const started = await service.start(
    runId,
    prepared.attempt_id,
    grantId,
    grantToken,
    grantExpiresAt,
    false,
  );
  output({ event: "service_started", started });
  await hold();
} else if (mode === "cancel") {
  const prepared = preparedFromEnvironment();
  const runtime = await (service as unknown as InternalService).ensureSession(sessionId, false, runtimeProfile);
  runtime.adapter.attachPrepared(prepared);
  const harness = (runtime.adapter as unknown as { harness: InternalHarness }).harness;
  const session = (runtime.adapter as unknown as { session: {
    getRegister(namespace: string, key: string): Promise<{ value: unknown } | undefined>;
  } }).session;
  const storage = harness.sessionStorage;
  const originalMutate = storage.mutate.bind(storage);
  let boundaryReached = false;
  let releaseBoundary: (() => void) | undefined;
  const boundaryRelease = new Promise<void>((resolve) => {
    releaseBoundary = resolve;
  });
  storage.mutate = async <T>(
    lane: string,
    transaction: (mutator: unknown) => T | Promise<T>,
  ): Promise<T> => {
    const result = await originalMutate(lane, transaction);
    if (!boundaryReached) {
      const register = await session.getRegister("op.state", prepared.operation_id);
      const state = register?.value as { control?: { status?: string } } | undefined;
      if (state?.control?.status === "cancel_requested") {
        boundaryReached = true;
        output({ event: "cancel_committed_before_signal" });
        await boundaryRelease;
      }
    }
    return result;
  };
  process.on("message", (message: unknown) => {
    if (message === "abort") {
      void harness.requestAbort(prepared.operation_id).then(async (result) => {
        output({ event: "abort_requested", result });
        let lookup = await service.lookupRun(runId);
        for (let attempt = 0; attempt < 1_000 && lookup.engine_state !== "terminal"; attempt++) {
          await new Promise<void>((resolve) => setTimeout(resolve, 5));
          lookup = await service.lookupRun(runId);
        }
        output({ event: "cancel_result", lookup });
        await service.close();
        process.exit(0);
      });
    } else if (message === "release_abort_boundary") {
      releaseBoundary?.();
      releaseBoundary = undefined;
    }
  });
  const started = await service.start(
    runId,
    prepared.attempt_id,
    grantId,
    grantToken,
    grantExpiresAt,
    false,
  );
  output({ event: "cancel_started", started });
  await hold();
} else {
  const prepared = preparedFromEnvironment();
  const runtime = await (service as unknown as InternalService).ensureSession(sessionId, false, runtimeProfile);
  if (scenario === "7") {
    runtime.toolGateway?.installTestBoundaryHook(async (boundary) => {
      output({ event: boundary });
      await hold();
    });
  }
  runtime.adapter.attachPrepared(prepared);
  runtime.authorization.current = {
    runId,
    sessionId,
    attemptId: prepared.attempt_id,
    grantId,
    grantToken,
  };
  await runtime.adapter.activateGrant(prepared.operation_id, grantId, grantExpiresAt);
  output({ event: "activated" });
  if (mode === "activate") {
    process.on("message", (message: unknown) => {
      if (message === "drive") {
        void runtime.adapter.drivePrepared(prepared.operation_id).then(
          (result) => output({ event: "old_owner_drive", result }),
          (error: unknown) => output({
            event: "old_owner_rejected",
            error: error instanceof Error ? error.message : String(error),
          }),
        );
      }
    });
    await hold();
  }

  const harness = (runtime.adapter as unknown as { harness: InternalHarness }).harness;
  const drive = harness.drive({ operationId: prepared.operation_id, waitForRetry: false, pollDeferred: false });
  drive.catch(() => undefined);
  process.on("message", (message: unknown) => {
    if (message === "abort") {
      void harness.requestAbort(prepared.operation_id).then((result) => output({ event: "abort_requested", result }));
    }
  });
  while (true) {
    const register = await (runtime.adapter as unknown as { session: {
      getRegister(namespace: string, key: string): Promise<{ value: unknown } | undefined>;
    } }).session.getRegister("op.state", prepared.operation_id);
    const state = register?.value as {
      phase?: { kind?: string; batch?: { calls?: Array<{ status?: string }> } };
    } | undefined;
    if (
      mode === "position4" && state?.phase?.kind === "tools" &&
      state.phase.batch?.calls?.every((call) => call.status === "planned")
    ) {
      output({ event: "position4" });
      await hold();
    }
    const action = await harness.peekAction();
    if (action === undefined) {
      await new Promise<void>((resolve) => setImmediate(resolve));
      continue;
    }
    output({ event: "action", kind: action.kind });
    await harness.executeAction();
  }
}
