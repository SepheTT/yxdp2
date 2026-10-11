# 测试稳定性与样板技能归档保持

工作区：`yxdp2-wt-teststab`；分支：`fix/test-stability-bootstrap-archive`。未执行 Git 写操作，提交交由 Claude。

## 目标与结果

目标是平台离线验收全绿、零跳过；保持超时隔离、空状态和权限拒绝的原断言；管理员归档的样板不被下一次 bootstrap 重新发布。

平台验收已通过：**2,754 项，失败 0、错误 0、跳过 0**。耗时 725.391 秒，测试库已删除。test-all 已执行一次：14,892 项，失败 26、错误 1、跳过 114；同样的失败在新库定向复核中重现。Node 20/25 四种环境组合全部通过。任务目标已满足，但不能把此结果称为 test-all 全绿或整体合并门禁通过。

## 已验证的因果链与修改

### A1：子技能超时隔离

旧测试给所有 skill 节点同一个 100ms 期限，让第一个 mock sleep 800ms，再 sleep 900ms 等后台插入结束。第二个对象的成功与机器调度、数据库调用耗时竞争，整套运行时可能一起超时；sleep 也不证明线程已完成。

现在让第一个 child 等待 Event，确认已进入后，仅对 item_index=0 的 skill 槽注入已到期的期限。第二个对象使用真实预算。协调器结束后显式释放 Event，等待 mock 的数据库写入完成再退出 fixture。10 秒 Event 等待是失控线程的故障保护，不参与业务超时判定。

保留“父运行无错误、首对象 failed/workflow_node_timeout、邻对象 success”，并补查邻对象的两个工具调用及真实 source_refs。定向和完整平台验收均通过。

### A2：能力详情 DOM

当前 HEAD 的原用例在定向执行中没有复现历史失败：Node 25 下依赖链接和 NODE_PATH 均通过；Node 22 下 DOM 本身也通过。历史证据 `skill-input-binds-original-request.evidence/acceptance-retry.log` 显示，失败发生在等待“暂时没有可查看的文件”，该项耗时约 9 秒。不能据此断言依赖链接、时区或 mock 顺序就是历史根因。

实际检查：mock 注册在页面 require 前；顶层测试串行；reset 重置文件、试跑及权限状态；组件指定 zh-CN，带时间的测试日期是本地时间字符串；共享依赖的实际版本与 package-lock 一致。环境版本记录见 `source-environment.json`。

测试中的时序依赖是明确的：原空文件用例在 render 后、异步 React 提交完成前启动 waitFor 的墙钟超时。现在 mount 在 awaited act 内完成；该用例显式控制文件响应和试跑拒绝的 Promise，分别检查加载中、空文件、403 提示和不展示借用结果。清理也等待 act 完成。没有延长 waitFor 超时，没有删断言、跳过或修改页面生产行为。

另一个可验证环境差异是 Node 默认测试 reporter：Node 22 的非终端输出是 TAP，Node 25 的本次输出是 spec；原 Python 包装器只识别 spec 的统计。包装器现在明确指定 `--test-reporter=spec`，仍要求执行数大于 0、全部通过、失败和跳过均为 0。仓库三份 UI workflow 使用 Node 20；已另以 Node 20/25 复核，不把它等同于已经重跑远程合并流水线。

**限制：历史空状态失败在当前 HEAD 未重现，因此没有声称已经证明其唯一历史根因。此次关闭的是现存异步等待依赖和可复现的 reporter 格式差异。**

### A3：路由诊断计数

这是过期断言，不是生产路由回归。提交 `b301bc8c11a145a780893e8335a40323988e7e8c` 为固定能力聊天改动了两个查询：

- `general_task_service.get_general_task` 从 production_skill_runs_view 改用 skill_runs_view，默认只接受 production_review；显式 include_pinned_chat 才能接受 internal、external_run_id IS NULL 的 pinned_skill_chat。
- `skill_run_router_service.list_skill_runs` 同样使用共享 view 加用途条件，production view 的文本引用从 5 降为 4。

