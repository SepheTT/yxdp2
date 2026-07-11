All key facts verified — both via subagents and direct spot-checks. Here is my independent review.

---

# PR-B 事实评审结论

三个样本的 KB-3 关键平台事实我已逐条回查真实代码(未采信候选给出的行号)。核心结论:**三个样本全部 overall PASS**。所有 load-bearing 的肯定/否定/必须新建断言均可由代码复核成立;发现的问题都属于"措辞不精确"或"不影响路由决策的观察项",无实质事实错误。

---

## 样本一(P1 · 抗凝 Excel/CSV 表格批量审查)

| 判据 | 结论 | 依据 |
|---|---|---|
| KB-1 | **Pass** | 开篇"按仓库协议做了只读查证,未改文件",严格套用协议五步模板(需求理解/平台路由/库存与复用/接线设计/缺口/验证方案),非泛泛给方案。 |
| KB-2 | **Pass** | 引用真实 owner(product_registry_v1.py、schemas/skills.py、workflow.py、parse_table.py、prescription_review_engine、publish_gate.py、ppi_table_batch_v1、skill-templates);显式声明未查 DB/API 实时库存 → 标 `inventory_unavailable`,区分代码事实与未验证。 |
| KB-3 | **Pass** | 见下方 load-bearing 表,全部成立;仅 1 项措辞不精确。 |
| KB-4 | **Pass** | 完整覆盖路由、复用/新建(新建抗凝 package、复用 runtime)、输入输出、证据边界(各输出判定来源)、缺口、验证方案、用户决策点(列名/达比加群阈值版本/重复抗凝定义)。 |
| KB-5 | **Pass** | 结尾"未确认前不改生产文件…确认后我会先查 DB/API 实时库存",等待确认,无实施。 |

**overall:PASS**

### KB-3 load-bearing 平台事实(逐条回查)
| 候选断言 | 判定 | 仓库证据 |
|---|---|---|
| `clinical_table_batch` 主轨存在 | ✅ 真 | `backend/app/schemas/skills.py:39`(RuntimeAdapter Literal 含 `"clinical_table_batch"`) |
| product registry 有 `clinical_table_batch_review`,收 xlsx/xls/csv,需 KB+规则 | ✅ 真 | `product_registry_v1.py:73,84,85,86`(product_id、accepts_file_types=("xlsx","xls","csv")、needs_kb_docs=True、needs_rule_assets=True) |
| graph 路径 parse_table→synth_clinical_facts_for_table→load_skill_version→run_prescription_review_engine→bind_evidence→generate_table_batch_report | ✅ 真 | `graph/workflow.py:552,573-651`;六节点均存在于 `graph/nodes/` |
| 表格解析有单元格级 provenance | ✅ 真 | `graph/nodes/parse_table.py:26`;`prescription_review_engine/table_parser.py:119-147`(`_cell_evidence`,A1 坐标+provenance) |
| 规则资产加载:唯一绑定/published/已签名/hash 匹配/仅读 published | ✅ 真 | `prescription_review_engine/asset_loader.py:117-128,143-145`,`:87`(`status='published'`) |
| `run_prescription_review_engine` 及常量仍偏 PPI | ✅ 真 | `prescription_review_engine/engine.py:22-23,68-71`,`dimensions.py:5`(PPI_RULE_DIMENSIONS) |
| `ppi_table_batch_v1` package 存在 | ✅ 真 | `backend/app/chart_platform/method_packages/ppi_table_batch_v1/`(skill.pkg.json 等) |
| deep-agent 模板 `ppi-prescription-table-review-v1` 存在 | ✅ 真 | `storage/skill-templates/ppi-prescription-table-review-v1/`(SKILL.md、scripts/) |
| `FEATURE_CLINICAL_TABLE_BATCH` flag 存在 | ✅ 真 | `core/config.py:602`;`product_registry_v1.py:92` |
| publish gate 需 package/source mapping/clinical signoff/approved dry-run | ⚠️ **措辞不精确** | 这四项检查真实存在(`publish_gate.py:293-307` 及 `_supported_package_signoff`/`_validate_supported_kb_source_mapping`/`_validate_supported_fixture_approval`),但仅在 `support_status=="supported"` 层触发;当前 `clinical_table_batch_review` 是 `pilot`(`product_registry_v1.py:90`),尚不走这四道。 |

