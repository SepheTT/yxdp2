# 创建 → 试跑 → 发布 → 专属对话 → 导出：界面实测修复

**READY：六项平台修复、专项回归、合成真实链路和完整平台验收均完成。**

## 目标与边界

目标：通用“一份材料”能力能消费文字或上传文件；生成后的试跑入口可发现，结果可读且下载方式明确；聊天键盘一致；内容安装并已发布的无文件批量工作流可显示、启动，同时保留内容指纹与运行证明校验。

工作区 `yxdp2-wt-uiwalk`，分支 `fix/ui-walkthrough-create-use`，基线 `c9bd9f7526f961642eb070ff3ea42f714cfc6932`。已读取 AGENTS 决策标准、优先开发文档、创建协议及能力来源索引。本任务修改平台，不编写药历/PPI 专用逻辑；验证时创建的临时能力只存在于隔离空数据库。临床硬判、规则资产/专业内容评价为 N/A：本轮只验证软件输入交付和界面行为。

复用事实源：`general_authoring.py` 表单创建/prepare/generate；`authoring_form_assembler.py` 的既有文字字段；`launch_contract_service.py` 的聊天入口；`chat.py` 的 pinned executor；`general_task_service.py` 的上传文件读取器；`tool_runtime/registry.py` 的工具治理；`content_deployment_service.py` 的批量目标指纹 owner。没有新建 runtime、改变模型/部署策略或放宽发布门。

## 1. 上传附件后能力称未收到文件

**问题与根因。** 创建表单的文字字段是 optional textarea，附件通过现有 `input_files/file_ids` 独立传递，不能把没有 file 字段等同于附件没进后端。当前 `ChatView` 请求附带上传 ID，`chat.py` 传给 pinned executor，`run_skill_sync` 再解析为 `runtime_files`。真正断点是：表单默认 text 结果触发 `_uses_inline_result`，移除了所有沙箱工具；无沙箱分支同时省略可用文件列表，且没有 host 上传读取工具。因此模型既无读取入口，也看不到附件说明。聊天契约的推断和规范化还会清空文件类型，开场只介绍文字。芯片发送后清空是现有状态清理，未修改附件传输协议。

**改动。** 将原 `_build_skill_runtime_tools` 中的上传读取代码原样抽为 `_build_uploaded_file_tools`，原调用方继续复用。text/json 输出且存在本次已授权附件时，工具运行层自动接入该读取器，并明确提示读取上传材料。它只读本次 ACL 解析过的文件，保留解析版本、安全降级、PDF 已存解析、非 PDF 提取及 16,000 字读取上限；不开放代码执行，不授予包声明 host 权限，不签发知识库证据。工具结果观测不保存正文。无附件、原沙箱技能的工具集合保持原路径。

“一份材料”的既有 chat launch contract 显示可选 PDF/DOCX/TXT/MD；保留 optional 文字字段、chat 入口及二者同时输入。规范化必须保留这些已声明类型，否则内容导出/安装会产生指纹漂移。试跑区新增本次文件上传，复用 uploadChatFiles（library API 的 chat origin），将返回 ID 放入 TestRunner 的 `inputFiles`；不会把试跑附件写进能力资源目录。开场按公开 contract 提示可上传文件。

**验证。** 单测覆盖可选文件契约及规范化往返、旧纯文字能力、真实合成 TXT 读取、越权 ID 拒绝、没有附件不暴露读取器、没有 execute_command。DOM 覆盖上传 ID 进入试跑请求，并拒绝把 fast_text_unavailable 的 PDF 静默当成可读材料。真实普通成员链路见后文。

## 2. 生成草稿后不知道下一步

**根因。** 生成结果使底部 TrialCompare 出现，并移除生成按钮，但没有完成提示和定位。

**改动。** 为试跑区设置稳定锚点；生成/恢复版本时滚动并聚焦该区域；底部保留“草稿已生成。下一步：试跑与发布。”及“去试跑”按钮。流程创建仍使用现有已保存版本入口。

