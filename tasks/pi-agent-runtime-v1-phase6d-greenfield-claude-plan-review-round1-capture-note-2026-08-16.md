# Phase 6D greenfield Claude plan review — Round 1 capture note

- Reviewer: local Claude Code `claude-opus-5`, xhigh, read-only tools only.
- Session: `4c2f27ed-a199-4125-b938-210020bad400` (`--no-session-persistence`).
- Duration: 836 seconds, 83 turns.
- Verdict: `NOT READY`.
- No file, Git, DB, config, service or runtime mutation was authorized or reported.

The unified exec capture truncated the middle of the 5,867-token JSON result and the
session was intentionally not persisted, so this note does not pretend to be the raw
review. The complete set of named blockers visible in the returned verdict was:

1. P0: synthetic default-agent version metadata fields and their execution semantics
   were not frozen; losing `skill_id/runtime_adapter/execution_protocol/tool policy`
   would silently remove orchestration, rich artifacts and all-readable KB behavior.
2. P0: deleting the hidden Skill bundle materialization also deletes the `/skill`
   read-only asset mount used by `spreadsheet_profile.py`.
3. P0: Phase 6D code closure precedes model selection/qualification/route activation,
   so ordinary Chat is intentionally fail-closed until a later explicit decision; the
   plan did not state that product outcome consistently.
4. P1: contract relocation omitted Node local/container path resolution, Node/Python
   same-version deployment/rollback, offline packaging and fast-deploy change triggers.
5. P1: capacity remained a requirement list rather than an executable isolated
   topology with thresholds; the runner had no `--mode`, and skipped integration
   tests could be mistaken for proof.
6. P1: frontend catalog fallback currently fabricates `runtime_kind=legacy`; the plan
   omitted unavailable/error/read-only UI contracts.
7. P1: deletion was described by category rather than an exact symbol table; for
   example `_freeze_default_agent_target` is still required by Pi.
8. P1: the proposed backend Docker build command did not inspect the built image and
   therefore could not prove contract assets were packaged.
9. P2: rename semantics for `_accept_specialized_user_message`, archived provisioning
   failure fields, dynamic retry context, wheel package-data, stale execution-budget
   audit metadata and repo-wide static scans needed clarification.

The next Claude round must independently closure-review the revised plan. Its complete
result must be captured with a sufficient output budget; this note is evidence of the
Round 1 verdict, not a substitute for that closure result.
