# 创建能力改版第 1 期实现计划

状态：READY（供 Claude 审查的计划；不是实施或上线验收结论）

日期：2026-10-09

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authv3`

分支：`feat/authoring-v3-phase1`

实读 HEAD / origin/main：`8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`。

## 1. 冻结目标与完成条件

目标只有一个：普通用户能按七栏写出自己的工作方法，保存并回来继续，经确定性拼装、正式候选/apply、真实试跑和现有发布链形成一个可运行的能力；默认入口采用已认可样板的能力模式。

输入：用户七栏原文、能力名称、六类随附文件、用户有权选择的知识库依据。输出：保存的表单、用户原文组成的 SKILL.md、未发布精确版本、检查项清单、试跑记录、发布版本和简化详情。这里改的是平台创建界面与接线，不创建某个医学 skill，不选择某份指南或规则作为默认医学资产。

正确性与验收条件：

1. 只有用途、输入、输出三栏必填；检查项、步骤、依据说明、注意事项可以为空。名称允许先用“未命名能力”保存，在生成前确认名称，不增加正文必填栏。
2. 同一份已保存输入产生相同正文和文件路径；七栏原文的字符、顺序、空行、代码块均保留。AI 不写正文、不写 README、不写脚本、不决定配置或硬拦理由。
3. 保存成功后，关标签页、换浏览器或 Redis 会话过期，仍能从“继续填写”读取原文、文件归类与依据选择；过期不能变成“请重新填写”。未点生成不得出现 skills/skill_versions 业务记录。
4. 生成必须调用现有 `create_session → submit_candidate → apply_session → apply_session_candidate`；得到 `skill_id + version_id`，版本未发布。重试、重复点击、恢复会话不能重复创建能力。
5. 试跑针对上述精确版本，运行记录为 `studio_eval`；结果与输出样例并排。失败、取消、仍在运行、版本变更、输入修改均不能在本表单里继续发布。完成不等于专业正确，须人工核对。
6. 发布使用现有 publish owner 与不可变快照；发布确认必须勾选“我已看过检查项和试跑结果”，发布后能力详情显示真实文件、版本、运行记录和专业编辑入口。
7. 能力页“创建能力”进入新表单；原 `/skill-studio/ai-create` 仍可用，名为“专业模式”。无模型、预算、证据门、全局权限或运行轨变化。
8. 当前真实环境做不了的操作必须显示具体原因；目录预览不能把未落目录的二进制画成已落目录。实现验收至少完成一条不依赖脚本的真实闭环；依赖文件沙箱的例子若环境不可用，记录环境阻塞，不能用假结果验收。

硬判范围：字段完整性、路径/配额/编码、资源 ACL/就绪、当前能力选择可用性、候选结构、原文保留、精确版本及发布校验。非硬判范围：临床规则正确性、自然语言矛盾、遗漏的专业要求、任意自然语言能否执行；第 1 期不给 AI 批注。证据要求：沿用所选 runtime 的实际引用、结果合同、完成合同；随包 references 不是知识库原文证据。

## 2. 原因与现场事实

### 2.1 原因链与最短路径

当前默认创作入口是需求确认加模型生成；`/skills/{id}` 是占位，已有编辑器/资源/版本/运行能力分散。直接把样板假数据换成聊天生成接口会继续让模型写正文，也不能解决保存恢复和版本一致性。

最短路径是：新增表单状态与确定性编译薄层，提交已有手工候选入口，再复用 apply、已保存版本试跑、publish。不要复制样板的假 API、假批注、假运行或本地 ZIP；不要重建运行器、发布系统、文件库、证据规则或详情数据库。

现场发现的两个必要增量：

- `general_authoring_draft_store.py:AUTHORING_SESSION_TTL_SECONDS` 为 24 小时，`CapabilityAuthoringShell:writeSessionId/readSessionId` 仅保存 sessionStorage ID，生成前本地正文不能跨浏览器恢复。需要持久表单，不能扩大旧 Redis TTL 冒充持久化。
- `general_authoring_session_service.py:confirm_brief` 最后调用 `run_turn`，不是纯确认。新表单不能原样调用它。复用 `make_brief` 的缺口检查与确认/hash纪律，但表单确认后提交确定性候选，不进模型写正文的 turn。

### 2.2 已查询事实源与证据等级

本轮实读 AGENTS.md 的 Decision and Execution Standard、`00_READ_FIRST_FOR_CODER_CLAUDE.md`、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`、能力来源索引及架构相关章节。实读三份 `.codex-out/authoring-v3-*.md`，其历史 GET 和代码结论均回查当前 owner，不作为本轮已运行证明。

样板实读：`yxdp2-wt-authproto` / `proto/authoring-v3-clickable`；该工作树 HEAD 为 `76ac7816636cd85b43fafb2bcd68addeac80ef5c`，样板文件位于 `frontend/src/app/(admin)/skill-studio/proto-v3/`，说明为 `tasks/platform-capability/authoring-v3-prototype.md`。采用其能力模式栏目、文件角色、目录/结果布局、发布核对句；不合并该分支。流程模式、下载目录包、直接编辑所有包文件等样板效果按本计划分期边界裁剪。

2026-10-09 本轮仅业务 GET，无上传/创建/试跑/发布/模型调用或服务启停。当前本地开发 API 无需另行登录即可返回以下数据；不改变认证设置。原始 GET 位于 `/tmp/authoring-v3-plan-live/`，临时文件不作为仓库依赖。