**验证。** DOM 检查完成提示、自动滚动目标及“去试跑”点击定位。

## 3. 试跑显示 Markdown 原文

**根因。** TrialCompare 复用了 RunResultRenderer，但其 string 输出只做文字展示。

**改动。** TrialCompare 启用 renderer 的 Markdown 输出选项，使用同一个聊天 MarkdownRenderer；“查看原文”展开后可看原始文本。其他运行页的默认展示没有改变，来源、警告、结构化报告和实际生成文件仍走原 renderer。

**验证。** DOM 检查标题、粗体、表格及原文入口。

## 4. 要求 Word 却看不到文件/说明

**根因。** 自然语言写 Word 不会自动把 text 结果契约变成原生文档文件；试跑 renderer 仅展示实际 artifacts，缺少对话导出说明。

**改动。** 采用本任务允许的简化方案，试跑结果旁明确说明“发布后在对话结果面板可下载 Markdown（.md）、Word（.doc）或 PDF”。实际生成文件继续按原下载机制展示；不声称生成了 DOCX。

**验证。** DOM 检查说明与 Markdown 结果同时存在。未把浏览器下载或 PDF 打印验收冒充为本轮已执行；浏览器验收按任务约定交由 Claude 合并后完成。

## 5. 回车只换行

**根因。** 核对发现 ChatView、NewTaskComposer 和旧 PinnedSkillInputPanel 都是 Shift+Enter 发送、Enter 换行，并没有专属对话独有的后端问题，也没有输入法保护。

**改动。** 三处统一使用同一个键盘判断：Enter 发送、Shift+Enter 换行；输入法 `isComposing` 或 keyCode 229 时不发送。保留运行中/上传中/权限阻断的原发送门。

**验证。** 按键单测及 PinnedSkillInputPanel DOM 覆盖 Enter、Shift+Enter、两种输入法状态和 running。

## 6. 已发布内容批量工作流显示 version_unavailable

**确切条件。** capability library 的公开 `version_unavailable` 映射自 runtime policy 的 `no_published_version`。内容版本创建标为 `bundle_status='staging'`；普通发布只在 snapshot 返回文件 bundle root 时设置 ready。general_workflow_v2 批量没有文件 bundle，仍可完成原指纹/运行证明门并设 `is_published=1`、生成 snapshot，但状态留在 staging。`_latest_published_version`、精确 pin 查询与 batch resolver 都只接收 NULL/ready，于是整张卡没有 resolved version。单对象有文件 bundle 时发布会置 ready，与验证机描述的差异吻合。本轮没有连接验证机，不能把推导冒充该机器的 live SQL。

**改动。** 成功发布并创建 snapshot 后，无文件的内容 workflow 也关闭 staging 为 ready。为已发布旧数据增加只读兼容路径，不修改用户数据库：仅 staging + content_release + workflow + 无 package/bundle + 已发布 + snapshot + general_workflow_v2 + 正确安装 metadata 才可进入候选；还必须通过内容 owner `_check_general_batch_target(..., published=True)` 的精确部署项/版本、原内容投影、provenance、冻结依赖及重新编译哈希检查。无证明、错误 family、指纹漂移、有文件 bundle、未发布版本均继续拒绝。个人/系统 pin 保持精确，不退到其他版本。

没有改动内容安装的 `_verify_general_run`、运行材料指纹、提交证明或批量子运行证明。启动仍经 `resolve_public_run_target`/canonical runtime policy；工作流输入、分组与执行 owner 没有改变。

**验证。** 复用现有通用表格批量 definition 构造同形冻结 judge 工作流；并在真实 PostgreSQL 内容安装/验证/正式激活回归中核对无文件版本 ready，改回历史 staging 形态后用真实内容指纹 owner 验证 library 和 public run target 可用，改动业务正文后立即拒绝（43 项生命周期回归通过）；PostgreSQL 回归验证同一 staging 已发布数据的单对象查询和 batch 查询一致；library 投影恢复 resolved version 与可用动作；拒绝没有 snapshot、未发布、有 bundle、错误来源/family及内容 owner 报告漂移的情况。内容导出/安装严格指纹往返、业务漂移拒绝也列入全量引用模块测试。

