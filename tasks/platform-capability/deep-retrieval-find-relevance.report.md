PARTIAL

# 深度检索 Find：在文档截断前选择相关文档

指定的文档选择阻塞已修复，离线复现和固定版本重放证明目标共识能进入扫描与候选。**Q05 整题仍未交付疗程答案：第 4 页主体原文未实际读到、未引用。** 没有以工具成功或 qualified CompletionReceipt 代替答题成功；没有扩展到导航、动作限制、Query、复核、资格门或重排性能。

## 1. 冻结目标与最小改动

工作区 `yxdp2-wt-drfind`，分支 `fix/deep-retrieval-find-relevance-before-limit`；起始 HEAD 与本地 `origin/main` 均为 `3b0a5e2dc8e186abe98e8f35dc06528292c46a20`。起始仅有既存未跟踪 `.codex-out/`，未改动它。已读 AGENTS.md、两份优先文档、主仓提速方案 §12–§14 和指定诊断报告。

原因链：43 份获授权、固定版本文档 → 25 份含“疗程” → 按 `exact_match DESC, doc_id` 截前 8 份 → 目标共识未被扫描 → 文档内相关性无法救回它；只排除 chunk 的续查又被前位大文档占据。

本次完成条件：相关性在文档 LIMIT 前生效；Query 已识别文档先获得 Find 入口；Query 错选时保留全范围回退；同词续查向其他尚未扫描文档推进，剩余单元仍可继续检查；权限、版本、8 个候选及既有预算不变。真实验证另查第 4 页正文的实际读取与引用，不预设必然答对。

实现仅涉及两个生产模块：

- `document_retrieval_gateway.py`：把已有 `analyze_search_text` 通用词重叠排序抽为共用 helper，文档得分取匹配单元的最大得分，在 LIMIT 之前排序。顺序为检查次数少的文档、Query 已识别文档、相关性、严格 literal 优先、ID 稳定打破平局。无参数调用仍保留原 literal/ID 排序。
- `agent_controlled_excerpt_tool_service.py`：从本任务最近 Query 的已有 host state 取文档集合，不使用不断增长的 Find 发现集合；累计本关键词每份文档的实际检查次数，跨 Read 保留，加入续查请求签名。先推进到其他文档，再回到仍有未扫描 chunk 的文档。文档进度为宿主状态，不新增模型导航。

原 `resolve_retrieval_scope` 重校 ACL、冻结 `(doc_id, parse_run_id, projection_id)` 交集、来源读取身份校验、全范围匹配 SQL、deadline、预览与动作预算均保留。未新增服务/模型/关键词规则，未提高 LIMIT 或任何预算，未改资料库内容。

与在途改动：#851 同在 excerpt service 模块，但本次不改 `_maximum_reviewer_input_bytes` 等复核预留函数；#853 的父级继续分支未改，相关回归纳入 focused。只读检查 `yxdp2-wt-drtasks` 的当时 diff，涉及 completion service 和 Node 任务结算函数，没有本次函数重叠；不将它的未合并改动带入本工作区。

## 2. 离线与平台测试

新增 `test_deep_retrieval_find_relevance.py`，平台 manifest 仅在末尾追加该模块。用连接内临时表、43 份 eligible/25 份含词/目标 ID 后位的非医学合成集合，覆盖：旧选择排除目标、新选择进入扫描与候选；无 Query 首选时仍按相关性可达；调换 ID 不影响；8 份 Query 错选后下一批能触达目标；续查先走未检查文档且仍可回到剩余单元；未授权文档、旧 parse/projection 排除；跨 Read 的宿主进度、原默认排序及未封印 scope 拒绝。

| 检查 | 结果 |
|---|---|
| 新回归 + HEAD 原函数重放 | 5 项，4 个预期错误，0 跳过；旧接口没有文档相关性参数，旧集合断言确认目标不在前 8 份 |
| focused（新增、Find 现有守卫、检索边界、#851、#853） | 34 项通过，0 跳过，18.107 秒；包装进程 19.881 秒 |
| 平台验收 | 2456 项通过，失败/错误/跳过均为 0；套件 592.465 秒，包装进程 599.284 秒，退出码 0 |
| test-all | unittest 14621 项，失败/错误 0，默认跳过 114 项，实际通过 14507 项，1046.430 秒；HMAC proxy 3/3 通过；包装进程 1075.130 秒，退出码 0 |

测试通过共享 `/tmp/yxdp2-test-all.lock` 串行执行，启动前记录 `pg_stat_activity`；达到 45 时每 60 秒重查。focused 记录为 56 → 等一分钟 → 43；平台启动为 43，test-all 启动为 32。测试使用专用 `drfind_20261010_test`，结束后删除并核验不存在。mock/网络/存储隔离使用现有测试 bootstrap；默认 114 个跳过逐项保留在 `all-skips.json`，包含显式 opt-in 集成、未交付的历史私有 fixture、退役路径、进程元数据/外部 projector 等条件；未把它们说成已验证。

