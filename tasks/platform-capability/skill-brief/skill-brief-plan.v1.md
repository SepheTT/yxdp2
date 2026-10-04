# 用户写需求、平台出 Skill：核实与补全 v1

日期：2026-10-04。基线：`docs/skill-brief-plan`，HEAD `5606f95d14dc455b3a7aab83ae79200d49611406`（含 #625/#626/#627）。本稿补全 [Claude 骨架](skill-brief-plan.md)，是接线方案，尚未获得实现授权。

**结论：先做不接后台的静态原型。正式接线复用现有创建会话，增加“整理需求 → 用户确认 → 生成草稿”，替换专业追问规则；不能只改页面或提示词。** 专业要求始终来自用户自由描述，模型只整理、忠实转录和说明平台限制。

## 1. 目标、原因和完成条件

目标只有一个：让用户写清专业需求后，平台能忠实生成可核对的草稿，不再由模型通过追问决定专业内容。

已观察的原因链：当前页面先让人选 Skill/Workflow，再填写一句需求，立即调用构建回合；模型被要求遇到药类、卒中类型、专业方法等歧义就追问，否则直接生成。候选结构校验能挡住非法能力，却不能证明用户每条要求进入了执行内容。因此连续调整“何时追问”仍没有解决输入质量和需求遗漏的问题。证据：`frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx:208-243,300-345`；`backend/app/services/general_authoring_agent_service.py:49-64`；`backend/app/services/general_authoring_session_service.py:1480-1531`。

本轮完成条件：回答骨架六项核实问题，给出当前 owner/callsite、路由边界、范例资产方案、确认与要点覆盖结构、顺序切片和验收方法；只新增本文件。本轮已完成源码、Git 历史、题集结构及只读 GET 核对，未运行测试、模型、Skill 或批量任务，未写数据库、修改生产文件、读取或修改 `.env`、提交。

后续产品完成条件分开计算：

- 原型：至少 2 位真实用户（优先药师、信息科各 1 位）各写一份需求，不问开发人员即可完成选择、描述、查看及修改复述；记录卡点。不保存真实创建请求到评测库。
- 接线：5 份详细范例 + 至少 2 份经同意且脱敏的试填需求，逐条专业要求在复述和可执行草稿中均无遗漏、无擅自新增；对象、资料角色与输出路径正确；不支持的条目逐条说明。
- 粗略描述：明确告知效果差，不问专业问题、不补专业范围/标准/阈值；可以编辑描述或确认有限的提示型草稿。没有依据不能把常识包装成硬判。
- 确认前生成候选数为 0；确认过期后生成/Apply 数为 0；未知、淘汰、当前角色不可选能力的采用数为 0。草稿覆盖通过不等于运行正确、临床正确或发布通过。

### 需求理解与协议适用

任务类型是创建入口与创建助手接线规划。输入为用户自由文本、少量平台选择及可选资产引用；输出为可编辑复述、覆盖清单、未发布 Skill/Workflow 草稿。正确性标准是忠实、可路由、可逐条核对和缺口真实。

本轮不做临床判断，硬判范围/非硬判范围/临床证据要求为 **N/A（只规划，不执行检查）**。将来创建判断型 Skill 时，这些要求从用户描述或用户明确指定的资料提取；没写就标“未说明/运行前待补”，不得模型补齐。平台执行能力、证据机制和安全权限仍由现有宿主校验。

