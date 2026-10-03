# 线 1 设计稿：材料获取积木 +「检查一份病历」样板

## 一页大白话摘要（给产品负责人）

**这次要解决的是：让系统先把检查需要的材料备好，27B 主要负责判断。** 现在让它自己决定先找什么、翻哪页、何时停，经常越翻越多，最后连报告都交不出来。现场失败运行调用了模型 49 次，最后一次输入达 19.1 万 token，五分钟后因达到 50 步上限失败。手工备好材料的两次试跑只用约 1.8 万 token，约 30 秒就有输出；报告格式仍有问题，但说明降低找材料的难度是可行方向。

“材料积木”就是一个有明确边界的取材料动作，例如“拿这次就诊的用药清单”“拿年龄、体重和过敏信息”“拿手术及时间”“查这个主题的指南”。每块都说明：要给什么、会拿到什么、最多给多少、漏了什么、原文在哪。它们复用已经交付的病历工具，不重做病历解析，不再让模型逐个小块翻页。

“检查一份病历”样板是一张预先填好的检查说明：选择一次就诊，选填关注范围和补充资料；系统照声明备材料；模型按专业要求判断；系统核对引用和检查台账，再交报告。用药点评填八类用药检查要点；病历质控换成文书一致性等要点。同一个样板不内置所有科室规则，也不把模型建议说成确定结论。

材料多时，系统必须明确告诉人哪些没交给模型、哪些还没检查。建议通常只调用模型 1–3 次；最多允许两轮、共四次补充取材料，其中病历问答最多一次、知识库检索全程最多三次。每次模型输入最多 3 万 token，并设累计输入和时间上限。达到上限就停止找材料，交已有的可核对结论，把剩下项目标为“未检查”。权限错误、伪造引用仍拒绝，不用“降级”掩盖这些错误。

补充资料必须选角色：“这位病人的补充数据”或“供比较的参考资料”。前者不覆盖原病历，不冒充完整用药清单；后者不能拿来证明患者事实。缺少病历中心里的一次就诊，仍不能上传一份病历直接替代。上传表格中的多位病人也不能当作单份病历的补充。

本期完成病历相关积木的共用实现和注册、材料声明、运行前备材料、总预算和收尾、样板与两条创作路径、带角色补充资料。workflow 以后直接用同一实现，批量检查调用同一个单份检查 Skill；本期不建设批量流程。**不统一所有旧目录、不改卡片入口、不迁移或归档旧能力。**

验收仍看样例 1/4/5 的事实和出处，临床判断等药师标注。新增模型次数、累计输入和耗时检查，再用一个小的病历质控例子验证样板可换专业内容。本稿只做调查和设计，代码、主库及模型运行均未改动。

## 1. 冻结目标、范围与证据等级

### 1.1 一个目标与完成条件

目标：给第一刀的单就诊检查补上“声明材料 → 宿主有界预取 → 27B 判断 → 有界补充 → 宿主校验报告”的通用接线，关闭自由翻病历导致历史无限累积、步数耗尽而无报告的问题。

设计完成条件：七块病历相关材料的类型/预算/回执边界清楚；声明可校验；找到首轮前接入点；定义总预算与安全降级；样板能表达用药点评及两个其他检查；列出可独立验证的实施切片。**实现完成条件**另见 §9，不能用文档完成替代。

观察到的因果链：材料选择依赖模型 → 导航分页和原文补读不断串行往返 → 完整工具返回加入历史 → 每次再发送全部历史 → 累计输入与耗时上升 → 工具步数耗尽抛错 → 未进入报告校验收尾。单工具 4,000/8,000 字符限量已解决“大单包”，没有解决“大总历史”。N-3 要求补的是后者及预取，不是再调大 max_steps。

依据优先级：决策文档 N（第 257–271 行）及 C/D/E/F/G/K/M；本次现场 owner/调用点/API/只读主库；第一刀报告。旧报告中的“未接通”是历史阶段描述，按当前调用点重新判断。主轨沿决策 E：**当前 deep_agent + tool_runtime_v1，Python 共享工具**；pi 迁移保持 Later。本期不改变 27B 专用路由、全局模型策略或临床硬判。

### 1.2 Skill 创建协议的本次落点

已读 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 全文及其实时事实源索引。需求：单就诊 + 关注范围 + 可选补充资料，输出宿主病历报告；硬判范围 N/A（v0.3 全部为待专业审核提示）；非硬判为其八类问题；证据要求为本次实际交付回执。选择现有 deep_agent 主轨，库存与复用见 §2/§8，接线见 §3–§7，验证见 §9。

协议第 5 步本轮不执行：用户明确限定只调查与写文档，且 N-11 要求设计确认后才改代码。**本稿不是已批准实施方案**；文末询问是否确认接线，后续实施仍需明确授权。

### 1.3 已证实与未验证

详细查询、API 摘要和冻结试跑解释见 [现场证据](line1-field-evidence.md)。关键数字：

| 证据 | 能证明 | 不能证明 |
|---|---|---|
| 失败 run `ca152fb4-b239-498f-bb36-83f3a1153f9d` 的主库审计 | 49 调用，累计输入 4,652,275 token，最大 191,239，308.142 秒，50 步错误；模型均为 27B | 每步工具名/参数完整还原；前段有回落，不能称全程严格线性上涨 |
| 指定 REVIEW-v2.md 与同目录原始 output.json | 两次输入 18,183 token、31.531/30.394 秒；原始输出内层各有 1 问题、9 台账行 | 旧评估器契约通过、正式 receipt/保存链通过、临床准确率 |
| 当前 S3 v0.3 源码 | ID-only 事实按回执补齐、实际交付清单校验台账、单层外壳兼容 | 手工试跑内层 fact_refs 自动等同生产 facts[]；本稿没有重新跑 gate |
| 本机 GET 目录 HTTP 200 | 当前环境返回相应目录；runtime 七工具可用前提为 true | 本进程精确加载 SHA、本就诊权限、实际检索命中和模型效果 |

`unverified`：新积木的真实样例产出体量、院内 27B 精确 tokenizer/模板、补充资料的定位回执、workflow 的就诊输入及子运行绑定、未来 pi 接线、本文性能建议值。它们都是待验证设计，不能当作平台今天已有能力。

## 2. 当前代码：运行链路与五份目录

### 2.1 deep_agent/tool_runtime：首轮、历史与收尾

行号基于本 worktree HEAD `e088604bc`（main 基线 `3d685f57a`）。下面是静态代码事实，不冒充部署验证。

下文没有完整前缀的服务文件均在 `backend/app/services/` 下；`schemas/`、`api/`、`skill_normalizer/`、`tool_runtime/` 等子路径以其表内 owner 为准。

