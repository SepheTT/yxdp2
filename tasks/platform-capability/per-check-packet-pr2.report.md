# PACK-PR2 执行器交付报告

状态：**PARTIAL**。逐项执行、持久台账、最多一次纠正、汇总、公共封存及范围先判接线已实现；真实验收尚未执行。最终平台验收 2565 项零跳过通过；完整测试仍有两项基线已存在的断言失败。

## 冻结目标与边界

目标是在明确声明 `packet_execution.mode=per_check_packet/v1` 的版本上，将每个对象×检查项变成独立执行单元；包中只有该项规则、声明所需原文和字段。完成标准：单包至多两轮逻辑提交、跨 worker 共用四槽、恢复不重发、取消迟到不能保存成功；原矩阵覆盖不缩水，artifact、数据库保存与公共封存沿用现行出口。未声明版本保留原路径。

工作区为 `yxdp2-wt-packpr2`，分支 `feat/per-check-packet-pr2-executor`；起始 HEAD/origin/main 均为 `0d9d57ed791bfeade219bd307b7e718ac2056d4f`。已读 AGENTS 的执行标准、两份优先文档、Skill 创建协议、主方案相关章节与范围先判 addendum/三份前置报告。主方案已有代决策确认，本次按确认范围实现，未扩展创建助手或平台能力。

因果链：PR1 已冻结检查声明和版本身份，但执行门仍拒绝启动；原模型循环一次面对多项/多对象，输入会随覆盖面增长。本次由宿主按冻结身份准备单包，用单行提交合同收口；结果在本包独立阅读台账和证据门下合格后才进入纯矩阵组装。数据库 profile 白名单原本不接受小包，因此只扩展现有 iteration 表约束，保留旧 profile 条件，没有另建台账系统。

## 实现与机制证据

| 位置 | 本次行为及原因 |
|---|---|
| `per_check_packet_service.py` | 冻结 run/version/object/check/spec/generation 身份和 payload 哈希；每包独立连接、registry、实际交付窗口、单行工具合同和公共封存。失败与医学需人工分别保存；父运行只采用已封存、重新授权的结果。 |
| `per_check_packet_input.py` | 表格冻结行/字段与既有用药源定位两种 adapter；本项声明字段、同组关联字段均需有来源。没有来源的 context/field 显式记缺口，不猜医学数据。范围交付不能授予小包阅读权限，新包从零已发送字节开始。 |
| `packet_capacity.py` | PostgreSQL session advisory locks 管理四槽，排队等待时检查取消/期限，HTTP 活跃期间不按 TTL 偷释放；范围调用与 packet 调用共用这些槽。只对 packet 父运行接入共享槽，旧范围路径不变。 |
| `workflow_v2_iteration_store.py`、`database_pg.py` | 复用现有表与父 executor lock，新 profile `per_check_packet/v1`；CAS 状态/attempt、先保存逻辑轮数再调用、保存传输响应和结果。成功终态与父取消请求用行锁串行，迟到响应不能覆盖取消。未知 running outcome 转失败，不自动重发。 |
| `PacketBudget` | 继承父 S/O/C/T、原传输重试和截止时间；逻辑两轮由 packet ledger 控制。移除本包不存在的最终 ACK 预留，不设置 `finalizing`、不把 HTTP `max_attempts` 强设为 2。每包继承父冻结额度和范围阶段已用计数，包内累计量沿原传输预算约束；未新增主方案 §14 明确另批的 general 跨包累计硬门。 |
| `check_items_contract.py`、`structured_table_result_service.py` | 抽出纯矩阵/报告组装；阅读与依据合格判定仍调用现行机制。范围外保留 `host_scope`，缺失项为 `host_missing/not_checked`；`model_submitted_pairs` 不计入 host_scope。 |
| runtime / lifecycle / continue / trial proof | PR1 执行门改为可执行；从生产同步、流式、worker 路径进入 executor，沿用 workbook artifact 与公共出口。继续执行不重置 ledger，已封存结果先收养再判新派发时限；输入准备或范围阶段取消仍保留完整分母与已完成范围结论；试跑证明检查逐包/范围对应的真实 transport audit。 |

