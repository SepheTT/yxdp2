# T1：v2 整份运行时限

结论：T1_READY。按完整对象数及冻结并发扩展 v2 整份运行预算，沿用原公式。25 对象 × 4 检查、并发 4 的合成运行完成 100/100 项，循环时限由 900 秒变为 6300 秒，持久化回读及恢复一致。生产改动仅两个文件。扩展回归有一项 HEAD 同样存在的组序相关失败，见下文；未将整组报告成全绿。

工作区 `yxdp2-wt-b2-time`；分支 `fix/b2-run-time-budget`；起点 `4397fb4ee`。未暂存、提交、调用真实模型、写业务库或重启业务服务。

## 根因与冻结位置

1. [runtime_limits.py](../../backend/app/services/runtime_limits.py:214) 的 `derive_budget` 已有正确公式：`item=clamp(120+max(1,checks)*calls*p95*1.25,route_floor,7200)`，`T=min(432600,ceil(max(1,objects)/concurrency)*item+600)`。record 路由 `p95=69.65`、`calls=2`、下限 900 秒；4 个检查得到 `item=900`。
2. 同文件 `freeze_version`（267 行）未传 `objects`，启动快照因此是 `object_count=1、T=1500`。v2 随后覆盖容量、token 池和并发，但没有完成实际工作量的时间冻结。
3. [bound_document_input.py](../../backend/app/services/tool_runtime/bound_document_input.py:205) 已枚举完整对象清单，并向 `apply_budget` 传实际对象数；但 `apply_budget` 的 v2 分支直接复用旧快照，最终仍为 `T-600=900`。简单去掉这个分支还会重算并覆盖 v2 明确批准的 token 池，因此本次只派生时间字段。
4. [per_check_packet_service.py](../../backend/app/services/per_check_packet_service.py:883) 的 `_run_v2` 共用父预算：原文准备 → 病程整理 → 多页判断。整理耗时已经扣在同一时钟中；错误是整个过程拿到单对象额度，而非整理另有独立计时器。

## 最小改动

- `runtime_limits.freeze_packet_record_time_budget`：完整枚举后、任何整理/判断调用前，对当前 run 行加 `FOR NO KEY UPDATE` 锁，使用原 `derive_budget` 和冻结的检查项、并发重算；只写 `object_count / item_seconds / T` 及 `T_source=record_object_formula`，保存到 `skill_version_snapshot_json._runtime_limits`。容量、累计 token 池、模型身份及父截止时间保留。
- `BoundDocumentInput`：在已有按对象应用预算的位置完成上述冻结，与输入池初始化一起提交。使用本次完整枚举数量，不用单页、首批或已完成数量。
- `apply_budget`：v2 按整次运行使用 `T-600`；从冻结快照直接回读时也如此。非 v2 原有单对象/父循环算法不变。
- 冻结后不再派生。恢复时保留已冻结额度及原 `_packet_parent_started_at`；历史已开始执行、尚无新来源标记的运行也保留旧预算，避免中途改约。需要新预算时应创建新运行，本轮未改动原 55 份业务试跑记录。
- 整理和判断不重置 `started`；原 432600 秒上限、父截止时间、取消、超时局部完成及已保存项保留逻辑沿用。

## 新旧时限：MC03997 规模

以下是 25 对象 × 4 检查的合成计算；未读取业务并发配置。检查数由公式计入单对象时间，未把 100 对重复当成 100 个对象。

| 情形 | 冻结对象数 | 并发 | 快照 T（秒） | 循环额度 T-600（秒） |
|---|---:|---:|---:|---:|
| 修前 v2，实际 25 对象 | 1 | 1 / 2 / 4 | 1500 | 900 |
| 修后，单对象 | 1 | 1 / 2 / 4 | 1500 | 900 |
| 修后，25 对象 | 25 | 1 | 23100 | 22500 |
| 修后，25 对象 | 25 | 2 | 12300 | 11700 |
| 修后，25 对象 | 25 | 4 | 6900 | 6300 |
| 极大对象数触顶 | 1000000 | 1 | 432600 | 432000 |

循环额度覆盖原文准备、病程整理和判断的总耗时，600 秒原有余量不变。仍可能因父截止时间或现有独立 token 上限更早停止；本次只修时间工作量冻结。

## 验证结果

新增 6 项：4 项 runtime_limits 单测，1 项真实隔离 PG 的 25×4 运行及恢复，1 项真实整理/判断链的虚拟时钟测试。

