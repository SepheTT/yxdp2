# 病历技能执行循环：固定上下文窗口 + 发现清单作长期记忆（2026-11-02，用户已批准方向）

## 问题
MC00876（100 份 PPI 中唯一始终未完成）：搜索翻 13 页（4.6 万字）+ 整读 3 份长文书 12 页（247 个小单元，原文 2.4 万字但每单元出处元数据约 140 字）+ 指南检索。三次历史压缩后仍 12.8 万 token > 单次上限 10 万 → input_cap。
根因：已读工具结果全部留在对话里，对话长度随读取量无上限增长；现有 compact_history（backend/app/services/material_blocks/skill_input.py:536）只“压缩”不“移出”，小单元出处元数据压不掉，搜索只截摘要。病历越长必然超限。

## 方案（只对开启“边查边存”record_finding 的病历技能循环）
- 对话 = 固定部分（系统/任务说明、首条交付）+ 最新一份发现清单（record_finding 最新成功快照，已有保留逻辑）+ 最近工具结果窗口（按 token 封顶）。
- 超出窗口的更早工具结果整条移出：tool 消息内容替换为短桩（工具名、“已移出上下文，要点见发现清单；需要原文措辞时按 source_ref 补读”），不含病历原文、不含逐单元出处列表；保持 assistant tool_call 与 tool 消息一一配对；过大的旧 record_finding 调用参数可替换为短桩。
- 出处核对不变：报告引用仍对后台交付凭证核对，不依赖对话文字；不扩大、不新增收据。
- 触发：估算输入超过窗口阈值时才移出（避免每轮破坏前缀缓存）；阈值与窗口为 loop_budget.max_input 的比例常量。
- 未开启 record_finding 的技能：维持现有压缩，不改。

## 不做
不提高 max_input/累计上限；不改引用核对、收据、搜索/读原文工具输出；不改技能内容。

## 验证（用户定：不跑全部 100 份，只测大病历）
- 单测：合成长循环每轮输入不随读取量增长且 ≤ 上限；最新发现快照保留；移出后 tool_call/tool 配对合法；报告引用已移出内容中的 source_ref 仍能核对；未开 record_finding 的技能行为不变。
- 后端全量。
- 本机：MC00876 + 上一轮（批次 f0133e1b）单份输入量最大的约 15 份，全部跑完，结论不比 f0133e1b 差。

## 核实修订（Codex）

核实基线：`fix/record-loop-context-window`，`05534eac4`；以下核实锚点均为该基线行号；初始仅本方案未跟踪。本轮唯一目标：开启 record_finding 的病历循环在连续大结果读取后，旧结果不再累计占满单次上下文；60 次合成读取的每次模拟传输请求估算不超过原上限，引用与消息配对保持有效。

1. 原 `skill_input.py:536–687` 的 compact_history 在输入达到 `INPUT_PRESSURE=.65` 或 force 时运行；只处理 sent_hashes 已登记的内容，且 last_request 存在时要求对应消息的 request shape 相同（防止同内容、新 call_id 的未送达重读被压缩）。候选节省至少 `HISTORY_MIN_SAVINGS_RATIO=.20`，或 `before + admission_tokens > max_input` 且压缩后能装入，才写回。病历原文改为逐单元 refs，搜索仅缩短 snippet，故原始字数虽减少，出处元数据仍随读取累计。KB 超限另有精确序列化装箱分支。
2. `tool_loop_budget.py:145–156,169–184` 绑定回调并在 stop_reason 的限额判断前调用；`skill_input.py:425–427` 直接绑定当前适配器。`deep_agent_tool_runtime_service.py:5759–5769` 在工具批次执行中也检查 stop_reason，`6337–6379` 进入 finalize 再 finish。`tool_loop_budget.py:217–282` 收尾先 force 回调，再追加收尾说明、兜底压缩、admit；超限不会发请求。新路径复用这些入口，无需改深层运行时、上限或累计计费。
3. `deep_agent_tool_runtime_service.py:4363–4364,4386–4393` 仅在 RecordSkillInput、无 decision_rule、无 check_items 时开启 record_findings_active 并传 findings_enabled；BoundDocumentInput 默认 False。`skill_input.py:548–555,606–609` 原逻辑保留最新 `tool=record_finding, ok=true` 快照；单条及批量成功响应均含累计发现列表（`884–912,974–987`）。新路径继续以最新成功响应为保护对象，不用最近一次失败替代。
4. `patient_record_result_contract.py:231–280,288–310,1229–1247` 的核对依赖 receipt_context、后台 evidence.lookup、冻结身份/原文哈希、delivery.ranges；`assembly.py:94–164` 的交付范围与参考文本独立存在。`skill_input.py:1119–1166` 仅在实际 input_sent 后激活交付，`1313–1345` 的 _manual_finding_facts 由 self.findings 与后台原文重新核对，不读 messages。因此移出历史不撤销、扩展或重新铸造凭证，也不改变报告核对。
5. 当前运行时原样承接模型 tool_calls，再逐个追加同 id 的 tool 结果（`deep_agent_tool_runtime_service.py:5740–5750,6068–6073`）；不得只删一侧或重建 assistant。`4770–4777` 特别说明 thinking provider 可能要求工具调用对应的原始 reasoning_content，宿主不能伪造。实现仅替换 content，以及已完成旧 record_finding 的冗长 JSON arguments，保留所有消息次序、id、name、type、assistant 正文及其他字段（包括已有 reasoning_content）。不在本任务补造或改变供应商思考字段传递。

