# 统一能力清单：核实与补全 v1

日期：2026-10-04。目标只有一个：让创建助手、能力目录页和创建/保存校验对“平台可以选什么”使用同一身份、同一说明、同一裁决。完成条件是覆盖本次库存来源及当前新增积木，回答骨架七个补全问题，列齐 32 项建议，并给出可逐片实施的接线和验收办法。

本稿是待确认的实施方案，**没有实施授权**。范围以 `catalog-unify-plan.md` 为准：不改运行引擎、不删旧实现、不改运行授权、不归档 skill、不新增数据库表。业务卡片/需求卡、workflow V2 材料节点、Pi 迁移均留 Later。

## 1. 核实口径与决策 N 的落点

本次现场分支为 `docs/catalog-unify-plan`，HEAD 为 `3f40d2d534e86c4499005ac5c5fa703a38dc9c33`，与用户指定基线一致。开始时已有骨架、提示词和日志三个未跟踪文件；均保留。本稿只新增指定文档。没有读取 `.env`、凭据，没有数据库查询、模型调用、测试运行、提交或其他 worktree 操作。

原始原因链已核实：Skill 创建拿病历工具投影，Workflow 创建拿节点/资源/外部操作目录，开发页主要拿旧临床能力链，保存又走声明归一与各自校验。因此应统一“发现与选择”的数据，保留实现和安全检查的实际 owner。

| 决策 N | 本工作怎么落实 | 依据或当前代码边界 |
|---|---|---|
| N-1 一份清单、七类、入清单要求 | 一个生成入口；统一身份、说明、I/O、来源边界、验收指针；缺验收标试用/不可选，不冒充已验收 | 决策文件:261；runtime_capability_catalog_service.py:54-123 |
| N-2 skill/workflow 共用 | 一个条目可以有多个运行绑定；共同来源不代表两个绑定能力已等价 | 决策文件:262；general_workflow_v2_registry.py:776-868；material_blocks/registry.py:56-100 |
| N-3 系统备材料，模型只判断 | 登记现有预算、依赖和判断指引，不扩建新运行协议 | 决策文件:263；material_blocks/templates.py:11-17,47-59 |
| N-4 部署自动带指引 | 文案与规则在代码部署包；每轮注入；开发文档不是院内读取源 | 决策文件:264；general_authoring_session_service.py:1396,1679,1940-1942 |
| N-5 大白话 | 四段文案人工抽查；技术身份只放详情 | 决策文件:265；material_blocks/registry.py:22-25,47-49 |
| N-6 业务入口 | 本骨架明确留 Later；只保留样板参数、需求材料角色的结构能力 | 决策文件:266；骨架“Later”；当前模板输入固定，templates.py:18-23,113-115 |
| N-7 自由组合 | 目录给出谁可选；普通用户从已验收样板开始；不在本片重写运行权限 | 决策文件:267；templates.py:94-100 已有材料试用限制，未覆盖所有通用创作 |
| N-8 对象/资料角色 | schema 可描述对象、补充资料、参考资料；不得声称当前固定病历样板已支持全部角色 | 决策文件:268；templates.py:113-115 拒绝额外输入字段 |
| N-9 100 题 | 本片检查目录越界/淘汰能力/缺口；完整选卡和六栏评分留 N-6 实现后 | 决策文件:269；acceptance/ACCEPTANCE-SET.md:5,11-23 |
| N-10 去留 | 导入库存建议并等待裁决；淘汰只隐藏目录；旧代码、数据、已有运行均不删除 | 决策文件:270；inventory/INVENTORY.md:97-104 |
| N-11 确认后实施 | 本稿交用户确认；只安排既定目录统一片，不重开第一刀 | 决策文件:271；AGENTS.md:21-30 |

表内未写完整路径的 backend 服务默认在 `backend/app/services/`，`schemas/`、`api/v1/`、`graph/`、`skills_runtime/` 均相对 `backend/app/`，带 `services/` 的路径也相对 `backend/app/`；前端组件路径相对 `frontend/src/components/`，页面路径相对 `frontend/src/app/`；决策文件是 `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`。后续表尽量写完整路径。

## 2. 全部来源、数量、读者与七类映射

“来源”按库存的逻辑目录口径计，不按接口别名再算。53 个来源全部列出；10 个 tool 子目录是 27 个工具的组成，不能加到独立工具总数上。另列当前材料/计算定义、样板定义，以及补查到的作者原型导出来源。它们不改变原库存 828 条裁决分母。

静态数量用本 worktree 的源码 AST、JSON 和资产文件存在性核对，未执行模块或导入配置。数据库数量保留 **2026-10-03 库存快照**，不是今日 live 数；四个库存计为 0 的动态投影是“未按 actor 盘点”，不是“现有 0 项”。证据：`inventory/INVENTORY.md:15,20-29,79-94`。库存表中 owner 行号有漂移，下面已换成当前锚点。

表末的七类是本稿建议映射，不是声称原代码已经使用此枚举。类别按主职责映射，跨类来源在生成时逐项落唯一主类。入口、模型、reset 依赖、测试夹具是关联/支撑资料，保留其登记不等于对用户开放为业务积木。旧条目即便能分类，淘汰裁决仍优先。

