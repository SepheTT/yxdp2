import assert from "node:assert/strict";
import test from "node:test";
import { loadRuntimeConfig } from "../config.js";
const forbiddenKeys = [
    ["MINI", "MAX_API_KEY"].join(""),
    ["MINI", "MAX_CN_API_KEY"].join(""),
];
const forbiddenProvider = ["mini", "max"].join("");
const forbiddenModels = [
    ["Mini", "Max-M2.5"].join(""),
    ["Mini", "Max-M3"].join(""),
];
const enabledEnvironment = {
    AGENT_RUNTIME_ENABLED: "true",
    AGENT_RUNTIME_SERVICE_TOKEN: "node-service-token-at-least-32-characters",
    AGENT_RUNTIME_PYTHON_GATEWAY_URL: "http://127.0.0.1:8000",
    AGENT_RUNTIME_PYTHON_SERVICE_TOKEN: "python-service-token-at-least-32-characters",
    AGENT_RUNTIME_PG_DSN: "postgresql://localhost/agent-runtime-test",
};
test("runtime is disabled and loopback-only by default", () => {
    const config = loadRuntimeConfig({});
    assert.equal(config.enabled, false);
    assert.equal(config.host, "127.0.0.1");
});
test("enabled runtime requires a strong internal service token", () => {
    assert.throws(() => loadRuntimeConfig({ AGENT_RUNTIME_ENABLED: "true" }), /service_token_invalid/);
});
test("enabled runtime pins loopback Python gateway and bounded PostgreSQL pool", () => {
    assert.equal(loadRuntimeConfig(enabledEnvironment).pgPoolMax, 10);
    assert.throws(() => loadRuntimeConfig({ ...enabledEnvironment, AGENT_RUNTIME_PYTHON_GATEWAY_URL: "https://example.com" }), /python_gateway_must_be_loopback_http/);
    for (const value of ["1", "21", "2.5"]) {
        assert.throws(() => loadRuntimeConfig({ ...enabledEnvironment, AGENT_RUNTIME_PG_POOL_MAX: value }), /pg_pool_max_invalid/);
    }
});
test("non-loopback binding is rejected", () => {
    assert.throws(() => loadRuntimeConfig({ AGENT_RUNTIME_HOST: "0.0.0.0" }), /host_must_be_loopback/);
});
test("forbidden provider environment is rejected when present, including empty values", () => {
    for (const key of forbiddenKeys) {
        assert.throws(() => loadRuntimeConfig({ [key]: "present" }), /forbidden_provider_environment/);
        assert.throws(() => loadRuntimeConfig({ [key]: "" }), /forbidden_provider_environment/);
    }
});
test("direct provider and every matching synthetic model identity are rejected", () => {
    assert.throws(() => loadRuntimeConfig({ AGENT_RUNTIME_PROVIDER_ID: forbiddenProvider }), /forbidden_provider_identity/);
    for (const model of forbiddenModels) {
        assert.throws(() => loadRuntimeConfig({ AGENT_RUNTIME_MODEL_ID: model }), /forbidden_model_identity/);
    }
    assert.doesNotThrow(() => loadRuntimeConfig({
        AGENT_RUNTIME_PROVIDER_ID: "yxdp-python-gateway",
        AGENT_RUNTIME_MODEL_ID: "general_capability_authoring_v1",
    }));
});
test("test-only probe gate cannot open outside NODE_ENV=test", () => {
    assert.throws(() => loadRuntimeConfig({ AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED: "true", NODE_ENV: "production" }), /test_only_effect_probe_forbidden/);
});
//# sourceMappingURL=config.test.js.map