已按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md:5-65` 完成接需求、定现有主轨、查库存、提交接线方案四步；第五步实现留待确认。这不是跳过医学证据校验，也不是创建一个新运行协议。

## 2. 保留的用户决定与界面

1. 专业内容由用户自由写；不设固定六栏，不要求逐格填满。
2. 模型不引导、不追问专业内容，不推荐用户应该检查哪些药、采用哪些阈值或增加哪些判断。
3. 只点选少量平台选项，建议保留“处理对象、数据来源、结果形式”三组；资料角色在来源组内按需展开，不增加常驻专业表单。
4. 描述区明显展示效果提醒；用粗略/详细对照让用户知道粒度。
5. 先复述并让用户直接编辑确认，再生成草稿；草稿应用、试跑、发布是后续独立动作。

### 一屏写需求

“处理对象”显示五种业务说法：一次住院、一批住院、一张独立表、只问资料、整理文档。普通用户不选 runtime、adapter、Skill/Workflow 或积木。每项给一句说明和例子；是否可生成必须由实时目录和角色决定，不能把原型中的五项当作已上线能力。

“数据来源”按对象显示：病历中心、运行时上传/提供资料、绑定已有资料、信息中心已配置的取数操作。用户不知道时可选“还没决定”，助手只解释平台差别。患者补充数据、判断依据和另一个待检查对象要在这里明确角色；对象已明确时不因附件是表格而改选表格审核。自动取数只展示目录实际可选操作；不让用户填 URL、密码或物理表名。

“结果形式”显示大白话：页面文字、结构化结果、可下载文件。病历检查固定为现有报告，只允许在专业描述中写业务栏目；不能任意换顶层结构。一批检查显示逐份报告与汇总。具体格式只有实际支持时可选，不承诺任意格式文件。

大文本区顶部建议文案：**“写得越具体，生成的 Skill 越贴合你的要求。写得太简略，生成结果通常不好；平台不会替你补专业判断。”** 辅助说明：未给判断标准或依据，只能形成待人工核对的提示，不能给出已核实结论。骨架的“只能按常识判断”不应被实现为生成医学硬判的许可。

旁边是可折叠提示：“可写查什么、按什么标准、有哪些例外、用哪些资料、结果给谁看及包含什么。”提示是写作帮助，不是必填字段，也不是模型对话问题。范例下方写“仅示范描述的详细程度，请按自己的需要写；范例不是已核实的医学规则”。空文本不能提交；字数不是内容质量判定标准。

### 复述页

展示“我理解的是……”：用户已选择的平台路径、可增删编辑的要点列表、用户指定的依据/结果要求、未说明项、平台缺口。列表按原描述顺序组织，不强制分为六栏。

- 整理只能拆句、分条、排版；数值、单位、否定、例外、优先级、来源版本保持原意。建议性补写专业内容不允许。
- 缺少专业内容只用陈述提醒，例如“你尚未写明检查范围，生成结果会很粗略”；不能接“要查 PPI 还是全部胃药？”之类问题，也不能提供默认专业答案。
- 平台问题只涉及对象数量、附件角色、资源选取、已配置操作、结果交付方式等接线选择；已经点选的内容不重复问。两对象混合时提示分成两份需求，由用户选择先处理哪个，不偷偷丢掉一个。
- 平台确实做不到的要点逐条列出。完整目标不可交付时不生成“替代完成”草稿；用户可自行删改/拆分要求，形成新确认版本后再生成可支持部分。
- “确认这些要求并生成草稿”是独立按钮；模型回复“我确认”或普通聊天里的“好”不算该动作。

### 范例最低内容

下面是静态原型用的编辑草案，不是运行规则、医学建议或已验收样板。Claude/维护者可继续起草，用户或药师确认后才进入正式范例资产。具体剂量/时限/指南年份由审核人填写，规划不替其设定。

| 场景 | 粗略写法 | 详细写法的编辑草案 |
|---|---|---|
| PPI 专项 | 查一下这次住院的胃药。 | 只查质子泵抑制剂，按我提供并确认版本的 PPI 指导原则和说明书，核对适应证、剂量频次、静脉途径理由、疗程、两种 PPI 重复和我指定的相互作用。分别列病历原文、依据出处、冲突和没查项目，给药师复核，不替病历补适应证。具体药名与相互作用要求按用户审定的原骨架详细例填写。 |
| 抗菌药专项 | 看看消炎药用得对不对。 | 只查抗菌药，区分治疗用药与围手术期预防；依据我提供的院内抗菌药规则及药品说明书。逐项核对我指定的适应证、病原学资料、剂量频次途径、联合及重复、起止时间；过敏与肝肾功能资料缺失单列。预防与治疗标准不混用，结果按药列疑点、事实出处、规则出处和未核实项，由药师复核。 |
| 抗凝/抗血小板 | 查抗栓药。 | 分开检查抗凝药和抗血小板药，按我指定的药物范围及提供的对应指南版本，核对记录的适应证、联合方案、剂量、相关检验和出血风险记录；手术前后处理只按提供规则核对。病历没记停药理由就列缺口，不猜理由；按药输出疑点、事实和依据，保留冲突，给药师复核。 |
| 儿科剂量 | 看小孩药量。 | 只查我列出的药物剂量。使用本次就诊明确记录的年龄、体重数值/单位/测量时间，按我提供的年龄适用说明书核对单次量、每日量、频次及最大量；缺体重或单位不明不计算，不换成人标准。结果列原医嘱、计算式及单位、依据原文、资料缺口，待儿科药师复核。 |
| 信息科对账 | 两个表对一下。 | 审核我提供的收费表和结算表，不处理病历。按我说明的业务键关联，逐项核对数量、单价、金额；重复键不自动合并，空值不当零，退费按我提供的口径计算。列两边行号、原值、差值和算式，匹配不上的记录单列，输出供信息科复核的差异表，不回写任何系统。 |

详细例仍可引用“我提供的规则”，无需在文本框抄整份指南。引用资料未绑定/不可读时如实列待补，不能声称已核实。这些例子故意不由模型补专业阈值；真正运行验收另行准备资料与专业金标准。

## 3. 六项核实与补全

### 3.1 现有入口、会话、生成和确认能力

| 现有能力 | 当前证据（file:line） | 复用/改动结论 |
|---|---|---|
| 创建页入口 | `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx:328-360` | 通用新建进入 `CapabilityAuthoringShell`；revise 进入 `ReviseAuthoringEntry`；管理员仍有旧 clinical 分支。本次新 Brief 接通用入口，不恢复退休临床推荐。 |
| 选择与自由描述 | `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx:103-115,300-345` | 复用 Textarea、布局与错误态；替换技术类型选择，加三组平台选择、提示和正反例。 |
| 文件、资料库选择 | 同文件 `:118-131,347-363`；`backend/app/services/general_authoring_service.py:129-188,192-236` | 复用文件 ID/ACL/readiness；whole-folder collection 当前只供 V2。绑定 reference 必须可检索；绑定 data_source 只支持 CSV/TSV/XLSX。不能把运行时补充患者资料当创建期普通绑定。 |
| 创建会话，无模型/业务写入 | `backend/app/api/v1/general_authoring.py:298-315`；`backend/app/services/general_authoring_session_service.py:1178-1291` | 复用 owner、请求 ID、路由资格与资源解析；当前必须先确定 object_type，新增 Brief 路由应先用目录确定，平台选择没确定不先锁 Skill。 |
| 正常 Skill 构建 | `backend/app/services/general_authoring_session_service.py:1701-1787`；`backend/app/services/general_authoring_agent_service.py:1214-1405` | 确认后复用 Skill 工具、目录校验和 finalize；不能把复述阶段放进可修改候选的同一工具循环。 |
| V2 构建 | `backend/app/services/general_authoring_session_service.py:1936-2099` | 复用图工具/校验；普通用户无样板类别仍走通用路径。不得新增 V1 图或第二个 batch executor。 |
| 回合并发、取消和候选晋升 | `backend/app/services/general_authoring_draft_store.py:428-536`；`backend/app/services/general_authoring_session_service.py:2102-2176,2237-2272` | 复用 Redis WATCH/MULTI、turn lease、revision、迟到响应拒绝；Brief 也必须原子更新。 |
| 候选的业务语言展示/编辑 | `frontend/src/components/skill-studio/authoring/AuthoringCandidateView.tsx:95-143,178-184`；`AuthoringSessionPanel.tsx:172-180,254-264,276-299` | 复用草稿检查、修改、diff 和 Apply 控件；这是生成后的确认，不是生成前需求复述。新增复述编辑区。 |
| Apply，创建未发布版本 | `backend/app/services/general_authoring_session_service.py:2482-2523`；`backend/app/services/general_authoring_service.py:1307-1418` | 继续重新验证目录/资源/基线及幂等写入；补确认/覆盖门，不自动发布、自动试跑或自动批量。 |
| 从已有 Skill 改 | `frontend/src/components/skill-studio/authoring/ReviseAuthoringEntry.tsx:28-100`；`backend/app/schemas/general_authoring.py:431-455` | 当前是修改原对象的精确版本，绑定只读。不能把“改原 Skill”说成“复制创建新 Skill”。原型可解释两个动作；新建副本留 Later，Now 复用已有修订入口。 |
| 一次性旧草稿入口 | `backend/app/api/v1/general_authoring.py:449-565`；`backend/app/services/general_authoring_service.py:247-365` | 不作为新 Brief 页面主轨；专业不追问规则须与会话路径一致。保留原接口兼容，不把旧 one-shot 返回冒充已完成 Brief 确认。 |

**主轨选择**：创作宿主仍为 Python `general-authoring/sessions`，Skill 用现有 default/deep_agent，显式流程用 `general_workflow_v2`。新增的是创建阶段数据与动作，不是运行 adapter。现有 turn_type 仅 `draft/ask/refuse`（`backend/app/schemas/general_authoring.py:325-344`），没有结构化 Brief 或确认能力；模型文字总结不能代替宿主门禁。

### 3.2 三项选择、统一目录、样板与路由

已读 [统一能力清单方案 v1](../catalog-unify-plan.v1.md) 及骨架；其中旧行号/“待实施”不是今天事实：当前生成器为 `backend/app/services/runtime_capability_catalog_service.py:80-215`，包括七类、资源/操作投影、精确版本绑定、角色试用过滤；选择校验在 `:218-309`。本次不重建业务用能力注册表，选项引用同源 entry/binding，解析失败或不可选就解释缺口。

N-6 业务卡+确认在 `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md:266`；N-7 补充在 `:288`：**有样板类别才收紧普通用户创建**。不得给其余四类虚构样板作为准入条件。N-8 的附件角色与 G 补充的固定批量边界一并保留（`:268,292-293`）。

| 用户处理对象 | 生成方向 | 数据/结果约束和库存结论 |
|---|---|---|
| 一次住院、专业检查 | Skill：`check_one_record/v1`，用药检查为 `medication_review`，文书记载检查等为 `general_record_check`；variant 只依据用户已经写明的要求 | `backend/app/services/material_blocks/templates.py:19-24,63-79,104-126`。encounter+focus_scope 固定输入；deep_agent+tool_runtime_v1+evidence_required；patient_record_report 固定结构（`runtime_capability_catalog_service.py:14-46`）。当前样板 trial，member 不可选（`:160-180,249-264`），只能明确待开放，不能借 Brief 放行。 |
| 一批住院 | Workflow V2 套精确版本的已发布单份 Skill；新专业需求先创建单份草稿，经原发布流程后才具备批量依赖 | 固定组合已在 `backend/app/services/encounter_batch_workflow.py:9-58`；`batch_check_service.py:429-456` 只选择现有合格 wrapper，不创建或发布。当前 TEMPLATES 只有两种单份 variant，没有批量 authoring template。Now 保留批量意图并说明缺的已发布 child/wrapper/目录资格，连接现有批量入口；不让模型随意生成“批量已可用”。自动创建 child→发布→wrapper 全链留 Later，未经确认不得缩成单份完成。 |
| 一张独立表审核/对账 | 一般文件处理 Skill，通常 deep_agent+现有脚本/文件运行路径；明确多步才走可用 V2 组合 | 通用 file 契约存在（`backend/app/schemas/general_authoring.py:46-113,157-270`）；没有通用“表格审核样板”。`storage/skill-templates/ppi-prescription-table-review-v1/skill.pkg.json:1-39` 是历史通用包，含专业规则，不能自动套信息科需求。旧产品的 clinical_table_batch（`backend/app/services/skill_normalizer/product_registry_v1.py:73-95`）是退休发现来源，不可恢复。任意新表格专业核对是否可靠仍待真实验收。 |
| 只问资料里的问题 | 无样板时复用现有一般问答 Skill；文字/JSON 可走 default，有明确文件处理才 deep_agent | reference 绑定、知识检索和引用要求从真实资源解析；不能把题目中“有指南”当已经绑定。若只做一次查询而非可复用助手，可以说明直接使用现有问答入口，无须强建 Skill。病历事实问答与专业检查不同，不能机械套 check_one_record。 |
| 整理文档 | 一般整理 Skill；页面文字/结构结果可 default，隔离文件处理/下载可 deep_agent；显式多步才 V2 | 不把“文档审核”词语当临床 runtime。文件运行通过宿主 input_files；结果需现有 result/launch/completion 契约支持（`backend/app/services/launch_contract_service.py:390-395,487-643,946-1067`），不能只写提示词就保证 DOCX/Excel 等产物有效。 |

解析顺序：①对象与资料角色；②目录中此角色可选的输入/工具/样板/节点；③来源是否能交付所需材料；④输出约束；⑤是否显式多步或批量。前三个点选只是筛选条件，不足以独立决定专业 variant、材料声明或脚本逻辑；其余只从已写文本提取，不追问专业内容。

专业描述与选择冲突时并列展示，不自行猜哪个对。平台只解释“这一选择会检查病历/表本身”等接线含义，让用户改选择或文本。支持部分只能经用户改写并再次确认，不能用可下载文件选项自动把 default 切成被禁止或不可选的 adapter。

### 实时库存与复用记录

本轮使用只读 GET，不触发 dry-run、创建、模型或数据库初始化。`http://127.0.0.1:8000/api/v1` 返回：统一目录 61 entries（含当前 actor 动态资源）、7 输入、7 工具、8 积木、2 个单份样板变体、13 节点；两样板均 `trial/selectable=true`，`template_required_for=[]`。这是本机响应的特权投影，不能据此声称普通用户可选；member 边界以上述代码为准，未模拟登录普通用户。