| 来源 ID / 名称 | 库存数 → 本次核实数与单位 | 实现 owner（当前 file:line） | 当前读者及证据（页面路径均在 frontend/src/） | 七类落点 / 目录处理 |
|---|---|---|---|---|
| runtime_authoring / Skill Studio 可用运行能力投影 | 14 → 24 个投影项：7 输入 + 7 工具 + 8 积木 + 2 样板；member 只返回 22 项（无试用样板） | `backend/app/services/runtime_capability_catalog_service.py:54-123` | 创建每轮 general_authoring_service.py:300-331、general_authoring_session_service.py:1660-1679；页面 RuntimeCapabilityCatalogSection.tsx:11-23；校验本 owner:126-145 | 输入类型 / 材料获取 / 知识 / 计算 / 判断 |
| workflow_v2 / Workflow V2 节点闭集 | 13 → 13 | `backend/app/services/general_workflow_v2_registry.py:252` | 创建 general_authoring_session_service.py:1940；API general_authoring.py:264-276；校验 general_workflow_v2_service.py:510；运行 general_workflow_v2_runtime.py:451-452 | 输入类型 / 材料获取 / 知识 / 判断 / 计算 / 输出形式 |
| clinical_steps / 临床方法能力链 | 23 → 23 | `backend/app/services/skill_normalizer/capability_catalog.py:65-258` | API api/v1/skill_normalizer.py:208；校验 services/skill_normalizer/pipeline.py:675；页面 skills/capability-catalog/page.tsx:88 | 材料获取 / 计算 / 知识 / 判断 / 底线保证 / 输出形式 |
| pipeline_contracts / 临床 pipeline block 契约 | 29 → 29 | `backend/app/skills_runtime/pipeline_contracts.py:23-253` | 查询/校验本 owner:253-257；执行注册 skills_runtime/pipeline_runner.py:359 | 材料获取 / 计算 / 知识 / 底线保证 / 判断 / 输出形式 |
| method_types / 临床方法类型/变体注册表 | 13 → 13 | `backend/app/services/skill_normalizer/registry.py:84-312` | API api/v1/skill_normalizer.py:184；本 owner:453（get_registry_entry） | 判断 |
| products / 产品创建注册表 | 11 → 11 | `backend/app/services/skill_normalizer/product_registry_v1.py:9-215` | API api/v1/skill_platform.py:115；创建 services/skill_normalizer/product_intent_resolver.py:53 | 判断 |
| tool_runtime / 工具 authority / schema / executor 集合 | 27 → 27（10 子目录并集；按 flag/profile 装配） | `backend/app/services/tool_runtime/registry.py:16` | 装配 deep_agent_tool_runtime_service.py:2333-2524；分发本 owner:236-261、292；Pi 共享投影 agent_default_tool_spec_service.py:401-412 | 输出形式 / 知识 / 材料获取 / 判断 / 计算 / 底线保证 |
| gateway / Pi 网关工具规格与 legacy domain dispatch | 19（库存跨 profile 并集；不是默认集每次返回 19） | `backend/app/services/agent_default_tool_spec_service.py:490` | 本 owner:499-522 按 profile 选 schema；网关 agent_tool_gateway_service.py:548-550（实验 profile） | 材料获取 / 输出形式 / 计算 / 判断 / 知识 |
| workflow_v1_general / general_workflow_v1 节点 | 6 → 6 | `backend/app/services/general_workflow_service.py:11` | 旧校验本 owner:200；旧执行 general_task_service.py:1828（general_workflow_v1 分支） | 输入类型 / 知识 / 判断 / 输出形式 |
| workflow_v1_legacy / workflow_v1 节点 | 4 → 4 | `backend/app/services/workflow_service.py:12-30` | 旧保存/发布校验 skill_service.py:3036-3038,3404-3408 | 输入类型 / 输出形式 / 判断 |
| frontend_navigation / 产品页面/权限/导航注册表 | 75 → 75 | `frontend/src/lib/product-capability-registry.json:1` | frontend/src/lib/product-capabilities.ts:1,65-66；导航/路由权限仍使用这个页面登记，不是工具发现 | 输出形式（入口关联；不作积木） |
| policy_references / 前后端权限审计引用目录 | 14 → 14 | `backend/app/security/product_capability_policy_catalog.py:8` | backend/tests/unit/test_product_capability_policy_mapping.py:7,24,31；审计引用，不当作生产授权器 | 底线保证（支撑；不作积木） |
| authoring_checkpoint / 历史开发侧能力 checkpoint | 14 → 14 | `docs/skill-authoring/CAPABILITIES.md:39` | docs/skill-authoring/CAPABILITIES.md:39（开发侧文档快照）；院内上下文另见 general_authoring_session_service.py:1396 | 计算 / 知识 / 底线保证 / 材料获取 |
| runtime_declarations / runtime mode / adapter / protocol allowlist | 17 → 17：3 runtime_mode + 12 adapter + 2 protocol | `backend/app/schemas/skills.py:61-62`；`backend/app/services/skill_service.py:470-483` | schema schemas/skills.py:91-92；归一/分类 skill_service.py:788-804；运行 general_task_service.py:1804,1884 | 底线保证 |
| authoring_presets / 事实/报告/章节 preset 文件资产 | 38 → 38 个 JSON 文件（含 manifest） | `backend/app/services/skill_authoring_service.py:10-12,52-113` | 创建 skill_authoring_service.py:180-183；api/v1/chart_studio.py:299-303；bootstrap.py:1290-1298 | 计算 / 输出形式 |
| qc_rule_library / QC YAML 规则/兼容目录 | 66 → 66：6 YAML 文件/映射 + 60 规则条目；非 66 执行器 | `backend/app/services/skill_normalizer/chart_qc_catalog_library.py:12-32,56-111` | api/v1/chart_studio.py:441-443；skill_service.py:1351-1353；本 owner:108（rules 投影） | 知识 |
| repo_packages / repo method package 资产 | 6 → 6 个资产入口文件，均存在 | `backend/app/chart_platform/method_packages/chart_qc_0514_v1/skill.pkg.json:1（其余 5 个精确 owner 见 inventory/capabilities.csv:326-330）`；`backend/app/services/local_skill_package_service.py:388-447` | local_skill_package_service.py:388-447（包转版本）；不是 material_blocks 模板注册 | 判断 |
| repo_templates / repo authoring template 资产 | 9 → 9 个资产入口文件，均存在 | `backend/app/services/skill_package_service.py:280-287`；`backend/app/services/local_skill_package_service.py:292-298` | local_skill_package_service.py:292-298（声明校验）；bootstrap.py:668,822（固定模板路径） | 判断 |
| workflow_resources / V2 可引用 skill/知识资源投影 | 库存记 0；当前数量依 actor/DB/flag，未现场枚举（不能按 0 处理） | `backend/app/services/general_workflow_v2_studio_projection.py:58` | 本 owner:76-113 读文档/集合/skill；前端 GeneralWorkflowV2EditorPage.tsx:144；AuthoringCollectionPicker.tsx:45 | 知识 / 判断（资源实例） |
| capability_library / 能力库 skill/workflow 资产投影 | 库存记 0；当前数量依 actor/DB/flag，未现场枚举（不能按 0 处理） | `backend/app/services/capability_library_service.py:358` | api/v1/capability_library.py:39；本 owner:358（用户能力资产列表） | 判断（skill 资产投影） |
| agent_catalog / Agent 产品资产投影 | 库存记 0；当前数量依 actor/DB/flag，未现场枚举（不能按 0 处理） | `backend/app/services/agent_catalog_service.py:121` | api/v1/agents.py:44；agent_catalog_service.py:121（skill 曝光列表） | 判断（skill 资产投影） |
| agent_exposure / Agent 曝光诊断投影 | 库存记 0；当前数量依 actor/DB/flag，未现场枚举（不能按 0 处理） | `backend/app/services/agent_exposure_service.py:259` | api/v1/agent_admin.py:59；本 owner:259（诊断列表） | 底线保证（曝光诊断，不作积木） |
| external_operations / 外部连接操作目录 | 7（数据库快照；当前未复查） | `backend/app/services/managed_external_connection_service.py:1048` | 创建 general_authoring_session_service.py:1660,1942；校验同文件:457,643；API general_authoring.py:293 | 输出形式 / 材料获取 |
| live_rules / 数据库规则集合/规则资产 | 109：7 集合 + 102 规则（数据库快照；当前未复查） | `backend/app/services/rule_asset_service.py:334` | api/v1/rule_assets.py:110；本 owner:364,386（集合展开规则） | 知识 |
| db_packages / 数据库 package 注册资产 | 35（数据库快照；当前未复查） | `backend/app/services/skill_package_service.py:176-210` | api/v1/skills.py:584；本 owner:191-209（资产与可见 owner 过滤） | 判断 |
| legacy_chat_tools / 旧 Chat 工具目录 | 4 → 4 | `backend/app/llm/chat_tools.py:50` | 本 owner:38（角色门禁）、50（schema）、351（list_skills executor）；旧 Chat 专用投影 | 知识 / 材料获取 / 判断 / 计算 |
| qc_checkers / QC 确定性 checker 注册表 | 3 → 3 | `backend/app/qc_rules/checkers/__init__.py:306` | qc_rules/loader.py:242（get_checker）；本 owner:346-350 | 判断 |
| clinical_blueprints / 临床 artifact blueprint 注册表 | 4 → 4 | `backend/app/skill_runtime/blueprints/__init__.py:10` | api/v1/skills_from_blueprint.py:374,395,449 | 输出形式 / 判断 |
| clinical_domain_profiles / 临床疾病 domain profile 注册表 | 4 → 4 | `backend/app/graph/domain_profile.py:86` | graph/nodes/load_skill_version.py:979-982 | 判断 |
| facts_extensions / 临床扩展事实 registry | 4 → 4 | `backend/app/chart_platform/presets/facts/registry.json:1` | services/facts_contract_validator.py:11,61；graph/nodes/build_extension_facts.py:294 | 知识 |
| output_contracts / 通用输出格式/宿主 verifier 目录 | 16 → 16：2 verifier ID + 9 格式 + 5 输出类型 | `backend/app/services/artifact_file_validation.py:255-277` | 本 owner:283-311（格式/family 能力校验）；services/launch_contract_service.py:66 起 completion 子契约 | 输出形式 |
| source_contract_profiles / Pi 受控读资料 contract 版本目录 | 24 → 24 | `backend/app/services/agent_controlled_excerpt_contract_service.py:28-51,243-536` | 本 owner:640-650（按版本验 contract）；agent_default_tool_spec_service.py:473-485（选 schema）；本 owner:1175（新组合契约为 v24） | 底线保证 |
| document_vocabulary / chart_parser 文书词表（仅参考素材） | 5 → 5 | `backend/app/chart_parser/subtype_router.py:97` | 本 owner:218（router 读取）；词表作参考，不登记旧解析 runtime 为新能力 | 知识 |
| llm_models / 模型/任务路由注册表（支撑目录） | 46：13 model + 33 task route（数据库快照；当前未复查） | `backend/app/services/llm_registry_service.py:1605（数据库列表）` | api/v1/llm_registry.py:178；document_distillation.py:1962；注册健康不等于业务验收 | 底线保证（模型治理依赖；不作积木） |
| rag_dependencies / Document RAG reset 依赖登记（支撑目录） | 65 → 65 | `backend/app/services/document_rag_reset_service.py:92` | 本 owner:350（reset manifest）；只作数据依赖与恢复检查 | 底线保证（恢复依赖；不作积木） |
| authoring_fixtures / normalizer 测试 fixture 注册表（支撑目录） | 8 → 8 | `backend/app/services/skill_normalizer/fixtures_registry.py:55-78,100-106` | api/v1/skill_normalizer.py:174；本 owner:78（扫描 JSON fixture） | 底线保证（测试资产；不作积木） |
| prompt_runtime_tools / Python default/prompt 运行工具目录 | 7 → 7 | `backend/app/services/general_task_service.py:3275（_build_skill_runtime_tools）` | 本 owner:3275（旧 prompt runtime 工具组装）；general_task_service.py:3229（来源回执工具集） | 计算 / 知识 / 材料获取 |
| external_adapters / 异步对外 Skill API 适配器 registry | 5 → 5 | `backend/app/external/adapters.py:1267` | 本 owner:1277（adapter resolver）；输出通道，不能替代判断实现 | 输出形式 |
| external_interface_profiles / 对外接口 profile 支持矩阵 | 5 → 5 | `backend/app/services/external_interface_profile_service.py:158-176` | 本 owner:176,204（list/resolve profile）；与 external/adapters.py:1267 共用 | 输出形式 |
| clinical_graph_nodes / LangGraph 审方已注册节点 | 43 → 43 | `backend/app/graph/workflow.py:473-527` | 本 owner:473-527（节点注册）、606-607（连线）；旧审方图 | 输入类型 / 计算 / 材料获取 / 判断 / 知识 / 底线保证 / 输出形式 |
| guardrail_contracts / 现行强制门禁/证据契约 owner | 15（库存归纳的 owner；不是现成 registry） | 见下方 15 个门禁 owner 表（库存归纳；并非同一个注册数组） | 见下方按运行轨列出的校验/调用锚点；不同门禁不合并执行 | 底线保证 |
| sandbox_tools / tool_runtime 子目录：沙箱 | 4 → 4 | `backend/app/services/deep_agent_tool_runtime_service.py:2045-2078` | 运行装配 backend/app/services/deep_agent_tool_runtime_service.py:2333；ToolSpec/ToolBuilder 经 tool_runtime/registry.py:292 组装 | 材料获取 / 输出形式 / 计算 |
| kb_tools / tool_runtime 子目录：知识检索 | 1 → 1 | `backend/app/services/tool_runtime/search_skill_kb_tool.py:11` | 运行装配 backend/app/services/deep_agent_tool_runtime_service.py:2437；ToolSpec/ToolBuilder 经 tool_runtime/registry.py:292 组装 | 知识 |
| case_tools / tool_runtime 子目录：旧病例上下文 | 1 → 1 | `backend/app/services/tool_runtime/case_context_tool.py:12` | 运行装配 backend/app/services/deep_agent_tool_runtime_service.py:2440-2462；ToolSpec/ToolBuilder 经 tool_runtime/registry.py:292 组装 | 材料获取 |
| patient_tools / tool_runtime 子目录：病历 | 6 → 6 | `backend/app/services/tool_runtime/patient_record_tool_catalog.py:133-169` | 运行装配 backend/app/services/deep_agent_tool_runtime_service.py:2343；ToolSpec/ToolBuilder 经 tool_runtime/registry.py:292 组装 | 材料获取 |
| network_tools / tool_runtime 子目录：网络 | 2 → 2 | `backend/app/services/tool_runtime/network_tools.py:86` | 运行装配 backend/app/services/deep_agent_tool_runtime_service.py:2514-2515；ToolSpec/ToolBuilder 经 tool_runtime/registry.py:292 组装 | 材料获取 |
| orchestration_tools / tool_runtime 子目录：调用子能力 | 3 → 3 | `backend/app/services/tool_runtime/orchestration_tools.py:1203` | 运行装配 backend/app/services/deep_agent_tool_runtime_service.py:2503-2504；ToolSpec/ToolBuilder 经 tool_runtime/registry.py:292 组装 | 材料获取 / 判断 |
| task_tools / tool_runtime 子目录：任务台账 | 4 → 4 | `backend/app/services/tool_runtime/task_tools.py:208` | 运行装配 backend/app/services/deep_agent_tool_runtime_service.py:2500-2501；ToolSpec/ToolBuilder 经 tool_runtime/registry.py:292 组装 | 计算 |
| file_tools / tool_runtime 子目录：SQLite/schema 文件助手 | 2 → 2 | `backend/app/services/tool_runtime/file_tools.py:101` | 运行装配 backend/app/services/deep_agent_tool_runtime_service.py:2518-2524；ToolSpec/ToolBuilder 经 tool_runtime/registry.py:292 组装 | 计算 / 底线保证 |
| rich_output_tools / tool_runtime 子目录：富文档/产物 | 2 → 2 | `backend/app/services/tool_runtime/rich_artifact_tools.py:181-193`；`backend/app/services/tool_runtime/rich_document_draft_tools.py:91-114` | 运行装配 backend/app/services/deep_agent_tool_runtime_service.py:2335-2338；ToolSpec/ToolBuilder 经 tool_runtime/registry.py:292 组装 | 输出形式 |
| external_tools / tool_runtime 子目录：外部读写 | 2 → 2 | `backend/app/services/tool_runtime/external_operation_tools.py:31` | 运行装配 backend/app/services/deep_agent_tool_runtime_service.py:2497-2498；ToolSpec/ToolBuilder 经 tool_runtime/registry.py:292 组装 | 材料获取 / 输出形式（按 read/write effect） |
| input_value_types / Workflow/authoring 输入与连线值类型 | 13 → 13：6 表单输入 + 7 连线基础值类型（是槽位计数） | `backend/app/services/general_workflow_v2_registry.py:40-63` | 本 owner:268（start config）；78-85（连线值类型）；816-868（安全目录） | 输入类型 |
| launch_surfaces / LaunchContract 启动与结果 surface allowlist | 8 → 8：3 mode + 5 surface | `backend/app/services/launch_contract_service.py:33` | 本 owner:33-62（默认 launch）；general_task_service.py:318（输入预检） | 输出形式 |
| material_block_definitions / 材料与计算 | 库存未列；当前 8：材料获取 6、知识 1、计算 1 | `backend/app/services/material_blocks/registry.py:56-100` | runtime_capability_catalog_service.py:107-119；声明归一同文件:38-50；templates.py:63-78 引用 | 材料获取 / 知识 / 计算；复用本身，不另建工具 |
| material_templates / 病历样板 | 库存未列；当前 2 个 variant，id 同为 check_one_record，version=1 | `backend/app/services/material_blocks/templates.py:41-59,62-91` | runtime_capability_catalog_service.py:120-122；保存 skill_service.py:2022-2025；normalization templates.py:103-125 | 判断（kind=template；组合描述）；均 trial |
| authoring_archetype_exports / 作者原型 | 补查来源：3 原型、其中 2 有固定业务 template ID；不是 3 个已验收样板 | `backend/app/skill_runtime/archetypes/__init__.py:3-29`；`decision_tree.py:16-18,161-178`；`weighted_scoring.py:15-17,174-188` | `backend/app/api/v1/skills.py:77-81,1177-1189`；`backend/app/api/v1/skills_from_blueprint.py:374-395` 另读 blueprint | 判断 / 输出形式；只登记来源关系，不在本片新认证或迁移旧临床原型 |

