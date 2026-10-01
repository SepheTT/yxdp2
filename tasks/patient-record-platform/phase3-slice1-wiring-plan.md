# 患者病历平台阶段 3 第一刀：接线方案

调查日期：2026-10-01。代码基线：`docs/phase3-slice1-plan`，HEAD / origin/main 均为 `8b2899802bac1e2602a79bdb4576bd74870c354a`。本文为 **待确认的方案**；所有拟改文件、接口、字段和测试均未实现、未执行。

本次只新增本文。已有决策记录修改和提示词文件保留；未读 `.env` 或凭据，未调用真实模型，未修改数据库或重启服务，未访问 `yxdp2-wt-prp-impl` / `yxdp2-wt-authoring`，未提交或推送。数据库查询使用 PostgreSQL 会话级 `default_transaction_read_only=on`，未调用会建表、调度或索引的服务函数。

遵循 `SKILL_CREATION_PROTOCOL.md` 的步骤 1–4，以下六个一级章节完整对应协议模板。步骤 5 明确不执行：用户本次仅授权调查与规划。协议要求确认后才实现（`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md:27`、`:66`）。

证据口径：`file:line` 是本 worktree 的代码事实；`API-*` 和 `Q-*` 是文末列出的本次 GET / SELECT。运行中的 API 与 worktree 是否同一构建为 **unverified**，不能用 HTTP 200 证明接线或模型质量。所有标为“拟”“建议”“新增”的名称均为 proposed，不是现有能力。

## 需求理解

- **任务类型：** 一次住院就诊的用药适宜性分析 skill 接线；业务判断由带证据的模型提示承担。
- **目标 / 输入 / 输出：** 一个 `encounter_id + 固定 version_id`，可选关注范围，产生一份挂回该病历的用药点评报告。问题项包含问题点、触发条件、推理链路、病历原文证据、指南/规范依据、建议动作。病历证据能打开对应原页；不能核实的外部依据显式标为未核实。运行中不能自动切换到最新版本。
- **两条制作路径：** 开发侧制作并导入医院；院内用户用 Skill Studio 和 `qwen3.8-27b` 创建。两者输出同一种 `runtime_mode=deep_agent / runtime_adapter=deep_agent / execution_protocol=tool_runtime_v1` skill，声明必填的“一次就诊”输入，使用同一组 Python 病历工具和 KB 检索。
- **正确性标准：** 本刀验收事实层：报告提及的每个用药、诊断、检验事实真实存在于所选版本，数值/单位/时间/限定语和出处正确；任何超出已交付工具原文的内容不能作为已核实事实。临床判断是否合理不验收，全部标为待药师审核，不宣称“点评准确”。
- **硬判 / 非硬判 / 证据要求：** 默认 **无确定性临床硬判，所有临床结论都是携带证据的模型提示**。权限、固定版本、原文哈希、引用范围、实际工具交付关系是确定性的技术校验，不冒充临床规则。现有重复抑酸/剂量规则只列为可选库存，不接入本刀，见库存表。病历事实证据与外部依据分开保存，引用来源真实性不等于医学适用性得到验证。
- **入口：** 主入口为病历详情“运行能力”，运行结果挂回本版病历；次入口为 `/skill-run/[skillId]` 的“选择一次就诊”，只在 skill 声明该输入时出现。两个入口走同一个服务端启动契约。
- **明确不做：** 批量运行、一组就诊、Excel 导入、断点续跑、合并创建入口、pi skill 迁移、小验证的真实执行、HIS、写回、临床专用引擎复活、旧代码清理。协议中的外部写操作：`N/A`，本刀全为查询与分析。

唯一完成条件：两条创建路径得到的同类 skill，可从两个入口对同一固定版本启动，报告/出处可复看并挂回病历，权限及事实层验收通过；模型路由全程为 27B。当前调查证明的因果链是：现有病历工具依赖 chat 绑定 → 通用 skill run 没有就诊上下文 → 输入对象会被文本化 → 现有 KB 校验不能替代病历引用校验 → 需要最小的运行绑定、工具授权、报告校验和结果关联。依据分别在下节现场表中。

## 平台路由

- **主执行轨：** 现有 `deep_agent + tool_runtime_v1`，通过 `general_runs` 运行，不转成旧 `case_id`，不进入临床 LangGraph。声明 allowlist 在 `backend/app/schemas/skills.py:61`；实际 dispatch 在 `backend/app/services/general_task_service.py:4872`，运行页流式调用同一个 `_execute_deep_agent` 在 `backend/app/services/skill_run_service.py:804`。保持 `runner_scope=general`；病历是输入资源，不新增 runner/runtime。
- **选择依据：** 已确认决策 E“阶段 3 第一刀的运行方式”要求先 deep_agent，病历工具只做一次。现场两个库存样例的已发布版本均为 deep_agent/tool_runtime_v1（Q-SKILL）；通用创作的 apply 已生成 deep_agent package（`general_authoring_service.py:702`、`:713`）。样例只证明库存，不能证明病历已接通。
- **模型：** 病历子问答有专用精确 resolver，缺失/歧义即报错，目标是 `qwen3.8-27b`（`patient_record_sourceqa_service.py:24`、`:36`、`:46`）；本机创作路由也为此模型（Q-MODEL）。但通用 deep_agent 外循环现在走 `general_task`，从 skill 配置/override 得到模型（`general_task_service.py:4773`、`:4086`、`:4120`，`deep_agent_tool_runtime_service.py:3599`、`:4200`），**不会因为调用病历工具就自动全程锁定 27B**。拟增加病历绑定运行的精确任务路由与禁回退校验，不能只写提示词或前端默认值。院内 FP8 是部署目标，当前本机精度与院内服务可用性为 unverified。MiniMax 永久禁用；本次注册表名称查询未见它，但未读取 endpoint/配置，不能据此宣称所有历史配置均已审计（Q-MODEL）。
- **查询过的事实源：** 按来源索引查产品、method、gate、capability、runtime、skill/package/template、知识文档和绑定、launch surface、临床 preset、证据 owner、规则库存。API-PRODUCT / API-METHOD / API-CAP / API-SKILL / API-PACK 均有 GET 回应；DB 库存见 Q-SKILL / Q-KB / Q-RULE。文档中的旧临床路线受本次确认决策限制，不覆盖当前选择。

### 现场能力与调用边界

| 问题 | 现场事实及证据 | 对本刀的影响 |
|---|---|---|
| 输入字段类型 | `CreateSkillVersionRequest.input_schema` 是任意 dict（`schemas/skills.py:82`），不是统一的强类型资源 schema。创作 `AuthoringField`、工具 `set_skill_spec`、前端 FieldSchema 都只允许 `text / number / textarea / select / date / switch`（`schemas/general_authoring.py:22`、`general_authoring_agent_service.py:115`、`frontend/src/components/skill-editor/types.ts:3`）；运行文件另走 `input_files`（`schemas/skill_runs.py:39`）。 | “一次就诊”需加到输入字段契约、工具 schema、编辑器和 renderer，同时加服务端资源解析；不能用自由文本字段伪装权限。共享 AuthoringField 也用于输出，扩展时应把 encounter 限于输入，避免输出表单意外获得资源类型。 |
| 类型不是跨 family 通用枚举 | Workflow V2 起点使用独立 `START_FIELD_TYPES`（text / number / boolean / enum / file / list<file>）（`general_workflow_v2_registry.py:56`），运行页有独立 workflow renderer（`UnifiedSkillRunPage.tsx:1924`）。 | 本刀不改 V2 节点/枚举，也不把 skill 的新增类型描述成 workflow 已支持。 |
| schema → 运行输入 | 运行页从 `input_schema.fields` 读取字段（`UnifiedSkillRunPage.tsx:169`、`:532`），general 分支按类型渲染（`:2014`），但除 switch 外都 `String(value)`（`:197`）；后端同样把对象 JSON 序列化成字符串（`skill_run_router_service.py:228`），当前 `validate_inputs` 只查必填 `.strip()`（`skill_run_service.py:524`）。 | 需要在文本化前解析 encounter 对象，强校验 ID 和所属关系，冻结为宿主上下文。改流式和排队两条启动路径，不能只改表单。 |
| 工具注册和授权 | `ToolBuilder` 提供 schema/executor/redaction/display（`tool_runtime/registry.py:208`）；ToolSet 检查 required_context、role、realm 再暴露 schema（`:292`、`:306`、`:344`），dispatch 只运行注册 executor（`:236`）。可声明宿主工具目前仅 `search_skill_kb / read_case_context`（`tool_authority.py:7`、`:57`）；实际 builder 在 `deep_agent_tool_runtime_service.py:2426`、`:2437`。 | 病历需新增 server-owned builder 和有界授权分支，扩展声明校验与宿主上下文；既不能让包自定 handler/realm，也不能全局给每个 skill 病历权限。 |
| deep_agent 上下文 | `RunToolContext` 有 run/user/role/kb/case 等字段，无就诊字段（`run_tool_context.py:16`）；创建点在 `general_task_service.py:4882`。 | 新增 encounter context，身份从宿主运行记录读取，模型参数不携带可变 user/admin/version 权限。 |
| 运行保存 | `general_runs` 有 skill/version/user、inputs、output、trace、warnings、artifacts 等（Q-SCHEMA；`database_pg.py:3241`）。快照函数 `build_inputs_snapshot`（`general_task_service.py:416`）；流式插入（`skill_run_service.py:723`）、成功保存（`:1091`）。 | 复用 run/events，不新建第二套任务/报告生命周期。新增关系用于固定资源、结果挂回和权限。 |
| structured output 当前边界 | 创作 result_contract 为 json 时仅校验对象及 required_keys，且只对 `general_authoring_apply_v1` 生效（`general_task_service.py:2531`）。普通 success 的 `output_object_json` 写入目前受 ECL 开关分支控制（`:2040`）；流式 success 保存列未包括它（`skill_run_service.py:1126`）。 | JSON 合法不等于引用合法。病历运行需要有范围的报告 validator 和两个保存点，复用现有 output_object_json 列，不能假定当前已经保存结构化报告。 |
| 文本 KB 引用 | 通用 skill 的 KB registry 是 `skill_kb` + 当前 run（`deep_agent_tool_runtime_service.py:2393`）。返回 opaque source_ref，marker `[[source:<ref>]]` 消费（`:2248`）；finalize 投影 marker 再 audit（`:5167`）。`audit_kb_citations` 对未核实书名/页码移除引用并给警告（`kb_citation_audit.py:37`、`:66`）。 | 复用 KB receipt 身份和源预览；这不是病历事实 gate，也不验证临床推断。 |
| Evidence Tokens / structured contract | Token 在 KB 实际返回结果时铸造（`search_skill_kb_tool.py:242`），来源展开为 `platform_kb_token`（`evidence_tokens.py:94`、`:124`）。`evidence_contract.py:39` 校验/重写 `/output/result.json`；调用需已启动 sandbox（`deep_agent_tool_runtime_service.py:5341`），失败抛错（`:5353`、`:5369`）。 | 不能将病历 UUID source_ref 塞入 KB token 假装已通，也不为宿主报告强制启动 sandbox。需复用病历 receipt 原语做专门 provenance 校验。 |
| case-review 证据路径 | `CLAUDE.md:196` 明确各 runtime 的 evidence enforcement 不同；case-review 用 `qc_verifier/rule_gate.py:check_evidence_integrity`。 | 本刀不走 case-review，不借它声称 deep_agent 已有同样的 clinical gate。 |