目录 revision：`2286e2f7e44098175df93a5084b7046022abd0cc65ad5dfb94f7ddc0ca964adb`。只读库存 API 还返回：产品 11、method 类型 13、Skill 3823、package 38、KB 文档 22、规则集合 7。数量包含旧/测试库存，不等于可复用数量；没有读取病历、规则正文、聊天原文或运行数据，没有逐个验收这些资产。运行服务不在本轮重启，未证明其构建 SHA 等于 worktree HEAD；API 作为环境快照，源码是本稿接线依据。

- **复用**：统一目录、现有会话、候选工具、Apply、资料库 ACL 与文件资产 CRUD、固定 V2 批量执行、原证据/发布门。
- **扩展**：现有会话的 Brief/确认状态、创建提示词、覆盖显示和校验、authoring 元数据写入；不新建服务或表。
- **新建内容**：静态原型、5 组经审核范例数据、小规模脱敏验收样例。
- **不创建**：另一套目录、专业规则推荐器、自动写回/取数接口、医学知识库或运行引擎。
- **平台缺口/未核实**：结构化 Brief、确认前禁生成、覆盖 owner、专用范例消费器尚无实现；批量创建样板尚无；全库存的可复用与业务效果 `unverified`。不从历史目录或资产名推断这些已经接通。

