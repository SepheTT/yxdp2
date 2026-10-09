# 额度与时限三项实施交付

**READY — 审查修复及最终离线验收完成；真实质量复跑及完整检查项 p95 标定尚未执行。**

实施日期：2026-10-09（Asia/Shanghai）。工作区 `yxdp2-wt-limitfix`，分支 `feat/runtime-limits-derived`。开工基线 `101b2a0239cce4036b241c57d016a4090ff06bc2`，当时与本地 origin/main 一致。工作期间 origin/main 更新至 `f3e9b73c6b06083223620bce28fb25f434c2cae0`（#835/#836/#837）；已只读核对全部增量，与本轮 43 个任务文件的交集只有验收 manifest，双方均为末尾追加。没有 fetch/rebase/commit/push。后续 PR 整合需要保留双方 manifest 的追加项；本报告的测试结论仅对应当前冻结工作树，不宣称已验证最新 main 的整合结果。

依据：[只读审计](runtime-limits-audit.md) §1、§8.2 前三项。目标是解除模型容量与工作规模无关的限制，同时让触顶后的交付能对账。完成条件是容量、规模预算、父子约束和三类收尾有离线边界证明，首屏/导出公开完成度，旧冻结任务不升级，平台零跳过与 test-all 均通过。§8.2 第四项的阅读/工具 deadline 和 §8.3 架构改进没有实施。

## 1. 最终行为与原因

### 模型容量属于已解析的模型目标

`llm_model_registry.model_capacity` 为可空 JSONB，字段为 `accepted_input_tokens`、`effective_input_tokens`、`output_tokens`、可选 `source`。增加注册表创建/更新校验、查询和 `ResolvedProvider` 投影；不改模型路由、思考模式或资格策略。

迁移进入既有 #805 `init_pg_tables` 统一迁移列表：缺列时 `ADD COLUMN IF NOT EXISTS`，已有列由 catalog-aware 机制跳过 DDL；短事务/既有锁超时机制保持。只为启用提供商下启用的默认 `qwen3.8-27b` 行且 `model_capacity IS NULL` 时补初始值，不覆盖用户已配置容量。测试实际删除测试库旧列后重建、重复启动、保留自定义值，并在已有 reader 持锁时证明重复启动不重发该 ALTER。

| 模型状态 | 新任务 S | 新任务 O | 理由 |
|---|---:|---:|---|
| Qwen3.8-27b 初始标定 | 100000 | 16384 | 可接受输入 191239 仅证明能接收；L7 的 56643 正确、113242 错误，故有效上限留在失败样本以下，取约十万，不直接使用最大窗口。仍需真实质量验证 |
| 已知其他模型 | min(有效输入, 可接受输入) | 注册表输出上限 | 使用该路线实际解析的目标，而非另找一个默认模型 |
| 容量缺失/未知 | 60000 | 不增加旧输出配置 | 保守回退；无法从名字猜窗口 |

S 校验完整发送 payload（含工具定义/包装），token 为现有保守估算；O 限制实际请求 `max_tokens`，保留任务原本更小的输出要求。provider usage 与估算分别记录。通用工具请求、注册表结构化/普通请求、Chat streaming 和 Pi model gateway 共用容量入口；不改各任务原有表达/完整协议约束。

新运行冻结容量/版本/检查声明。已有 run/turn 缺少新预算标记时继续旧合同；模型容量后改不改变正在运行的 snapshot。Pi 新 composable 合同保留独立 48 次成本防线，把字节防线派生为 S×8，并另做 token 准入；旧合同保留 192000B，不原地升级。

病历新预算不再与旧 48000/360000/900 取最小值；完整对象枚举之后计算规模，材料 planner/runtime 与 bound_document 使用同一冻结值。旧预算仍走原来的 min。材料 schema 的安全声明边界调整为输入 2000000、累计 12000000、时间 432600；这只是配置边界，实际 S 始终受已解析模型有效容量约束，未放松原文单元、对象枚举、引用或证据验证。

### 单次 S 与累计 C、任务 T 分开

核心 owner 是 `backend/app/services/runtime_limits.py`。K 为冻结检查数（没有机器声明时预算用 max(1,K)），N 为完整冻结对象数，q 为既有路线并发数，不提高并发。

```text
item_seconds = clamp(ceil(120 + max(1,K) × calls_per_check × p95_call_seconds × 1.25), route_floor, 7200)
T = min(432600, ceil(max(1,N) / q) × item_seconds + 600)
C = clamp(max(1,N) × ceil(max(1,K) × calls_per_check × p95_prompt_tokens × 1.25 + 60000), 360000, 12000000)
```