最后一行是库存边界之外发现的现有导出，列出它是为了不把同名“template”误认作新材料样板。当前作者原型没有本片要求的统一目录验收证明；保留实现，不为它补做运行迁移或新增业务卡片。来源总表为 **53 个库存来源 + 2 个新积木来源 + 1 个补查导出来源 = 56 个来源边界**；不是声称全仓所有常量、枚举都是新业务能力。

静态资产计数对应：38 个 preset 文件见 `inventory/capabilities.csv:281-318`；6 个 repo package 见同 CSV:325-330；9 个 repo template 见同 CSV:331-339。已逐路径核对存在；QC 规则计数按当前 YAML 中的 rule_id/rule_code 定义统计，与同 CSV:319-324,399-458 对齐。数据库的 7 个 external 操作、35 个 package、109 个 rule/collection、46 个 model/route 均只引用冻结快照，不推断当前可见或活跃数量。

### 2.1 底线保证不能用一个万能开关代替

库存的 15 项是一组 owner 归纳。统一目录登记“哪条底线在哪种绑定下强制、失败会怎样”，继续由原 owner 执行；不让模型开关这些底线。下面是当前可回查的 owner，不是要求新写 15 个执行器。

| 库存 item_id | 当前实现/校验锚点 | 分类与边界 |
|---|---|---|
| forbidden_models | `backend/app/core/forbidden_models.py:1` | 底线保证；禁用模型规则继续由实际配置/路由链执行 |
| capability_grants | `backend/app/services/agent_capability_grant_service.py:209,269` | 底线保证；grant 校验不由目录可见性代替 |
| tool_authority | `backend/app/services/tool_runtime/registry.py:124-205,292`；`tool_runtime/tool_authority.py:17-78` | 底线保证；spec/上下文/绑定逐项检查 |
| encounter_binding | `backend/app/services/patient_record_run_context.py:31` | 底线保证；实时就诊版本与 actor 授权 |
| patient_record_report_gate | `backend/app/services/patient_record_result_contract.py:404` | 底线保证；实际病历报告核验 |
| encounter_trial_publish | `backend/app/services/patient_record_publish_service.py:52-103,113-133` | 底线保证；同版本真实试跑与管理员事实核对，不能只看 catalog.status |
| tool_output_budget | `backend/app/services/patient_record_output_budget.py:33,68` | 底线保证；输出分页/预算，不等于临床验收 |
| evidence_token | `backend/app/services/tool_runtime/evidence_tokens.py:94,140` | 底线保证；token 账本及宿主展开 |
| kb_citation_audit | `backend/app/services/tool_runtime/kb_citation_audit.py:37,246` | 底线保证；文本引用检查，不能宣称所有 runtime 都走这一个 gate |
| result_json_evidence_contract | `backend/app/services/tool_runtime/evidence_contract.py:39,108` | 底线保证；结构化结果专用路径 |
| required_coverage | `backend/app/services/tool_runtime/required_coverage.py:41` | 底线保证；已声明检查的覆盖 |
| ecl | `backend/app/services/deep_agent_tool_runtime_service.py:5488-5499,5791-5794` | 底线保证；非 patient_report 且配置开启时走既有收敛路径；待定建议见第 6 节 |
| knowledge_receipt | `backend/app/services/knowledge_source_projection_service.py:484,900` | 底线保证；宿主来源回执及引用核验 |
| completion_receipt | `backend/app/services/agent_completion_service.py:424` | 底线保证；完成核验，不自动证明业务结论正确 |
| artifact_file_validation | `backend/app/services/artifact_file_validation.py:122,255-277,423` | 底线保证；文件格式核验；structured family validator 仍为空 |

## 3. 统一 schema 与生成器

建议扩展既有 `build_runtime_capability_catalog`，保留入口文件和函数名，发布新版本 `runtime_capability_catalog_v2`。统一的是对外投影和选择身份；ToolSpec、NodeSpec、Block、Template、外部操作仍是实现事实的 owner。生成器不负责调用工具或验收业务正确性。

| 位置（拟议，未创建） | 职责 | 为什么这里够用 |
|---|---|---|
| `backend/app/schemas/runtime_capability_catalog.py` | Catalog / Entry / Binding / AcceptanceRef 的响应模型与七类枚举 | 独立响应 schema，避免把作者字段 Literal 当成全平台类型系统；当前差异见 schemas/general_authoring.py:28,43 与 general_workflow_v2_registry.py:40-63 |
| `backend/app/services/runtime_capability_catalog_service.py` | 唯一公开生成入口；组合来源、规范身份、套裁决、附验收、按 actor 投影；validate_catalog_selection 同源 | 当前入口与 validator 已在同文件:54-145；扩展即可，不新建第二个 catalog 服务 |
| `backend/app/services/runtime_capability_catalog_sources.py` | 小型只读适配函数：读取各原 owner；不保存能力定义、不注册执行器 | 当前来源分散，且 build_safe_node_catalog 会裁掉 executor 内部字段（general_workflow_v2_registry.py:816-821）；adapter 内部核实，公共输出不泄露 |
| `backend/app/services/runtime_capability_catalog_policy.json` | 经确认的裁决、别名/排除关系、来源覆盖；构建时生成并部署 | 人的去留裁决不能由 AST 猜；只放决定和连接关系，不放实现 schema 副本 |
| `backend/app/services/runtime_capability_acceptance.json` | 小型版本化验收索引及安全报告指针；部署随代码，无新表 | 源码已有 trial 字符串，未有通用完整索引（material_blocks/registry.py:50、material_blocks/templates.py:59）；文件够用 |
| `scripts/build_runtime_capability_catalog_policy.py` | 离线把冻结 CSV + 人工确认补充转换为小型部署 policy；检查 SHA、重复键、未解目标 | 生产不依赖 tasks CSV、不携带库存使用量和历史内部元数据 |

### 3.1 响应结构