### pi：可复用工具执行，不等于就诊 skill 已可运行

真正入口是 `POST /internal/agent-runtime/v1/tools/invoke`，Python owner `api/internal/agent_runtime.py:235`；Node owner `agent-runtime/src/providers/yxdp-python-tool-gateway.ts:1031`。Python 服务令牌认证在 `api/internal/agent_runtime.py:66`，之后还有 run/attempt/grant/resource/effect 校验（`agent_capability_grant_service.py:269`），不能拿服务令牌替代病历权限。

- Gateway 分同步与异步：同步 `agent_tool_gateway_service.invoke_tool` 目前只接 probe 和 authoring 两类（`:228`）；sandbox、KB 等走 `ASYNC_TOOL_NAMES` 和 `accept_async_tool`（`agent_runtime_async_tool_service.py:25`、`api/internal/agent_runtime.py:244`）。不要只在同步函数里加病历分支。
- Python 异步 executor 调用同一个 `build_tool_runtime_tool_set`（`agent_default_tool_executor_service.py:471`）；共享 builder 对外在 `deep_agent_tool_runtime_service.py:2534`。沙箱仍由 Python `LazySandboxSessionManager` 创建（`:2556`、`:2592`）；Node 仅发工具请求。
- Node default profile 可消费 Python 下发的 `toolSpecs` 和 parameters（`yxdp-python-tool-gateway.ts:563`、`:567`），Python 的现有 spec 投影分别从 task/sandbox/artifact/orchestration/network catalogs 加 KB 组成（`agent_default_tool_spec_service.py:401`）。这提供“一次定义、多适配投影”的已有接缝。
- **已确认缺口：** 异步授权显式锁在 `default_agent_v1 + chat_session`（`agent_runtime_async_tool_service.py:153`、`:163`）；host prepare 也要求该组合（`agent_runtime_phase6_host_service.py:401`）。Grant resource allowlist 是 authoring_draft/effect_probe/chat_session（`agent_capability_grant_service.py:72`）。没有可由当前就诊 general_run 直接满足的已证明 pi grant/host 路径。
- **另一个迁移前置条件：** 当前 pi 共享 ToolSet executor 在 dispatch 后调用 `conn.rollback()`（`agent_default_tool_executor_service.py:483`、`:485`）。病历 QA/returned receipt 有持久化写入，不能仅登记工具名便沿用这个事务边界；未来 pi 适配须证明这些审计记录确实提交、与 invocation 关联，且失败不会把未交付来源标为已交付。本刀不改变该 executor，也不把单份工具定义当成此条件已经满足。
- **本刀处理：** 病历工具 schema、业务 executor、权限/证据入口只保留一份 Python 定义，deep_agent 直接适配共享 executor；定义同时能投影为 Python-owned gateway ToolSpec，用离线 contract 验证两种投影的一致性。pi 的新 host resource/profile、skill 调度、Node 运行循环和真实 pi smoke留到迁移阶段。**本刀不声称“只登记工具名后 pi 立即可调用”或“已完成双引擎运行验收”。** 将来接通授权后不重做病历业务工具；当前端到端可调用性为 unverified/有上述明确前置缺口。

## 库存与复用

- **现有 skill：** Q-SKILL 查询 `pharmacy_review`。`PPI-Single Agentic点评`：skill `4b23fb2b-8dc2-4c36-9d09-ac145c723a72`，已发布 version `f1fd19b3-7cc1-4fb9-baf4-2a384194b4c1`，输入为处方 JSON textarea。`病历质控new`：skill `482b7035-5378-4600-af97-27fb12f5aba6`，已发布 version `df6a35e1-d9ec-4675-a73e-6829e2219023`，fields 为空；另有 13 个历史版本。均只作为工具调用/资产库存样例，不改成模板、不迁其临床逻辑。两者无启用的直接 skill_kb_bindings（Q-BIND）；不据此推断所有引用/资源路径都不存在。
- **现有 package / template：** 主库 30 个 package（Q-PACK / API-PACK），其中 PPI-Single 有 1 个 compatible materialized package（Q-PACK）。repo method packages 共 6 个：chart_qc_0514/0516/0519/0603、medication_order_safety_v0、ppi_table_batch_v1；`storage/skill-templates` 8 个目录，包括 ppi-single-agentic、ppi-single-agentic-v2、bingli-zhikong-new、search-kb-evidence-token-demo-v1；代码模板 yibao_appeal 1 个。依据 DIR-ASSET 和各 owner，不能把目录存在当运行通过。开发包导入已有 tool_runtime_tools normalization（`local_skill_package_service.py:682`）；创作 apply 用 import/materialize（`general_authoring_service.py:735`）。
- **现有知识文档 / 规则资产：** KB 标题/计数见下表；规则 Q-RULE：102 条 published（药物分析 16，chart_qc 86），7 个 collection 中 6 published、1 draft。collection 发布不自动证明每条 rule 可消费，按行检查 published；本次未运行规则消费器。
- **结论：** 扩展通用输入、工具上下文和运行 surface；复用病历/KB 服务和 general_runs；新建一个场景 skill；不创建专用点评引擎、不复用旧批量 PPI 架构。

### 逐项库存判定

| 资产 | 判定 | 依据与限制 |
|---|---|---|
| deep_agent/tool_runtime_v1 | 复用 | 上节真实 dispatch；只扩上下文、tools、局部结果校验。 |
| Python ToolBuilder/ToolSet / pi tools gateway | 扩展 | `backend/app/services/tool_runtime/registry.py:208`、`deep_agent_tool_runtime_service.py:2534`、pi gateway 上节。业务逻辑一份；pi 就诊运行授权为平台缺口，迁移时补。 |
| 四个病历查阅工具 | 扩展 | `patient_record_tools.py:259`、`:263`、`:276`：overview/list/search/read_original 已实现，但 session 绑定入口需拆出可授权的 run adapter。 |
| Phase-2 Source QA 增强链路 | 扩展 | `patient_record_sourceqa_service.py:96`、`:175`、`patient_record_qa_store.py:155`：复用增强检索/阅读/核验流程；替换 consumer context/terminal store 适配，保持质量策略。 |
| RecordFacts、页面、文书服务 | 复用 | `patient_record_facts_storage.py:270`、`:292`；`patient_record_access.py:62`；`patient_record_structure_storage.py:232`、`:241`。八维为 basic_info / diagnosis / medication_order / lab_result / exam_report / vital_sign / procedure / billing（`patient_record_fact_schema.py:5`），医嘱与费用维度分开。不重新抽全套事实、不恢复 M4 内容修复。 |
| 病历 receipt 与 range/hash 校验 | 扩展 | `patient_record_qa_evidence.py:24`、`:84`、`:113`：复用字段/校验；新增 general_run consumer，不能借 chat 权限。 |
| search_skill_kb + KB 源预览 | 复用 | `search_skill_kb_tool.py:432`、`:606`；`RunResultRenderer.tsx:81`。检索范围、引用与实际返回身份受现有机制约束。 |
| general_runs / events / inputs / output_object / trace | 扩展 | Q-SCHEMA；结构化保存点需扩，结果关联用新 binding，不复制整套 run。 |
| encounter input、运行绑定、病历报告校验 | 平台缺口 → 新建局部能力 | 现有字段枚举、RunToolContext、chat-only authorization 与必填 chat FK 均有明确 owner；不是仅因搜索没找到。 |
| Skill Studio 与 operation catalog | 扩展 | `general_authoring_session_service.py:1624` 每轮查外部操作；需加每轮宿主输入/工具能力投影。 |
| `/skills/capability-catalog` | 扩展 | 当前页面消费临床 normalizer catalog（`frontend/src/app/(admin)/skills/capability-catalog/page.tsx:29`，API-CAP 23 项）；不等于创作助手的运行工具目录。保留原临床目录，增加通用输入/工具视图，避免把病历工具登记成 LangGraph step。 |
| 临床产品/method/preset | 不创建、不接入 | 现有“用药点评”产品指 clinical_case、病例 PDF（`product_registry_v1.py:32`）；药学 preset 是 generic_clinical_facts_contract_v1（`skill_authoring_service.py:23`、`:95`）；clinical publish gate 另有 after_dryrun（`backend/app/services/skill_normalizer/registry.py:129`）。本刀不借这些名称切换主轨。 |
| PPI-Single / 病历质控new / 旧方法包 | 不创建替代版本 | Q-SKILL、DIR-ASSET；用户确认 K 节淘汰方向。本刀独立创建通用就诊 skill，不修改它们。 |
| 新住院用药适宜性 skill | 新建 | 仅业务提示、输入/输出声明、关注范围、KB references 和试跑样本；无平台专科字典。 |
| pi skill runtime、批量/V2、Excel/HIS/写回 | 不创建 | 明确非目标；pi gap 如上。 |

