# Pi Agent Runtime V1 — Phase 0 validation

Status: **PHASE 0 COMPLETE**. Phase 0 implementation, closure-only review,
package-distribution decision, and authorized local commits are complete. No
external fork, publication, push, PR, release, deployment, database migration,
product route, or Harness spike was performed.

## Outcome

- Created an isolated yxdp2 worktree at the frozen clean base and a full-history
  local Pi clone with a baseline tag and disabled push URL.
- Froze ten language-neutral V1 schemas, a 24-case schema corpus, three generic
  JCS vectors, four business hash-preimage vectors, and one UUIDv5 vector.
  Locked Python and Node implementations agree on the exact projected bytes and
  digests.
- Added a loopback-only, disabled-by-default Node skeleton with health/readiness
  behavior and no product/Harness routes. Startup rejects either forbidden
  provider environment key by presence, including empty values, and rejects any
  matching configured or synthetic model identity.
- Removed Pi's direct MiniMax providers, endpoints, credential mappings,
  generated wrappers, active docs/defaults, and prohibited M2.7 catalog entries.
  A generated-catalog test checks both provider registration and every hosted
  catalog without broadening the Python ban to allowed M2.5/M3 routes.
- Built three exact local fork artifacts at `0.84.1-yxdp.1`; their internal
  dependencies are exact, not ranges. Dry-run file lists, tarball hashes,
  CycloneDX SBOM, license data, and unpacked full-file scan evidence are saved
  with the contracts. A standard-library verifier proves the final tarball
  bytes, dry-run file manifests, SHA-256 inventory, SHA-512 SBOM hashes, and
  portable distribution URNs are mutually consistent.
- Retained the upstream-compatible `@earendil-works` package names with exact
  `0.84.1-yxdp.1` fork versions. The three artifacts are now immutable,
  manifest-verified repository-relative dependencies under `third_party/pi/`.
  A fresh cache seed followed by a second clean `npm ci --offline` succeeded;
  no Verdaccio or other permanent registry service is required.

## Verification summary

Phase 1 baseline replay found that the recorded `jsonschema==4.26.0` artifact did not exist on the configured package index. The dependency was corrected to the latest resolvable exact version `4.25.1`; the CPython 3.11 macOS arm64 wheel set and hashes were regenerated, and the Python contract verifier was rerun without changing schemas, canonical bytes, or hash expectations.

| Gate | Result |
|---|---|
| yxdp2 frozen implementation base | `main == origin/main == 4eef8b963d`; isolated Phase 0 branch is one local commit ahead after closeout |
| Node 22.19.0 Agent Runtime check | pass; 11/11 tests |
| Python offline contract verifier | pass; 24 schema + 3 canonical + 4 business hash cases |
| Runtime health/readiness | `health=200`, disabled ready `503`, enabled ready `200` |
| Pi root `npm run check` | pass |
| Pi root `npm run build:offline` | pass |
| Registered Pi AI fixture run | 99 pass; 603 credential-gated skips |
| coding-agent model resolver | 47 pass |
| Pi source/generated registry marker scan | pass |
| Three unpacked tarball all-file scans | pass |
| Tarball/dry-run/SHA-256/SBOM SHA-512 consistency | pass; all three packages |
| Clean npm cache offline install | pass; 102 packages from 205 cache files |
| Agent Runtime dist/lockfile marker scan | pass |
| Three-package installed dependency audit | 0 vulnerabilities |
| `git diff --check` in both worktrees | pass |

The nine credential-gated Pi files were not live-called because no external
provider credentials were supplied. They remain in the normal test command,
compile under the root Gate, and their old-to-current invariant mapping is in
`PI_PROVIDER_FIXTURE_DISPOSITION.md`.

## Package evidence

| Package | Dry-run files | SHA-256 |
|---|---:|---|
| `@earendil-works/pi-agent-core@0.84.1-yxdp.1` | 202 | `972d7a38eb77055d86244cb880c6bdcb9b054d592763ffd88295b6c504cb9822` |
| `@earendil-works/pi-ai@0.84.1-yxdp.1` | 724 | `f55f576b643e85f72e267fa9a6ff9967fe096b5b84479c1dc1113757986da7c8` |
| `@earendil-works/pi-telemetry@0.84.1-yxdp.1` | 26 | `27956faecadf3c0144d096707dc13343a3a45036db3ec557d69f800ce97d64bb` |

The Pi fork source commit is
`a81ff19c53a1e2f566c7a239c37f3dcf6b59336e`. The CycloneDX 1.5 SBOM contains 94 components, including the four provider SDK
families brought by `pi-ai`; every component has license metadata. Its three
local-package distribution references are portable `urn:yxdp2:artifact:*`
values and contain no workstation paths. The root Pi
development tree reports one high-severity `nanoid@3.3.17` advisory through
PostCSS/Vite/Vitest. It is dev-only, absent from the three-package delivery
closure, and the tarball installation audit is clean, so it is recorded for an
upstream/tooling update rather than silently fixed by expanding Phase 0.

## Stop boundary

The two Phase 0 administrative gates are closed: the fork and yxdp2 changes are
committed locally, and `PI_PACKAGE_DISTRIBUTION.md` freezes the package identity
and offline-cache strategy. Public publishing, pushing, or adding a permanent
registry remains unauthorized.

Phase 0A still requires separate authorization. Harness changes, product
integration, and database work remain untouched.
