# Runtime Execution Budget Baseline

- schema: `execution_budget_baseline_v1`
- generated_at: `2026-07-10T07:40:12.856150+00:00`
- writes_db: `false`
- total_runs: `771`
- status_counts: `{"cancelled": 22, "failed": 89, "success": 660}`
- max_steps_failures: `26`
- max_steps_failures_30d: `5`
- tool_runtime_samples: `613`
- tool_runtime_success_samples: `512`
- exact_shadow_samples: `4`
- exact_success_shadow_samples: `3`
- calibration_ready: `false`

## Published Policy Distribution

| runtime_mode | protocol | policy | max_steps | count |
|---|---|---|---:|---:|
| deep_agent | code_block_v1 | null |  | 2 |
| deep_agent | code_block_v1 | present | 300 | 6 |
| deep_agent | tool_runtime_v1 | present | 300 | 50 |
| deep_agent | tool_runtime_v1 | present | 80 | 1 |
| default | code_block_v1 | present | 300 | 1 |

## Usage Distributions

Distributions below use successful runs only. Historical rows are best-effort reconstructions; only exact successful shadow samples are suitable for C1 calibration.

| metric | count | min | p50 | p75 | p90 | p95 | p99 | max |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| frame_total_tool_calls | 512 | 0 | 3 | 10 | 30 | 44 | 70 | 105 |
| work_tool_calls | 512 | 0 | 2 | 9 | 30 | 44 | 70 | 105 |
| task_ops | 512 | 0 | 0 | 0 | 0 | 2 | 7 | 11 |
| discovery_ops | 512 | 0 | 0 | 0 | 0 | 0 | 1 | 8 |
| child_skill_calls | 512 | 0 | 0 | 0 | 0 | 0 | 1 | 2 |
| runtime_internal_ops_observed | 512 | 0 | 0 | 0 | 1 | 2 | 2 | 5 |
| unknown_trace_steps | 512 | 0 | 0 | 0 | 0 | 0 | 1 | 3 |
| llm_rounds | 3 | 2 | 3 | 5 | 5 | 5 | 5 | 5 |

## Max-Steps Failures By Skill

Limits: `[{"max_steps": "12", "count": 3}, {"max_steps": "20", "count": 15}, {"max_steps": "24", "count": 4}, {"max_steps": "30", "count": 1}, {"max_steps": "50", "count": 1}, {"max_steps": "80", "count": 2}]`

| skill | count |
|---|---:|
| pptx-generator2 | 8 |
| 病历质控new | 6 |
| Default Agent Chat | 4 |
| frontend-slides | 2 |
| minimax-xlsx | 1 |
| architecture-diagram | 1 |
| fireworks-tech-graph | 1 |
| magazine-web-ppt | 1 |
| pdf-convert-to-word | 1 |
| Search KB Evidence Token Demo | 1 |

## Source Classification

Counts: `{"external_import": 12, "platform_default_agent": 1, "repo_managed_seed": 1, "unknown_intent": 31, "user_owned": 15}`