| 问题 | owner / 调用点 | 现场事实与设计落点 |
|---|---|---|
| 谁创建并绑定运行 | `backend/app/services/skill_run_service.py:590`、`:752`、`:786`；`general_task_service.py:826`；`patient_record_run_context.py:45` | 流式与排队都先解析 encounter，run/binding 同事务；复用，不再加一份就诊绑定 |
| 谁把宿主上下文传给循环 | `general_task_service.py:4927`、`:4948`、`:4963` | 从持久化 binding 构造 RunToolContext；调用 run_tool_runtime_agent；材料声明须加入冻结版本传递，不能仅写 prompt |
| 谁组装首轮 | `deep_agent_tool_runtime_service.py:3783`、`:3798`、`:3824`、`:3828` | 先建工具集/KB registry，组 prompt、注入宿主报告契约，再建 system/user messages |
| 可以在哪预取 | 同文件 `:3796` 至 `:3828` | **建议 seam**：工具/上下文就绪后、messages 首轮前，调用共享 prepare_materials；这里现在没有该 hook，必须新增。先初始化交付集合再预取，不可照当前顺序在 :3833 初始化时丢掉预取副本 |
| 步数怎么限 | 同文件 `:1813`、`:4102`、`:4751`；`execution_budget.py:11` | max_steps 来自 agent_policy；for 循环最多 max_steps+6 轮；限制实际 tool_calls_executed，并非模型次数。默认常量是 **300**，失败包本身配置 **50**，不能把 50 说成全平台默认 |
| 历史怎么涨 | 同文件 `:4210`、`:4795`、`:4914` | 完整 messages 发给模型；追加 assistant tool_calls、完整 JSON tool envelope；此病历路径没有强制累计历史上限。现有 budget_shadow 是观测开关，不能代替硬预算 |
| 台账的事实源 | 同文件 `:4922`；`patient_record_result_contract.py:319` | tool envelope 加入 messages 后保存同一 JSON 的副本，validator 汇总已交付 order/discharge drug entry_id；预取必须走相同交付记录 |
| 失败是否会交报告 | 同文件 `:4753`、`:5124`、`:5132` | 步数/循环耗尽会先抛 DeepAgentError；正常出循环才 validate_report。须新增预算终态收尾分支，不能只改报错文案 |

材料执行位置由宿主掌握，不能交给模型执行一段“先调用这七工具”的文本计划。复用同一工具 dispatch/ACL/目录定义，允许在循环外按冻结声明调用。工具是 read effect，但生产取数会写 QA 审计和来源回执（`tool_runtime/patient_record_tool_catalog.py:65`、`:73`、`:80`）；**只读调查不应执行这些工具**，本轮也没有执行。

### 2.2 workflow V2：定义、执行与创作投影

| 环节 | file:line | 当前行为 |
|---|---|---|
| 节点定义与注册 | `general_workflow_v2_registry.py:210`、`:776`、`:816` | NodeSpec 描述参数/端口/类型/validator/executor/effect/限制；NODE_SPECS 由定义派生；安全目录移除内部执行标识 |
| 执行器分发 | `general_workflow_v2_executors.py:1990`；`general_workflow_v2_runtime.py:439` | NODE_EXECUTORS 对应类型；执行时 registry 与 executor 都要存在；宿主检查预算和错误策略 |
| document_extract 取数 | `general_workflow_v2_executors.py:411`、`:457`、`:489`、`:510` | ValueResolver 解析 file_ref；检查文件属于本运行；从安全文档文本/KB chunks/inline/已有文件 reader 读取。返回 text/metadata 或 items；**这里没有病历回执登记**，不能直接当新病历材料节点 |
| llm 吃数据 | 同文件 `:1019`、`:1030`、`:1035`、`:1061`；runtime `:1424` | inputs 引用上游 RuntimeValue → 渲染模板 → 加来源目录 → 本节点一次模型调用；声明采用的来源必须在本节点候选中、且 registry 存在 |
| KB 已有共用先例 | executors `:922`、`:938` | knowledge_retrieval 调现有 _build_skill_runtime_tools/search_skill_kb；不是第二套检索器 |
| 创作助手读目录 | `general_workflow_v2_service.py:2456`；`general_authoring_session_service.py:1746`、`:1935` | build_safe_node_catalog 投影进每轮 node_catalog；另投影已发布 Skill 和安全外部操作 |
| Skill 子步骤目录 | `general_workflow_v2_service.py:2494` | 同一 DbDependencyResolver 解析可运行版本；目录有 input_fields，写外部系统的 Skill 标不可调用 |
| 就诊类型缺口 | `general_workflow_v2_registry.py:40`、`:56` | BASE_TYPES / START_FIELD_TYPES 当前无 encounter/list<encounter>；这是 owner allowlist 的具体缺口。不能宣称已有“一组就诊 → iteration → 检查 Skill”闭环 |

### 2.3 “只留一份清单”之前，五份分别是什么

owner 指代码与数据责任，不推断团队组织归属。此处只摸底，不设计全量合并迁移。

| 清单 | owner 与数据源 | 消费者 / 校验 | 范围与重复的实际边界 |
|---|---|---|---|
| 第 5 步 runtime 目录 | `runtime_capability_catalog_service.py:42`；病历工具 `tool_runtime/patient_record_tool_catalog.py:132`；KB ToolSpec | `api/v1/skills.py:89`；一次性创作 `general_authoring_service.py:300`；会话创作 `general_authoring_session_service.py:1656`；selection validator `runtime_capability_catalog_service.py:107` | 当前七种输入、六病历工具与 KB，运行定义投影；不是全平台 registry；available 不等于资源授权 |
| workflow 步骤目录 | `general_workflow_v2_registry.py:210`、`:816` | V2 编译/执行；`api/v1/general_authoring.py:264`；创建助手 node_catalog | 描述显式图连接和数据端口；与 runtime KB 存在同能力不同视图，已共用执行服务 |
| 临床方法能力目录 | `skill_normalizer/capability_catalog.py:16`、`:51`、`:65`；底层 pipeline_contracts | `api/v1/skill_normalizer.py:208`；`skill_normalizer/pipeline.py:675` 调 validate_capability_chain_for_method（catalog `:286`） | 按 method_type 允许临床 pipeline step，不是通用病历工具授权；API 当前 23 项 |
| 外部连接操作目录 | `managed_external_connection_service.py:1048`；表 managed_external_connections.operations_json | `api/v1/general_authoring.py:279`；Skill 创作 `general_authoring_session_service.py:1653`；V2 创作 `:1937`；运行 `external_operation_skill_tools.py:287`、`:351`；共享 managed_external_operation_executor | 动态业务操作，active+ready 才投影；地址/凭据不进目录；绑定无效时运行 fail closed；本机目录空、DB 1 项 inactive |
| 产品注册表 | `skill_normalizer/product_registry_v1.py:9`、`:209`，ProductEntry | `api/v1/skill_platform.py:115`；`skill_normalizer/product_intent_resolver.py:53`；创建 plan 路径 | 当前 11 产品；组合 runtime/preset/创建入口；**产品不是取数积木**；注册 supported 不推翻 K/N 的淘汰决定 |

本机资产：既有用药点评开发包与未发布版本、13 reference 绑定可复用；29 KB 文档均标成功可检索；102 published 规则仅证明状态，未验证本样板适用性。旧 chart_qc 包、质控模板存在，但按 K 不走旧 clinical/qc runtime。具体只读查询见证据文件 §4。

## 3. 材料积木的定义、第一批七块与预算

### 3.1 一块积木的最小合同

**一块积木 = 一个确定性的取数单元**：在已冻结的资源范围内，按参数选择和投影既有数据，输出有界材料及来源。不得调用判断模型来决定该取哪些材料。知识检索“确定性”指查询、范围、排序规则和返回上限由声明/宿主控制，不是向量算法永远位级一致；记录实际索引/候选和输出哈希，保证可审计，不承诺活跃索引跨日期完全相同。

定义必须同时含：id/version、分类（材料获取或知识）、输入类型、参数 schema、产出 schema、executor、单包及整块预算、大白话“能做什么/何时用/何时不用/例子”、证据边界、验收记录、目录与实现一致测试。注册项从**绑定 executor 的同一个定义**生成目录；缺 executor/验收记录的项只能显示为未就绪，不能给普通用户宣称已可用（N-1）。

建议新增 `backend/app/services/material_blocks/` 承载这七块的定义与组合执行，**不新建全平台总能力库或管理表**。每块调用现有共享服务；定义里的工具依赖只引用原工具目录，不能拷贝 schema/ACL。未来统一总目录取这部分的自动投影，workflow 也取同一份定义。新名称均为**拟议接口**，当前目录尚没有这些 block id。

