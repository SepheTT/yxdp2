# 需求卡产品接线与界面报告

日期：2026-10-05。Worktree：`yxdp2-wt-briefui`。分支：`feat/skill-brief-ui`。

## 交付判断

已在崩溃前的未提交成果上继续完成代码核对、小范围修正及验证，没有从头重做。需求卡已接入真实的通用创建入口，采用本 worktree 当前产品组件和主题；TypeScript、workflow 前端回归、需求卡 DOM 检查及离线 Brief 题集通过。

**当前交付仍有两个阻塞：旧基线的后端全量未达到零失败；沙箱不能启动 Chrome headless，桌面/手机真实截图未取得。** 不能把组件 DOM 测试当作真实浏览器、响应式视觉或登录端到端验证通过。

起点 HEAD：`3230cdaaf15275e81c1c981e68e040a49e146ff1`（已合入需求卡规划，生产基线到 #648）。现场 `origin/main`：`5381ca5caec209cfffafb562d9e8d8bf49669511`。没有拉取主目录、变更分支或提交。#653 的测试修复尚不在本 worktree；已准备并只读检查其测试补丁，尚未应用，等待同步许可。遵照用户本轮要求，没有导出或重跑 main。

## 目标、原因和完成条件

目标是让用户在熟悉的产品界面自由写专业需求，了解过于粗略的输入会影响效果，查看详细写法，然后明确核对确认，再生成可审阅的未发布草稿。

原始问题有两层：独立原型使用绿色、17px 正文、大标题和独立按钮体系，与在用系统的浅蓝/钴蓝主题不同；原创建入口写一句描述就启动构建，没有生成前的独立确认记录。只换颜色不能关闭确认绕行，因此沿已批准计划复用原会话、CAS/lease、目录、构建与 Apply，并增加 Brief 数据和确认门。

本任务完成条件：当前风格的来源可查；自由书写、折叠/插入范例、原文对照、编辑失效、明确确认、草稿核对和 Apply 接通；中文标签和键盘焦点可用；TypeScript 通过；后端全量零 failures/errors；独立 3200 服务上取得桌面与手机截图，和原型对照。模型生成质量、医学正确性、真实用户试填、试跑和发布不由离线测试证明。

## 当前界面风格与选择依据

事实源为 `frontend/src/app/globals.css`、`frontend/tailwind.config.ts`、`frontend/src/app/layout.tsx`、`components/ui/{button,textarea,label,badge}.tsx`、`components/shared/EmptyState.tsx`、原创建 Shell/SessionPanel 和创建页的 Header/Main。没有修改全局主题，也没有引入依赖。

| 项目 | 当前代码事实 | 本次使用 |
|---|---|---|
| 主表面 | `--background #EEF4FB`，`--card #FFF`，`--surface-raised #F4F8FE` | 浅蓝画布、白色需求区、轻色输入/原文对照 |
| 主色与文字 | `--primary #1B5FE0`，`--foreground #0F1C2E`，`--muted-foreground #5A6B82` | 蓝色主动作，深蓝正文，次要说明低权重；选中对象用 `bg-accent` 与主色边框 |
| 边框与焦点 | `--border rgba(148,170,200,.55)`，`--input #D3E0EE`，`--ring #2BB8CE` | 通用输入、按钮焦点；原生 select/details 显式 focus-visible |
| 字体 | layout 本地 Space Grotesk；中文回退 PingFang/微软雅黑等；Geist Mono 用于代码 | 直接继承，无新字体下载 |
| 字号与间距 | html 14px；公共语义字号 24/18/15/14/12/11px；4px 节奏 | 标题、正文、辅助说明分层；容器 p-4/sm:p-5，gap-2/3/4，space-y-5 |
| 卡片和按钮 | 8/12/16px 圆角，1px 边框，低阴影；通用按钮 40px，sm 36px | 需求与复核用现有 token 卡片；主动作使用 Button，辅助动作 outline/ghost/link |
| 输入 | Textarea：8px 圆角、raised 背景、input 边框、焦点 ring | 单个大文本框，支持换行和拉高，不拆专业字段 |
| 空态/提示 | EmptyState：简洁图标、标题、一句说明和真实动作；语义 warning/info/danger token | 未选择时禁用继续并说明原因；加载/目录失败/资料缺口直接提示；效果提醒使用 warning token |
| 暗色 | `.dark` 已有表面、文字、主色与语义 token | 新组件依赖 token；本轮没有真实暗色浏览器验证 |

在用风格主要靠对齐、字体和间距建立层次，不采用独立原型的绿色设计，不增加渐变、玻璃装饰、巨大胶囊按钮或新组件体系。页面仍由既有 Header/Main/认证壳管理。

