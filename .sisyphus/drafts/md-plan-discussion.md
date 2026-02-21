# Draft: MD Plan Discussion

## Requirements (confirmed)
- Review markdown files in the repository directory.
- Discuss the development plan based on those documents.
- Use Chinese for discussion.
- Perform a detailed, strict evaluation of current program/technical architecture and implemented code.
- Evaluation target is clinical record review accuracy (primary objective).
- User requested conceptual clarification: difference between Method Runtime and Skill logic.

## Technical Decisions
- Scope this initial pass to core planning and architecture markdown files first, then expand if needed.
- Treat `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` as the canonical source when terminology conflicts with older Skill-based docs.
- Keep discussion in planning mode only (no implementation actions).
- Priority direction chosen by user: Phase 1 closed-loop first.
- Shift from planning-only discussion to architecture and code quality assessment mode with strict accuracy-first criteria.

## Research Findings
- `README.md`: Phase 1 bootstrap is already runnable; backend and frontend skeletons exist.
- `00_READ_FIRST_FOR_CODER_CLAUDE.md`: highest priority constraints emphasize Method Distillation + Evidence-constrained Runtime and hard evidence gate.
- `PHASE1_PHASE2_MASTER_PLAN.md`: full project roadmap includes Phase 1 core loop and Phase 2A/2B enhancement strategy.
- `BASELINE.md` + `HANDOFF.md`: reinforce MVP boundaries, status semantics, and "no evidence, no conclusion" governance.
- `LANGGRAPH_NODE_SPEC.md` + `LANGGRAPH_APPENDIX_TYPEDDICT_AND_ROUTER.md`: define runtime node graph, router rules, and state model; includes newer Method nodes in addendum.
- `API_MAPPING_SPEC.md`: endpoint inventory and UI/API contract mapping, including Document-first and Method APIs.
- `UI_PAGE_MAP.md` + `UI_PAGE_FIELDS_SPEC.md`: page IA and field-level contract; includes migration notes from Skill Studio to Method Studio.
- `PROJECT_STRUCTURE_MVP_MIN.md` + `PROJECT_STRUCTURE.md`: recommended implementation structure and minimum viable file topology.
- `LLM_INTEGRATION_SPEC.md`: prompt layering, tool-calling boundaries, and blocked/insufficient_info quality gates.
- `docs/stroke_skill_kb_priority_manifest_2026-02-19.md`: stroke domain already has KB priority baseline (high/medium/low) that can serve as first pilot retrieval weighting input.
- Detected spec drift across docs: review type enum names, run status semantics, and Skill->Method naming are not fully unified yet.
- Code architecture snapshot:
  - Workflow currently implemented as imperative sequence in `backend/app/graph/workflow.py`, not declarative LangGraph router graph from spec.
  - Runtime still `Skill`-centric; no `/methods` API, no `method_version/method_compile_hash/method_source_doc_id` fields in code paths.
  - Evidence gate exists and can block non-`insufficient_info` findings, but source-coverage fallback may downgrade to `to_verify` when KB unavailable.
  - Retrieval has dual path (`legacy_local` vs `pg_qdrant`), with `legacy_local` still allowing local heuristic matching.
  - Rule engine is largely heuristic/keyword-based and not fully guideline-constraint executable logic.
- Test and quality findings:
  - Backend tests are limited (`backend/tests/unit`) and do not provide clinical accuracy benchmark coverage.
  - Executed `python3 -m unittest ...`: 12 tests, 3 failures (including workflow expected success but actual blocked).
  - No frontend automated tests detected.
- Oracle/explore subagent consultation attempts repeatedly timed out or returned no result in this environment; assessment relies on direct code and test evidence from repository.

## Open Questions
- Whether discussion should end with a generated work plan file.
- Whether to prioritize legacy Skill APIs or directly pivot to Method APIs as the primary external contract.
- Which disease/review type should be selected as the first deep pilot (single-condition strategy).
- Test strategy preference (TDD / tests-after / no automated tests) for the upcoming execution plan.
- Whether evaluation should include runtime benchmark expectations (accuracy metrics targets and acceptable latency trade-offs).
- Whether user wants recommendations constrained to Phase 1 patching or allows architecture-level refactor toward full Method Runtime.

## Scope Boundaries
- INCLUDE: repository markdown review, planning discussion, recommendations.
- EXCLUDE: implementation/code changes (planning only).
- INCLUDE: identification of doc conflicts and decision points that affect execution order.