最多一次纠正只反馈格式缺口或证据缺口代码，复用相同输入，不回送整份旧答案。单包失败不扩大 payload、不补读、不拉其他检查项。每次原传输尝试的预算 admission 重新检查父取消/权限，避免首次 HTTP 后取消仍发送重试；原 HTTP attempt 上限不变。字段原文来源缺失时不回退完整对象：当前表格 owner 仅支持完整冻结行，字段限定原文记 `packet_field_original_unavailable`；用药字段按已有 field_sources，未知 context 不猜来源。

缺失项在宿主汇总中保留；矩阵组装没有额外模型调用或完成 ACK。

默认关闭没有另加全局启用开关：版本必须显式声明并通过冻结/adapter 校验。旧版本及执行器不可用情形仍有 fail-closed 测试。没有更改模型选择、证据/阅读规则、预算公式或 v1 角色；没有前端生产改动，`tsc` 不适用。

Now：上述 PR2/PR2b。Later：PR3 的 query/章节依据准备、PR4 本院规则/文书 adapter、PR5 创建助手、PR6 明细与启用。Not needed：新队列服务、新模型策略、通用协议和医学字段启发式。声明了待准备 references 时记录 `packet_reference_preparation_pending`，不生成虚假交付；需 reference_original 的结论仍受现行证据门限制。local_rule/v2 策略继续拒绝进入本次 adapter。

## 离线验证

槽的实现覆盖一次既有传输调用及其重试/退避，全部 packet 模型共享四槽，比按 model 分四槽更保守；没有改造旧 HTTP 重试循环，也不据此声称最优吞吐。最终权限检查后提交读事务，PG 四槽用例明确断言 transport 区间连接处于 IDLE。

运行器对全部套件使用同一文件互斥锁，每次先数 `pg_stat_activity`，达到 45 时每分钟复查；每套独立测试数据库，结束后 `dropdb --force`。模型和非本地网络使用项目测试 guard，全部资料为合成输入。manifest 原条目未删改，仅末尾追加四个新模块。临时依赖链接只复用现有安装，不执行 npm install。

已执行的聚焦检查：

- 原有指定八组检查，加范围/PR1/新模块：206 项通过、零跳过（`focused-a.log`）。
- 表格 direct/grouped 与真实 PG 运行出口：47 项通过、零跳过（`table-first.log`）。
- 中间小包聚焦：28 项通过、零跳过（`final-packet.log`）；覆盖流式/同步/worker 保存与 artifact/封存、两轮上限、格式与依据纠正、传输失败隔离、范围全排除/仅不确定继续、范围阶段取消、跨连接 CAS/四槽、迟到响应和恢复无重发。
- 最后冻结代码聚焦：34 项通过、零跳过（`packet-release.log`），源码哈希与 `implementation-sha256.json` 全部一致。包含取消前重试 admission、字段缺原文无完整对象回退、输入冻结取消、过期恢复完整已封存结果不重发、部分范围取消保留已封存排除项。
- 中间失败保留在证据目录：旧 trial mock 因额外查询失败已收窄；新 profile 约束缺口已修正；输入 fixture 缺少运行身份已补正。失败日志不能算最终通过。

最终平台验收：**2565 项全部通过，失败 0、错误 0、跳过 0，635.365 秒**（`platform-release.log`）；测试库已删除。之前两次平台套件各 2563 项零跳过通过；其后补入取消重试、字段原文范围、过期恢复及部分范围取消反例，前两份日志不作为最后冻结代码的验证。