```json
{
  "block_id": "record.medications", "block_version": 1,
  "status": "partial", "items": [],
  "coverage": {"expected_count": 0, "delivered_count": 0, "pending_count": 0},
  "gaps": [], "has_more": false,
  "delivery": {"material_id": "host-id", "payload_hash": "host-hash", "chars": 0},
  "source_refs": []
}
```

`delivery` 是整块材料的取数/交付审计，不自动变成病历或指南的证据。每个可引用条目另外携带既有 `source_ref`，证明**本运行真正给模型的原文范围**。材料“取到了”、模型“看到了”、报告“采用了”、判断“正确”是四件事。

### 3.2 七块：产出、参数和使用说明

以下整块预算为**建议初值、尚未实测**，单位是模型可见 JSON 的 Unicode 字符，含元数据与回执 ID；底层每次响应保持当前 8,000 字符上限（概况 4,000）。多个积木上限相加不构成可全部填满的承诺，最终还受 §5 的 token 总预算约束。模型不接收源字段审计巨表、完整 excerpt 副本或无关导航历史。

| 拟议积木 / 输入和参数 | 交给模型的形状 | 整块建议预算 | 什么时候用 / 不用；复用方式 |
|---|---|---:|---|
| `record.medications` / encounter；默认 order+discharge，关注范围、是否交参考摘要 | list_id；entries 的 entry_id、药名、剂量/单位/途径/频次/起止、group、quality/issues、来源角色；可引用原文及 refs；参考分区/待判定计数；expected/delivered/pending | 24,000 | 查逐药问题必须用；不拿计费当医嘱，不宣称麻醉/叙述完整。复用 medication_list 的确定性投影与原文工具，不重写药品分类、成组拆分 |
| `record.basics` / encounter；固定选择年龄/性别/体重/过敏，允许明确字段名 | facts[{事实 ID、name/value/date、quality、refs}]；同字段多时间/冲突并列；缺失逐字段 gaps | 4,000 | 查特殊人群、按体重剂量；不从出生日期自行补年龄，不把“没取到过敏”当“无过敏”。复用 list_records basic_info，必要时用明确关键词搜索原文 |
| `record.diagnoses` / encounter；选填名称关键词、日期范围 | name/code/category/assertion 与 refs；疑似/否定/计划保留；不自动汇成唯一诊断 | 6,000 | 查用药理由、诊断前后差异；不做疾病诊断。复用 list_records diagnosis，读取来源原文 |
| `record.procedures` / encounter；名称关键词、日期范围 | name/date/details/assertion 与 refs；区分计划与已实施；原文时间缺失明示 | 6,000 | 查围术期时机、手术记录；不把收费项目算已做手术。复用 procedure 分类；现有 date 不等于精确手术时间，缺时间读原文或记缺口 |
| `record.key_labs` / encounter；明确项目词、日期范围、是否只看原标记异常 | name/result/unit/reference_range/abnormal_flag/采样/报告时间、refs；保留重复测次 | 10,000 | 查肝肾功能等；不按模型猜项目同义词或成人阈值判异常。复用 lab_result；reference_range 需显式 fields；默认字段集当前不含它 |
| `record.original_pages` / encounter；页号或同页连续 unit 范围，或前块的宿主 source locations | items[{原文 text、unit、页号、source_ref、start/end、质量/扫描/手写标志}]；continuation；实际交付区间清单 | 16,000（默认最多两包） | 文书原文/关键歧义补读；不默认读取全文。直接复用 read_original 的页/范围读取和 continuation；支持声明明确文书类型后由目录确定页范围，不让模型先找页 |
| `knowledge.topic_search` / readable_bound_references + 主题 query；top_k<=3 | results[{标题、页码、source_ref、content<=500、来源类型}]；检索模式/失败/缺口；不交 parent_context 做依据 | 6,000；全程<=3 queries | 查指南/说明书依据；不证明患者事实、不生成 clinical verdict。复用 search_skill_kb 同一个 builder、宿主 registry 和 ACL；预取与补充共用三次计数 |

前五块从分类打底，定位后调用原文读取；`record.original_pages` 也是它们的共用内部依赖，不意味着要再独立请求一次相同页。重复区间按范围/版本去重，重用本 run 已交付回执；跨运行不能复用引用资格。

“关注范围”首先是专业指令，不是可靠分类器。比如“看抗菌药”不能靠平台写死药品类别表自动删药。材料清单仍枚举医嘱/出院药；明确项目词可以直接筛检验，预置关注范围到项目词的映射属于样板内容、需可审查。自由文本没有明确映射时取默认关键检验并记选择依据，不能偷偷让 27B 做一轮材料规划。

### 3.3 与共享工具的真实关系和两个缺口

现有：`patient_record_output_budget.py:9` 定义概况 4,000，其余五类 8,000；`:33` 按完整 JSON 分页、超长单条切 json_fragment、不静默截断。分类 `patient_record_slim_tools.py:26` 支持 fields/query/detail，返回 fact_id/quality/pages/fields、citation_eligible=false；用药 `patient_record_medication_tool.py:124` 返回语义字段、groups、出现次数/页号，默认没有完整来源详情。`tool_runtime/patient_record_tool_catalog.py:53` 统一执行与授权，read_original/QA 才铸造可引用病历来源。

因此积木不是把这六个工具换个名称：新增的是**宿主确定性遍历分页、选择、找定位、读必要原文、精简交付**。字段缺失、分类尚未就绪或预算未交完，一律 partial/gaps。

需要小幅扩展的现有接缝：

1. 基本信息 schema 当前仅 name/value/date（`patient_record_fact_schema.py:10`）。年龄/体重可以按明确 name 匹配；过敏是否全在 basic_info 未证明。积木按已批准关键词查现有分类和原文，找不到标缺口；不得据表名保证“过敏全量”。手术精确时间同样可能只有原文。
2. slim 默认分类仅给页号，用药仅给页号和 count；宿主预取需获得源定位（detail 或内部同一投影），而不用把详表送给模型。`list_records detail` 和 `medication_list detail` 已存在，但宿主重组 fragment 与按字段精确定位仍需实现/验收。不能把聚合 entry_id 自身当成原文事实编号。

知识的整块回执需要限制实际可见 excerpt。当前通用 minter 在 `deep_agent_tool_runtime_service.py:2291` 保存 raw hit 文本，而 KB content 在 `tool_runtime/search_skill_kb_tool.py:613` 只交 500 字。新积木要记录该 500 字的**实际交付子范围**，报告只能用这部分；不能借整个 chunk receipt 引用模型未见的后文。只在新样板交付与 S3 使用处补范围检查，不借机改全平台引用体系。

## 4. Skill 如何声明材料与「检查一份病历」样板

### 4.1 声明保存与有限参数引用

建议放在既有 `skill_versions.skill_config_json` 的 `material_plan`，预算放同对象，由样板给上限，作者只能缩小。没有新版本列/新材料配置表；新内容随 exact Skill version、run snapshot 和发布指纹冻结。`patient_record_publish_service.py:17` 的 CONTENT_FIELDS 已含 skill_config_json/agent_policy_json，仍须验证导入、Apply、snapshot 和指纹都实际保留新键，不能据一处字段存在称端到端保存已接通。

下例是**拟议 schema**，不表示当前包导入器已支持：

