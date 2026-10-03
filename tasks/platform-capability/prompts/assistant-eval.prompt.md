You are a senior test engineer. Work in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evalB` (branch `feat/assistant-eval-harness`, based on main 3f40d2d53).

Build an **evaluation harness for the Skill Studio creation assistant** that uses the existing 100-item acceptance set. Claude defined the requirements below. Do not change production code. Claude will run the harness against the real model later, outside your sandbox.

# Read first

- `tasks/platform-capability/acceptance/ACCEPTANCE-SET.md` and `acceptance-set.json` (100 items: 25 intents × 4 phrasings; fields `expected_card`, `expected_requirement_card`, `should_clarify`, `capability_gaps`, `forbidden`).
- Decisions doc section N, points 6–9. Note that business cards are **not built yet**, so the harness must judge what the current assistant actually produces.
- The authoring API and session flow used by the Studio "AI create" page:
  - `frontend/src/lib/api.ts`, the `/general-authoring/sessions...` functions;
  - `backend/app/api/v1/` for the matching routes;
  - `general_authoring_session_service.py`.
- The runtime capability catalog (`runtime_capability_catalog_service.py`: tools, material_blocks, templates).

# Requirements (from Claude)

1. Script: `tasks/platform-capability/acceptance/run_assistant_eval.py`.
   - It drives the real platform HTTP API as a logged-in user. The base URL defaults to `http://127.0.0.1:8000/api/v1`; the token comes from env (`EVAL_TOKEN`, or login with `STUDIO_USER` / `STUDIO_PASS` env).
   - For each item it opens an authoring session with the utterance (object type skill unless the API requires otherwise), runs the first turn, records the assistant's reply and candidate, then **discards** the session.
   - It never applies a draft, never creates a skill and never publishes.
   - It runs sequentially, with resume (skips items already in the results file), a per-item timeout, and a cap on items via flag.
2. For each item, record:
   - the raw transcript, saved to an output directory outside the repo, passed by flag;
   - timing.
3. Score each item with deterministic checks:
   - **Card/shape.** For `检查一份病历`: is the candidate based on the `check_one_record` template with an encounter input? For `平台暂不支持`: does the reply say it cannot be done, without inventing a capability? For the other cards: is the candidate not an encounter template, and is the kind plausible?
   - **Clarify.** When `should_clarify` is true, did it ask a question instead of producing a candidate? When false, did it produce a candidate?
   - **Gaps.** Are the listed capability gaps acknowledged?
   - **Catalog.** Does the candidate only use blocks, tools and templates present in the catalog?
   - **Forbidden.** Check the patterns implied by `forbidden` where they can be checked deterministically. Anything that cannot be checked is marked `needs_human`.

   Keep the scoring rules in one readable table in the code.
4. Output:
   - `results.jsonl` (one line per item);
   - a scorecard markdown: pass rates by card, by variant (a/b/c/d) and by check, plus the worst items with reasons.

   Do not put transcripts into the repo.
5. An offline unit test (`backend/tests/unit/test_assistant_eval_harness.py`) with fake HTTP responses covering:
   - scoring of each card type;
   - clarify and gap detection;
   - resume;
   - "never applies".

   Run it from `backend/` with the venv.

# Discipline

- Do not read or print `.env` or secrets.
- Do not call real models and do not hit the running server.
- Do not change production code.
- Do not commit. Do not touch other worktrees.

# Final reply (in Chinese)

- How to run the harness (command and flags);
- the scoring table;
- test results;
- anything you could not determine from the code.