| 查询 | 本轮结果 | 计划用途与限制 |
| --- | --- | --- |
| `GET /api/v1/general-authoring/readiness` | 200，authoring_ready=true，当前 route 为 qwen3.8-27b | 仅记录现有路由，不指定/修改模型；不证明整理调用成功 |
| `GET /api/v1/skills/runtime-capability-catalog` | 200，revision=`59dd8d28c4076e5d894a563c4d90448fc64a08d0602274f130f9f85d3f46b02f` | input.file 可选；KB/病历 host tools 有声明；operations.connections 为空。按真实 actor 重新读取，不固化此清单 |
| `GET /api/v1/general-authoring/brief-options` | 200，single/batch/table/question/document 当前 available | 是旧结构化创建路径库存，不等于七栏能自动推导这些路径 |
| `GET /api/v1/skill-platform/products` | 200，11 项 | 产品创建 owner 已有；本期不修改临床产品入口或规范 |
| `GET /api/v1/skill-normalize/method-types`、`/capabilities` | 200，13 / 23 项 | 临床 method 与可组合能力库存；不拿临床 serializer 当通用包 |
| `GET /api/v1/skills`、`/skills/packages` | 200，3864 / 75 项 | 现有能力/package 库存；未拿同名能力当绑定或复用基线 |
| `GET /api/v1/kb/documents`、`/rule-assets/collections` | 200，25 文档 / 7 集合 | 已查实时资产；本任务不选业务文档。将来用户自行选；规则消费仍只认 published |
| `GET /api/v1/settings/sandbox-packages` | 200，backend=none，management_enabled=false | 文件/脚本运行验收有环境风险；不启动或恢复沙箱，不放宽 preflight |