```json
{
  "template": {"id": "check_one_record", "version": 1},
  "material_plan": {
    "schema_version": "material_plan_v1",
    "blocks": [
      {"key": "medications", "block": "record.medications", "version": 1,
       "params": {"partitions": ["order", "discharge_medication"]}},
      {"key": "basics", "block": "record.basics", "version": 1,
       "params": {"names": ["年龄", "性别", "体重", "过敏"]}},
      {"key": "diagnoses", "block": "record.diagnoses", "version": 1, "params": {}},
      {"key": "procedures", "block": "record.procedures", "version": 1, "params": {}},
      {"key": "labs", "block": "record.key_labs", "version": 1,
       "params": {"profile": "medication_review_core", "focus": {"input_ref": "focus_scope"}}},
      {"key": "basis", "block": "knowledge.topic_search", "version": 1,
       "params": {"queries": ["围手术期 预防用药 给药时机 疗程"],
                  "drug_names_ref": {"material_ref": "medications.drug_names"},
                  "focus_ref": {"input_ref": "focus_scope"}, "max_queries": 2, "top_k": 3}}
    ],
    "limits": {"max_supplement_rounds": 2, "max_supplement_calls": 4,
               "max_qa_calls": 1, "max_kb_queries_total": 3,
               "max_prompt_tokens": 30000, "max_total_prompt_tokens": 120000,
               "max_outer_model_attempts": 5, "max_model_attempts_total": 12}
  }
}
```

profile 的项目词清单随样板保存、供人审查；它不是平台已有固定常量。示例 max_queries=2 是预留一次补充检索；不强制所有检查场景查围术期主题，实际 Skill 按业务范围改。drug_names 来源只允许药名列的确定性去重，选择顺序固定；与短主题组成查询，**不每个药扇出一次检索**。两次预取选哪些主题/药名由冻结声明的顺序规则决定，多余主题写 pending；姓名、住院号、完整病情不进入知识查询。

引用只允许：常量、已声明输入 key、**更早**材料的 schema 路径；无任意代码/表达式/HTTP 地址、无用户/版本/QA 身份参数。校验 block id/version 就绪、输入类型匹配、参数合法、key 唯一、依赖无环、路径类型匹配、预算不超样板。未知自由文本不自动变成枚举/日期。没有对应积木的要求显示缺口，助手不得发明。

开发侧手写包 manifest；创作中心助手照样板填写专业内容及声明。两条路径通过同一个 normalizer、validator 和持久化。运行时从宿主冻结版本读，拒绝 runtime_options 提升上限。工具 allowlist 由材料依赖 + 样板允许补充工具派生，仍经过现有 tool_authority；材料声明不授予新权限。

沿 N-7，普通用户只能从已验收的系统样板开始，在允许的参数与专业内容范围内填写；样板外组合限管理员/开发人员。组合需要相同声明校验与真实数据验收后才能沉淀为新样板；助手不能通过改 template id 或自写 limits 绕过。这是本期样板选择/保存校验，不建设新业务卡片入口。

### 4.2 样板包含哪些内容

样板 = 一个固定输入/报告骨架 + 一份可替换默认材料声明 + 判断指令骨架 + 宿主预算。基础必需输入是一份固定 encounter；focus_scope 可空；supplementary_files 可空但每项有角色与关联确认。不是默认把七块全部填满：基础骨架提供 basics/diagnoses，专业变体选择 medications/procedures/labs/指定原文/知识。

判断指令骨架：

1. 只判断本次交付的材料，先看 completeness、质量和 gaps；发现冲突并列提示，不自行裁决原始事实。
2. 按专业检查要点逐项检查；确定性门禁只核对来源、字段/引用和覆盖，不能冒充临床正确。
3. 只有缺一个关键事实才申请有界补充；拿现有材料能答时立即交报告；没依据写 basis 未核实。
4. 首次判断返回候选报告，并可附补充请求；报告按宿主 JSON，事实填事实 ID/原文 refs，原文与页码由宿主补齐，临床结论待专业审核。
5. 宿主提示停止时交当前报告，未检查项目必须注明；不能用“无明显问题”概括没查的项目。

首次候选报告 + 补充请求采用**运行内部 envelope**（拟议）：`{draft_report: <现有报告形状>, supplement_requests: [...]}`。这是为预算终态保留已有结论必需的最小控制字段，不替代公开宿主报告契约；最终模型只交 encounter_ref/facts/issues/ledger/gaps。宿主可接收旧直接报告；含 envelope 的中间 draft 先经相同 gate 校验、私有保存，不能流式公开未核验正文。写清 schema 可以防止新的“contract_shape 外壳”混淆。

### 4.3 用药点评 v0.3 的改法

复用既有草案的八类问题、短主题 KB 检索、算式、所有临床提示待药师审核、no_concern 的最低检查项；**不改专业范围，不增加硬规则**。

需要改的接线：草案 §4 的“模型先取清单/基本信息”改为“宿主按声明预取，模型只按材料判断”；§4/§7 去掉“全靠按需取事实”的无限循环空间；包 max_steps=50 不再充当本场景主预算；报告 format 以 S3 当前对象式 facts、entry_id/verdict 台账为准，不能沿用手工试跑 fact_refs/字符串 facts。旧包保持草稿，保存新版本后重新试跑，不自动发布或替换。

**台账以这次材料里的用药清单为准**：

- 初始枚举医嘱/出院药品形成 expected_entry_ids；将全部清单标识与未交付项目计数保存在宿主材料快照，不因为关注范围或预算缩小检查宇宙。
- 模型只对实际交付 entry_id 写一行，verdict=no_concern / issue:I1 / not_checked；reason 写检查项或未查原因。
- 宿主按材料清单比较 expected、delivered、ledger 三集合；预算未交项目由宿主补“未检查：材料预算不足”，不能给未交条目 no_concern。完整集合太大时模型只见计数/索引页，宿主的未检查清单分页展示，不把全部正文再次塞进 prompt。
- 在关注范围外的条目标“未检查：本次范围外”，报告不宣称全部用药检查完；待判定、参考分区、覆盖 partial 同时写 gaps。
- 已交付条目的现有 S3 校验仍复用（当前只比较 delivered），新增 expected/pending 比较仅用于声明范围与缺口，**不把未读条目升级成已核实事实**。entry_id 的聚合和原 occurrences 原样保留，不重定义同药去重。

### 4.4 两个其他场景（设计演练，不创建旧专用 runtime）

| 场景 | 换材料声明 | 换判断要点；其余复用 |
|---|---|---|
| 病历质控：入院与出院记录的诊断/手术时间一致性 | basics、diagnoses、procedures；original_pages 按“入院记录/出院记录/手术记录”目录页范围取；必要时 knowledge 查质控规范；不声明 medications | 比较同一事实在不同文书的字面差异、缺日期/疑似冲突；否定/计划保持；模型给待核查提示。复用输入、预取、预算、refs、facts/issues/gaps；ledger=[]，显示 N/A 而非漏用药警告 |
| 关键检验随访检查：选定项目是否有记录、复查时间是否需核查 | basics、key_labs 的明确项目/时段、original_pages 的相关报告；有规范才加 knowledge | 列同项目测次与缺口，比较记录时间和专业要求；不凭成人参考值替儿童判异常。复用相同报告 gate 和收尾 |

专业变体没有用药清单时，**样板要声明 ledger_mode=not_applicable**，宿主据冻结声明不再自动加“未取用药清单”缺口（现有 `_validate_ledger` 无 deliveries 就加该缺口，见 `patient_record_result_contract.py:340`）。这是一处必要、局部的通用性修正，不能用换 prompt 隐藏。

当前公开状态常量 pending_pharmacist_review 沿用；质控设计演练表示“待专业人员审核”，本期不扩展审核角色/流程。将全部病历报告文案泛化到不同专业属于后续产品工作，不能把它算成质控 Skill 已实现。

## 5. 运行时：先备材料、有界判断、超限交付

### 5.1 确定性预取与两层交付

