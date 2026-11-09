# 病历问答第二轮开发报告

日期：2026-11-10。工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-record-qa`，分支 `fix/record-qa-prefetch-lookup`，基准 HEAD `d8b1f57d3e0f63d85f94bbf06e4c348a2cb79953`。依据用户已批准的 `~/.yxdp2/qa/record-qa-issues-20261109/design2.md` 第 4、5、7、8 节；安全对照以第 3 节为准。

本轮实现：单次 HIS Source QA 的完整校验复用、每页实时检查、强制完整发布复核、具体药名筛选和五条最终提示。未改编号目录容量、模型、术语资产、药类规则或预算；未修改前端。未执行 add/commit/push、bundle/patch、GitHub 操作、模型调用或正式库写入。数据库测试仅使用测试环境校验过的本机 `*_test` 数据库和独立 schema；真实病历探针从建连起只读，遇回执写入边界即停止。

**完成条件：** 每次 HIS QA 准备仅执行一次成功的 load_snapshot＋snapshot_directory；授权、状态、绑定、索引和文件变化仍能阻止下一页；原题通过真实别名算法形成 14 次读取形态；发布与模型前复核仍完整重读。离线实现与专项验证已完成，整体回归仍为 **PARTIAL**：13 处基线失败已复现；真实原题作答和正式运行验收按分工由 Claude 完成。

## 1. 实现位置

路径均相对工作区根；行号对应本次交付源码。

| 文件:行号 | 实现及原因 |
|---|---|
| `backend/app/services/patient_record_runtime_source.py:16` | 两个 ContextVar 默认分别为 None/False，均 token/reset。`qa_validation_session:30` 仅 HIS QA 启用；finally 关闭本次对象并 reset。已被取消的 to_thread 旧 context 访问已关闭对象会拒绝，强制完整模式也不能绕过关闭。 |
| 同文件 `:69` | 本次 frozen hash、上下文及私有基准。`material:119` 在前后指纹相等、原有完整验证成功、owned 视图构造成功后才登记 canonical/owned。下游得到 deepcopy，canonical locator 不被 record_document_id 污染。无全局字典、lru_cache 或跨运行复用。 |
| 同文件 `:79`、`:146`、`:159` | 当前版本/parse/冻结 generation、术语上下文、structure 的身份/状态、目录 result_json/state_json/artifact、四文件 stat；当前索引 projection/collection/count 与首次成功值比较。合法 published→superseded 保留 pinned generation；任何不符拒绝，不刷新。 |
| 同文件 `:181`、`:200`、`:209`、`:216`、`:256` | 原完整算法仍为真源；准备期 snapshot_material、目录证明、小型 source_context、原文和 receipt_provenance 复用验证结果。每次 locator、区间和字面文本等回执规则保留。 |
| `backend/app/services/patient_record_sourceqa_service.py:116` | 每页继续新连接、FOR UPDATE、running/cancel/deadline 和完整原授权链。取消/过期先于 live。checkpoint 自己计时，不为计时额外触发 checkpoint。 |
| 同文件 `:140` | full_validation 覆盖 finish 的锁、完整 revalidate、public_result 最终 register/provenance、write_terminal 和 commit。`resolve:184` 保留当前 consent/policy 读取。 |
| 同文件 `:196`、`:220` | 初始 live 前创建作用域；正常、异常、取消均 finally 保存 preparation 审计并释放。audit_only 对已终态行仅合并 preparation，不覆盖结果/状态；审计失败记录固定错误码，不替换主异常。 |
| `backend/app/services/patient_record_sourceqa_reading.py:29` | 原 authorize、require_index 不删；在本会话增加冻结身份/轻量指纹及索引基准比较。`revalidate:72` 的整个 live＋hydrate 强制完整，不读准备缓存；原模型前、补读和外层交付调用点保留。 |
| `backend/app/services/patient_record_sourceqa_index.py:251` | require_index 的目录证明走同一已验证目录；仍逐次查真实索引行，保留 failed/building/missing/stale/collection/count 原失败规则。page_units 不另造 reader，经原 runtime_source 获得 owned 材料。 |
| `backend/app/services/patient_record_medication_service.py:44` | 仅有效 QA 会话可提供 canonical 副本。无会话/强制完整时照原样调用两个完整函数；只读重复读事务、冻结 units/details/manifest/目录、build_work 和 published/superseded 全部比较保留。 |
| `backend/app/services/patient_record_medication_tool.py:232` | 仅 Host 查询当前分组名称候选；公开导航、catalog、canonical_name、list_id/entry_id、occurrence 和来源不变。 |
| `backend/app/services/patient_record_sourceqa_names.py:7`、`:13` | 本次查询读取现有名称和直接别名配对，并记录两个资产 hash。仅宽度/空白规范化、最长完整名称；不做模糊/前缀/脱盐/成分裁剪或传递别名。多目标 canonical 的歧义别名拒绝筛选。 |
| `backend/app/services/patient_record_sourceqa_facts.py:190` | 先完整导航，明确点名时仅选匹配 entry_ids 的详情及原文；同名多医嘱全部保留。明确 entry_ids 补读优先，不被药名筛选覆盖。多药、药类加举例、全部/其他药、前缀或不确定语义均沿旧路径。 |
| 同文件 `:347`、`:361` | named/class 独立审计；名称、匹配依据、资产 hash、原导航总量、选中/交付/未读/选中未读 ID。named 的 medication_coverage.complete 恒 false。未匹配时记录缺口并保留原读取/原文回退，不能由导航直接产生“未使用”。天数仍由原 prepare_order_durations 和绑定计算产生。 |
| 同文件 `:108`、`:145`、`:175`、`:234`；runtime_source `:55` | 准备 finally 统计，覆盖正常和失败；分段记录完整校验、轻量检查、checkpoint、投影、导航、详情、原文、page_units。每轮 preparation 留 attempts，并累计响应/字符/原文页数；记录阶段、错误码、总耗时及最后一页后是否超过 prefetch 时间。只存数值/阶段/错误码，不存原文。 |
| `backend/app/services/source_qa_failure.py:14` | 五条文案逐项采用 design2 第 7 节；code/kind 与其他分类不变，去掉“按药类拆开”。无历史记录重写。 |

退场已完成：有效 QA 准备会话内，authorize→source_context 与 require_index 不再各重建整病历；用药投影、原文、回执和 page_units 也不再重建同一整份快照。公共无会话完整入口及发布强制完整入口保留，不存在两种可切换的准备实现。

## 2. design2 第 3 节逐项安全对照

| 原安全边界 | 本轮保持方式 / 已执行证据 |
|---|---|
| reading.live 汇合 ACL 和索引 | 原两入口保留；专项 `test_next_dispatch_stops...` 在实际 live 失败后证明下游读取/回执未发生。 |
| index.authorize 精确 actor/session/general-run/document scope | 未改原函数；额外会话比较 frozen generation/structure/terminology/file/directory。隔离、run_context、bound_reader 和 Source QA 回归执行。 |
| load_user/access 当前用户、角色、profile、资源 owner/type | 不缓存授权；专项用真实 ACL 函数、仅替换 SQL，覆盖 inactive、无效角色、profile 和 owner 变化；旧权限测试执行。 |
| chat 当前 session owner/type、unbind、revision、版本/QA 归属 | 原链每页执行；专项覆盖 owner/type/unbind/revision/QA 或绑定行消失，未跳过后续源检查。 |
| run_context host user、run binding、consumer、SNAPSHOT_KEYS | 原 revalidate 不改；默认普通工具和 outer QA 交付不激活会话，继续完整路径。run_context、BoundRecordReader 和技能 QA 相关合成/隔离测试执行。 |
| processing.bound_run 文件、document、parse、strategy | 每页原链＋指纹均调用 bound_run；version parse/file_sha/revision/status 变化被拦。 |
| QA 行 running/cancel/deadline | checkpoint 原新连接/锁保留。专项在下一次 checkpoint 模拟取消、终态、行消失、过期；证明 live/dispatch 尚未发生。audit_only 只持久化统计，不授予下一页读取。 |
| RunBudget/ReadingBudget/assembly 取消、时间、次数、字符 | 预算源码和上限完全未改。旧 45 秒/128 响应/1,000,000 字符边界测试保留；新增失败留证以及最后一次页读后越界可见的可控时钟测试。 |
| require_index directory/projection/status/collection/count | 原实时索引规则保留；另比较首次索引身份，正数 count 被替换也拒绝。missing/failed/running/collection/projection/count 用例执行。 |
| snapshot_material 非空、完整目录及 owner 关系 | 首次原完整验证、非空/complete、owner 构造全部完成才登记；canonical 和 owned 分开；失败不留半成品。 |
| 原文件、normalized、manifest、DB units 原文字面及位置 | 原 load_snapshot 不改。合成真实文件校验覆盖三文件损坏、缺 unit、文本/locator 错误。准备只读已验证副本；四文件 stat 的 in-place/replace 变化阻止下一页。 |
| directory artifact/hash/result/state/ruleset/早期 v2 兼容 | 原 snapshot_directory 不改，首次和强制复核均完整重建。每页精确比较目录 result/state 和 artifact 身份。目录及 ruleset 损坏首检失败；已有 v2 兼容和目录测试执行。 |
| medication 冻结事务、generation 和事实输入比较 | 只替换 live 原文来源为 canonical 副本，所有原比较保留；真实两病历投影在该路径验证通过，并与完整路径的导航及 list_id 相等。合法 superseded 正例、非法 coverage 和身份变化反例执行。 |
| 每条 qa_evidence/receipt_provenance | 完整回执规则未改；已验证副本供内容，仍实际验证 locator、范围、字面 excerpt、用户资源权限。伪 excerpt、跨来源、returned 状态等合成及工具回归执行。无假回执。 |
| reading.revalidate/hydrate 的交付一致性 | 专项证明有效缓存下仍重新 load_snapshot，text、recognition、source_identity、locator/span 变化拒绝；DB unit 被改或 stat 被伪造时准备副本不受污染，而完整复核拒绝现场损坏。 |
| publication 锁/取消/过期/权限/当前政策/签发 | finish 全区间强制完整；专项使用真实 public_result/register/provenance，证明最终回执确实再次 load_snapshot，write_terminal 时仍禁用缓存；异常后 token/reset，取消线程失去访问能力。原 resolve consent/policy 保留。 |

stat 只是变化探测，不是内容真实性证明；不承诺下一页发现伪造 stat 后又恢复的所有任意外部变化。开始验证过的私有内容不被现场变化污染，发布前完整重读仍是必要边界。

## 3. 测试命令与结果

已打印 `app.__file__` 并核对为本 worktree 的 `backend/app/__init__.py`，探针 JSON 也保存该路径。所有命令从 worktree 根执行，公共前缀为：

```sh
export PYTHONPYCACHEPREFIX=/tmp/pycache
export PYTHONPATH=$PWD/backend
QA_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
"$QA_PY" -c 'import app; print(app.__file__)'
```

1. 全相关模块两次：首次 577 tests，10 failures / 5 errors / 11 skipped；修正文案旧断言和旧 freeze_context mock 缺少 patient_record_context 后，580 tests，8 failures / 1 error / 11 skipped。日志分别为 [backend2-related.log](evidence/backend2-related.log)、[backend2-related-final.log](evidence/backend2-related-final.log)。
2. 最终重点模块（仅排除已单独执行及基线复核的 comparison、lock_boundary 两模块）：**563 tests，OK，11 skipped**，见 [backend2-focused-final.log](evidence/backend2-focused-final.log)。11 次 skip 均是缺失的历史真实病历/录制夹具，不是安全用例跳过。
3. 最后补充并重跑两新增模块：**20 tests，OK**，见 [backend2-session-final.log](evidence/backend2-session-final.log)。覆盖一次全量计数、真实 ACL/身份/索引/目录/stat、同 stat/DB unit 篡改、强制完整引用核验、并行不同问题/to_thread/取消关闭/异常退出、失败统计、最后一页超时可见、审计失败不覆盖主异常及药名实际分组/事实/计算交付。
4. 共享 reader/snapshot 的额外 7 模块：66 tests，5 failures（均 PausedPdfFactsTests 的结构夹具），见 [backend2-shared-tools.log](evidence/backend2-shared-tools.log)。其余通过。
5. 基准复核：从 **d8b1f57d3** 读取本轮 8 个修改的已有生产模块，在独立测试进程内仅恢复其内存实现，不替换工作区文件。comparison＋lock_boundary＋facts_pause 共 26 tests，**同样 13 failures**。见 [脚本](evidence/baseline2_failure_check.py) 和 [日志](evidence/backend2-baseline-failures.log)。1 处是比较模型期望 deepseek 而实际 qwen；其余 12 处均在结构任务夹具返回 None 处停止，尚未进入本轮 QA 准备。没有把基线失败当作通过或自行修复。
6. 第二次大集合中的 1 个 error 是 medication PG 用例在 upload 夹具阶段收到非 JSON 响应；[单独重跑](evidence/backend2-medication-recheck.log) 和最终 563 集合均通过。该次现象未再复现，根因未确认，不能当作已修复的产品问题。
7. `git diff --check` 通过。四个禁止修改的预算/服务文件无 diff。无前端修改，未运行 tsc；未运行全仓库测试或真实模型原题。

复现命令（第一次全相关集合去掉下面的 `rg -v`）：

```sh
"$QA_PY" -m unittest $(rg --files backend/tests/unit |
  rg '/test_(patient_record_sourceqa.*|patient_record_medication.*|patient_record_qa.*|patient_record_run_context|patient_record_slim_tools|bound_record_reader|his_snapshot.*|his_read_compact|his_directory_display_fields|snapshot_manifest_linear|record_document_directory|record_document_search|source_qa_contract|source_qa_deadline_failure|source_qa_supplement_input_capacity)\.py$' |
  rg -v '/test_patient_record_(sourceqa_lock_boundary|qa_comparison)\.py$' |
  sed 's@/@.@g;s@\.py$@@') -v