### 3.3 范例库与管理员维护

当前 `material_blocks/templates.py` 是代码所有的执行样板；`storage/skill-templates/` 和 `backend/app/data/skill_templates/` 是完整 Skill 包。两者都不是非技术管理员可编辑的需求正反例库。没有证据表明现有创建 UI 会读取其中 examples 作提示。

**建议复用资料库文件资产，不新造范例服务或管理后台**：管理员在系统资料文件夹维护一个 UTF-8 JSON 范例文件，内含 `schema_version`、`revision`、`examples[{id,topic,title,rough,detailed,notes}]`。不是 rules/package，不关联任何 Skill，不进医学证据检索，不注入生成提示词。用户只看到详细程度示例，手动采用的文本才算用户要求。

复用点：

- 系统文件夹及管理员权限：`backend/app/api/v1/library.py:1896-1945`；`backend/app/services/library_folder_service.py:156-182`。
- 系统文件上传：`backend/app/api/v1/library.py:298-310,379-392`；JSON 是已允许上传类型（`backend/app/services/upload_service.py:45-50`）；文件列表/指定文件夹过滤 `library.py:833-871`。
- JSON/Markdown 文本预览：`:739-740,813-818,1627-1656`；ACL 经 `_resolve_library_file_response`。列表和预览不足以直接消费范例，需在现有创建 UI 加 schema 校验、加载与渲染。
- 现有 PATCH 只改名称/文件夹/归档等，不编辑正文（`:1662-1665,1694-1713`）。管理员实际做法是编辑 JSON 后重新上传，核对预览后归档旧文件；不描述为已有在线正文编辑器。

查找约定建议为唯一系统根文件夹 `skill-brief-examples` 与其中唯一 active 文件 `skill-brief-examples.v1.json`；这是本稿新增的资产约定，现状未配置。用已有 folders/list/text-preview API 查找，不在代码硬编码某台机器 file_id。重复 active 文件、截断、schema 不符均显式报不可用，不随机选“最新一个”；暂不做原子版本发布器。若部署需要原子更新再另评必要性。

系统文件夹创建受 `feature_system_kb_tab` 门控（`backend/app/api/v1/library.py:137-143,1925-1926`）。本轮只读 GET `/features` 返回本机 `system_kb_tab=true/general_workflow_v2=true`；GET `/library/folders?scope=system` 返回 2 个文件夹，没有上述范例文件夹。没有新建资产或改 flag；目标院内部署仍为 **environment_unverified**。正式切片先只读核实：可用则走现有上传/归档流程；不可用先报告这一依赖，不静默开 flag、不建第二个存储服务。原型使用同格式的本地数据文件，不声称管理员线上维护已完成。

5 组范例由维护者先写、用户/药师审核；管理员增改无需代码发布，但格式提醒和能力规则仍随代码部署，不允许管理员通过范例改 runtime/权限。Now 不增加富文本编辑器、审批工作流或历史 Skill 自动挖掘。

### 3.4 复述结构、确认与逐点覆盖

下面是**拟新增创建期结构**，不声称平台已有该机制。挂在现有 Redis session 的 `brief`，由现有 schema/service/store 管理，应用时挂到现有 `authoring_meta_json`；不进病历报告、运行输入或候选的随意顶层字段。现有 metadata owner 是 `backend/app/services/general_authoring_service.py:571-585`，Apply 通过 `:864-899` 重建 draft（调用 `:1317`），需要显式把宿主 Brief 带过去，不能仅靠客户端提交。

```text
brief:
  schema_version: skill_brief_v1
  revision / raw_text / raw_text_hash
  choices: object / sources(含资料角色、已有资源引用) / result
  points[]:
    id / text / source_spans[{start,end,quote}]
  notices[]: 未说明、粗略、待补资料（陈述，不携专业答案）
  platform_gaps[]: point_ids / 目录依据 / 可交付边界
  route: object_type / exact_entry_refs / binding_refs / catalog_revision
  confirmation: 宿主记录的 brief_revision、内容hash、确认用户和时间
coverage:
  brief_hash / candidate_hash
  items[]: point_id / status / executable_targets[{path,quote}]
  structural_check / semantic_review_state
```

用户可任意增删要点，没有预设专业字段。source_spans 采用明确的 Unicode code point 偏移约定（Python/JS须一致），宿主校验每个 quote 等于原文对应片段。用户编辑后把该编辑文本作为新用户版本重新编号/标注来源；允许重叠引用，不能宣称覆盖了未引用的原文。原始全文独立保存，不靠 conversation 复原：当前回合记录把用户 message 截为 2000 字（`general_authoring_session_service.py:2172,2240`），请求/初始描述允许 8000（`schemas/general_authoring.py:437,463`）。

