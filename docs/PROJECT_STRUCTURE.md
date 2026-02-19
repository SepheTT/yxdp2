# Pharmacy Review MVP 项目目录结构（Markdown 版）

更新时间：2026-02-19

```txt
pharmacy-review-mvp/
├─ README.md
├─ docker-compose.yml
├─ .env.example
├─ docs/
│  ├─ BASELINE.md
│  ├─ PHASE1_PHASE2_MASTER_PLAN.md
│  ├─ UI_ROLES_AND_PORTALS.md
│  ├─ UI_PAGE_MAP.md
│  ├─ UI_PAGE_FIELDS_SPEC.md
│  ├─ API_MAPPING_SPEC.md
│  ├─ LANGGRAPH_NODE_SPEC.md
│  └─ LANGGRAPH_APPENDIX_TYPEDDICT_AND_ROUTER.md
│
├─ backend/
│  ├─ pyproject.toml
│  ├─ alembic.ini
│  ├─ alembic/
│  │  └─ versions/
│  ├─ app/
│  │  ├─ main.py
│  │  ├─ core/
│  │  │  ├─ config.py
│  │  │  ├─ logging.py
│  │  │  └─ security.py
│  │  ├─ api/
│  │  │  ├─ deps.py
│  │  │  └─ v1/
│  │  │     ├─ reviews.py
│  │  │     ├─ skills.py
│  │  │     ├─ kb.py
│  │  │     ├─ sandbox.py
│  │  │     ├─ audits.py
│  │  │     └─ files.py
│  │  ├─ models/                 # SQLAlchemy models
│  │  ├─ schemas/                # Pydantic schemas
│  │  ├─ repositories/           # DB access
│  │  ├─ services/
│  │  │  ├─ review_service.py
│  │  │  ├─ skill_service.py
│  │  │  ├─ kb_service.py
│  │  │  ├─ audit_service.py
│  │  │  └─ report_service.py
│  │  ├─ llm/
│  │  │  ├─ client.py
│  │  │  ├─ prompts/
│  │  │  └─ structured_output.py
│  │  ├─ retrieval/
│  │  │  ├─ bm25_pg.py
│  │  │  ├─ vector_qdrant.py
│  │  │  ├─ reranker.py
│  │  │  └─ hybrid_search.py
│  │  ├─ parsing/
│  │  │  ├─ docling_parser.py
│  │  │  ├─ paddle_ocr.py
│  │  │  ├─ ocrmypdf_runner.py
│  │  │  └─ chunker.py
│  │  ├─ skills_runtime/
│  │  │  ├─ dsl_models.py
│  │  │  ├─ compiler.py
│  │  │  ├─ validator.py
│  │  │  └─ rule_engine.py
│  │  ├─ graph/
│  │  │  ├─ state.py
│  │  │  ├─ routers.py
│  │  │  ├─ nodes/
│  │  │  │  ├─ ingest_case.py
│  │  │  │  ├─ parse_pdf.py
│  │  │  │  ├─ chunk_and_index.py
│  │  │  │  ├─ extract_patient_facts.py
│  │  │  │  ├─ load_skill_version.py
│  │  │  │  ├─ run_rule_engine.py
│  │  │  │  ├─ retrieve_evidence.py
│  │  │  │  ├─ bind_evidence.py
│  │  │  │  ├─ generate_report.py
│  │  │  │  ├─ audit_persist.py
│  │  │  │  └─ finalize_run.py
│  │  │  └─ workflow.py
│  │  ├─ tools/
│  │  │  ├─ search_chunks.py
│  │  │  ├─ get_chunk.py
│  │  │  ├─ validate_skill_dsl.py
│  │  │  ├─ run_rule.py
│  │  │  ├─ bind_evidence.py
│  │  │  └─ write_audit.py
│  │  └─ utils/
│  │     ├─ hashing.py
│  │     ├─ time.py
│  │     └─ file_store.py
│  ├─ tests/
│  │  ├─ unit/
│  │  ├─ integration/
│  │  └─ e2e/
│  └─ scripts/
│     ├─ init_db.sh
│     ├─ reindex_kb.py
│     └─ seed_demo_data.py
│
├─ frontend/
│  ├─ package.json
│  ├─ next.config.js
│  ├─ src/
│  │  ├─ app/
│  │  │  ├─ (reviewer)/
│  │  │  │  ├─ dashboard/page.tsx
│  │  │  │  ├─ reviews/new/page.tsx
│  │  │  │  ├─ reviews/page.tsx
│  │  │  │  ├─ reviews/[runId]/page.tsx
│  │  │  │  └─ reports/page.tsx
│  │  │  └─ (admin)/
│  │  │     ├─ dashboard/page.tsx
│  │  │     ├─ skills/page.tsx
│  │  │     ├─ skills/[skillId]/edit/page.tsx
│  │  │     ├─ kb/page.tsx
│  │  │     ├─ sandbox/page.tsx
│  │  │     ├─ releases/page.tsx
│  │  │     ├─ audits/page.tsx
│  │  │     └─ settings/page.tsx
│  │  ├─ components/
│  │  ├─ lib/
│  │  │  ├─ api-client.ts
│  │  │  └─ types.ts
│  │  └─ styles/
│  └─ public/
│
├─ infra/
│  ├─ nginx/
│  ├─ postgres/
│  ├─ qdrant/
│  └─ monitoring/
│
├─ storage/                      # 本地开发用（可挂载）
│  ├─ uploads/
│  ├─ parsed/
│  ├─ reports/
│  └─ traces/
│
└─ scripts/
   ├─ dev_up.sh
   ├─ dev_down.sh
   └─ lint_test.sh
```