| 路线 | p95 请求秒 | p95 输入 tokens（向上取整） | 每检查预留调用数 | item 下限秒 |
|---|---:|---:|---:|---:|
| 普通 native/deep | 21.18 | 57304 | 3 | 900 |
| 用户逐对象表格 | 21.18 | 57304 | 3 | 480 |
| 病历对象×检查 | 69.65 | 44436 | 2 | 900 |
| 固定 PPI 表格 | 66.01 | 17959 | 1 | 480 |

**标定限制必须保留：这些 p95 来自审计 §5.1 的单次 HTTP 调用，不是完整检查项耗时的分布。** `calls_per_check` 是保守预留（普通项搜索/判断/纠正，病历项判断/补查），1.25 和固定收尾余量也是预算选择，不能称为实测。冻结数据明确保存 `calibration` 和 `formula`。当前数据库未提供用户表格/病历每检查的同口径 p95，真实验证须补足；本轮禁止真实模型，未造数据或扩大 benchmark。

只读补充观察：成功 PPI workflow item 的 cost duration，2026-10-04T17:22:23Z 至 2026-10-06T16:02:39Z，n=1020，item p95=64.91315s，与 66.01s 的调用代理接近；用户表格/病历没有同口径样本。该观察只做 SELECT，事务 read-only，未把它当作各路线检查项实测证明，也未改正在跑的批量任务。

S 增长不乘进 C；C 按工作量和历史请求成本推导。普通 native/deep_agent 循环的 C 只记录为成本估计，原本无累计上限的循环仍无累计准入上限；病历和逐对象表格使用实际共享 C。比如模型有效窗口从 100000 调至 180000，同一规模的 C 不变。上下限防止小任务预算失控或大声明无限增长；到顶仍必须交付未完成清单。

用户表格按全部冻结子检查和对象数计算；一个对象串行技能时限相加，父按并发波次计算。PPI 固定 360s 单次 judgement/既有重试策略保留，外层按冻结对象、检查和并发推导。病历先冻结全量对象，再生成单对象 ledger budget 与父预算。

workflow_v2 的 T 按 DAG 最长路径推导，iteration 按冻结 max_items/concurrency 波次，重试纳入；C 累计并行/迭代实际工作数量，不用最长路径代替成本。冻结信息放在 `options_json._workflow_runtime_limits`，不改内容发布的 immutable inputs/fingerprint。resume 使用原 started_at 剩余时间。非 skill 节点原 deadline 保持，不扩大检索/阅读 timeout。

父模型累计池为 `options_json._runtime_input_pool`，沿用已有 run 行：并发子请求在独立短连接里原子 reserve，同一父 C 不被每个子任务独立消费；每次 HTTP attempt/重试计入估算，实际 prompt usage 单独累计，缺 usage 不写假零。准入依据 max(累计估算, 已返回实际 usage)；在途未知 usage 仍有估算误差，不能称为 provider 账单的精确硬上限。不会把数据库连接持有到模型返回。

workflow skill node、用户表格 dispatch、病历 fanout、Pi run_skill 从冻结结果取预算，子 deadline 再受父剩余 deadline 钳制。Pi 已选整个 workflow 时复用同一冻结图；保留现有两小时 grant，上限 7200s，工具加 120s 保存余量。既有真实 invocation 的绝对 deadline 传入子运行，防止外层先结束而子任务仍继续。没有调大 quote、sandbox 等其他工具 deadline，没有新服务。

### 收尾交付与完成度

input_cap / cumulative_input_cap / time_cap 时，逐项 accumulator 保留已验证结论，补齐所有冻结对象×检查。每项公开 `done` / `manual_required` / `not_checked`，原因是中文；缺项不会冒充合格引用，不绕过原有 evidence floor/完整单元校验。

普通文本仅按 `declaration(version)` 返回的机器可读检查声明做交付对账：标题存在计 submitted，全部待人工核对，不把“出现标题”当合格结论；缺项逐条列原因，显示“声明 N 项，交付 M 项”。没有可冻结声明的旧文本不猜分母。原始 evidence_floor 对象保持，新增对账放在 trace/completion/可见文本。

结果页首屏与 Excel 第一张完成度页显示“完成 x/y 项，未完成原因：…”。PPI、用户表格、病历逐项报告均有明细。成功保存的无 PPI 对象记宿主确认不适用，未启动的 skipped 仍是未检查。账本 `success` 继续表示执行/保存状态；另有公共 `completion.status` 与逐项状态，不将它解释为整体完成。普通技能页面的状态文案改“结果已保存”；Chart-QC 的既有状态未改变。空文本输出置 failed 并给中文原因。