建议在现有 `/general-authoring` 下增加三个明确动作：整理 Brief、保存用户修改、确认并生成；具体 endpoint 命名在实现片冻结，仍使用同一 session owner/store。整理阶段仅提供结构化复述函数，不给 `set_skill_spec`/图工具；确认动作的结构参数带预期 session revision、Brief revision 和 hash。这样能证明“没有先生成”，而不只相信提示词。

当前 session 必须有 object_type，故先由页面业务对象选择和宿主目录解析确定 Skill/V2，再创建会话用于复述；用户尚未选清平台对象时停留在本地编辑并展示平台说明，不默认锁 Skill、不创建第二种“万能会话”。如果复述暴露选择矛盾需换 Skill/V2，保留用户全文并明确新建对应会话，不原地改变已有 session 的对象身份。

状态规则：

1. session 增 `brief_phase`（editing/review/confirmed），保持现有 ready/modifying/applying 生命周期，不另起队列。
2. 用户提交描述 → 调用整理 → 返回复述；current 仍为空、候选 revision 不晋升。
3. 用户编辑文本/点选/要点 → Brief revision 递增，旧确认和旧覆盖立即失效；保留旧候选可供对照但不得生成/Apply。
4. 显式确认准确版本后，宿主重新读目录/资源，调用现有 Skill/V2 构建并校验。目录漂移导致实际路径/缺口变化时返回复述重新确认，不自动接受新路径。
5. 候选生成或人工编辑均重算 coverage；生成后用户调整专业要求仍从自由文本改写→复述→确认，不退回专业追问。
6. 确认/取消/迟到结果/重复请求均由现有 WATCH/MULTI 和 turn lease 加相应 Brief 检查；同一候选的手工提交、undo、Apply 共用门。Apply 重新核对 Brief hash 与候选 hash，防止修改后仍显示旧覆盖。

**“每条进入”分两层保证，不把模型自报覆盖当证明**：

- 确定性层：每个已确认 point 有 exactly one coverage 记录，可指多个执行目标；目标 path 必须指向当前候选可执行内容，quote 必须在该位置真实存在，hash 必须一致。无记录、指错路径、只指简介/open_questions/metadata、写成 gaps 却没说明，均不能显示“已覆盖”。
- 忠实层：宿主把已确认用户要点作为原样专业要求区放进实际执行 prompt（default 的 `prompt_template`、deep_agent 的 `system_prompt`；必要 bundle 的一致内容也核对）。不让生成模型只写摘要而丢条件。病历判断沿用实际传入 prompt 的路径：`backend/app/services/deep_agent_tool_runtime_service.py:3803,3834-3837` → `material_blocks/runtime.py:288-291,376-387`。只放在 references 文件却未交付给该执行轨，不算进入判断。
- 对需要脚本/图逻辑实现的条目，prompt 原文保留仍不够：要定位脚本行/节点配置、准备相应合成输入输出断言，再人工核实语义。资料缺失是“待运行前补”，平台不能执行是“缺口”；不得用一份不能执行的完整文本证明任务已实现。
- 初次试填由用户核对“复述是否漏掉原文”，验收由审核者逐点核对“执行内容是否表达/实现要求”。无需第二个模型评审；自动测试只证明身份、引用、存在与格式，临床/专业正确性和要点是否被正确拆解留人工。

候选、确认及 coverage 的字段为宿主所有；模型只提议 target，宿主计算 hash/检查引用，用户不能用 PUT candidate 伪造通过状态。新 Brief 会话的确认门涵盖手工候选和 Apply；老会话/one-shot 标记旧流程，不伪造确认记录、不强制迁移全部历史资产。

文本限额须透明处理：8000 字请求、8000 字 prompt 和 2000 字 assistant_text 已存在（`schemas/general_authoring.py:163-166,328,437,463`）。详细描述加平台指令可能超限；整理结构须作为独立 Brief 输出展示，不能塞 assistant_text 截断。生成装配应先测实际长度，超限明确要求用户自行拆分任务；**不自动摘要、丢要点、提高全局预算或悄悄截断**。协议必填项不足的医学硬判只说明无法硬判/尚待专业填写，用户确认提醒型草稿不能绕过原证据门。

### 3.5 评测改法

当前题集现场解析为 25 意图×4 问法=100，卡片分布 48 病历/15 表格/7 问答/4 整理/8 批量/18 暂不支持；来源和限制在 `acceptance/SOURCES.md:1-14`。这是新构造的需求理解题，非真实患者或真实创建请求，不是医学金标准。

旧评分 `tasks/platform-capability/acceptance/run_assistant_eval.py:241-294` 强制部分题先问、明确题首轮有候选，还把非病历候选形状主要当 Skill 评分。新流程首轮只有复述，不能直接套旧评分。`ACCEPTANCE-SET.md:7,17-25` 的专业澄清/六栏预期也与本次决定冲突。

保留旧 100 题及报告不改写历史；新增 `acceptance/skill-brief-set.v1.json` 和独立 Brief 评分入口（可复用旧脚本纯 catalog/gap 函数）。先做小集，不默认重跑 100 次模型：

- 5 个详细范例及各自粗略版（10）；2 个经同意脱敏的真实试填例（2）。
- 6 个边界例（6）：资料角色矛盾、两个对象混合、试用样板对 member、无可选外部取数/写回、批量无合格 child/wrapper、长文本/数值单位及否定例外。合计初始 18 例；可选更多反例需要说明它防哪种已见失败。
- 每例输入 `choices+raw_text+actor/catalog_fixture`；人工先写 `expected_points`，保留原文 quote、数值/单位/例外、期望 route/缺口，不从模型输出反推金标准。明确哪些有支持路径，哪些期待阻断/缺口，不要求所有 18 例生成成功。
- 测试经过“整理、用户修改/确认、生成、必要时手工候选编辑”多个动作，按阶段记录结果。普通用户试用限制和管理员可试用分别计分，不用 admin 成功代替 member 验收。