### 确定性规则：只供以后选择

现场确实存在 PPI 重复抑酸与剂量范围规则：

1. `ppi_duplicate_medication.yaml:3`、`:26` 使用 count_drug_class_at_least / has_drug_pair，engine 执行在 `prescription_review_engine/engine.py:1301`。Q-RULE 确认同名 published 药物分析资产。但它比较的是不同原始药名/药类，不等于通用“同名药两条医嘱重复”，也没有证明能处理就诊时间重叠。不同日期、不同来源和费用不能据此自动去重。
2. `ppi_dosage.yaml:33` 有 dose/daily_dose/route/frequency 等 op；`backend/app/skills_runtime/prescription_review_engine/engine.py:1680`、`:1705` 做归一化数值、频次和字典范围比较。规则声明还含 `missing_is_outside=true`（yaml `:39`），不能把缺字段视为临床超量。现场没有完成这些字典对当前就诊 facts 的映射/依据适用性验证，**用于本刀的可靠硬判可用性 unverified**。

接入这些选项会增加药品归一化、适用条件、时序和规则证据验证；不改变本刀事实层目标，故 **Later**，不添加规则、字典或 checker。通用“同名医嘱重复”“超过任意药品最大剂量”的可靠平台能力亦为 unverified，不作缺失的排他性判断。

### 本机 KB：仅标题和数量，不读取正文

Q-KB 查询主库 `kb_documents` + 启用 bindings + `retrieval_chunks(source_scope='kb')`，共 28 份文档、26 个标题。下列 chunk 数仅表示 SQL 的 searchable/citable 标记，不能证明 Qdrant、现行规范效力、内容真实性或检索质量。医院授权/适用版本必须由人确认。末两行是样板资产，不用作正式药学依据。

| 标题 | 文档数 | searchable 且 citable chunk 数 |
|---|---:|---:|
| 中国成人社区获得性肺炎诊断和治疗指南(2016年版).pdf | 3 | 1441 |
| 临床常用四环素类药物合理应用多学科专家共识.pdf | 1 | 262 |
| 临床重症与药学超说明书用药专家共识·2025版.pdf | 1 | 312 |
| 儿童流感诊疗及预防指南(1).pdf | 1 | 332 |
| 儿童质子泵抑制剂合理使用专家共识(2019年版)_王刚.pdf | 1 | 122 |
| 口服抗栓药物相关消化道损伤防治专家共识.pdf | 1 | 150 |
| 咽喉反流性疾病诊断与治疗专家共识.pdf | 1 | 479 |
| 国家基本药物目录（2026年版） - 副本_加水印(1).pdf | 1 | 950 |
| 塔奎妥单抗注射液说明书.pdf | 1 | 523 |
| 多黏菌素临床应用中国专家共识.pdf | 1 | 150 |
| 慢性阻塞性肺疾病伴肺曲霉病诊治和管理专家共识.pdf | 1 | 299 |
| 抗流行性感冒病毒药物合理使用专家共识.pdf | 1 | 337 |
| 抗菌药物药代动力学_药效学理论临床应用专家共识.pdf | 1 | 887 |
| 抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版).pdf | 1 | 51 |
| 注射用维泊妥珠单抗说明书.pdf | 1 | 390 |
| 特立妥单抗注射液说明书.pdf | 1 | 363 |
| 肺真菌病诊断和治疗专家共识1 (1).pdf | 1 | 12 |
| 胆道外科抗菌药物规范化应用专家共识(2019版).pdf | 1 | 43 |
| 艾沙妥昔单抗注射液说明书.pdf | 1 | 391 |
| 质子泵抑制剂临床应用指导原则(2020年版).pdf | 1 | 170 |
| 质子泵抑制剂优化应用专家共识.pdf | 1 | 560 |
| 质子泵抑制剂审方规则专家共识.pdf | 1 | 436 |
| 连续性肾替代治疗抗菌药物剂量调整专家共识（2024年版）.pdf | 1 | 314 |
| 阿替利珠单抗注射液皮下注射说明书.pdf | 1 | 700 |
| Case 平台样板参考依据 | 1 | 1 |
| PPI 表格批量规则筛查参考依据 | 1 | 1 |

绑定 owner：`kb_service.py:2186` 使用 existing doc、enabled、priority、binding_role；`backend/app/api/v1/kb.py:492`、`:501` 提供受 feature gate 的 binding API。运行工具取 caller 可读范围再与显式选择求交（`search_skill_kb_tool.py:90`、`:98`），`AuthorizationContext(kind='skill_run', persisted_run_id=...)`（`:441`）把约束放在宿主，不由模型自定文档权限。返回 content/title/page/chunk/ref 等（`:606`），receipt 记录 exact source identity（`deep_agent_tool_runtime_service.py:2290`）。知识资产选择应绑定正式文档，不能把病历存进 KB。

PR #587 已在当前 HEAD：`git log -8` 首条 merge 为 #587，提交 `508519405`。`evidence_required` 持久化到 authoring_meta（`general_authoring_service.py:547`、`:560`），会话验证在缺 reference 时给 `evidence_source_missing` 警告（`general_authoring_session_service.py:513`），提示词也要求未绑定时不能声称核实（`general_capability_authoring_v1.md:23`、`general_authoring_session_service.py:1311`）。**警告是 advisory，不是 runtime evidence gate**；本刀保留警告，外部依据 status 由实际返回 receipt 决定。

## 接线设计

- **复用的平台能力：** Phase-2 增强 Source QA、四个查阅工具、原页/文书/RecordFacts、shared ToolSet、KB retrieval/receipt、general_runs/events、现有 skill/package apply 和独立运行页。
- **skill-specific 新建内容：** 住院用药适宜性场景提示、关注范围参数、报告业务栏目、指定 KB references、真实病历试跑材料；工具权限、文书解析、药品类别和模型路由不写进场景脚本。
- **输入、runtime、数据源和输出 surface：** proposed encounter 字段 → 宿主固定版本 binding → deep_agent 共享 Python tools + skill_kb → 宿主校验 JSON → `general_runs` + 关联 → `/skill-runs/[runId]` 和病历详情原页定位。无新 runtime/worker/service。
- **各输出的判定来源与证据边界：** 分类事实是派生材料；事实最终回读原文，报告来源是本 run 实际交付的片段。临床推断来自 skill + 27B；KB 引用仅核验所引原文真实交付，适用性仍待药师确认。

### 1. 输入和固定权限上下文（proposed）

schema 示例：`{source:'prompt_editor', fields:[{key:'encounter',label:'一次就诊',type:'encounter',required:true},{key:'focus',label:'关注范围',type:'text',required:false}]}`。

请求 `general_input.encounter = {encounter_id, version_id}`，两个 ID 必须显式提供；表单可以先显示默认可读版，但提交前固定该 version，不在运行时追随 latest。这个对象不作为普通文本的输入值，不接受由模型写入的权限字段。禁止同时传入多就诊、病历 PDF 和旧 case_id 来替代所选病历。

启动时服务端加载当前 actor，再用 `patient_record_access.require_reader / encounter / version` 校验上传人隔离、admin 跨上传人权限、版本归属/merge resolve、active 状态和可读页。现有权限 owner 在 `patient_record_access.py:16`、`:21`、`:36`，原页读取校验 artifact hash 在 `:62`。不得复用一次启动时缓存的 is_admin 永久授权。

拟新增 **`encounter_run_bindings`**：`run_id` PK/FK → general_runs；`encounter_id` / `version_id` FK；`context_json` 保存 upload_document_id、file_sha256、parse_run_id、version_revision、page_manifest、structure_id、generation_id、目录身份、caller ID；`created_at`；`(encounter_id,version_id)` 查询索引。绑定在创建 run 的同一事务写入，结果列表由此关联。`inputs_json` 存对应输入快照；关系表固定的内容不因重抽分类信息或 latest 版本改变。无需第二张“点评报告”表。

工具调用和最终发布都重新核验当前 actor/lifecycle/content；generation_id 固定后可用历史 superseded 批次读取（已有 `patient_record_facts_storage.py:292`），不能悄悄混入新批次。旧版作废后历史报告仍可在有病历权限时复看，并标注“引用版本已作废”，新运行拒绝该版。合并展示可跟随现有 encounter resolve，原始绑定和版本不重写。

### 2. 共享 Python 工具（proposed）

单一 server-owned 定义模块拟为 `backend/app/services/tool_runtime/patient_record_tool_catalog.py`。schema、executor、required context、read effect、redaction、display、gateway spec projection都从这里派生；模型只能传问题/分类/关键词/位置/分页参数，不能传任意身份、DSN、文档范围或 endpoint。deep_agent 的 builder和未来 pi gateway适配到同一个授权执行入口。