8000 监听进程 `lsof -d cwd` 为主工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`，不是本分支。因此 GET 是“当前环境快照”，本分支代码是“接线事实”；未声称运行环境已加载 `8d7a0da37`。实施前重查二者，不据本轮 GET 跳过本分支验收。

### 2.3 平台路由、库存与复用结论

主轨采用现有 `general_flexible / general / package / deep_agent / tool_runtime_v1`，创建 owner 为 `general_authoring_service.py:_apply_deep_agent_skill`，运行 dispatch 为 `skill_run_service.py:stream_skill_run → general_task_service.py:_execute_deep_agent → deep_agent_tool_runtime_service.py:run_tool_runtime_agent`。不是实验 Node authoring，不新增 runtime adapter。

| 库存/能力 | 当前 owner（仓库相对路径:函数） | 结论 |
| --- | --- | --- |
| 产品、method 与路由 | `backend/app/services/skill_normalizer/product_registry_v1.py:get_product_registry_v1`；`registry.py:list_method_type_registry_entries`；`backend/app/schemas/skills.py:RuntimeAdapter` | 复用声明与实际 dispatch；本期不创建新的产品族或运行轨 |
| 创建会话/候选/幂等 apply | `backend/app/services/general_authoring_session_service.py:create_session/submit_candidate/apply_session`；`general_authoring_service.py:apply_session_candidate/_find_existing_apply/_find_existing_revise_apply` | 复用；补表单来源与恢复薄层 |
| 包存储与快照 | `backend/app/services/local_skill_package_service.py:import_local_skill_package/materialize_local_skill_package`；`skill_snapshot_service.py:create_version_snapshot` | 复用文本包导入、路径安全、发布 bytes 快照；不另存一个运行目录体系 |
| 知识资料绑定 | `backend/app/services/general_authoring_service.py:_resolve_resources/_bind_resources`；`kb_service.py:list_skill_bindings` | 复用正式资料筛选、ACL、ready、skill级绑定；不复制知识库到 references |
| 检查清单 | `backend/app/services/general_authoring_session_service.py:_organize_table_checks`；`backend/app/schemas/general_authoring.py:TableChecksOrganizeOutput` | 复用 exact route、结构 schema、source_quote 校验，扩展成可用于七栏 checks 的受限整理 helper |
| 硬规则 | `backend/app/services/skill_brief.py:make_brief/route_errors/coverage_for/choice_errors`；`general_authoring_session_service.py:validate_candidate_for_session/validate_skill_candidate`；`runtime_capability_catalog_service.py:build_runtime_capability_catalog/validate_catalog_selection` | 复用，新增栏目映射与固定理由呈现；不写新规则引擎 |
| 文件样例/模板与预览 | `backend/app/api/v1/library.py:upload_library_files/download_file/get_file_text_preview`；`frontend/src/components/library/LibraryFilePreviewDialog.tsx:LibraryFilePreviewDialog` | 复用上传、持有 file_id 与预览；binary 不自动进 bundle |
| 能力/版本/资源详情 | `backend/app/services/skill_service.py:list_skill_versions`；`skill_resources_service.py:get_skill_resources`；`skill_package_service.py:list_skill_package_files/read_skill_package_file` | 复用，补精确版本读取，保持原有 ACL |
| 运行/试跑/发布 | `backend/app/api/v1/skill_test.py:api_preview_saved_version/_project_saved_version_preview`；`backend/app/api/v1/skills.py:publish_skill_version`；`skill_service.py:publish_version` | 全部复用，不新增运行/发布后端 |
| 业务 skill、package/template、知识/规则选择 | repo 的 `backend/app/chart_platform/method_packages/`、`storage/skill-templates/`、`backend/app/data/skill_templates/` 已现场列举，DB 库存如上 | 不创建/不默认选；现有临床包不是通用表单默认正文模板 |

证据边界：`deep_agent_tool_runtime_service.py:run_tool_runtime_agent` 调用 `kb_citation_audit.py:audit_kb_citations`、`evidence_contract.py:validate_result_json_evidence_contract_content` 和 `launch_contract_service.py:finalize_runtime_completion`，结构结果/token机制仍按已选合同生效。本期不降低证据配置，不将“清单已整理”“流已结束”“候选有效”说成答案正确。

## 3. 接线与数据设计（拟新增，不是现有接口）

### 3.1 保存与正式创建的分工

拟新增 `backend/app/services/authoring_form_service.py`，只负责表单持久化、受限整理、确定性编译和调用正式创建 owner。`frontend/src/components/skill-studio/authoring-v3/` 放表单、目录、试跑对照薄组件；路由建议 `/skill-studio/create?draft_id=...`。专业模式保留现有 URL。

状态：填写 → 保存的输入 revision → 已编译候选 → apply 得到未发布 version → 试跑 → 用户核对 → 现有发布。输入改动立刻令编译结果、清单确认、试跑核对失效；保存不需要 authoring model ready，生成中的整理步骤才使用现有模型资格检查。

PG 是表单原文和恢复锚点的唯一持久事实；Redis 继续是正式创建会话 CAS/lease owner。不把浏览器 localStorage 当唯一存储，也不将整个聊天会话永久双写到 PG。

### 3.2 必要 DDL

拟新增一张 `authoring_form_drafts` 表，由 `backend/app/core/database_pg.py` 声明并走现有 `init_pg_tables`/幂等迁移模式。没有新数据库、服务或后台清理器。

| 字段/约束 | 用途 |
| --- | --- |
| `form_draft_id UUID PK`、`owner_user_id String NOT NULL`、`create_request_id UUID NOT NULL` | actor 来源于服务端；`UNIQUE(owner_user_id,create_request_id)` 防重复保存 |
| `schema_version String`、`revision Integer >= 0`、`form_json JSONB NOT NULL` | 七栏 raw strings、名称、文件角色/ID、依据 IDs；允许未完成正文。CAS 防多标签覆盖 |
| `generation_json JSONB NULL` | 固定 assembler_version、source_revision/hash、catalog_revision、checks及确认hash、宿主 session_id、候选hash、apply_request_id、apply结果精确skill/version、试跑run_id关联。不能由客户端写这些字段 |
| `state String`、`created_at/updated_at timestamptz` | `editing/generated/applied/published/archived`，用于继续入口；state 是 UI 投影，published须读正式版本事实 |
| `INDEX(owner_user_id,state,updated_at)` | 只列本人表单；不进入现有可运行能力列表，不扩展全局能力库类型 |

理由：Redis 24h 与 sessionStorage 不满足持久“回来继续”；PG 实验 `authoring_drafts/authoring_draft_revisions` 虽存在，但由 `agent_authoring_revision_service.py:create_authoring_draft` 的实验 flag、department 和 qualified candidate schema约束，不能存缺栏表单，也不能借此启用实验轨。单独表单表比修改实验合同或污染 skills 草稿更小。

迁移：仅加表/索引，无旧数据改写、无旧会话自动迁移。用空 PG 和已有 schema 的隔离 PG 各执行一次，再重复执行证明幂等；schema shape/列默认值测试。回退应用代码时保留表和用户数据，禁止 DROP/清空；不把旧 24h 草稿宣称迁移成功。

### 3.3 拟新增 API 与现有 API 的关系

所有表单接口沿用 member authoring 权限和现有 Skill Studio feature gate；owner 检查不因知道 ID而绕过，admin不默认为他人填写。范围限定本人的创建状态，不新建共享草稿权限。

| 拟新增接口 | 请求/响应与边界 |
| --- | --- |
| `POST /general-authoring/forms` | create_request_id；创建空/部分表单，返回form_draft_id/revision；无模型、无业务skill写入 |
| `GET /general-authoring/forms`、`GET /forms/{id}` | 本人分页最近未完成表单/详情；恢复不需 sessionStorage，不泄露正文或物理路径到列表 |
| `PUT /forms/{id}` | expected_revision + form fields；原子保存，409不覆盖，422不截断原文；文件 IDs需ACL，缺未ready依据可以保存，但生成前拦 |
| `POST /forms/{id}/prepare` | expected_revision；确定性校验/预览，必要时仅整理checks；返回prepared hash、硬缺口、真实配置、清单与原文引用，无apply |
| `POST /forms/{id}/generate` | expected_revision + prepared_hash + 清单核对hash；复查当前catalog/ACL，复用正式会话手工candidate/apply；返回精确skill/version；不是旁路创建接口 |

URI 均相对于 `/api/v1`，落在现有 `backend/app/api/v1/general_authoring.py`；配套请求 schema/API TS 类型增量。prepare/generate 必须注明为本计划拟新增，不引用为本轮已调用成功。

文件上传继续 `POST /library/files/upload`，选择依据继续 `EnhancedFilePicker(referenceDocumentsOnly=true)`。文件归类只是 form_json 的 asset role，不滥用 `AuthoringResource.role=data_source`，避免上传样例就自动建 SQL 表。删除表单里的文件只解绑表单，不删除共享 library 文件。

### 3.4 七栏拼装与配置的确定性规则

顺序固定为样板的 `purpose/input/checks/steps/output/basis/notes`，标题固定为“用途 · 什么时候用 / 输入说明 / 检查项和判断规则 / 处理步骤 / 输出要求 / 依据资料说明 / 注意事项和举例”。

正文规则：固定 `# 能力名称`，依次固定 `## 栏目标题`，接该栏 raw string；空的选填栏保留标题与空内容，不加入模型补写、默认临床规范或“（未填写）”执行指令。只在栏间增加规定分隔换行，不 `.strip()`、不归一化用户内部换行、不根据例子或文件内容改写。UI预览、候选system_prompt、落包正文必须一致。

新增 `authoring_form_assembler.py:assemble_form_candidate`（拟），服务器是唯一拼装owner。prepare只对固定通用路径调用`make_brief`（宿主固定question/runtime/text/multiple_steps=false）读取平台缺口；不从原文猜object/表格/病历选择，不给正式session挂一个伪造的旧brief。旧`coverage_for/choice_errors`依赖用户显式的旧选择与`retained_block`，不能声称天然覆盖七栏；form session仍走现有无brief手工candidate入口，新增的source revision/hash与完整原文校验承担表单保留检查，catalog/candidate/ACL/apply校验照常运行。专业模式brief行为不变。前端实时预览用同一份版本化标题/映射规范，生成预览最终以服务器结果为准；不用另一套“看起来相同”的自由拼装。三组含边界空白/CRLF/中文标点的 golden 输入核对前后路径与原文。