| 检查 | 自动能证明 | 必须人工核对 |
|---|---|---|
| 复述忠实 | quote/span 有效、无伪造确认、gold 数值/单位/否定保护样例断言 | 要点拆解有无遗漏、改义或专业新增；没有命中模式不等于绝无追问 |
| 无专业追问 | mock forbidden ask 情形、turn 工具限制、已知违规文本负例 | 是否用陈述/推荐变相引导专业内容 |
| 路由/权限 | exact entry/version/variant/binding、实时 selectable、资料角色、Skill/V2 结构 | 自由描述的业务对象与路线是否一致，是否悄悄缩小目标 |
| 要点进入 | ID全集、执行目标有效、quote/hash 一致、确认文本实际在执行 prompt；数值脚本合成断言 | 每条执行逻辑的语义、专业规则可靠性；不支持条目是否说完整 |
| 缺口与简略提醒 | 可见提醒/缺口字段、未确认候选=0、目录外引用=0 | 说明是否准确清楚，缺资料与缺平台能力是否混淆 |
| 应用一致 | mock DB 中创建未发布版本，Brief/coverage 元数据与实际 prompt 一致；同请求幂等 | 实际运行/临床正确性，本片不以创建成功替代 |

计分分别报告：原文→复述覆盖、确认要点→执行草稿覆盖、未经用户指定的专业新增数、专业追问数、路由正确率、缺口正确率、needs_human 数；不得只给一个“自动通过率”。18 例有支持路径的生成要求覆盖 100%；禁止项/确认门/目录越界容忍度为 0。真实试填 2 人是可用性门，详细例生成是创作门，运行与临床效果另属原发布流程。

旧 100 题只借业务场景、资料角色和禁止行为；`should_clarify` 拆成“仅平台选择待确认”与“专业未说明仅提醒”，不再要求问药类/专业方法或助手自动填六栏。旧 `expected_requirement_card` 的“建议”不得转成用户已说要点；与原文不一致的部分必须剔除新 gold。未来如执行全量 Brief 回归需先批准成本/规模，记录题集hash、目录revision、源码SHA、角色和原始逐阶段结果。

**历史数字纠正**：当前仓库 `tasks/platform-capability/acceptance/assistant-eval-scorecard-2026-10-04.md:42` 的 54 是 card_shape 的 pass 数，不能直接证明总分 54/100，更不能证明“专业追问就是唯一根因”。#627 报告 `tasks/platform-capability/prompts/assistant-eval-round3.report.md:4-5` 记录旧 transcript 离线重评 58/100，明确未真实重跑。骨架 54/100 的具体新一轮原始结果未提供，标为 `unverified`；产品方向来自用户决定，不能用未经核实的总分包装成因果证据。

### 3.6 前端与代码冲突

| 骨架表述/隐含前提 | 当前不符证据 | v1 口径 |
|---|---|---|
| 已有生成前复述/确认可直接复用 | Shell `:227-243` 创建后马上 turn；schema `:325-344` 只有 draft/ask/refuse；Apply 是生成后动作 | 新增独立 Brief 数据和宿主确认动作；不能只有“确认”按钮文案。 |
| 模型不问专业问题 | `general_authoring_agent_service.py:53,59,63` 与 `general_capability_authoring_v1.md:11,17,21` 仍要求专业歧义先问、明确即首轮生成 | 两处提示源与 shared rule 都更新，保留 #625 的拒绝无晋升、#626 的可选备注、#627 的可见缺口；不保留专业问答分支。 |
| 三项选择就决定全部 Skill/Workflow | 固定模板输入/台账 `templates.py:104-125`；目录绑定有多种 selectable_as | 三项筛平台路径，专业配置只忠实提取文本；不能凭 PPI/儿科关键词猜 variant 或规则。 |
| 五种对象各有已验样板 | TEMPLATES 只有两种单份 variant，状态 trial；批量有 executor 无模板 | prototype 可展示五项并标“原型”；接线据真实目录/角色开放，其他类别沿用现有创建方式。 |
| 旧 PPI workflow/表格轨可直接复用 | 旧 ProductRegistry 指向 clinical_table_batch；另有一般 deep_agent PPI 包 | 它们是不同资产，不继承旧临床轨或 PPI 专业规则；无已验通用表样板时如实说明。 |
| 批量能力不存在/单份可冒充批量 | 已有 fixed_batch_definition 与 batch_check_service，正式依赖已发布 child/wrapper | 复用现有执行和入口，不新造模板或自动发布链；缺依赖逐项说明。 |
| 病历附件可以加普通 input_schema 字段 | 模板 `:114-116` 拒额外字段；`patient_record_skill_input.py:44-84` 使用 supplementary_files | 使用已存在运行时附件通道；V2 batch 不支持 supplementary_files（`:48-49`），不从单份支持推导批量附件也支持。 |
| “没有依据就按常识判断” | 模板 `:11-17`、prompt `:1337,1358` 要未核实说明/药师复核；原报告 gate 仍有效 | 提醒效果差，未说明标准不生成硬结论，不补专业阈值，不改证据规则。 |
| 范例管理员已有增改入口 | Library PATCH 不改正文；样板为代码、资产包有执行内容 | 复用上传/预览/归档 JSON 数据，新增消费接线；门控不可用就报告依赖。 |
| 把描述保存在聊天即可无遗漏 | 回合 conversation 截2000；prompt 上限8000 | 完整 Brief 独立保存和展示，装配超限显式失败；不做摘要补丁。 |
| current 可用/校验通过代表需求全覆盖 | validate_candidate_for_session 校验结构、资源/目录，不看逐条用户要求 | 新 coverage 只对真实执行目标验存在/身份，语义由用户/验收者核对。 |

另一个现有接线风险：单份模板可选关注输入名是 `focus_scope`（`templates.py:21`），固定批量只映射名为 `focus` 的子输入（`encounter_batch_workflow.py:28-29`）。本稿不顺手改批量 runtime；将来要承诺“本次专业范围通过批量运行时关注输入传入”必须先在原批量范围独立复现/确认。专业要点固化在 child prompt 是另一条路径，不能宣称上述运行时字段已经对齐。

