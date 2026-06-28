# Branch Retirement Audit - 2026-06-29

Baseline checked from `main` at `12411c016025928ed719fab1eb59b8457faea333`.
No branch deletion was performed.

## Decision

Do not bulk-merge the branch backlog. Most branches are old work pointers, not a
linear queue of pending changes. The safe path is:

1. Retire branches already merged into `main`.
2. Retire patch-equivalent branches whose commits are already represented in `main`.
3. Review remaining positive-delta branches one by one.
4. Never delete a branch currently checked out in a worktree without inspecting that worktree first.

## Commands Used

```bash
git status --short --branch
git branch --merged main | wc -l
git branch --no-merged main | wc -l
git branch -r --merged origin/main | wc -l
git branch -r --no-merged origin/main | wc -l
git cherry -v main <local-branch>
git cherry -v origin/main <remote-branch>
git worktree list --porcelain
```

## Counts

| Scope | Merged into main | Not merged into main |
| --- | ---: | ---: |
| local branches | 248 | 66 |
| remote branches | 196 | 25 |

`git cherry` interpretation:

- `plus=0`: patch-equivalent to `main`; branch can usually be retired after ownership/PR check.
- `plus>0`: has patch deltas not present in `main`; review before merge/delete.
- `minus>0`: branch also contains commits whose patch already exists in `main`.

## Remote Branches

### Remote Retirement Candidates: Patch-Equivalent (`plus=0`)

These remote branches are not topologically merged, but `git cherry -v origin/main`
shows no remaining positive patch:

| Branch | Last commit | Note |
| --- | --- | --- |
| `origin/codex/package-path-redaction` | `18a6b633 fix: redact uploaded package bundle path` | Already represented in `main`. |
| `origin/codex/phase1-ux-closeout` | `a99a9f7d feat: close phase 1 ux gate` | Patch-equivalent. |
| `origin/codex/phase4-budget-soft-gate` | `210a2f38 feat: add Phase 4 budget soft gate` | Patch-equivalent. |
| `origin/codex/phase4-closeout-ledger` | `02a33883 chore: mark Phase 4 complete` | Patch-equivalent. |
| `origin/codex/phase7-closeout` | `a11908df chore: close Phase 7 portable package` | Patch-equivalent. |
| `origin/codex/phase7-package-contract` | `bc92ef82 feat: define Phase 7 portable package contract` | Patch-equivalent. |
| `origin/codex/phase7-package-import-materialize` | `1bb6c144 feat: materialize portable method packages` | Patch-equivalent. |
| `origin/codex/phase8-registry-first-planning` | `5068fcb4 chore: plan Phase 8 registry-first expansion` | Patch-equivalent. |
| `origin/codex/phase9-capability-governance` | `4e6a0635 feat: add capability catalog governance surface` | Patch-equivalent. |
| `origin/codex/phase9-release-hardening` | `cf845b4a chore: close Phase 9 registry governance` | Patch-equivalent. |
| `origin/codex/phase9-type-registry-governance` | `8fbd15d6 feat: add type registry governance surface` | Patch-equivalent. |
| `origin/codex/post-roadmap-hardening-backlog` | `536f0d2c chore: plan post-roadmap hardening backlog` | Patch-equivalent. |
| `origin/feat/medical-record-platformization` | `cf3b7660 feat: 病历类 Skill 平台化完整实现` | Patch-equivalent; verify no active PR before deleting. |
| `origin/feat/reasoning-stability-fix` | `645f8ce3 feat: reasoning unit stability` | Patch-equivalent. |
| `origin/feat/reasoning-stability-phase2-3` | `4849ee7c feat: reasoning stability phase 2+3` | Patch-equivalent. |
| `origin/feat/review-detail-findings-fix` | `179858e0 feat: review detail findings fix` | Patch-equivalent. |

Recommended action after PR/owner check:

```bash
git push origin --delete <branch-name-without-origin/>
```

### Remote Branches Semantically Absorbed, Not Patch-Equivalent

| Branch | `git cherry` | Current decision |
| --- | --- | --- |
| `origin/codex/chart-qc-pr4a-iii-graphstate-contract-metadata` | `plus=2 minus=0` | The live bug it covered, Shandong legacy contract inference, was fixed on `main` in `12411c01`. Do not merge blindly; retire after confirming no extra desired test/doc delta remains. |
| `origin/codex/harness-launch-contract-files-v1` | `plus=1 minus=5` | Only remaining positive delta is `CLAUDE.md` working-guidelines docs. If wanted, cherry-pick as a separate docs commit; otherwise retire. |

### Remote Branches Requiring Review (`plus>0`)

These still have positive patches and should not be deleted or merged without a
separate review:

| Branch | `plus/minus` | Last commit |
| --- | ---: | --- |
| `origin/codex/phase4-budget-audit-aggregation` | `2/0` | `51571ed6 test: cover qc run linked LLM budget audit` |
| `origin/codex/phase5-second-publishable-type` | `2/0` | `785b0006 fix: allow followup plan review fallback` |
| `origin/codex/phase7-package-export` | `2/0` | `4c7fd2c fix: use kb document schema fields in portable export` |
| `origin/codex/phase7-package-roundtrip` | `2/0` | `763c1d55 test: add portable package regression coverage` |
| `origin/codex/review-evidence-preview` | `9/0` | `6c400c31 fix: stabilize next dev startup` |
| `origin/codex/v2-pr1-skill-md-loader` | `52/0` | `8c6e0793 fix: log missing artifact templates` |
| `origin/feat/qc-p0a-p0b-coverage` | `39/1` | `b68b552d docs: collect pending QC / chat / storage / skill plans` |