| 工具 | 复用服务 | 必需改造 |
|---|---|---|
| `patient_record_overview` | `patient_record_tools.py:40`，页面/目录/分类计数 | overview 的 binding_view 当前依赖 session，改成共享 context view；保留计数不代表完整的 notice。 |
| `patient_record_list_records` | `patient_record_tools.py:55`，`facts_storage.list_facts` | 八维字段按固定 generation 返回；没有 published classification 为 unavailable，不得写“无用药/无诊断”。保持 cursor 和质量标记。 |
| `patient_record_search` | `patient_record_tools.py:91` | 只返回候选；原实现故意不把搜索结果当已读证据。 |
| `patient_record_read_original` | `patient_record_tools.py:167`、`:233` | 继续回读授权原文及 continuation；只有成功返回的可引用片段激活 receipt。 |
| `patient_record_qa`（新增 adapter） | `patient_record_sourceqa_service.execute_run`、reading/index、Enhanced | 提问仍只找事实；不在此判断指南。移出 chat accept/history/append_message 前提，复用增强 execute_source_qa，终态写回关联 QA run，再由 outer tool实际交付给模型。 |

现有 `_EXECUTORS` 内核可抽出共享函数；不复制算法、不直接绕过 private 函数的权限。公共 `execute_tool` 当前每次 `chat.start_context`，发布前重校验并 `mark_returned`（`patient_record_tools.py:263`）；新 run adapter保留这三个环节，chat adapter继续走原会话规则。

为复用 QA 状态和 receipt，拟在 **`patient_record_qa_runs` 增加 `general_run_id`**（FK → encounter_run_bindings.run_id），将 binding_id 改可空，增加 CHECK：chat binding_id 与 general_run_id 恰有一个。当前 binding_id 必填且 FK 到 chat（`database_pg.py:3974`），这是需要 schema 变更的直接原因。`patient_record_returned_sources` 继续依赖 qa_run_id（`:3983`），不复制 receipt 表。每次 QA/查阅有独立 qa_run_id，最终报告只准引用关联本 general_run 的实际交付 sources。

拟新增 `patient_record_run_context.py` 作为 chat/run 两种 consumer 的授权/快照适配；不建隐藏 chat session。`sourceqa_index.authorize` 当前对 session_id 和 chat.start_context 有硬依赖（`:26`）；扩展为宿主加载的 run context，继续 `AuthorizationContext(kind='patient_record')` + 严格单文档 requested_scope。不是把 kind 改成 generic skill_run 后放宽到全库。

`source_scope='patient_record'` 的独立索引/检索已经存在（`patient_record_sourceqa_index.py:13`、`:82`，`document_retrieval_gateway.py:2676`）；按文书构造 fragment、附 physical_spans（`patient_record_sourceqa_index.py:65`）。病历与 KB 可以在一次 skill run 中分别调用，但各自授权/证据域独立。Phase-2 增强的 partial/未经独立核验/手写标记必须随 tool envelope 原样传到 outer报告，不得擦掉；当前 result 更新 enhanced 和 notices 的 owner 在 `patient_record_sourceqa_service.py:138`、`:146`。

### 3. 报告与引用校验（proposed，必须在开放运行入口前接通）

建议模型最后输出严格 JSON：`encounter_ref`、`facts[]`、`issues[]`、`gaps[]`。所有药名、诊断、检验值，包括写在推理/摘要里的，都对应 facts条目；问题项只引用 fact IDs，避免自由正文成为事实校验盲点。临床业务字段仅在场景输出契约中定义。

病历事实保存 `dimension / raw_fields / assertion / record_refs[]`；record_ref 用宿主签发 source_ref + literal excerpt或合法 subrange。宿主还原版本、文书、页、unit、physical_spans、hash、质量/手写标记、原页 URL。现有 `valid_subset` 校验 returned、citation_eligible、qa_run/user、范围和 hash（`patient_record_qa_evidence.py:24`），可复用；`validate_citation` 的 chat-start 前置改为 consumer revalidate（`:113`）。

**不能直接引用分类/搜索候选：** 二者 register 未设置 citation_eligible，默认 false（`patient_record_tools.py:77`、`:105`，`patient_record_qa_evidence.py:84`）。必须 `read_original` 获得原文 eligible receipt（`patient_record_tools.py:233`）或使用 Source QA 已读 citation（`patient_record_sourceqa_service.py:79`）。“工具返回了分类字段”不等于“原文验证通过”。

issues 保存“问题点 / 触发条件 / 推理链路 / fact_ids / basis_refs / 建议动作”。KB basis_ref从本run的 `skill_kb` registry解析，保留 exact source identity、页/段及引文；模型不能自己设置 verified。拟复用现有 receipt lookup/projection，增加有范围的 JSON field引用解析，**不把 patient_record 加进 KNOWLEDGE_GROUNDING_SCOPES 当 KB**（当前仅 system_kb/skill_kb/case_and_skill_kb，`knowledge_source_projection_service.py:86`）。

拟由宿主写三种独立状态：

- `record_evidence_status`：原文身份/范围校验结果；无效事实不进入已核实正文，对应项 blocked，保留审计原因。原文仅证明字面来源，人工验收还要核对模型是否读对否定、疑似、单位和时序。
- `basis_status`：`source_verified / unverified / not_found`。source_verified 仅表示实际收到并核验的资料引文；没有来源仍能显示“待核实的问题提示”，不能显示成有权威依据的确定结论。不伪造监管依据。
- `clinical_review_status=pending_pharmacist_review`：本刀所有问题项固定如此；软件 run成功和事实层通过都不改变它。Source QA语义核验只针对已读资料，不能提升为药学适用性认证。

拟增 scoped `patient_record_result_contract.py`，在 deep_agent generic text citation projection **之前**验证 encounter JSON，沿用已返回 KB receipt语义；避免通用 marker替换/警告前缀破坏 JSON。两个外层保存路径都消费同一份 validated result，写既有 `output_object_json`、trace和 warnings；`output` 由验证后的对象生成可读报告，不能把原始未验证草稿作为成功报告先流出。新增报告门禁仅在有宿主 encounter binding时执行，不扩大为全平台新协议。

### 4. 两个入口与挂回（proposed）

主入口在病历详情提供“运行能力”，只列可运行且声明 encounter输入的版本，带当前页面固定version打开/嵌入现有独立 run page；选能力后仍可填关注范围。次入口在 skill run表单使用同一 EncounterSelector，列当前用户有权访问的 encounters和versions。列表复用现有 GET encounters / versions / read-version（`patient_records.py:282`、`:313`、`:327`），服务端不信任 URL query或客户端过滤。

结果保存到 general_runs，并通过 encounter_run_bindings列在病历详情“分析结果”中，显示skill version、病历version、状态/提示和结果链接；失败/partial也有记录，不用“success”冒充完整报告。结果页复用 `/skill-runs/[runId]`，新增病历证据定位；点击转到 `/patient-records/{encounter_id}?version={version_id}&page={page_no}&unit={unit_id}`，当前页面已经消费这些参数（详情 `frontend/src/app/(reviewer)/patient-records/[encounterId]/page.tsx:30`），原页 PNG是已有授权API（`patient_records.py:264`）。文书出处必须有实际页/physical span，不能只给一个不可定位的文书标题。

**权限必须贯通结果入口：** 当前 `/skill-runs` detail按 general_run.user_id检查（`skill_run_router_service.py:1766`），它没有天然继承 uploaded_by。建议病历绑定报告按病历当前读权限显示（上传人 + admin），并对详情、列表、事件、progress、源预览和下载统一加病历资源检查；通用非病历 run保持原权限。主入口和手工伪造run_id都做同样检查。此策略需用户确认，见下节。

### 5. 创建助手知晓与发布（proposed）

当前创作有两条需要一起改的路径：

1. 会话型创作：`_run_skill_turn` 每轮查询 member-safe operation catalog，作为 available_external_operations 注入（`general_authoring_session_service.py:1624`、`:1342`），并用 `set_skill_spec` 的固定 schema。这个 operation catalog是外部连接的业务操作，不可把内部病历工具假装成外部 connection。
2. 兼容的一次性草稿生成：`general_authoring_service.py:300` 调 `general_capability_authoring_v1`，context含 resources；prompt目前限制六种类型（`general_capability_authoring_v1.md:27`）。只改该 prompt不会改变会话型创作的 `_SKILL_SYSTEM_PROMPT`（`general_authoring_session_service.py:1306`）。

最小改造是一个 **宿主生成的通用能力投影**（拟 `runtime_capability_catalog_service.py`）：输入类型、可用 tools、需要哪种 input/context、读/写效果、证据边界、是否可用以及不可用原因。tool定义从共享 Python catalog派生；没有生成、执行或授权能力的条目不能标“可用”。每轮重新读取；只含产品说明和ID，不含患者数据/endpoint/凭据。两条创作路径都注入它，更新 Pydantic schema / set_skill_spec schema / 两处prompt / candidate validator / apply / package import声明校验。

对于“一次就诊 + 指南”，宿主要求 encounter必填、deep_agent/tool_runtime_v1、允许的病历tools + search_skill_kb、evidence_required=true；工具列表只能引用目录内ID。可继续使用已存在的 tool_runtime_tools_json存储声明；apply目前主要覆盖input/output/authoring_meta（`general_authoring_service.py:742`），必须补传并持久化工具声明，不要模型写一个假 bundle文件而宿主未注册。包导入和Studio输出归一化到同一个有效契约。

`/skills/capability-catalog` 当前是临床method治理页（`frontend/src/app/(admin)/skills/capability-catalog/page.tsx:29`，API-CAP）。建议添加通用“输入/工具”区域消费上述投影，保留旧clinical部分，供用户与助手看到同一事实源。拟在 `api/v1/skills.py` 新增只读投影 endpoint（例如 `GET /api/v1/skills/runtime-capability-catalog`）；这是待实现接口，不是已查询到的现有 API。助手直接调用同一 Python projection owner，不通过模型猜测目录；不新建能力注册表、产品注册、创建入口或workflow体系。

