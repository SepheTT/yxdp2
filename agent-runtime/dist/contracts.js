import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import Ajv2020Module from "ajv/dist/2020.js";
import addFormatsModule from "ajv-formats";
import canonicalize from "canonicalize";
const Ajv2020 = Ajv2020Module;
const addFormats = addFormatsModule;
export const CONTRACT_FILES = [
    "authoring-candidate-snapshot.schema.json",
    "authoring-draft-get-args.schema.json",
    "authoring-draft-revise-args.schema.json",
    "capability-grant.schema.json",
    "model-gateway-request.schema.json",
    "model-stream.schema.json",
    "model-receipt.schema.json",
    "tool-invocation.schema.json",
    "tool-receipt.schema.json",
    "completion-request.schema.json",
    "completion-receipt.schema.json",
    "tool-acceptance.schema.json",
    "tool-accepted-entry.schema.json",
    "tool-invocation-status.schema.json",
    "host-directive.schema.json",
    "assistant-finalization-request.schema.json",
    "assistant-finalization-receipt.schema.json",
    "run-skill-result.schema.json",
    "committed-messages.schema.json",
    "live-event.schema.json",
    "run-binding-entry.schema.json",
    "run-terminal-entry.schema.json",
    "agent-event.schema.json",
];
const runtimeDirectory = dirname(fileURLToPath(import.meta.url));
export const repositoryRoot = resolve(runtimeDirectory, "..", "..");
const contractRootCandidates = [
    resolve(repositoryRoot, "backend", "app", "contracts", "agent-runtime", "v1"),
    resolve(repositoryRoot, "contracts", "agent-runtime", "v1"),
];
const existingContractRoots = contractRootCandidates.filter((candidate) => existsSync(resolve(candidate, "runtime-constants.json")));
if (existingContractRoots.length !== 1) {
    throw new Error("agent_runtime_contract_root_invalid");
}
export const contractRoot = existingContractRoots[0];
function readJson(path) {
    return JSON.parse(readFileSync(path, "utf8"));
}
function asJsonRecord(value, errorCode) {
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
        throw new Error(errorCode);
    }
    return value;
}
function readHashPreimageManifest() {
    const value = asJsonRecord(readJson(resolve(contractRoot, "hash-preimages.json")), "agent_runtime_hash_preimage_manifest_invalid");
    if (value.schema_version !== "agent-runtime.v1") {
        throw new Error("agent_runtime_hash_preimage_manifest_version_invalid");
    }
    const domains = asJsonRecord(value.domains, "agent_runtime_hash_preimage_domains_invalid");
    return value;
}
const hashPreimageManifest = readHashPreimageManifest();
function isSchema(value) {
    return typeof value === "object" && value !== null && "$id" in value && typeof value.$id === "string";
}
const ajv = new Ajv2020({ allErrors: true, strict: true });
addFormats(ajv);
const validators = new Map();
const schemas = new Map();
for (const file of CONTRACT_FILES) {
    const schema = readJson(resolve(contractRoot, file));
    if (!isSchema(schema)) {
        throw new Error(`agent_runtime_schema_missing_id:${file}`);
    }
    ajv.addSchema(schema);
    schemas.set(file, schema);
}
for (const file of CONTRACT_FILES) {
    const schema = schemas.get(file);
    if (!schema) {
        throw new Error(`agent_runtime_schema_missing:${file}`);
    }
    const validator = ajv.getSchema(schema.$id);
    if (!validator) {
        throw new Error(`agent_runtime_schema_not_compiled:${file}`);
    }
    validators.set(file, validator);
}
export function validateContract(schemaFile, value) {
    const validator = validators.get(schemaFile);
    if (!validator) {
        throw new Error(`agent_runtime_schema_unknown:${schemaFile}`);
    }
    const valid = validator(value);
    const errors = (validator.errors ?? []).map((error) => `${error.instancePath || "/"} ${error.message ?? "invalid"}`);
    return { valid, errors };
}
export function canonicalBytes(value) {
    const encoded = canonicalize(value);
    if (encoded === undefined) {
        throw new Error("agent_runtime_jcs_unsupported_value");
    }
    return Buffer.from(encoded, "utf8");
}
export function canonicalSha256(value) {
    return createHash("sha256").update(canonicalBytes(value)).digest("hex");
}
function decodeJsonPointerToken(token) {
    return token.replaceAll("~1", "/").replaceAll("~0", "~");
}
function projectJsonPointer(input, pointer) {
    if (!pointer.startsWith("/")) {
        throw new Error("agent_runtime_hash_pointer_invalid");
    }
    let current = input;
    for (const rawToken of pointer.slice(1).split("/")) {
        const token = decodeJsonPointerToken(rawToken);
        const record = asJsonRecord(current, "agent_runtime_hash_pointer_parent_invalid");
        if (!Object.hasOwn(record, token)) {
            throw new Error(`agent_runtime_hash_pointer_missing:${pointer}`);
        }
        current = record[token];
    }
    return current;
}
function projectExactObject(input, keys) {
    const record = asJsonRecord(input, "agent_runtime_hash_exact_object_invalid");
    const actualKeys = Object.keys(record).sort();
    const expectedKeys = [...keys].sort();
    if (actualKeys.length !== expectedKeys.length || actualKeys.some((key, index) => key !== expectedKeys[index])) {
        throw new Error("agent_runtime_hash_exact_object_fields_invalid");
    }
    return Object.fromEntries(keys.map((key) => [key, record[key]]));
}
export function projectHashPreimage(domain, input) {
    const definition = hashPreimageManifest.domains[domain];
    if (!definition) {
        throw new Error(`agent_runtime_hash_domain_unknown:${domain}`);
    }
    const projection = definition.projection;
    if (projection.kind === "json_pointer") {
        return projectJsonPointer(input, projection.pointer);
    }
    if (projection.kind === "omit_keys") {
        const record = asJsonRecord(input, "agent_runtime_hash_omit_object_invalid");
        for (const key of projection.keys) {
            if (!Object.hasOwn(record, key)) {
                throw new Error(`agent_runtime_hash_omit_key_missing:${key}`);
            }
        }
        return Object.fromEntries(Object.entries(record).filter(([key]) => !projection.keys.includes(key)));
    }
    return projectExactObject(input, projection.keys);
}
export function canonicalDomainHash(domain, input) {
    return canonicalSha256(projectHashPreimage(domain, input));
}
function uuidBytes(value) {
    const compact = value.replaceAll("-", "");
    if (!/^[0-9a-fA-F]{32}$/.test(compact)) {
        throw new Error("agent_runtime_uuid_invalid");
    }
    return Buffer.from(compact, "hex");
}
export function uuidV5(namespace, name) {
    const digest = createHash("sha1").update(uuidBytes(namespace)).update(Buffer.from(name, "utf8")).digest();
    digest[6] = (digest[6] ?? 0) & 0x0f | 0x50;
    digest[8] = (digest[8] ?? 0) & 0x3f | 0x80;
    const hex = digest.subarray(0, 16).toString("hex");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
export function readRuntimeConstants() {
    const value = readJson(resolve(contractRoot, "runtime-constants.json"));
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
        throw new Error("agent_runtime_constants_invalid");
    }
    return value;
}
export function readDefaultAgentSystemPrompt() {
    const constants = readRuntimeConstants();
    const expected = constants.DEFAULT_AGENT_SYSTEM_PROMPT_SHA256;
    if (typeof expected !== "string" || !/^[0-9a-f]{64}$/.test(expected)) {
        throw new Error("agent_default_system_prompt_hash_invalid");
    }
    const path = resolve(contractRoot, "default-agent-assets", "system-prompt.md");
    let content;
    try {
        content = readFileSync(path);
    }
    catch {
        throw new Error("agent_default_system_prompt_missing");
    }
    const actual = createHash("sha256").update(content).digest("hex");
    if (actual !== expected)
        throw new Error("agent_default_system_prompt_hash_mismatch");
    return content.toString("utf8");
}
//# sourceMappingURL=contracts.js.map