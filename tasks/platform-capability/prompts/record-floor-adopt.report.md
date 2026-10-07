READY — 病历底线最小修复完成；平台验收全过、仓库根全量零失败/错误，两测试库已删除。

## 目标与范围

通用底线采用宿主病历报告合同的逐问题核对结果，不重复匹配报告正文；已核对的指南不得因病历事实 partial 被误报为未返回，台账状态不得成为问题判断。完成条件：s4 真实结构的合成正文回归通过、登记后的平台离线验收全过、仓库根全量零失败/错误、两个指定测试库删除。

worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recordfloor`；分支：`fix/record-floor-adopt`；起始 HEAD：`b31e41b470601ad5c40f17f640e7355dcf45f3d2`。起始只有用户已有的 `?? .codex-out/`，未改动该目录。

## 真实证据与根因

业务库仅只读连接，每次连接首先执行 `SET default_transaction_read_only=on`，首轮 `SHOW default_transaction_read_only` 返回 `on`。仅 SELECT 指定运行及版本，不复制临床正文到测试或报告。

- skill：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`；精确版本：`f0f88c90-baaa-42c7-84ad-582da74d57c4`。
- 运行：`1047c669-2f3e-438d-9903-e33488a36393`，status=success；版本 runtime_mode=deep_agent、execution_protocol=tool_runtime_v1、record_reading_contract=skill_loop_v1。
- 1 条 issue：record_evidence_status=partial、basis_status=source_verified；关联 4 条 verified facts。basis_refs 有 2 条：`src1-cc5a37e90785` / `src2-cc5a37e90785`，均为《抗菌药物临床应用指导原则（2015年版）》第 9 页，excerpt 长度分别为 403 / 400 字符，origin_run_id 均为该运行。
- 原 floor 共 3 条 findings：issue 被赋予 citation_rejected，原因是“引用的资料、页码或原文未在本次运行真实返回，需人工核实。”；另外两条 conclusion 为 partial_checked、derived_from=patient_record_ledger，均有 citation_rejected / basis_missing。
- 台账共 8 行，保存后的 verdict 均为 not_checked；两个 partial_checked floor 条目来自共同出口降级之前的台账状态。analysis_completion / ledger_status 均为 partial。

核实 #735/S1 的路径：`deep_agent_tool_runtime_service.py` 中 `patient_report_bound` 确实跳过了正文普通文本 floor。该报告随后设置 `patient_record_report_active`，函数最终仍调用 `submit_result`，进入 `common_result_exit_service._patient_floor`。因此，真实故障不是正文 matcher 又执行一次：原 `_patient_floor` 将 record_evidence_status!=verified 伪装成 rejected citation，交给 qualify_basis 后产生了误导的 citation_rejected；它还把台账状态加入 findings。早先报告的“跳过普通文本 floor”不等于“没有共同出口 floor”。

## 最小改动

仅修改 `common_result_exit_service.py` 的病历适配器：

1. issue 直接采用病历合同的 basis_status / record_evidence_status，保留已接受的 basis_refs 和 verified facts 对应的原文引用；不调用普通文本/结构化 matcher。
2. source_verified + verified → 已核对依据；source_verified + partial → 需人工，唯一对应事实缺口的原因是“病历事实部分未完整核对，需人工核实。”，指南引用继续保留。blocked/未核对事实采用“病历事实未通过原文核对”。
3. unverified → “指南依据未通过病历报告合同核对”；not_found → “本次未找到可核对的指南依据”。无指南依据的病历问题仍需人工，不用病历原文替代指南依据。
4. 台账保留现有事实/资料资格与完成性门槛、not_checked 降级、dimensions/coverage/analysis_completion 同步；只停止向 findings 插入台账状态条目，并区分事实未核对与指南未核对原因。
5. 普通 skill、表格、Default Agent 的分支与 matcher 均未修改；原病历报告合同、真实交付与跨身份校验也未修改。

新增 `test_record_floor_adopt.py` 7 项并登记到 `scripts/acceptance/offline_manifest.json` 的病历分组。合成结构复现 1 问题 / 4 verified facts / 2 第 9 页指南依据 / 8 台账行（2 partial_checked、6 not_checked），所有正文、身份与引用均为合成。覆盖已核对、事实 partial/blocked、指南 unverified/not_found、台账无伪问题、未完成状态、兄弟问题不可借用引用；patch 三个匹配入口为抛错，证明病历路径不重匹配。旧共同出口测试改为分别断言病历缺指南需人工、普通 skill 仍按既有 record/source 要求核验。

## 验证

| 检查 | 结果 | 日志 |
| --- | --- | --- |
| 修复前新模块复现 | 7 项，7 个失败记录（含 subTest），确认原错误原因和台账伪判断 | `/tmp/recordfloor-before.log` |
| 定向：新模块、共同出口、病历 skill input | 41 项通过，0 失败/错误，3.476 秒 | `/tmp/recordfloor-targeted.log` |
| 平台离线验收 | 427 项通过，0 失败/错误/跳过，51.955 秒 | `/tmp/recordfloor-acceptance.log` |
| 仓库根全量 | 13,181 项，0 失败/错误，114 项可选测试跳过，630.308 秒，进程退出码 0 | `/tmp/recordfloor-full.log` |
| 两测试库清理 | DROP 完成，pg_database 确认两库均不存在 | `/tmp/recordfloor-cleanup.log` |

平台命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordfloor_acc_test \
TEST_ISOLATION_REPORT_DIR=/tmp/recordfloor-acc-isolation \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

仓库根全量命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordfloor_full_test \
TEST_ISOLATION_REPORT_DIR=/tmp/recordfloor-full-isolation \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recordfloor/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

平台连接审计只包含 `recordfloor_acc_test`，全量连接审计只包含 `recordfloor_full_test`；两者 nonlocal-attempts.log 均为 0 行。全量测试涵盖本次新模块和共同出口修改，未将跳过算作通过。

测试进程退出后，经维护库 `postgres` 确认两库活动连接均为 0，分别执行 `DROP DATABASE recordfloor_acc_test`、`DROP DATABASE recordfloor_full_test`，随后查询 pg_database 返回空列表；未强制终止任何连接或写入业务库。

收尾 `git diff --check` 通过；HEAD 和分支与起始一致，未 staging。生产文件、两份测试文件及验收 manifest 在全量前后 SHA-256 一致：

| 文件 | SHA-256 |
| --- | --- |
| `backend/app/services/common_result_exit_service.py` | `770d209e9276e7109020171c595793121fb2de20486b2a30159f8f33ffb7ca3b` |
| `backend/tests/unit/test_common_result_exit.py` | `3d49e3cc05453b274e0b3b576f244c8a351ec46a79377495db39f4657da2f0c4` |
| `backend/tests/unit/test_record_floor_adopt.py` | `85290cdd382aa45aa0c2fb16ea8370d58181341639ca3049f508747a5db17409` |
| `scripts/acceptance/offline_manifest.json` | `35e575f0242796733fa8b1120e1565d5cbdaef06f7b737fbc1950331659041fc` |

Now：上述最小修复、回归、验收、全量和测试库清理。Later：由后续授权部署后复核新业务运行；本轮不改写历史报告。Not needed：新 matcher、模型裁判、新服务、模型/skill 配置变更。

本轮未调用真实模型、未重启业务服务、未写业务库、未读取/打印 `.env`、未使用或配置 MiniMax、未 commit/push。测试 bootstrap 使用隔离临时存储、私有测试 Redis 和指定测试 PostgreSQL。