## 查到的历史版本与采用状态

状态依据本地 Git 历史、ancestor 检查和当前调用点，不能用计划文件标题判断已采用。

| 版本/证据 | 特征 | 现场状态与本次取舍 |
|---|---|---|
| `tasks/ui-reskin-plan.md` | 暖陶土 Ant Design → 冷灰蓝 shadcn-admin；Radix/Tailwind 公共控件 | 历史迁移方案，当前代码已使用相应公共组件；不重新导入其组件 |
| `d9cee79b2` 和后续 Notion 提交（2026-04-13） | 暖白/米色、简洁列表卡片 | 在历史中已采用过；颜色已被后续换肤覆盖，保留简洁层级的原则 |
| `391cca6cd`（2026-04-13） | 白色背景、#fafafa 侧栏、#171717 主色、浅灰边框 | 历史已采用；当前已非此配色，不回退黑色主按钮 |
| Arctic 设计文档及 `5926c859a`（2026-04-14） | 紧凑字号、字体和轻量结构 | 字体/密度体系延续，最终以当前 Tailwind 映射为准 |
| `e08c7c6fb`（2026-06-28） | 页面、共享卡片、空态与输入统一 | 已在 HEAD 历史中；当前共享控件仍承担视觉所有权 |
| `ca6233224` / #390（2026-07-16） | 雾蓝背景、钴蓝主色、墨蓝侧栏、冷灰蓝边框 | 当前亮色主题主要来源，直接复用 |
| `tasks/frontend-ui-visual-refresh-plan-2026-07-26.md`、`75d30f878` / #454 | 全站低阴影、8/12/16 圆角、紧凑卡片和不透明 Header | 已采用；当前需求卡以该版本的公共组件/间距为准 |
| `tasks/chat-assistant-turn-surface-redesign-plan-2026-07-10.md`、`973668e09` | 回答、产物与执行过程分层；弱化辅助入口；减少重复状态 | 973668e09 在 HEAD；吸收“主要内容优先、辅助详情折叠”，不迁移 Chat 行为 |
| `b510d2500` | 同名 assistant-turn redesign 的另一实现 | 不在 HEAD 祖先中，不能视作当前产品；不选其分支稿作基线 |
| `2c4240e40`（2026-07-14） | 资料问答正文、引用及反馈分层 | 在 HEAD，当前 DocumentGroundedAnswer 调用仍存在；仅参照轻量说明/详情分层 |
| `ee505096c` / model-configuration-redesign / #477（2026-08-09） | ModelConfigurationWorkspace 将主要配置与高级细节分开 | 在 HEAD，admin-settings 实际渲染该组件；参照默认简单、按需展开，不复制设置工作区 |

## 已实现的产品流程

1. `/skill-studio/ai-create` 现有通用入口仍渲染 `CapabilityAuthoringShell`。原 revise 入口继续使用自己的 owner；管理员旧临床结构化入口明确标作旧入口。
2. “处理什么”使用业务语言：一次住院、一批住院、独立表格、资料问答、整理文档。来源和结果以少量平台选择呈现；多步骤选择仍由现有 workflow flag 和目录资格控制。住院的报告与来源由现有路径约束。
3. 专业要求全部放在自由文本区。醒目提示“写得太简单、太粗略，效果通常不好；平台不会替你补专业判断”。显示字数但不把字数当内容质量评分；改对象和来源保留原文。
4. “仔细写是什么样子”默认折叠，展示五组粗略/详细范例，可插到文末并将焦点返回书写区。不会替换已有文字，不自动改变处理路径，不把范例当判断依据。
5. “整理需求，先核对”只建创建会话，不调用模型、生成候选或业务版本。按原文换行列出要点，保留完整原文、最初原文、code-point spans、quote 和 hash。这里是忠实分条，**不是模型理解或专业补全**。
6. 用户可以直接修改、增删和分行；保存后更新 Brief revision，清除确认和覆盖记录。修改平台选择/绑定资料返回书写入口，保留文字和绑定选择，重新核对。
7. “确认这些要求并生成草稿”提交明确动作、Brief revision/hash 和 turn ID；宿主记录 actor/time。重新检查目录和资源 ACL；目录漂移先返回新复核版本，不能静默继续生成。
8. 确认后复用原 Skill/V2 构建与校验。宿主将已确认原文放入实际执行提示，并给出逐要点目标/摘要；Workflow 仅将 start→output 路径上的 LLM 步骤计入结构覆盖。
9. 手工候选修改、undo 和 Apply 复用确认/覆盖检查。Apply 必须核对当前 candidate hash，并由用户勾选逐项检查；最终 Brief/coverage 随现有 authoring metadata 保存。应用仍为未发布版本。