执行偏差：最初读取 test-all 脚本时误输出其固定测试鉴权常量；此输出不能撤回。没有读取 .env/.env.* 或 secrets 文件，没有输出真实凭据；后续使用白名单环境和脱敏日志。

准备错误：首轮测试运行器使用 libpq 格式连接配置，不符合 SQLAlchemy 初始化要求；改为内部构造 URL、先导入测试 bootstrap 后完整重跑。临时依赖仅链接主仓现有 venv/node_modules，没有安装或改主仓依赖。测试结束后三个链接均按原指向核对并删除；Node 仅编译既有源码用于验证，编译产生的两处 dist 差异恢复至任务前字节，没有交付 Node 改动。

## 3. 真实验证与 §13 对照

主仓 `scripts/dev/run-with-local-env.sh` 是唯一模型配置加载入口；登录读取 `STUDIO_USER/STUDIO_PASS`，无凭据输出。后端 8016、Node 8116、私有 Redis 6416、仅 agent tool job 的无 cron worker 都执行本工作区代码；后端关闭 startup bootstrap/修复/reconciler，未重启 8000/3000。Python 与 Node 都指定独立存储 schema `agent_runtime_drfind_20261010`；评估捕获关闭，日志/证据目录在本工作区。

首次准备的 Node 鉴权变量缺少 Python 所需别名，创建 Chat session 时 401/503，题目尚未提交、模型调用为零；修正并核对隔离 schema 的 session/entry 均为零后重启临时服务。此后 Q05/Q06/Q07/Q09 各提交一次，无模型调用后的重跑。临时进程全部退出，8000/3000 前后监听快照一致。隔离 runtime schema 保留作审计；没有混入默认 `agent_runtime` 存储。

下表调用数、输入 token 按精确 `source_kind=agent_runtime_run AND source_id=run_id` 的审计行计数，包括实际失败调用；不是按时间窗口混入其他任务。§13 来自冻结历史 JSON。本轮与平台测试曾同时运行，且代码基线包含后续合并修复，**单次耗时只作观察，不能据此归因或承诺性能收益**。

| 题目 | §13 秒 / 调用 / 输入 token | 本轮秒 / 调用 / 输入 token | 实际交付 |
|---|---|---|---|
| Q05 | 194.599 / 16 / 633,980 | 154.376 / 17 / 510,164 | 有据部分交付；未回答疗程主体 |
| Q06 | 38.441 / 4 / 65,421 | 32.398 / 4 / 65,499 | TG18 分级及判断依据交付，引用共识第 2 页两块原文 |
| Q07 | 34.792 / 4 / 63,307 | 46.673 / 3 / 44,625 | 无答案；见下面失败链，普通题真实验收未全通过 |
| Q09 | 38.495 / 4 / 66,155 | 28.694 / 4 / 66,257 | 两种 B12 注射液规格交付，引用目录第 46 页表格行 |

Q06/Q09 没有调用 Find，查询与解释路径未改。Q07 同样没有调用 Find：Query 成功 → Explain 工具 `agent_tool_deadline_expired`，超时 136 ms，结果被标记 discarded → 后续模型调用走到 `agent_controlled_action_not_offered` → 无 CompletionReceipt/最终消息。不能将它说成正常通过，也没有因这个独立失败修改 deadline 或资格门；本次证据不足以证明超时的机器资源原因。

## 4. Q05：文档阻塞已解除，主体读取仍不成立

`fixed-version-replay.json` 在事务只读连接上使用本次发布回执冻结的同一 43 份文档身份重放：旧 selector 的前 8 份不含目标；新 selector 包含目标。真实首轮 Find“疗程”也记录 eligible=43、matched=25、inspected=8，首个候选为目标共识第 6 页；其 doc/parse/projection 与诊断固定版本一致。

仍未达到目标的原因有直接新证据：目标文档内既有词重叠得分，第 88 块/第 6 页=11，第 49 块/第 4 页=10，第 47 块/第 4 页=8。首轮 8 份文档共享 8 个预览，每份分到 1 个，因此目标共识只返回第 88 块。模型随后读取其 anchor window；另一次“天”Find 读到第 4 页的反复发作治疗策略，仍不是疗程正文。后续转向停药/热退词，未继续“疗程”推进到第 49 块。

第 49、50、52、53、54、55 块的原始 hash 逐个比对整个 run 已读 workset，**全部未读**；第 52–55 块当然没有进入答案引用。最终引用只有该共识第 6/3/6 页三块，文本/页码/固定身份/hash 与 DB 精确相符；没有把启动用药时间说成疗程，没有添加未读到的数字。