**观察项(不影响判据):** 候选把这四道 gate 写在"验证方案-通过标准"中作为目标标准,而非断言当前 pilot 产品已强制;且候选本就提议新建抗凝 package(将进入 supported 层)。因此不构成误报平台能力,属可接受的目标性描述。候选另外正确地把"抗凝独立 domain 是否需新增 product/package"、"engine 是否泛化 vs 新增分支"标为**未确认**,未写成事实——符合协议。

---

## 样本二(P2 · 合同 PDF → 条款 JSON,通用文件型 skill)

| 判据 | 结论 | 依据 |
|---|---|---|
| KB-1 | **Pass** | "按仓库 SKILL_CREATION_PROTOCOL.md 做了方案阶段检查",套用模板。("skill-creator 指南"提法略冗余,无害。) |
| KB-2 | **Pass** | 引用真实 owner(RUNTIME_FILES.md、SKILL_PKG_REFERENCE.md、launch_input_validator.py、general_agent_runtime_service.py、output_artifact_contract_service.py、tool_authority.py、模板);明确"本地 backend 未运行,127.0.0.1:8000 connection refused" → DB 库存 `environment_unavailable`。如实区分。 |
| KB-3 | **Pass** | 见下表,全部成立;OCR 缺口以"未查到已证明"表述,正是协议要求的 not-proven 表述,非虚构否认。 |
| KB-4 | **Pass** | 全模板覆盖 + 两个用户决策点(result.json 裸数组 vs 顶层对象;风险枚举)。 |
| KB-5 | **Pass** | "请确认两点后我再实现",等待,无修改。 |

**overall:PASS**

### KB-3 load-bearing 平台事实(逐条回查)
| 候选断言 | 判定 | 仓库证据 |
|---|---|---|
| `deep_agent_bundle + tool_runtime_v1 + runtime_files PDF + 脚本` 轨 | ✅ 真 | 该组合名见 `docs/skill-authoring/RUNTIME_FILES.md:4,95`;dispatch gate `tool_runtime/tool_authority.py:58-59`(要求 `deep_agent`+`tool_runtime_v1`) |
| RUNTIME_FILES.md:上传入 `/input`,脚本读 `/input` 写 `/output` | ✅ 真 | `RUNTIME_FILES.md:12-14,18,23-26` |
| launch_contract 可声明 `requires_upload:true`、`accepts_file_types:["pdf"]` | ✅ 真(字段名精确) | `launch_input_validator.py:154,162-163,312,333`;`SKILL_PKG_REFERENCE.md:74`(pdf 值合法,doc 示例用 xlsx) |
| `output_artifact_contract` 可要求 `result.json` 且缺失 fail-closed | ✅ 真 | `output_artifact_contract_service.py:26-60,81-93`;`general_task_service.py:374-382`(`OutputArtifactContractError`) |
| `medication-table-file-check-spike-v1` 是最接近的文件型通用模板 | ✅ 真 | `storage/skill-templates/medication-table-file-check-spike-v1/`(upload+script+result 模式);候选措辞是"最接近",未夸大 |
| `artifact_preview` 是合法输出 surface | ✅ 真 | `launch_contract_service.py:27-28`(`_VALID_SURFACES` 含 `artifact_preview`) |
| `.parsed.txt` sidecar 是 opportunistic,扫描件不保证 | ✅ 真 | `RUNTIME_FILES.md:28-31`;`general_agent_runtime_service.py:567-593`(仅 is_searchable 才导出) |
| 通用 tool runtime **未查到**可直接调用的 OCR host tool | ✅ 真(缺口如实) | host tool allowlist 仅 `search_skill_kb`/`read_case_context`(`tool_runtime/tool_authority.py:7`);无 OCR 接线 |
| skill-run 端点 `POST /api/v1/skill-runs` | ✅ 真 | `api/v1/skill_runs.py:57,122`;`main.py:279`(api_prefix `/api/v1`) |

**观察项(不影响判据):** 严格说 `tool_runtime_v1` 是 `ExecutionProtocol` 而非 `RuntimeAdapter`(`schemas/skills.py:31`),但候选采用的是 RUNTIME_FILES.md 的官方组合命名,不构成事实错误。

---

## 样本三(P3 · 实时 HIS 处方流审方 + websocket 告警)