| version | skill | runtime | protocol | max_steps | source_class | confidence | reason |
|---|---|---|---|---:|---|---|---|
| 562c24bf-e777-46ae-b0f2-acbf749e7e9e | 医保申诉 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 39e86b9d-574b-4bb7-8110-13dd16632e2f | 数管通知 | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| b5e79929-ee61-4cf4-bbad-9ce00687be8f | 数管通知 | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| 8154eeef-c1fe-45c6-a3a1-4deee4aa1aa5 | 病历质控审核 | default | code_block_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 16b7e2b3-ea5d-4307-835d-5fe1541785ce | 病历质控0405 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| dd27302a-1d21-48cc-a46e-985d772e6c6e | academic-slides | deep_agent | code_block_v1 | 300 | external_import | high | origin listing or external-import source marker |
| c46cd539-0fdb-426f-a16b-0eb19a23510b | architecture-diagram | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| platform-default-agent-chat-v1 | Default Agent Chat | deep_agent | tool_runtime_v1 | 300 | platform_default_agent | high | fixed default-agent skill/version/runtime-adapter ids |
| 206ac457-d9f4-46a1-8f8d-d1d584584777 | fireworks-tech-graph | deep_agent | tool_runtime_v1 | 300 | external_import | high | origin listing or external-import source marker |
| e71dd400-5e8b-465e-89ba-f483335c28a7 | frontend-slides | deep_agent | code_block_v1 | 300 | external_import | high | origin listing or external-import source marker |
| 27e7d119-b963-4e3c-a385-3264fa8ee817 | html-ppt | deep_agent | tool_runtime_v1 | 300 | external_import | high | origin listing or external-import source marker |
| 5593ab0d-7ad1-4a7d-8390-6d3484954d9e | magazine-web-ppt | deep_agent | tool_runtime_v1 | 300 | external_import | high | origin listing or external-import source marker |
| 6387e29a-32ec-4134-b0be-beca93232996 | Medication Table File Check Spike | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| bfb287fd-c5b4-46b6-b995-500299fde9bf | minimax-docx | deep_agent | tool_runtime_v1 | 300 | external_import | high | origin listing or external-import source marker |
| 67afb453-97c6-49c5-8e4e-483e2acaa4d6 | minimax-pdf | deep_agent | code_block_v1 | 300 | external_import | high | origin listing or external-import source marker |
| 8228fc97-3cbb-4fec-89da-46d84fdd3fae | minimax-xlsx | deep_agent | tool_runtime_v1 | 300 | external_import | high | origin listing or external-import source marker |
| df6a35e1-d9ec-4675-a73e-6829e2219023 | 病历质控new | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| 2b8dcdab-fb50-4cac-8818-5549ab89c31a | paper-planning | deep_agent | code_block_v1 | 300 | external_import | high | origin listing or external-import source marker |
| cea4497f-00d0-4ff1-a2ae-6662679a76e8 | pdf-convert-to-word | deep_agent | tool_runtime_v1 | 300 | external_import | high | origin listing or external-import source marker |
| 07755e8d-8646-4aea-ae7c-acd12c587829 | PPI Prescription Table Review | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| 246e243b-0307-47e4-9f61-c56672679f49 | PPI Prescription Table Review | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| 55fe87d6-5831-4ebb-9432-27ed554d3efa | PPI Prescription Table Review | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 69ede61d-c415-4afe-9ef9-b9f89b93a10c | PPI Prescription Table Review | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 99d5f1c0-e1c1-4b5f-98ec-d93f961a282b | PPI Prescription Table Review | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| 9b207529-2caa-4099-907d-8fe20b00a955 | PPI Prescription Table Review | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| d9d362bd-72be-45f7-88e8-057bb704c958 | PPI Prescription Table Review | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| f1fd19b3-7cc1-4fb9-baf4-2a384194b4c1 | PPI-Single Agentic点评 | deep_agent | tool_runtime_v1 | 80 | repo_managed_seed | high | repo/platform seed marker |
| 61656c33-1d0e-4e8b-a130-4d5e7b485e67 | PPI-Single Agentic点评V2 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 57f66adf-92bf-4cb1-9268-c4e2260d0b76 | pptx-generator2 | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| 6f90020a-68a1-48cc-8f86-a8a00d56aa3d | pptx-generator2 | deep_agent | code_block_v1 | 300 | external_import | high | origin listing or external-import source marker |
| e4050e0a-4a1b-4bb4-aeb8-cfef7f0fe29d | pptx-test | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| 54fd2cdf-e357-4cf8-a8c6-f6db9ad16a46 | Search KB Evidence Token Demo | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| 008e6b3a-7636-4b03-9708-02fe8f38c8b7 | t-76a49663 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 0b4d4610-3341-45f1-8822-83bcf5b1ff9c | t-ecl-210ff567 | deep_agent | code_block_v1 |  | user_owned | high | non-system owner and no managed/import marker |
| ff76e17f-98c3-4355-b4d0-75ad5f21a4b9 | t-ecl-a975bf74 | deep_agent | code_block_v1 |  | user_owned | high | non-system owner and no managed/import marker |
| 3152f92d-ae4f-407a-b087-37a984079920 | t-ppi-v2-03c7a7bb | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 8d434023-2bea-4b3a-aaed-1d2ebfaf8a7e | t-ppi-v2-07c36045 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 4efa2cda-503f-42f2-b8b1-7d029c11b222 | t-ppi-v2-0fb21f4c | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 941ebf9e-fd27-4727-b95d-f3201f4082c4 | t-ppi-v2-35e4fc8a | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| ab3787b2-e669-4f03-9a6e-db3867d5248f | t-ppi-v2-43df428b | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 997502b3-53b6-4250-baab-8f97d0530b5a | t-ppi-v2-4919778f | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| db0ee2a1-370e-4e79-92e5-5f5f865f060f | t-ppi-v2-492b2024 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 42003b76-d398-4cfb-bbaf-f721049c5ef9 | t-ppi-v2-4e3d0ffe | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 5e6bf956-04f9-42ff-8dd9-a0c996936d1f | t-ppi-v2-5ef5f433 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 55f3e63e-e47b-4283-9307-2336904c83bb | t-ppi-v2-7177385f | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| afb71e02-a302-4de9-aca5-872ece2d3445 | t-ppi-v2-a1bc7d50 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 48ed3a41-bcd7-434f-ae28-b2b24dbbd3c1 | t-ppi-v2-a91fc264 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| b303a6e1-e70b-4c0f-b3fd-eb8002fa04a0 | t-ppi-v2-b0b73807 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 1ebdc925-04ed-4898-83d3-7ae3099b374d | t-ppi-v2-b2bb75ab | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| ff45dcf7-b8c0-4e86-82ef-7662efbdd09b | t-ppi-v2-be51f891 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 0a2749fe-f650-488b-835c-bbe993b4aacd | t-ppi-v2-bf8d38a6 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 7bd7f8c4-8413-464d-a4c9-a36cdf5b130a | t-ppi-v2-c7aed808 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 157cb26a-c35e-4305-af55-24a5fea80ac4 | t-ppi-v2-cb5b3727 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 7ba83bc1-ea28-4d2b-bc9a-f00410d66fa4 | t-ppi-v2-e67c8b47 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| efbfbd85-0761-4fac-b2d6-b0bf8a9ee013 | t-ppi-v2-e72969a4 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| d69afb29-b234-4ffd-bcd5-971b6ea01d36 | t-ppi-v2-f5b28662 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| 56efbed7-fd64-420f-a410-63a91b706158 | t-ppi-v2-faf454d6 | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |
| cae06e75-0b1c-4e7f-8c07-4d7bcdead0e6 | 领域调研助手（Task Tools 试点） | deep_agent | tool_runtime_v1 | 300 | user_owned | high | non-system owner and no managed/import marker |
| 781c6c73-d77e-4830-9297-c770e6fdce7a | translate-polisher | deep_agent | code_block_v1 | 300 | external_import | high | origin listing or external-import source marker |
| local-web-search-smoke-skill-v1 | Web Search Smoke Researcher | deep_agent | tool_runtime_v1 | 300 | unknown_intent | low | insufficient or conflicting source markers |