## Local Branches

### Active Worktree Branches: Do Not Delete Yet

These local branches are checked out in worktrees and need direct worktree
inspection before cleanup:

| Branch | Last commit | Worktree |
| --- | --- | --- |
| `codex/chart-qc-0603-llm-first` | `ed897259 fix: harden chart qc 0603 review handling` | `yxdp2-chart-qc-0603-llm-first` |
| `codex/docs-general-skill-platform-roadmap` | `8012cbba docs: add general skill platform roadmap` | `yxdp2-chart-qc-v2-phase-f-final` |
| `codex/ppi-single-duration-coverage` | `083e598c fix: flag ppi duration gaps` | `yxdp2-ppi-duration-coverage` |
| `codex/v2-pr1-skill-md-loader` | `20e65cb6 chore: ignore .worktrees directory` | `yxdp2-v1-dev` |
| `feat/claudedesign` | `182af31b feat(frontend): align ArtifactPanel reload banner` | `yxdp2-claudedesign` |
| `feat/skill-ecl-a5` | `c9960951 docs(a7): freeze scope to Option A` | `.claude/worktrees/skill-ecl-a5` |
| `feat/v1-stable` | `20e65cb6 chore: ignore .worktrees directory` | `yxdp2-v1-dev/.worktrees/v1-stable` |
| `fix/chat-run-liveness` | `a66f2480 fix(chat-liveness): guard pending-cancel clear` | `yxdp2-chat-run-liveness` |

### Local Patch-Equivalent Retirement Candidates (`plus=0`)

These local branches are not topologically merged but have no positive patch
remaining against `main`:

`codex/llm-model-governance-all-phases`, `codex/phase1-ledger-closeout`,
`codex/phase1-medication-analysis-mvp`, `codex/phase1-ux-closeout`,
`codex/phase4-budget-soft-gate`, `codex/phase4-closeout-ledger`,
`codex/phase5-closeout-ledger`, `codex/phase6-closeout`,
`codex/phase6-hybrid-gate-groundwork`, `codex/phase7-closeout`,
`codex/phase7-package-contract`, `codex/phase7-package-import-materialize`,
`codex/phase8-closeout`, `codex/phase8-registry-first-planning`,
`codex/phase8-stroke-golden-regression`, `codex/phase9-capability-governance`,
`codex/phase9-planning`, `codex/phase9-type-registry-governance`,
`feat/reasoning-stability-fix`, `feat/reasoning-stability-phase2-3`,
`feat/review-detail-findings-fix`, `pr-196-head`, `pr-197-head`,
`pr-198-review`, `pr-199-review`, `pr-201`, `pr-201-r2`, `pr-207`.

Recommended local cleanup after confirming no worktree owns them:

```bash
git branch -d <branch>
```

### Local Branches Semantically Absorbed

| Branch | Current decision |
| --- | --- |
| `codex/ppi-single-duration-coverage` | Its PPI duration bug is fixed on `main` in `12411c01`; worktree still exists, so inspect/remove worktree first. |
| `codex/chart-qc-pr4a-iii-graphstate-contract-metadata` | Shandong legacy contract bug is fixed on `main` in `12411c01`; do not merge blindly. |
| `feat/skill-ecl-a5` | ECL docstring piece was absorbed in `12411c01`; remaining A7 docs are a product/planning decision. |

### Local Branches Requiring Review

Examples with substantial remaining positive deltas:

- `codex/v1-pr1-schema` through `codex/v1-pr6-cleanup`
- `codex/v2-pr1-skill-md-loader` / `feat/v1-stable`
- `feat/qc-p0a-p0b-coverage`
- `feat/qc-result-quality-p0-validator`
- `fix/chat-run-liveness`
- `feat/claudedesign`
- `codex/p0a-p0b-split-backup`
- `codex/skill-platform-entry-resource-readiness-v1`

These should become separate review tasks if still relevant.

## Storage Skill Template Finding

`storage/skill-templates/authoring-trial-drug-label-kb-qa-v1/` was untracked,
small (`20K`), and contains:

- `README.md`
- `SKILL.md`
- `skill.pkg.json`
- `references/output_contract.md`
- `tests/fixtures/token_only_result.json`

It is a no-PHI, no-SQLite authoring-trial template for drug label / guideline KB
Q&A using `search_skill_kb` and Evidence Tokens. It is modeled on the tracked
`search-kb-evidence-token-demo-v1` path. It should not be deleted as cache.

Decision made in this cleanup pass:

- Promote it to a tracked template.
- Add tests proving the manifest declares `search_skill_kb`, the launch contract
  is valid, the prompt/contract require token-only evidence, the fixture rewrites
  through the Evidence Token finalizer, and the authoring validator accepts it.

## Next Safe Actions

1. Commit the promoted template and this audit document.
2. In a separate cleanup pass, delete local patch-equivalent branches not owned by worktrees.
3. In a separate cleanup pass, delete remote patch-equivalent branches after PR/owner check.
4. For `plus>0` branches, open dedicated reviews rather than merging en masse.