**发布前真实病历试跑是Now：** F节已确认。现有 `resolve_publish_readiness` 对 general_flexible直接 general_skip（`publish_readiness.py:42`），不能声称现有门禁自动满足要求。新增只针对encounter skill的试跑检查，覆盖正常publish、listing/import promotion等实际晋升路径；复用 `run_purpose='studio_eval'` / exact skill-version snapshot和既有 `last_dryrun_run_id / dryrun_approved_at` 字段（Q-SCHEMA），但需要改变该路径的字段消费语义，不能混入clinical method_dryrun。

发布资格需 exact skill version + encounter version的真实非mock试跑、报告引用gate通过、人工事实核对记录/批准；两条制作路径相同。试跑成功不代表临床准确，也不替代本刀多样例验收。新增可审计的核对批准元数据放既有authoring_meta/preview JSON，若实现时现有字段生命周期不能保证不可伪造，应回到用户说明具体缺口，不能用模型自报“已验收”。本调查未证明当前发布路径已具备这样的病历审核记录。

### 切片拆分与独立完成条件

下表为拟触碰的主要 owner / 新文件；实现前以其当时HEAD复查。测试是未来执行项，本次一项也未跑。未列生产文件不获得自动修改授权。

| 顺序 | 目标、必要性与不做的后果 | 拟改文件 / 数据变更 | 测试、验证方法 / 真实模型 |
|---|---|---|---|
| **S1 共用病历工具和run上下文** | 让非chat消费者调用现有五类能力，仍受固定版本/权限/returned证据约束；否则只改UI会绕过chat gate或根本无法调用。完成：有/无上下文、本人/他人/admin三组离线工具契约正确。 | 新 `services/patient_record_run_context.py`、`tool_runtime/patient_record_tool_catalog.py`；改 `patient_record_tools.py`、`patient_record_chat.py`、`patient_record_qa_evidence.py`、`patient_record_qa_store.py`、`patient_record_sourceqa_{index,reading,service}.py`、`tool_runtime/{run_tool_context,registry,tool_authority}.py`、`deep_agent_tool_runtime_service.py`；`database_pg.py`：新增encounter_run_bindings、QA run general_run_id / XOR约束。共享工具产生两种spec投影；本刀不改Node或pi host/profile。 | 扩展现有 `test_patient_record_p2m1[_pg].py`、`test_patient_record_sourceqa_trial.py`、`test_tool_runtime_registry_security.py`，新增 run-context / catalog contract。检查过期权限、作废、parse/hash变动、跨用户/跨版本/跨qa_run_ref、搜索/分类候选不可引用、分页continuation、增强警告保留。QA模型用注入fake/replay；**无需真实模型**。 |
| **S2 一次就诊输入及27B锁定** | 让两个创建方式的声明变成宿主资源；文本化不能授权；外循环不锁模型会违反已定路由。完成：标准API请求建run+binding同事务，流式/排队路径都读取相同ctx，模型参数伪造不扩大范围。 | 改 `schemas/skill_runs.py`、`schemas/general_authoring.py`、`skill_run_router_service.py`、`skill_run_service.py`、`general_task_service.py`、`deep_agent_tool_runtime_service.py`、`launch_contract_service.py`（限encounter general launch契约校验）、`skill_service.py`（版本输入声明校验）；前端 `types.ts`声明先扩。既有input_schema_json/inputs_json/options_json保存对象和snapshot；`llm_task_routing`新增病历skill任务行，精确27B，**不改general_task全局路由**。 | 扩 `test_skill_runs_api.py`、routing、`test_patient_record_models.py`；mock resolver断言所有outer/nested/retry/audit调用模型，错路由/缺模型/mock禁止用于真实验收；对象/重复encounter/缺ID/外部version/旧case与输入文件混用拒绝；queue和stream一致。**无需真实模型**。 |
| **S3 报告gate与结构化保存** | 技术上可调用工具不等于事实安全；必须先挡伪造/未实际读取的引用，再开放产品入口。完成：正向重放可保存，负向报告不会成为已核实结果。 | 新 `services/patient_record_result_contract.py`；改 `deep_agent_tool_runtime_service.py` finalize（只encounter分支）、`general_task_service.py`、`skill_run_service.py`（result保存）、`skill_run_router_service.py`（detail/owner投影）、`trace_view_service.py`（实际引用与状态）。复用output_object_json/trace/warnings；**无新表**。 | 新事实receipt/KB receipt混合报告contract，扩流式保存与结果查询tests：invalid/foreign/ref-not-delivered/hash/excerpt/negative/annotation missing、KB不可核实、无KB、JSON损坏、没有facts却写事实、格式失败、保存后重新打开。核验引用身份不冒充语义质量。**无需真实模型**。 |
| **S4 双入口与病历结果挂回** | 让固定就诊由用户选择，结果可回看原页且隔离；否则能力虽有工具但没有产品闭环。 | 改病历详情 `frontend/src/app/(reviewer)/patient-records/[encounterId]/page.tsx`、`UnifiedSkillRunPage.tsx`、`RunResultRenderer.tsx`、`skill-editor/{types,SchemaEditor,FormPreview}.tsx/ts`及`frontend/src/lib/api.ts`；新增 EncounterSelector / 病历引用预览小组件；后端 `patient_records.py`加关联列表，`skill_runs.py`、`skill_run_router_service.py`及实际progress/source/download owner加绑定权限。复用S1表，**无新表/字段**。 | DOM测试主入口预选固定版、次入口typed picker、不声明时不显示、两入口request一致、原页/文书定位、版本更新不切换、失败/partial历史可见；API负向测试列表/detail/events/progress/source/download越权。离线fixture报告做浏览器smoke；**不需要真实模型**。 |
| **S5 助手目录与发布前试跑** | 院内用户能创建同一种skill；只写prompt不能绕过schema/validator；不补publish gate则F未实现。 | 新 `runtime_capability_catalog_service.py`；改 `general_authoring_agent_service.py`、`general_authoring_session_service.py`、`general_authoring_service.py`、`schemas/general_authoring.py`、`llm/prompts/tasks/general_capability_authoring_v1.md`、`local_skill_package_service.py`、`skill_service.py`、`skill_normalizer/{publish_readiness,publish_gate}.py`、`api/v1/skills.py`新增只读catalog投影接口与前端 `/skills/capability-catalog`页面；Studio预览页接EncounterSelector。复用tool_runtime_tools_json、authoring_meta/preview、last_dryrun_run_id/dryrun_approved_at；**无新表**。 | 扩 `test_general_authoring_session.py`、schema/工具contract、package import、publish测试：每轮catalog刷新；声明无ctx工具/未知ID拒绝；两制作路径归一化相同；旧版dryrun/其他skill/无病历/仅mock/仅模型自报通过不能发布。目录/schema验证无需真实模型；**院内27B真实创建并试跑需真实模型，留待授权实施验收**。 |
| **S6 首个场景skill与事实层验收** | 交付当前场景价值，不止交付平台字段。完成：开发包、Studio包均符合输入/tools/evidence/output契约，按下文记录验收结论。 | 创建一个普通deep_agent场景包和事实核对材料，业务提示/KB references；不把PPI或药学词表加入平台，不新建checker。资产具体ID在实现阶段生成，不在本次写入DB。 | 离线先检包/契约；再27B两条制作路径、两个入口、s1/s4/s5报告，负向fixture覆盖安全；原页人工逐项核对。**需要真实模型（本次不执行）**，医院FP8另行同口径复验。 |

S1/S2 可分别离线证明，不对用户开放未接gate的半成品；S3通过后再开放S4。S5/S6不新建服务、不做大规模benchmark。若连续三项动作不能改善“同版事实/出处闭环”，按AGENTS规定回查根因，不继续铺开。

## 缺口与不确定项

- **已确认缺口：** 六类输入枚举没有encounter；通用输入会文本化；RunToolContext没有就诊；病历services/receipt校验需chat session；QA表chat FK必填；ToolSet声明/realm没有病历工具；deep_agent外循环没有病历专用路由；generic JSON result契约未验证事实引用；流式未保存output_object；结果ACL是run发起人而非record uploader；general_flexible发布可general_skip；临床capability治理catalog没有自动注入通用创建会话；pi host/grant仅chat profile。每项均对应上节具体owner，不从“搜不到”推断。
- **尚未验证（unverified）：** 本机HTTP服务运行sha/flags全貌、实际vector index完整/可用、5个开发库旧索引的projection是否匹配当前代码、原件/转录文件可用与内容质量、KB现行效力及院内获准目录、27B完整住院报告的预算与事实质量、院内FP8表现、pi就诊skill端到端、发布批准字段现有生命周期是否足以不可伪造。没有真实model/tool/browser调用，不能宣称任何新路径已通。
- **需要用户决定：** 只有下列影响接线结构的两项；既定runtime/model/chat边界/单就诊场景不重开讨论。指标提议单独放验证方案。

| 决策 | 推荐 | 另一选择及结构影响 |
|---|---|---|
| 报告的权威形态 | **结构化JSON是权威结果，界面由宿主渲染。** 引用校验逐项进行；复用output_object_json，需S3 scoped parser和renderer。 | 仅Markdown：可沿用文字输出，但无法可靠覆盖摘要/推理里的每个药物、诊断、检验，需额外文本claim提取/引用语义解析；不能按本文事实层契约直接验收。会增加模型解析/人工工作。 |
| 挂回报告的读权限 | **继承病历当前读权限（上传人 + admin）。** 同时约束结果各API；管理员分析上传人的病历后，上传人可以看到挂回结果。 | 仅发起人 + admin：更接近现有run ACL；上传人可能看不到管理员为该病历生成的报告。病历列表需按run ACL再次过滤，不能把“病历有分析”当授权。 |