## 2. 初次交付验证证据（审查修复前，当前结论见 §5）

初次交付的平台与 test-all 均通过，严格串行。以下是修复前历史证据，不替代 §5 的最终源码验收。每套启动前读取 pg_stat_activity，>=60 时应等待一分钟重查；本轮各次启动均低于阈值，没有触发等待。最终平台启动前为 39，最终 test-all 为 45。此前平台为 26，首次 test-all 为 42，遇锁槽清理错误的那轮为 52。没有观察到 too many clients，未用环境争用解释实现断言失败。

| 检查 | 当前结果 | 证据 |
|---|---|---|
| 新预算、workflow runtime、Pi host policy 针对性回归 | 85 项，零失败/错误/跳过；早于最终兼容修正 | `runtime-limits-derived.evidence/targeted-final.log` |
| 全量失败闭环：旧上下文、owner、source 身份与材料上限兼容 | 152 项 / 5.962s，零失败/错误/跳过 | `runtime-limits-derived.evidence/full-suite-repairs.log` |
| CheckItemsReport DOM | 原 4 场景及三类预算原因通过 | `runtime-limits-derived.evidence/dom-checkitems.log` |
| UserTableReview DOM | 完成度与原有交互通过 | `runtime-limits-derived.evidence/dom-user-table.log` |
| SkillRunDetailPage DOM | 12 场景通过 | `runtime-limits-derived.evidence/dom-summary.log` |
| agent-runtime TypeScript | tsc --noEmit 退出 0 | `runtime-limits-derived.evidence/agent-typescript.log` |
| 平台 manifest 验收 | 2129 项 / 525.189s，零失败/错误/跳过，退出 0 | `runtime-limits-derived.evidence/platform-closure.log` |
| test-all 后端发现测试 | 14455 项 / 1398.714s，零失败/错误，114 项既有 skip | `runtime-limits-derived.evidence/test-all-closure.log` |
| test-all HMAC proxy | 3 项 / 0.14s，全部通过；整个脚本退出 0 | 同上 |
| manifest | 仅末尾追加新组，原有组顺序与值全部相同 | 与 HEAD JSON 比较验证 |
| git diff --check / source SHA256 | 通过 / 43 个冻结文件全部一致 | 交付末检，`source-sha256.json` |

test-all 的 114 项 skip 来自原套件 opt-in 集成/真实沙箱或真实数据缺失/退役路径等；保留原跳过条件，没有为本轮新增 skip，也没有把它们写成已执行。要求零跳过的平台 manifest 则实际执行 2129 项、零跳过。

新增模块覆盖容量缺失/未知/已知、S 下/等/上、O 下/等/上、S/C 分离、检查与对象/并发公式上下界、旧冻结与模型增长、父绝对 deadline、图关键路径/迭代成本、Pi 旧/新合同与整个 workflow 同预算、三个停止原因保留已完成结论、Excel 分母、普通文本遗漏、表格保存 success 与公共完成度、PPI 不适用和未启动区别、旧库幂等无重复 ALTER、并发父 C 原子准入及 usage。

开发中出现过真实失败，均未算通过：child_version 读取前使用、timeout mock 新签名、mock ctx 缺 deadline、首次 Node 依赖缺失、immutable inputs 中加入预算造成发布 fingerprint 不匹配、Excel 局部变量覆盖 sheet。修复后平台两次全量 2127 零跳过通过；此后新增 whole-workflow 父子一致及 PPI 不适用测试，再做本报告最终验收。一次 test-all 为完成父子预算修正而中断，不算通过。首次完整 test-all 的 3 失败/15 错误归并为：Pi host 容量查询错误进入创建助手 owner、旧调用上下文缺新字段、容量预解析不应生成无关随机 source ID、两组测试仍把旧材料上限以上视为非法。修正后 152 项回归通过；保留首轮失败日志 `test-all-first-complete-failed.log`。最终全量结论只引用最新源码冻结后的日志。

可复现命令（须用新 *_test 库；两套依次执行，先检查 PG 活动连接）：

```bash
TEST_PG_DSN="$TASK_TEST_CONNECTION" \
  PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  bash scripts/acceptance/run_platform_acceptance.sh
TEST_PG_DSN="$TASK_TEST_CONNECTION" \
  PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  bash scripts/test-all.sh
```

