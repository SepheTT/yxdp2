import assert from "node:assert/strict";
import test from "node:test";
import { loadRuntimeConfig } from "../config.js";
const forbiddenKeys = [
    ["MINI", "MAX_API_KEY"].join(""),
    ["MINI", "MAX_CN_API_KEY"].join(""),
];
const enabledEnvironment = {
    AGENT_RUNTIME_ENABLED: "true",
    AGENT_RUNTIME_SERVICE_TOKEN: "node-service-token-at-least-32-characters",
    AGENT_RUNTIME_PYTHON_GATEWAY_URL: "http://127.0.0.1:8000",
    AGENT_RUNTIME_PYTHON_SERVICE_TOKEN: "python-service-token-at-least-32-characters",
    AGENT_RUNTIME_PG_DSN: "postgresql://localhost/agent-runtime-test",
};
function stats(options = {}) {
    return {
        uid: options.uid ?? 0,
        gid: options.gid ?? 10001,
        mode: options.mode ?? 0o100440,
        size: options.size ?? 96,
        isFile: () => options.symlink !== true,
        isSymbolicLink: () => options.symlink === true,
    };
}
const productionEnvironment = {
    AGENT_RUNTIME_ENABLED: "true",
    AGENT_RUNTIME_SERVICE_TOKEN: "node-service-token-at-least-32-characters",
    AGENT_RUNTIME_PYTHON_GATEWAY_URL: "http://127.0.0.1:8000",
    AGENT_RUNTIME_PYTHON_SERVICE_TOKEN: "python-service-token-at-least-32-characters",
    AGENT_RUNTIME_PG_DSN_FILE: "/run/secrets/agent_runtime_pg_dsn",
    AGENT_RUNTIME_PG_SCHEMA: "agent_runtime",
    AGENT_RUNTIME_PG_POOL_MAX: "10",
    AGENT_RUNTIME_LEASE_TTL_MS: "30000",
    AGENT_RUNTIME_LEASE_HEARTBEAT_MS: "10000",
    AGENT_RUNTIME_HOST: "127.0.0.1",
    AGENT_RUNTIME_PORT: "8091",
    AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED: "false",
    NODE_ENV: "production",
    HOME: "/home/agent-runtime",
    PATH: "/usr/local/bin:/usr/bin:/bin",
    HOSTNAME: "agent-runtime-container",
    NODE_VERSION: "22.19.0",
    YARN_VERSION: "1.22.22",
};
const productionIo = {
    lstat: () => stats(),
    stat: () => stats(),
    readFile: () => "postgresql://agent_runtime_app:secret@postgres:5432/pharmacy_review\n",
};
test("runtime is disabled and loopback-only by default", () => {
    const config = loadRuntimeConfig({});
    assert.equal(config.enabled, false);
    assert.equal(config.host, "127.0.0.1");
    assert.equal(config.deepAgentContextBudgetMode, "off");
    assert.equal(config.deepAgentContextHistoryTurns, 4);
    assert.equal(config.deepAgentContextHistoryChars, 12_000);
});
test("deep-agent context budget configuration is strict and bounded", () => {
    const bounded = loadRuntimeConfig({
        DEEP_AGENT_CONTEXT_BUDGET_MODE: "bounded",
        DEEP_AGENT_CONTEXT_HISTORY_TURNS: "8",
        DEEP_AGENT_CONTEXT_HISTORY_CHARS: "32000",
    });
    assert.equal(bounded.deepAgentContextBudgetMode, "bounded");
    assert.equal(bounded.deepAgentContextHistoryTurns, 8);
    assert.equal(bounded.deepAgentContextHistoryChars, 32_000);
    assert.equal(loadRuntimeConfig({ DEEP_AGENT_CONTEXT_BUDGET_MODE: "" }).deepAgentContextBudgetMode, "off");
    for (const mode of ["ON", "true", "invalid"]) {
        assert.throws(() => loadRuntimeConfig({ DEEP_AGENT_CONTEXT_BUDGET_MODE: mode }), /deep_agent_context_budget_mode_invalid/);
    }
    for (const turns of ["0", "9", "1.5", "not-a-number"]) {
        assert.throws(() => loadRuntimeConfig({ DEEP_AGENT_CONTEXT_HISTORY_TURNS: turns }), /config_integer_invalid:DEEP_AGENT_CONTEXT_HISTORY_TURNS/);
    }
    for (const chars of ["1999", "32001", "2000.5", "not-a-number"]) {
        assert.throws(() => loadRuntimeConfig({ DEEP_AGENT_CONTEXT_HISTORY_CHARS: chars }), /config_integer_invalid:DEEP_AGENT_CONTEXT_HISTORY_CHARS/);
    }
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
test("production accepts only the exact secret file and exact container environment", () => {
    const config = loadRuntimeConfig(productionEnvironment, productionIo);
    assert.equal(config.pgDsnSource, "file");
    assert.equal(config.pgDsn, "postgresql://agent_runtime_app:secret@postgres:5432/pharmacy_review");
    assert.throws(() => loadRuntimeConfig({ ...productionEnvironment, UNREVIEWED_CONTAINER_KEY: "1" }, productionIo), /python_owned_or_provider_environment/);
    assert.throws(() => loadRuntimeConfig({ ...productionEnvironment, AGENT_RUNTIME_PG_DSN: "postgresql://direct" }, productionIo), /dsn_sources_conflict/);
    assert.throws(() => loadRuntimeConfig({ ...productionEnvironment, AGENT_RUNTIME_PG_DSN_FILE: undefined, AGENT_RUNTIME_PG_DSN: "postgresql://direct" }, productionIo), /dsn_environment_forbidden_in_production/);
});
test("production DSN secret rejects symlinks, ownership, mode, and identity drift", () => {
    assert.throws(() => loadRuntimeConfig(productionEnvironment, { ...productionIo, lstat: () => stats({ symlink: true }) }), /dsn_file_type_invalid/);
    for (const invalid of [
        stats({ uid: 501 }), stats({ gid: 20 }), stats({ mode: 0o100400 }),
    ]) {
        assert.throws(() => loadRuntimeConfig(productionEnvironment, { ...productionIo, stat: () => invalid }), /dsn_file_permissions_invalid/);
    }
    for (const dsn of [
        "postgresql://postgres:secret@postgres:5432/pharmacy_review",
        "postgresql://agent_runtime_app:secret@postgres:5432/other",
        "postgresql://agent_runtime_app@postgres:5432/pharmacy_review",
        "not-a-url-with-password=must-not-leak",
    ]) {
        let error;
        try {
            loadRuntimeConfig(productionEnvironment, { ...productionIo, readFile: () => dsn });
        }
        catch (caught) {
            error = caught;
        }
        assert.ok(error instanceof Error);
        assert.match(error.message, /dsn_file_content_invalid/);
        assert.doesNotMatch(JSON.stringify(error), /must-not-leak/);
        assert.doesNotMatch(String(error), /must-not-leak/);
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
test("Python-owned keys and provider credentials are rejected even when empty", () => {
    for (const key of [
        "AGENT_RUNTIME_GRANT_DERIVATION_KEY",
        "SETTINGS_ENCRYPTION_KEY",
        "LLM_API_KEY",
        "OPENAI_API_KEY",
        "LLM_API_BASE",
        "OPENAI_BASE_URL",
        "QDRANT_API_KEY",
        "QDRANT_URL",
        "QDRANT_TIMEOUT_SECONDS",
        "EMBEDDING_MODEL_NAME",
        "RERANKER_MODEL_NAME",
        "WEB_SEARCH_PROVIDER",
        "MINERU_API_TOKEN",
        "VLM_OCR_INTERNAL_TOKEN",
        "VLM_OCR_MODEL",
        "LANGFUSE_SECRET_KEY",
        "GITHUB_TOKEN",
        "JWT_SECRET",
        "ADMIN_TOKEN",
        "STUDIO_TOKEN_SECRET",
        "MCP_HMAC_SECRET",
        "FUTURE_PROVIDER_API_TOKEN",
        "MODEL_REGISTRY_ENABLED",
        "CHAT_AVAILABLE_MODELS",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "ANTHROPIC_API_VERSION",
        "FUTURE_PROVIDER_REGION",
    ]) {
        assert.throws(() => loadRuntimeConfig({ ...enabledEnvironment, [key]: "provider-or-python-owned-secret" }), /python_owned_or_provider_environment/);
        assert.throws(() => loadRuntimeConfig({ ...enabledEnvironment, [key]: "" }), /python_owned_or_provider_environment/);
    }
    assert.doesNotThrow(() => loadRuntimeConfig({
        ...enabledEnvironment,
        HOME: "/runtime-home",
        PATH: "/runtime-bin",
        NODE_ENV: "development",
        __CF_USER_TEXT_ENCODING: "0x1F5:0x19:0x34",
    }));
});
test("direct provider and model identity environment is never accepted", () => {
    for (const key of ["AGENT_RUNTIME_PROVIDER_ID", "AGENT_RUNTIME_MODEL_ID"]) {
        assert.throws(() => loadRuntimeConfig({ [key]: "any-direct-identity" }), /python_owned_or_provider_environment/);
    }
});
test("test-only probe gate cannot open outside NODE_ENV=test", () => {
    assert.throws(() => loadRuntimeConfig({ AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED: "true", NODE_ENV: "production" }), /test_only_effect_probe_forbidden/);
});
//# sourceMappingURL=config.test.js.map