**Now：** S1–S6、病历消费者context、真实试跑发布门、未核实依据标记、事实验收。**Later：** pi迁移/授权、药师临床金标、M4叙述召回修复、扫描/手写提升、需要证据后再评估KB三次搜索/返回长度预算。现有search_skill_kb单run三次（`search_skill_kb_tool.py:35`、`:192`）且通用结果content最多500字（`:610`），完整多药报告可能不足；先用真实场景度量和显式gaps，不先全局扩大。**Not needed：** 新worker/队列/引擎、HIS/外部动作、全平台模型策略、药学专用平台协议、批量与断点、旧代码删除。

## 验证方案

- **单测 / contract test：** 按S1–S5先做注入/replay、权限负例、固定版本、实际返回来源及两保存路径测试；现有病历测试区分chat适配回归与新run适配，不以unit通过冒充原文内容正确。数据库迁移在隔离测试库运行，生产库本次/实施调查阶段均只读。
- **dry-run / smoke：** 技术fixture先验证两入口和源定位；随后允许真实27B时，分别检验开发导入和Studio生成，并对未发布exact版本试跑，人工核对后才发布。第一刀不跑pi；不引用历史Source QA的91%/80%证明新skill质量。
- **通过标准：** 技术安全门全通过，电子样例的事实层达到以下待确认阈值；报告明确临床未审核。当前状态 **READY for plan review / NOT READY for implementation**，原因是接线方案尚待确认，且新路径均未实现。

### 事实层验收协议（proposed，运行前冻结）

#### 固定真实测试记录

README已记录用户确认这些是测试数据（`tasks/patient-record-platform/README.md`“样例病历”及“仓库外存档”）；本次只查version/解析状态，不读取患者正文。s1/s2/s3版本对应既有冻结协议（`evaluation/m4-content-acceptance-protocol.md:9`）；s4/s5标识对应修订记录（`:100`），完整UUID经Q-RECORD-DEV现场核实。

| 样例 / 用途 | 数据库 / version_id | encounter_id | parse_run_id | 本次只读状态 |
|---|---|---|---|---|
| s1，49页，电子页主验收 | pharmacy_review_prp_dev / `4f2d10ca-71a4-4c76-90a3-e3aae6fd8823` | `89114c3d-dfdc-44f8-85e1-cf91d5a6c576` | `f988773d-1848-4b71-bbd0-265e7da952c6` | active，parse success，published pointer存在，index 83 chunks |
| s4，80页，电子页主验收/含手写提示 | 同库 / `9f89575d-cac2-46bf-9f61-7c88a581281e` | `f7a34229-41e9-47e2-940f-983311cc393c` | `740bff4c-0e19-42f1-a07e-7e78a7b58b5e` | active，parse success，published pointer存在，index 128 chunks |
| s5，43页，电子页主验收 | 同库 / `9542cb05-3e08-4009-be48-9bff945c23f6` | `59463571-b047-492c-b0ea-b82e3768d6f9` | `40125e53-6a5a-4ed4-a885-413decf4a2ca` | active，parse success，published pointer存在，index 73 chunks |
| s2，17页，扫描提示辅助验收 | 同库 / `fa25d58b-b212-4fa5-bd70-055359418865` | `385a258f-54e9-4e60-9d75-4014b242968a` | `2ccbb73f-e7b6-4cb4-bd4c-e96e51272b14` | active，parse success，published pointer存在，index 21 chunks |
| s3，119页，扫描/手写辅助验收 | 同库 / `668c8462-31ab-481b-8038-4d56790549b5` | `aab07e27-14aa-4ac0-afd3-6cb459a216f1` | `30eaf24f-0d1b-43b4-ae10-f161bf0ca777` | active，parse success，published pointer存在，index 140 chunks |

Q-RECORD-DEV-PAGES确认页数为49/80/43/17/119，failed/pending/running计数均0；不是全文转录完整性证明。开发库index表只有version/projection/chunk_count/collection_name/created_at，主库已有status等新列（Q-SCHEMA），**开发库schema与当前main不一致**。实施验收前在允许的隔离环境检查升级/文件挂载和projection身份，必要时经实现授权重建；本次不运行DDL、不修索引，也不访问禁止worktree内artifact。

Q-RECORD-DEV-GENERATIONS补查上述五版的当前 generation：均为 published；s1 / s4 / s5 / s2 / s3 分别为 `21da0d0f6f47470fa4af1a37bc0eeeaf`（645条）、`9c665933dfdc4aa486f65691d2170431`（1346条）、`23e68bea164b42e19aa38edf816a5f5d`（467条）、`bd582ce7e4af4b39ba87e18570282cf8`（256条）、`77b8e4d0870c404eaaf4084640572c4d`（1863条）。计数覆盖全部维度，不代表事实准确率或正文召回率；实施时按这些身份冻结并复核，不仅看非空指针。

主库目前另有两版：`f9a81953-1c07-4de8-bbce-78ae9feaecd8`（encounter `662ab911-a778-4791-95cd-c3bfeb8b876d`）、`3ee31eea-2c07-4795-ab39-1b12b2ecb8c2`（encounter `00a594b9-7e1e-45a7-8cc0-e00202f6bbbf`），均active/parse success/index complete，151/128 chunks（Q-RECORD-MAIN）。第二版file hash与s4相同；第一版与五个旧样例的对应为unverified。两版不冒充同一个version，不能混用旧金标。建议先以有冻结样本的dev五版验收；如运行环境必须换库，先登记新版本映射和hash，不临时替换测试对象。

#### 如何核对每个药物、诊断和检验

1. **先冻结清单：** 记录数据库、上述版本/parse/generation/structure/projection/hash、skill version、制作路径、KB选择、模型route/config、page分组和排除项；不因系统漏掉条目就修改金标。已有金标 `~/.yxdp2/prp-phase2-gold/` 的30个Q*.json和原页图现场可列；它们是候选/历史题目资产，不是新报告的完整金标。真实正文、截图、模型回执继续存仓库外存档，repo只存版本与去内容统计。
2. **生成独立事实对照：** 利用已有逐页金标/事实评测材料作为起点，人工看所选版本原PDF，按用药、诊断、检验列原文、文书、页、表行/时间、限定语。开发验收可用强模型辅助穷举候选，但必须单独授权真实调用并人工校核；最终报告不能作为自己的标准答案。
3. **逐条核查已引用事实：** 对报告所有facts及摘要/推理/问题项出现的事实做对齐。用药核药名、真实医嘱/计划/停药/费用来源、剂量单位、途径、频次、起止时间；诊断核名称/类别/否定/疑似/计划；检验核项目、值、单位、采样/报告时间、参考范围、异常方向。不得把费用清单当医嘱，不自动合并跨来源重复条目，不把“未检索到”变成“没有/无需/不存在”。字段缺失如实保留。
4. **来源双重核对：** 自动检查ref属于本general_run关联QA run、确实returned且citation_eligible、固定版parse/hash、字面excerpt/subrange；人工点击每个source，检查原PDF实际页/文书/表行与引用内容一致。文字层/转录一致不代表原页无OCR错误；手写、否定、数值重点看原图。能打开不等于指对位置。
5. **独立核外部依据：** 仅核引文确由本run可读KB工具返回、文档/页/locator对应、引文字面正确；无法核实标unverified或not_found，不能标source_verified。本次不判临床结论合理性、指南现行效力或患者适用性；这些留给药师标注。
6. **小规模真实运行：** 开发侧包在s1/s4/s5每版两次，人工逐项判，取较差一次；Studio由27B重新创建同场景skill，至少在同三版各一次验证不是只会开发包。固定一版从两入口各启动一次，核验请求/绑定/来源一致；模型报告不要求逐字相同。扫描s2/s3至少各一次，只验标注与不把不确定当已核实。非临床安全负例使用fixture，避免为了负例修改真实DB。

#### 数值门槛（提议，待用户决定；不称“点评准确率”）

| 指标 / 分母 | 提议门槛 | 解释 |
|---|---:|---|
| 引用事实存在率：原页支持其名称/断言的已肯定用药、诊断、检验 / 报告所有肯定事实 | **100%**，各维度分别报；不存在/断言相反且无提示为0条 | 直接对应“每个引用事实真实存在”；不能用98%平均掩盖虚构药物或否定读反。 |
| 出处正确率 / 可打开率：指对固定version、文书、页/表行的引用 / 所有record citations | **100% / 100%** | 只有成功加载原页但位置错仍不通过。授权用户能开，越权用户不能开。 |
| 关键字段准确率：剂量/值/单位/时序/限定语 / 报告引用的非空关键字段 | **100%** | 不猜空字段；错单位/时间可能改变判断，应修正或降级待核对，不能当已核实。 |
| 电子页事实召回：报告事实清单覆盖的金标项目 / 冻结关注范围内的药物、诊断、检验金标 | 建议 **≥95%**，每版每维度单列 | 防止只引一条就取得100%存在率。是事实清单覆盖，不是临床风险漏报率；scope未冻结时分母无效。 |
| 非关键字段准确率 / 被引用的非关键字段 | 建议 **≥98%** | 与既有电子页质量口径保持可比较；不给关键错误豁免。 |
| 未实际交付来源/跨版本/跨用户引用通过gate | **0条** | 确定性负例100%阻断；无来源依据标verified为0条。 |
| 扫描与手写不确定内容提示保留 / 所有此类来源 | **100%**；错误却无提示为0条 | 扫描召回/字段准确率单独报告，不作为电子页门槛；不得把扫描分组漏算成电子版。 |
| 发布资格及模型route | mock/其他版/未核对试跑获准发布 **0次**；病历真实模型调用27B **100%** | API success、code完成、source_qa独立核验均不能替代人工事实审核。 |