三个 DOM 文件分别使用 `frontend` 中 `node --import tsx src/components/skill-run/<文件>.dom.test.tsx`；TS 使用 `agent-runtime` 中 `node node_modules/typescript/bin/tsc -p tsconfig.json --noEmit`。依赖读取主仓现有 node_modules，worktree 的忽略 symlink 没有修改主仓依赖。

兼容修正后的首轮全量：14455 项 / 1038.245s，零断言失败、1 错误、114 既有 skip。唯一错误是隔离 schema 的 `DROP SCHEMA ... CASCADE` 清理时 PostgreSQL `out of shared memory` / `max_locks_per_transaction`，不是三项实现断言失败；但脚本退出 1，未算通过。保留 `test-all-lock-memory-failed.log`。观察结束后的锁数 29、活动连接 55、max_locks_per_transaction=64/max_connections=100，无法从结束快照还原失败瞬间峰值。未调参数/重启/杀其他会话。旧测试库删除，新库 `runtime_limits_1009_final_test` 单独复验该例通过（0.933s、零跳过），随后活动连接 45 时重跑全量；单项通过不替代全量。

最终新库全量中，该迁移/清理例再次通过，整个 test-all 退出 0。43 个生产/测试/manifest 文件 SHA256 见 `runtime-limits-derived.evidence/source-sha256.json`，不包含日志/报告/用户原有未跟踪内容；交付末检全部一致。`runtime_limits_1009_test` 与 `runtime_limits_1009_final_test` 均已删除，pg_database 查询两者计数为 0；删除最终库前该库活动会话为 0。Git HEAD 和分支保持开工值，index 为空。

## 3. Claude 合并、部署后真实验证步骤（本轮未执行）

请在用户批准合并/部署、现有 PPI 批量结束后执行，先记录实际部署 SHA 与生产 schema capacity，保留原模型路由/思考模式、技能版本、检查定义、对象清单、证据政策、并发。不得重写旧冻结 snapshot。读取配置不读取/打印 env 或 secret；报告使用脱敏名称，不导出病人原文。不要将下面计划写成已通过。

1. **PPI 新 50 / 旧 60 对照**：固定相同技能和来源资料。只读导出原 60 的冻结值与已有结果；另建 50 对象新 run，保留 manifest/count/checks/model snapshot。旧 60 应继续旧预算，不因上线容量字段而升级；新 50 应呈现新 S/O/T/C。按交集对象比对原文完整度、最终合法逐项结果、failed/manual/missing 分布、墙钟和调用成本，不能把新 50/旧 60 总数直接比较。若要重跑旧 60，创建新 run；原 run 只作为旧冻结兼容参照。
2. **病历 s1 / s4**：只读留存旧 run 及 84/32 等历史分母的原始证据，然后用同一冻结技能/病历版本各新建一次。核对宿主实际全量对象×检查分母、单次 S 是否不再被 48000 固定 min、C/T 是否依规模变化、子预算不超过父剩余时间。逐项检查引用/完整单元仍通过、已完成未被收尾覆盖、缺项都有原因、首屏和下载分母一致。长上下文正确性须逐项人工核验，不能只看传输 200 或 success。
3. **深度检索多药题**：冻结药物与子问题清单，用原题在新 turn 验证；保留旧 turn 预算作只读对照。分别记录检索候选、准入、实际阅读/模型可见来源及最终合格引用。容量增长后若仍被 reading/action/完整单元限制阻断，公开剩余药物/子问题及具体原因；本 PR 不修该层，不用更多候选冒充读到。核对普通文本声明/交付对账与需人工状态。
4. **触顶体验**：优先复用实际出现的 input/C/time 触顶，不扩大真实 benchmark；必要时在明确批准的 sandbox 新运行里下调该 run 冻结预算分别复现，保留模型能力、证据政策。不得改原 run 或生产全局限制。每类都核对 done 保留、其余逐项状态、中文原因、空白 success 不存在、首屏与导出一致。

每个 run/对象/检查保存下表，不把估算 tokens 和 usage 混成一列：

