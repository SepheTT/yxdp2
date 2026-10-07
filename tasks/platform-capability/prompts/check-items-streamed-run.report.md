# 病历合并第 3 步：Studio 流式运行修复

状态：**READY**（修复与指定离线/全量验收完成；真实 s1/s4 未复跑）。分支 `fix/check-items-streamed-run`，基线/HEAD `d5e8b5b7b6b2259ea457d1ae7091bf7a77a0b56d`。

## 目标与完成条件

修复显式 `bound_document_items_v1` / `check_items/v1` 版本在 Studio `preview-stream` 收尾失败的问题。流式、非流式使用已有逐项累计器与共同封存出口；缺项由宿主补成未检查；致命错误不得被第二次结果提交/成功合同校验掩盖，原错误、阶段和 steps 必须能持久化并从 Studio 详情读回。

验收条件：真实入口的合成端到端回归通过；新测试登记平台离线清单；指定平台验收无失败、错误、跳过；仓库根全量无失败、错误；结束 DROP 两个测试库。不调用真实模型、不重启服务、不写业务库、不改业务 skill/旧版本、不 commit/push；不读取或打印 `.env`，不使用/配置被禁模型。

## 现场证据与因果链

业务库直接 psycopg 只读连接，第一条 SQL 为 `SET default_transaction_read_only=on`，`SHOW` 确認 on。只查询技能配置摘要、指定运行元数据及模型审计计数，未导出患者正文。

精确测试版本 `12386343-7409-4987-8f2a-68ae6bec43d2`，skill `2b37e769-dfcf-42e3-8e2c-32dddb510e1c`：`deep_agent/tool_runtime_v1`，marker/schema 对齐，保留 material_plan；检查键为 selection/duration/first_dose_timing/pediatric_dose。

| 真实运行 | 状态/错误 | 模型调用 / completion tokens |
|---|---|---|
| s1 `0db5eee8-0630-403d-bd87-9cef4719e250` | failed / execution / check_items_host_submission_required | 2 / 130 |
| s4 `bcd74b15-86b5-45d0-a208-837869a1a525` | failed / execution / check_items_host_submission_required | 3 / 300 |