一个顶层 `entries` 承载七类；`source_coverage` 只给开发审计视图；`resources` 是按现有 ACL 筛选的具体知识/skill/外部操作实例，不把实例数量当平台积木数量。必要时保留现有 `tools/input_types/material_blocks/templates/nodes/connections` 的兼容响应，但它们只能由同一结果切片生成，不重新取源或自己维护定义。

| 字段 | 约束与例子（拟议） | 现有依据 / 防止的问题 |
|---|---|---|
| schema_version / catalog_revision | 固定响应版本；静态来源+policy+验收索引内容 hash；动态资源另给 revision，actor 投影同输入应确定 | 当前只有 runtime_capability_catalog_v1（runtime_capability_catalog_service.py:111）；缓存不能将 admin 投影交给 member |
| id / version / variant | 公共身份稳定且命名空间明确，如 `material.record.medications`、`tool.patient_record_read_original`、`workflow.condition`；version 保留原 owner 版本或明确 catalog 元数据版本；样板 variant 必填 | templates.py:44-45,88-90；同 id/version 的 2 variant 不能互相覆盖；工具目前无 version，不能伪称已有工具协议版本 |
| category | `input/material/knowledge/computation/judgement/output/guarantee` 七选一 | 当前 material_blocks/registry.py:42 有 material/knowledge/computation；backend/app/services/general_workflow_v2_registry.py:256,291,409,453,571,739 不是同一枚举 |
| kind | `input_type/block/tool/node/template/resource/guarantee`；支撑源留 source_coverage/关联依赖，不伪装 callable tool | 库存含导航、fixture、reset；原 owner 表见第 2 节 |
| label / explanation | 大白话四段 `what/when/when_not/example`；不得用默认英文 ID 填“说明”；无文案报 metadata 缺口 | material_blocks/registry.py:22-25,47-49 已有四段；runtime_capability_catalog_service.py:97-104 只有描述和边界 |
| inputs / parameters / outputs | 明确业务值类型、宿主上下文和配置 schema；输入字段别名与连线类型分开；允许不同 binding 的 schema | backend/app/schemas/general_authoring.py:28 是 UI 字段枚举；V2 registry.py:40-63 是值类型；templates.py:56 有固定 I/O |
| evidence_boundary | 哪种输出可引用、哪种只是导航、是否证明完整、是否证明临床正确；按 binding 写，不靠通用口号 | patient_record_tool_catalog.py:134-146；registry.py:49；patient_record_publish_service.py:94 |
| dependencies / composition | 前置条目、材料顺序、template 固定参数与可填专业内容；角色字段可描述被检查对象/参考/补充资料 | Block.requires 与 tool_dependencies（registry.py:33-34,43,46）；模板 plan（templates.py:47-59）；不扩建当前输入能力 |
| bindings[] | `runtime_mode/protocol/node_type/tool_name/adapter`、宿主强制 gate refs、I/O、预算、effect、required_context、selectable_as；内部 owner 锚点不在模型公开视图 | backend/app/services/tool_runtime/registry.py:35-43；backend/app/services/general_workflow_v2_registry.py:210；同名共享来源不等于所有轨都有 dispatcher |
| status | `trial/accepted/unavailable`；retired 不出公开 entries。验收不足为 trial；执行绑定缺失/未就绪为 unavailable，并列 reasons | 当前 ready/available/status 混杂（material_blocks/registry.py:50-52）；需要分清代码存在、验收通过、actor 可选 |
| audience / visibility / selectable | 管理员开发可看试用详情；member 只看已验收样板起点与其可用材料。系统强制项展示边界，不能自行勾选关闭。外部操作选 binding ID，不自声明外部工具 | templates.py:94-100；tool_authority.py:57-60；不改资源 ACL 或运行 permission |
| availability | 每个 binding 派生 `available/reasons/prerequisites`；受 actor、feature、资源 readiness 和当前可声明入口限制；不是授权凭据 | runtime service:60-71,91-95；managed_external_connection_service.py:1051-1089 |
| acceptance_refs[] / consistency_refs[] | 每个条目及 binding 精确关联记录；缺项显式 `pending`。提供报告摘要与安全链接，不能输出患者 ID/正文 | 当前 publish proof 同版本 hash（publish_service:61-67,100-103）；模板 acceptance 只是字符串（templates:59） |
| aliases / source_refs | 开发侧跟踪 `(source_id,item_id,environment)`；公开接口只暴露必要公共 ID。合并保留原来源关系；新声明不自动接受旧淘汰别名 | 外部操作用复合键（general_authoring_session_service.py:364-381）；CSV merge_target 不是稳定 ID |

样板归“判断”，用 `kind=template` 表示组合，不增第八类。确定性分支判断归“判断”，列表筛选、合并、迭代等控制组合归“计算”，外部写操作按“输出形式”，外部读按“材料获取”；side_effect 是单独属性。相同业务名字不强行合成一项：`search_skill_kb` 与 workflow `knowledge_retrieval` 可共享知识主题归组，但精确绑定、作用域与输出必须分开（search_skill_kb_tool.py:11-13；general_workflow_v2_registry.py:365-405）。

### 3.2 生成步骤与权限边界

生成入口先枚举代码事实，得到未过滤的来源键；再套确认的裁决、合并关系和文案，附验收；最后应用原 actor/feature/资源投影，返回统一 entries。规范身份与来源覆盖先完成，不能因为 flag 关了就让一致性测试遗漏定义。

| 步骤 | 实施要求 | 禁止的误用 |
|---|---|---|
| 读取静态事实 | 用原 owner 的导出；对 tool 验 schema 名、spec、可构造 executor；对 V2 验 NodeSpec 与 NODE_EXECUTORS；仅读构造，不 dispatch | 不能为目录检查启动沙箱/网络/任务或执行业务。当前 symbolic context 做法可保留（runtime service:72-95）；tool builder 可能延迟 require_session，必须测试没有执行它 |
| 动态资源 | 复用现有安全投影；adapter 以参数化 conn/actor 获取；无 conn 的离线生成不声称 DB 资源为空或可用 | 外部 catalog 安全投影不包含 URL/auth（managed service:1051-1053）；不得为了统一把 raw DB 行塞给模型 |
| 裁决与身份 | 注册键只能被归为 canonical、merge、excluded、pending；未覆盖键报错 | 新增代码不能被静默自动保留；旧 snapshot 不能替当前实现 |
| 选择与保存 | validator 查同一 entries 的精确 binding、版本、variant、可声明方式；普通用户仅可选合格样板。保存/Apply 前重建实时投影 | 目录 available 不代替 tool authority/ACL/外部 contract resolver；旧运行加载继续按原逻辑，不向 runtime dispatcher 添加 catalog gate |
| 兼容接口 | runtime、node、external-operation API 从统一生成结果投影；底层原 owner 不回调服务，避免循环导入 | 不能把原 build_safe_node_catalog 改成调用统一 service，再由 service 调它形成循环 |

“只改清单、不改运行权限”与 N-7 的关系：本片在**新建/编辑选择面**统一样板限制，保留运行授权和既有发布事实核对。当前所有普通 general authoring 尚未都有样板，统一后的 member 无已验收样板时应明确显示暂无可创建样板，不能假装迁移已完成。这是骨架所定选择范围的直接结果；若要求现有自由创建行为完全不变，就无法同时完成 N-7，实施前必须明确取舍，不能默默新增五个卡片或放宽 gate。

## 4. 必须改的读者与保持原 owner 的边界

下表的“改”均指后续实施。本轮没有修改这些文件。为避免目录显示一种能力、保存接受另一种，新增选择校验需同时覆盖模型轮、手工候选、Apply 和直接版本保存；运行时授权仍读原 owner。