因此移除 roster 中 general_task_service 的旧 1 次引用，router 改为 4 次。间接消费测试通过 AST 读取 get_general_task 的真实 SQL，并检查默认开关 False、general scope、生产用途、固定聊天显式开关及内部来源条件。没有修改路由生产代码。两项原始失败在修改前已复现，修改后及平台验收中通过。

### B：样板尊重管理员归档

`_ensure_sample_skill` 原来只读取 skill_id，然后无条件写 published。现在读取并锁定 status/archived_by；遇到 archived 且 archived_by != system（包括 NULL）直接返回已有 ID，跳过该技能和 seed 版本更新。行锁保证并发归档不会落在检查与更新之间被覆盖。

不存在时仍创建；已发布时仍更新元数据；system 归档仍按既有行为重新发布。新增 PostgreSQL 回归覆盖四种状态，管理员/未知归档者重复两次 bootstrap helper 后，技能整行和版本整行均保持不变。

## A4：共享资源扫描与处置

扫描覆盖 backend/tests 下 Python 用例的临时路径、目录集合比较、Redis 全键操作、schema DDL 和端口绑定。完整文件清单在 `shared-resource-inventory.json`；目录集合比较另逐一查看了下列代表用例。未发现需要通过删集合断言来关闭的问题。

| 资源/用例 | 核实结果 | 本次动作 |
| --- | --- | --- |
| SampleSkillBootstrapTests | init_db/ensure_seed_data 原本直接写进套件测试库公共 schema，固定 seed ID 会留给后续模块 | 改为类级随机私有 schema，结束删除；同步 PG_SCHEMA 与连接 search_path，避免检索表继续写公共 schema |
| SeedSelectionAfterCustomPublishTests | 自定义发布版本和 seed 重新提升留在公共 schema，影响后续消费者 | 独立随机 schema，结束删除并恢复环境/缓存 |
| test_skillmd_roundtrip 两个 fixture | settings 把 uploads/storage 根设为固定 /tmp，导入路径可能写系统共享目录 | 改为每用例 TemporaryDirectory，自动清理 |
| test_ocr_table_repair_concurrency 的取消/超时清理 | 已将 tempfile.tempdir 指向专用根，glob 只查看本测试根并清理 | 保留 |
| test_authoring_binary_inheritance_pg 的目录前后集合比较 | 比较的是本 fixture 的 package/storage 根 | 保留集合与内容断言 |
| test_tool_runtime_file_tools 的 SQLite snapshot 残留比较 | work/input 都是独立 TemporaryDirectory | 保留 |
| test_document_targeted_derivation_service 的 workbench 集合 | patch 到独立 TemporaryDirectory | 保留 |
| test_his_snapshot_contract 的文件数断言 | 只计私有 TemporaryDirectory | 保留 |
| test_document_distillation_runtime_queue_e2e 的全键集合 | 私有 Redis 进程、随机端口；跨 worker 共用的是本 fixture 实例 | 保留全键断言 |
| test_document_distillation_worker / test_provider_quota / isolated_redis | bind loopback 端口 0；存在“探空闲端口再启动”的间隙，当前没有复现冲突 | 后续按实际冲突修，当前不扩展端口管理框架 |
| test_worker_kb_drain 的 8011 | metrics server 被 mock，不实际占用固定端口 | 不需修改 |
| test_general_engine 的 /tmp/test-storage | 路径越界读取拒绝测试，没有创建共享文件或集合比较 | 不需修改 |
| test_test_env_bootstrap 的 gettempdir | 核实 bootstrap 捕获根是否在系统临时根下，没有全局目录前后比较 | 保留 |
| 29 个含 CREATE SCHEMA 的文件 | 清单含随机 schema fixture/公共 support；测试数据库由本任务运行器唯一命名并用后删除 | 不在本次泛化全部 fixture；保留完整文件列表供跟进 |

本次修复三组最明确的 fixture 资源归属问题，没有修改全局 Redis、开发库或公共服务端口。

## 验证与边界

