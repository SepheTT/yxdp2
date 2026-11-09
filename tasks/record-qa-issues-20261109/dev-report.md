# 病历 Source QA 最小修复开发报告

开发日期：2026-11-09 至 11-10。工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-record-qa`，分支 `fix/record-qa-prefetch-lookup`，基准 `7fc2971820fbcf2ee12db2e2290ed88d0c4625bf`。依据用户 11-09 批准范围及 `~/.yxdp2/qa/record-qa-issues-20261109/design.md` 第 3、5、6、7、8 节。

两个修复均已实现：病历材料先枚举导航再筛选详情；病历入口按实际展示索引校验编号列表并进入既有补读。错误文案和失败/取消的前端展示已配套修改。未压缩模型索引，未扩大任何容量，未改冻结协议或迁移历史数据。代码可交 Claude 复审；整体验证为 **PARTIAL**，因为相关模块中 8 处失败在基准源码上也可复现，不能报告全部通过。真实模型原题验收、全量测试及 Git 后续操作仍由 Claude 负责。

## 实现位置

生产代码共 6 个文件，所有路径相对工作区根目录。

| 文件:行号 | 改动与对应要求 |
|---|---|
| `backend/app/services/patient_record_medication_tool.py:88` | 提取既有分组，沿用语义字段、分组顺序、`list_id/entry_id` 算法。`slim_list:112`、`bounded_list:165` 默认公开输出保留；`bounded_page:172` 复用既有详情和来源投影、分页。 |
| `backend/app/services/patient_record_medication_tool.py:217` | 导航仅含 `entry_id/name/has_start/has_stop`；`SourceQAMedications:223` 每次 preparation 内只分组一次。`select:232` 先验证编号；`page:238` 的选中详情延迟到 dispatch 已检查并扣 prefetch 后才投影。未选中来源不投影，不增加公共工具参数。 |
| `backend/app/services/patient_record_sourceqa_facts.py:117` | `dispatch:122` 每页保留 `check()`、回执激活及原有事务释放；投影首次加载在 `Preparation.call → RunBudget.prefetch` 后。`148` 起完整枚举轻量导航，复用 `select_medications`，再分页只取选中详情填入 `preparation.medication_rows`。首轮与 `prepare(entry_ids=...)` 共用此路径；原先全量详情分页后再筛选的 Source QA 分支已删除。 |
| `backend/app/services/patient_record_sourceqa_facts.py:28` | 模型编号说明更新为 `entry_id:编号1,编号2`、最多 32 个输入元素、仅本次索引、索引不可引用、未读范围须说明。`select_medications:43` 支持同义轻量导航；`291–304` 保留原 coverage 并记录补读请求/交付/未读和 prefetch 计数。 |
| `backend/app/services/source_qa_contract.py:194` | 病历调用方显式传入展示编号集合才启用。新列表限定完整语法、固定最大字符串宽度 872 字符、去重前最多 32 个，顺序去重；合法 ID 为 24 位小写十六进制，兼容 `m_` 前缀。空、坏格式、夹杂文字、超量、未展示编号分别拒绝。其他 ≤200 字旧文本仍保留原 URL/SQL 拦截，内嵌旧编号也须属于白名单。普通资料问答默认不启用编号豁免。 |
| `backend/app/services/source_qa_service.py:990` | 从当次生成消息的 `record_materials.medication_index` 提取展示白名单；不采用数据库全集、事实或排除项。`1180/1423` 传入解析器，`1447` 读取前再次校验。缓存命中仍 revalidate，混合缓存命中/未命中不冒称全部命中，沿用一次 retrieve/prepare 补查、原 3 次生成规则。 |
| `backend/app/services/source_qa_service.py:997` | trace 记录请求、实际交付及未读 ID/原因；交付须整条事实的所有原文通过模型输入 admission。`888` 模型消息反映候选来源实际可见范围，计入原有输入容量；`1492` admission 前后更新补读范围；`1513` 保留读取失败的准确原因。无额度、部分/零交付、读取失败均留痕。 |
| `backend/app/services/source_qa_failure.py:16` | 在宽泛 timeout 前按精确 reason token 区分准备时间、响应次数、字符容量、编号数量、索引范围及请求格式错误，文案按方案表。大病历容量文案位于 `14`；其他真实模型超时、队列和引用核验分类保持。 |
| `frontend/src/components/chat/PatientRecordAnswer.tsx:74` | failed/cancelled 不再追加“在本版已查范围内未找到足够的、已核实的信息”；正常 insufficient 保留。失败原因仍可见，未重排重复文案。 |

预算/权限/证据：未修改 `runtime_limits.py`、`general_task_service.py`、`packet_capacity.py`、`material_blocks/run_budget.py`、`patient_record_output_budget.py`。45 秒 / 128 响应 / 1,000,000 字符、ReadingBudget、模型输入上限、逐页 ACL/绑定/快照检查、发布前 revalidate、S 引用与语义核验保持。没有药名白名单或新业务规则。

## 测试与复现

已打印核对 `app.__file__`：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-record-qa/backend/app/__init__.py`。所有 Python 命令从 worktree 根运行，使用主仓解释器和 worktree PYTHONPATH：

