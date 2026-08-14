const prohibitedDirectProviderMarker = ["mini", "max"].join("");
const forbiddenEnvironmentKeys = [
  ["MINI", "MAX_API_KEY"].join(""),
  ["MINI", "MAX_CN_API_KEY"].join(""),
];

export interface RuntimeConfig {
  enabled: boolean;
  host: "127.0.0.1" | "::1";
  port: number;
  serviceToken: string | undefined;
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
  const providerIdentity = (environment.AGENT_RUNTIME_PROVIDER_ID ?? "").toLocaleLowerCase("en-US");
  if (providerIdentity.includes(prohibitedDirectProviderMarker)) {
    throw new Error("agent_runtime_forbidden_provider_identity");
  }
  const modelIdentity = (environment.AGENT_RUNTIME_MODEL_ID ?? "").toLocaleLowerCase("en-US");
  if (modelIdentity.includes(prohibitedDirectProviderMarker)) {
    throw new Error("agent_runtime_forbidden_model_identity");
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
  const testOnlyEffectProbeEnabled = readBoolean(
    "AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED",
    environment.AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED,
    false,
  );
  if (testOnlyEffectProbeEnabled && environment.NODE_ENV !== "test") {
    throw new Error("agent_runtime_test_only_effect_probe_forbidden");
  }
  return { enabled, host, port, serviceToken, testOnlyEffectProbeEnabled };
}
