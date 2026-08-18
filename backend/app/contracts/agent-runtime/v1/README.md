# Agent Runtime V1 contracts

These JSON Schemas are the language-neutral protocol truth for the planned
yxdp2 Agent Runtime. TypeScript and Python types are adapters; they may not
replace or diverge from these files.

Status: the Phase 0 contract freeze is unchanged. Phase 1 implements the Pi R1
Harness foundation and PostgreSQL storage adapter, but these contracts are not
yet connected to product routes or clinical decision paths.

Rules:

- JSON Schema draft 2020-12.
- Every payload has `schema_version: "agent-runtime.v1"`.
- Protocol envelopes and defined nested records reject unknown fields. The
  `args` and `result` payloads are intentionally opaque at this envelope layer;
  Python must validate them against the selected tool's own schema before any
  effect or completion decision.
- Hashes use lowercase SHA-256 over UTF-8 RFC 8785 JCS bytes, except the
  separately specified CapabilityGrant HMAC construction. The exact preimage
  projection for every `args_hash`, `request_hash`, and
  `prepare_request_hash` is frozen in `hash-preimages.json`; adapters must use
  that manifest and reject missing/unknown exact-body fields. In particular,
  `CompletionRequestV1.request_hash` is computed after omitting only the
  `request_hash` field itself, so it is not self-referential.
- `golden/corpus.json` is shared by Node and Python verification and contains
  real Tool, Completion, prepare, and model-gateway hash preimages with exact
  canonical bytes and digests.
- Breaking changes require a new protocol version.

Verification:

```bash
backend/.venv/bin/python backend/app/contracts/agent-runtime/v1/verify_python.py
cd agent-runtime && npm run check
```