## 真实验证

独立空数据库 + 私有 Redis + 当前工作区 FastAPI ASGI 实例；走产品 HTTP 路径，登录为普通 member。只在内存中复制模型注册路由和健康/资格配置，不复制患者材料、能力或知识库；模型配置仅由主仓 `scripts/dev/run-with-local-env.sh` 加载。lifespan 未启动，不触发主仓启动修复或 reconciler。临时入口将可能出现的 domain task 绑定本工作区 executor 立即领取，生产队列/领取策略未改。

路径：表单 create → prepare → generate → 精确保存版本 preview-stream → 关联试跑 → skills publish（仅本人）→ pinned-sessions/resolve → library multipart 上传合成 TXT → pinned messages 携带 file_ids。没有绕过资格、试跑、发布或读取门。

**已通过。** 文字试跑 success；上传附件写入运行 input_files；专属运行 success；轨迹包含 read_uploaded_file；输出和持久化 assistant 正文包含只存在于附件中的 `FILE-739-UNIQUE`；最终结果为九个栏目。真实模型 HTTP 请求 **3/40**，HTTP 发送前有限额，未重抽答案。未将 completed 回执单独当成功标准。

证据：[live-summary.json](ui-walkthrough-create-use.evidence/live-summary.json)、[合成结果](ui-walkthrough-create-use.evidence/synthetic-output.md)、[合成输入](ui-walkthrough-create-use.evidence/synthetic-case.txt)。隔离数据库与私有 Redis 已清理；最终只读复核本轮 `uiwalk_*` 数据库数量为 0，私有 Redis 6429 端口已关闭（`cleanup-check.json`）。没有向主仓服务发布能力。

## 最终验证

- 直接引用生产改动模块：188 个单测模块，3,030 项执行无失败；两个缺 FK 夹具的类补上合成版本后另行执行 10 项：10/10 通过、零跳过。另有 32 个 patch/动态引用模块：833 项无失败，其中 6 个旧接口退役测试保留原跳过标记，不计为通过。定向集成检查 208 项通过。
- 创建表单 DOM：79 项最终通过（含 PDF 临时读取失败提示）；23 个前端引用测试文件均通过。
- tsc：最终代码通过。
- 平台验收：**2,906 项执行，失败 0、错误 0、跳过 0**；最终运行 `verified-platform-output-launch.log`，原始结果 `acceptance-retry.log`，总耗时约 711 秒。
- manifest：只在末尾追加 `ui_walkthrough_create_use`；既有分组、模块及顺序经 JSON 对比保持完全一致。
- 抽出的上传读取 block 与原代码逐字一致；Git diff whitespace 检查通过。
- 基线额外发现：对话展示测试在原 HEAD 也失败（候选缺当前必填字段），只补齐测试夹具，保留“一个主要面板/一个能力选择面板”的原断言，未改变展示逻辑。
- 验收启动故障仅在本任务 runner 处理：读取共享 Node 依赖，任务内 Node 启动适配器仅在命令已显式选择 reporter 时移除重复参数，其余保留原验收所需 spec 输出；不改生产服务或通用发布门。

汇总证据：`ui-walkthrough-create-use.evidence/verified-summary.json`；精确改动文件及哈希：`task-files.txt` / `source-hashes.json`。测试依赖软链接不在改动/提交清单中。

## 交付边界

Now：六项平台修复、离线及合成真实验证。
Later：Claude 提交/合并后按原页面路径验收，尤其焦点/滚动、输入法及 Word/PDF 下载。
Not needed：药历内容质量/补年份修复、具体技能专用处理、原生 DOCX 新生成协议、主仓数据迁移、生产隔离队列改造、扩大模型评测。

只修改本工作区文件；没有 Git 写操作、主仓源码改动、重启服务、SSH 或发布到主仓。原有 `.codex-out/` 未纳入本任务改动/提交范围。