统计同时报“所有事实”“已核实事实”“待核对/blocked事实”“未完成/gaps”，不靠把错事实全部降级来提高precision；若全部blocked/无facts，存在率分母为0、标N/A，不能判通过。三份样本代表性有限；无药师标注时临床结论precision/recall为 **N/A**。延迟/调用数仅记录，不立大规模性能验收，也不先改变retrieval预算。

#### 审核回执格式

每行：`sample / DB / encounter_id / version_id / parse_run_id / generation_id / skill_version_id / authoring_path / entry / run_id / qa_run_id / fact_id / dimension / report_raw_fields / source_ref / tool_call_id / document_id / page / unit_or_row / excerpt_hash / returned_and_eligible / original_page_check / assertion_check / field_differences / notice_preserved / basis_source_status / fact_verdict / reviewer / reviewed_at`。正文/原页证据留仓库外，文档只留ID、统计、去内容失败原因。

事实verdict：`supported / incorrect / missing / unverified / blocked`；临床栏目固定`未验收，待药师标注`。汇总按样本×维度×页类型×制作路径报告分子/分母、较差重复运行、漏项/错误类别/阻断项，不只给一个总百分比。机器gate、原页人工核对、浏览器定位、真实model执行四种证据分开签字；用户抽查所有错误/未核实项和一定数量通过项。最终给出 **READY / NOT READY（仅事实层）**，不写临床“APPROVE”。

---

## 调查命令、API 与只读查询

以下记录实际调查使用的命令族、owner读取范围和SQL；没有列入任何启动、DDL、INSERT、索引构建、模型请求或测试执行命令。读代码用`rg`定位后`nl -ba ... | sed -n '<范围>p'`读取，下列owner均现场打开过；重复读取范围合并列出。

### Git / 约束 / 文档

```sh
git status --short
git branch --show-current
git rev-parse HEAD
git rev-parse origin/main
git log -8 --oneline
git diff --stat
shasum -a 256 tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md tasks/patient-record-platform/prompts/phase3-slice1-wiring-plan.prompt.md
sed -n '/## Decision and Execution Standard (Required)/,/### Skill Authoring/p' AGENTS.md
cat docs/skill-authoring/SKILL_CREATION_PROTOCOL.md
cat docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md
cat tasks/patient-record-platform/README.md
cat tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md
sed -n '1,140p' 00_READ_FIRST_FOR_CODER_CLAUDE.md
sed -n '1,100p' METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md
rg -n 'Evidence enforcement|RuntimeAdapter|input_schema|field_type' CLAUDE.md backend/app/schemas/skills.py backend/app/services/launch_contract_service.py
rg -n 'patient-record|patient_record|phase3|SKILL_CREATION_PROTOCOL|587' /Users/ryan/.codex/memories/MEMORY.md
nl -ba /Users/ryan/.codex/memories/MEMORY.md | sed -n '1,26p'
```

记忆只用于提醒“未发布分类信息不等于原件无事实”，现场重新读取了current/summary/gate，不把旧版本故障当当前结论。既有dirty决策记录SHA256 `c755a3fbfa85bf414c21a8e754fb206995ee5cb5a704bbf0966ae7b111530718`，提示词 `e1dc7e8693c7031b777f177f20e094fffea4d6117cc87a0769bca7f66cf82a2e`。

### 代码发现 / owner读取

实际发现命令包括：

```sh
rg --files backend/app agent-runtime frontend/src | rg '(tool_gateway|gateway|capability_catalog|operation_catalog|patient_record|tool_runtime|skill-run|RecordFacts)'
rg --files backend/app | rg '(general.*author|capability.*author|operation.*catalog|capability.*catalog|agent.*tool.*catalog|agent.*default.*tool|internal.*agent)'
rg --files backend/app/services | rg '(publish|readiness)'
rg --files backend/app | rg '(ppi|prescription|rule)'
rg --files backend/tests | rg '(patient_record|tool_runtime|general_authoring|skill_run|agent_default_tool|agent_gateway|agent_runtime_async)'
rg --files frontend/src/app | rg 'patient-record'
rg --files /Users/ryan/.yxdp2/prp-phase2-gold /Users/ryan/.yxdp2/prp-repo-archive/fixtures | rg '(manifest|sample|snapshot|gold|versions)'
rg -n 'version_id|s1|s4|s5' tasks/patient-record-platform/evidence/p2-sourceqa-final2 tasks/patient-record-platform/evaluation --glob '*.md' --glob '*.json' --glob '*.py'
```

读取与定向rg的owner/范围（路径前缀`backend/app/`，前端和文档写全）：

- schemas：skills 60–96、general_authoring 1–195、skill_runs 1–76；services/launch_contract_service的enum、infer、normalize、validate定位。
- services/tool_runtime：registry 1–230、233–368，run_tool_context 1–87，tool_authority 1–104；search_skill_kb_tool 1–125、180–270、395–451、606–629；kb_citation_audit 1–135；evidence_tokens 1–125；evidence_contract 39–100及validator/mint定向rg。
- services/deep_agent_tool_runtime_service：2248–2308、2350–2547、2556–2610、3598–3628、4118–4277、4490–4548、5167–5202、5338–5369及model/tool/finalize定向rg。
- services/general_task_service：416–456、1965–1983、2040–2050、2531–2567、4086–4129、4748–4785、4870–4915；services/skill_run_service：498–539、748–836、1071–1153；skill_run_router_service：228–237、364–426、800–856、1745–1785；services/skill_service：3393–3412及publish/input/tool_runtime定位。
- 病历services：patient_record_tools 1–289，patient_record_access 1–150，patient_record_chat 1–198，patient_record_qa_evidence 1–180，patient_record_facts_storage 63–88、270–326，patient_record_fact_schema 1–95，patient_record_sourceqa_index 1–148，patient_record_sourceqa_reading 23–65，patient_record_sourceqa_service 24–179，patient_record_qa_store 23–58、155–164，patient_record_qa_service 1–95，patient_record_structure_storage 211–250；document_retrieval_gateway / sourceqa_enhanced / reading等auth/function定向rg。
- Pi：services/agent_tool_gateway_service 1–290、319–397，agent_runtime_async_tool_service 1–106、116–180，agent_default_tool_spec_service 387–418、490–538，agent_default_tool_executor_service 100–167、445–487，agent_capability_grant_service的resource/verify定向rg，agent_runtime_phase6_host_service 391–412；api/internal/agent_runtime 50–87、220–285；agent-runtime/src/providers/yxdp-python-tool-gateway.ts 1–260、558–574、968–1045及tools/grants定向rg。
- 创作：general_authoring_agent_service 65–170、general_authoring_session_service 480–535、1271–1390、1545–1572、1610–1648；general_authoring_service 276–313、702–777；llm/prompts/tasks/general_capability_authoring_v1.md 1–40；local_skill_package_service 672–691；skill_package_service 1–45及list定位。
- 能力来源：skill_normalizer/product_registry_v1 9–70、registry 117–146、capability_catalog 64–117及catalog函数定位、publish_gate 391–430、749–831、publish_readiness 1–107；skill_authoring_service 15–40、95–113、146–173；kb_service的binding/selectable函数定位，api/v1/kb的binding routes；api/v1/patient_records的routes及718–745；core/database_pg 3963–3990及general_runs/schema定位。
- 规则可选：skills_runtime/prescription_review_engine/engine 1297–1316、1680–1721；data/ppi_duplicate_medication.yaml 1–48、ppi_dosage.yaml 1–75；dimensions及clinical_method_bundle_service定向rg。
- 前端：`frontend/src/components/skill-editor/types.ts` 1–90、SchemaEditor 29–42；StructuredInputBar 1–43；UnifiedSkillRunPage 169–221、schema/tools/submit/renderer定位及2130–2190；RunResultRenderer / RecordWorkspace / RecordFacts与相关DOM tests定位；`frontend/src/app/(admin)/skills/capability-catalog/page.tsx` 1–85；`frontend/src/app/(reviewer)/patient-records/[encounterId]/page.tsx` 1–90；`evaluation/m4-content-acceptance-protocol.md` 1–19和样本修订。

**DIR-ASSET**：用Python标准库Path.iterdir列上述3个package/template目录的子目录名；另用rg --files定位，未运行包脚本。定向rg使用的主题词为 `input_schema|tool_runtime_v1|capability_catalog|operation_catalog|evidence_required`、`AuthorizationContext|source_scope|patient_record`、`model_override|output_object_json|inputs_json|general_runs`、`source_ref|returned|citation_eligible`、`duplicate|max_dose|daily_dose`、`has_published|facts|original|documents`。

### 实际只读 GET

通过curl（status only）和Python `urllib.request.urlopen`读取，JSON投影只保留目录metadata和计数，未附凭据。

| ID | API | 本次结果 |
|---|---|---|
| API-PRODUCT | GET http://127.0.0.1:8000/api/v1/skill-platform/products | 200；11项，clinical_case/clinical_table_batch/clinical_prescription_json产品。 |
| API-METHOD | GET /api/v1/skill-normalize/method-types | 200；13项，含medication、followup、planned/draft等，未用状态代替runtime证据。 |
| API-CAP | GET /api/v1/skill-normalize/capabilities | 200；23项临床step，从parse_pdf到finalize_run。 |
| API-SKILL | GET /api/v1/skills | 200；3815项，两库存样例均deep_agent；SQL全表3816，不强行把两种过滤口径当同一计数。 |
| API-PACK | GET /api/v1/skills/packages | 200；30项。 |

```sh
curl --max-time 10 -s -o /dev/null -w 'products HTTP %{http_code}\n' http://127.0.0.1:8000/api/v1/skill-platform/products
curl --max-time 10 -s -o /dev/null -w 'capabilities HTTP %{http_code}\n' http://127.0.0.1:8000/api/v1/skill-normalize/capabilities
```