Q05 的 qualified CompletionReceipt 仅证明部分答案合法完成，不能证明题目完整回答。实际答复明确写“原问题尚未全部得到确认”，主体疗程验收失败。菌血症条件仍为 **未证**：指定原文与诊断没有出处，不用医学常识补写，也不以此条件否决已有原文。

## 5. 证据与结论

证据目录：`deep-retrieval-find-relevance.evidence/`。`before.log`、`focused.log`、`platform.log`、`all.log` 保留测试原始结果；`test-gate.jsonl`、退出码、清理核验可核对执行纪律。四题 `*-submitted.json` 和 `*-live.json` 保留精确 session/run、审计、工具回执、runtime entries、最终答案与 CompletionReceipt；宿主授权凭据字段已脱敏。`fixed-version-replay.json`、`citation-verification.json` 与 `comparison.json` 分别证明文档选择/未读原文、引用身份和历史指标对照。

本次不实施诊断 Later 项，也不顺带改文档内预览分配、词内排序或 Query 阅读入口。最小文档选择修复可供评审；**Q05 整题与 Q07 普通题真实验收仍未完成，整体不能标 READY。** 未 commit/push、SSH、改主仓、手机适配或修改资料内容。

## 6. 性能补充：删除文档级逐片段 relevance（2026-10-10）

**本次文档选择及性能补充已闭合；整题结果仍为 PARTIAL。** 本节覆盖当前代码与新增验证，前文第 1、2 节关于文档级 relevance、无 Query 首选时按 relevance 可达、错选后第二批触达目标的描述不再代表当前实现。Q07 的 Explain 截止超时不在本分支处理，本次没有提交 Q07。

### 6.1 冻结目标与先验证后删除

本次目标是消除 Find 文档选择阶段逐片段计算问题词重叠的新增成本，同时保持已由 Query 识别的 Q05 目标共识首批可扫描、续查推进、默认排序和授权/固定版本边界。完成条件不包含修改文档内排序、扩大预算或修复 Explain/终态动作问题。

在修改生产代码之前，使用上一轮 Q05 回执冻结的同一 43 份 `(doc_id, parse_run_id, projection_id)`、原问题和 Query 首选集合，动态删除旧选择函数的 `MAX(relevance)` 并重放。Query 已识别 5 份文档，其中包括目标共识；简化排序的首批 8 份仍包含目标，目标排第 1。四批续查访问全部 25 份匹配文档。生产修改后再次核对：生产函数与反事实结果一致；无首选/进度参数时，与原 HEAD 的结果一致；原 HEAD 的首批仍排除目标。

因此采用用户指定的最小路径，直接删除文档级 relevance，不引入条件计算、词数裁剪、缓存或其他相关性机制。当前顺序严格为：**最少访问优先 → Query 首选文档优先 → exact_match → doc_id**。

生产改动仍只有两个模块：`document_retrieval_gateway.py` 删除文档级词重叠计算、得分列和 `ranking_query` 参数；`agent_controlled_excerpt_tool_service.py` 删除对应传参。共享 `_literal_relevance_rank` 仍由 `fetch_evidence` 使用，文档内既有词重叠排序逻辑保持原样。ACL、授权冻结身份、匹配 SQL、8 份文档上限、预览/动作预算、deadline 与资料内容均未改。

### 6.2 离线、性能和平台验收

离线回归现为 6 项，覆盖目标首批进入扫描及候选、Query 首选不受 ID 调换影响、错误 Query 首选下全范围续查、跨 Read 保留进度、默认排序/权限版本边界。新增 6,000 个高频匹配片段的检查：文档选择不得调用词重叠 helper，SQL 不得包含文档级 `MAX` 或 `search_text` 排序计算。错误 Query 首选的合成例中，后位目标现在第四批触达；仍覆盖全部 25 份文档且剩余片段可回查，不再承诺按 relevance 提前触达。

| 检查 | 本次结果 |
|---|---|
| focused（新增模块及既有 Find/检索边界/#851/#853 回归） | 35 项通过，失败/错误/跳过 0；18.221 秒，包装进程 20.180 秒 |
| 平台验收 | 2457 项通过，失败/错误/跳过 0；596.118 秒，包装进程 600.700 秒，退出码 0 |
| Git/冻结检查 | `git diff --check` 通过；HEAD、生产文件及测试/manifest hash 未漂移；manifest 原有内容完整保留，新增模块仍仅在末尾追加 |