| 验证 | 实际结果 |
| --- | --- |
| 修改前定向回归 | 7 项；两项路由断言失败，超时与 DOM 在该次定向运行通过 |
| 修改后最终定向 | 33 项通过，0 跳过 |
| 平台离线验收 | 2,754 项通过，0 失败、0 错误、0 跳过 |
| test-all（仅一次） | 14,892 项；26 个失败条目、1 错误、114 跳过；1154.130 秒。退出码 1，测试库已删除 |
| 剩余失败新库复核 | 30 项，重现相同 26 失败、1 错误，0 跳过；相关测试和服务文件与 HEAD 一致 |
| HMAC 代理补跑 | 原 test-all 因 set -e 提前退出；代理部分另串行执行，3 项通过，0 跳过 |
| Node/依赖/时区复核 | Node 20.20.2 / 25.5.0 × 链接 / NODE_PATH；每组合通过真实 Python 包装器执行 23 个 DOM 测试，全部通过且 0 跳过 |
| git diff --check | 最终复核通过；8 个任务源文件哈希无漂移 |

中间一次 32 项验证出现两项 fixture 错误：新增归档测试误写列名 archive_reason（实际为 archived_reason），以及私有 search_path 尚未同步 PG_SCHEMA，导致检索表仍落入公共 schema。均已修正后执行上述 33 项和平台验收；没有把这次失败记录描述成通过。

每套使用唯一 *_test 数据库；运行器先检查 pg_stat_activity，达到 45 时每分钟等待一次。启动检查依次为 29、29、29、29、29、32、34、35，全部小于 45，未触发高会话等待。测试严格串行，Redis 为 test_env 私有进程，临时目录按现有退出清理逻辑回收。连接串/凭据字段在任务日志中脱敏。

manifest 仅末尾追加一个分组，旧分组内容和顺序均已逐项核实不变；证明见 `manifest-check.json`。本任务创建的两个依赖链接、Node 20 临时安装、npm 缓存、专用 pycache 和锁文件均已删除；原有 `.codex-out/` 保留。8 个测试库全部删除，任务日志内连接 URI 数为 0；见 `final-checks.json` 与 `temporary-cleanup.json`。8000 的监听 PID 23604/23611、3000 的 PID 23914 与前次记录一致。

未打开 .env/.env.* 或 secrets 目录；未重启 8000/3000；未执行 SSH、commit、push、主仓修改、真实模型调用或模型配置变更。早期一次源码输出含测试连接串字面量，已改为过滤摘要；这是输出纪律失误，不作为无泄露证明。