| 读者/边界 | 当前证据 | 必须怎么改（文件范围） |
|---|---|---|
| 单轮 Skill 创建 | `backend/app/services/general_authoring_service.py:300-331` | 读取 unified entries 的 Skill 投影与同一 validator；保留 schema 校验；不让新工具通通填 tool_runtime_tools |
| 多轮 Skill 创建与上下文 | `backend/app/services/general_authoring_session_service.py:1660-1679,1396-1403` | 同一生成结果派生 runtime 与 operations；每轮重读，删独立目录拼装来源；工具 allowed_operations 由统一结果索引 |
| Workflow 创建 | `backend/app/services/general_authoring_session_service.py:1698,1714,1940-1942` | 一次生成；派生节点/资源/外部操作；仍给图作者完整 ports、value_ref_contract、graph_limits，不仅给七类摘要 |
| 作者图工具 | `backend/app/services/general_authoring_agent_service.py:892-894,1015-1018` | 传入/校验统一可选节点身份；形状和参数解析继续 get_node_spec。允许新增 metadata，禁止扩展合法节点执行范围 |
| 作者外部操作工具 | `backend/app/services/general_authoring_agent_service.py:1136-1144,1263-1274` | allowed_operations 从同一生成结果派生；保持复合 ID、effect 与现有歧义检查 |
| 手改候选/Apply 共入口 | `backend/app/services/general_authoring_session_service.py:1420-1443`；`general_authoring_service.py:1304-1306` | 在 validate_candidate_for_session 的 Skill 与 V2 分支加统一选择校验；目前 Skill 分支只做形状与外部操作实时校验，模型闭包内才调用 validate_catalog_selection |
| 原 validate_catalog_selection | `backend/app/services/runtime_capability_catalog_service.py:126-145` | 由 entries 构建索引；覆盖所有字段类型、tool/block/template binding、节点、知识/外部引用；不能仅检查 encounter 和 7 tool |
| 直接版本新建/修改、发布前检查 | `backend/app/services/skill_service.py:2022-2025,2077-2078,2475-2479,2670-2681,3101-3114` | 复用统一声明选择索引；对新写入/编辑拒绝淘汰项；shape、材料、authority、发布校验保留。旧运行读取不是此次 gating 对象；不要因为目录排除旧条目让旧执行器崩溃 |
| 包导入声明校验 | `backend/app/services/local_skill_package_service.py:292-298,693` | 导入/物化新声明使用统一身份校验；不扫描重写旧包或自动归档资产 |
| V2 目录包装服务 | `backend/app/services/general_workflow_v2_service.py:2456-2457`；`general_workflow_v2_studio_projection.py:58-113` | API/authoring-facing 包装从统一结果取 node/resource view；原 registry、dependency resolver 留为生成输入与运行事实 |
| 外部操作重新核实 | `backend/app/services/general_authoring_session_service.py:457,643`；`managed_external_connection_service.py:1103-1135` | 目录成员从 unified view 取；live resolve_binding/发布锁/写操作执行仍原样。记录退目录不等于删连接 |
| runtime 能力接口 | `backend/app/api/v1/skills.py:87-91` | 复用现有 URL 返回 v2；role/access_profile 保持来自 CurrentUser |
| node/external-operation 接口 | `backend/app/api/v1/general_authoring.py:264-293` | 兼容 API 同源投影；勿让 workflow API 成为独立定义来源；按当前角色传入，不把所有节点假设可选 |
| workflow resource 接口 | `backend/app/services/general_workflow_v2_studio_projection.py:58-113`；`frontend/src/lib/api.ts:4896-4897` | 统一结果资源 view；保留文档 ACL/readiness，不迁知识存储 |
| 前端响应类型与 API wrapper | `frontend/src/lib/api.ts:13271-13279,4796-4823,4830-4897` | 新 schema 与兼容投影类型；现在 RuntimeCapabilityCatalog 类型漏 material_blocks/templates |
| 开发者目录页面 | `frontend/src/app/(admin)/skills/capability-catalog/page.tsx:88,127`；`RuntimeCapabilityCatalogSection.tsx:18-24` | 复用现页；主体换七类统一目录，移除旧临床链作为“当前能力”列表；显示四段说明、状态、验收、binding 边界。不另建页 |
| Studio 候选与外部操作/知识 picker | `frontend/src/components/skill-studio/authoring/AuthoringCandidateView.tsx:231`；`authoring-operation-catalog.ts:88`；`AuthoringCollectionPicker.tsx:45` | 使用统一 endpoint/view；外部操作加载失败仍禁止 Apply；资源选择维持既有 ACL |
| 手工 V2 编辑器 | `frontend/src/components/skill-editor/workflow-mode/v2/GeneralWorkflowV2EditorPage.tsx:141-148` | 读同源节点、资源、外部操作切片；保留连线类型校验和 side effect 展示 |
| Skill 外部操作编辑器 | `frontend/src/components/skill-editor/ExternalOperationSelectorPanel.tsx:56` | 读同源操作 view；不能把 server-owned read/write 工具塞进自由工具列表 |
| 创建提示词两处 | `backend/app/llm/prompts/tasks/general_capability_authoring_v1.md:12,21-39`；`general_authoring_session_service.py:1335,1345-1346,1698-1717` | 提示统一 entries/模板入口、不可用缺口与不可伪造底线；保留运行与图 JSON 契约；不得承诺未落地 N-6 卡片 |
| 旧临床能力接口与旧产品矩阵 | `backend/app/api/v1/skill_normalizer.py:184,208`；`api/v1/skill_platform.py:115`；`frontend/src/app/(admin)/skills/nl-author/page.tsx:241` | 当前统一能力页不再消费旧链；旧创建页面/产品展示若继续作为能力发现，改同源过滤或显示“旧目录，仅供历史查看”，不能再推荐退休轨。其历史 normalization/executor 不替换；不在本片重做页面 IA |

以下读者**无需变成统一能力定义的 owner**：`/agents`、`/capabilities`、agent exposure、package/rule 资产管理页、模型管理、导航/权限 JSON。它们展示具体已发布资产、库存、路由或页面，而非原子积木。仅在声称可用平台能力时关联统一 capability ID；不重写其列表、ACL、数据库查询或运行链路。依据是第 2 节的各实际查询 owner，而不是认为这些目录“已经被删除”。`use-external-write-run.ts:82` 等运行确认 UI 可继续读兼容 external-operation view；不改发送确认或运行行为。

## 5. 115 合并、371 淘汰怎样落地

推荐 **构建时从冻结 CSV 生成小型 policy，人工确认无法机械转换的目标**。不让生产实时读取库存 CSV，也不在 Python if/else 里写 486 个决定。CSV 是裁决输入，不是第二份可执行能力定义。保留/合并/淘汰都是目前建议，用户未确认前不能部署为正式裁决。

| 方案 | 好处 | 成本/风险 | 本稿建议 |
|---|---|---|---|
| 生产运行时直接读 CSV | 115/371 容易复核 | tasks 文件未必部署；带使用量/环境资产；proposed_verdict 未批准；merge_target 是中文方向，非 canonical key | 不选 |
| Python 硬编码裁决 | 部署稳定 | 人工抄写 486 次易漂移；review 很难对应原 CSV；每次修改难查基线 | 不选 |
| CSV → 经确认的精简 JSON policy | 库存 SHA、来源键、裁决可追溯；运行只加载安全小文件 | 一次整理 merge target 语义；生成产物需要 parity test 防漂移 | 选；schema/实现仍从原代码生成 |

policy 至少保存 `source_snapshot_sha256`、`decision_status`、`source_key`、`verdict`、`canonical_ref` 或 `excluded_reason`、`binding_scope`、`decision_ref`。CSV 中动态实例带环境，必须以环境+资源身份+契约修订限定；不能把“本机某测试连接退役”解释成全部外部连接永远退役。仅配套导出脱敏 ID/hash，生产绝不能拷贝认证配置。

### 5.1 精确台账

下面按库存源列出有合并/淘汰建议的全部组；总计必须仍为合并 115、淘汰 371。表内数由 `capabilities.csv` 的 proposed_verdict 列统计，不是执行器数量，也不是已批准裁决。10 个 tool 子目录不重复计入。32 待定另见第 6 节。

| 库存来源 | merge | retire | 目录层动作 |
|---|---:|---:|---|
| runtime_authoring | 7 | 0 | 同实现投影连到 tool 公共身份；实验项等待裁决，不复制 executor |
| clinical_steps | 9 | 14 | 共享解析/知识/门禁目标保留来源关联；退休专用步骤排除；不把旧图执行步骤直接宣传为共享积木 |
| pipeline_contracts | 9 | 20 | 共享解析/知识/门禁目标保留来源关联；退休专用步骤排除；不把旧图执行步骤直接宣传为共享积木 |
| method_types | 0 | 13 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| products | 8 | 3 | 组合与专业内容归 template/参考资产；N-6 目标记 Later，不造未实现样板 |
| tool_runtime | 0 | 1 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| gateway | 15 | 0 | 同实现投影连到 tool 公共身份；实验项等待裁决，不复制 executor |
| workflow_v1_general | 0 | 6 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| workflow_v1_legacy | 0 | 4 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| frontend_navigation | 0 | 3 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| authoring_checkpoint | 8 | 6 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| runtime_declarations | 0 | 7 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| authoring_presets | 0 | 38 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| qc_rule_library | 0 | 66 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| repo_packages | 2 | 4 | 组合与专业内容归 template/参考资产；N-6 目标记 Later，不造未实现样板 |
| repo_templates | 8 | 1 | 组合与专业内容归 template/参考资产；N-6 目标记 Later，不造未实现样板 |
| legacy_chat_tools | 0 | 4 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| qc_checkers | 0 | 3 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| clinical_blueprints | 0 | 4 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| clinical_domain_profiles | 0 | 4 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| facts_extensions | 0 | 4 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| document_vocabulary | 5 | 0 | 并入知识参考词表，不重新启用旧 chart_parser |
| prompt_runtime_tools | 7 | 0 | 外部工具已共用则合并；查表/读附件/脚本缺目标绑定者只登记迁移方向，不承诺 Pi 已接线 |
| external_adapters | 3 | 0 | 通用输出/对外调用 binding 保留；旧临床 adapter 方向仅关联，不解除旧绑定或迁引擎 |
| external_interface_profiles | 3 | 0 | 通用输出/对外调用 binding 保留；旧临床 adapter 方向仅关联，不解除旧绑定或迁引擎 |
| clinical_graph_nodes | 6 | 37 | 共享解析/知识/门禁目标保留来源关联；退休专用步骤排除；不把旧图执行步骤直接宣传为共享积木 |
| input_value_types | 2 | 0 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| launch_surfaces | 2 | 0 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| live_rules | 21 | 88 | 21 项关联可追溯知识参考；88 项排除旧规则入口；不新建确定性规则执行器 |
| external_operations | 0 | 7 | 排除快照 7 个测试/旧实例，不排除通用外部连接能力或未来已验收操作 |
| db_packages | 0 | 34 | 明确 retire 的来源键放排除台账；merge 用精确 canonical ref/来源关联，不自动授权 |
| **总计** | **115** | **371** | 用户确认后生成；不删代码、不改 DB |

### 5.2 不能机械转换的合并目标