未重跑 test-all，前文 test-all 数字只属于上一轮。两套本次测试均持有 `/tmp/yxdp2-test-all.lock`；先等待另一工作区平台验收释放共享锁，没有并跑测试套件。focused/平台启动前 `pg_stat_activity` 分别为 30、28；运行器保留 `≥45` 时每 60 秒重查的门槛。本次专用 `drfind_cost_20261010_test` 用后删除，查询确认不存在。

最终性能计时在平台结束后持有同一共享锁执行，启动前连接数 25，没有并行测试套件。使用同一只读连接、同一冻结范围和上一轮原 Q05 问题；旧实现的 helper 经词长过滤、去重后实际传入 22 个词，未将评审的 37 词计数当作本实验的 SQL 数组大小。关闭自动 prepared statement，每个函数预热后测 5 次，取中位数。表中的时间仅为文档选择函数，不包括文档内 `fetch_evidence` 或整次 Find 的其余开销；两个关键词的全库严格 literal 匹配分别为 551、5014 个片段。

| 关键词 | 删除前 `MAX(relevance)` | 删除后 | 原 HEAD 选择函数 |
|---|---:|---:|---:|
| 疗程 | 0.228026 秒 | 0.193939 秒 | 0.196267 秒 |
| 治疗 | 0.370131 秒 | 0.164275 秒 | 0.165020 秒 |

删除后的完整选择函数耗时接近原 HEAD，新增词重叠成本已移除。本机完整冻结范围/既有 layout 匹配 SQL 的原 HEAD 耗时并非评审摘录的 0.003–0.007 秒，不能直接把不同实验的绝对值当作同一基线；没有为剩余基础 SQL 成本扩大本分支范围，也没有据单次整题耗时承诺提速。

### 6.3 Q05 只运行一次：首批进入成立，Explain 未交付

沿用上一轮隔离方式：本工作区代码，临时后端 8016、Node 8116、私有 Redis 6416、仅 tool job 的无 cron worker；后台 startup bootstrap/修复/reconciler 关闭。Python/Node 使用独立 `agent_runtime_drfind_cost_20261010` schema，捕获目录在本工作区，模型评估捕获关闭。真实运行同样持有共享锁，平台已结束、测试库已删除。Q05 仅提交一次，没有失败后重跑；Q06/Q07/Q09 未提交。

| 实测项 | 结果 |
|---|---|
| Query 中已识别目标 | 是 |
| 首个 Find | “疗程”；eligible=43、matched=25、inspected=8，目标排第 1，候选为目标第 6 页 |
| 首批实际扫描目标 | 是，宿主 `find_progress.scanned_document_ids` 与候选文档同时证明 |
| 固定文档身份 | 与上一轮同一 43 份冻结 doc/parse/projection 集合完全一致 |
| 模型调用 / 工具调用 / Find | 10 / 9 / 5，按精确 run 审计计数，包含最终失败链中的调用 |
| 整轮 / stream 耗时 | 125.964555 / 126.233920 秒 |
| 输入 token | 229046 |
| 最终答案 / CompletionReceipt / FinalizationReceipt | 无 / 无 / 无 |

与上一轮不同，本轮目标第 4 页的第 49、50、52、53、54、55 块 hash 全部出现在实际读取 workset 中；这是读取成立，不是最终引用或答题成功。实际失败链为 Query → 5 次 Find、2 次 Read → Explain 返回 `agent_tool_deadline_expired`，`discarded_after_execution=true` → 随后终态 `agent_controlled_action_not_offered`。因此没有最终答案，不能把 125.965 秒解释成成功答案的延迟。本分支没有修改 Explain 截止时间、动作资格或终态逻辑，也没有把这条独立失败归因为文档选择或机器负载。

临时进程全部退出，8016/8116/6416 端口全部关闭；三个临时依赖链接及独立编译目录已删除，未修改主仓依赖或 tracked dist。隔离 runtime schema 保留审计。本任务没有执行 8000/3000 的启动/停止/重启；但等待及运行期间，主端口监听快照的 PID 从 `40323/40332/40575` 变为 `4680/4687/5022`，**不能声称主服务前后监听不变，变化原因未查证**。该观察没有触发本分支的主服务操作或额外性能归因。

新增证据目录 `deep-retrieval-find-cost.evidence/`：`selector-before.py`、`replay-cost.py`、`counterfactual-cost.initial.json`、`counterfactual-cost.json`、`benchmark-lock.json` 记录反事实和计时；`focused.log`、`platform.log`、各退出码、`test-gate.jsonl`、`database-cleanup.json` 记录零跳过验收和清理；`Q05-submitted.json`、`Q05-live.json`、`live-summary.json`、`live-freeze.json` 记录唯一真实运行、读取与失败；`temporary-cleanup.json`、`dependency-cleanup.json`、`final-verification.json` 和监听快照记录清理及漂移观察。未 commit/push、SSH、改主仓、手机适配或修改资料内容。