"$QA_PY" -m unittest backend.tests.unit.test_patient_record_sourceqa_snapshot_session backend.tests.unit.test_patient_record_sourceqa_names -v
"$QA_PY" -m unittest backend.tests.unit.test_ci_storage_paths backend.tests.unit.test_his_prerun_refresh_pg backend.tests.unit.test_huge_record_version_view backend.tests.unit.test_patient_record_facts_pause_pg backend.tests.unit.test_record_facts_first_check backend.tests.unit.test_record_picker_paging backend.tests.unit.test_record_run_fact_requirements -v
"$QA_PY" tasks/record-qa-issues-20261109/evidence/baseline2_failure_check.py
"$QA_PY" tasks/record-qa-issues-20261109/evidence/replay2_readonly.py
```

最后两条新安全用例是在 563 集合之后补充，已包含于最终 20 项专项日志；没有把不同次执行相加冒称单次全通过总数。

测试文件：新增 `test_patient_record_sourceqa_snapshot_session.py:26`、`test_patient_record_sourceqa_names.py:16`；更新 `test_patient_record_sourceqa_auto_index.py:281` 的 mock、`test_patient_record_sourceqa_round6.py:198` 与 `test_source_qa_deadline_failure.py:184` 的最终文案断言。未放宽产品断言。

## 4. 真实病历只读重放

脚本：[replay2_readonly.py](evidence/replay2_readonly.py)；结果：[replay2-readonly.json](evidence/replay2-readonly.json)。每个连接默认 transaction_read_only/default_transaction_read_only=on；运行前只允许 loopback 5432；SQL 包装只允许 SELECT/SHOW 和原只读事务 SET，拒绝写 SQL 和 FOR UPDATE。未调用 execute_run/checkpoint 的写入实现，也未绕过权限或索引。仅探针进程沿用前轮已核实的本机 collection，不修改环境文件，不访问向量库/模型。开始和结束比较原 QA state_json 和回执数量，均未变。

| 本次最后一次测量 | MC02321 具体药名原题 | MC00941 抗菌药首轮对照 |
|---|---:|---:|
| binding | 97020dfb-6d45-40e4-990d-0d170efa4122 | b84cbcf0-ad0a-44c3-b225-90d35e9a9aa4 |
| 初始 live（准备计时外） | 1.026 秒 | 0.068 秒 |
| 真实 prepare 到写边界/返回 | **3.694 秒，停在第一个 register 入口** | **0.120 秒，正常返回导航及缺口** |
| 到该边界完整 load_snapshot / snapshot_directory | **各 1 次** | **各 1 次** |
| 到该边界逐页只读 checkpoint 成分 | 13 次，平均 **71.94 ms**，最大 93.58 ms | 1 次，15.97 ms |
| 完整导航 / 选中详情分组 | 519 / 1 | 26 / 0，保留原药类筛选 |
| 真实已经返回 | 11 导航＋1 详情；第 13 次原文在回执前停止 | 1 导航 |
| 同一生产选择算法的完整读取形态 | **11 导航＋1 详情＋2 原文＝14 次** | 1 次初轮导航；模型后续 lookup 未发起 |
| 两次独立原文到 register 前 | 0.135 / 0.228 秒，各 77 字符，无假回执 | 不需要首轮原文 |
| 两次独立 provenance 验证 | 0.122 / 0.123 秒，未 INSERT | — |
| 缓存 page_units 映射 | 0.694 秒 / 363 单元 | 0.016 秒 / 35 单元 |
| 与强制完整路径对照 | 导航、list_id、所有映射单元逐项相等 | 同样相等 |

MC02321 的初始 live＋实际准备到首次写边界为 **4.720 秒**。14 次是生产算法选择后的读取形态，**不是 14 次均已正式返回**；为了测第二个原文和 provenance，探针另行独立重放只读组件，未伪造 source_ref、未继续完整 assembly。

脚本所有组件合计墙钟为 MC02321 13.087 秒、MC00941 0.602 秒；其中重复执行了独立投影/导航规划、完整投影与完整映射对照，不能当作单次正式准备耗时。逐页只读 live 成分也不包含 checkpoint 的 FOR UPDATE/UPDATE/commit 成本。完整 assembly、回执 INSERT/mark_returned/commit、模型与发布不在本次真实病历重放内。

对比前轮：MC02321 原准备在 45.451 秒、51 个返回响应后 time_cap，且各完整读取 105 次；本次已走到首次原文写边界且只完整读取一次。MC00941 本次首轮 0.120 秒，低于历史 0.295 秒首轮基线；本轮未真实重放其 5.142 秒模型补读，也未声称有依据 partial 答案已重新验收。补读编号及计算/引用路径由离线回归覆盖。

## 5. 风险、Later 与交接

- Now 已实现，但整体验收 **PARTIAL**：13 处已确认的基线失败、11 个历史夹具缺失；真实原题作答、完整回执写入链和真实 checkpoint 锁/提交耗时尚待 Claude 按分工验收。
- 药名识别刻意保守。多个明确药、药类加举例、未知修饰和歧义别名保留原路径及容量提示，符合本轮用户摘要对多药反例的要求；未扩大为自由语义药名解析。名称未匹配不等于未使用。
- 实测大病历每页约 72 ms，高于设计组成部分探针的 18.64 ms；这是当前包含完整轻量 guard 的测量，不把差异归因为未测的具体子步骤。当前 14 次形态已有明显余量；只有真实准备仍超 45 秒时，再用已加分段统计追最大耗时项，不先调上限。
- Later：编号目录无损压缩/分段交付、其他病历 reader 的同类复用。大病历药类题仍可能 initial_delivery_target_exceeded，本轮只保证采用新提示，不承诺类别题完整作答。
- Not needed：改四个排除文件或任何上限、换模型/端点、跨请求缓存、新表/服务、重建业务数据、修改术语或药类资产、改变天数计算/临床口径、普通 KB QA 重构。
- 所有改动和证据留在本 worktree，未 stage/commit/push。后续提交、全量测试和本机真实原题复测由 Claude 执行。

改动摘要：本次 QA 私有验证会话＋逐页实时 guard＋完整签发复核；现有名称/直接别名筛选及审计；五条最终提示。测试结果：最终重点 563 项 OK（11 skipped），专项 20 项 OK；额外共享工具 5 处及原两模块 8 处失败均在 d8b1f57d3 基准复现。verdict：**PARTIAL** — 实现与限定离线验证完成，现存基线失败和真实原题验收尚未闭合。
