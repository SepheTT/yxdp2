# 创作与编辑入口收尾

PARTIAL：9 条已完成源码复核和修复，前端回归及 TypeScript 通过；后端相关单测和平台离线验收受测试环境限制，尚未通过。交由 Claude 补齐隔离验收后再判断是否提交、合并。

## 目标与边界

基线 `821200cfdd7a29d8265f1e9c0e5fc7c7ce3ecbfd`，分支 `fix/entry-audit-studiofix`。完成条件：指定入口得到正确的页面、版本、角色权限和返回地址，且相关测试及完整离线验收零跳过。

已读 AGENTS.md Decision and Execution Standard、最高优先级开发指南、Skill 创建协议、#906 报告，以及两份原始审计中下列条目的原文和对应当前源码。本任务不创建或发布具体 skill，临床规则、模型、资产库存及运行轨选择为 N/A；用户已经确认本轮入口修复，复用现有编辑合同和表单，无需新接线方案审批。

Now：以下 9 条及必要回归。Later：具备测试环境后补后端验收；合并后浏览器走查。Not needed：能力广场 G01、手机适配、新服务、迁移、模型调用、平台错误框架。

## 逐条复核、修复与测试

| 条目 | 复核结论 | 改了什么 | 测试 |
|---|---|---|---|
| B01 | 原审计 B:36 引用 releases:297。#906 已使 `/skills/{id}/edit` 调用 `getCapabilityEditor`，后端用 `derive_editor_contract`，表单经 forms/reopen；“普通能力仍按旧类型直接跳 prompt”已不成立，跳过重复分派修复。但发布中心未传 returnTo，且现有返回白名单不接受 `/releases`，问题仍在。 | 仅改编辑链接行，携带 `/releases`；在现有返回白名单加入该路径。未动面包屑，也未另造来源判定或更改版本选择。 | 详情 DOM 的 B01 用真实发布中心组件输出链接，再经兼容 edit 页的合同跳转，验证表单最终 returnTo 仍为发布中心；既有拒绝/受管/无入口回归保留。 |
| F04 | 原审计 A:55，chart route:11 / Workbench:673。真正临床来源仍可经 #906 进入 chart；工作台仍只传 skillId，忽略 version_id，成立。 | chart URL 带 version_id 时复用 `SkillDetailPage readOnly`，按精确版本读取和展示，不加载当前 authoring 工作台，不显示原地编辑链接。明确提示只读，并提供单独的“编辑当前工作室草稿”，说明草稿可能是另一版本。不带版本的原工作台保留。 | DOM 覆盖历史 v2 的版本选择与资源请求、禁止加载当前 Workbench、无原地编辑、返回来源；不存在版本报错和重新加载按钮，不回退到当前版本。 |
| F05 | 原审计 A:56，studio:26 / use-authoring-form。创建流程仍去旧三步 shell；只有 savedVersion 的流程模式生效，普通新建 URL mode 被忽略，成立。 | 创作中心链接进入 `/skill-studio/create?mode=workflow`；无 draft_id 或精确版本恢复时初始化 emptyWorkflowForm。恢复已有稿的优先级保留，不用 switchMode 保存一份无关空能力稿。 | Studio DOM 验证真实链接；表单 DOM 验证直接出现流程卡片、未创建空能力稿、保存 payload 为 workflow；已有 ability 稿优先恢复；既有保存失败、加载失败和目录不可用回归通过。 |
| F06 | 原审计 A:57，TrialCompare 原高级链接仍无条件展示；advanced 经既有兼容分派到 prompt/chart，其 registry 均为管理员专用，成立。 | 使用现有高级路由函数和 product-capability-registry，根据 user 角色/访问档案判定可达性。成员不显示不可用链接，显示管理员专用说明；管理员保留原 advanced 出口。读取路由失败时也不放行。 | 表单 DOM 覆盖管理员原链接、成员无链接但本页试跑保留，以及详情读取失败时无未经确认的链接。 |
| F07 | 原审计 A:58，详情原运行按钮只检查发布状态；能力库 `can_launch` 的角色条件明确排除 viewer，成立。 | 详情沿用同一 `role != viewer` 角色条件，viewer 隐藏运行并显示“当前账号只能查看，不能运行能力。”；原有发布状态判断和后端运行授权保留，本次只闭合审计中的角色缺口。 | DOM 对 viewer 的 run/chat/case 三种入口均验证无运行链接；已有管理员/成员、无权限详情/运行记录和加载失败回归保留。未把角色检查声称为完整 runtime can_run 验证。 |
| F15 | 原审计 A:66，矩阵:239 / 旧产品注册表的 6 个 ai-create?product_id 地址。前端默认 shell 不消费 product_id，仍成立。 | 矩阵启用的创建按钮统一进入新表单，提示“请在表单中选择处理类型”，携带矩阵 returnTo，并加入现有返回白名单。不可用产品仍禁用，不恢复旧产品流程或预选旧产品。 | 矩阵 DOM 4 项：循环验证全部 6 种旧产品、提示及地址；原不可用产品无创建链接、禁用原因和状态映射保留。 |
| F16 | 原审计 A:67，WorkflowSavedCardPage:57。已保存卡片页能力面包屑仍去管理员 `/skills`，成立。 | 默认 `/my-skills`；已有 return_to/returnTo 用现有安全归一化函数。 | DOM 覆盖默认我的能力、真实发布中心来源、非法外站返回地址回退；既有只读版本与保存冲突回归通过。 |
| F17 | 原审计 A:68，ResumeFormsDialog:37 / form service:30。列表按 processing 默认 material 展示；SQL 已取 mode，但服务投影及 TypeScript 摘要未暴露 mode，成立。 | 后端摘要补 mode，旧稿默认 ability；前端摘要类型补字段；列表优先以 workflow 展示“流程”。未增加迁移或返回正文/文件信息。 | DOM 验证继续填写中的流程标签；新增后端单测覆盖 workflow/ability/旧稿摘要与不泄露章节/文件字段，但该后端单测受环境限制尚未执行。 |
| F19 | 原审计 A:70，shell:145。F05 改后主创建入口已去新表单，但创作中心显式“专业模式”仍进入旧 shell，因此仍可达，不能按不可达跳过。 | 去掉依据绑定按钮对 source=bound 的耦合，保留 busy 条件及现有正式资料选择器；被审材料 source=runtime 不变。资源 payload 本来独立发送，不改后端输入轨或集合支持边界。 | 旧 shell DOM 在独立表格 runtime 下绑定合成指南，确认提交仍是 runtime 且携带 reference；新增请求失败分支，确认原文和依据选择保留。 |