最终 `test-all`：**14730 项，失败 2、错误 0、跳过 114，1095.305 秒，退出码 1**（`test-all-release.log`）。前两次各执行 14728 项，2 个失败、114 个跳过；失败均为路由诊断源码计数断言。HEAD 源码独立复现同样两项失败，见 `baseline-tests.json` 与 `routing-baseline-counts.json`：general_task 的 view 引用实际 0、旧断言要求 1，router 实际 4、旧断言要求 5。未修改这些无关路由或断言，也不把全套记为通过。HMAC 另行执行 3 项全部通过，因为 test-all 在后端失败后提前退出。前端无改动；最终 `git diff --check` 通过；manifest 保留原 99 组内容及顺序，仅末尾追加第 100 组；任务测试数据库剩余 0。

机制测试证明传输、保存和状态约束；合成模型返回的“不适用/需人工”不证明临床质量，也不证明真实模型 token 或耗时改进。

## 真实验收未完成及阻碍

只读生产能力清点见 [inventory.json](per-check-packet-pr2.evidence/inventory.json)。数据库只读核对见 [version-check.json](per-check-packet-pr2.evidence/version-check.json)，与 API 结果一致。指定 ID `b4407a2e-1636-4a59-b1a9-a47032c681d7` 是用药技能 `2b37e769-dfcf-42e3-8e2c-32dddb510e1c` 的未发布版本。其 `selection`、`duration`、`first_dose_timing`、`pediatric_dose` 四项均缺 PR1 必需的 `input_scope`、`source_quote`。按用户授权只加 packet 声明会被现有校验拒绝；本次没有修改基准版本、伪造声明或创建/发布其他版本。

沙箱只允许工作区和临时目录写入，不允许 `~/.yxdp2`。因此按用户指定退路，已交付 [本机执行说明](per-check-packet-pr2.evidence/README.md)、[真实运行脚本](per-check-packet-pr2.evidence/run_real.py)、[隔离 8017 入口](per-check-packet-pr2.evidence/serve_isolated.py) 和 [脱敏人工参照](per-check-packet-pr2.evidence/manual-reference.json)。脚本语法、帮助入口及合成内容不进入工作区捕获的检查已通过（`runner-check.json`），**待 Claude 在本机执行**；不是本次真实运行证据。

入口通过主仓 `run-with-local-env.sh` 继承模型配置和登录环境，隔离 agent_runtime schema/Redis DB 13/评估捕获目录；本次 Python 路径不启动 Node runtime。运行前需确认 Redis DB 13 无其他任务，提供已确认的表格测试版本，并确认用药 PR1 元数据及允许的草稿变更范围。含患者内容的流、台账、响应、后端日志与 artifact 仅写私有目录；工作区捕获限哈希和整数计数，缺权限时直接停止，不绕过。

剩余真实验收为各一次 studio_eval，逐包核 s4 对象 2、7 的实际发送原文与四项结论；核父保存、artifact 与公共封存，再统计 HTTP/逻辑次数、输入 token 和耗时。同原文代次/模型路线确认后才与用户提供的 #862 基线 29 次、188 秒比较。本报告没有本分支的真实调用数、token、临床完成率或加速结论。

## 工作区与执行偏差

没有 commit、push、发布、修改主仓或重启 8000/3000，没有启动真实 8017 后端或发模型请求。既有 `.codex-out/` 保留。22 个源码/测试/manifest 哈希与聚焦、平台、完整套件启动哈希全部一致；HEAD 和分支未变、暂存区为空，临时 frontend/agent-runtime 依赖链接已移除。详见 [最终核验](per-check-packet-pr2.evidence/final-verification.json)；交付可供审查，不代表已合并或上线。

初次读取传输源码、以及中间 test-all 失败提取时，都输出过含鉴权字段名的源码，未输出实际凭证值；已即时说明。源码读取使用过滤器，失败提取已改为只输出用例名和统计。没有读取或打印 `.env`/`secrets` 或实际环境凭证，未打印患者身份。