| 观测项 | 保存位置/核对方式 |
|---|---|
| 实际 S/O/C/T、item_seconds、route、K/N/q、formula/calibration、父绝对 deadline | skill snapshot `_runtime_limits`；workflow options `_workflow_runtime_limits`；PPI/user inputs `_table_review.runtime_limits`；record ledger frozen_input.runtime_limits；Pi host/invocation 合同。核对父子冻结值及实际剩余钳制 |
| 每次输入/输出、requested max_tokens、重试次数、耗时 | llm_call_audit 的 prompt/completion tokens、attempt、elapsed_ms，与 generation.runtime_capacity；缺 usage 标 unknown |
| 累计输入估算/实际/有 usage attempts | options `_runtime_input_pool` 的 limits/estimated/actual/attempts/actual_attempts；加上 loop trace。核对并发共享 C，未知 usage 不当作零成本 |
| stop_reason 与用户原因 | agent/workflow trace、ledger error_code/safe_reason、completion 项 reason；每个缺项与停止原因关联 |
| expected/submitted/resolved/missing | check_items completion 的 expected_pairs/model_submitted_pairs/resolved_pairs/host_missing_pairs；table completion 或 text_completion 的 expected/submitted/resolved/missing；manual_required 单列，不把 submitted 当 resolved |
| 总耗时/对象/检查耗时 | run duration_ms、ledger cost、每检查起止事件（若旧证据无此字段，标缺失，不反推假 p95） |
| 证据安全与结果一致 | 合格引用、实际读入 source identity、首屏/Excel/封存报告、旧完成项逐项 diff |

真实接受条件：没有因扩大容量削弱证据/完整单元检查；新容量来自所选目标；旧冻结保持；父子时限一致；每项都有明确状态和原因；保存 success 无法遮住部分完成。真实质量、每检查耗时标定和迟延分布只能由这些运行确认。若请求预算公式的实测标定必须以“完整检查项 p95”而不是本轮 per-call 代理为门槛，则该门槛当前未完成，不能以离线通过替代。

## 4. 边界与交付约束

Now 只包含三个授权变化；Later 为真实复跑校准检查项耗时及有效窗口理解质量；Not needed 为统一放大所有常量、无限轮次、新服务、架构协议或阅读 deadline 改造。

本轮未读取 `.env`、`.env.*`、`secrets/`；应用测试 bootstrap 在导入前启用 mock/隔离，不读取环境文件。不写 `pharmacy_review`；补充统计为独立只读 SELECT。没有重启服务、调用真实模型、SSH、改主仓文件、stage、commit/push。原有 `.codex-out/` 和用户提供审计保持。新报告、代码、测试和末尾追加 manifest 待后续单独授权提交；审计应随同一 PR 交付。

## 5. 审查修复

修复验收完成日期：2026-10-10（Asia/Shanghai）。

目标冻结为：修复三项已授权改动的审查缺陷，不变更模型选择、思考模式、证据门或服务状态。完成条件为病历 61+ 分页全量交付、巨大 N 仅被预算钳制、普通循环不新增累计停机、编号说明不冒充检查声明、容量初值不污染同名部署、声明边界不直接放宽旧运行，以及最终平台零跳过、test-all 和前端 tsc 通过。

### 修复与代码依据

| 审查项 | 修复及验证 |
|---|---|
| N/q 的 60 硬限 | `runtime_limits.py:162` 仅校验非负整数 N/正整数 q，不限制 60；整数波次避免巨大 N 的浮点溢出。N=0 的预算按 1 计算，冻结分母仍为真实 0。T 最大 432600 秒、C 最大 12000000，item 最大 7200 秒。测试实际构造 BoundDocumentInput 的 61/84 条分页，调用 input_sent 后核对全量 navigation_sent；另测 N=10^400 与 q>60。固定 PPI 的 60 张上限保留在 `table_review_service.py:25`，经 NodeFailure 给出“固定处方流程支持1至60张处方”，没有通用 ValueError。既有 opt-in 病历逐对象 fanout 的 50 对象限制属于另一合同，未在本轮变更；61/84 回归验证 bound_document 全病历路线。 |
| 普通循环新增 C | `apply_budget` 保留 route=general 且原 max_total_input=None；冻结标记记录累计准入是否启用。`freeze_pool:96` 不给 general 建共享池；`reserve_pool` 对活动的无累计上限循环跳过父池准入，防止经 workflow 继承新增限制。病历、用户逐对象表格、固定 PPI 的规模 C 和父子共享池继续有效。 |
| 从编号说明猜 K/完成度 | `declared_checks:153` 仅消费 declaration(version)，其他返回 []。预算用 max(1,K)，实际 K 与 checks 保持 0/空。`expose_text_completion` 无 checks 时不添加 completion/text_completion 或用户前缀；空答复仍 failed。logic_notes/clinical_intent 中“1.”与“2、”回归通过；机器声明的遗漏对账与 evidence_floor 保持。 |
| 同名模型初值 | 当前只读查询仅一行 qwen3.8-27b，为启用默认行；general_task 无专有路由，resolver 的默认分支选择该行。不能由同名推断其他部署容量，迁移限定 is_default_chat、模型/提供商均 enabled 且容量 NULL。测试用两提供商同名行，仅默认行获得初值，另一行保持 NULL；重复迁移不覆盖自定义值，不重复 ALTER。 |
| 材料声明上限 | `contracts.py:65` 的 2000000/12000000/432600 是可保存声明边界。新运行实际 S/O 由 `capacity_limits:40` → `freeze_version` 从已解析目标冻结，`admit_target_payload:47` 在完整实际请求处钳制；T/C 由 `derive_budget:162` 钳制。材料 `runtime.py:381`、`skill_input.py:106` 只用宿主冻结值覆盖实际预算；BoundDocumentInput 全量枚举后 `apply_budget`，并受父绝对 deadline 钳制。发现旧 RunBudget 会直接消费扩大声明，已修：`run_budget.py:31`、BoundDocumentInput 的 legacy 分支及 RecordSkillInput 的 legacy plan 全部恢复旧 LIMITS 上限，`batch_check_service.child_wait_budget` 也钳制旧等待时间。扩大的 stop_supplement_seconds 同样被旧值钳制；新值仅由冻结 T/收尾预留派生。新增大声明回归验证旧 S=48000/C=360000/T=900，不因 schema 变化扩大。 |

