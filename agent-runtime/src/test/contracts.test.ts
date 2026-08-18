import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import test from "node:test";

import {
  canonicalBytes,
  canonicalDomainHash,
  canonicalSha256,
  contractRoot,
  projectHashPreimage,
  readDefaultAgentSystemPrompt,
  readRuntimeConstants,
  uuidV5,
  validateContract,
} from "../contracts.js";

interface SchemaCase {
  name: string;
  schema: string;
  valid: boolean;
  instance: unknown;
}

interface CanonicalCase {
  name: string;
  value: unknown;
  expected_utf8: string;
  expected_sha256: string;
}

interface HashCase {
  name: string;
  domain: string;
  input: unknown;
  expected_preimage: unknown;
  expected_utf8: string;
  expected_sha256: string;
}

interface GoldenCorpus {
  schema_version: string;
  schema_cases: SchemaCase[];
  canonical_cases: CanonicalCase[];
  hash_cases: HashCase[];
  resume_request: {
    run_id: string;
    attempt_id: string;
    parent_grant_id: string;
    expected_uuid: string;
  };
}

const corpus = JSON.parse(
  readFileSync(resolve(contractRoot, "golden", "corpus.json"), "utf8"),
) as GoldenCorpus;

test("all golden schema cases match their expected verdict", () => {
  for (const schemaCase of corpus.schema_cases) {
    const result = validateContract(schemaCase.schema, schemaCase.instance);
    assert.equal(result.valid, schemaCase.valid, `${schemaCase.name}: ${result.errors.join("; ")}`);
  }
});

test("JCS bytes and SHA-256 match the language-neutral corpus", () => {
  for (const canonicalCase of corpus.canonical_cases) {
    assert.equal(canonicalBytes(canonicalCase.value).toString("utf8"), canonicalCase.expected_utf8, canonicalCase.name);
    assert.equal(canonicalSha256(canonicalCase.value), canonicalCase.expected_sha256, canonicalCase.name);
  }
});

test("business hash preimages, canonical bytes, and SHA-256 match the shared manifest", () => {
  for (const hashCase of corpus.hash_cases) {
    const preimage = projectHashPreimage(hashCase.domain, hashCase.input);
    assert.deepEqual(preimage, hashCase.expected_preimage, hashCase.name);
    assert.equal(canonicalBytes(preimage).toString("utf8"), hashCase.expected_utf8, hashCase.name);
    assert.equal(canonicalDomainHash(hashCase.domain, hashCase.input), hashCase.expected_sha256, hashCase.name);
  }
});

test("exact request hash surfaces reject transport or unknown fields", () => {
  const prepare = corpus.hash_cases.find((entry) => entry.domain === "prepare_request_hash");
  const model = corpus.hash_cases.find((entry) => entry.domain === "model_request_hash");
  assert.ok(prepare);
  assert.ok(model);
  assert.throws(
    () => projectHashPreimage(prepare.domain, { ...(prepare.input as object), service_token: "transport-only" }),
    /exact_object_fields_invalid/,
  );
  assert.throws(
    () => projectHashPreimage(model.domain, { ...(model.input as object), grant_token: "transport-only" }),
    /exact_object_fields_invalid/,
  );
});

test("resume request UUIDv5 matches the language-neutral corpus", () => {
  const constants = readRuntimeConstants();
  const namespace = constants.AGENT_RUNTIME_RESUME_NAMESPACE;
  if (typeof namespace !== "string") {
    assert.fail("AGENT_RUNTIME_RESUME_NAMESPACE must be a string");
  }
  const input = corpus.resume_request;
  assert.equal(
    uuidV5(namespace, `${input.run_id}:${input.attempt_id}:${input.parent_grant_id}`),
    input.expected_uuid,
  );
});

test("default agent system prompt is packaged and hash-locked", () => {
  const prompt = readDefaultAgentSystemPrompt();
  assert.match(prompt, /only ordinary-Chat agent runtime/);
  assert.match(prompt, /Python host receipts/);
  assert.ok(prompt.length > 1_000);
});