平台库存复用证据：`runtime_capability_catalog_service.py:80,218` 是角色/实时可用性和候选选择的 owner；`general_authoring_session_service.py:1235,1551,1788,2023,2190,2635` 分别持有会话、校验、Skill/V2 构建、Brief 动作与 Apply；`general_authoring_draft_store.py:436` 的 Redis WATCH/MULTI/CAS 继续承担并发控制；`general_authoring_service.py:129-236,569,863,1307` 承担资源解析、持久化 metadata 与应用。没有新执行器、数据库表或范例服务。技能创建协议与能力源导航已经读取，用户已明确批准计划 §2/§7 与实现，故未重复索取原计划确认。

本次复核额外修正：来源从绑定资料改为运行时提供后，不再提交之前选中的文件夹；选中卡片改用 `bg-accent`，避免依赖 hex CSS 变量的透明度派生；截图临时资源改放 `.codex-out/`，只在独立前端 public 下挂临时链接，结束清理链接。

## 范例与当前平台边界

- 新 `skill-brief-examples.v1.json` 忠实沿用 `examples-draft.md`/原型五组内容，标为未经专业审核的写法草案。优先通过现有 Library 读取 system 根文件夹 `skill-brief-examples` 下唯一 active 同名 JSON；检查 schema/revision/空数据/重复 ID、列表未读全和 preview 截断。失败时明确显示草案来源及维护缺口，不能声称已加载管理员审核版。
- 本轮没有将范例上传到主数据库，未验证管理员上传/归档读回或登录账号的 ACL。后端主机对新增 `/api/v1/general-authoring/brief-options` 的无凭据 GET 返回 404，不能认定主机已部署本分支；没有重启 8000。
- 批量新建依赖已发布 child/合格批量流程，当前需求卡明确说明依赖并阻断，已有入口仍指向病历中心；没有自动创建/发布依赖，也没有解除 member 的试用限制。
- 原有单次 authoring 消息 32000 code-point 接收护栏、V2 LLM 步骤 8000 字校验仍由原 owner 执行；不是本轮增加的格式评分。专业原文不能静默截掉来伪造覆盖，超出实际步骤接收范围会明确要求用户拆分。没有降低证据门；需要解除这些真实平台限制属于单独 runtime 工作。
- “原文已进入执行提示”只证明结构保留，不证明脚本计算、流程决策或临床正确。脚本/子流程没有可交付原文的判断步骤时明确阻断，不用简介或模型自报 coverage 冒充执行实现。

## 验证记录

日志集中在本 worktree `.codex-out/`。没有读取/打印 `.env` 或凭据、调用真实模型、创建真实业务运行、提交/推送/合并。后端测试使用仓库既有 mock 和网络/DB 隔离；专用数据库 `brief_ui_resume_test`，没有共享主库或主机 Redis。真实患者资料未用于本任务。

| 检查 | 实际结果 | 能证明什么 |
|---|---|---|
| `npx --no-install tsc --noEmit` | 通过，最终日志 `tsc-final.log` | 前端类型校验 |
| `npm run test:workflow` | 退出码 0，`frontend-workflow.log` | 现有创建、dirty Apply、操作目录、workflow flag/编辑/运行等回归 |
| `SkillBrief.dom.test.tsx` | 通过，`brief-dom-final.log` | 自由书写、选择不丢原文、例子追加、零旧 turn 请求、编辑/明确确认、范例格式检查 |
| 后端全量，按用户命令从 `backend/` discover | 11983 tests；91 failures / 294 errors / 66 skips，`backend-full.log` | **未达到交付要求**；无 main 基线对比替代零失败 |
| `python -m unittest tests.unit.test_skill_brief -v` | 23 tests，0 failures / 0 errors，`backend-brief.log` | 未确认/过期禁止生成与 Apply、目录漂移、并发 lease、取消迟到、原文/span、长需求、覆盖、metadata、bound 输入与真实 V2 执行器的 fake-model 交付 |
| `run_skill_brief_eval.py` | 16 执行、0 failed、2 blocked_missing_input、0 model_calls；`brief-ui.acceptance-results.json` | 原文/span、显式 route、目录缺口与无伪确认的离线结构检查；不评价生成或专业语义 |
| `git diff --check` | 通过 | 无 patch 空白错误 |
| 独立 Next dev 3200 + HTTP `/login` | 服务 Ready，HTTP 200；`frontend-dev.log` | 本 worktree 独立前端可启动；初次 EMFILE 经仅本进程 WATCHPACK_POLLING 修正 |
| Chrome headless 1440×1000 / 390×844 截图脚本 | 打开页前 SIGABRT，0 PNG；`screenshots/capture-results.json`、`browser-final.log` | 浏览器资源阻塞，不能声称无横向溢出或视觉通过 |

