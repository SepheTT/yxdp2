# 继续编辑回最新创建能力表单

READY：源码修复与要求的离线验证全部通过；交由 Claude 提交，浏览器验收按约定在合并后进行。

基线与 origin/main 均为 `1fc08871e890d4b489c64b74118b17cf2222e8c2`，分支 `fix/continue-edit-opens-latest-form`。

## 目标与根因

目标：表单创建的普通能力，从“我的能力”与详情页进入同一 authoring-v3 表单；恢复对应版本或未完成的填写内容，修订生成同一能力的新版本，保持已发布版本不变。

原入口的因果链：`capability_library_service._is_chart_studio_skill` 把 `skill_scope=case`、`record / 药学点评 / 医疗质控` 分类和部分能力类型直接判为 Chart Studio → 普通“一次住院病历”能力进入旧工作室；剩余普通能力一律进入旧 AI 对话修改页。详情页另走 `/skills/{id}/edit` 与前端业务类型判定，又形成一套入口。此项目的 Chart Studio 是病历工作室，API 创建的是 clinical case/event 能力，并非图表绘制页面。

旧表单已经支持 `draft_id` 恢复，并通过 `authoring_form_compile_service.prepare_form/_apply_generation`、`general_authoring_session_service.apply_session` 执行 revise/apply。缺口是从精确能力版本定位填写原稿；不需要新建编译、试跑或发布机制。

## 改动

| 入口或状态 | 现在的行为 |
|---|---|
| 表单能力：材料、一次住院病历、表格逐行；已发布或草稿 | 根据版本 `general_authoring_apply_v1 + form_source` 进入 `/skill-studio/create?skill_id=…&version_id=…` |
| 原表单仍对应所选版本，且处于 editing/generated | 恢复原 `form_draft_id`，包括尚未生成的修改 |
| 原表单已经生成另一版本，或被归档 | 从所选版本的可信 generation `source_form` 建立表单修订稿；旧 generation 作为现有 revise 的基线锚点 |
| 保存、核对、生成 | 复用现有表单 CAS 与 apply；新 generation 创建新版本，不更新基线版本 |
| 真正的临床工作室能力 | 有工作室 runtime bundle 来源，或 medical_strict + 已有 clinical adapter，继续进入 chart；普通 case/record 标签不再决定编辑器 |
| workflow | 保持 flow 画布与既有固定流程只读边界 |
| 旧对话或包创建的普通能力 | 保持能力库现有对话修订入口；通过入口 title 明确编辑器类型 |
| 非所有者 | 普通能力无编辑入口，包括非所有者管理员；保留原 workflow 管理员规则 |
| 内容发布受管能力 | 根据安装元数据或 `content_managed_assets` 规则隐藏内容编辑入口，显示“该能力由内容发布管理，请在来源环境修改后重新发布。”；直接请求表单重开也拒绝 |

卡片、详情页与普通 `/skills/{id}/edit` 跳转共用后端 `derive_editor_contract`。详情页按所选精确版本取合同，不在前端另猜表单来源；卡片优先未发布版本，否则表单能力可从当前发布版本修订。

生成后的“高级配置与试跑核对（专业编辑器）”是显式的高级操作，保留既有专业页用于病历事实核对等发布前操作；它使用 `tab=advanced`，与普通内容修订区分。试跑、事实核对与发布 gate 没有改动。

新接口只有两项：只读 `GET /api/v1/capability-library/{skill_id}/editor?version_id=…`，以及复用原表单表的 `POST /api/v1/general-authoring/forms/reopen`。没有 DDL、第二套草稿/编译机制或运行轨变更。

## 协议与范围

已读 AGENTS.md Decision and Execution Standard、最高优先级开发指南，以及 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 和其事实源索引。

本任务修复平台编辑器入口，不创建或改造具体 skill：业务输入/输出规则、硬判/非硬判、临床知识与规则资产库存均为 N/A。现场复用依据是现有表单持久化、generation/source provenance、session revise/apply、Chart Studio 创建 API、临床 runtime bundle 来源及 #896 PATCH 保护 SQL。未查询实际患者、模型路由配置或生产资产库存，也未据此声称运行环境能力已验收。用户已明确授权本次最小接线与验证，未再要求重复确认。

- Now：修正入口来源判定、精确版本重开、旧版本保护、内容受管提示及离线验证。
- Later：Claude 合并后在本机进行浏览器验收。
- Not needed：真实模型生成、数据迁移、新发布轨、统一重写旧编辑器。