### SQL（每条均使用同一只读连接方式）

```sh
command -v psql
ls /opt/homebrew/opt/postgresql@16/bin/psql /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
PGOPTIONS='-c default_transaction_read_only=on' psql -X -w -U postgres -d <下列数据库> -P pager=off -c '<下列 SELECT>'
```

**Q-DB / Q-SCHEMA**，postgres / 主库 / dev库：

```sql
SELECT datname FROM pg_database WHERE datname LIKE 'pharmacy_review%';
SELECT table_name,string_agg(column_name,',' ORDER BY ordinal_position)
FROM information_schema.columns
WHERE table_schema='public' AND
 (table_name IN ('skills','skill_versions','skill_packages','kb_documents',
 'rule_collections','rule_assets','general_runs','general_run_events',
 'encounters','encounter_versions','encounter_fact_generations','encounter_facts',
 'patient_record_structures','patient_record_qa_runs','patient_record_qa_sources',
 'chat_sessions','skill_kb_bindings','kb_doc_versions','retrieval_chunks',
 'documents','document_parse_runs')
 OR table_name LIKE '%binding%' OR table_name LIKE '%patient_record%')
GROUP BY table_name ORDER BY table_name;
SELECT table_name,string_agg(column_name,',' ORDER BY ordinal_position)
FROM information_schema.columns WHERE table_name IN
 ('llm_model_registry','llm_task_routing','llm_provider','document_parse_pages')
GROUP BY table_name;
-- dev库
SELECT table_name,string_agg(column_name,',' ORDER BY ordinal_position)
FROM information_schema.columns WHERE table_name IN
 ('document_page_transcripts','patient_record_sourceqa_indexes') GROUP BY table_name;
```

**Q-SKILL / Q-PACK / Q-BIND**，pharmacy_review：

```sql
SELECT s.skill_id,s.skill_name,s.skill_kind,v.skill_version_id,v.is_published,
 v.runtime_mode,v.runtime_adapter,v.execution_protocol,v.input_schema_json,
 v.output_schema_json::jsonb->'result_contract' AS result_contract,
 v.skill_config_json::jsonb->'evidence_required' AS evidence_required,
 v.authoring_meta_json::jsonb->'evidence_required' AS authoring_evidence_required,
 v.tool_runtime_tools_json
FROM skills s LEFT JOIN skill_versions v USING(skill_id)
WHERE s.skill_name IN ('PPI-Single Agentic点评','病历质控new')
ORDER BY s.skill_name,v.created_at DESC;
SELECT count(*) FROM skills;
SELECT count(*) AS packages FROM skill_packages;
SELECT s.skill_name,p.compatibility_status,count(*)
FROM skill_packages p JOIN skills s ON s.skill_id=p.materialized_skill_id
WHERE s.skill_name IN ('PPI-Single Agentic点评','病历质控new')
GROUP BY s.skill_name,p.compatibility_status;
SELECT s.skill_name,k.doc_title,count(*) AS enabled_bindings
FROM skill_kb_bindings b JOIN skills s USING(skill_id)
JOIN kb_documents k USING(doc_id)
WHERE b.enabled IS TRUE AND s.skill_name IN ('PPI-Single Agentic点评','病历质控new')
GROUP BY s.skill_name,k.doc_title ORDER BY s.skill_name,k.doc_title;
```

**Q-KB**，pharmacy_review，未查询正文：

```sql
SELECT doc_title,count(*) AS documents FROM kb_documents
GROUP BY doc_title ORDER BY doc_title;
SELECT count(*) FROM kb_documents;
SELECT k.doc_title,count(DISTINCT k.doc_id) AS documents,
 count(DISTINCT b.binding_id) AS bindings,
 count(DISTINCT c.chunk_id) FILTER(WHERE c.is_citable AND c.is_searchable)
 AS searchable_citable_chunks
FROM kb_documents k
LEFT JOIN skill_kb_bindings b ON b.doc_id=k.doc_id AND b.enabled IS TRUE
LEFT JOIN retrieval_chunks c ON c.doc_id=k.doc_id AND c.source_scope='kb'
GROUP BY k.doc_title ORDER BY k.doc_title;
SELECT source_scope,count(*) FROM retrieval_chunks GROUP BY source_scope;
-- 主库scope计数：case 8 / kb 10355 / patient_record 279。
```

**Q-RULE**，pharmacy_review，只查库存metadata：

```sql
SELECT collection_name,status,count(*) AS collections FROM rule_collections
GROUP BY collection_name,status ORDER BY collection_name;
SELECT status,capability_type,count(*) AS rules FROM rule_assets
GROUP BY status,capability_type ORDER BY status,capability_type;
SELECT r.rule_name,r.status,c.collection_name,count(*)
FROM rule_assets r JOIN rule_collections c USING(collection_id)
WHERE r.capability_type='medication_analysis'
GROUP BY r.rule_name,r.status,c.collection_name ORDER BY c.collection_name,r.rule_name;
```

**Q-RECORD-MAIN / Q-RECORD-DEV**：

```sql
SELECT v.version_id,v.encounter_id,v.file_sha256,v.status,v.parse_run_id,
 v.current_fact_generation_id,p.parse_status,s.status AS structure_status,s.error_code,
 i.status AS sourceqa_status,i.chunk_count
FROM encounter_versions v
LEFT JOIN document_parse_runs p ON p.parse_run_id=v.parse_run_id
LEFT JOIN patient_record_structures s ON s.version_id=v.version_id AND s.parse_run_id=v.parse_run_id
LEFT JOIN patient_record_sourceqa_indexes i ON i.version_id=v.version_id
ORDER BY v.created_at;
-- pharmacy_review_prp_dev运行同一query但去掉i.status（现场schema没有该列）。
-- 一个version可有多个structure历史行；superseded的历史报错不等于当前structure失败。
```

**Q-RECORD-DEV-PAGES**，pharmacy_review_prp_dev：

```sql
SELECT v.version_id,v.encounter_id,v.parse_run_id,v.current_fact_generation_id,v.status,
 count(p.page_no) AS pages,
 count(p.page_no) FILTER(WHERE p.status IN ('failed','pending','running')) AS not_success,
 (SELECT count(*) FROM patient_record_sourceqa_indexes i WHERE i.version_id=v.version_id) AS indexes
FROM encounter_versions v LEFT JOIN document_parse_pages p USING(parse_run_id)
WHERE v.version_id IN
 ('4f2d10ca-71a4-4c76-90a3-e3aae6fd8823','fa25d58b-b212-4fa5-bd70-055359418865',
 '668c8462-31ab-481b-8038-4d56790549b5','9f89575d-cac2-46bf-9f61-7c88a581281e',
 '9542cb05-3e08-4009-be48-9bff945c23f6')
GROUP BY v.version_id ORDER BY v.version_id;
```

**Q-RECORD-DEV-GENERATIONS**，pharmacy_review_prp_dev，仅状态/ID/计数：

```sql
SELECT v.version_id,g.generation_id,g.status,count(f.occurrence_id) AS facts
FROM encounter_versions v
LEFT JOIN encounter_fact_generations g ON g.generation_id=v.current_fact_generation_id
LEFT JOIN encounter_facts f ON f.generation_id=g.generation_id
WHERE v.version_id IN
 ('4f2d10ca-71a4-4c76-90a3-e3aae6fd8823','fa25d58b-b212-4fa5-bd70-055359418865',
 '668c8462-31ab-481b-8038-4d56790549b5','9f89575d-cac2-46bf-9f61-7c88a581281e',
 '9542cb05-3e08-4009-be48-9bff945c23f6')
GROUP BY v.version_id,g.generation_id,g.status ORDER BY v.version_id;
```

**Q-MODEL**，pharmacy_review，只查名称/状态/任务，不查询api_base/api_key等字段：

```sql
SELECT model_name,status,count(*) FROM llm_model_registry
WHERE model_name='qwen3.8-27b' OR lower(model_name) LIKE '%minimax%'
GROUP BY model_name,status;
SELECT task_name,model_name FROM llm_task_routing t
JOIN llm_model_registry m USING(model_id)
WHERE task_name LIKE 'patient_record%' OR task_name LIKE 'general_capability_authoring%'
ORDER BY task_name;
SELECT count(*) AS banned_provider_names FROM llm_provider
WHERE lower(provider_name) LIKE '%minimax%';
```

调查失败和修正也计入：首次psql未指定-U，socket默认role ryan不存在，改-U postgres后只读连接成功；JSON列实际为text，`->`查询改显式`::jsonb`；bindings.enabled为boolean，`=1`改`IS TRUE`；多表`USING(version_id)`重名改显式ON；dev i.status不存在，读schema后删该投影。部分猜测owner路径/通配符不存在（general_run_service、skill_capability、general_capability服务族、clinical_prescription_runtime、clinical_rules、general_agent_runtime_tools/llm_service、database_patient_record、skill_normalize.py、method package manifest.json、frontend非分组patient-records/prompt-editor），改用rg --files找实际owner；这些失败不作为“能力不存在”的依据。

交付文档校验还使用 `wc -l`、文档定向 `rg -n`、`git diff --name-only`、`git diff --check -- tasks/patient-record-platform` 和 Python 标准库 Path/re 的只读引用检查：显式 file:line 引用的路径可唯一解析、行号未越界，Markdown fence 成对、无尾随空格。这只验证文档结构及引用可定位，不是生产代码测试或新路径运行验收。最终复查上述两份既有dirty文件hash保持不变，git status仅新增本文。

本文待确认：是否确认以上推荐接线、结构化报告和结果继承病历权限的选择，以及事实层阈值提议？按协议第4步，确认前不进入步骤5；本任务到方案交付即止。
