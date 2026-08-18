# Phase 6D Plan Review — Claude Round 2

**Reviewer:** Claude Opus, local CLI, read-only closure review
**Result:** `VERDICT: NOT READY`
**Key result:** All 16 mandatory Round 1 closure items were judged `CLOSED`; one new packaging P1 remained.

## 1. Verdict

**VERDICT: NOT READY**

## 2. Round 1 closure

Claude marked all of the following closed with plan/source evidence:

1. hospital-env/direct-env canonical config owners;
2. exact selector/allowlist guard and runtime outcomes;
3. process-specific metrics ownership and endpoint auth;
4. selector shell test deliverable;
5. isolated and production-compose capacity vectors;
6. shared `max_jobs=4` starvation necessity/threshold;
7. stop Node → recreate backend → recreate Node order;
8. secret-safe atomic write/checkpoint;
9. effective in-container compare-and-set;
10. bounded 24-hour sampler owner/storage/miss rule;
11. failed initial Pi provision metric/ceiling/user behavior;
12. NULL/chat/scheduled-notify/pinned/document/unknown legacy universe;
13. parent + child + in-process legacy drain;
14. loop-deletion rollback and document branch-order invariant;
15. measurable capacity/global thresholds and commands;
16. staged authorization boundary.

## 3. New P1

The plan declared these mandatory production host tools:

- `scripts/apply_default_agent_runtime_selection.sh`
- `scripts/pi_agent_runtime_soak_monitor.py`

but did not require them in the release/hospital delivery whitelists. `scripts/build.sh` silently skips files not named in its whitelist. The apply tool is the first rollback action, so absence on the hospital host would make the runbook non-executable during an incident.

Required correction: name both tools in `scripts/build.sh`, `scripts/validate_offline_delivery_dir.sh`, and `scripts/prepare_hospital_offline_delivery.sh`, and require a packaging test that fails when either is missing.

## 4. P2 follow-ups

1. Mark the selector-case JSON as a new file.
2. Freeze `FEATURE_DEFAULT_AGENT_CHAT=false` outcome; it is not a rollback lever.
3. Put validation-machine selector activation before production-compose capacity.
4. Spell out pinned/document/notify exact predicates.
5. State that mirroring bounded Node gauges into internal unauthenticated backend metrics is an accepted exposure widening.
6. State how production-compose mode obtains 10,000 durable events.

## 5. Authorization

No code/config/DB/model/deploy/activation/commit/release action was authorized.

**VERDICT: NOT READY**