修订后的最小实现：
- 在 compact_history 开头按 findings_enabled 分流；False 完整保留旧路径。True 使用独立的 65% 触发比例与 25% 最近工具结果窗口比例；force 沿用收尾入口并预留已有的 512 token 说明空间。系统、用户任务/首条交付、最新成功发现快照原样保留。
- input_sent 额外保存实际发送的完整 tool 消息哈希（包括 call_id）；移出只针对已实际送达的具体结果。未送达的新结果（含同内容重读）必须先见到一次，不用正文哈希推断送达。哈希只驻内存，不进 trace。
- 窗口外工具结果整条换成工具名和补读提示，不携带原文或 refs；原消息与调用配对保留。旧 record_finding 已执行参数超过 512 个估算 token 时缩为合法 JSON，普通短参数保持原样。若选定窗口加固定部分仍超限，再从最近窗口的较早、已送达结果回收至单次上限；不可回收部分仍超限时沿用 input_cap，不虚报成功。
- trace 仅增加 record_context_window 的移出数、参数缩短数、前后估算与窗口额度，不包含病历文字。短桩/协议骨架仍有小额增长，执行次数及累计输入上限保持现状。

Now：上述实现、合成回归与相关/全量后端测试、限定文件提交。Later：真实大病历质量回放，须另行授权读取数据；本轮用户明确只允许仓库夹具与合成数据，因此不执行原方案的 16 份真实病历。Not needed：新摘要模型、新存储/服务、技能特例、修改工具返回或引用/收据协议。

测试隔离已核实：`tests.support.test_env` 在应用导入前启用 YXDP2_TEST_MODE，`core/config.py:627–629` 因而跳过两个环境文件；PostgreSQL 守卫只允许本机 *_test 数据库，测试数据来自夹具/合成。测试前额外显式设置 YXDP2_TEST_MODE=1，保证不读取本地环境文件。

### 实现与验证结果

- 生产改动仅 `backend/app/services/material_blocks/skill_input.py`：比例常量（39–44）、按开关分流（543–547）、窗口回收与匿名 trace（699–775）、实际送达消息哈希（1204–1210）。系统/任务/首条交付不变，最新成功快照原样保留；不删除或重建协议消息，不改已有 reasoning_content；不改 max_input、累计输入计费、引用核对、收据、搜索/原文工具返回或技能内容。
- 新增 `backend/tests/unit/test_record_context_window.py` 七项合成回归，覆盖 60 次大结果读取（模拟 80 次请求，每次估算 ≤ 原 48000 上限且后段峰值不随读取累计上升）、最新成功快照/失败快照区分、并行消息配对、同内容未送达补读、待执行参数保护、大参数合法 JSON 短桩、已移出来源的报告核验及手工事实保全、固定内容超限不调用模型、未开 findings 的旧路径。
- 仅更新开启 findings 的旧语义测试：`test_record_findings_self_stop.py` 两项，以及 `test_his_read_compact.py` 的 `test_findings_and_context_window_keep_his_delivery_reference`。从“保留逐单元 refs”改成核对短桩、最近窗口、最新发现与后台区间/引用一致；未开启 findings 的已有断言均未修改。
- 最终相关测试：190 项全部通过（3.588s），日志 `/tmp/record-window-related-final.log`。`git diff --check` 与暂存区检查通过。
- 根目录首次完整 discover：14971 项，1052.357s；14761 个测试方法通过，104 个方法未通过（unittest 的 22 failures + 85 errors，包含重复方法下的子用例），106 项跳过。完整原始日志 `/tmp/record-loop-context-window-full.log`，失败项完整名字/分类 `/tmp/record-window-full-failures.json`；未把复跑结果冒充第二次完整 discover。
- 额外未通过项逐项闭环（共 102 个方法）：缺少 Node 依赖的 47 项复跑全部通过（89.421s，`/tmp/record-window-node-rerun.log`）；53 项内容发布维护状态错误和 1 项 PG 锁断言，在新建的纯合成隔离库 `record_context_window_20261102_test` 中复跑 54/54 通过（17.328s，`/tmp/record-window-pg-fresh-rerun.log`）；剩余 1 项 HIS 旧压缩断言更新后已包含在 190 项通过中。旧共享测试库复跑在非目标内容发布用例长时间耗时、无锁等待后被中断，未改该模块，未重置原测试库。
- Node 依赖处理仅为本工作树增加忽略的 node_modules 链接，复用主工作树已安装版本；两个 package-lock 的哈希逐一相同，未安装/升级包、未改依赖文件、未启动应用或真实模型。
- 仅剩已知基线三个失败点，独立复跑仍为相同结果（2 个方法、3 failures，0.669s，`/tmp/record-window-known-baseline-rerun.log`）：
  - `integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool`：`approval_number=OTHER` 与 `approval_number=REQUEST` 两个子用例；实际 `label_unconfirmed`，旧断言要求 `label_catalog_identity_incomplete`。
  - `unit.test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`：实际范围包含 `file_ids=['ref-1']`，旧断言只接受 doc_ids。

遗留风险：短桩、assistant 原消息与协议骨架仍占少量空间，累计/次数保护继续生效；固定部分、累计发现清单或一批必须首次交付的新结果本身不可容纳时仍如实 input_cap，不发超限请求。仅验证了估算与合成凭证，不代表真实病历判断质量或真实 thinking provider 已验收。真实病历回放仍是 Later，不在本轮授权范围。

Verdict：READY FOR REVIEW（实现及相关回归完成；全量首次结果与后续逐项复跑分开如实记录；已知基线失败保留）。

提交状态：最终显式暂存这五个文件时，沙箱拒绝创建 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.git/worktrees/yxdp2-wt-window/index.lock`，错误为 `Operation not permitted`。按用户兜底要求保留工作区，未创建提交；早先四个文件已有暂存快照，HIS 测试及本方案的最终更新尚未暂存。预备提交消息：`fix: 固定病历边查边存循环的上下文窗口`。未 push、开 PR、合并或部署。