## 实际验证

所有前端测试使用合成夹具和 mock，没有调用实际业务运行或模型。DOM 测试证明组件接线和失败/权限分支，不等同于真实浏览器及部署验收。

| 命令/检查 | 结果 |
|---|---|
| `cd frontend && npm run test:authoring-forms` | 142 项通过，0 失败、0 跳过（能力表单 83、流程表单 40、其余 19）。 |
| `cd frontend && npm run test:ability-details` 对应 DOM 文件 | 29 项通过，0 失败、0 跳过。完整能力中心组再次执行该文件并通过。 |
| `cd frontend && npm run test:capability-matrix` | 4 项通过；包括 6 个旧产品的循环断言，不把 6 次断言算成 6 个测试方法。 |
| `cd frontend && npm run test:authoring-gaps` | 自定义 DOM harness 退出 0，包含运行时输入绑定依据、请求失败保留内容。 |
| `cd frontend && npm run test:capability-center` | 整组退出 0。 |
| `cd frontend && npm run test:workflow` | 整组退出 0；node:test 子组累计 164 项且零跳过，其余自定义 harness 单独报告，计数与表单组有重叠，不相加冒充总样本数。 |
| `npx --prefix frontend tsc --noEmit -p frontend --incremental false` | 最终退出 0。 |
| 修改的 Python 文件 AST 解析 | 通过，仅语法检查，不计作后端单测。 |
| 后端相关模块 unittest（指定主仓 venv、根目录、临时 pycache） | 发现 15 个相关模块，见 verification.json；执行尝试在 test_env 初始化数据库时退出 1，测试发现前阻断，执行测试 0，不能报告通过或零跳过验收完成。 |
| `scripts/acceptance/run_platform_acceptance.sh` | 已尝试，数据库初始化阶段退出 1，未发现/执行测试，验收未通过。 |
| offline_manifest | 仅末尾追加“创作编辑入口收尾回归”，登记矩阵和旧 shell 的 DOM wrapper；原分组顺序、成员和原文前缀均已核对不变。已有表单/详情及服务测试继续使用原登记。流程 DOM wrapper 改为读取实际通过数，避免新增回归后卡在旧 36 项常量。 |
| `git diff --check` | 通过。 |

后端环境阻断：独立 PostgreSQL initdb 失败，沙箱禁止 `shmget`；尝试 mmap 设置后同样失败，临时 data 由 initdb 自动清理，未启动该实例。使用独立 *_test 数据库配置尝试现有引擎时，认证要求凭据，本会话未提供测试数据库认证环境变量；没有读取环境文件或猜测凭据。没有改认证规则，也没有跳过隔离保护来运行测试。测试在私有 Redis 初始化前被阻断，未借用本机业务 Redis。

当前源码修复 9 条均已落地；未完成的是后端单测、平台完整离线验收及真实浏览器验收。不能据前端通过将本交付标为 READY。

## Claude 收尾

1. 在允许运行隔离实例的环境准备独立端口的测试数据库及私有 Redis，通过环境安全注入 TEST_PG_DSN，不把值写入报告或命令输出。
2. 根目录用 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest` 执行 verification.json 中 15 个模块，设置 `PYTHONPYCACHEPREFIX=/tmp/pycache` 与本工作区 PYTHONPATH；全部通过且零跳过。
3. 使用同一 venv 跑 `scripts/acceptance/run_platform_acceptance.sh`，完整通过且零跳过后更新报告。浏览器按各条的角色/版本/返回路径做交接验收。
4. 再由 Claude 按授权决定提交、合并。本轮未做任何 Git 写操作。

证据：[verification.json](entry-audit-fix-studio.evidence/verification.json)；本工作区原始检查日志位于 `.codex-out/studiofix/`，没有把该既有未跟踪目录纳入提交。首次修改前详情测试在新失败断言处未正常结束，已中止；不作为成功的基线验证。

未修条目：G01 按明确范围不做；旧 flow 无 ID 的高级创建/复杂图画布保留，不扩展为全站路由迁移。B01 被 #906 修掉的旧分派部分仅复核并跳过。没有修改其他三个并行分支指定的文件；releases 仅改编辑链接一行。没有读取环境文件、真实患者数据或模型配置，没有写主仓、重启本机服务、SSH、commit/push、发布技能、真实模型调用或数据迁移。