现有 `_apply_deep_agent_skill/_stage_deep_agent_package` 用字符串插入YAML name并 `.strip()` 正文。对form来源，扩展一个窄的统一包入口serializer：用YAML安全序列化名称，只包装frontmatter，保持编译正文，create/revise共用；专业模式原有结果保持兼容。不允许用户七栏内容提供runtime frontmatter覆盖宿主配置。

配置只自动生成已有通用合同：`runtime_mode=deep_agent`、`execution_protocol=tool_runtime_v1`；通用补充输入为现有可选textarea字段（不制造必填文字以阻止纯文件试跑），运行文件经既有 `input_files`，输出默认现有text result contract，description来自用户output原文，声明的KB工具以live catalog/授权绑定为准。复用 `_input_schema/_output_schema/_draft_skill_config/_normalized_draft_tools/_new_deep_agent_policy`，不写模型id、max_steps/max_tokens或预算覆盖。

**限制必须在生成前展示**：七栏自由文本不能确定性推导JSON keys、一次住院契约、表格分组/逐对象审核合同、任意文件格式的必达合同。AI清单也不用于暗中选择这些合同。第1期普通表单生成通用能力，按原文执行并由用户试跑核对；“页面文字结果/实际产生的文件”不等于已配置专用处方报告或强制Excel交付。需要现有专用合同的用户可进专业模式；不把样板的15条处方假结果作为通用输出保证。此次不增加对象/输出模式选择器或另一条表格创建轨。若审查要求第1期自动配置专用合同，须先明确结构化输入来源再重新收敛方案，不能在实施时悄悄加AI正文/配置生成。

知识库资料仍为 live_bound_document，不伪造版本冻结。对判断型内容，复用 `evidence_floor_service.py:validate_evidence_config` 和现有normalizer/validator的最低要求；不从检查项原文猜临床阈值，也不将默认通用text合同宣传为专业结论安全担保。界面明确核对义务。

README：未上传使用说明时，用固定标题+input/output原文生成；上传UTF-8 README文字时原文作为README，最多一份；冲突让用户选择，不能后上传静默覆盖。平台配置显示只读投影，实际配置持久化在现有version/package字段，不创造名为“平台生成的配置”的假包文件。

### 3.5 文件角色与二进制边界

| 用户角色 | UTF-8文本第1期落点 | 二进制/非UTF-8第1期行为 |
| --- | --- | --- |
| 输入样例 | `assets/samples/input/{name}` | library保真保存file_id；可按file_id试跑；明确“保存在文件库，尚未进入目录” |
| 输出样例 | `assets/samples/output/{name}` | file_id持久引用，复用library预览/下载对照；不把bytes转字符串写bundle |
| 模板 | `assets/templates/{name}` | library持久引用；不能宣称已挂载到/work或可按相对路径打开。需求依赖目录模板时拦该路径并说明第3期缺口 |
| 参考文件 | `references/{name}` | library持久引用；不当依据绑定，不声称可用bundle路径读取 |
| 脚本 | `scripts/{name}` | 仅接受现有支持的文本脚本后缀；二进制可保存待处理但不生成可执行文件，要求移除/改成支持文本才能生成 |
| 使用说明 | 根`README.md`（一份） | 非文本可以保存待处理，不能伪装README；生成前要求改文本或使用固定README |

文本走现有 `BundleFile(path,content)`：≤32份（含自动README）、每份UTF-8≤262144 bytes、总≤1MiB，先校验再提交；保留禁止路径/文件校验与包扫描。library原文件仍保留，包正文只使用已核对完整内容。`get_file_text_preview`有截断和宽松解码，不能拿它的截断/乱码结果写包；新form helper须用既有ACL resolver读取原bytes并严格decode/完整计量。文件名仅取安全basename；大小写碰撞、同角色同名、重复README、SKILL.md/配置保留名、../、绝对路径、隐藏/secret路径一律明确拒绝，不自动重命名覆盖。

sample/template/reference绑定可复用现有sample语义，但须注明不是精确版本文件快照。输入样例仅作试跑选择，不自动作为“输出格式参考”注入正式运行。binary角色引用保留在form及该版本authoring_meta中（宿主写入，不让模型构造）；没有稳定bundle落点的资产只显示“外部文件”，目录树另列待支持项，不能以完整包名义发布。

二进制按目录复制/跨版本继承、普通版本原目录ZIP留第3期；现有import-local能收bytes，**不等于现有candidate/apply已接通file_id到bundle的复制**。本期不用一次包导入materialize绕过正式candidate/apply，也不用 `library.py:upload_skill_script` 写当前已发布目录。用户确实依赖binary路径时保留原文并拦生成；不删除要求后冒充完成。

### 3.6 幂等、恢复与改稿

generate为已保存form revision保留宿主管理的稳定generation身份，内部session_id与apply_request_id在第一次调用前持久记录。以form行的CAS/短事务锁原子保留该身份，模型调用不持有长事务；同revision竞争者读取同一身份，再复用正式session lease，不能各自分配会话。生成过程中保存的新revision不得覆盖旧generation的apply锚点，旧结果只关联原revision；新revision重新prepare。相同generation必须复用相同session/draft身份，不能每次new session令 `_stable_skill_code(draft_id)` 失去幂等。

Redis还在时复用其CAS/lease，不把表单revision当会话revision。Redis过期时，从form保存的编译源、编译版本、候选hash和宿主generation身份恢复**表单来源的会话**，先走 `_find_existing_apply/_find_existing_revise_apply` 查PG已落业务版本；已有结果只回读精确版本，不再次创建。没apply结果时重新验证ACL/catalog/route再恢复候选；不恢复旧active_turn/apply lease、不信客户端提供的内部字段。恢复扩展限定form来源，不改专业模式会话的TTL/行为。

