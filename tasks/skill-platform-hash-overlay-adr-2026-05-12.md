# Skill Platform Hash / Overlay ADR (PR48a)

Date: 2026-05-12

Status: accepted for Foundation V0

Scope: hash semantics, future clinical overlay lifecycle, and the migration boundary for dryrun / publish / cache systems.

## Decision Summary

1. `skill_versions.method_compile_hash` remains the canonical compile hash in Foundation V0.
2. Foundation V0 does not introduce `effective_method_compile_hash`, `overlay_hash`, or dual-key publish/cache logic.
3. A future active clinical overlay must create a new `skill_versions` row through the normal authoring/compile path.
4. Existing skill version rows must not be rewritten to reinterpret `method_compile_hash`.
5. Overlay provenance belongs in the effective version's source/audit tuple, not in an in-place hash mutation.
6. Clinical overlay editing requires a second approver before publish in the future UI/editor PR.

## Column Semantics

`skill_versions.method_compile_hash` means:

- canonical method compile identity for the stored skill version,
- the value compared by dryrun approval and publish gates,
- the value exported in portable package manifests,
- the value used by chart QC cache keys together with `skill_version_id` and catalog hash.

It does not mean:

- a mutable effective hash of a historical version plus an external overlay,
- a client-supplied view hash,
- a cache invalidation token for overlay UI drafts.

If future work needs a separate effective hash, it must add a new field or table in a separate migration PR. That future PR must not rename or reinterpret the existing column.

## Empty Overlay Rule

Foundation V0 has no active overlay path. Therefore the empty overlay case is a no-op:

- no persisted overlay record,
- no recomputed hash,
- no dryrun migration,
- no cache dual-key transition,
- no publish gate acceptance of alternate hash values.

This is stronger than "empty overlay produces the same mathematical hash": V0 does not run an overlay hash formula at all.

## Future Overlay Lifecycle

A future clinical overlay is a version-authoring operation:

1. Start from a base `skill_version_id`.
2. Record overlay edits as draft authoring data.
3. Compile a new skill version.
4. Store the resulting canonical `method_compile_hash` on the new version.
5. Require a fresh dryrun approval for the new version/hash pair.
6. Publish only after required second approver / clinical signoff gates pass.

The base version remains unchanged and rollback is normal version rollback.

## Provenance

The effective published version must keep the audit tuple coherent:

- `method_version`
- `method_source_doc_id`
- `source_doc_ids_json`
- `method_compile_hash`
- retrieval trace at runtime

If overlay edits derive from a source document, that source must be reflected in the new version's source fields. The overlay must not silently change the effective view while leaving `method_source_doc_id` pointed only at the old base document.

## Dryrun / Publish / Cache Impact

Foundation V0 impact is intentionally zero:

- `method_dryrun_runs.method_compile_hash` continues to match `skill_versions.method_compile_hash`.
- `publish_gate.py` continues to require exact hash equality.
- `chart_qc_finding_cache` remains keyed by the existing hash.
- portable package export keeps writing the current hash field.

Future overlays invalidate by creating a new version/hash, not by mutating old cache keys in place.

## Enforcement

PR48a ships a read-only guard script:

`tasks/contracts/scripts/skill_platform_hash_overlay_check.py`

The guard fails if Foundation V0 production files introduce overlay/effective-hash markers in the canonical hash or publish/cache paths. It is not a schema migration and it does not write data.

## Rollback

Foundation V0 rollback is document/script removal only. Because PR48a does not change production hash code, DB schema, publish gates, or cache keys, there is no data rollback path.

Future overlay PRs must provide their own rollback plan before implementation.