`general_task_service` 的再次 seal_submission 只在完成度改变输出之后刷新既有交付封存摘要，继续同一 verifier，未修改证据准入或模型政策。清理了 llm_registry_service 中七处不消费容量的 qualification/路线维护 SELECT 扩展，保留实际 resolver、注册表 CRUD/列表所需容量字段；其余逐文件 diff 均属于下表三项。

### 真实长循环 usage 论证（只读，无真实模型复跑）

同审计 §5.2 的固定窗口：2026-09-25 19:41:54+08 至 2026-10-09 19:41:54+08。独立 psycopg 连接，启动 default_transaction_read_only=on、20s statement_timeout、1s lock_timeout，实际 transaction_read_only=on，只 SELECT 用量/时长/模型 ID 与默认标记，结束 rollback；未导入应用或读取配置文件。证据见 `review-readonly-audit.json`，不包含病人文本或凭据。

- 成功 run `8158113c-7f56-41a4-941c-a5f82ed282fd`：40 HTTP attempts，usage 全部存在，累计 prompt=1160286，单次最大 53773，run 墙钟 184.977s。原默认 S=60000/T=900 的循环预算可以覆盖该样本。错误的新 C=360000 会在真实累计达到上限之前就预留完整 S 而提前停，无法覆盖该成功样本。
- 修后直接重放这 40 个 prompt usage（保持时钟不触顶，不调用模型）：原循环与新 general 循环每轮 stop_reason/admit 均允许，累计相同，max_total_input 均 None；同时验证 freeze_pool 不写新池，父 workflow 也不能给无累计上限循环新增 C。样本墙钟低于不声明检查时的 900s，单次低于新 100000。因此该样本不会因本轮 S/T/C 比原行为提前停止。
- 审计最大累计 4652275/49 attempts 对应 failed run，明确不当作成功长循环证据。另有成功 26 次/1024469 等样本支持 360000 不足。usage 重放只证明预算准入行为，不能宣称真实答案质量复跑或完整历史上下文重建。

### 最终验证（完成）

- 新增测试首次复现：41 项，5 failure/6 error（包含 subtest）；日志 `review-targeted-before.log`，不是通过。修复后针对性 41 项 / 3.906s，零失败/错误/跳过（在最终父池补修和旧批量等待回归之前）。
- 前端 `node node_modules/typescript/bin/tsc --noEmit --incremental false` 退出 0，`review-frontend-tsc.log`。
- 一轮平台验收因发现父池继承风险而中断，不算通过，`review-platform-interrupted.log`。随后冻结最终 45 个生产/测试/manifest 文件，平台/test-all 严格串行。最终平台 2164 项 / 620.899s，失败/错误/跳过均为 0，脚本退出 0，日志 `review-platform.log`；启动前连接 55。test-all 在平台结束并删除旧测试库后从新库启动，启动前连接 43；后端 14463 项 / 1102.149s，零失败/错误，114 项既有跳过；HMAC proxy 3 项 / 0.12s 全通过，完整脚本退出 0。日志 `review-test-all.log`。两套未并行。
- 原 manifest 全部已有分组顺序与值不变，保留前轮追加组，仅末尾新增审查回归组。源码冻结为 `review-source-sha256.json`。
- 审查早期针对性测试连接数 62，等待一分钟复查降至 52 才启动；中断轮次平台连接数 71，等待一分钟复查降至 57 才启动（各自日志记录两次 preflight）。最终平台 55、test-all 43，直接启动；没有并行两套全量或终止其他会话。