```mermaid
flowchart LR
  A[固定就诊与补充资料授权] --> B[读取冻结声明并校验]
  B --> C[共享积木取数和原文定位]
  C --> D[按总预算选择实际交付材料]
  D --> E[27B 判断并保留候选报告]
  E --> F{还需要补充且预算足够}
  F -->|是| G[共用积木有界补取]
  G --> E
  F -->|否| H[S3 引用与台账校验]
  H --> I[保存已有结论及缺口]
```

执行流程：

1. run/binding 保存后，取得当前 actor 与冻结文档/parse/generation；每次取数与发布都复用 revalidate。参考资料也重查 ACL。权限/作废/hash 漂移停止，不用预算降级继续给医疗结论。
2. 按声明依赖顺序取，宿主自动续页并重组 json_fragment；不由模型“next_cursor → 一轮模型 → next_cursor”。遍历受材料准备时间、总读取包数和总存储体量约束；建议预取最多 128 个底层响应、45 秒，超出明确 partial，不能把 128 包全注入模型。
3. 候选来源定位后读取必要原文；分类候选、用药 entry_id 与原文 refs 关联。原文片段只保留实际范围和必要表头、否定/时间上下文。去重不跨版，不能按药名合并成新事实。
4. 先生成私有候选材料，再按总输入预算选最终交付 JSON；保留关键安全标志、条目标识和缺口。不由模型总结/压缩病历来省 token，不静默丢项。字段值不能截到失去单位/否定；过大单条交原文分片或记 pending。
5. 以精简材料 + 指令 + 宿主报告格式 + 允许补充的工具 schema 组首轮。将最终 JSON 哈希、字符/token、entry_id 集合与原文交付子范围存入 run 材料快照，再激活其引用资格。已被模型实际接收的材料可继续引用，后续折叠导航不撤销其事实来源。

现有 read_original 在工具 envelope 阶段就 mark_returned；积木预取可能把某些已取回包丢出模型输入。为避免“预取过但没送给模型也能引用”，需要**额外 model_delivery 白名单**：既有来源回执照常保存，只有最终交付包中的 source_ref + 子范围进入白名单，S3 同时检查它。这不改变原 chat 回执语义，不新造病历为 KB token。KB 同样只登记可见 content 子范围。

取数审计保存 block/version、展开参数、输入/资源快照、依赖、尝试/完成/交付条数、hash、时间、预算原因、来源 ID。正文只存现有受权限控制的来源或运行对象，事件/trace 只投影计数与 ID，不把患者长文本复制进观测日志（复用 `tool_runtime/patient_record_tool_catalog.py:25` 的 redaction 原则）。

### 5.2 强制次数与总历史预算（决策 N 的方案 2）

建议本样板初值如下。它们不是质量已经达标的数字；实施后按 §9 同一验收集验证，调整必须同时报告覆盖损失。

| 预算 | 建议值 | 为什么 / 达到后怎么办 |
|---|---:|---|
| 补充轮次 | <=2 | 避免反复规划；同轮最多两次取数，宿主执行后一次性回模型 |
| 模型请求的补充动作 | <=4，原文翻页每包也计数 | 初始材料已备好，只解决关键缺口；并行 tool_calls 不绕过总数；拒绝继续探索、转收尾 |
| 病历 QA | 默认 0，补充最多 1 | QA 内含模型多步，不是确定性材料块。只补叙述事实；预取阶段禁止 QA；不能把一次 QA 当一次模型计费 |
| KB query | 预取 + 补充累计 <=3；默认预取 <=2 | 沿 v0.3 与现有 `_MAX_SEARCHES_PER_RUN=3`；共享同一 builder/计数，不分两个“各三次” |
| 外循环模型传输尝试 | <=5 | 首次 + 两轮补充后的判断 + 预留一次强制终稿 + 至多一次格式修复；失败/HTTP 重试也占额度，不能另开逃生循环 |
| 单个嵌套 QA 的模型尝试 | <=6；计入总账 | 是新预算门；原增强 QA 若无法在内完成，返回已核验材料与缺口，不关掉独立核验、不过界发布 |
| 全运行生成模型尝试 | <=12，正常目标 1–3 | 外循环与嵌套 QA/重试同一账；12 是最坏保护，不是期望常态。embedding/rerank 调用单列，不拿它们掩盖生成次数 |
| 每次完整模型请求输入 | <=30,000 token | 包括 system/user/material/history/tool schema；约 18k 的手工可行样例留空间，拒绝长到 19 万；仍须院内 tokenizer 验证 |
| 全运行输入 token 累计 | <=120,000 | 所有生成步骤的实际请求输入之和，包含 QA/重试；高限是一次最多 30k 的数轮，而不是无限复制历史 |
| 正常运行耗时目标 /验收上限 | <=90 秒 / <=180 秒 | 30 秒单轮是参照，另给预取与补充空间；逐例逐次报告，不用平均盖住慢例 |
| 强制总运行期限 | 300 秒，240 秒停止补充 | 宿主 deadline，预取/模型/QA 共用剩余时间；预留收尾。每次 HTTP timeout<=剩余可用时间，取消/中断后已有报告走宿主校验 |

总历史限制采用硬计量、确定性折叠：不继续 append 所有旧导航包；每轮重组“稳定材料 + 已验证候选报告 + 新交付材料 + 少量控制上下文”。折叠目录/候选分页、重复内容；保留依据原文、有效 refs、检查台账和未解决缺口。tool 协议的 assistant/tool 对必须完整保留或完整移入材料，不留下悬空 tool_call_id。不增加一个模型做对话总结。

**token 数不能只靠 provider 事后 usage 防线。** 发送前用本机对应 tokenizer 对完整请求计数（无模型调用）；尚未确认的 tokenizer 标估算、不得宣称精确。取不到兼容 tokenizer 时用明确保守字节上界、以 30k 的数值做保守准入，真实 usage 用于校准。每次开始前预留预计输入、将传输重试也算进 reserved_total；provider usage 替换估算，多退少补、不允许一次超限之后继续调用。usage 缺失不得当 0。实现前必须验证保守上界对院内部署模型成立，否则性能验收 NOT READY。

原文/检索限次与 token/期限中任意一个先到即收尾。预取的底层确定性读取不计“模型补充四次”，但有自己的 128 包/45 秒上限及共用总期限；不能用宿主无限翻页把延迟移出统计。

### 5.3 超限时如何保住已有结论

单纯“最后再叫模型写报告”不保证成功，所以第一轮就要返回候选报告。宿主每次接收后经 S3 gate 保存最近有效 draft；随后才批准补充请求。报告内部用药状态仍按已交付清单校验。

- 临近上限且有预留：停用工具，给一次精简终稿请求；仍须通过相同 gate。
- 没有预留、超时、后续模型格式错误：取最近有效 draft，加宿主 gaps（coverage_incomplete/basis_not_found），将剩余条目 not_checked；再次校验，保存 partial 报告与预算事件。不得替模型生成新的专业判断。
- 一份有效 draft 也没有：确定性生成“有来源的已交付事实 + 空 issues + 全部未检查台账 + 缺口”报告；醒目标明“未形成检查结论”。这仍是交付现有事实，不是成功完成点评；用宿主 `analysis_completion=not_completed` 区别于 partial/completed，禁止它取得发布试跑资格。
- 现有 S3 的伪造/未交付/跨 run 引用、权限和冻结身份失败仍阻断；不能把失败 draft 原样公布。用户取消保留 cancelled 生命周期，不伪装成 success。

partial 沿当前报告注解，不新增 general_runs 生命周期。保存和复看复用流式/排队的既有 output_object_json/trace/warnings。新增 material/analysis completion 信息为宿主结果元数据，不允许模型自报；第 5 步发布门要明确拒绝 not_completed。**预算降级交报告，不等于达到了事实覆盖门槛或可发布。**

## 6. 报告、回执与补充资料（N-8）

