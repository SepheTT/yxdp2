# Runtime Execution Budget D1 Evidence

- schema: `execution_budget_d1_evidence_v1`
- generated_at: `2026-07-10T17:43:48.203784+00:00`
- writes_db: `false`
- status: `ready_for_manual_review`
- d1_complete: `true`
- proceed_to_d2: `false`
- profile_values_frozen: `false`
- proceed_to_a1b: `false`

## Sampling Result

- planned top-level target: `16`
- accepted top-level samples: `18` (target met: `true`)
- all top-level attempts retained: `21`
- failed attempts: `3`
- failure rate: `14.29%`
- original batch complete: `false`
- accepted supplements: `3`

The original batch remains incomplete because the planned Yibao sample failed twice. PPI V2 and a later Yibao terminal-artifact run are retained as distinct supplements; neither erases the three failed Yibao attempts.

| family | accepted | distinct skills | work min/p50/max | LLM min/p50/max | duration ms min/p50/max |
|---|---:|---:|---|---|---|
| default_agent | 4 | 1 | 0/0/0 | 1/2/3 | 3409/8906/22325 |
| ordinary_tool_runtime | 5 | 4 | 2/4/10 | 3/6/11 | 11335/17198/68892 |
| artifact_heavy | 4 | 4 | 6/30/39 | 5/22/29 | 12268/148570/195032 |
| clinical_contract | 5 | 4 | 12/16/60 | 8/13/47 | 66069/76607/229914 |

## Stratification

- all_passed: `true`
- artifact_formats: `["html", "json", "pptx", "xlsx"]`
- clinical_skills: `["PPI-Single Agentic点评", "PPI-Single Agentic点评V2", "医保申诉", "病历质控new"]`

- default_direct: `pass`
- default_task: `pass`
- default_discovery: `pass`
- default_child: `pass`
- ordinary_retrieval: `pass`
- ordinary_file_output: `pass`
- ordinary_task_and_work_mixed: `pass`
- artifact_pptx: `pass`
- artifact_xlsx: `pass`
- artifact_third_format: `pass`
- clinical_ppi: `pass`
- clinical_chart_qc: `pass`
- clinical_yibao_or_prescription: `pass`

## Accepted Samples

| sample | family | skill | run | work | LLM | artifacts | validation |
|---|---|---|---|---:|---:|---:|---|
| d1-default-direct | default_agent | Default Agent Chat | `9ed64b45-7f66-4453-b3ac-aa07baac354f` | 0 | 1 | 0 | pass |
| d1-default-task-plan | default_agent | Default Agent Chat | `f14235dc-861c-43cb-b91b-64876729b6c7` | 0 | 3 | 0 | pass |
| d1-default-discovery | default_agent | Default Agent Chat | `40ea4659-78a5-4df6-97ee-c9120945001d` | 0 | 2 | 0 | pass |
| d1-default-child | default_agent | Default Agent Chat | `73fb3baf-8f41-4642-88cd-aeb9ca22e57f` | 0 | 3 | 0 | pass |
| d1-ordinary-kb-policy | ordinary_tool_runtime | Search KB Evidence Token Demo | `23dbb995-a8a3-4f73-837c-7d702552229e` | 2 | 3 | 1 | pass |
| d1-ordinary-kb-runtime | ordinary_tool_runtime | Search KB Evidence Token Demo | `ed654094-0b1b-4867-a2dc-c3594305665d` | 4 | 4 | 1 | pass |
| d1-ordinary-web | ordinary_tool_runtime | Web Search Smoke Researcher | `4ccace5c-d48a-4d63-8f30-228671eb77d9` | 10 | 11 | 0 | pass |
| d1-ordinary-diagram | ordinary_tool_runtime | architecture-diagram | `4485c121-5806-4c23-987a-4ef13b6b7610` | 8 | 8 | 1 | pass |
| d1-artifact-pptx | artifact_heavy | pptx-generator2 | `bda743c3-bdf6-4a7d-a06c-559465b11eed` | 30 | 23 | 1 | pass |
| d1-artifact-xlsx | artifact_heavy | minimax-xlsx | `e87f07f0-e3e6-432e-b8ef-c6ecc6eeb34f` | 39 | 29 | 1 | pass |
| d1-artifact-medication-table | artifact_heavy | Medication Table File Check Spike | `27d51e10-661b-47b4-b0b4-6f825706d5c8` | 6 | 5 | 1 | pass |
| d1-artifact-html-ppt | artifact_heavy | html-ppt | `0b2e457c-212f-47bb-a175-fb4e85417801` | 31 | 22 | 1 | pass |
| d1-clinical-ppi-indication | clinical_contract | PPI-Single Agentic点评 | `60ad6796-4ab2-4df0-afde-3b0c34a4a05f` | 18 | 13 | 1 | pass |
| d1-clinical-ppi-ddi | clinical_contract | PPI-Single Agentic点评 | `556dee06-2224-410a-9808-91ecb8f41332` | 15 | 12 | 1 | pass |
| d1-clinical-chart-qc | clinical_contract | 病历质控new | `314ed02e-d7e2-45e0-9b59-2eaa35d6141b` | 12 | 8 | 1 | pass |
| d1-clinical-ppi-v2-route-supplement | clinical_contract | PPI-Single Agentic点评V2 | `3c8421c3-0909-44df-b450-b9d59245a9c8` | 16 | 14 | 1 | pass |
| d1-clinical-yibao-terminal-artifacts-supplement | clinical_contract | 医保申诉 | `3c54791a-be26-4b82-9dd5-fb06da8d7b50` | 60 | 47 | 3 | pass |
| d1-ordinary-task-kb-supplement | ordinary_tool_runtime | 领域调研助手（Task Tools 试点） | `349f9dae-b31b-4d02-99fe-3b392fa50a56` | 2 | 6 | 0 | pass |