操作纪律说明：前期读取用户指定旧报告与测试脚本时，把报告/代码中的明文测试连接串及测试敏感赋值带入工具输出，违反禁止打印要求；已承认违规并从报告移除连接串。后续改用受控 runner，连接资料仅在进程内由代码测试默认值构造，输出过滤连接串/敏感赋值；没有读取或打印真实环境变量值。未读环境文件、未写业务库、未重启服务、未 SSH、未改主仓、未 stage/commit/push。平台后测试库活动连接为 0，删除后 pg_database 剩余计数 0，见 `review-cleanup-after-platform.log`；test-all 从同名全新库重建；结束后再次确认无活动连接并删除，pg_database 剩余计数 0，见 `review-cleanup-final.log`。最终 45 个源码/测试/manifest 哈希全部一致，manifest 旧分组前缀完全相同，git diff --check 通过，HEAD/分支未变、index 为空。汇总 `review-verification.json`。

### 逐文件三项归属

① 已解析模型单次容量；② 按冻结规模推导预算/父子约束；③ 触顶交付和公开完成度。下表覆盖全部 45 个待提交源码、测试和 manifest 文件（原 41 tracked + 2 新 owner/测试 + 本次新增改动的 run_budget/bound delivery 测试），均已逐文件看 diff。

| 文件 | 属于三项 | 必要性 |
|---|---|---|
| `agent-runtime/src/runtime/agent-runtime.ts` | ② | 允许 run_skill 消费冻结 T 的工具合同 |
| `backend/app/api/v1/llm_registry.py` | ① | 容量字段 API |
| `backend/app/core/database_pg.py` | ① | 容量列幂等迁移与默认行初值 |
| `backend/app/llm/chat_stream.py` | ①② | 完整 payload S/O 与父池累计 usage |
| `backend/app/llm/registry_runtime.py` | ①② | 目标容量准入和 per-attempt 累计 |
| `backend/app/services/agent_default_tool_executor_service.py` | ② | 传递宿主预算和父绝对 deadline |
| `backend/app/services/agent_model_gateway_service.py` | ① | Pi 模型请求使用冻结容量 |
| `backend/app/services/agent_runtime_phase6_host_service.py` | ①② | Pi 冻结容量与技能/图工具时限 |
| `backend/app/services/batch_check_service.py` | ② | 子等待使用冻结 T，旧声明不放宽 |
| `backend/app/services/check_items_contract.py` | ③ | 逐项报告公开完成度 |
| `backend/app/services/deep_agent_tool_runtime_service.py` | ①②③ | 工具循环接入预算及文本完成度 |
| `backend/app/services/general_task_service.py` | ①②③ | 新 run 冻结、传输准入、收尾对账及刷新封存摘要 |
| `backend/app/services/general_workflow_v2_executors.py` | ②③ | child 父剩余 deadline 及预算错误中文退出 |
| `backend/app/services/general_workflow_v2_runtime.py` | ①② | 冻结图容量、关键路径预算、恢复剩余时间 |
| `backend/app/services/llm_registry_service.py` | ① | 实际 resolver/CRUD/列表投影容量 |
| `backend/app/services/material_blocks/contracts.py` | ①② | 扩大可声明边界，实际运行另行钳制 |
| `backend/app/services/material_blocks/run_budget.py` | ①② | 旧运行不能消费扩大声明 |
| `backend/app/services/material_blocks/runtime.py` | ①② | 材料规划执行消费已冻结模型/规模预算 |
| `backend/app/services/material_blocks/skill_input.py` | ①② | 新预算覆盖，旧 plan 和 RunBudget 钳制 |
| `backend/app/services/record_per_object_fanout.py` | ②③ | 冻结父子预算，未检查原因和完成状态 |
| `backend/app/services/runtime_limits.py` | ①②③ | 唯一派生 owner、准入、普通无 C、声明/完成度 |
| `backend/app/services/skill_run_service.py` | ①② | stream 创建入口冻结预算并排除用户伪造额度池 |
| `backend/app/services/structured_table_result_service.py` | ③ | 保留合格项并补齐停止原因/完成状态 |
| `backend/app/services/table_review_export_service.py` | ③ | Excel 首张完成度和逐项原因 |
| `backend/app/services/table_review_service.py` | ①②③ | PPI 容量/冻结规模预算/公开完成度 |
| `backend/app/services/tool_loop_budget.py` | ①②③ | O 限制、实际累计记录及中文收尾 |
| `backend/app/services/tool_runtime/bound_document_input.py` | ①② | 全量 N 后推导，旧材料声明钳制 |
| `backend/app/services/tool_runtime/orchestration_tools.py` | ② | Pi run_skill 子运行继承宿主冻结 |
| `backend/app/services/user_table_review.py` | ②③ | 按全部子检查/对象和并发冻结预算，公开完成度 |
| `backend/tests/unit/test_batch_child_budget.py` | ② | 声明边界/旧等待钳制回归 |
| `backend/tests/unit/test_bound_document_delivery.py` | ①② | 61/84 条全量送达与旧材料大声明回归 |
| `backend/tests/unit/test_patient_record_material_blocks.py` | ① | 扩大声明的拒绝边界回归 |
| `backend/tests/unit/test_patient_record_templates.py` | ① | 材料模板声明边界回归 |
| `backend/tests/unit/test_record_per_object_fanout.py` | ② | timeout fixture 使用实际冻结预算 |
| `backend/tests/unit/test_runtime_limits_derived.py` | ①②③ | 模型/规模/旧兼容/长循环/完成度/迁移/共享池回归 |
| `backend/tests/unit/test_user_table_call_skill.py` | ② | node timeout mock 接口适配并保留原断言 |
| `frontend/src/components/skill-run/CheckItemsReport.dom.test.tsx` | ③ | 完成度、中文停止原因及结果已保存展示/类型/DOM 回归 |
| `frontend/src/components/skill-run/CheckItemsReport.tsx` | ③ | 完成度、中文停止原因及结果已保存展示/类型/DOM 回归 |
| `frontend/src/components/skill-run/SkillRunDetailPage.summary.dom.test.tsx` | ③ | 完成度、中文停止原因及结果已保存展示/类型/DOM 回归 |
| `frontend/src/components/skill-run/SkillRunDetailPage.tsx` | ③ | 完成度、中文停止原因及结果已保存展示/类型/DOM 回归 |
| `frontend/src/components/skill-run/TableReviewSummary.tsx` | ③ | 完成度、中文停止原因及结果已保存展示/类型/DOM 回归 |
| `frontend/src/components/skill-run/UserTableReview.dom.test.tsx` | ③ | 完成度、中文停止原因及结果已保存展示/类型/DOM 回归 |
| `frontend/src/components/skill-run/UserTableReviewSummary.tsx` | ③ | 完成度、中文停止原因及结果已保存展示/类型/DOM 回归 |
| `frontend/src/components/skill-run/table-review-types.ts` | ③ | 完成度、中文停止原因及结果已保存展示/类型/DOM 回归 |
| `scripts/acceptance/offline_manifest.json` | ①②③ | 仅末尾追加离线验收组 |

