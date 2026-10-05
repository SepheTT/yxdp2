# 创建助手批量接线与病历批次并发实施报告

**实施与离线交付已完成，READY。** 范围为用户在 2026-10-06 确认的 Step 1 第六节，以及追加的病历批次服务层并发。代码未提交。真实模型、真实账号资产选择、人工核对和发布均未由本次工作代办。

## 一、目标、完成条件与根因

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authwire`；分支 `feat/authoring-batch-wiring`；开始 HEAD `5acacaf3e`，包含评分校正与缺口说明。开始时只有未跟踪的 `.codex-out/`，其原有材料保留。
- 冻结目标：病历中心清单可在创建助手中组合精确已发布单份 child；固定病历批次可配置并发，逐项账本、失败隔离、取消、续跑和原序汇总/导出保持原语义。
- 完成条件：所列离线接线契约与并发测试通过，最终分支全量 0 failures / 0 errors，前端 tsc 通过，专用测试库与 pycache 清理，明确交接真实三份病历验收。READY 仅表示本次实现和离线交付就绪，不代表真实业务验收通过或已部署。
- 因果链：Brief 禁用 batch，records 仅允许 single，覆盖只检查直接 LLM prompt，workflow 的 report 无可接受类型 → 纯 child 调用无法从入口接齐；目录列 child 未传版本 → resolver 对 encounter 要求精确 pin，导致真正合格的 child 被目录排除；wrapper 仅映射 `focus` 而新单份使用 `focus_scope` → 关注范围未交付；协调器每次建一个线程、等待终态才取下一项 → 整批时间随份数串行累积。
- 医学硬判、非硬判、药类/阈值为 **N/A**：本步是创建和调度接线。单份 child 的实际证据、报告校验与药师审核负责医学输出，未修改这些规则。

已完整读取优先开发文档、架构规范、`SKILL_CREATION_PROTOCOL.md` 与能力来源索引。协议第 4 步确认已由本次用户原文提供，不重复要求批准。现场查验了创建目录、版本 resolver、单份样板、批量编译/执行/汇总/导出 owner、API 和 repo package/template 目录。没有认证访问真实账号，目标账号已发布 child、wrapper、KB/规则库存为 **inventory_unavailable / unverified**；程序在用户使用入口时按该账号实时读取，不以 repo 文件或旧 eval 目录替选资产。

## 二、实施内容与原因

| 文件/owner | 修改与必要性 |
|---|---|
| `skill_brief.py` | batch 强制 workflow；records→`list<encounter>`；仅允许病历中心清单与批量报告。缺 child、来源为患者表或执行要求不匹配时保留具体缺口，无单份/PPI替代完成草稿。 |
| 同上 `add_batch_inventory` | 查询精确已发布版本，经 `eligible_child` 核对当前 actor、ACL、ready、deep_agent、encounter 和外部写入边界。选项仅返回名称、版本和匹配 wrapper 标识，不暴露执行 prompt；不自动选择。 |
| 同上覆盖 proof | 用 runtime 的 `_build_system_prompt` 真正构造 prompt，检查需求原文保留；记录 prompt hash、child 内容指纹和固定图执行 hash。coverage 指向该 child 的精确版本，不往已发布 child 改 prompt，不加 LLM 节点绕覆盖门。语义仍需用户核对。 |
| `general_authoring_session_service.py` | 创建/编辑/确认/候选与 Apply 的共享校验现场刷新库存和 proof。用户确认 batch 后宿主生成 `fixed_batch_definition`，走原 V2 compiler 与草稿应用路径；该固定组合生成不调用模型。现有创建入口 readiness/模型资格检查保留。 |
| `general_workflow_v2_service.py` 目录列举 | 对 encounter child 传当前已发布的精确版本给 resolver；移除默认只列前 20 项的截断，避免第 21 个合法资产在 Brief 可选而最终目录拒绝。只改目录列举，未改通用 iteration 执行器。已复现的单个包文件缺失/不可读按资产隔离，不能让整个目录失败；PG 存储错误不被吞掉。显式调用者仍可请求目录显示 limit。 |
| `encounter_batch_workflow.py` | wrapper 的公开输入仍为 `focus`，优先显式映射 child 的 `focus_scope`，旧 child 只有 `focus` 时保留旧映射。fixed-batch 识别和编译使用同一 owner，避免语义指纹不一致。 |
| `batch_check_service.py` | 单协调线程独占父批次执行锁并写账本；一个有界 child 线程池，按空闲槽逐项派发，各 child 独立 DB 连接。先保存终态再补槽；恢复成功项和 child 已成功/账本未提交项不调模型。 |
| 同上时序修复 | 已复现 DB 查询与 Future 完成可跨越终态提交；Future 完成后重读 child 持久化状态，防止已保存成功报告被误判“无终态”。 |
| schema/API types 与三个 Brief UI 组件、创建 shell | 用户显式选择 child 的 skill/version pair；batch 建 workflow 会话。精确匹配的已发布 wrapper 显示带版本的复用链接，优先复用；用户继续新建才生成草稿。覆盖展示标明已发布单份版本。 |
| 测试 | 新增离线接线与 PG 联测、并发 PG 测试和 UI DOM 选择验证；原串行账本/取消测试显式配置并发 1，继续证明串行配置兼容。新增测试证明默认并发行为，不将旧串行断言删除来制造通过。 |

没有安装业务 Skill、自动发布、补患者表导入器或改写专业要求。报告 surface 绑定已有 `encounter_batch_summary_v1`、逐份保存报告索引与 export；由固定图 hash 证明输出确为该批次路径，未把任意 `list<object>`、文字或文件当病历报告。原 `skill_run_service` 的 batch summary 投影、`RunResultRenderer → BatchCheckSummary` 和 export owner 继续消费同一账本。

覆盖要求采用可证明的源：现代单份创作保存的 `logic_notes` 是 `_build_system_prompt` 的首选源，并纳入 `version_fingerprint`。只依赖旧外部 markdown 文件/clinical_intent fallback、没有该源的资产暂不在新创建入口中给覆盖证明；没有修改全局 fingerprint 或让旧人工发布证明失效。应在单份流程保留原要求、重新试跑、核对并发布后再组合。执行 prompt 的原文保留只是结构证明，不能证明临床含义正确或范围完全适合。

## 三、执行模型与并发/中断语义

现场链路：`POST /skill-runs/batch-check → create_batch → _create_general_task_internal → general-task _EXECUTOR → _run_task → workflow V2 固定病历 iteration → batch_check_service.execute_iteration → encounter_skill_run_launch.execute_child → run_skill_sync → deep_agent/tool_runtime`。这条批次 API 使用进程内线程，不为每份病历启动进程，也不使用 arq 为每份派发独立 job。

- 父任务 `_EXECUTOR` 代码默认 4 个线程；新增每个病历批次默认 4 个 child 槽，`ENCOUNTER_BATCH_CONCURRENCY` 可配置为正整数，1 为兼容串行。配置无法解析时提示并回退 4，小于 1 归到 1，不让整批失败。有效在途数量还受剩余项数量约束。
- 这不是全平台模型限流。仅按该 API 父任务池推算，同一进程 4 个批次可占到 16 个 child；其他同步/stream/runtime 路径有各自调用入口，不能把 16 称为全局上限。现场相关模型调用路径未发现可直接复用的全局并发 semaphore。未读取运行环境文件或真实 provider 额度/并发配额；生产账号配额须在真实验收核对，不凭代码推断。
- 不共享 psycopg 连接：协调器连接持有父 advisory lock、心跳和逐项 CAS；每个执行线程通过原 `ctx.conn_factory` 建独立连接，child 再持有自身执行锁。没有在线改 DB schema、连接池或部署策略。
- 完成顺序可不同；账本始终按 `item_index` 读取，结果和导出仍按输入顺序。domain 失败记录在单项后继续其他项；DB 写/提交失败、缺持久化终态/保存报告等控制错误停止派发，避免账本失真。
- 取消/预算中断/欠费先停止补槽，向所有在途 child 发取消请求，再做有限终态核对。已有成功报告保留；未确认结束的 child 不伪造终态，不重置旧运行，不重复派发。同步 HTTP/模型调用不能被 Python 线程强杀，取消完成时间仍受原 child 运行和模型调用的取消检查/超时影响。
- 欠费复用 `provider_quota` 的真实 billing 分类和 provider 身份 circuit；Redis 可用时跨进程，线程安全的本地 circuit 作为故障降级，原 half-open 单探针机制保留。协调器读到 quota 后停新项；在途已发出的请求无法撤回。quota 项保留 pending 和原冻结，充值恢复后走原 retry/continue，不把它算临床失败。
- `continue_batch` 的父锁/queued CAS、原 actor 校验、wrapper/child 内容 hash 和 frozen input 校验保留。成功项不重复；失败/取消项克隆原 immutable freeze；仍 running 且没有终态证明的 child 只观察/请求停止，不假定 stale heartbeat 就能重跑。

PPI 分支协调：两类流程共享 V2 框架、账本表以及 provider quota 的既有实现，但在 runtime 有不同专用分支：`check_records → batch_check_service.execute_iteration`；`review_prescriptions → table_review_service.execute_items`。本步未改 `general_workflow_v2_runtime.py` 的通用调度/iteration、`workflow_v2_iteration_store.py`、`table_review_service.py` 或 `provider_quota.py`。`fix/ppi-json-recovery` 可在 table 服务内实施自己的并发，不应把本步再次搬成通用 executor。共同目录文件本步仅修改 `build_workflow_v2_skill_catalog`，之后若该分支也改此文件，应逐 hunk 合并目录变更并跑两类契约，不能整文件覆盖。

固定图仍保留 `max_concurrency=1` 以维持原 V2 通用 validator/fixed-wrapper 形状兼容；host 识别并冻结的病历批次由专用服务设置实际并发。它不是通用 iteration 并发开关。该服务调度数不进入 graph hash，调节服务并发不改变已批准 child/wrapper 内容。非固定图仍走原通用 V2 规则。

## 四、规则必要性与失败方式

| 新增或本步依赖的规则 | 防的真实风险/例子 | 更简单的已有覆盖 | 违反时处理 |
|---|---|---|---|
| 用户选择精确已发布 child、ACL、ready 和无外部写入 | 错调用别人的能力、未核对草稿，或把每份检查变成外部写入 | 直接复用 `eligible_child` / runtime policy；不建第二授权表 | 当前资产不可选/草稿不能确认；运行时按原权限门失败，不代用户挑另一个 |
| 真执行 prompt 保留需求 + 精确内容指纹 | 名称叫“全套检查”但执行说明不包含用户项目，或版本变更后仍借旧 coverage | `_build_system_prompt` + `version_fingerprint` + 当前 Brief/Apply 的原覆盖门 | 缺口/覆盖 blocked，不能作为完成草稿；不删除用户原文，不改专业内容 |
| 只给被指纹覆盖的现代 prompt 源证明 | legacy 外部文件可变而 `version_fingerprint` 未覆盖其 fallback 内容，单看版本 ID 不够 | 已有单份作者将执行说明写入被指纹覆盖的源；不扩全局指纹导致历史审批全部重做 | 此资产在新组合入口不提供覆盖证明；回单份准备/核对/发布；旧运行策略不在本步改动 |
| 固定图 hash + child manifest + summary surface | 用 PPI 表流程、单份图或任意 JSON 冒充整批病历报告；从另一 child 借证据 | 原 fixed definition / compiler / hash / saved report / summary/export | 不能确认/保存/运行该非法组合；证据不降级放行 |
| 病历中心固定版本，患者表导入保留缺口 | 同患者多住院/未知归属的表行误绑到一份病历 | 原 encounter/resource 输入与授权 owner；无现成通用关联导入可复用 | 来源选择有 gap，无法生成承诺已导入的草稿；普通独立表路径不受影响 |
| 逐项账本、attempt CAS、父/child 执行锁 | 续跑和迟到结果重复调用成功项、旧线程覆盖新 attempt | 原 store/launch 锁和 CAS，不新建队列/全局锁 | 不一致属于控制错误，停止补槽；已保存状态保留供核对 |
| 只认持久化终态，Future 完成后重读 | 已复现查询旧 running、Future 已完成而报告实际成功；或旧 executor 未退出时重跑 | 重读同一 child 行与原 child 锁即可，无新状态协议 | 真存储/终态缺失停止；查询竞态由宿主修复，不让已成功项误失败 |
| 有界 child 并发与取消核对 | 每份 L7 多次调用且较重，把整批一次 submit 会扩大额度/连接压力；取消后队列仍继续 | 单服务线程池按槽补项 + 原 cancel；无需全局调度/模型限流新层 | 普通子失败隔离；取消/欠费/控制失败停止新项；未结束保持可核对，不强杀伪造终态 |
| provider quota 熔断 | 第一项 Arrearage 后整批重复烧请求并把欠费报成患者失败 | 原 billing 分类、Redis/local circuit；不能把普通 429 误当欠费 | 暂停/保留 pending，可充值后 continue；单项成功不抹掉 |
| 损坏资产隔离 | 已复现一个 bundle 缺失抛 ValueError，整张用户目录失败，连正常资产/其他 Brief 路径也受影响 | 目录列举按资产捕获指纹/文件读取失败；runtime/编译对选定资产仍严格检查 | 坏资产不可选，其余继续；PG 存储错误不吞掉，不声称坏资产可用 |
| 目录不默认截断 20 项 | 有权且精确已发布的第 21 个 child 被最终目录拒绝 | 同一 owner 完整列举，省掉不必要的 membership 误拒 | 已删除默认条数截断；显式显示 limit 不作为授权/执行资格的默认门 |
| 现有 50 份、每 child 300s、父批次 `count*300+600`、取消核对 5s | 原运行容量与活跃批次/取消预算；控制失联不能无限占父执行者 | 这些是既有 runtime 预算，不是本步新设的格式/业务正确性线；服务并发不缩短预算 | 原容量/预算门保留，超过观察期不假称终止；未扩大 V2 共用资源上限。50 份是否应取消硬门需真实负载数据，列 Later，不能由本步离线耗时证明 |
| 现有创作 readiness/模型资格与会话 Apply 一致性 | 这是原创建入口共享的资格约束，单份生成确实需要；固定 wrapper 宿主生成本身不调用模型，因此不能拿该资格当批量正确性证明 | 本步沿用原 session/Apply seam；仅去掉生成阶段的模型调用，没有扩大为新入口或修改全局模型策略 | 仍可阻止无编排配置的账号进入现有入口；建议后续为无模型固定组合解除此无关依赖，保留单份资格门；本次真实账号配置未验证 |
| 原人工试跑、管理员核对、发布门和证据门 | 无来源结论或未核对样板被批次扩散给多份病历 | 原单份临床报告/证据/发布 owner 和 workflow 发布 proof | 按原平台阻止保存/发布/运行；本步无发布动作，不能自动写批准 |
| 旧 Brief/workflow 的字数与创作预算 | 这些是既有其他创作路径限制；本批量图没有新增 LLM prompt，也不套 8000 字 prompt 门 | 本步保留原文 + child proof，无按字数截断来冒充覆盖 | 未新增字数/条数/秒数作为业务验收指标。既有 32000 字需求入口、8000 字直接 workflow prompt 硬门应另案改成宿主保留全文/分段并提示，不应把可修复格式问题整项失败；本步没有扩大到其他创作轨修改预算 |

不新增固定六栏、专业项目数、报告字数或“必须首轮造草稿”门。默认并发 4 是可调资源策略，3 份测试的通过标准为实际重叠和正确账本，不以拍脑袋的固定秒数或模型调用次数判医学成功。测试中的等待上限仅防挂死，不是生产答案长度/质量淘汰线。

## 五、离线验证

所有后端运行从本 worktree 的 `backend/` 执行，仅复用主 checkout 的 Python 解释器/依赖，不在主目录运行 git 或改文件。`tests.support.test_env` 在应用 import 前关闭环境文件读取、开启 mock、保护专用 PG/私有 Redis、阻止非本机网络；未调用真实模型。

- 接线/并发/作者/V2/原批量定向：**344 tests，0 failures / 0 errors，0 skips，28.720s**，日志 `.codex-out/authoring-batch-wiring/final-targeted.log`。包含真实 `create_session` 联测、终态竞态修复和两处损坏资产隔离回归；最终全量覆盖同一冻结代码。
- 终态查询竞态：修复前新增 reproduction **1 error**，`terminal-race-before.log`；修复后进入上述定向通过。损坏 bundle 使 Brief 及共享资源目录分别整表失败也各有修复前 **1 error** reproduction，`bundle-before.log` / `catalog-bundle-before.log`，修复后纳入定向通过。这些负向证据是开发期复现，不算最终失败被忽略。
- 前端：`node --import tsx .../SkillBrief.dom.test.tsx` 通过，验证原文、确认 hash、batch workflow、无自动选择和精确 wrapper 复用链接；`npx tsc --noEmit --incremental false` 通过。不是浏览器/真实账号验证。
- 接线 PG 联测真实调用创建会话→用户 hash 确认→宿主固定候选→现有 V2 compiler，模型 builder 被断言未调用；另证明 focus 进入 child 的持久化输入与模拟 runtime 输入，wrapper readiness/复用标识来自现有服务。
- 并发 PG 联测真实保存 synthetic child/账本，模型层为 fake：3 个 child 同时越过 Barrier；独立连接；完成乱序保持输入顺序；部分失败只重试失败项；6 项在 4 槽取消/欠费后不派发剩余项；恢复跳过已有成功；child-success/ledger-crash修复无模型调用；终态查询竞态。
- 原测试继续核对取消迟到、超时不假终态、父执行锁、DB 提交失败、内容/权限漂移、summary、导出与幂等。新代码不更改 summary/export 算法。

全量记录的区别：首轮 **12,351 tests，OK (skipped=114)，420.761s**；第二轮 **12,352 tests，OK (skipped=114)，425.126s**。期间分别补了终态时序及资产不可读隔离验证，因此这两轮不是最终冻结代码的唯一证明，未把它们相加成测试总数。最终冻结全量：**12,354 tests，0 failures / 0 errors，114 skipped，退出码 0，414.442s**。日志 `.codex-out/authoring-batch-wiring/final-full-tests.log`，runner 总结 14943–14945 行；`final-code-hashes.json` 的 **15 个生产/测试文件**结束后全部核对无漂移。`final-validation.json` 汇总结果。最终轮在重新创建的空专用库上执行，除 `-v` 用于逐项记录 skip 外，使用用户指定的 discovery 命令、worktree backend cwd、专用 DSN、Python 和 pycache prefix。

最终 114 条 skip 从该轮 verbose 日志逐项提取为 `final-skip-inventory.json`，与第二轮原因计数一致。本次新增 21 条接线/并发回归测试全部执行，无新增 skip。既有 skip 的具体归因：

| 类别 | 数量 | 缺少的条件/资源 |
|---|---:|---|
| 显式 opt-in 的 PG 集成 | 61 | 测试各自要求的 RUN/专项 PG 标志或另一个指定专用 DSN；本次不擅自开启额外集成范围，也不改成业务库 |
| Sandbox / Node 实测 | 2 | real sandbox 的独立 Docker image/opt-in，及 Node review projector 编译入口各 1 |
| 已退役路径 | 12 | 旧 Python Default Agent 6、旧直接 Skill 创建/edit/eval 路径 6；当前路径有独立测试 |
| 仓库外录制/快照/真实样本 | 37 | 历史病历录制 31、sanity 1、模型 capture pack 1、冻结 L7 snapshot 1、病历夹具 2、私有历史证据 1；未补造真实样本或调用模型 |
| 宿主进程元数据 | 2 | 本沙盒不能读取 ps lstart，不能证明跨进程 live receipt；保留明确 skip |

全量隔离日志 `final-isolation-v2/`：**6,194 次 PG 连接均为 `authwire_20261006_test`，其他库 0；network guard 的外网尝试记录 0**。未读取真实环境文件/密钥、未调用真实模型，未重启/停止主 checkout 服务，未修改任何模型配置或本 worktree 外业务文件。

清理完成：专用库 `DROP DATABASE` 成功，`pg_database` 再查同名库计数 **0**；本 worktree `.codex-out/pycache` 已删除且复核不存在。保留本任务小型日志、哈希和验证摘要，原有 `.codex-out/` 材料未删除。前端依赖是指向主 checkout `frontend/node_modules` 的软链，未 npm install；tsc 禁用 incremental，未生成缓存副本。无 git archive、提交、推送或合并。

## 六、Claude 需执行的真实验证

仅在用户授权的运行环境包含本分支最终变更、已获真实模型/病历运行授权后执行。当前本机真实服务未被本次工作重启或部署。真实患者输入、输出、截屏和明细证据只放 `~/.yxdp2/authoring-batch-wiring/`，仓库报告只记去内容的运行标识/版本/hash/状态/耗时统计。

1. 用真实账号打开创建助手，明确选择单份检查及业务要求；保留原文建单份草稿，应用为未发布版本。记录账号角色和当前目录可选性；目前 `list<encounter>`/iteration 仍是 trial，普通 member 不可绕过目录门创建 wrapper。需要管理员/开发账号验证组合创作，管理员批准和发布仍是独立动作。
2. 对单份真实试跑，管理员核对患者事实/来源位置和业务要求；通过已有 `POST /skills/{skill_id}/versions/{version_id}/encounter-trial-approval`，再由真实操作者发布该精确 child。不得把 mock/离线图编译当审批。
3. 回批量创建入口，用户本人选择这个 child 的精确已发布版本。核对每条覆盖指向它的真实执行说明。若原要求未保留、actor 权限不足、ready/发布状态不符，必须有具体 gap；不改选另一个 child，不向 focus 填专业方法绕过。
4. 已有精确匹配的已发布 wrapper 时优先点复用链接，核对 wrapper 版本。没有时确认固定组合草稿、应用未发布 wrapper；管理员用现有 batch trial/Studio 试跑路径验证完整 graph，再人工发布。未发布 wrapper 使用现有 `trial=true` 仅管理员路径；child 必须已发布。禁止自动替用户确认/发布。
5. 病历中心选择三个各有固定有效版本的就诊，真实用户选择已发布检查能力。readiness 应解析到上步 wrapper。运行 `POST /skill-runs/batch-check`。默认并发 4 对三个 child 应实际重叠；记录 child `started_at/ended_at` 区间与模型 audit，而不只看父状态、UI动画或 dispatch 时间。每份按原报告来源/证据边界核对。
6. 查看已有 summary 与 export：三个索引/报告与输入 encounter/version 精确对应、顺序相同；partial、not_completed、blocked、未查/未知计数不冒充成功/0。核对 focus_scope 实际输入；重复读取/导出不再调模型。
7. 另建获授权批次测试取消和部分失败隔离；取消后不新增派发，所有在途收到请求；没有终态的旧 child 不重复。使用合法但不兼容/不可用的第二版本做失败隔离，无需改患者记录。continue 前后比对成功 child run ID、报告 hash、模型 audit；只重试失败/未跑项。真实欠费场景如无可安全获得的测试 provider 条件，可保留为未实测，不能故意消耗真实账号至欠费；离线 quota 测试不冒充真实欠费通过。

现有 `scripts/batch_check_acceptance.py` 可作为已有三样本 manifest 的补充运行/续跑/导出校验工具。它不是创建助手端到端脚本，也不验证管理员批准/发布和并发 overlap，不能单独替代上述步骤。不在本次实现中新增自动登录、选择、审批/发布脚本。

真实通过条件是用户原要求确实进入被选择 child 的运行内容、人工核对/发布完成、三个 child 真正重叠且报告可追踪，取消/恢复不重跑成功项。无固定医学字数、速度或调用数淘汰线。真实模型质量、L7 延迟、provider 容量与收费统计本次均 **未验证**。

## 七、Now / Later / Not needed 与风险

- **Now**：已批准两阶段接线、精确资产选择与复用链接、child 真执行内容 proof、focus_scope、已有 batch report surface、病历批次服务层可配置并发、离线验证和清理。停止在这份未提交交付。
- **Later**：Claude 真实账号三病历端到端验收；真实多批次负载下确定并发配置/provider 限流需要；患者表归组关联导入；未被当前指纹证明的旧 prompt 源迁移；原创作字数硬门与共享 50 项容量门的必要性删减；固定宿主组合解除无关编排模型 readiness 依赖，单份创作仍保留资格；若真实资源量较大，目录改分页并确保选定资产可以独立查询，不再用默认截断作拒绝依据。
- **Not needed**：通用 iteration 并发重写、复刻 PPI 服务并发、额外进程/队列/服务、新 batch variant、全局换模型/部署策略、自动批准/发布、放宽医学证据、main 导出对比、大批真实模型 benchmark。

风险：每批 4 个重 L7 child 会放大同进程模型与数据库负载；没有全局 provider 并发 limiter；线程不能强杀阻塞的模型调用。旧 wrapper 若原 child 实际有 focus_scope 而旧图未映射，会因纠正后的语义 hash 不匹配而不可复用，应经用户重新构造/试跑/发布，不在线改旧已发布图。单份范围是否适合批次仍需用户核对，coverage 不证明医学质量。

READY