## Artifact Validation

- artifact_count: `14`
- all_passed: `true`
- committed metadata contains names, sizes, hashes, and checks only; local absolute storage paths are excluded.

| run | artifact | format | bytes | sha256 | checks | result |
|---|---|---|---:|---|---|---|
| `23dbb995-a8a3-4f73-837c-7d702552229e` | result.json | json | 1425 | `a41699d1b7747bb21c3262ebc576f8852de475740ac1fcf5ef179844a3e6128d` | file_exists, non_empty, recorded_size_matches, json_parse | pass |
| `ed654094-0b1b-4867-a2dc-c3594305665d` | result.json | json | 1280 | `6b7b0f05ccd9c1081f600c275279700d8247d53db18905e7da30eb9848e5d576` | file_exists, non_empty, recorded_size_matches, json_parse | pass |
| `4485c121-5806-4c23-987a-4ef13b6b7610` | architecture.html | html | 11273 | `ca5d5b44075425aa68cf7ed96010eae2fa8462cf48c0d9deece1039f6c5bdbc9` | file_exists, non_empty, recorded_size_matches, html_root | pass |
| `bda743c3-bdf6-4a7d-a06c-559465b11eed` | presentation.pptx | pptx | 177467 | `e50f747d3e707c361390b8a327f8fdc9ca37f71a6d3db7479fc047c098fa4626` | file_exists, non_empty, recorded_size_matches, zip_crc, office_root_member | pass |
| `e87f07f0-e3e6-432e-b8ef-c6ecc6eeb34f` | run_data.xlsx | xlsx | 4676 | `66f37111fea827e2fe13e50ce2f14e3c601ed6f0391253dd5732dc62d2aca12e` | file_exists, non_empty, recorded_size_matches, zip_crc, office_root_member | pass |
| `27d51e10-661b-47b4-b0b4-6f825706d5c8` | result.json | json | 1020 | `8c900107d51cd5749085a9f833f9fe28fd565133eaac266d82b537d173c10e3b` | file_exists, non_empty, recorded_size_matches, json_parse | pass |
| `0b2e457c-212f-47bb-a175-fb4e85417801` | shadow-metrics.html | html | 25143 | `2915239048941ff5887968de34ed5df7980074fc15637c4583c5893eaa7a9c78` | file_exists, non_empty, recorded_size_matches, html_root | pass |
| `60ad6796-4ab2-4df0-afde-3b0c34a4a05f` | result.json | json | 3596 | `b4bd7f624489cf5722676d13410d64d6b3e7f8897c068bbe91e28f4b06b96a54` | file_exists, non_empty, recorded_size_matches, json_parse, contract_validation | pass |
| `556dee06-2224-410a-9808-91ecb8f41332` | result.json | json | 7552 | `551df94e4921a2801af8344c96390d250c1d5036a12b40b58e5ab00620433502` | file_exists, non_empty, recorded_size_matches, json_parse, contract_validation | pass |
| `314ed02e-d7e2-45e0-9b59-2eaa35d6141b` | report.md | md | 5994 | `0ddea3a7cc68318040cd92482e464444e7eb112e7b286f7dc09052a58ea0a6f1` | file_exists, non_empty, recorded_size_matches, utf8_text, runtime_contract_publishable | pass |
| `3c8421c3-0909-44df-b450-b9d59245a9c8` | result.json | json | 5934 | `ad6e91ddca614b5a27bf121f27ebe62b3aa58b77c313f5765e3c65f47600f6fc` | file_exists, non_empty, recorded_size_matches, json_parse, contract_validation | pass |
| `3c54791a-be26-4b82-9dd5-fb06da8d7b50` | yibao_appeal_result.json | json | 4581 | `8831a81a6919e3c71dbf14e397e0765db553fc47636dd47d03a9997577119ed8` | file_exists, non_empty, recorded_size_matches, json_parse, runtime_contract_publishable | pass |
| `3c54791a-be26-4b82-9dd5-fb06da8d7b50` | audit_result.json | json | 2657 | `205b088511525fa7a77b1ca202136e90a4327235e8f3680be529c61762422a05` | file_exists, non_empty, recorded_size_matches, json_parse, runtime_contract_publishable | pass |
| `3c54791a-be26-4b82-9dd5-fb06da8d7b50` | 医保自查报告.md | md | 1651 | `d45d9f7c8f3033c7cb9054529616cf815ac2b7d8de1400f5572ab4e8283efb63` | file_exists, non_empty, recorded_size_matches, utf8_text, runtime_contract_publishable | pass |

