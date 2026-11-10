# R5：病程整理 429 拒绝后的安全重试

结论：新发生的明确 429 拒绝不再被整理台账误判为结果未知；重试用尽后保存 `narrative_not_sent`，后续授权运行可重新发送。发送后超时、5xx、带处理迹象的 429 继续禁止重放。140 项相关回归、最终 4 项聚焦测试通过。

分支：`fix/b2-narrative-429-retryable`；基线：`ded0cbe43986ecd2782cc14efe4c4ef211b7c89c`。未提交 Git。

## 目标与完成条件

只修复“明确拒绝却被当成结果未知”的恢复判定。验收条件：429 用尽后费用预留归零、整理项可恢复，后续运行实际经过同一传输入口重新发送；真正结果未知不重放；判断阶段的有界重试、额度、计费与取消语义保持不变。

## 根因与处理核对

1. `general_task_service._packet_plain_429` 仅将无 `usage/choices/id`、具有已知限流错误类别的 429 纳入自动重试。`_call_packet_v2_json` 首次发送后最多再重试 3 次；每次有独立 reservation/audit，拒绝按 `settle_packet_attempt(outcome='rejected')` 结算为 0，退避前释放共享槽位。
2. 传输 observer 保留真实事实：HTTP 已发送，因此 `request_sent=True`；同时记录 `settlement='rejected'`。旧 `narrative_dispatch_state` 遇到任意 `sent=True` 就提前返回 `sent_unknown`，完全忽略明确拒绝和零费用结算。
3. `packet_narrative_runtime.prepare` 捕获异常后调用 `mark_narrative_not_sent`；旧判定使它返回 False，随后封存 `narrative_attempt_outcome_unknown`。依赖该整理结果的检查项因此成为 `material_preparation_incomplete`。
4. 修改前离线复现中，标准 429 用尽和不带标准错误类别的单次网关 429 均失败于同一断言：预期 `not_sent`，实际 `sent_unknown`。日志见 [baseline-tests.log](baseline-tests.log)。这验证了代码因果链；未读取 MC00111 / MC00040 的业务库或原始网关响应体，不能仅由“一条 429 审计”断言实际响应体类别。

判断阶段走同一个 `_call_packet_v2_json`，其重试和零费用结算已经正确。`per_check_packet_service._execute_v2_page` 的普通传输异常保存为 `packet_transport_or_processing_failed`；本次不改变判断页恢复策略，也不自动重放已失败页面。新增测试证明 4 次拒绝结束后，新调用仍可发送并成功结算。

## 改动

生产代码仅改 [workflow_v2_iteration_store.py](../../backend/app/services/workflow_v2_iteration_store.py) 的 `narrative_dispatch_state`：

- 保留 `sent=True` 的真实 HTTP 发送记录。
- 对已经发送的每个 attempt，必须同时具有 `settlement='rejected'` 和对应费用记录 `state='settled', actual=0`，才允许返回 `not_sent`。
- 缺少费用记录、仍有预留、未知结算、非零用量、已观察到交付，或任何一次发送尚未明确拒绝，仍返回 `sent_unknown`。
- 沿用现有 `mark_narrative_not_sent` 和 `reclaim_narrative_item`；无需新状态、新执行器或数据库结构变更。

测试改动位于 `backend/tests/unit/test_packet_narrative_pg.py` 与 `backend/tests/unit/test_packet_v2_transport_pg.py`。

## 验证结果

| 场景 | 实测结果（HTTP 全部为进程内桩） |
| --- | --- |
| 普通 429 连续拒绝 | 恰好 4 次发送，全部费用结算为 0；整理项 `narrative_not_sent`、无封存失败结果 |
| 全部检查依赖失败整理项 | 本次 0/9 项完成；后续运行重新发送，attempt 从 1 到 2，完成 9/9 项 |
| 非标准错误体的网关 429 | 不扩展自动重试白名单，单次拒绝后仍可在后续运行重新发送 |
| 限流重试之间取消 | 不继续发送，整理项保留可恢复状态；后续运行可完成 |
| 发送后 ReadTimeout / HTTP 503 | 仅发送 1 次，费用保持 unknown，后续运行不重发该段 |
| 带 usage 的 429 | 不自动重试，仍按结果未知保护，不重放 |
| 拒绝事件与费用证据不完整或矛盾 | 保持 `sent_unknown`；单凭零费用不能推翻未知发送或已观察到的交付 |
| 判断阶段 429 用尽 | 4 次发送、4 条审计、无未知或在途费用；后续新调用仅发送 1 次并成功 |

从本工作区根目录执行，使用主工作区已有 Python 环境；测试代码和应用导入均来自本工作区：

```bash
export PYTHONPATH="$PWD/backend"
export PYTHONPYCACHEPREFIX=/tmp/r5-pycache
R5_PYTHON=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python

TEST_ISOLATION_REPORT_DIR="$PWD/tasks/b2-429/isolation-focused" "$R5_PYTHON" -m unittest \
  tests.unit.test_packet_narrative_pg.NarrativeDispatchEvidenceTests \
  tests.unit.test_packet_narrative_pg.NarrativePG.test_transport_fee_evidence_controls_cross_run_resume \
  tests.unit.test_packet_v2_transport_pg.PacketV2TransportPG.test_judgment_429_exhaustion_is_rejected_and_next_call_can_send \
  -v > tasks/b2-429/focused-tests.log 2>&1

TEST_ISOLATION_REPORT_DIR="$PWD/tasks/b2-429/isolation-regression" "$R5_PYTHON" -m unittest \
  tests.unit.test_packet_v2 tests.unit.test_packet_v2_pg \
  tests.unit.test_packet_v2_fixes tests.unit.test_packet_v2_capacity \
  tests.unit.test_packet_v2_gate_contract tests.unit.test_packet_v2_transport_pg \
  tests.unit.test_packet_narrative tests.unit.test_packet_narrative_policy \
  tests.unit.test_packet_narrative_pg tests.unit.test_b2_fix11 \
  -v > tasks/b2-429/regression-tests.log 2>&1

git diff --check
```

- 修改前复现：2 个测试，整理测试中 2 个 429 子场景失败；判断传输测试通过。
- 相关回归：**140 tests / 106.451s / OK**，见 [regression-tests.log](regression-tests.log)。
- 最终聚焦测试（包含后来补充的整份 0/9 → 9/9 断言）：**4 tests / 11.608s / OK**，见 [focused-tests.log](focused-tests.log)。两组存在重叠，不算作 144 个不同测试。
- `git diff --check`：通过。
- 三组隔离日志的 `nonlocal-attempts.log` 均为 0 行，`database-connections.log` 唯一库名均为 `pharmacy_review_test`。PG 用例使用独立临时 schema 和合成资料；未调用模型、未写业务库、未重启业务服务、未打印密钥。

## 范围与边界

- **Now：** 修复新发生的拒绝结算后的整理恢复判定，覆盖整理与判断传输回归。
- **Later：** 历史已经封存为 `narrative_attempt_outcome_unknown` 的 `result_json` 本次未清理，也没有增加自动改写逻辑。现有缓存读取会直接复用这类封存结果，因此本补丁不能声称已解除 MC00111 / MC00040 的既有封存阻塞；历史恢复须另行核对记录与拒绝证据。
- **Not needed：** 不延长退避、不增加重试次数、不扩大普通 429 自动重试白名单。原有 `Retry-After` 优先、2/4/8 秒加抖动、单次最多 30 秒的退避保持不变；本次问题来自状态判定，不来自退避长度。

R5_READY