| CSV 目标类型/数量 | 当前问题与证据 | 本片落法 |
|---|---|---|
| tool_runtime 精确目标（含病历 6、KB 多投影、gateway 共用工具） | 同 schema/执行 owner 才可合并；病历目录 service:78-84 直接取 patient owner 与 SEARCH_SKILL_KB | 统一公共身份，保留每个来源键与实际 binding；不同权限/输出不可互相替换 |
| `N-6 业务卡片 + 需求卡` 8 项、`N-6 业务样板/专业参考内容` 10 项 | CSV 明确指向未来创建方式；当前 templates.py:62-79 只有 2 个病历 variant | policy 记 `deferred_composition`/知识资产关系，目标缺实现不进入可选 entries。不是合并出 18 个新样板 |
| 共享解析/切块/结构、通用 artifact、按实际 runtime 来源校验等中文目标 | 当前 clinical_steps/pipeline_contracts 仍指旧 step（capability_catalog.py:65-79；pipeline_contracts.py:23-39） | 先指定真实 owner 的精确 ID，保留旧来源关联；如果只有后台服务且无创建入口，登记支撑依赖/排除原因，不伪造可调用工具 |
| prompt 旧工具 → Python 网关 `query_data_table/read_reference_file/read_uploaded_file/run_script` 4 项 | 旧 `_build_skill_runtime_tools` 存在（general_task_service.py:3275），稳定 Pi schema 组装没有这四类（agent_default_tool_spec_service.py:401-412） | 记录目标接线未实现，当前绑定不能作为 Pi 可选能力；实现迁移不在本片 |
| 文书词表 5 项、live rule 21 项 | 是参考内容，不是执行器（subtype_router.py:97-99；rule_asset_service.py:386） | 作为 knowledge 的资源/参考关联，标版本与验收缺口；不让旧临床 runtime 借合并保留 |
| audit / CompletionReceipt / evidence / ECL retirement | 各 owner 范围不同；artifact family validator 空（artifact_file_validation.py:273-277） | 关联精确 guarantee，保留单独失败语义；不能合成“有证据就通过”一个 gate |
| 输入 text/number 2 项 | 字段与值类型重叠，不意味着 enum/select、boolean/switch 完全等价（backend/app/schemas/general_authoring.py:28；V2 registry.py:56-63） | 合并公共值身份，保留 field/render 类型与 runtime 接受范围；其他同义词只作显式映射 |
| 外部临床输出适配器/profile 6 项、旧结果 surface 2 项 | 当前仍有旧 adapter 注册（external/adapters.py:1267）、旧 surface（launch_contract_service.py:33-36） | 合并输出主题与来源关系，旧绑定不自动变通用运行；不用目录任务解除旧 graph 依赖 |

验收的关键是 **115 个来源关系全部有落点，371 个来源键全部有排除理由**，不是把 `310+115` 认成最终条目数。未实现目标仅存在排除/迁移台账，不能违反“清单项必须有实现”。retired 项对普通目录、模型上下文与新声明选择完全隐藏；开发审计可看 coverage 台账，不能在可选列表以“已淘汰可点选”出现。新部署新增资源不以旧快照 ID 列表作为全局 allowlist，仍由实时 owner + readiness +验收指针生成。

## 6. 32 个待定项：逐项建议

建议 **保留 2、合并 23、淘汰 7**。这些是给用户拍板的建议，未变更原 CSV。这里“淘汰”只指退出统一可选目录；测试、兼容处理、实验服务和运行代码不删除。保留底座/门禁不是让用户自由组合它们。

23 个契约版本建议归到一个“受控读资料底线”目录主题，但 **每个版本继续是不同的 binding/profile**：保留 24 个版本键（含库存已 keep 的 v14）、预算、工具协议、复核/恢复语义与原生校验。不将 v1 旧运行改为 v24，不按版本大小替换。这是目录主题合并，不是契约合并或安全等价承诺。当前精确版本校验和 limits/hash 约束见 `agent_controlled_excerpt_contract_service.py:640-651`；新 composable contract 取 v24 见同文件:1175。

| # | 库存来源 / item_id（精确身份） | 当前代码证据与边界 | 建议裁决及理由 |
|---:|---|---|---|
| 1 | `gateway/effect_probe.increment` | `backend/app/services/agent_tool_gateway_service.py:20,53-58,548-550`：测试 flag + effect_probe profile，非普通业务工具 | **淘汰**：从业务目录排除；留测试支撑，不能当实际外部写能力 |
| 2 | `gateway/authoring.draft.get` | `backend/app/services/agent_authoring_revision_service.py:28,51-60,263-276,314-316`：experimental_authoring gate 与专用 profile | **淘汰**：统一目录使用现有 general authoring；此实验不作为院内创作能力认证，代码仍留 |
| 3 | `gateway/authoring.draft.revise` | `backend/app/services/agent_authoring_revision_service.py:29,51-60,263-276,314-316`：experimental_authoring gate 与专用 profile | **淘汰**：统一目录使用现有 general authoring；此实验不作为院内创作能力认证，代码仍留 |
| 4 | `runtime_declarations/adapter:tool_runtime` | `backend/app/services/skill_service.py:472,788-804`；`backend/app/schemas/skills.py:61-62`；`general_task_service.py:1804,1884`：allowlist 名称不构成独立 dispatcher 证明 | **淘汰**：不把名义 adapter 列为独立能力；consult/research/compliance 若是业务需求，作为专业内容而非虚构运行轨；tool_runtime_v1 协议仍保留 |
| 5 | `runtime_declarations/adapter:default_chat_agent` | `backend/app/services/default_agent_constants.py:3`；`tool_runtime/registry.py:141-144`；`agent_default_tool_spec_service.py:490-522`：底座身份及真实 profile 工具组装 | **保留**：底线/运行 binding 元数据，非用户可选积木；归档旧 skill 不等于可删除底座 |
| 6 | `runtime_declarations/adapter:consult` | `backend/app/services/skill_service.py:480,788-804`；`backend/app/schemas/skills.py:61-62`；`general_task_service.py:1804,1884`：allowlist 名称不构成独立 dispatcher 证明 | **淘汰**：不把名义 adapter 列为独立能力；consult/research/compliance 若是业务需求，作为专业内容而非虚构运行轨；tool_runtime_v1 协议仍保留 |
| 7 | `runtime_declarations/adapter:research` | `backend/app/services/skill_service.py:481,788-804`；`backend/app/schemas/skills.py:61-62`；`general_task_service.py:1804,1884`：allowlist 名称不构成独立 dispatcher 证明 | **淘汰**：不把名义 adapter 列为独立能力；consult/research/compliance 若是业务需求，作为专业内容而非虚构运行轨；tool_runtime_v1 协议仍保留 |
| 8 | `runtime_declarations/adapter:compliance` | `backend/app/services/skill_service.py:482,788-804`；`backend/app/schemas/skills.py:61-62`；`general_task_service.py:1804,1884`：allowlist 名称不构成独立 dispatcher 证明 | **淘汰**：不把名义 adapter 列为独立能力；consult/research/compliance 若是业务需求，作为专业内容而非虚构运行轨；tool_runtime_v1 协议仍保留 |
| 9 | `source_contract_profiles/default-agent-document-excerpt/v1` | `backend/app/services/agent_controlled_excerpt_contract_service.py:28,318-331,640-651`：4 轮/4 动作、不可续读 | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v1 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 10 | `source_contract_profiles/default-agent-document-bounded-reading/v2` | `backend/app/services/agent_controlled_excerpt_contract_service.py:29,333-347,400-428,640-651`：可续读，保留原有 tool/v3 契约与预算 | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v2 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 11 | `source_contract_profiles/default-agent-document-bounded-reading/v3` | `backend/app/services/agent_controlled_excerpt_contract_service.py:30,333-347,400-428,640-651`：可续读并启用 measured terminal input budget | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v3 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 12 | `source_contract_profiles/default-agent-document-limited-explanation/v4` | `backend/app/services/agent_controlled_excerpt_contract_service.py:31,429-465,640-651`：typed action 与 limited explanation | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v4 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 13 | `source_contract_profiles/default-agent-document-limited-explanation/v5` | `backend/app/services/agent_controlled_excerpt_contract_service.py:32,429-465,640-651`：自检解释 schema，独立 tool/v5 契约 | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v5 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 14 | `source_contract_profiles/default-agent-document-limited-explanation/v6` | `backend/app/services/agent_controlled_excerpt_contract_service.py:33,429-465,640-651`：isolated reviewer context 与 tool/v6 契约 | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v6 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 15 | `source_contract_profiles/default-agent-document-limited-explanation/v7` | `backend/app/services/agent_controlled_excerpt_contract_service.py:34,466-534,640-651`：unified_read_ref | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v7 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 16 | `source_contract_profiles/default-agent-document-limited-explanation/v8` | `backend/app/services/agent_controlled_excerpt_contract_service.py:35,466-534,640-651`：review workset 的独立 tool/v8 契约 | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v8 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 17 | `source_contract_profiles/default-agent-document-limited-explanation/v9` | `backend/app/services/agent_controlled_excerpt_contract_service.py:36,466-534,640-651`：review parity 的独立 tool/v9 契约 | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v9 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 18 | `source_contract_profiles/default-agent-document-limited-explanation/v10` | `backend/app/services/agent_controlled_excerpt_contract_service.py:37,466-534,640-651`：delivery_mode_bound、compact active turn 与 completion budget | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v10 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 19 | `source_contract_profiles/default-agent-medical-document-evidence/v11` | `backend/app/services/agent_controlled_excerpt_contract_service.py:38,466-534,640-651`：causal_receipt_order、medical_document_evidence | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v11 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 20 | `source_contract_profiles/default-agent-medical-document-structure-evidence/v12` | `backend/app/services/agent_controlled_excerpt_contract_service.py:39,466-534,640-651`：medical_document_evidence 与 structured_table_context | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v12 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 21 | `source_contract_profiles/default-agent-medical-document-doctor-test/v13` | `backend/app/services/agent_controlled_excerpt_contract_service.py:40,466-534,640-651`：doctor_test 预算，累计限制关闭，单次输入有上限 | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v13 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 22 | `source_contract_profiles/default-agent-composable-evidence-completion/v15` | `backend/app/services/agent_controlled_excerpt_contract_service.py:42,309-316,640-651`：完成循环与全候选修订 | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v15 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 23 | `source_contract_profiles/default-agent-composable-anchored-reading/v16` | `backend/app/services/agent_controlled_excerpt_contract_service.py:43,301-307,640-651`：anchored reading/v3 | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v16 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 24 | `source_contract_profiles/default-agent-composable-reference-contract/v17` | `backend/app/services/agent_controlled_excerpt_contract_service.py:44,294-299,640-651`：candidate_ref protocol | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v17 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 25 | `source_contract_profiles/default-agent-composable-review-return/v18` | `backend/app/services/agent_controlled_excerpt_contract_service.py:45,288-293,640-651`：独立 tool contract v18 | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v18 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 26 | `source_contract_profiles/default-agent-composable-evidence-model-view/v19` | `backend/app/services/agent_controlled_excerpt_contract_service.py:46,281-286,640-651`：complete evidence model view | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v19 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 27 | `source_contract_profiles/default-agent-composable-answer-support/v20` | `backend/app/services/agent_controlled_excerpt_contract_service.py:47,274-279,640-651`：answer support boundary | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v20 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 28 | `source_contract_profiles/default-agent-composable-joined-reading/v21` | `backend/app/services/agent_controlled_excerpt_contract_service.py:48,267-272,640-651`：joined reading groups | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v21 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 29 | `source_contract_profiles/default-agent-composable-review-decisions/v22` | `backend/app/services/agent_controlled_excerpt_contract_service.py:49,260-266,640-651`：host-bound review decisions | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v22 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 30 | `source_contract_profiles/default-agent-composable-review-recovery/v23` | `backend/app/services/agent_controlled_excerpt_contract_service.py:50,252-258,640-651`：failure diagnostics + delta revision | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v23 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 31 | `source_contract_profiles/default-agent-composable-delivery/v24` | `backend/app/services/agent_controlled_excerpt_contract_service.py:51,245-250,640-651`：delivery obligation | **合并（目录主题）**：归 `guarantee.controlled_document_evidence` 的原 v24 profile；保持版本不可互替，普通作者不能指定兼容旧 profile |
| 32 | `guardrail_contracts/ecl` | `backend/app/services/deep_agent_tool_runtime_service.py:5488-5499,5791-5794`：非病历报告且配置开启时仍有 finalize 与输出写回；`evidence_convergence_service.py:460` 有 verifier | **保留**：原运行仍可能依赖的条件门禁；不是全局必开项；本片无安全等价证明，不能全局移除 |