- **规模及持久化**：25 对象、4 检查、并发 4，真实枚举/分页/台账/报告 owner 使用进程内模型响应替身，完成 `100/100`。快照为 `object_count=25、concurrency=4、T=6900`；恢复不重发已完成页；随后以 `objects=1` 再请求冻结，数据库快照仍完全一致，直接回读应用得到 6300 秒。
- **整理计时**：5 对象、并发 1，冻结 `T=5100`、循环 4500 秒。虚拟时钟在整理阶段推进 1200 秒，整理及判断共享同一 `started`，后续剩余小于 3300 秒，15/15 项完成；没有睡眠或真实模型调用。
- **边界与兼容**：并发 1/2/4、空对象、432600 上限、父截止时间、非 v2 原算法、历史已启动运行及 v2 token 策略均通过。现有 time_cap 部分完成/取消/恢复测试通过。

| 检查 | 结果 | 日志 |
|---|---|---|
| 修前定向基线 | 84 项通过，78.768 秒 | `/tmp/b2-time-baseline-tests.log` |
| 修后 runtime_limits + 25×4 PG 定向 | 31 项通过，16.781 秒 | `/tmp/b2-time-focused-tests.log` |
| 21 模块扩展回归 | 369 项：368 通过、1 失败，215.700 秒 | `/tmp/b2-time-regression-tests.log` |
| 上述回归中 runtime_limits、packet v2/v1、整理、汇合一等 20 模块 | 332 项全部通过 | 同上 |
| 额外非 v2 fanout 模块 | 37 项：36 通过、1 个既有组序相关失败 | 同上 |
| HEAD 原始生产文件、相同模块顺序，排除本轮新增测试 | 363 项：362 通过、相同 1 项失败，199.368 秒 | `/tmp/b2-time-suite-baseline-tests.log` |
| `git diff --check` | 通过 | 本地命令回执 |

唯一失败为 `test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results`：期望 `resolved_pairs=8`，得到 12。用 `git show HEAD:<path>` 在独立 Python 进程内加载两处生产文件的原始定义、排除本轮 6 个新增测试后，按相同模块顺序复现同一失败，见 `/tmp/b2-time-suite-baseline-tests.log`。该用例单独运行时，修前和修后分别通过，见 `/tmp/b2-time-fanout-baseline-tests.log`、`/tmp/b2-time-fanout-tests.log`。本次不改动资料资格/非 v2 扇出代码，不以单例通过掩盖组合失败。

所有测试先加载 `tests.support.test_env`，隔离日志只出现 `pharmacy_review_test`；各进程 `nonlocal-attempts.log` 均为 0 字节。使用私有测试 schema、临时存储及测试 Redis，没有连接业务数据库。

## 可复现命令

在本工作区根目录执行。依赖 Python 使用主工作区现有环境，`PYTHONPATH` 明确指向本工作区源码。

```sh
TASK_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
export PYTHONPATH="$PWD/backend:$PWD"
export PYTHONPYCACHEPREFIX=/tmp/b2-time-pycache
export TEST_ISOLATION_REPORT_DIR=/tmp/b2-time-regression-isolation

# 定向：31 项通过
"$TASK_PY" -m unittest \
  backend.tests.unit.test_runtime_limits_derived \
  backend.tests.unit.test_packet_v2_pg.PacketV2PG.test_25_objects_four_checks_freeze_scaled_time_and_recover_the_same_snapshot -v

# 完整扩展回归：369 项，含上文如实记录的 1 个 HEAD 既有失败
"$TASK_PY" -m unittest \
  backend.tests.unit.test_runtime_limits_derived \
  backend.tests.unit.test_runtime_limit_visibility \
  backend.tests.unit.test_runtime_limit_projection_safety \
  backend.tests.unit.test_runtime_limit_delivery_edges \
  backend.tests.unit.test_workflow_v2_encounter_runtime_limits \
  backend.tests.unit.test_packet_v2 \
  backend.tests.unit.test_packet_v2_pg \
  backend.tests.unit.test_packet_v2_transport_pg \
  backend.tests.unit.test_packet_v2_capacity \
  backend.tests.unit.test_packet_v2_fixes \
  backend.tests.unit.test_packet_v2_gate_contract \
  backend.tests.unit.test_packet_narrative \
  backend.tests.unit.test_packet_narrative_pg \
  backend.tests.unit.test_packet_narrative_policy \
  backend.tests.unit.test_per_check_packet_contract \
  backend.tests.unit.test_per_check_packet_executor \
  backend.tests.unit.test_per_check_packet_pg \
  backend.tests.unit.test_record_per_object_fanout \
  backend.tests.unit.test_common_result_exit \
  backend.tests.unit.test_b2_junction1 \
  backend.tests.unit.test_b2_junction1_pg -v
git diff --check
```

Now：T1 时间冻结及零模型验证完成。Later：另行定位既有非 v2 撤权用例的组序失败；真实模型及业务重跑由后续验收办理，本报告不声称 MC03997 真实模型已跑完。Not needed：新时间公式、模型策略改动、服务或 schema 迁移。

T1_READY