交付文档及证据同属三项审计/验证，不增加生产范围；用户原有 `.codex-out/` 不属于本次改动，不修改或提交。

| 文件 | 属于三项 | 用途 |
|---|---|---|
| `tasks/platform-capability/runtime-limits-audit.md` | ①②③ | 用户给定只读审计依据，未修改 |
| `tasks/platform-capability/runtime-limits-derived.report.md` | ①②③ | 三项交付及审查闭环 |
| `tasks/platform-capability/runtime-limits-derived.evidence/agent-typescript.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/budget-final.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/dom-checkitems.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/dom-summary.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/dom-user-table.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/environment-cleanup-recheck.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/full-suite-repairs.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/platform-closure.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/platform-final-verified.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/platform-final.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/platform-pass.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/platform-verified.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/platform.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/platform.log.final` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-cleanup-after-platform.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-cleanup-final.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-frontend-tsc.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-platform-interrupted.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-platform.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-readonly-audit.json` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-source-sha256.json` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-targeted-before.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-targeted.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-test-all.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/review-verification.json` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/source-sha256.json` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/targeted-final.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/test-all-closure.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/test-all-first-complete-failed.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/test-all-lock-memory-failed.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/test-all.log` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
| `tasks/platform-capability/runtime-limits-derived.evidence/verification.json` | ①②③ | 初次交付或审查回归日志/冻结证据，成败见 §2/§5 |
