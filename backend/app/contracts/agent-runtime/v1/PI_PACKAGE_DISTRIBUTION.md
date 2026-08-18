# Pi package namespace and offline distribution

## Frozen decision

V1 keeps the upstream-compatible package names
`@earendil-works/pi-agent-core`, `@earendil-works/pi-ai`, and
`@earendil-works/pi-telemetry`. Renaming the scope would touch imports and
workspace dependency edges throughout the fork without improving the product
security boundary. Fork ownership is instead explicit in the exact
`0.84.1-yxdp.N` version and the recorded full-history fork commit.

These fork packages must not be published to the public npm registry. V1 also
does not add Verdaccio or another permanent package-registry service for three
private artifacts.

## Repository-owned Pi bundle

The three immutable tarballs live under
`third_party/pi/<exact-fork-version>/` with a manifest containing package
identity, upstream and fork commits, SHA-256, and SHA-512. `agent-runtime`
references only these manifest-listed tarballs through repository-relative
`file:` paths. Absolute paths, paths outside `third_party/pi/`, version ranges,
and unmanifested tarballs are forbidden.

The relative `file:` lock entries are the production offline source for the
three controlled-fork packages. This replaces the earlier blanket prohibition
on delivery `file:` entries; arbitrary developer paths remain prohibited.

## Transitive npm closure

The Pi tarballs are only three members of the Node dependency closure. A release
builder with approved network access must populate a content-addressable npm
cache by running the exact committed `agent-runtime/package-lock.json`. The
delivery bundle contains that cache, but the generated cache is not committed
to Git.

Before delivery, a clean network-disabled environment must run:

```bash
npm ci --ignore-scripts --offline --cache <delivery-bundle>/npm-cache
```

The release evidence must include the committed lockfile, the Pi manifest,
cache file hashes, the CycloneDX SBOM, `npm audit` output, and the successful
clean offline install. A cache created from a different lockfile is invalid.

## Upgrade rule

Every Pi upgrade uses a new `0.84.1-yxdp.N` or rebased upstream version
directory and a new fork commit. Existing version directories are immutable.
The old bundle remains available for rollback; changing bytes without changing
the version and manifest is a release-blocking integrity failure.
