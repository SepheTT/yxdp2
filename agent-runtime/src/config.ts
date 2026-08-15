const forbiddenEnvironmentKeys = [
  ["MINI", "MAX_API_KEY"].join(""),
  ["MINI", "MAX_CN_API_KEY"].join(""),
];
const allowedEnvironmentKeys = new Set([
  "HOME",
  "PATH",
  "NODE_ENV",
  "__CF_USER_TEXT_ENCODING",
  "AGENT_RUNTIME_ENABLED",
  "AGENT_RUNTIME_HOST",
  "AGENT_RUNTIME_PORT",
  "AGENT_RUNTIME_SERVICE_TOKEN",
  "AGENT_RUNTIME_PYTHON_GATEWAY_URL",
  "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN",
  "AGENT_RUNTIME_PG_DSN",
  "AGENT_RUNTIME_PG_SCHEMA",
  "AGENT_RUNTIME_PG_POOL_MAX",
  "AGENT_RUNTIME_LEASE_TTL_MS",
  "AGENT_RUNTIME_LEASE_HEARTBEAT_MS",
  "AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED",
]);

export interface RuntimeConfig {
  enabled: boolean;
  host: "127.0.0.1" | "::1";
  port: number;
  serviceToken: string | undefined;
  pythonGatewayUrl: string | undefined;
  pythonServiceToken: string | undefined;
  pgDsn: string | undefined;
  pgSchema: string;
  pgPoolMax: number;
  leaseTtlMs: number;
  leaseHeartbeatMs: number;
  testOnlyEffectProbeEnabled: boolean;
}

function readBoolean(name: string, raw: string | undefined, defaultValue: boolean): boolean {
  if (raw === undefined || raw === "") {
    return defaultValue;
  }
  if (raw === "true") {
    return true;
  }
  if (raw === "false") {
    return false;
  }
  throw new Error(`agent_runtime_config_boolean_invalid:${name}`);
}

export function assertForbiddenRuntimeConfiguration(environment: NodeJS.ProcessEnv): void {
  for (const key of forbiddenEnvironmentKeys) {
    if (Object.hasOwn(environment, key)) {
      throw new Error("agent_runtime_forbidden_provider_environment");
    }
  }
  for (const key of Object.keys(environment)) {
    if (!allowedEnvironmentKeys.has(key)) {
      throw new Error("agent_runtime_python_owned_or_provider_environment");
    }
  }
}

export function loadRuntimeConfig(environment: NodeJS.ProcessEnv = process.env): RuntimeConfig {
  assertForbiddenRuntimeConfiguration(environment);
  const enabled = readBoolean("AGENT_RUNTIME_ENABLED", environment.AGENT_RUNTIME_ENABLED, false);
  const host = environment.AGENT_RUNTIME_HOST ?? "127.0.0.1";
  if (host !== "127.0.0.1" && host !== "::1") {
    throw new Error("agent_runtime_host_must_be_loopback");
  }
  const port = Number(environment.AGENT_RUNTIME_PORT ?? "8091");
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error("agent_runtime_port_invalid");
  }
  const serviceToken = environment.AGENT_RUNTIME_SERVICE_TOKEN;
  if (enabled && (serviceToken?.length ?? 0) < 32) {
    throw new Error("agent_runtime_service_token_invalid");
  }
  const pythonGatewayUrl = environment.AGENT_RUNTIME_PYTHON_GATEWAY_URL;
  const pythonServiceToken = environment.AGENT_RUNTIME_PYTHON_SERVICE_TOKEN;
  const pgDsn = environment.AGENT_RUNTIME_PG_DSN;
  const pgSchema = environment.AGENT_RUNTIME_PG_SCHEMA ?? "agent_runtime";
  if (!/^[a-z_][a-z0-9_]*$/.test(pgSchema)) throw new Error("agent_runtime_pg_schema_invalid");
  const pgPoolMax = Number(environment.AGENT_RUNTIME_PG_POOL_MAX ?? "10");
  if (!Number.isSafeInteger(pgPoolMax) || pgPoolMax < 2 || pgPoolMax > 20) {
    throw new Error("agent_runtime_pg_pool_max_invalid");
  }
  if (enabled) {
    if (pythonGatewayUrl === undefined) throw new Error("agent_runtime_python_gateway_url_required");
    const gateway = new URL(pythonGatewayUrl);
    if (gateway.protocol !== "http:" || !["127.0.0.1", "[::1]", "localhost"].includes(gateway.hostname)) {
      throw new Error("agent_runtime_python_gateway_must_be_loopback_http");
    }
    if ((pythonServiceToken?.length ?? 0) < 32) throw new Error("agent_runtime_python_service_token_invalid");
    if (pgDsn === undefined || pgDsn.length === 0) throw new Error("agent_runtime_pg_dsn_required");
  }
  const leaseTtlMs = Number(environment.AGENT_RUNTIME_LEASE_TTL_MS ?? "30000");
  const leaseHeartbeatMs = Number(environment.AGENT_RUNTIME_LEASE_HEARTBEAT_MS ?? "10000");
  if (!Number.isSafeInteger(leaseTtlMs) || leaseTtlMs < 5_000 || leaseTtlMs > 300_000) {
    throw new Error("agent_runtime_lease_ttl_invalid");
  }
  if (!Number.isSafeInteger(leaseHeartbeatMs) || leaseHeartbeatMs < 1_000 || leaseHeartbeatMs >= leaseTtlMs / 2) {
    throw new Error("agent_runtime_lease_heartbeat_invalid");
  }
  const testOnlyEffectProbeEnabled = readBoolean(
    "AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED",
    environment.AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED,
    false,
  );
  if (testOnlyEffectProbeEnabled && environment.NODE_ENV !== "test") {
    throw new Error("agent_runtime_test_only_effect_probe_forbidden");
  }
  return {
    enabled,
    host,
    port,
    serviceToken,
    pythonGatewayUrl,
    pythonServiceToken,
    pgDsn,
    pgSchema,
    pgPoolMax,
    leaseTtlMs,
    leaseHeartbeatMs,
    testOnlyEffectProbeEnabled,
  };
}