正文/归类/依据改动形成新的form revision。已apply后的纯文本改稿用 `operation=revise` 和已记录的精确基线，走现有revise/apply；不修改旧bundle。revise不允许改skill级知识绑定（当前owner已有 `resource_change_requires_new_object`）；通过专业编辑的绑定入口处理并重新核对。外部binary绑定不具备不可变版本继承保证，不能用重新生成候选覆盖已有含binary的专业版本；此类基线给出第3期限制，保留“专业编辑”。

## 4. 六项实施范围与owner

以下都是待实施项。每项测试分层；N/A表示确实不涉及该层，不表示跳过所依赖的后端验证。

### 4.1 填写、保存、归类和实时目录

- 现有owner：`frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx:CapabilityAuthoringShell`；`SkillBriefEditor.tsx:SkillBriefEditor`；`skill-brief-examples.ts:loadBriefExamples`；`EnhancedFilePicker.tsx:EnhancedFilePicker`；`frontend/src/lib/api.ts:uploadLibraryFiles`；`backend/app/api/v1/library.py:upload_library_files`。
- 复用：Header/Main、Card/Button/Input/Textarea/Select/Dialog/Tabs/Tooltip、toast/loading/error和文件预览。引导与三类可切换写法参考样板，例子仅展示，切换不覆盖已写正文；不把实验样例临床内容当已审标准。
- 改：以新表单薄组件承载七栏；依据选择器限定正式reference，显示准备状态；离开未保存提醒、保存失败保留原文、409显示冲突后让用户选择重新加载，不能静默合并。
- 新增：FormPage/SectionFields/AssetRoleDialog/DirectoryPreview、本人最近草稿“继续填写”、3.2表及CRUD；本期不显示流程模式和AI分析批注按钮。右侧目录点击查看编译预览，小屏改上下布局。
- 数据/接口：仅3.2/3.3；上传用library，无新资产表。文件声明与上传完成分开，不把上传中条目保存为ready。采用明确“保存草稿”按钮，成功后才显示“已保存”；可保留本地编辑防误关但不宣称其已持久保存。
- 测试：单测必填/空栏/角色映射/冲突；PG owner、部分表单、保存重试、跨会话恢复、schema幂等；DOM七栏、例子不覆盖、6角色、Picker正式资料过滤、保存失败/409保文、binary外部标记、mobile目录；Claude浏览器走查填写→上传→保存→关页→重新进入继续填写。
- 风险/回退：已有library配额和ready状态与本表单角色不同；先保存引用、生成前复查。关闭新入口退专业模式，保留form数据，不能删除上传文件。

### 4.2 确定性草稿与检查清单

- 现有owner：`general_authoring_session_service.py:create_session/submit_candidate/validate_candidate_for_session/_organize_table_checks`；`general_authoring_service.py:_apply_deep_agent_skill/_stage_deep_agent_package/_authoring_meta/_session_draft_payload/apply_session_candidate`；`backend/app/schemas/general_authoring.py:SkillDraftSpec/BundleFile/TableChecksOrganizeOutput`。
- 复用：手工候选校验、schema、diff、CAS、apply幂等/事务、包import与materialize、未发布version、preflight；只整理检查项的exact route和逐字source_quote。
- 改：提取受限整理helper，输入仅checks栏原文，session route/provenance仍用现有owner；结果不得进入system_prompt替换原文。create/revise包入口用form serializer；为form来源新增原文/候选一致性验证与恢复身份，不宽松接受任意客户端“拼装成功”声明。`_create_general_version`当前写入完整SKILL.md到logic_notes，而runtime `_build_system_prompt`优先读logic_notes；必须核对form create/revise的实际模型输入与编译正文保留，不能只验包文件。宿主固有来源/安全提示沿用，不删除；不新增正文改写。
- 新增：assemble_form_candidate、prepare/generate薄服务与契约；检查清单展示与核对hash。checks为空不调用模型、不阻生成；非空整理失败时保留原文、显示失败并可重试，不伪造清单，不将raw按行冒充AI整理成功。已有“ask”返回仅提醒补清检查项，不增加正文必填规则；用户可明确选择只展示原文并核对后继续，UI记录本次未有AI清单。
- 数据/接口：form generation_json、现有authoring_meta增加来源/assembler/source_revision/hash和清单来源；正式candidate结构维持现有合同，任何额外form资产字段由宿主metadata承载。清单不是强制check_items/v1的替代品，不替用户生成医学规则或修改证据要求。
- 测试：单测正文逐字、空格/CRLF/代码块、YAML注入、path/UTF-8配额、相同输入一致、清单quote必须来自checks、不调正文生成、不调run_turn；PG仅生成1个skill+未发布version、重复apply、commit后Redis失败/过期恢复、revise精确基线不变；DOM预览/原文/清单核对与失败重试、binary不落目录；Claude浏览器对照原文与实际SKILL.md，刷新生成页核对同一version。
- 风险/回退：不同输入合同不能靠自由文本自动推出，遵守3.4限制。目录二进制未落点必须明示。新入口未默认前可独立合并；回退保留正式未发布version并可进专业编辑。

### 4.3 试跑、结果对照和发布确认

