# P2 Source QA enhanced fix3 — offline evidence

## Observed problem and projection choice

Q10/Q11 reached `source_qa_input_capacity_exceeded` at the semantic review step. The enhanced adapter serialized complete server-side units into its review input. For Q11, the reported 12-unit raw JSON was 219,247 bytes; the generation projection was 31,688 bytes. These measurements were supplied with the task and were not recomputed from private Q11 data here.

The generation call already uses `model_sources(sources, frozen["version"])` (`backend/app/services/source_qa_service.py:664-670`). That function creates a model view of exact text and stable refs, adds citation numbers, and adds non-citable patient-record table headers (`backend/app/services/source_qa_service.py:393-420`). Its underlying view selects model-facing fields and excludes the raw source identity, spans, search text and evidence text copies (`backend/app/services/document_source_limited_explanation_service.py:172-199`). The mainline reviewer also sends a projected evidence view (`backend/app/services/document_source_limited_explanation_service.py:1178-1185`). Fix3 uses the generation projection so all three model steps see the same source text and citation mapping.

## Change

- `semantic_review` and `semantic_recheck` now project every delivered unit with `model_sources` and add only `candidate_cited` / `read_context` usage (`backend/app/services/patient_record_sourceqa_enhanced.py:164-189`). The evidence hash binds that projected model input.
- Revision uses the same `model_sources` view (`backend/app/services/patient_record_sourceqa_enhanced.py:197-210`).
- Server-side `sources` remain unchanged for `_validated_review`'s workset refs, `parse_answer`, and `name_citation_outcome` (`backend/app/services/patient_record_sourceqa_enhanced.py:190-195,211-214`); the established source revalidation and page-opening data remain server-side.
- Existing synthetic enhanced tests were updated to supply complete units and a frozen version. Their review assertions now inspect the citation number supplied by the shared projection.

## Verification

- New fix3 tests were written before the production edit. Before the fix: 3 tests failed (`tests-before.txt`).
- The new tests assert both review roles preserve citation, document title, page, exact text and non-citable table headers while excluding raw internal fields; they also assert revision uses the generation projection (`backend/tests/unit/test_patient_record_sourceqa_enhanced_fix3.py:33-65,93-117`).
- A 12-unit synthetic workset with 2,048-byte text per unit and large identity/span fields exceeds 96,000 bytes when sent raw and fits when projected (`backend/tests/unit/test_patient_record_sourceqa_enhanced_fix3.py:12-24,68-91`).
- `offline_tests.py` default: 6/6 passed (`offline-tests.txt`). Related Source QA and enhanced tests: 112/112 passed, including the 3 new tests (`related-tests.txt`). `git diff --check` passed.
- All checks were offline. No model call, database connection, service start/stop, `.env` read, gold-set read, commit or branch switch was performed. Q10/Q11 were not replayed.
