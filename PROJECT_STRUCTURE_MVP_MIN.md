# Pharmacy Review MVP 精简目录结构（首版可直接开工）

更新时间：2026-02-19
说明：该版本仅保留 Phase 1 首批必需目录，适合先快速落地。

```txt
pharmacy-review-mvp/
├─ README.md
├─ .env.example
├─ docker-compose.yml
├─ docs/
│  ├─ BASELINE.md
│  ├─ PHASE1_PHASE2_MASTER_PLAN.md
│  ├─ API_MAPPING_SPEC.md
│  ├─ LANGGRAPH_NODE_SPEC.md
│  └─ DB_DDL_DRAFT.sql
│
├─ backend/
│  ├─ pyproject.toml
│  ├─ alembic.ini
│  ├─ alembic/
│  │  └─ versions/
│  └─ app/
│     ├─ main.py
│     ├─ core/
│     │  └─ config.py
│     ├─ api/v1/
│     │  ├─ files.py
│     │  ├─ reviews.py
│     │  ├─ skills.py
│     │  ├─ kb.py
│     │  ├─ sandbox.py
│     │  └─ audits.py
│     ├─ models/
│     ├─ schemas/
│     ├─ repositories/
│     ├─ services/
│     ├─ parsing/
│     │  ├─ docling_parser.py
│     │  ├─ paddle_ocr.py
│     │  ├─ ocrmypdf_runner.py
│     │  └─ chunker.py
│     ├─ retrieval/
│     │  ├─ bm25_pg.py
│     │  ├─ vector_qdrant.py
│     │  └─ hybrid_search.py
│     ├─ skills_runtime/
│     │  ├─ compiler.py
│     │  ├─ validator.py
│     │  └─ rule_engine.py
│     ├─ graph/
│     │  ├─ state.py
│     │  ├─ routers.py
│     │  ├─ nodes/
│     │  │  ├─ ingest_case.py
│     │  │  ├─ parse_pdf.py
│     │  │  ├─ chunk_and_index.py
│     │  │  ├─ extract_patient_facts.py
│     │  │  ├─ load_skill_version.py
│     │  │  ├─ run_rule_engine.py
│     │  │  ├─ retrieve_evidence.py
│     │  │  ├─ bind_evidence.py
│     │  │  ├─ generate_report.py
│     │  │  ├─ audit_persist.py
│     │  │  └─ finalize_run.py
│     │  └─ workflow.py
│     └─ tools/
│        ├─ search_chunks.py
│        ├─ get_chunk.py
│        ├─ validate_skill_dsl.py
│        ├─ run_rule.py
│        ├─ bind_evidence.py
│        └─ write_audit.py
│
├─ frontend/
│  ├─ package.json
│  └─ src/app/
│     ├─ (reviewer)/
│     │  ├─ reviews/new/page.tsx
│     │  ├─ reviews/page.tsx
│     │  └─ reviews/[runId]/page.tsx
│     └─ (admin)/
│        ├─ skills/page.tsx
│        ├─ skills/[skillId]/edit/page.tsx
│        ├─ kb/page.tsx
│        ├─ sandbox/page.tsx
│        └─ releases/page.tsx
│
├─ infra/
│  ├─ postgres/
│  └─ qdrant/
│
└─ storage/
   ├─ uploads/
   ├─ parsed/
   └─ reports/
```

## 首版最小可运行目标
- 用户端：上传病历 -> 发起点评 -> 查看详情
- 管理端：Skill 编辑 -> 绑定知识库 -> 沙箱试跑 -> 发布
- 后端：LangGraph 主流程 + 审计落库 + 证据锚点绑定