### 6.1 对第 3 步的最小扩展

保留 `patient_record_result_contract.py:20` 的宿主顶层 encounter_ref/facts/issues/ledger/gaps 和三状态。原文校验 `:84` 只处理 patient_record 来源；知识 `:123` 当前只接受 skill_kb registry、tool_runtime owner、search_skill_kb channel；新材料不能仅给一个通用 receipt 就假设 gate 认识。

当前范围的必要扩展仅四项：model_delivery 范围检查；声明清单 expected/delivered/pending 与 ledger_mode；宿主预算终态/analysis_completion；补充资料的两类来源验证。raw_fields/assertion 仍可省略，宿主从源补齐；凡提供的值仍核对。材料事实 ID 到来源 refs 的映射由宿主生成，同 run 内稳定，模型只引用这些 ID 和真实 refs。实现时可让 validator 解析材料 ID 快捷引用，但不得把 ID 存在当原文验证。

ledger_mode 是样板的宿主字段：用药点评固定 medication_entries；无药检查固定 not_applicable，作者不能临时改它跳过已声明的用药台账。非用药样板的缺项写 gaps，不要求它虚构用药清单。

### 6.2 上传与输入形状

仍先选择 encounter。上传复用现有 files/API/存储，获得 file_id；运行请求拟增加独立 `supplementary_files`，保持 `input_files` 表示旧主对象文件输入。每项显式：

```json
{
  "encounter": {"encounter_id": "...", "version_id": "..."},
  "focus_scope": "...",
  "supplementary_files": [
    {"file_id": "...", "role": "patient_data", "association_confirmed": true},
    {"file_id": "...", "role": "reference"}
  ]
}
```

上例展示逻辑结构；正式 API 建议 encounter/focus 保留在 general_input，supplementary_files 是请求顶层字段，不能改掉原 encounter 对象契约。宿主冻结 role/file_id/hash/parse 或表格定位/关联确认到 inputs_json，并把 file ids 纳入 runtime_file_ids 的可读集合；每次取用检查当前权限/lifecycle/hash。run 和所有资源快照同事务保存，不接受模型选文件、改角色、改用户或替换病历版本。

默认最多 3 文件，交付合计 <=8,000 字符并共享 30k token 输入；PDF 只读已解析页，尚未解析就列缺口/等待就绪，不在点评运行里临时启动 OCR 模型。表格读取复用 openpyxl/csv 等既有确定性 reader，但需补 sheet/row/cell 定位与明确分页；当前 `ingest_service.py:155`、`:191` 只转文本且 `:205` 截断，**不能直接当完整、可引用的表格材料**。不新建通用表格审核平台。

### 6.3 两种角色严格不同

| 角色 | 作为何种材料交给 27B | 引用与冲突规则 |
|---|---|---|
| patient_data（病人补充数据） | 单独 supplementation.patient_data 区；页/表格行事实、原始字段、关联声明、解析质量 | 只能证明该附件写了什么；facts 来源标 supplemental_patient_data，源在本 run 冻结文件中，refs 精确到页/行/单元格。不能改 encounter_center 来源、不能覆盖冲突字段；并列写待人工核对 |
| reference（参考资料） | supplementation.reference 区；选定原文片段、文件标题、页/行、来源版本 | 只能进入 basis_refs，不能变患者 facts；来源身份正确不证明适用性。未进已有 Skill KB 绑定的本次附件通过单独 supplement_reference channel 校验，不偷偷永久绑定、改可见性或放进患者检索范围 |

补充资料读取是输入材料阶段的有界文件适配，不把它伪装成现有七块已经支持新类型。复用存储/解析/定位能力，新增 role adapter 与验证分支。原有 `_basis_ref` channel 限制需定点扩展；患者附件也不能写成 patient_record_returned_sources、伪造原就诊 document_id。建议在既有 run `trace_json` 的宿主受控材料区保存补充 receipt 内容/定位及 delivery 白名单，通过独立 validator 做 ACL/hash/范围复核；不要求新增 SQL 表，不能拿普通 public trace 预览代替来源存储。若现有 run 存储无法安全容纳或生命周期复核，报告具体缺口再批准存储扩展。

这里的私有宿主材料区必须从通用 trace/detail/events 投影中剔除，只通过受相应文件 ACL 保护的来源接口读取；公开材料准备 trace 仍只有计数/ID。该隔离是 L3/L6 必验合同，不能因为字段叫 trace_json 就默认具有私有性。

报告复看/预览/原文下载也要核对已引用补充文件的当前 ACL：病历上传人能看主病历，不自动获得管理员私有附件权限。若报告内含其无权读取的补充患者事实，本期建议拒绝读取该份含附件报告，并给出权限原因；不能只挡原文链接却泄露嵌入报告的正文。普通不带附件报告的既有 ACL 保持不变，L6 用“管理员私有附件 + 上传人复看”的负例验证。

补充用药默认**不并入主用药台账的完整性分母**，写在独立补充事实/问题和缺口；否则一份不全的附件会被说成“全部用药”。报告同时明确“本次附件中的用药不在主清单完整性承诺内”。未来按 G 正式导入病历中心后，由新的就诊版本形成正式清单，再运行；本期不做列映射、自动关联/去重或导入流水线。

仍拒绝：无 encounter 却上传病历；legacy case_id 与 encounter 混用；未标角色；未经关联确认的病人附件；多位病人的数据作为单就诊补充；权限不符或冻结文件变化。用户把病历 PDF标成 reference，不能借角色绕过“就诊是主对象”的前提。**同一患者的追加病历页**可以作为 patient_data 临时补充，但不取代病历中心版本。

### 6.4 第 2 步限制在哪、N-8 具体改哪里