## Source Field Density

| field | present | total | density |
|---|---:|---:|---:|
| source_ref | 24 | 60 | 40.0% |
| source_type | 2 | 60 | 3.3% |
| authoring_source | 60 | 60 | 100.0% |
| package_id | 14 | 60 | 23.3% |
| origin_listing_id | 12 | 60 | 20.0% |
| runtime_adapter | 32 | 60 | 53.3% |
| owner_user_id | 60 | 60 | 100.0% |

## Managed Bootstrap Write Paths

| symbol | selector | write semantics | policy semantics | migration rule |
|---|---|---|---|---|
| default_agent_chat_service.ensure_default_agent_chat_skill | fixed DEFAULT_AGENT_SKILL_ID + DEFAULT_AGENT_VERSION_ID | INSERT ON CONFLICT(skill_version_id) DO UPDATE | agent_policy_json overwritten from DEFAULT_AGENT_POLICY on every ensure | change bootstrap source before or with DB migration |
| bootstrap._ensure_ppi_single_agentic_skill | skill_code + release_note=ppi_single_agentic_seed | existing skill_version_id updated in place | agent_policy_json overwritten from repo skill.pkg.json on every seed | change repo manifest/bootstrap before or with DB migration |
| bootstrap._ensure_platform_demo_skill | skill_code + release_note=platform_demo | existing package-backed version fields updated in place | does not currently write agent_policy_json | do not infer budget ownership from package identity alone |
| bootstrap._ensure_sample_skill | skill_code + release_note=seed | existing seed version updated and republished in place | does not currently write agent_policy_json | classify as managed only with seed selector evidence, not owner alone |

## Usage By Shadow Family

| family | successful | exact shadow | work p50 | work p95 | work max | task p95 | llm p95 |
|---|---:|---:|---:|---:|---:|---:|---:|
| default_agent | 220 | 1 | 1 | 7 | 14 | 3 | 5 |
| ordinary_tool_runtime | 101 | 2 | 2 | 15 | 31 | 0 | 3 |
| artifact_heavy | 57 | 0 | 8 | 39 | 91 | 0 |  |
| clinical_contract | 134 | 0 | 13 | 67 | 105 | 0 |  |

## Code Execution Distribution

- successful_runs: `{"count": 31, "max": 21, "min": 0, "p50": 1, "p75": 3, "p90": 5, "p95": 19, "p99": 21}`
- all_statuses: `{"count": 31, "max": 21, "min": 0, "p50": 1, "p75": 3, "p90": 5, "p95": 19, "p99": 21}`

## C1 Gate

- ready: `false`
- reason: `missing_required_shadow_workloads`
- family_counts: `{"artifact_heavy": 0, "clinical_contract": 0, "default_agent": 1, "ordinary_tool_runtime": 2}`
- family_work_sample_counts: `{"artifact_heavy": 0, "clinical_contract": 0, "default_agent": 0, "ordinary_tool_runtime": 1}`
- family_work_call_counts: `{"artifact_heavy": 0, "clinical_contract": 0, "default_agent": 0, "ordinary_tool_runtime": 1}`
- minimum_work_samples: `{"artifact_heavy": 1, "clinical_contract": 1, "default_agent": 0, "ordinary_tool_runtime": 1}`
- missing_families: `["artifact_heavy", "clinical_contract"]`
- Default Agent needs an exact successful sample. Ordinary, artifact-heavy, and clinical-contract families each need an exact successful sample with at least one real WORK call.
- C1 must not freeze profile values until exact runtime shadow workloads exist across the approved skill families.
