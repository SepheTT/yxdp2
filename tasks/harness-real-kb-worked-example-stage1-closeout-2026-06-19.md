# Harness Real KB Worked Example Stage 1 Closeout

日期: 2026-06-19
分支: `main`
基线: `09b7e563`

## 1. 结论

Stage 1 达成: `search_skill_kb + Evidence Token` 已从 mocked plumbing demo
推进为本地 dev 栈上的真实平台 KB worked example。

本次证明的是机械链路:

```text
bundle import/materialize/publish
  -> runtime_status=ready
  -> synthetic KB ingest/index/searchable
  -> skill_kb_bindings
  -> real tool_runtime_v1 run
  -> search_skill_kb result mints evidence_token_id
  -> result.json token-only evidence
  -> platform finalizer expands source/provenance fields
```

不证明:

- 医学正确性。
- 弱模型可用。
- 真实 PHI / 真实病例上下文接入。
- ECL 可全局退场。

## 2. 环境

- 环境: local dev stack, not production.
- Backend: `127.0.0.1:8000` ready.
- PostgreSQL: `127.0.0.1:5432/pharmacy_review` ready.
- Qdrant: `127.0.0.1:6333` ready.
- `kb-worker`: running.
- `skill-runtime:latest`: present.
- `LLM_MOCK_MODE=false`.
- `TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED=true` enabled locally in `backend/.env`.
- `EVIDENCE_CONVERGENCE_ENABLED=false`.
- Published `tool_runtime_v1 + search_skill_kb` skill inventory before run: `0`.

## 3. Resources

All resources are local dev resources with the marker/user `harness_stage1_demo`.

| Resource | ID / value |
| --- | --- |
| Package | `79f62995-ea98-4956-88ef-82e9cc1f7f46` |
| Skill | `61793fbd-0861-4ac8-874e-011c495d4361` |
| Skill code | `md_general_task_skill_20260619113431_bcac12` |
| Version | `54fd2cdf-e357-4cf8-a8c6-f6db9ad16a46` |
| Runtime status | `ready` |
| Source file | `fd305bd8-2390-46f2-a788-8ac2c743d255` |
| KB doc | `7c43b80a-a4d9-435a-97bb-f732ab93d844` |
| KB binding | `89f20719-5339-4067-8e53-19fc2615e8ce` |
| Run | `09e49dd7-439f-4d16-85fe-3a6b7925c878` |

Resources are intentionally retained in local dev as the worked example record.

## 4. Evidence

### S0/S1/S2

- Existing bundle reused:
  `storage/skill-templates/search-kb-evidence-token-demo-v1/`.
- Bundle was imported/materialized/published through existing services.
- Version fields:
  - `runtime_mode=deep_agent`
  - `execution_protocol=tool_runtime_v1`
  - `runtime_status=ready`
  - `tool_runtime_tools_json.enabled_tools=["search_skill_kb"]`

Two implementation gaps were found and fixed:

1. `materialize_local_skill_package` trusted the compatibility scanner summary
   before the real `skill.pkg.json`, causing a `tool_runtime_tools_requires_tool_runtime_v1`
   failure when the scanner defaulted to `code_block_v1`.
2. The demo `SKILL.md` lacked `execution_profile: general_flexible`, so the
   general demo was incorrectly sent through the medical-strict sandbox-publish
   gate.

### S3

Synthetic KB ingest used one no-PHI text document.

- Initial async status: `queued`.
- Poll sequence reached:
  - `parse_status=success`
  - `index_status=success`
  - `is_searchable=true`
  - `kb_chunks=1`
  - `retrieval_chunks=1`
- Worker elapsed time was about `189.68s`, slightly above the first `180s`
  manual wait. This validates the plan requirement that KB ingest/index is
  asynchronous and must be waited on with a real searchable/search-smoke gate.
- Bound-doc search smoke:
  - `total=1`
  - no error
  - result keys: `content`, `doc_title`, `page_no`, `score`

### S4

Real run:

- `general_runs.status=success`
- warnings: `[]`
- artifact count: `1`
- artifact: `/Users/ryan/.yxdp2/storage/artifacts/09e49dd7-439f-4d16-85fe-3a6b7925c878/result.json`

Trace evidence:

- step 1: `search_skill_kb`
- step 2: `write_file` to `/output/result.json`
- step 3: `evidence_token_contract_finalize`
- Evidence Token summary:
  - `status=passed`
  - `minted_token_count=1`
  - `referenced_token_count=1`
  - `unused_token_count=0`
  - `invalid_reference_count=0`
  - `legacy_reference_count=0`
  - `unknown_token_count=0`
  - `token_source_conflict_count=0`
  - `expanded_evidence_count=1`
  - `evidence_item_count=1`
  - `evidence_array_count=1`
  - `rewritten=true`

Final `result.json` evidence shape included:

- `source_type="platform_kb_token"`
- `quote_text`
- `doc_title`
- `page_no`
- `provenance.channel="tool_runtime_evidence_token"`
- `provenance.evidence_token_id`
- `provenance.tool_name="search_skill_kb"`
- `retrieval_score`

## 5. Docs Updated

Because the real smoke passed, the authoring docs were updated from
`runtime_supported_undemonstrated` / "mocked payload only" to observed local
real-KB smoke with caveats:

- `docs/skill-authoring/CAPABILITIES.md`
- `docs/skill-authoring/SEARCH_KB_EVIDENCE_TOKEN_WALKTHROUGH.md`
- `docs/skill-authoring/README.md`
- `docs/skill-authoring/DATA_SOURCES.md`
- `docs/skill-authoring/ledger.yaml`
- `storage/skill-templates/search-kb-evidence-token-demo-v1/README.md`

The caveat remains: this is a local synthetic real-KB/LLM smoke, not a clinical
correctness or weak-model deployment proof.

## 6. Verification

Focused tests passed (`46 tests OK`):

- `backend.tests.unit.test_skill_authoring_docs`
- `backend.tests.unit.test_local_skill_package_service`
- `backend.tests.unit.test_skill_authoring_validator`
- `backend.tests.unit.test_search_kb_evidence_token_demo_bundle`
- `backend.tests.unit.test_tool_runtime_evidence_tokens`
- `backend.tests.unit.test_tool_runtime_evidence_contract`
- `backend.tests.unit.test_tool_runtime_host_search_kb`

Read-only DB verification confirmed:

- skill row exists with `skill_code=md_general_task_skill_20260619113431_bcac12`.
- version row exists with `runtime_status=ready`, `is_published=1`, and
  `tool_runtime_tools_json.enabled_tools=["search_skill_kb"]`.
- KB doc row exists with `parse_status=success`, `index_status=success`, and
  `is_searchable=true`.
- binding row exists with `enabled=true` and `binding_scope=harness_stage1_demo`.
- run row exists with `status=success`, `execution_protocol=tool_runtime_v1`,
  and `run_purpose=harness_stage1_real_kb_demo`.

## 7. Next Recommendation

Stop Stage 1 here. The next planning decision should use the evidence above:

1. Do not build a lifecycle runner unless this exact smoke must be repeated.
2. The next useful product increment is an authoring/generator prompt that tells
   strong LLMs to start from `search-kb-evidence-token-demo-v1` for platform-KB
   skills, then run a skill-specific smoke.
3. Weak-model execution and real-PHI/case-context remain separate later work.