- 现有owner：`frontend/src/components/skill-editor/TestRunner.tsx:TestRunner`（savedVersionPreview/headless/onSavedVersionRunChange）及`SkillEditorPage.tsx:SkillEditorPage`；`frontend/src/lib/api.ts:requestSavedVersionPreviewStream/getSavedVersionPreview/publishSkillVersion`；`backend/app/api/v1/skill_test.py:api_preview_saved_version/api_get_saved_version_preview/api_cancel_saved_version_preview/_project_saved_version_preview`；`skill_service.py:publish_version`。
- 复用：`POST /skill-editor/{skill_id}/versions/{version_id}/preview-stream`、GET/cancel `/skill-editor/previews/{run_id}`，X-Run-Id、持久输出/实际artifacts与原文来源；既有Markdown/CheckItemsReport等按真实输出类型渲染，不假造处方逐项报告。publish继续 `POST /skills/{id}/publish {version_id,release_note}`。
- 改：薄试跑对照布局传精确skill/version与选中的input sample file_id；通用textarea输入保留实际用户输入，不能用样例文件名充当正文。右侧输出样例用现有library预览/文本预览，不将Office二进制decode为文字；不支持预览时给真实文件信息和下载。
- 新增：TrialCompare/PublishConfirmation；核对保存的清单、实际输出、目录限制、版本说明，checkbox未勾不能发布。使用范围只读展示当前权限，不新增visibility/share操作或改变发布权限。
- 数据/接口：无新运行/发布表与API；form只存owner合法run_id指向，恢复时重新GET核对run的skill/version/status/source；不存伪造success。版本/输入变化取消当前核对态，旧试跑可查但不能作为当前版本核对结果。
- 测试：单测发布资格（真实终态、精确版本、无失败、已核对）；PG preview标记studio_eval且不进入production列表、run ACL/版本、发布后snapshot hash与原文、原发布gate照常拒绝；DOM失败/取消/断流/无X-Run-Id/旧version、修改使失效、并排样例、checkbox和发布错误保态；Claude浏览器跑真实成功+缺输入失败+取消，检查原文依据入口与真实文件下载，完成确认后读实际发布版本。
- 风险/回退：流结束不是成功；按持久结果和既有completion qualification核对，不加新“成功”语义。checkbox是本入口人工交互要求，不扩大全平台发布gate。沙箱不可用不得假跑，见6；回退继续用现有编辑器试跑/发布。

### 4.4 能力详情简化视图

- 现有owner：`frontend/src/app/skills/[skillId]/page.tsx:LegacySkillDetailEntryPage`；`SkillEditorPage.tsx:SkillEditorPage`；`SkillResourcesOverviewPanel.tsx:SkillResourcesOverviewPanel`；`frontend/src/app/(admin)/skill-packages/[packageId]/page.tsx`的文件列表/预览；`backend/app/services/skill_resources_service.py:get_skill_resources/_load_best_version/_package_file_group`；`skill_snapshot_service.py:get_version_snapshot_detail/list_version_snapshots`；`frontend/src/components/skill-run/SkillRunDetailPage.tsx:SkillRunDetailPage`；`frontend/src/lib/api.ts:listSkillRuns`。
- 复用：现有技能/版本读取、package目录预览、快照manifest/版本比较、运行列表与详情；Tabs/Card/EmptyState；专业编辑直通`/skills/{id}/edit?version_id=...`，复用`skill-studio-navigation.ts:getLegacySkillStudioEntryHref/getSkillStudioEditorHref/withStudioReturnTo`，通用能力落提示词编辑器。当前`LegacySkillEditEntryPage`没有透传version_id，需补白名单query透传，才能由已有`SkillEditorPage`的requestedVersionId真正打开所选版本；不得链接写了版本却丢失。
- 改：替换占位，新增精简SkillDetailPage（拟）；能力文件/版本记录/运行记录。版本选择贯穿文件与运行记录，不混“最近发布版”数据。专业编辑不是内嵌复制一个编辑器；本期详情只读，直接编辑bundle文件留专业编辑/后续接线，不复刻样板内存修改。
- 数据/接口：优先组合 `GET /skills/{id}`、`/versions`、已有snapshots与package files；扩展`GET /skills/{id}/resources?version_id=`（不传保留旧行为），精确版本须属于skill，published优先version快照bundle，不从package原可变目录回退为另一版。只做现有service增量，无新详情表。
- 快照文字内容当前只向owner/admin开放，非owner `summary_only`仍保持。未发布版本package预览复用现有ACL；缺包/不可读就显示限制，不为了简化详情新增跨owner包内容读取API。历史binary只列manifest，不把`get_version_snapshot_detail`的errors=replace字符串当二进制渲染。外部文件引用按自身ACL，只在有该版本metadata时显示，不伪造历史完整目录。
- 运行记录现有owner为`backend/app/api/v1/skill_runs.py:list_skill_runs_endpoint → backend/app/services/skill_run_router_service.py:list_skill_runs`。本轮实读确认API及`frontend/src/lib/api.ts:listSkillRuns`均未传skill_id/skill_version_id；需为现有列表增可选精确过滤，SQL在count与分页前限定`production_skill_runs_view`对应skill/version，保留既有case/general/病历ACL；不以名称keyword或仅筛当前页替代。试跑另从form关联preview读取并标“发布前试跑”，不混生产记录。详情普通使用者仍按既有访问权限，专业编辑按钮按authoring权限显示。
- 测试：单测精确版本资源选择/manifest、404所属关系；PG published/draft/historical目录互不混用、非owner summary、规则仅published、运行分页版本筛选；DOM三tabs、版本切换/请求竞态、缺包/无记录、专业编辑和运行入口；Claude浏览器看一个既有通用能力与新能力，切两个版本、打开成功/失败运行，核对无权限账号。
- 风险/回退：snapshot full权限、package owner权限、skill资源可见权限不同，不统一放宽；旧能力无包可展示配置/版本/运行并告知缺文件，临床/流程专业编辑仍按既有路由，专用详情深化不在本期。回退页面保留专业编辑/运行入口。

### 4.5 硬规则拦截