## test-all 剩余失败逐项说明
这些 27 个条目在新测试库、仅运行相关 30 项的定向检查中完整重现，排除了“必须与其他测试同时运行才失败”的解释。`existing-failures-head-check.json` 证明相关测试及服务源码未被本任务修改。只有哈希不一致已明确属于锁定值漂移；其余不能直接当作过期断言改绿。
标题相关共同链路：`agent_composable_delivery_service.named_documents` 合并 exact 与 contained 候选，并在找不到时使用 subject 子串匹配；这会让明确旧版标题与 2012 更新版一起变成候选，也会绕过“仅选定文档、仅合法上传副本后缀”的 aliases 限制。所以下表中旧版丢失、无选择仍选中、非法后缀未要求澄清均是当前可复现的选择边界问题，需要独立处理。
Default Agent 三项只证明当前调度与测试要求不一致：失败/成功两项 mock LLM 实际调用 1 次，要求 4 次；取消项在取消后又触发父轮次 mock，抛出 DeepAgentError。尚未展开其生产根因，不把它们宣称为纯断言漂移。
下表 ID 去掉公共 `tests.unit.` 前缀；带参数的是独立失败子用例。完整 traceback 见 `test-all-failures.json` 和 `existing-failures.log`。
| 序号 | 用例/子用例 | 实际差异及处置 |
| --- | --- | --- |
| 1 | `test_deep_agent_runtime.TestToolRuntimeRunner.test_default_agent_child_cancelled_terminates_parent_without_continuation` | 取消后仍触发父轮次，mock 拒绝并抛出 DeepAgentError；未修，需独立追踪。 |
| 2 | `test_agent_runtime_contract_inventory.AgentRuntimeContractInventoryTests.test_default_agent_system_prompt_matches_locked_sha256` | 运行时与实际文件为 baaa4edd…，测试锁为 e5fa137f…；保持未修改，后续确认锁定值。 |
| 3 | `test_composable_review_fix_scope.ExactTitleScopeTests.test_mixed_quoted_names_and_unknown_unquoted_version` | 要求 old + 2012，实际仅 2012；保留断言，未修。 |
| 4 | `test_composable_review_fix_scope.ExactTitleScopeTests.test_old_exact_and_explicit_pair` | 要求 old，实际为空；保留断言，未修。 |
| 5 | `test_deep_agent_runtime.TestToolRuntimeRunner.test_default_agent_child_failure_is_observed_and_locks_native_side_effects` | mock LLM 实际调用 1 次，测试要求 4 次；未修，需独立追踪。 |
| 6 | `test_deep_agent_runtime.TestToolRuntimeRunner.test_default_agent_child_success_is_observed_and_parent_continues` | mock LLM 实际调用 1 次，测试要求 4 次；未修，需独立追踪。 |
| 7 | `test_selected_copy_title.BuilderAndFrozenTests.test_empty_none_and_collection_only_do_not_qualify_alias` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 8 | `test_selected_copy_title.BuilderAndFrozenTests.test_real_host_freeze_uses_resolved_scope_not_file_display_names` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 9 | `test_selected_copy_title.ExplicitScopeR2Tests.test_mixed_quoted_names_and_unknown_unquoted_version` | 要求 old + 2012，实际仅 2012；保留断言，未修。 |
| 10 | `test_selected_copy_title.ExplicitScopeR2Tests.test_old_exact_and_explicit_pair` | 要求 old，实际为空；保留断言，未修。 |
| 11 | `test_selected_copy_title.SelectedCopyTitleTests.test_none_and_empty_are_distinct_no_global_alias (selection=None)` | selection=None 要求不选中，实际选中 d；保留断言，未修。 |
| 12 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (suffix='(0).pdf')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 13 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (suffix='(01).pdf')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 14 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (suffix='(2020).pdf')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 15 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (suffix='(1000).pdf')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 16 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (suffix='(第二版).pdf')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 17 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (suffix='(第1卷).pdf')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 18 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (suffix='(儿童).pdf')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 19 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (suffix='(1).txt')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 20 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (suffix='(1) .pdf')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 21 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (suffix='(1)(2).pdf')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 22 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (stem='制度卷')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 23 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (stem='制度册')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 24 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (stem='制度版')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 25 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (stem='制度vol')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 26 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (stem='制度volume')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |
| 27 | `test_selected_copy_title.SelectedCopyTitleTests.test_rejected_counters_meaningful_parentheses_and_extensions (stem='制度version')` | 要求 needs_clarification=True，实际 False；标题子串回退越过预期边界，未修。 |

test-all 的 114 个跳过来自原有 opt-in、缺失历史/真实样本、沙箱/Docker或进程元数据限制、退休路径及未编译 Node projector 等条件；本任务未新增 skip。完整逐项清单及原因见 `test-all-skips.json`。平台验收和新环境复核的跳过均为 0。

## Now / Later / Not needed

- Now：上述最小修复、原用例、完整平台验收、唯一一次 test-all、环境复核及资源清理均已完成。
- Later：另立任务处理上述标题选择边界、Default Agent 子任务观察及提示词锁定哈希。若再次出现历史 DOM 空态失败，保留该次 DOM、请求完成和 React 提交证据；其唯一历史因果目前未证实。其余 schema fixture 的全局配置隔离只在出现具体污染时单独处理。
- Not needed：生产页面改造、全局测试框架重写、端口管理服务、模型或部署策略变更。

证据目录：`tasks/platform-capability/test-stability-bootstrap-archive.evidence/`。定向、平台和 test-all 的日志、结果 JSON、隔离日志、源文件哈希、manifest 检查和共享资源清单均在此。