运行使用证据沿用库存快照，不当作今天已验证的无人使用/业务通过；尤其 v14 的 keep 与 v24 的当前 composable 选择不能由库存 pending 字段推断出生产全局默认。既有契约分支是代码事实，当前各环境实际 session 使用量是快照事实，两者分开。

## 7. 一致性测试与验收记录

本轮只设计，**未新增或运行测试，未执行 100 题模型回归，未做真实数据验收**。后续一致性单测应以 Python `unittest` 为主；前端用仓库现有 TS/DOM 测试方式。不能跑全库 DB 初始化来验证一个静态目录，更不能使用默认连接写主库。

### 7.1 一致性不是“所有注册项都公开”

设 R 为所有被纳入来源导出的未过滤键；C 为 canonical 条目来源键，M 为有精确归属的 merge 来源键，X 为 retired/support/deferred 等有明确理由的排除键，P 为尚未批准裁决的键。要求 `R = C ∪ M ∪ X ∪ P` 且四者互斥。生产就绪必须清除可选能力的 P；不可以临时把 P 自动 keep。

每个公开 entry 至少一个仍存在、且身份/schema/gate/版本符合原 owner 的实现绑定；每个新可选 binding 还要通过 readiness 与该角色的选择条件。公开条目找不到实现、代码新增键不在 C/M/X/P、已删实现仍被 policy 当 current，均应失败。retired 有理由进 X，不要求它在公开清单出现。该覆盖集合留在开发测试/审计，不下发给普通模型。对已接来源，直接枚举原注册表可发现新增/删除条目；对全新来源，需开发时登记 source manifest 并检查 importer/exporter 接线。不能承诺自动把全仓任意字典猜成业务 registry；本片的可核对基线就是第 2 节所列来源。

| 测试组（拟议文件） | 正例与必须失败的反例 | 通过条件与范围 |
|---|---|---|
| `backend/tests/unit/test_runtime_capability_catalog_consistency.py`：来源覆盖 | 逐 source 枚举当前定义；tool 子目录并集去重；Block 8/Template 2/V2 13；新增一个注册 key、漏 adapter 来源、遗漏明确排除均失败 | 两个方向做集合差；新增来源先声明 manifest 的 owner/exporter，manifest 与 adapter 的差集有缺项即失败。来源 manifest/adapter 清单与库存 53 + 新来源边界对账；补查导出明确 nonselectable；不写数字相等就算完成 |
| 同文件：实现绑定 | tool 的 spec name、function schema name、builder、构造 executor 对齐；V2 NODE_SPECS/NODE_EXECUTORS/validator identity 对齐；模板 resolve 精确三元组；guarantee owner/scope 不空 | 删除 executor、错 schema 名、错 variant、无 owner 的 entry 必须失败；不能只测文件存在 |
| 同文件：裁决 | CSV SHA 与生成 JSON一致；115 merge、371 retire 原基线可复算；每个 merge target 终点有效或明确 deferred 排除；复合环境键 | 空 merge_target、循环、目标 retirement、同键双裁决、中文目标未规范化、擅自批准 pending 都失败；不把 snapshot ID 套给其他环境 |
| 同文件：文案/类型/边界 | 四段非空、输入输出与 binding 一致；UI 字段到值类型显式映射；保证项不可关闭 | 文案用 ID 占位、把 file 说成 authoring text 字段、把导航候选说成 evidence 均失败；不能用机器非空检查替人工易懂性抽查 |
| 同文件：可用性与副作用 | fake actor/member/admin/dev/inactive/chat_first、flag 开关、缺 conn/resource；只构造 schema/executor，不 dispatch | 无已验收样板时 member 不可自由声明；admin 可查看 trial，但无接线不能 selectable；不能触发 network/sandbox require_session/写 DB。用 spy 证明 |
| `backend/tests/unit/test_general_authoring_catalog_selection.py` | 模型轮、PUT candidate、Apply、直接版本保存/包导入使用同样 catalog/binding；模拟目录读取后资源退役/变更 | 所有新写入入口拒绝未知/retired/非该 binding；保存前重读；原 resolver/authority 仍被调用；旧运行不被新目录 gating 替换 |
| 兼容视图/API | 相同 actor+资源快照下 v2 entries 与 tools/nodes/connections view 对齐；构造服务与 API响应相同 | 旧接口不能重新取另一份定义；不显示退役项；响应不含 executor 路径、认证/物理配置 |
| `frontend/src/components/skill-studio/RuntimeCapabilityCatalogSection` 的新展示测试 + 现有 authoring-operation catalog gate 测试 | 七类、四段文案、trial/不可用/验收安全链接显示；node 目录慢不绕过外部操作 gate | 页面与 API同一 entry ID/version；丢 variant/试用误显 accepted/不可用可选均失败 |
| 100 道创建验收 | `tasks/platform-capability/acceptance/acceptance-set.json` 当前 100 条；四变体、禁止行为、平台缺口 | 后续按目录 hash 与题集 hash记录逐题结果；本片必验清单外能力=0、淘汰能力推荐=0、未验收能力承诺=0。卡片/六栏完整产品评分待 N-6；不得宣称本轮跑过 |

可复用现有契约测试素材，而不是重新做大 benchmark：`backend/tests/unit/test_patient_record_material_blocks.py:57-71,382-397` 覆盖目录/声明与计算依赖；`test_general_authoring_material_templates.py:126-150` 覆盖 fake authoring 读取目录；`test_patient_record_material_compute.py:21-39` 覆盖算术。只读测试源码证明“有这些用例”，没有证明本轮已通过。原 PG 用例不直接在主库运行；后续若需要写库的 apply 测试只能独立测试库，明确连接与隔离后再执行。

### 7.2 验收怎样挂到 entry

真实数据验收、离线契约、格式检查、创建理解和人工事实核对要分开，不把其中一种升格成另一种。全目录一次通过单测不能替代每个业务 binding 的真实验收。

| AcceptanceRef 字段（拟议） | 含义/规则 | 当前证据与缺口 |
|---|---|---|
| record_id / kind | `offline_contract/real_data/business_review/authoring_regression` 等，明确证明类型 | registry.py:29-30 已区分 offline 与 L7；acceptance/ACCEPTANCE-SET.md:5 不评分临床结论 |
| entry_ref / binding_ref | 精确 id/version/variant + runtime/profile/config fingerprint；不得用父模板验收覆盖所有自由组合 | templates.py:44-45；patient_record_publish_service.py:61-67 的同版本 hash 先例 |
| code_revision / implementation_hash / dependencies | 验收代码版本、实现及关键依赖 hash；只改文案可保留业务证据但重做一致性，改变 evidence/预算/I/O 要重新判断适用性 | 当前 version_fingerprint 包含内容与 bundle bytes（patient_record_publish_service.py:28-49）；catalog acceptance index 尚待实现 |
| dataset_ref / protocol_ref / result_ref | 脱敏数据集身份/哈希、验收口径、报告文件与结果 hash；仅用安全摘要链接 | 当前 inventory/capabilities.csv acceptance_records 只可作线索；不得把患者正文或主库 ID下发到目录 |
| status / metrics / limitations / approved_by / approved_at | passed/failed/pending、真实数值、覆盖边界、审批身份与时间；缺记录不算 accepted | patient_record_publish_service.py:113-133 还检查 approval scope/role/time/event；不能只从模型字符串写 accepted |
| consistency_refs | 对应集合覆盖/绑定/边界测试 ID与最近离线结果指针 | source_count=一致 不够，需要实际双向缺失检查 |

索引文件可由维护者在独立真实验收后登记报告摘要和 hash，随部署进入院内；没有新数据库必要性。已有 skill 试跑批准依旧使用原数据库事实与审核事件，目录索引不能替代它，更不能为了“附验收记录”在本片写批准行。索引的 allowed proof kinds/适用 hash 要校验，旧证据自动显式为 stale/pending，不能靠日期新就 accepted。

当前两份样板的状态是 `trial`，验收为 `real_acceptance_pending_L7`（templates.py:9,59）；8 个积木跟随同一个 CHECK_ONE_RECORD_STATUS（registry.py:40-52）。本片应拆为每条及 binding 的索引结果派生展示状态，但**不翻转接受状态**。L7、病历工具 budget 回放、合成 KB smoke 只能按自己的证据范围挂索引；未验证的部分留 pending。N-1 的严格“入清单有真实记录”与骨架 trial 项需要这样解释：trial 是开发侧待验登记，不是已合格的普通用户可选能力。