- 现有owner：`skill_brief.py:make_brief/route_errors/coverage_for/choice_errors`；`runtime_capability_catalog_service.py:build_runtime_capability_catalog/catalog_for_authoring_session/validate_catalog_selection`；`general_authoring_session_service.py:validate_candidate_for_session/validate_skill_candidate`；`compatibility_scanner.py:scan_bundle`；`skill_service.py:_run_deep_agent_preflight`。
- 复用：host校验结果、实时actor目录、resource ACL与ready、路径配额、版本publish gate。prepare展示，generate/apply重新验证；catalog_revision变化重新prepare，不能用一小时前“可用”盖章。
- 新增：薄字段映射和固定理由字典，返回`code/field_keys/asset_id/message_template/owner_ref`。结构化确定性不支持的选择、明确绑定缺口才是“平台当前做不到”；环境/API查不全为“暂时无法核对，请稍后重试”，不宣布能力不存在。
- 原文里自动邮件/未接入HIS等要求：只有明确的肯定执行要求能映射到已知操作且实时目录证明不可用时用固定理由拦；“不要发送邮件”、说明性引用、已接入操作不能关键词误拦。无法确定意图显示“这项需求需人工核对”，不作AI批注。第一期不承诺理解所有自由文本；无硬拦写“当前未发现平台硬限制，请核对检查项并试跑”，永不显示“审查通过”。
- 邮件固定模板为“平台当前没有可用的邮件发送操作；请改成结果下载后人工发送，或由管理员接入后再核对”；HIS为“当前没有可用的所需院内取数操作；请上传所需材料，或由管理员接入后再核对”。有操作时改用真实operation资格校验，不沿用样板静态禁用结论。网页检索不是邮件/HIS，不从catalog host_tools未列出web就硬拦；回查`tool_runtime/network_tools.py`和实际运行可用性。
- 数据/接口：prepare结果投影，不建规则表、不改全局catalog；form来源原文保留guard是compile/hash校验，不能用AI source_quote覆盖率冒充专业语义审核。
- 测试：单测允许/缺失/未知目录、否定与说明性提及、绑定后操作、binary目录依赖、固定文案来源；PG actor/资源ACL、目录/操作在prepare后变更再generate被拒；DOM错误定位、保留原文、无通过标记；Claude浏览器对照当前catalog验证一条已知不可用要求与一条可用需求，改变原文后重新核对。
- 风险/回退：硬规则覆盖有限，不能作为通用语义承诺。拦截不能吞掉用户要求；保文并给具体修改方向。回退新UI/薄层，不禁用正式validator或把失败变成功。

### 4.6 默认入口与专业模式

- 现有owner：`frontend/src/components/capabilities/CapabilityLibraryPage.tsx:CapabilityLibraryPage`（canCreate、skill_studio flag及空态动作）；`frontend/src/app/(admin)/skill-studio/page.tsx:SkillStudioPage`；`frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`；`frontend/src/lib/skill-studio-navigation.ts`；路由登记`frontend/src/lib/product-capability-registry.json`，读取/守卫owner为`frontend/src/lib/product-capabilities.ts`。
- 复用：既有member/admin资格、Skill Studio flag、return_to与breadcrumbs；已有临床产品、流程画布和带`kind=workflow/product_id`的深链继续走专业创建。
- 改：能力页主“创建能力”直达`/skill-studio/create`，创作中心能力默认卡同入口；“专业模式”链接指向旧ai-create，不改它的聊天能力、临床路由或revision操作。新表单带“继续填写”本人持久草稿入口；不为form草稿新增能力库可运行对象类型。
- 新增：新路由登记和入口文案；没有新全局feature flag系统， rollout通过最后一个入口PR完成。
- 数据/接口：无DDL；只新增路由与3.3 client使用，不改产品registry为新的临床产品。
- 测试：单测/DOM默认链接、专业模式、临床/流程深链、return_to和role/flag、继续草稿；PG N/A（权限接口已在4.1验证）；Claude浏览器从能力页开始全程闭环，再验证旧专业创建可进入且原文恢复独立。
- 风险/回退：漏改空态或创作中心入口产生双默认；route ledger与测试核对。回退只把入口指回专业模式，保留可访问表单与用户数据。

## 5. PR顺序与规模

规模是预计改动范围（不含自动生成物），供审查拆分用，不是已写代码或时长承诺。每个PR有可验证交付、可独立合并；前置能力合并不代表默认入口启用。

| PR | 交付 | 依赖 | 预计规模 | 单独合并/回退条件 |
| --- | --- | --- | --- | --- |
| PR1 `feat: persist authoring form drafts` | 3.2表/幂等迁移、CRUD及owner/CAS、文件引用校验、TS contract | 无 | 中，5–8生产文件，约400–650行+测试 | API可独立验证，无默认入口；回退保留PG数据 |
| PR2 `feat: compile user-authored skill drafts` | assembler、prepare/generate、受限checks helper、form-only确认/原文guard、稳定session恢复、正式candidate/apply/serializer、硬规则模板 | PR1 | 大，8–12生产文件，约650–1000行+测试；不含runtime修改 | PG端到端apply幂等/恢复通过才合并；超出范围先重新审查，不借此重写authoring store |
| PR3 `feat: add structured ability authoring form` | 七栏/引导例子/六角色/EnhancedFilePicker/目录/保存与继续/检查清单核对 | PR1、PR2 | 中，6–10前端文件，约600–900行+DOM | `/skill-studio/create`可直访，默认入口仍旧；仅浏览器真实API数据 |
| PR4 `feat: reuse saved-version trial and publish in authoring` | 真实试跑、输出样例并排、结果/来源/产物复用、发布确认及输入改动失效 | PR2、PR3 | 中，4–7生产文件，约300–550行+测试 | 真实闭环通过，UI核对不替换publish gate；回退进原编辑器 |
| PR5 `feat: show ability details and switch default creation entry` | 精确版本resources小扩展、详情三tabs、运行历史、专业编辑、默认入口与专业模式名 | PR3、PR4 | 中，7–11生产文件，约450–750行+测试 | Claude全程浏览器验收后才合并入口；先撤默认链接即可回退，保留form/versions |

