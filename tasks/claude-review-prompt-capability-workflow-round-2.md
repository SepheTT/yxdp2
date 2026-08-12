# Closure-only review: capability/Workflow implementation round 2

You are the sole Claude reviewer for the second round. Work strictly read-only in:

`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-capability-workflow`

Compare the current unstaged implementation to base commit:

`0caf08c4149b989ea19b0c7c2173760db37a75aa`

Do not edit files, the database, processes, Git index, branch, plan, or acceptance artifacts. Do not accept any assertion in `tasks/*acceptance*`, `design-qa.md`, the first review report, or this prompt as proof. Re-read the current production code, callers, state consumers and tests and run only read-only checks/tests you consider necessary.

## Closure scope

Re-check the first-round findings only, plus regressions directly caused by their fixes:

1. **P1-1 version selection** — verify a historical version demoted by a later publish is no longer offered as a draft/editor target, while a genuine version created after the current publish is; verify published execution still resolves the published version.
2. **P2-1 local Workflow V2 detection** — verify a local package with `workflow/definition.json` and no explicit `pack_format` is semantically detected/materialized as Workflow V2, consistently with the remote path.
3. **P2-2 admin GitHub import compatibility** — verify the new pure remote fetch boundary does not impose personal-import file-count/format semantics on the established admin import/refresh path and does not weaken the personal SSRF/size/security boundary.
4. **P2-3 progress grouping** — verify workflow step/iteration groups are stable and opaque, the business log consumes them to merge started/finished noise, and no node ID/payload/path/command leaks into ordinary progress.
5. **P2-4 regression coverage** — verify new execution DOM/timeline tests are wired into a repository-native npm script and the capability-center E2E specification retains proportionate compatibility, entitlement, technical-access, flag-fallback, keyboard, member import/run and viewport journeys.
6. **P2-5 dead branch** — verify the duplicate unreachable Workbench render was removed. The earlier plan sentence about showing the input form beside a completed result was superseded by the user's later approved visual target: completed Workflow runs intentionally show a dedicated result workspace; “再次运行” returns to input. Do not reopen that product decision.

Also verify the small directly related follow-up: persisted run detail now carries `ability_kind`, so a Workflow remains labelled as Workflow when reopened from run history; case/Skill detail must not regress.

## Evidence discipline

- Findings must be actionable defects in this closure scope and include severity, `file:line`, trigger, causal chain, user/security impact, smallest fix and missing verification.
- Separate static inference, unit tests, database checks and browser evidence.
- The full backend suite has known baseline failures. If you run it, compare branch and base before attributing a regression; do not treat baseline failures as branch findings.
- The new `/skill-studio/import` page is intentionally unstaged. If the route ledger needs tracked-route semantics, use a temporary Git index; do not modify the real index.
- Do not expand the architecture or recommend optional hardening as a blocking finding.

If no actionable P0/P1/P2 remains, explicitly say so. End with exactly one verdict on the final line:

`APPROVE`

or

`CHANGES REQUIRED`
