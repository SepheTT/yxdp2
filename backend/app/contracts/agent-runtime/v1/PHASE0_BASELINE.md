# Phase 0 frozen baseline

## yxdp2

- implementation base: `4eef8b963dc15a53b8d59b024b1b0b7cf326d793`
- verified `main == origin/main`
- verified left/right count: `0 0`
- isolated worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime`
- local branch: `codex/pi-agent-runtime-v1`
- the original `codex/document-reupload-visual-repair` worktree contains user
  changes; none were copied, cleaned, or modified
- `codex/fix-canonical-document-source` is five commits behind and one commit
  ahead of the frozen base and touches `database_pg.py`; it is not required by
  Phase 0, but Phase 3 must re-audit and resolve that overlap before editing

## Pi

- upstream: `https://github.com/earendil-works/pi.git`
- audited commit: `9d2ec7ffabe927bfad2214c1cee25b6632a78dcf`
- package baseline: `@earendil-works/pi-agent-core@0.84.1`
- local full-history clone: `/Users/ryan/Documents/dev/vscodeprjs/pi-yxdp2`
- local branch: `codex/yxdp2-agent-runtime-v1`
- baseline tag: `yxdp2-base-0.84.1-9d2ec7f`
- Phase 0 fork commit: `a81ff19c53a1e2f566c7a239c37f3dcf6b59336e`
- remote name: `upstream`; push URL is locally disabled
- no GitHub fork, package publication, push, or release is authorized

## Model-policy evidence

The current yxdp2 source still names the permanently forbidden model in a
legacy-route migration allowlist and in rejection fixtures. The runtime
enforcement layers reject it before selection or transport. Phase 0 does not
silently carry that legacy allowlist into the new Agent Runtime: the Node
skeleton has an independent startup gate, the Pi fork removes the direct
provider/endpoint/environment surface, and Python remains governed by
`backend/app/core/forbidden_models.py`. The legacy migration literal is recorded
as existing-source debt and is not a permitted Agent Runtime identity.

## Authorization boundary

Phase 0 only. The two local Phase 0 commits and the package/offline-distribution
decision were subsequently authorized. Phase 0A Harness feasibility work,
product routing, database migrations, external fork creation, push, PR,
publication, release, deploy, legacy deletion, and product switching remain
unauthorized.