PR2规模来自已观察到的模型正文生成路径和24h过期事实，以及由稳定draft身份丢失推出的重复apply风险（本轮未实际复现重复创建）；不能省略核心恢复测试。PR5若文件读取/权限增量超过上述薄扩展，先拆“详情”与“默认入口”两个PR，不扩展成文件下载/导出平台。没有必要再建通用流程编译层、第二套发布gate或长期双存会话系统。

## 6. 验证执行与环境门

本轮没有执行测试、模型调用或浏览器验收。以下是实施后要执行的测试，不是已有通过记录。

- Python单测：新增`test_authoring_form_service.py/test_authoring_form_assembler.py/test_authoring_form_recovery.py`（拟），并定向运行已有`test_general_authoring_session.py/test_general_authoring_api.py/test_authoring_version_owned_bundle.py/test_skill_brief.py/test_runtime_capability_catalog.py/test_local_skill_package_service.py/test_skill_snapshot_service.py`受影响用例。mock模型验证调用边界，不评价医学质量。
- PG：新增隔离测试`test_authoring_form_pg.py`（拟），覆盖DDL幂等、actor/CAS、上传引用、prepared drift、apply唯一性、PG commit后响应失败、Redis TTL恢复、revise基线不变、snapshot与运行用途。使用隔离测试数据库/临时storage，不对当前25文档/3864能力库存写测试数据；不得为测试更改模型、预算或证据配置。
- 前端：新增form/trial/detail DOM契约，沿用tsx + jsdom；运行`node node_modules/typescript/bin/tsc --noEmit --incremental false`和受影响的`test:capability-center`、entry-shell/route-ledger checks及新DOM文件。按影响选择现有TestRunner/来源组件用例，不默认跑大型全库评测。
- 本分支真实smoke：先核对服务cwd/HEAD、feature、route qualification、catalog和storage；未获运行态切换授权不重启主栈。至少一个host KB通用text例子真实prepare→整理（若有checks）→generate→精确版本preview→人工核对→publish→详情；医学结论正确性不由这次smoke证明。
- 文件/脚本：`_run_deep_agent_preflight`只有满足host_record_runtime条件才免沙箱（有KB/病历声明、无脚本/代码依赖等）；不能笼统称“没上传脚本就不用沙箱”。当前backend=none时，文件处理/脚本路径可能在apply/preflight或试跑阻塞，按真实错误展示。没有批准运维恢复前，不启动Colima/Docker、不构建镜像、不调整policy；如验收例子需要此环境，单列environment BLOCKED，不造通过记录。恢复已有沙箱属第3期/独立运维事项。
- Claude浏览器走查：在本分支真实frontend和API上，1440与390两种宽度；与现有能力页/编辑器的Header、spacing、Card、Dialog、焦点、loading、错误、toast及文件选择交互同一套。验证无横向溢出、可键盘操作、手机目录与并排区的上下排列；不能以DOM通过替代像素/滚动验收。逐屏检查4.1–4.6指定点，截图记录并标明真实/模拟数据。

本轮平台GET并非该smoke；样板报告的68项DOM检查也不作为实现通过数。最终实施证据须分开写单测、PG、DOM、真实运行与Claude浏览器结果，含精确skill/version/run IDs、文件hash、环境cwd/HEAD和失败限制，不能写“全链已通过”却没有真实publish/回读。

## 7. Now / Later / Not needed

**Now**：六项用户范围；一张必要的表单表；确定性七栏正文与文本目录；library二进制持久引用及明确落点缺口；AI只整理检查项；正式candidate/apply；精确版本试跑和现有发布；只读简化详情；默认表单/专业模式。

**Later / 第2期**：按栏目AI批注与定位、重分析待更新、专业矛盾/列名依赖分析、流程模式卡片/串几个步骤及其既有V2接线。没有AI一键改写/替用户写正文。

**Later / 第3期**：宿主管理binary资产复制进bundle、精确基线binary跨版本继承、任意binary目录模板可消费、普通能力按版本原目录ZIP、沙箱环境恢复/依赖与脚本运维验收、超出现有专业编辑的文件直接编辑能力。

**另立项**：内容发布支持普通能力，包括迁移/交付/部署。不因旧分期文档把它列在第3期就纳入本计划，不修改content-release/portable serializers。

**Not needed**：新运行轨/新流程运行器、新文件库/新对象存储、新证据门/完成合同平台、全局模型或预算政策变更、自动发布/自动改医学判断、全平台checkbox审计/发布制度、全库大规模benchmark、假数据合并进生产、Paseo及任何相关机制、MiniMax模型或provider。MiniMax永久禁用，沿用`backend/app/core/forbidden_models.py`原有三层约束；如实施时任何有效配置/DB路由出现被禁项，先报告冲突，不静默替换或继承。

## 8. Claude审查与实施确认

Claude先只读审查本计划，重点判断：通用默认配置是否清楚限定且没有冒充专用表格/病历合同；binary外部引用与目录预览是否诚实；form-only手工candidate有没有绕过原文保留、ACL、route/preflight或publish gate；24h过期恢复是否仍指向唯一apply版本；历史详情是否保持现有内容权限；PR顺序是否保持最后启用入口。按当前目标直接阻断的问题标P0/P1，未来硬化不顺带纳入本期。

本轮授权仅写本文件；不改生产代码、DB、运行态、模型设置、分支或index，不commit/push/merge。实施必须先取得Claude审查意见，再由用户确认接线方案。

确认依据是[Skill创建协议](../../docs/skill-authoring/SKILL_CREATION_PROTOCOL.md)第4步原文：“最后必须明确询问用户是否确认;未确认前不得进入实现”。这与用户“先计划，Claude审完再实施”的顺序一致。

**Claude审完并处理阻断意见后，是否确认按此计划实施第1期？本文件提交审查不代表已获实施授权。**