## Retained Failures

| sample | attempt | skill | run | work | LLM | failed tools | terminal error |
|---|---:|---|---|---:|---:|---:|---|
| d1-clinical-yibao | 1 | 医保申诉 | `37d42344-d449-465c-9409-0e0677535130` | 52 | 40 | 3 | yibao appeal finalize failed during yibao_validate_result_finalize: exit_code=1; wrote /work/validation.json valid=False |
| d1-clinical-yibao | 2 | 医保申诉 | `efcba805-0d1c-422b-8fd5-a8beb89612df` | 28 | 22 | 0 | yibao appeal finalize failed: /output/audit_result.json is required |
| d1-clinical-yibao-structured-supplement | 1 | 医保申诉 | `ec3650d4-fb0f-42e5-b76f-76f1556a9ab0` | 46 | 37 | 4 | yibao appeal finalize failed during yibao_validate_result_finalize: exit_code=1; wrote /work/validation.json valid=False |

Yibao terminal-contract failures: `3/4` attempts. The final attempt succeeded after explicitly requiring all terminal artifacts.

## Derived Child Observation

Derived child runs are retained in the all-runtime baseline but excluded from the 16 planned top-level D1 sample target.

| child run | parent | purpose | skill | status | work | LLM | counting |
|---|---|---|---|---|---:|---:|---|
| `2538a029-87d3-4f49-98c8-41a8a16c0b45` | `73fb3baf-8f41-4642-88cd-aeb9ca22e57f` | agent_child_skill | Search KB Evidence Token Demo | success | 2 | 3 | excluded from top-level target |

## Decision Boundary

- D1 estimates variance, repeatability, and execution cost; it does not produce profile candidates.
- Nearest-rank P95 at four new samples per family is the maximum and is not calibration evidence.
- The first three Yibao attempts failed terminal contracts; the fourth succeeded on the same synthetic SQLite fixture after the prompt explicitly required all terminal artifacts, indicating prompt-sensitive completion behavior.
- D2 requires a separate manual decision and remains disabled.

## Next Actions

1. manually review D1 workload diversity, variance, cost, and all retained failures
2. review and harden Yibao terminal-artifact prompting before approving the clinical D2 stratum
3. approve or amend the D2 sampling manifest in a separate decision; do not freeze profiles or enable A1b