```sh
QA_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
export PYTHONPYCACHEPREFIX=/tmp/pycache
export PYTHONPATH=$PWD/backend
```

新增/更新单测均位于原测试文件：

| 测试位置 | 覆盖内容 |
|---|---|
| `backend/tests/unit/test_patient_record_medication_tool.py:177` | 基准固定 ID、新旧顺序/筛选集合/来源/coverage、公共默认输出；PDF/HIS、complete/partial；600 条全部枚举；仅选中来源投影；分组每 preparation 一次。 |
| `backend/tests/unit/test_patient_record_sourceqa_facts.py:233` | 同一预算覆盖导航/详情/原文 continuation；45 秒、128 响应、恰好 1,000,000 字符边界及下一响应停止；版本/代次/跨 preparation 隔离。既有无 generation、PDF/HIS、物理片段映射与篡改、ReadingBudget、引用回归继续执行。 |
| `backend/tests/unit/test_patient_record_sourceqa_round5.py:74` | 索引首轮、编号补读、实际原文/display、未展示编号拒绝；旧固定 ID 夹具改接 Host 投影接口。 |
| `backend/tests/unit/test_patient_record_sourceqa_round6.py:252` | 23 ID / 583 字经假模型传输、真实编排、真实 reading.retrieve/prepare 到原文绑定；同一个 ReadingBudget、仅一次补查、实际交付 trace；缓存混合命中、部分 admission、无读取额度、读取失败。既有缓存命中测试 `140` 明确断言额外 revalidate。 |
| `backend/tests/unit/test_source_qa_contract.py:280` | 0/1/32/33、重复按输入计数、去重顺序、前缀/大小写、坏格式/注入、未展示/跨病历、201 字普通文本拒绝、资料问答不豁免、白名单只来自本次模型索引。 |
| `backend/tests/unit/test_source_qa_deadline_failure.py:184` | 初轮/补读 prefixed 精确错误分类、真实 timeout/队列语义保留、不误称模型慢或后台异常。 |
| `frontend/src/components/chat/PatientRecordAnswer.dom.test.tsx:23` | 新失败原因可见，失败/取消不显示假缺失结论，insufficient 仍显示正常兜底。 |

执行记录：

1. 首次全相关 27 模块：381 tests，8 failures，11 skipped。随后两个失败模块独立重跑 17 tests，仍为同样 8 failures。未跳过失败或改测试使其通过。
2. 最终 25 个无基线失败模块：365 tests，`OK (skipped=11)`。完整日志 [backend-final.log](evidence/backend-final.log)，其中 11 次 skip 均为原有真实病历/历史录制夹具缺失。
3. 最后补充的部分交付断言单独执行：1 test，OK，见 [partial-delivery.log](evidence/partial-delivery.log)。
4. 与实际 Git 基准源码独立比较：243 项合成输出/异常/筛选等价性检查 PASS，见 [public_projection_equivalence.json](evidence/public_projection_equivalence.json)。未把 Git 基准代码写入/替换工作区。
5. 前端 7 tests 全通过，见 [frontend.log](evidence/frontend.log)。TypeScript 检查 exit 0，见 [typescript.log](evidence/typescript.log)。首次检查发现可选 status 类型错误，已修正后重跑通过。
6. `git diff --check` 通过。未运行全量测试。