## 4. 拟议改动清单（file:line）

以下均为**以后经确认才修改**；行号指当前读到的锚点，不是本轮 diff。新文件没有现有行号，标新增。

| 文件与锚点 | 最小改动 | 改变的验收指标；延后影响 |
|---|---|---|
| 新 `tasks/platform-capability/skill-brief/prototype/` 下 `index.html`、范例 JSON | 无后台、无模型的可打开静态原型；人工预制复述、编辑和确认状态，标注模拟 | 2 人能独立写完；未过此门不要把猜想接进产品。 |
| `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx:88-115,208-267,300-399` | 换业务选择、说明、范例、自由文本；“生成”改为先复述；不让用户选技术运行类型 | 减少写作卡点；不改则仍首轮构建。 |
| 新 `SkillBriefEditor.tsx`、`SkillBriefReview.tsx`（同目录） | 展示自由要点、原文对照、陈述提醒/缺口；直接编辑及显式确认 | 忠实/可核对；不做则只能靠聊天文本猜确认。 |
| `frontend/src/components/skill-studio/authoring/AuthoringSessionPanel.tsx:145-180,276-299,352-427`；`AuthoringCandidateView.tsx:95-143` | 对照 Brief 与执行目标显示逐点覆盖；编辑后 Apply 失效；继续复用候选编辑/diff/undo | 确认过期Apply=0，遗漏可见；不修改则生成后无法逐条检查。 |
| `frontend/src/lib/api.ts:4514-4646,9757-9778` | Brief/coverage TS类型、明确动作 API；范例复用 Library 读取 | 前后端版本/hash一致；避免把确认塞进普通 message。 |
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx:328-360` | 最小入口接线与旧入口标识，保持 revise owner；不重做全导航 | 新 Brief 能到达；不顺带改临床旧 runtime。 |
| `backend/app/schemas/general_authoring.py:316-344,431-520` | 新 Brief/用户编辑/确认结构，强校验；不强加专业固定字段 | 引用、版本、确认可验证；旧接口兼容须明确。 |
| `backend/app/api/v1/general_authoring.py:298-447` | 同一 router 加 Brief 动作，复用 ACL/错误码；turn/candidate/Apply 不绕确认 | 未确认生成=0；不改则可经旧回合跳过按钮。 |
| `backend/app/services/general_authoring_session_service.py:1145-1291,1433-1466,1480-1531,1701-1787,1824-2099,2102-2272,2386-2523` | 完整 Brief保存/公开投影、目录路由、隔离复述阶段、确认后调用原构建、覆盖检查、修改/undo/Apply一致性 | 忠实覆盖与平台路径；不造执行者。 |
| `backend/app/services/general_authoring_draft_store.py:394-418,428-536,611-652` | 在已有 CAS/lease 增 Brief revision、确认失效、迟到检查；新会话幂等比较需含 Brief输入hash | 并发不串需求；当前 create_session 重放只比较 object_type/operation，不能原样沿用来代表同一 Brief。 |
| `backend/app/services/general_authoring_agent_service.py:49-75,497-625`；`general_authoring_session_service.py:1332-1361,1790-1821`；`backend/app/llm/prompts/tasks/general_capability_authoring_v1.md:1-25` | 去掉专业追问和首轮生成；两条 Skill入口及V2用一致业务规则；复述不可调用候选编辑工具 | 专业追问/擅自补写=0；仅改 md 不影响会话构建内嵌提示。 |
| `backend/app/services/general_authoring_service.py:247-365,571-585,864-899,1307-1418` | one-shot专业规则一致；新session Apply带宿主Brief/coverage到现有authoring meta并核对实际执行prompt | 应用后可回查；不把receipt只留Redis。 |
| 新范例JSON资产；现有 `library.py:833,1627,1917` / `frontend/src/lib/api.ts:3450,9768` | 使用原资料库 CRUD/读取，不修改 Library 引擎；创建侧加载schema校验 | 5范例可维护；没有部署资产只显示清楚的加载缺口。 |
| `backend/tests/unit/test_general_authoring_clarify_refuse.py:1` 及既有 session/API/material/V2 测试；新 Brief测试 | 调整专业ask旧预期，保留host拒绝/目录/取消/预算；新增确认/覆盖反例 | 新决定真正生效且不回退原门。 |
| 新 `tasks/platform-capability/acceptance/skill-brief-set.v1.json`、评分入口；`backend/tests/unit/test_assistant_eval_harness.py:1` 的共享纯函数回归 | 18例分阶段验收，catalog/gap逻辑复用；旧题集/历史分数不覆盖 | 新口径能复现；旧professional clarify不再作通过条件。 |

## 5. 实施顺序与边界

每片启动前重读 HEAD/dirty与owner行号，冻结当片目标；不得把本计划当作 commit/push/release授权。

| 顺序 | 当片交付与停止条件 | 必要性/未做后果 |
|---|---|---|
| P0 静态原型（第一片） | 仅 tasks 下 HTML+外部JSON；五对象、三组选择、自由文本、提示、5对照例、预制复述/修改/确认。零 API/零模型/零上传；复述标“演示示例”，未知自由文本可人工模拟，不用关键词假装模型理解。2用户试填后记录卡点/选择最终文案 | 先验证用户写得出、懂区别；页面行为没验证不能把后台接线当产品答案。 |
| P1 冻结契约与小集、范例读取 | 基于试填确定选项；18例gold，Brief/confirmation/coverage schema；核实系统文件夹功能，复用CRUD验证增改读回；补路由fixtures | 提前固定验收防止按实现倒写gold；不先建新服务。 |
| P2 后端复述与确认门 | 现有session/store支持完整Brief及用户编辑；复述只有独立输出工具；mock证明确认前无候选、过期/取消/重放不晋升；平台缺口可见 | 关闭“文字确认被当生成许可”和并发错配链。 |
| P3 生成与覆盖 | 确认后接原Skill/V2构建；宿主保留专业原文进执行prompt，targets/metadata检查；手工编辑、undo、Apply走同门；数值脚本最少反例 | 防复述正确但生成遗漏/Apply不同版本；不改运行算法。 |
| P4 产品UI接线 | 原型经过试填的组件接P2/P3；目录失败/试用/资料缺口明确；业务语言显示覆盖、确认、草稿应用；门禁DOM回归 | 不让后台具备门而用户仍走旧立即构建路径。 |
| P5 比例合适的真实验证 | 经单独授权才模型生成5详细例+2真实脱敏例；逐点人工核对，member/admin分开；记录实际耗时/调用而不改模型策略。运行/发布仍原流程独立批准 | 创建mock不能证明模型忠实；7个样例足以检查这次变化，不预设全量benchmark。 |

**Now**：P0先行；验证后再确认P1–P5接线。静态原型不写生产目录、不调用后台。正式接线仅入口、创建协议数据和原会话扩展；需要可复用已发布 child 的批量意图展示依赖，沿用既有批量功能。

**Later**：全套卡片美化、按科室自动推荐、历史好Skill自动挖范例、从已有Skill复制新对象、批量创建样板及自动child/wrapper准备、在线范例正文编辑器、将新覆盖门推广到所有包导入/非创建编辑器、大规模模型回归。

**Not needed**：固定六栏、逐轮专业问答、模型代写专业标准、第二个范例/目录服务、数据库新表、runtime迁移、全局模型/预算/发布策略修改、旧Skill清理、自动HIS写回。

## 6. 测试计划与风险

本节均为拟执行，**本轮没有运行**。

- P0人工：打开静态HTML、键盘操作、窄屏可读、自由文本/例子不丢、改选择不覆盖原文、清楚识别模拟。2位试填人分别完成一份；只记录脱敏卡点与获得同意的结果，不自动记录创建请求。
- P1–P3后端：复用现有fake LLM/Redis单测。重点反例是复述同时请求set_skill_spec、模型伪造confirmation/coverage、原文否定/单位改写、2000字后要点丢失、8000字装配溢出、同一request_id不同Brief、确认后选择变更、目录变更、取消后迟到、人工candidate改专业prompt、undo回旧candidate、过期/未确认Apply、metadata与实际prompt不符。
- 路由contract：单份两个variant、member试用阻断、批量精确已发布child/wrapper依赖、默认文本与文件处理差异、独立表与患者补充表、reference/data_source/supplementary_files区别、V2批量附件拒绝、不可用外部操作和写回。只验证既有边界，不要求补齐缺能力。
- 范例contract：唯一active资产、schema/revision、五场景、空数据/重复资产/截断/不可读、管理员上传新版本归档旧版读回、member无写权；不将例子绑定为判断依据。
- 前端：新增Brief DOM测试并复用 `AuthoringApplyDirtyGate.dom.test.tsx`、`AuthoringWorkflowFlagGate.dom.test.tsx`、`AuthoringOperationCatalogGate.dom.test.tsx`、`authoring-user-language.test.ts` 与目录DOM；检查确认门、自由要点、缺口显示及无技术类型选择。执行受影响测试与 `npx tsc --noEmit -p .`，不为此默认跑全仓测试或生产build。
- 有DB的Apply核对仅使用专用loopback `*_test` 库，运行前核实当前测试bootstrap/环境，不写主库；与并行工作隔离。mock写入与实际数据库读取分开报告，不报未执行计数。
- 真实模型验收先人工gold，再7份生成；若生成覆盖失败，定位原文→复述→构建→落盘→执行目标在哪丢失，不反复加专业追问提示。连续三次动作未改善同一指标就回看原因链。

| 风险 | 必须采用的控制 | 此片不扩做 |
|---|---|---|
| 粗略内容仍有差结果 | 正反例+陈述提醒、无专业补写、用户自己编辑；区分提示与硬判 | 专业咨询对话/自动默认标准 |
| 模型整理时改了专业含义 | 原文span/quote、完整全文、用户确认、gold与人工审查；生成实际保留原文 | 第二个模型裁判或声称字符串检查证明医学正确 |
| 原文在prompt但脚本未执行要求 | coverage按执行路径核对；涉及计算/匹配只用对应合成反例和人工检查 | 通用“所有自由脚本正确”证明系统 |
| 原文/要点影响提示执行或绕平台权限 | 专业文本与平台规则分开装配，权限/目录/发布继续由宿主决定；模型不能写确认/批准 | 改现有运行证据门或增加万能guardrail |
| 试用能力在好看UI里被误当上线 | 页面角色投影、明确试用/依赖/不可选；原型全程标演示 | 翻转accepted或解除member限制 |
| 范例资产在院内部署不可读 | 先核门控/ACL/资产初始化；不可用明确报告，不能成功加载空内容 | 静默修改flag或部署政策 |
| #625–#627规则与Brief分歧 | shared rules、内嵌session提示、一次性prompt一起核对；保留原host拒绝与可选备注 | 将旧专业ask金标准继续算回归成功 |
| 老会话/既有修订被误迁移 | 新Brief会话显式模式；老入口兼容标明，new candidate/Apply共门 | 批量改历史版本、归档旧Skill |

## 7. 待确认的具体选择与交付状态

本稿保留已决定的“自由写专业内容、模型不问专业问题、少量点选、效果提醒+正反例、无固定表单”。尚需确认的是实现选择：三组平台选项的原型文案；5组范例先由维护者起草再由用户/药师审核；范例采用现有资料库JSON上传/归档维护；新增Brief确认和逐点覆盖采用上述现有session扩展。

依 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md:27` 的“**未确认前不得进入实现**”，本轮停在完整可审阅计划；这是协议要求，不是用户已经批准P1–P5。静态原型也尚未制作，试填、真实模型和上线结果均未宣称完成。

**READY（规划核实与补全完成；实现、业务验收与发布未执行）。是否确认下一步只做 P0 静态原型，试填后再决定正式接线？**