全量失败中有当前测试入口 `ModuleNotFoundError: No module named 'backend'`、历史 fixture/全量隔离/缺私有 recording 等问题；#653 的对应修复在 `915812446f6e784e43497b1a01142c36c45fb429`，本分支不包含。已只读生成该提交 `backend/tests` 补丁并通过 `git apply --check`，未据“main 已通过”宣称本分支通过，也未扩大修改约 100 个测试文件。逐项摘要见 `.codex-out/backend-full-summary.json`。本轮没有重新修整个测试基础设施来掩盖基线差异。

需求卡定向测试的临时目录限制在 `.codex-out/tmp`。第一次启动被现有 `STORAGE_ROOT` 仓库内保护拒绝，未执行测试；随后仅为明确的隔离、合成测试进程设置 `ALLOW_UNSAFE_REPO_STORAGE=true`，23 个测试实际执行通过。没有更改生产 storage 配置。测试仍使用专用测试数据库、独立 Redis、mock 与非本地网络拒绝。

## 桌面/手机与原型对照

截图脚本已准备：`capture-brief-ui.mjs` 挂载生产 Editor/Review，使用真实 globals/Tailwind/font，带明确组件 fixture 标记；在 3200 服务上捕获书写、展开范例、复核及原型，并检查插入不覆盖原文、页面错误和横向溢出。当前缺少 STUDIO_USER/STUDIO_PASS，按用户许可采用组件级验证，没有伪登录或产品认证绕行。

**以下是源码设计差异，不是截图视觉验收。原型与新界面的真实 PNG 均未取得，因此不能提供虚构的并排截图。**

| 维度 | 独立原型 | 产品实现 |
|---|---|---|
| 主色/背景 | 绿 `#17634d`、灰绿 `#f2f5f1` | 当前浅蓝 `#EEF4FB`、钴蓝主色、白卡片 |
| 字体/密度 | system-ui，正文 17px、标题最大 38px、30px 卡片内距 | 产品字体与紧凑字号，16/20px 内距，通用 Button/Textarea |
| 选择区 | 原型独立原生样式、较大按钮 | 小图标/文字的 token 卡片，少量来源/结果选择 |
| 范例 | 原型独立演示控件 | 原生 details 默认折叠、粗略/详细对照、追加插入与编辑焦点 |
| 核对页 | 预制演示复述 | 实际 Brief 原文、要点、目录缺口、版本和明确确认 |
| 手机 | 原型自写断点 | 对象两列、来源/结果单列、复核单列、底部动作 flex-wrap；真实视觉待验证 |
| 可访问性 | 独立原型 label/focus 样式 | fieldset/legend、显式 label、aria-describedby/pressed/current、焦点 ring；复核标题自动焦点 |

## 风险、Now / Later / Not needed

**Now：** 已实现并保留当前未提交成果；必须先获准同步 #653 测试修复，再重新从本 worktree backend 跑全量到零失败；需能启动本机 Chrome 的执行环境取得 desktop/mobile PNG 和真实并排对照。源代码响应式设计和 DOM 检查不能补足该证据。按 AGENTS 的 material scope growth 规则，约 100 个基线测试文件的同步已单独询问，未获回复，不因等待超时推定同意。

已完成清理：3200 任务服务已停止，端口不再响应；本轮 `brief_ui_resume_test` 与崩溃日志可证明属于上一轮的 `brief_ui_main_test`、`brief_ui_work_test`、`brief_ui_final_test`、`brief_ui_delivery_test` 均在无活跃连接时删除；`.codex-out/pycache`、任务 browser 临时资源和 3200 dev 缓存已删除。Next 为 3200 自动添加的 tsconfig 行已撤销。当前 HEAD 不变、index 空，原成果保持未提交。记录见 `.codex-out/cleanup-results.json`。主机 3000/8000 和其他任务数据未动。

**Later：** 管理员部署审核后的范例资产、两位真实用户试填、5 详细范例+2 脱敏需求的真实生成及逐项人工验收。真实模型本轮明确禁止，不能自动执行；专业语义、医学正确、算式与脚本执行效果仍需专项验证。生产部署、试跑、发布、commit/push/merge 是独立动作。

**Not needed：** 固定专业表单、模型追问专业标准或代写阈值、新设计体系/依赖、新 Library/目录服务、新数据库表、runtime 迁移、默认模型/部署政策修改、批量依赖自动创建和 HIS 写回。

BLOCKED