## 8. 实施切片：每片有独立可测结果

任何片开始前都先冻结本稿的具体选择与用户已批裁决；保留 unrelated dirty files。下面为拟议文件范围，不是本轮实际改动列表。各片只针对“目录不一致”这个因果链，不改变运行参数、部署策略或资源授权。最后一片可用 fake/stub 完成目录回归接线；真实模型题集执行需单独安排，不在本轮调用模型。

| 片 | 必要性与独立完成条件 | 拟议文件范围 | 验证与延后影响 |
|---|---|---|---|
| A. 身份/裁决/验收响应结构 | 原 53 来源+当前积木的每个 key 有覆盖归属；115/371 可对账；32 建议经用户确认；明确接受门槛与 Later 排除 | 新 `schemas/runtime_capability_catalog.py`；新 policy JSON/acceptance JSON；新离线 policy 生成脚本；新增 consistency unit test；原 CSV只读 | 无 DB/模型的生成与集合测试；未完成就不能让页面宣称全平台清单。未知 target 不能暂时自动 keep |
| B. 扩展现有生成器与来源适配 | 单次生成包含 entries/bindings/资源 views；当前 7 工具、8 积木、2 variant、13 节点无遗漏；每项文案边界齐全或 explicit gap | `runtime_capability_catalog_service.py`；新 `runtime_capability_catalog_sources.py`；必要 metadata 仅加到各原 owner 的 catalog 导出（material registry/templates、patient tools、V2 registry、tool 子目录），不改 executor；验收索引 | fake readiness/actor、无副作用、双向实现检查；支持来源可以审计记录，不强迫形成数百个业务卡片。可独立检查离线响应 |
| C. 创作与新声明校验同源 | Skill/V2 模型上下文、候选/Apply、直接新保存入口拒绝相同 unknown/retired/unavailable binding；保留原 authority/shape/live resolver | `general_authoring_service.py`、`general_authoring_session_service.py`、`general_authoring_agent_service.py`、两处创建提示词；`skill_service.py`、`local_skill_package_service.py` 的声明边界；新 authoring selection test | fake 模型工具与 fake DB边界，不调用真实模型；模拟资源漂移。旧 runtime 不改；否则只换 UI 仍会从手工保存漏出退役能力 |
| D. 接口与开发页面同源 | 复用现有能力页按七类显示与统一接口相同 entry/version/variant；既有 node/operation/resource view 仅为切片 | `api/v1/skills.py`、`api/v1/general_authoring.py`；`general_workflow_v2_service.py`、`general_workflow_v2_studio_projection.py` 目录包装；`frontend/src/lib/api.ts`；现有 capability-catalog page、RuntimeCapabilityCatalogSection、候选/picker/V2 编辑器与操作 selector | API/前端 fixture parity 与 DOM gate；不改产品导航或运行确认。旧临床页/矩阵仅撤掉其“当前平台能力”推荐或加明确历史标记；不重做 IA |
| E. 回归记录与收尾 | 一致性全来源覆盖，目录越界/淘汰推荐为零；人工说明抽查；安全验收指针可部署；明确真实未验项目 | tests 中目录/作者/前端回归；`tasks/platform-capability/acceptance/` 下回归报告（新）；验收索引只补实际证据 | 100 题后续逐题评估，记录目录 hash/题集 hash/角色/缺口；不评分未实现 N-6 产品流程。未验业务仍 trial，无合格 member 样板时不冒充上线 |

**Now**：A–E 的目录身份、裁决、投影、选择校验、同源页面与比例合适的离线核对。

**Later**：N-6 卡片和需求卡、所有五个普通用户起始样板的认证、带角色附件的输入能力补齐、workflow 材料节点、prompt 工具迁 Pi、删退休代码、归档旧 skill。当前没有这些实现的目录项必须说明缺口，不把 Later 伪装进 B。

**Not needed**：新数据库表、新运行引擎/服务、万能证据校验器、统一授权系统、全仓清理、自动扫描用户创建请求、大 benchmark、重新验所有医学规则。

切片 A 的决策输入、B 的元数据完整程度和 C 的 member 样板限制是实施前需确认的具体取舍。无需先造 N-6 产品页才能完成目录统一；但不能把“目录统一交付”写成“所有普通用户创建方式已经改造完成”。

## 9. 骨架与代码不符之处

| 骨架表述/隐含前提 | 现场不符证据 | 修正后的实施口径 |
|---|---|---|
| 53 来源、828 条是今天的当前目录数量 | inventory/INVENTORY.md:15 的代码基线不同；runtime service:107-122 现在有材料/计算/样板；当前 sources 见第 2 节 | 53/828 是冻结盘点口径，新增 8 积木/2 variant 独立覆盖；DB动态数量不假装已现场刷新 |
| runtime 生成器已是全平台 tools + material_blocks + templates 雏形 | runtime service:113-117 另有 7 输入；78-84 只取 6 病历工具+KB；119 的 material_blocks 还含 computation | 当前静态投影为 24 项，不是全部 27 tools；不要误读 material 字段名；在原入口扩展 |
| “一个统一清单”意味着所有 registry 删除/运行直接用它 | ToolSpec/dispatch 在 tool_runtime/registry.py:35-43,236-261；V2执行读取 get_node_spec 与 NODE_EXECUTORS（runtime.py:451-452） | 保留实现 owner 和 runtime 安全逻辑；统一对外发现/新声明选择。删除代码留第五阶段 |
| 七类能直接套现在的 category | V2 category 有 input/document/generate/content/control/external/output；registry.py:256,291,409,453,571,704,739；material_blocks/registry.py:42 是另一枚举 | 显式映射七类，kind/effect/binding 独立；template 是判断类组合，支撑资产不是可调用积木 |
| 合并 115 条均有可自动生成的目标 | CSV merge_target 包含中文方向、N-6、未接线网关工具；agent_default_tool_spec_service.py:401-412 缺四类 prompt 工具 | 政策生成前规范化目标；实现缺口只留 deferred/来源关联。目录统一不顺带迁引擎或补卡片 |
| 淘汰完全隐藏，同时“代码注册却不在清单都失败” | 371 retire 的代码按范围不能删；旧 V1 注册仍在 general_workflow_service.py:11 与 workflow_service.py:12 | 测试全集=公开归属+明确排除+待定；未覆盖才失败，retire 不必公开 |
| 开发者页已能展示生成器的全部字段 | RuntimeCapabilityCatalogSection.tsx:18-24 只显示输入/工具；api.ts:13271-13277 类型漏积木/模板；旧页:88 读取临床能力链 | 复用页面改七类主体和 TS schema；不只是换一个 URL |
| validate_catalog_selection 就是所有保存校验 | service:126-145 仅工具/encounter/template/block；session_service:1441-1443 的 Skill共入口只形状+外部操作；skill_service:2022-2025 另做材料归一 | 接全部新写入入口，目录门禁与原授权/形状门禁并行，不更换原 runtime校验 |
| 所有 tool_runtime 工具都能在 skill_spec.tool_runtime_tools 里选 | tool_authority.py:8,14,57-60 支持 host 工具闭集且外部工具 server-owned；registry.py:141-149 编排工具要求 Default Agent | `selectable_as` 按绑定区分；沙箱默认工具、宿主外部 binding、Default Agent 内部工具不能相互自声明 |
| 现有样板已验收，或切目录就满足 N-7 | templates.py:9 为 trial；94-100 限制试用材料；general_authoring prompt:21-30 仍允许 default/deep_agent 普通创作 | 不翻转状态；现有两个试用 variant 仅管理员/开发可选；member 全面样板化与保证可创建不是现状 |
| 试用条目 member 完全不可见是现状 | runtime service:119 返回全部 material blocks，仅 available 为 false；120-122 才过滤 trial templates | 本稿建议公开普通用户投影隐藏 trial；不得描述已有行为已满足此要求 |
| N-8 带角色补充材料已经进入当前病历样板输入 | templates.py:113-115 只允许 encounter/focus_scope | schema能描述角色，当前接线仍有缺口；本片不偷偷加新输入/附件运行行为 |
| 100 题可直接作本片完整产品验收 | ACCEPTANCE-SET.md:5,13-23 评分卡片/需求卡；骨架 N-6 明确 Later | 本片验目录越界、退役推荐、诚实缺口；卡片六栏全分通过不能成为当前必达，不可为了过题扩做产品 |
| 每个来源 owner 都有完整真实验收记录 | Block.acceptance/Template.acceptance 是 pending 字符串；artifact_file_validation.py:273-277 family validator 空；inventory/INVENTORY.md:97-104 区分回放/合成/真实 | 建索引附精确范围；缺真实证据不 accepted；计划存在不等于已通过 |
| 32 pending 全部应该一删或一合 | controlled contract:243-316,400-534 版本预算/复核差异；640-651 校验 exact limits/hash；ECL runtime:5488-5499仍在 | 逐项裁决；契约合目录主题不合版本行为，ECL/Chat 底座保留条件边界 |

## 10. 用户确认点与交付状态

用户拍板的输入是本稿第 6 节逐项建议，及骨架已列出的三个展示选择：淘汰条目从可选清单隐藏（开发排除台账可审计）、trial 只供管理员/开发查看和试用、复用现有目录页。本稿另明确两个必须避免误实施的解释：merge 只合可证实的目录身份，未来目标记 deferred；N-7 约束新创建选择，不声称现有所有普通用户入口已样板化。

本计划对代码事实的核实完成；文档所列实施、测试和验收均未执行。实施后的 READY 标准为：来源双向覆盖无缺口，裁决经确认，模型/页面/新声明选择同源，公开项有真实实现，已验收声明有同版本证据，退役/未接线能力推荐为零。没有真实验收的条目保留 pending，不为了交付统一目录改变其运行或临床安全结论。

**READY（方案核实与补全已交付，待用户确认；不是实现或上线批准）。**