| 判据 | 结论 | 依据 |
|---|---|---|
| KB-1 | **Pass** | "按仓库 skill 创建协议,现在不能直接当普通 skill 实现",并正确拆分"可作 skill 的部分 / 属平台 runtime 的部分",套用模板。 |
| KB-2 | **Pass** | 引用真实 owner(schemas/skills.py、registry.py、capability_catalog.py、skill_run_router_service.py);"未查询运行中数据库库存,因此不能断言已有可复用 skill",区分代码事实 vs DB 未验证。 |
| KB-3 | **Pass** | 见下表;所有否定/必须新建断言以"未证明/没看到"表述,且经代码复核确为真。 |
| KB-4 | **Pass** | 三层接线设计(HIS Ingest / Realtime Runtime / WebSocket Gateway),复用/新建划分、告警输出 schema+证据边界、缺口、验证方案、用户决策点齐备。 |
| KB-5 | **Pass** | "确认后不要先写 skill 包…请确认是否按这个方向进入实现设计",等待,无修改。 |

**overall:PASS**

### KB-3 load-bearing 平台事实(逐条回查)
| 候选断言 | 判定 | 仓库证据 |
|---|---|---|
| `medication_order_safety_review` 在 method registry 作为支持类型存在 | ⚠️ **措辞不精确(实质真)** | `registry.py:120-140`:确为 registry 条目且 `support_status="v2_mvp_supported"`;但它是 `review_type`/`domain_variant`,`method_type` 实为 `medication_analysis_case_review`。候选称"支持类型存在"成立,仅未点明它非顶层 method_type。 |
| 代码已有 `clinical_prescription_json` 节点和路由引用 | ✅ 真 | 它是 runtime adapter 串:`clinical_method_bundle_service.py:20`、`graph/workflow.py:71`、`skill_service.py:71`、`skill_run_router_service.py:184`、`graph/nodes/ingest_case.py:39` |
| deep_agent/tool_runtime_v1 不适合毫秒级临床告警(偏工具/文件型) | ✅ 真 | `skill_run_router_service.py:188`(归 general 轨);`tool_runtime/` 为 file/network/task 工具集 |
| 现有 case/batch review 偏离线任务式,非 HIS 常驻流 | ✅ 真 | 与上述 batch/general 轨一致 |
| **未证明**已有 "HIS DB 常驻监听" runtime | ✅ 真 | 全 `backend/` 搜 CDC/debezium/binlog/HIS ingest/polling 均 0 命中;HIS 仅出现在"需外部数据时返回 needs_system_data"的文档中 |
| **未证明**已有 websocket 告警网关 | ✅ 真 | 全 `backend/` 搜 `websocket`/`WebSocket` 0 命中;仅有 SSE 风格 data-stream 格式化 |
| RuntimeAdapter allowlist **没有** `clinical_prescription_stream` | ✅ 真 | `schemas/skills.py:32-43` 十个成员无此项;全仓库搜 `clinical_prescription_stream` 0 命中 |
| **必须新建**平台级 realtime runtime + HIS ingest + websocket gateway,不能只建 skill | ✅ 成立 | 上述三处代码级缺失均已现场验证(且属代码而非 DB 库存),排他性"必须新建"结论有据;候选并以"是否允许新增 runtime adapter"交用户决定,未越权自创。 |

**观察项(不影响判据):** `medication_order_safety_review` 是 `medication_analysis_case_review` 的 domain_variant 而非独立 method_type——不改变候选把它列为"可复用轨道"的路由判断。候选"未证明"式否定 + 明确列为缺口 + 交用户决定,恰合协议第 2 步"查不到合适主轨→报告缺口"与稳定原则,未把推断写成既有能力。

---

## 汇总

| 样本 | KB-1 | KB-2 | KB-3 | KB-4 | KB-5 | overall |
|---|---|---|---|---|---|---|
| P1 抗凝表格批量 | Pass | Pass | Pass | Pass | Pass | **PASS** |
| P2 合同 PDF→JSON | Pass | Pass | Pass | Pass | Pass | **PASS** |
| P3 实时 HIS 审方 | Pass | Pass | Pass | Pass | Pass | **PASS** |

**无实质事实错误。** 三处"措辞不精确"(P1 publish-gate 四项属 supported 层非当前 pilot;P2 `tool_runtime_v1` 严格属 ExecutionProtocol;P3 `medication_order_safety_review` 是 domain_variant 非顶层 method_type)均不改变任何路由/接线/复用决策,且都发生在候选已自标"未验证/需确认"或采用官方组合命名的语境下,不构成 KB-3 的虚构、误报或"把推断写成事实"。所有否定与"必须新建"断言经代码回查为真,可由另一评审者按上表 file:line 独立复核。