两次运行 trace 只剩 evidence_floor/result_submission，没有 steps。只读日志 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage/dev-processes/backend.err.log` 确认异常在 `_finish_streamed_execution` 的 `submit_result`，即执行器返回之后；外层再次进入 public run-stream error。

根因不是缺少累计器：`deep_agent_tool_runtime_service.run_tool_runtime_agent` 已创建并绑定 `TableRowAccumulator`，在 `close_table` 和最后的共同出口传入 `item_accumulator`。累计、局部资格核验、补缺和封印本来都在运行器内完成。

真正不一致的是封印绑定的输入：`general_task_service._execute_deep_agent` 对新合同使用完整冻结 `general_runs.inputs_json`；流式包装层第二次提交用 `None`，同步/后台包装层用展示文本。`common_result_exit_service.submit_result` 必须验原输入，因 input_hash 不同而把已有宿主封印拒绝为 `check_items_host_submission_required`。没有取消验原输入或绕过累计器。

合成复现还确认三处错误保留缺陷：流式异常写回硬编码 execution；验封异常没有携带已返回结果的 steps；运行器直接返回 failed 时仍执行成功输出合同校验，原错误会变成 `authoring_result_contract_invalid`。同步失败结果没有同步保存 agent_trace_json，异常路径封印的空字符串与数据库 NULL 输出也不一致。均在当前收尾链内修复。

真实两次运行的既有 trace 已被覆盖，无法据此恢复其原始逐项内容或 clinical completion；不声称知道真实模型当时的检查结论。

## 最小修复

- `common_result_exit_service.submission_input`：仅对新 marker（含冻结 `_material_plan_snapshot`）从当前 run 读取完整冻结 inputs_json；旧版本沿用原输入口径。无效 item 封印继续拒绝，异常附带原 trace。致命失败只封存错误审计，不生成有效病历检查报告。
- `skill_run_service`：流式包装层按同一冻结输入验封；异常保留 error_stage 和 partial_trace/已返回 steps；失败写回重新封印，保留 deep_agent 与错误阶段；直接返回 failed 的流式结束包为 error。
- `general_task_service`：同步和后台包装层同一输入验封；失败结果保留 error/error_stage/steps，显式新合同的 failed 不再套成功输出合同；同步失败同时写 agent_trace_json。后台异常在执行连接关闭之后，使用已有独立错误写回连接封存，不复用关闭连接。
- `backend/tests/unit/test_check_items_streamed_run.py`：新增 15 项合成端到端用例；登记 `scripts/acceptance/offline_manifest.json` 的“病历逐项合同与唯一依据出口”。

没有改检查项声明、证据资格标准、病历读取器、模型政策、前端或导出格式；没有新服务/新平台协议。本任务是已授权的现有运行链修复，不创建或接线业务 skill。

## 合成回归与验收

新测试用本机隔离 PostgreSQL、合成病历、真实保存版本 API、真实 `_execute_deep_agent` / 工具循环 / 累计器 / 封存 / 数据库写回。仅 mock 模型输出和 medication 导航对象；模型远程调用显式禁止。入口为：POST preview-stream、create_general_task → `_run_task`、`run_skill_sync`。各入口覆盖：

1. 两个检查项全部逐项交付，宿主 complete，输出与运行器结果一致。
2. 少交一项，宿主补 not_checked，model_submitted=1 / host_missing=1，partial。
3. 已接受项后注入合成 ItemIdentityError：failed，原 code/stage/steps 与 accepted_items 审计保留，无有效 output_object。真实 PG 身份作废路径由原 `test_check_items_contract` 回归覆盖。
4. 返回结果的 seal 被破坏：必须失败，仍保留 steps，不能靠跳过验封成功。
5. 执行器直接返回失败结果：原 final gate error/stage/steps 保留，不能被成功合同校验改写。

每项还核对 agent_trace_json、trace_json、持久化输入绑定封印，以及 GET Studio preview 的读回值。旧病历合同、取消/断连、普通流式及共同出口由相关旧测试覆盖。

定向回归最终执行 **111 项，失败 0，错误 0，跳过 0，15.859 秒，exit 0**（包含新 15 项）。日志 `/tmp/step3stream-targeted.log`。开发期间曾误列不存在的 `test_general_task_service` 模块，已移除该错误测试标签并完整重跑；未把该次加载错误当通过。

修复前日志 `/tmp/step3stream-before.log` 保留三入口 input_hash 不一致的复现；补充负例修复前 `/tmp/step3stream-negative-before.log` 保留返回失败被成功合同校验覆盖及错误封印输出不一致。最终验收以冻结代码后的平台/全量结果为准。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/stream_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/stream_full_test \
PYTHONPATH=backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

平台验收：**589 项，失败 0，错误 0，跳过 0，80.256 秒，exit 0**，日志 `/tmp/step3stream-platform.log`。

仓库根全量：**13,343 项，失败 0，错误 0，跳过 114，611.817 秒，exit 0**，日志 `/tmp/step3stream-full.log`。跳过不计作通过，均为既有条件：仓库外真实病历/历史模型证据缺失、显式 opt-in 集成用例、退役路径、OS 进程元数据、Docker/Node 条件等；114 条具体原因保留在日志。新 15 项全部执行，无跳过。

隔离测试环境在应用导入前启用 test mode，屏蔽 `.env` 加载、远程网络、业务 PostgreSQL/Redis/Qdrant，储存使用临时目录。

## 收尾与边界

代码/测试/清单五个文件 SHA256 冻结于 `/tmp/step3stream-tested-hashes.json`，全量结束后逐一核对，**无漂移**。`git diff --check` 通过；分支/HEAD 未变化、暂存区为空；未 commit/push。原有 `.codex-out/` 未跟踪内容未动。

结束通过维护连接只对明确指定的两个测试库清理：pg_database 确认两库存在，pg_stat_activity 确认两库均无连接，再 DROP `stream_acc_test` / `stream_full_test`；随后 pg_database 查询结果为空。业务库未执行写入或 DROP。

交付文件：三份现有 service 的修复、一份新增回归、一份验收清单登记及本报告。未调用真实模型、未重启/部署运行服务、未修改业务 skill 或旧发布版本。READY 表示工程修复和指定离线验收完成，不表示真实两病历已重新检查成功。

Now：完成当前收尾修复与指定离线验收。Later：在另行授权加载测试服务代码后，以该测试版本真实复跑 s1/s4；真实临床内容及耗时改善不由合成回归证明。Not needed：修改旧发布版本、改模型、重算历史报告、新增基础设施或扩大临床 benchmark。