| 当前限制 / 接线 | 现场位置 | 拟议变更 |
|---|---|---|
| encounter 与 input_files/case_id 整体互斥 | `patient_record_skill_input.py:62` | 保留旧主文件/case 拒绝，增加显式 supplementary_files 的角色/关联/ACL 校验；不能简单删 if |
| launch contract 禁 case/required upload/单文件替代 | `launch_contract_service.py:928`、`:941` | 仍保持 encounter 主对象、不 requires_upload；增加可选附件配置，不能把主 input_mode 改成 single_file |
| API 当前只有 input_files | `schemas/skill_runs.py:35`、`:46` | 增加严格 SupplementaryFileInput schema；router、queue payload、Studio test request 一起保留原始对象 |
| 双启动调用点 | `general_task_service.py:826`、`:862`；`skill_run_service.py:590`、`:637`、`:653` | 共用解析/冻结/角色投影，不能把 supplementary list 交普通字符串模板；新文件读取前保留文件 ACL |
| 用户运行页隐去全部附件 | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:2086` | 新增带角色补充控件及关联确认；普通主文件控件仍不用于 encounter；两个入口同请求 |
| Studio 请求/预览 | `frontend/src/components/skill-editor/TestRunner.tsx:264`；`api/v1/skill_test.py` | 增加同 schema 传递与快照；已保存版本试跑要求继续保留 |
| 文件角色已有但含义不同 | `general_task_service.py:5601` | 这里是 Skill 绑定 reference/sample 的元数据；**不是**单次运行 patient_data/reference 的角色协议，不能直接互换 |

§10 单独切出附件范围，原因是 N-8 已明确要求；不会顺带改病历 chat 的“只问绑定病历、不混附件/KB”规则（决策 C）。

## 7. Skill 与 workflow 共用及第二刀边界

共用到的层是 `prepare_materials/run_block`、block 定义、参数/预算验证、原文定位、交付回执与 receipt 验证。deep_agent seam 是薄调用层；workflow executor 以后也只调用这份 Python 服务，返回 RuntimeValue(value=材料, refs=实际交付引用)。不复制病历分类、清单整理、KB 检索或补充资料 parser。

**本期 Now**：共用实现与注册、无 UI 的 workflow-adapter 合同设计/离线验证（同输入、同输出字段与预算、身份隔离）。**Later**：V2 encounter/list<encounter> 类型、权限/冻结、真正的 material_block 节点投影及编辑器、V2 可运行发布门。当前无需把七个节点各手写一份 NodeSpec/executor；到时用 block 定义生成一个 material_block 节点的选择/参数投影，或生成多个节点视图，执行仍共用同一服务。具体画布形态留到线 2 汇总后决定。

第二刀直接组合：一组已授权冻结就诊 → iteration → 调用已发布 check_one_record Skill（内含材料声明）→ 保存每例报告 → 汇总。通常不需要在父 workflow 又预取一次同样材料；独立 material 节点用于管理员显式组合。子运行拥有独立 binding/delivery/ref/预算，父运行不能把第 A 例的回执给第 B 例。

“直接套用”是**复用检查核心**，不是声称 V2 现在可用：输入类型、子 Skill 调用资源对象不字符串化、逐例立即保存、失败不影响下一例、正式断点续跑和汇总尚需第二刀实施。沿决策 G 验证这些，不扩大本期批量/并发/50 项上限工作。

## 8. 库存与复用结论（接线方案）

| 对象 | 选择 | 必要性 / 延后影响 |
|---|---|---|
| 共享病历工具、用药清单、按页原文、KB | 复用；补宿主组合/交付投影 | 已有可定位事实/分页，重写不会解决历史累积；不补真实交付边界会允许“取到但没读”的引用 |
| 当前用药点评包 v0.3 | 修改新版本的声明与指令，不新造第二场景 | 保留业务要点；不改则仍让模型找材料，无法验收新路径 |
| 新材料定义/预取/预算宿主 | 新建局部共用模块，挂既有 runtime | 直接改变模型次数、总输入与收尾；延后会留下当前复现 |
| check_one_record 样板 | 新建系统定义/两条创作投影 | 让开发包和院内创建走同一配置，不能靠开发侧文档给院内模型约束 |
| 宿主报告 S3 / 发布试跑 S5 | 复用并局部扩展材料交付、N/A、预算完成度、附件 | 防止覆盖假阳性与空报告晋级；不新增独立报告系统 |
| 旧临床规则、chart_qc 包/模板 | 不启用；作为素材或将来对照需另授权 | 当前 published/存在不证明可用于新场景；按 K/N 处理 |
| 13 绑定 KB 文档 | 复用现有可读 reference；每次核 ACL | 绑定不证明适用；儿童剂量/说明书覆盖仍 unverified，不自动采集外网资料 |
| 统一所有能力清单 / 业务卡片 / 旧能力迁移 | Later，交给后续工作 | 不阻碍这七块与单份检查完成；本期不设计全部映射/删改 |

## 9. 验收设计：事实门槛 + 成本门槛 + 复用演练

### 9.1 事实层沿用第一刀第 5 节

样例 1/4/5 固定电子病历版本、Skill 版本、材料声明/样板版本、资源 hash 和 KB 范围；不靠一个平均分盖住来源分区。样例 4 的手工材料是体量参照，不能替代三样例原页 gold。

| 对象 | 门槛 |
|---|---|
| 用药清单 | 药品查全>=95%；字段准确>=98%；分类精确>=98%；出处定位=100% |
| 清单硬门槛 | 静默丢行=0；关键字段错却无提示=0；成组串药=0（沿专项要求） |
| 点评报告事实 | 存在=100%；原页指对且可打开=100%；剂量/数值/单位/时间/限定语正确=100%；电子页事实覆盖>=95%；非关键字段>=98% |
| 引用硬门槛 | 未交付/跨版/跨用户引用通过=0；新增“预取但未给模型”及超可见范围通过=0；扫描/手写提示保留=100% |
| 台账 | expected=delivered+pending 可核对；已交付 drug entry_id 恰好一行；未交付/范围外不判 no_concern；参考/待判定不静默消失 |

Clinical accuracy 固定“未验收，待药师标注”；报告 gate 的 verified 只代表事实/来源规则，不证明药学判断。预算降级若掉到覆盖门槛以下，性能保护算通过，但该真实验收用例仍 NOT READY，不能用 partial 合法发布来偷换“达标”。

### 9.2 新增次数/token/耗时验收

计划先做每个固定样例两次（共 6 次）用药点评，保存两次结果，不挑最好一次；开发包与创作中心配置通过离线等价检查，再在样例 4 各一次验证两条创建路径，能复用上述运行就复用，不额外启动大 benchmark。真实创建/运行在获后续授权后执行，**本稿零真实模型调用**。

| 指标（每一例、每一次） | 目标 | 上限 / 保护验收 |
|---|---:|---|
| 生成模型 attempts：外循环 + QA + 重试 | 1–3 | <=12；外循环<=5；QA<=1次服务请求且其 attempts<=6 |
| 最大完整请求 prompt_tokens | <=24,000 | <=30,000；发送前拒超限；与 provider usage 差异单列 |
| prompt_tokens 累计（全部生成尝试） | <=60,000 | <=120,000；usage NULL 用估算、不计为 0 |
| 从运行开始到报告持久化（不含排队/上传解析） | <=90 秒 | 真实样例验收<=180 秒；异常保护<=300 秒；排队时间、预取耗时另列 |
| 正常用例 budget fallback | 0 | 压力负例必须 partial 交付已有结论、列全缺口，不能 max_steps 整体丢报告 |

token/模型调用不能只查一次主模型调用，也不能把 QA 独立 run 的审计漏掉；关联 parent/general_run 或共享预算 ID 汇总，记录任务分解。embedding/rerank 的远程调用数与耗时另列；材料服务没有生成模型调用是硬门槛。未知 tokenizer 或缺完整 usage 的用例标测量不完整，不声称通过精确成本门槛。

原因：原失败 49 次/465 万 token/308 秒是明确成本基线，手工单轮 18k/30 秒给方向，1–3 次/60k/90 秒是希望验证的目标，30k/120k/300 秒是防失控保护；这些值不可从两次试跑推断所有病历都够用。

### 9.3 一个小质控演练，不实现质控 Skill

设计验例 Q1：冻结样例 4 的入院、出院及手术记录中各一个有出处的诊断/手术时间片段，人工摘出对应 gold（本轮不抄患者正文入仓库）。变体只取 diagnoses/procedures/指定原文，不取 medications，判断“是否有字面不一致或缺时间”，不判治疗正确。

纸面数据流：同一 encounter 输入 → 声明三块 → 每块给 refs → 判断用两个事实 ID → 输出 facts/issues/gaps，ledger=[]/N/A → 同一 S3 gate。反例：把“计划手术”读成已实施必须保留限定语；借未交付的另一页 refs 必须拒绝；没有差异则 issues=[]，不能编造问题。**这完成的是样板结构设计验证，不是真实质控运行验收。** 实施后的离线合同 fixture 要证明无需增加第四种 runtime、改报告顶层或另写取数器。

### 9.4 比例适当的验证集

离线 contract/mock：类型/声明/循环依赖/缺 handler；分页分片重组与非静默丢项；当前 actor/作废/hash/跨 run；model_delivery 与 KB 500 字范围；两轮四动作、批量工具请求、QA 内部重试与总预算；三种超限（token/时间/次数）及零 draft；材料清单 expected/delivered/ledger；无药样板 N/A；角色互串/未确认/多人表格；双启动同结果、保存异常/复看、非 encounter 不受影响。

真实原页复核：样例 1/4/5 用药及其他材料，不调用模型也能验查全/定位；真实 27B 只在最终切片验报告事实和成本，关闭思考沿现有专用路由，不改全局配置。发布仍要求同版真实试跑与管理员事实核对，修改 material_plan/template 字节使旧批准失效。

## 10. 改动范围与可独立验证的切片

本表是**后续拟改文件**，本次没有修改它们。前缀 `backend/app/services/` 在表内省略；新文件是建议落点，可在实施时合并小模块，但不能分出第二套实现。每步对应一个已观察问题，不因未来通用性扩大范围。

| 切片 / 完成条件 | 文件范围 | 表 / 字段变化 | 验证与真实模型 |
|---|---|---|---|
| L1 定义和声明：未知积木/错输入/超预算不能保存；七块目录由实现生成 | 新 `material_blocks/registry.py`、`contracts.py`；`runtime_capability_catalog_service.py`；`schemas/general_authoring.py`；`skill_service.py`、`local_skill_package_service.py`；相关 tool_authority 接缝 | 无 DDL；skill_config_json.material_plan/template；authoring schema、包 manifest 透传 | 离线定义/执行器一致、类型/参数/依赖/保存导入/指纹测试；不需模型。防止只写 prompt 或编不存在能力 |
| L2 病历材料确定性组合：七块有界输出、原文关联与缺口 | 新 `material_blocks/patient_record.py`、`knowledge.py`、`prepare.py`；复用 patient_record_medication_tool/slim_tools/output_budget、tool catalog 和 search_skill_kb；仅必要内部定位/实际交付接缝 | 无 DDL；general_runs.trace_json 的宿主材料准备快照；既有 patient_record_returned_sources/QA 审计继续用 | 固定快照/原页 gold；分页、超大单条、否定/组/质量/字段/KB范围；原页复核不需真实模型。防候选冒充证据 |
| L3 首轮前预取与 S3 交付接线：材料先就绪、台账以材料清单为准 | `general_task_service.py` 冻结传递；`deep_agent_tool_runtime_service.py` seam；`patient_record_result_contract.py`；必要 run snapshot/trace 投影 | 无 DDL；inputs_json/skill_version_snapshot_json 保留声明；trace_json 材料 delivery/expected 集合；output_object_json 宿主材料状态 | fake dispatch + 双启动真实测试库保存/复看；未送模型 refs、外来/过范围负例；无药 N/A；不需真实模型。防预取证据越界与覆盖假阳性 |
| L4 总预算与保留报告：原 50 步失败转有界收尾 | 新 `material_blocks/run_budget.py`；deep_agent 循环与受限 schema；`patient_record_sourceqa_service.py`/`patient_record_sourceqa_enhanced.py` 预算传递；`patient_record_models.py` 模型边界；`general_task_service.py`/`skill_run_service.py` 保存；`patient_record_publish_service.py` 拒 not_completed | 无 DDL/新生命周期；宿主 draft/analysis_completion、预算 trace；不覆盖旧全局预算 | 假 HTTP/QA/时间源验所有尝试含重试、耗尽/取消/格式失败/无draft；非 encounter 对照；不需真实模型。防历史膨胀、最后一轮失败丢结论 |
| L5 样板与两条创作：包/院内助手生成相同声明/报告 | 新 `material_blocks/templates.py`；`general_authoring_{agent,session}_service.py`、`general_authoring_service.py`；`llm/prompts/tasks/general_capability_authoring_v1.md`；用药包 manifest/SKILL.md；必要 editor 配置投影 | 无 DDL；保存 exact template 版本/内容、material_plan 进入现有指纹 | 两条路径合同/Apply/导入、plain-language目录、普通 Skill 回归；质控 Q1 离线演练；真实创作留 L7。防开发规则不随院内部署生效 |
| L6 N-8 补充资料：角色、上传、定位、回执及双入口 | `schemas/skill_runs.py`、`api/v1/{skill_runs,skill_test}.py`；patient_record_skill_input、launch_contract_service、skill_run_router_service；双启动；新 `material_blocks/supplements.py`；S3/来源读取与 ACL 投影；frontend `UnifiedSkillRunPage.tsx`、`TestRunner.tsx`、`lib/api.ts` 和共享角色控件 | 无 DDL建议；inputs_json 角色/关联/文件hash快照；input_files_json 记录实际上传文件 IDs，仍不代表主对象；宿主 supplement receipts/delivery 保存在受控 trace_json；必要来源结果字段 | API/PG/DOM：角色互串、关联确认、多人表、病历替代、过期/越权/跨run/hash、页/行定位、冲突不覆盖、双启动/预览；准备好解析数据，无真实模型。防一删互斥就把附件当病历 |
| L7 原复现 + 三样例验收：事实门槛与成本目标都可核对 | 用药 Skill 新版本与获批准的评估记录；新增验收文档/结果（不写生产评估服务） | 通过已有 API 产生真实试跑/audit/批准记录；不是数据迁移 | 获实施/真实运行授权后再执行；样例1/4/5两次、双创作样例4；审计成本与原页复核；需要27B。防离线合同通过冒充真实可用 |

L1→L2→L3→L4→L5 形成不带附件的最小闭环；L6 在 L1 的角色 schema 和 L3 的交付边界上接入，最后 L7 一起验。每步先跑能复现该问题的定向合同，再做必要现有回归；不预开大 benchmark。连续三次行动未改善该步目标，按 AGENTS 重新查因，不再加工具/重试。

workflow 共用合同随 L2/L3 验证，但生产 V2 节点/就诊类型/批量属于 Later。agent-runtime、ocr-adapter、scripts 本期实施建议也无需改；后续 pi 用共用 Python 积木，另立迁移验收。

**Now**：上表病历局部积木、声明、预取、强预算与安全收尾、样板、N-8、原验收闭环。

**Later**：线 2 目录归一化映射；V2 可视节点/就诊列表/批量续跑；业务卡片；旧 Skill 归档与能力迁移；pi；补充资料正式导入病历中心；专业审核文案/角色泛化。

**Not needed（本次）**：新 Agent 引擎、通用脚本表达式语言、新知识库/数据库、重跑八维抽取、重写用药分类、硬编码 PPI 分类、增加模型总结历史、全局换模型/检索策略、启用旧 qc/clinical runtime、HIS 回写。

## 11. 需要用户拍板的结构性问题

N 已确定“共用积木、声明预取、总上限、超限交付、角色附件”；不重复征求这些原则。预算数值是可配置验收初值，不作为新结构问题。

1. **超限而从未形成有效判断报告时，是否接受“只交已核实事实 + 全部未检查”的宿主报告？** 建议接受，并明确 analysis_completion=not_completed、禁止取得发布试跑资格；若必须交判断，无法保证在固定模型/时间预算内完成，需要改变完成承诺。
2. **病人补充资料的用药，本期是否保持独立事实/问题、不并入病历中心主清单台账？** 建议独立，冲突并列、完整性不扩张；若要并入主台账，需新增附件用药规范化/跨源关系与覆盖合同，实质跨入 G 的导入与清单工作。

其余实施选择采用本稿建议：配置复用现有 JSON 字段；两条创作读同一系统样板；workflow 生产投影后做；不新增总目录管理服务。若实施发现现有 JSON/来源存储无法满足生命周期或权限要求，需以具体失败证据重新提交存储变更，不预先扩表。

请确认本稿接线与切片，以及以上两项是否采用建议。依据 [Skill 创建协议](../../docs/skill-authoring/SKILL_CREATION_PROTOCOL.md) 第 4 步“最后必须明确询问用户是否确认；未确认前不得进入实现”，且本次授权仅文档，本轮到此交付，不修改生产文件。

**READY：线 1 设计与现场证据可供确认。NOT READY：生产实现、三样例事实/性能验收及发布。**