## 验证

| 检查 | 实际结果 |
|---|---|
| 修改前回归 | 7 个测试方法；9 个失败断言（含 subtests），复现表单误入 chart、已发布表单无入口、受管能力仍给入口 |
| 新路由与隔离 PG/API 回归 | 13 个测试方法通过；包含所有表单处理类型、旧入口、chart、workflow、所有权、HTTP 请求边界、editing/generated 恢复、历史原文恢复与幂等重试 |
| 已发布基线修订 | 隔离测试库模拟发布状态；生成新未发布版本，基线整行与 `SKILL.md` 字节均保持完全一致；未调用产品发布接口 |
| 引用改动模块的后端测试 | 32 个模块、795 项通过，零失败、零错误、零跳过；包含直接导入与前端源码合同引用；清单见 evidence |
| 前端 | 表单组 136 项、详情 DOM 24 项、workflow 结果 DOM 11 项通过；能力中心组（含卡片 URL/title/受管提示）和导航脚本通过 |
| TypeScript | `tsc --noEmit --incremental false` 通过 |
| 完整平台验收 | 独立测试库 2,940 项通过，零失败、零错误、零跳过；720.628 秒 |
| manifest | 仅末尾追加新分组；原 131 个分组的顺序、成员和原文格式保留 |
| Git diff | `git diff --check` 通过；无 Git 写操作 |

首轮独立库启动包装器使用了错误的连接配置格式，在测试发现前失败；修正包装器后重跑。随后完整验收发现工作区缺少 `agent-runtime/node_modules`，既有文档结构 Node 合同无法加载 `ajv`；补齐工作区只读依赖链接后，该 Node 合同 3 项通过。没有修改该合同或文档运行时代码，首轮完整验收 2,940 项，仅该依赖失败 1 项，零错误、零跳过；日志保留。补齐只读依赖后，新的独立测试库完整复跑 2,940 项全部通过，零跳过。临时测试库已删除。

证据目录：`continue-edit-opens-latest-form.evidence/`。保存了修改前回归、相关模块清单与结果、PG 恢复、前端 DOM、TypeScript、manifest 检查及平台验收日志；凭据相关行已过滤。

## 交付与限制

初次直接读取 AGENTS.md 时误输出了文档内的示例连接配置；随后源码读取与交付日志均过滤相关行。未打开环境文件，也未打印实际环境变量值。

测试只读复用主仓已有 Python 与 Node 依赖；工作区临时 Node 依赖链接在验收后移除。

本次仅修改当前工作区；初始未跟踪 `.codex-out/` 原样保留。没有修改主仓、操作 Git 索引、commit/push、SSH、重启应用服务或发布实际技能。真实模型调用 0；PG/Redis 验证使用测试库、私有测试 Redis 和合成夹具。

中间机两张实际卡片的数据库状态采用用户提供的只读核对事实；本次在当前源码与合成回归中证明修复，不声称中间机已经部署或通过真实浏览器验收。缺失精确表单来源的旧版本不按名称猜测关联；无有效来源时保留旧入口或明确拒绝恢复。依据资料文件绑定的变更仍受既有 `prepare_form` 的 `resource_change_requires_new_object` 边界约束，避免改动已发布版本共用的绑定；本次未放开该限制，文字与随附文件修订继续走原版本机制。

浏览器交接：合并后分别点击“PPI 点评”“测试病历PPI分析”的继续编辑及详情页入口，确认同为最新表单；恢复未完成的填写；对已发布版本修改并核对、生成、试跑，确认产生新版本且原发布版本不变；检查旧能力、临床工作室、workflow 和受管能力提示。

## 第二轮：恢复管理员对他人普通能力的编辑（closure-only）

READY。此节覆盖首轮“非所有者管理员也无普通能力编辑权限”的错误规则；非管理员的非所有者仍维持原隐私边界。

### main 的真实基线

现场读取 `main`，SHA 仍为 `1fc08871e890d4b489c64b74118b17cf2222e8c2`，源码摘录见 `continue-edit-opens-latest-form.evidence/round2-main-baseline.json`。