相关后端命令（首次去掉第二个 `rg -v` 即为全部相关模块）：

```sh
TEST_ISOLATION_REPORT_DIR=$PWD/tasks/record-qa-issues-20261109/evidence/test-isolation \
  "$QA_PY" -m unittest $(rg --files backend/tests/unit |
    rg '/test_(patient_record_sourceqa.*|patient_record_medication.*|patient_record_qa.*|source_qa_contract|source_qa_deadline_failure|source_qa_supplement_input_capacity)\.py$' |
    rg -v '/test_patient_record_(sourceqa_lock_boundary|qa_comparison)\.py$' |
    sed 's@/@.@g;s@\.py$@@') -v
"$QA_PY" -m unittest backend.tests.unit.test_patient_record_qa_comparison backend.tests.unit.test_patient_record_sourceqa_lock_boundary -q
"$QA_PY" -m unittest backend.tests.unit.test_patient_record_sourceqa_round6.LongLookupRuntime.test_mixed_deferred_hit_does_not_claim_full_cache_and_partial_delivery_is_explicit -v
"$QA_PY" tasks/record-qa-issues-20261109/evidence/public_projection_equivalence.py
"$QA_PY" tasks/record-qa-issues-20261109/evidence/baseline_failure_check.py
```

8 处基线失败：

- `ComparisonRecordTests.test_accept_persists_model_in_context_state_and_initial_result`：期望 `deepseek-v4-flash`，实际为 `qwen3.8-27b`。
- `LockBoundaryTests` 的 projection preparation、projection version、vector work、worker artifact 四个方法，以及 vector version/directory/lease 三个子用例，共 7 处断言，都在夹具 `StructureStorageTests.create` 的结构任务为空处停止，尚未进入此次修改的材料准备路径。

[baseline_failure_check.py](evidence/baseline_failure_check.py) 在独立隔离测试进程内，直接从 `7fc297182` 读取并恢复五个修改模块的基准实现后，运行同两模块：17 tests，同样 8 failures。见 [当前日志](evidence/backend-existing-current.log)、[基准日志](evidence/backend-existing-base.log)。这些是已验证的基线失败，不等于已修复，也不能据此宣布发布 READY。本轮不扩展到比较模型或结构任务修复。

测试环境使用原 `tests.support.test_env`：隔离 DB 连接日志只有 `pharmacy_review_test`，非本地连接尝试日志为 0 行；未写正式库。没有真实 provider/model 调用。

前端命令（worktree/frontend）：

```sh
node --import tsx --test src/components/chat/PatientRecordAnswer.dom.test.tsx src/components/chat/PatientRecordAnswer.test.tsx src/components/chat/PatientRecordSnapshotAnswer.dom.test.tsx src/components/chat/PatientRecordSnapshotChat.dom.test.tsx src/components/chat/PatientRecordChat.live.dom.test.tsx src/components/chat/SourceQaSources.dom.test.tsx src/components/chat/SourceQaProgress.dom.test.tsx
node node_modules/typescript/bin/tsc --noEmit --incremental false
```

## 只读真实材料重放

探针从批准目录的 `readonly_probe.py/prefetch_probe.py/navigation_shape_probe.py` 改为工作区本地副本；所有 app 导入指向 worktree，主仓 `.env` 仅在进程内用于本地连接设置，未输出密钥。连接创建即 `default_transaction_read_only=on`、repeatable read，仅允许 SELECT/SHOW/只读 SET，拒绝写 SQL/FOR UPDATE。退出 rollback，连 `commit()` 也映射为 rollback。

- before：复用原“全量详情分页后筛选”探针算法和经独立验证不变的公共输出，每页仍运行真实只读 `reading.live`。
- after：运行实际修改后的 `facts.prepare`，checkpoint 仅重放其只读 `live`，`patient_record_qa_evidence.register` 入口主动停止；未尝试 INSERT，不伪造回执。无写回执的纯索引首轮可正常返回。
- 因停止在写入前，下表不包含引用回执生成、其后原文 continuation、诊断全流程、完整事实绑定、模型或发布耗时；不能当成完整 prefetch/正式原题验收。after 的响应次数包括尚未返回的第一个原文尝试，其字符不计入返回材料。

