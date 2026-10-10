# 聊天能力选用校验失败恢复

状态：PARTIAL。通用修复及原样真实参数验证完成；完整平台门禁仍有 1 个未修改的能力详情页 DOM 失败，不能宣称 READY。未提交或发布。

## 目标与边界

目标：JSON 容器字符串不再挡住合法工具调用；本轮已有能力候选、尚未选用时，无工具收尾不把任务改道为资料问答。以原样参数回归、宿主恢复端点回归和 5–10k 字合成住院记录真实新会话验证为验收条件。

Now：统一工具参数还原、原 schema 严格校验、明确失败反馈、宿主未完成选用提示、离线与隔离真实验证。Later：将 `content_source=request` 的实际子技能输入绑定到服务端原始请求，需单独确认范围。Not needed：PPI 专用路由、技能资产改造、模型/部署政策变更。

未创建、发布或隐藏技能；未改主仓、Git 索引或分支，未 SSH、提交、推送、发布或重启 8000/3000。`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 已读；本次为通用宿主修复，不是技能创作或接线。

## 根因与最小改动

1. Pi 的 `harness/execution/tools.js:prepareToolCall` 已提供 `prepareArguments`，调用顺序是准备参数 → `validateToolArguments` → 执行。原来的 object/array 参数不接受序列化字符串，失败产生本地工具错误，尚未到 Python 接受/执行入口，因而没有正式选用回执。
2. `Phase2ManualDriveAdapter.create` 现在为所有宿主工具装配该已有入口。按工具原 schema 递归还原对象/数组字符串，每个字段只解析一次；支持嵌套容器、数组项和本地 schema 引用。字符串是合法 schema 分支时保持原字符串；非法 JSON、错误类型、二次编码字符串、重复键、数值精度损失都拒绝。还原后用原 schema 的无转换校验挡住非法属性、枚举和嵌套原始类型；不删字段、不补字段、不猜内容。未出现容器编码的调用保留 Pi 既有校验行为。错误反馈带具体字段路径及“expected object/array rather than string”。
3. enhanced 在 `chat.py` 中解析为 `answer_mode`，仍走 Default Agent；只有 `source_qa` 模式走专用 Source QA。Node 的无工具恢复由 composable profile/受控合同启用，而非 enhanced 这个词直接决定。`defaultAgentNoToolRecoveryPrompt` 先询问 completion-preflight，再询问 controlled-no-tool-recovery；二者原来只对成功正式选择回执免除资料恢复。没有选择回执时，默认 `query` 提示强制调用 `document_source_quote`，正是误转资料问答的原因。
4. Python 现在依据当前 run/attempt 的持久化能力发现回执，生成 `selection_unresolved` 的固定宿主说明和候选清单，同时让上述两个恢复端点返回无资料恢复。模型候选正文被替换，不获得医学结论豁免。成功选用继续复用现有选择卡片与正式回执路径；未成功选用时不伪造选择回执/卡片，而采用用户允许的明确说明和候选清单。普通资料问答、能力已经运行、完整空发现允许的原生路径保持原行为。

## 长文本输入检查（仅报告，未修改）

- 服务端 `chat.py` 把整份请求写入 `execution_request` 与 `content_work_context.original_request`。正式选择候选的 `handoff_context.original_request` 不做截断；选择续轮会恢复原始 `execution_request`。
- 普通选择卡片提交能力 ID、精确版本及 `selection_source_turn_id`，由宿主恢复原请求后继续 Agent。专用入口另有 `pinned-sessions/fresh`：提交原文必须与父宿主快照完全一致，返回首轮内容为完整 `original_request`；`build_pinned_skill_input_text` 不截断当前消息，但会限制历史消息。这两种入口不能混为同一个输入保证；本次不创建专用技能任务。
- `run_skill` 的输入上限是 24,000 字符，超过上限会显式报错；`resolve_content_source(kind=request)` 同样检查上限，随后原样返回传入的 `input_text`，不会截断为空。
- 但此 `input_text` 来自模型工具参数，宿主没有用服务端冻结原文替换它。诊断回归证明：即使上下文保留14,405 字符的合成原文，模型只提交“点评PPI”，实际解析输入仍只有这句话；模型提交全文时则完整保留。原始请求另存于子运行 options，不等于实际输入已经得到绑定。因此可以确认长度机制不会截空，不能确认当前正常路径必定把全部长文本作为技能输入。此缺口按要求只报告，不扩大本次修复。

## 离线证据

Node 全量 301 项通过，0 失败、0 跳过；Python 相关测试 104 项通过。TypeScript 编译与 dist 同步，noEmit 检查通过。平台最终复跑：2,633 项，2,632 通过、1 失败、0 错误、0 跳过，695.971 秒。完整平台门禁未通过，不能宣称 READY。

平台首次完整执行为 2,633 项、9 个失败、0 跳过。其中 8 个失败是 Python 夹具要求 Node spec 报告但实际收到 TAP；明确指定 `NODE_OPTIONS=--test-reporter=spec` 后，相关 7 个 Python 入口复跑只剩 1 个失败：`SkillDetailPage.dom.test.tsx:173` 等待“暂时没有可查看的文件”未出现。该 DOM 组为 22 项、21 通过、1 失败、0 跳过，失败在两次完整/定向执行中均出现。对应 UI、DOM 夹具及 Python 入口与 HEAD 完全一致，身份核对见 `unrelated-dom-source-identity.json`；未扩大本次聊天修复去改它。

最终平台启动前 pg_stat_activity=25，临时库 `skillselect_39740_test` 已删除；定向复跑临时库也已删除。见 `offline-summary-retry.json`、`frontend-related-summary.json`。模型配置只通过指定主仓环境加载脚本载入，离线子进程使用明确 mock/test 配置，未读取或打印配置文件或凭据值。

先失败后修复证据、测试日志、数据库门槛和删除证明均在 `chat-skill-selection-recovery.evidence/`。首次测试启动器继承了生产功能开关，造成容量夹具路径错误及未完成验收；另一次诊断包装器改变了多进程主模块入口，影响既有 OCR 夹具，已移除；这些未完成尝试均保留但不算通过。可选的 `test-all.sh` 扩展检查在已知 TAP 报告格式问题尚未纠正时中断，不宣称通过。最终启动器仅给子进程系统环境和明确测试配置，一次只跑一套；每套开始前若 pg_stat_activity >=45 则每分钟等一次。本任务曾等待另一个工作区的同名测试锁释放，未终止其进程。

`offline_manifest.json` 只在末尾追加本次回归分组。tsc 同时修正了分支已有源码与 dist 的 `run_skill` 超时上限差异，这是构建同步结果，没有另改该源码。

## 本机隔离真实验证

使用主仓 `scripts/dev/run-with-local-env.sh` 加载模型配置，既有路由实际解析为 `qwen3.8-27b`，未改模型配置。私有端口为 backend 8018、Node 8118、Redis 6418（db 13），独立 `agent_runtime` schema；全局启动修复、调度器和迁移生命周期未启动。临时存储位于 `/tmp/skillselect-live-storage-20261011`，合成输入及模型捕获均在本工作区本报告同名 evidence 目录。

合成输入共 7,820 字符，含入院记录、14 日合成病程、重复/转口服 PPI 医嘱、出院小结及末尾“点评PPI”，没有真实姓名、编号或病例信息。新会话为 chat、pi_v1，明确提交 enhanced 偏好。实际只提交两个新会话输入，未选择或执行任何具体技能。

| 新会话尝试 | 结果 | 工具序列 | 实际模型调用 | 宿主耗时 |
|---|---|---|---:|---:|
| 1 | 启动器捕获目录变量误用，出站前失败，`agent_runtime_gateway_terminal_missing` | 无 | 0 | 0.571 秒 |
| 2 | 成功选择提示，完成回执 qualified=true、error_code=null | `list_skills → request_skill_selection` | 2 | 12.922 秒 |

耗时取 `agent_host_runs.created_at → terminal_at` 持久化时间差，不是客户端端到端计时。两次会话均无额外 `chat_session` 模型调用。第 1 次不算成功验证，也不能用来证明修复有效。

第 2 次真实出现与原案例相同的容器编码错误：模型原始 `request_skill_selection.content_source` 为 **string**，Python 持久化执行参数为 **dict**，本地校验错误数为 0。返回 7 个候选，各候选交接上下文保留完整 7,820 字符原请求。没有 `run_skill`、没有 `document_source_quote`，最终不是“未取得合格原文片段”。正确的聊天历史 GET API 恢复出 1 个 `capability_selection_required` 事件；已验证后台可见交互数据，未宣称浏览器渲染或实际技能运行通过。

证据：`live-1.json`、`live-2.json`、`history-verification.json`、`captures/`（2 个 completed 捕获）、`live-isolation.json`。未成功选用后的宿主兜底由 Python 回归证明；此次成功真实运行直接验证的是统一参数还原与正常选择路径。

启动器曾出现存储保护、两向鉴权映射、登录响应字段、捕获变量、汇总列名/历史 API 路径错误，已按当前代码契约定位；相关日志保留并明确不算通过。模型出站前错误均无模型调用。输入 2 执行已完成后，最初汇总用了不存在的 GET `/messages`，得到 405；随后只读收集持久化证据并通过 GET `/sessions/{id}` 验证历史，没有重跑输入或增加模型调用。

## 收尾与交付

`final-audit.json` 确认：任务临时测试库剩余 0；四个启动失败且无 session 的任务专属 schema 已删除；输入尝试 1/2 的独立 schema 保留审计。私有端口全部关闭；8000/3000 监听 PID 与任务开始完全一致。所有本次启动的私有进程已退出。仅保留合成验证记录和工作区证据。

`capture-security-audit.json`：2 份捕获均无已知环境凭据值匹配、无可疑凭据字段或 URL 内嵌凭据。`dependency-cleanup.json`：为测试临时建立的三处主仓依赖链接已撤去，未修改主仓依赖；未触碰原有 `.codex-out/`。最终 `git diff --check` 通过。

生产变更仅为统一工具参数准备入口、新参数还原模块、能力发现未选用的宿主收尾及两个恢复端点；附 12 个 Node 回归、7 个 Python 回归、dist 构建同步与 manifest 末尾新增分组。最终 `tsc --noEmit` / build 记录见 `final-compilation.json`；完整 Node/Python 日志见 `node-retry.log`、`python-related.log`；平台日志见 `acceptance-retry.log`。

Now 已完成。Later 仅报告两个独立问题：能力详情页 DOM 门禁失败、普通 Agent 选择后的实际技能输入尚未强制绑定冻结原文。本次不修改这两块；提交由 Claude 按任务文件清单完成。