| 位置 | main 的实际行为 |
|---|---|
| 能力库 `can_manage` | `role != "viewer" and (role == "admin" or created_by_me)`，管理员有管理权限 |
| 普通能力卡片 | 投影另外清除非所有者的普通草稿版本；普通编辑合同缺少 editable version 时返回 `no_editable_draft`。所以管理员虽然 can_manage=True，实际没有他人普通能力的卡片编辑入口。默认列表也不包含他人未发布能力 |
| 详情页 | `canAuthor` 明确包含 admin；通过工作室开关和产品路由权限后显示所选精确版本的专业编辑入口 |
| 原对话修订与表单生成 | `project_baseline_snapshot` 的 `is_admin or owner == user_id` 放行管理员；资产读取、冻结和 revise apply 均已有管理员参数 |

本轮第 1 点要求卡片有入口，而第 4 点要求不新增 main 原本没有的入口；现场证据显示二者在卡片上冲突。已提交选择并给出基线结果，未收到不同指示，按第 4 点保留卡片边界：恢复向编辑合同传递原 can_manage，但不向他人普通能力卡片新增已发布表单 fallback。管理员从既有详情页进入编辑器。workflow 原入口保持。

### 最小改动

- 编辑合同接口对管理员恢复读取精确版本及选择编辑器的权限：表单来源进入创建能力表单，旧对话/包来源进入原对话修订，真实临床工作室来源进入 chart；内容受管能力仍隐藏编辑并提示来源环境修改。
- reopen 恢复 skill 的管理员编辑权限，但表单草稿的 get/update 仍严格限定 owner。管理员编辑他人版本时，从该精确版本对应的可信 generation `source_form` 新建管理员自己的修订稿；不会返回原作者的 editing/generated 草稿，也不复制原作者未生成的填写。
- 复用已有历史版本 fork 路径。复制的 generation 仅作为所选精确版本的 baseline anchor，使用既有管理员可用的 session/revise 查找及 apply；生成新版本仍归原 skill。create_request_id 仍由 `(owner_user_id, create_request_id)` 隔离。
- 生产改动仅涉及 `capability_library_service.py`、`authoring_form_service.py`；补充后端权限/PG/API回归和前端详情/卡片 DOM 断言。没有改编译器、发布机制、数据库结构或验收 manifest。

### 实际验证

| 检查 | 第二轮结果 |
|---|---|
| 修复前回归 | 独立测试库 39 个测试方法，7 个失败断言（含 subtests），复现管理员合同被拒及卡片编辑合同的 can_manage 被收窄；卡片断言随后按已查明 main 基线校正 |
| 相关后端组 | 原 32 个模块，797 项通过；零失败、零错误、零跳过；103.020 秒 |
| 完整平台离线验收 | 原 `scripts/acceptance/run_platform_acceptance.sh`，2,941 项通过；零失败、零错误、零跳过；743.015 秒 |
| 前端能力中心 | 完整 `test:capability-center` 通过；其中详情 DOM 25 项；卡片验证保留 main 边界，并可进入详情页 |
| 前端表单与既有辅助组 | `test:authoring-forms` 136 项，workflow 结果 DOM 11 项，导航 15 项通过 |
| TypeScript / diff | 最终 `tsc --noEmit --incremental false`、`git diff --check` 通过；验证期间 7 个本轮改动文件哈希未漂移 |

PG 回归覆盖他人能力草稿与已发布版本的 form 合同；管理员副本 owner、精确原文、重试幂等；复用原作者相同 create_request_id 时仍创建管理员自己的副本，第二管理员同一 request_id 得到另一份副本；直接读取/改写原作者草稿均被拒。修订生成与重试后，原作者草稿整行逐字段相同，原 skill owner 相同，原版本整行和目录字节相同，新版本属于原 skill 且未发布。非管理员请求真实或不存在的私有版本都得到同一无编辑信息合同，reopen 被拒。

测试中新管理员最初未注册为有效测试用户，现有 runtime catalog 正确拒绝其生成；补齐合成用户夹具后通过，没有放松生产校验。首次测试包装器变量名无效，使用了默认隔离测试库；修正后所有最终后端结果来自本轮独立测试库，均已删除。私有测试 Redis 随测试进程退出清理。

本轮证据为目录下 `round2-*` 文件；日志已过滤凭据相关行。只读复用主仓依赖，本轮临时依赖链接在验证后移除。无 Git 写操作、SSH、应用服务重启或真实模型调用。提交仍由 Claude 完成；浏览器验收沿用首轮合并后的约定，并补充管理员从他人能力详情页修订的场景。