| 对象 / 指定 binding | 改前只读枚举 | 改后实际准备至只读边界 | 返回页数 | 字符数 | 投影加载 |
|---|---|---|---|---|---|
| MC02321 / `97020dfb-6d45-40e4-990d-0d170efa4122` | 45.844s，`prefetch_time_cap`；52/181 详情页，未到筛选 | prefetch 14.792s（含首个原文尝试到回执入口）；完整枚举 519、仅选 7 | 52 → 14（11 导航 + 3 详情）；改后计费响应 15 | 334,670 → 73,147 | 1 → 1 |
| MC00941 / `b84cbcf0-ad0a-44c3-b225-90d35e9a9aa4` | 0.661s；枚举 26，选中 0、未知 23、排除 3 | 0.181s；纯索引准备返回；集合相同 | 8 → 1；计费响应 1 | 52,739 → 2,902 | 1 → 1 |
| MC00941 原 23 ID 补查 / 同 binding | 原 583 字输出在解析层即 `lookup_shape` | 通过病历白名单并真正进入 prepare；0.754s 选中 23，到首个原文 register 前停止 | 8（1 导航 + 7 详情）；计费响应 9 | 49,698 | 1 |

耗时不含 initial live；after MC02321/MC00941/补查含 initial live 总耗时分别 15.583 / 0.245 / 0.825 秒。原始数据：[before 大](evidence/before-MC02321.json)、[before 小](evidence/before-MC00941.json)、[after 大](evidence/after-MC02321.json)、[after 小](evidence/after-MC00941.json)、[after 补查](evidence/after-MC00941-lookup.json)。本次 before 受当前负载影响为 52 页，原诊断为 51 页，不混用两次测量。

```sh
"$QA_PY" tasks/record-qa-issues-20261109/evidence/prefetch_before.py
"$QA_PY" tasks/record-qa-issues-20261109/evidence/prefilter_replay.py
"$QA_PY" tasks/record-qa-issues-20261109/evidence/navigation_replay.py
```

另重放全部四份历史 frozen context，`validate_frozen` 均通过，未重新冻结、改 hash 或改库。模型输入下界实测：MC02321 仅未知索引/排除信息（不含诊断或 7 条目标原文/answerability）已为 **77,625 字节 > 67,200 字节**。既有 `initial_fact_delivery` 真实抛出 `patient_record_initial_delivery_target_exceeded`，新文案为“本次用药条目较多，只提供编号索引也超出单次问答容量。请按具体药名或药类拆开提问。”MC00941 同口径 12,331 字节，无此错误。见 [navigation-after.json](evidence/navigation-after.json)。

## 风险、退场与交接

- Now：先筛后取、严格且有白名单的编号补读、准确错误提示已落地。旧 Source QA 全量详情后筛选分支已退场；公共工具详情分页仍服务技能/批量原入口。技能 `patient_record_qa` 经既有共用链受益，相关 trial/isolation 回归已运行。
- Later：模型索引无损压缩/按预算挑着送、分段导航、普遍快照校验复用、N+1 来源批量查询、诊断二次枚举优化，均未实现。
- Not needed：提高上限、换模型、新增 lookup 结构、增加补查轮数、逐 ID 新建预算、全局患者缓存、重新抽事实/建索引/写旧答案、修改通用技能/批量运行器。
- Claude 合并前仍需独立复审、处理/明确处置 8 处基线失败及 11 个缺失夹具、运行全量测试，并按用户安排做本机真实原题模型验收。本轮不声明正式回答、引用跳转或完整 prepare 已通过真实验收。发布状态：**NOT READY**。
- 未执行 git add/commit/push、bundle/patch、GitHub 连接器、服务重启或部署；修改和取证产物均在 worktree 内，Python 缓存/临时日志位于批准的 `/tmp`。未使用禁用模型或端点，未输出密钥。

改动摘要：完成两条最小修复及错误展示配套。测试结果：最终 25 模块 365 tests OK（11 skipped），前端 7 tests 和 TypeScript 通过，243 项基准等价检查通过；其余 2 模块 17 tests 的 8 处失败在基准同样复现。verdict：**PARTIAL**（实现已完成，但相关测试未全部绿；真实模型验收由 Claude 负责）。
