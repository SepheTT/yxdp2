代码已新增“用药医嘱（不含按天展开）”来源选项，只选择 MEDICATION。
隔离测试证明原有四类来源、旧版冻结内容和旧结果读回保持不变；旧草稿因目录 hash 变化需要重新确认。
指定相关测试 131 条执行记录全部通过，前端等 206 条检查全部通过，但最终全量门禁有 1 项未关闭的后端失败，因此本轮 NOT_READY。

## 范围与基线

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppibase`；分支：`feat/ppi-base-order-unit`。
- 依据：`PLAN-ppi-base-order.md` 第六节步骤 1、确定性检查，以及本轮明确授权；名称以本轮用户选择为准。
- 开工执行 `git fetch origin`（exit 0）及 `git rebase origin/main`（exit 0，输出已是最新）。rebase 同时报告无法创建 `REBASE_HEAD.lock` / `AUTO_MERGE.lock` 的权限错误；未绕过权限。fetch 后亲自确认 HEAD 与 origin/main 均为 `2f153de73e332aa508803062ec47e2f40a3fc5b5`，无需实际重放提交，无冲突。
- 全部测试对应上述提交加本轮未提交 diff。测试期间共享 origin/main 推进至 `ab1a6a9b0b007a1629c6380e84e758c27fc82fb6`（#1371，仅六个前端测试文件及报告，不涉及本轮目标文件）；本轮结果不冒充该新提交的验证。
- 仅改两个生产文件、三个对应测试及本报告。未操作真实草稿/技能版本/运行记录，未连接业务库或两台测试机，未调用真实模型，未重启业务服务，未 commit/push/merge。测试夹具的生成、重开、发布标记及结果写入只发生在自建独立测试库、私有 schema 中。

## Diff 摘要

| 文件 | 改动与原因 |
| --- | --- |
| `backend/app/assets/record_source_description.json` | 在 `source_labels` 为 MEDICATION 登记用户所选名称；原 `drug_name` 名称不动。 |
| `backend/app/services/patient_record_snapshots.py` | `authoring_bridge_sources()` 原聚合完成后，为额外登记名称的精确类型投影单类型来源。要求该类型唯一对应现有 `structured_row` 且有 `name_field`，其余字段从原聚合目录继承；无业务分支、数据查询或写入。生产 diff 共新增 10 行。 |
| `backend/tests/unit/test_b2_junction1.py` | 新增三项：新选项与原目录逐字段比较；非用药结构化假数据投影；未知/正文类型不得冒充单类型结构来源。 |
| `backend/tests/unit/test_authoring_runtime_bridge_pg.py` | 新增两项：名称证明→预览→编译/冻结/读回；真实目录变化下旧确认失效、发布旧版重开与保存结果读回。 |
| `backend/tests/unit/test_b2_junction1_pg.py` | 将既有 J1 夹具的背景明确为原四类，保持原验收范围；不因新增可选子集而重复声明用药背景。 |

新来源实际字段为 `id=MEDICATION`、`data_types=[MEDICATION]`、`name_field=drug_name`、`object_unit=source_row`、`unit_label=原始记录`、`target_supported=true`，名称为“用药医嘱（不含按天展开）”。

原 `drug_name / 用药记录 / [MEDICATION,V_MEDICATION]`、`item_name / [LAB_ITEM]`、`treatment_name / [TREATMENT,V_TREATMENT]`、`CASE_INFO` 及正文范围均逐字段保持原值。未改前端、BridgeTarget、编译器或运行器。已现场核对 `load_capabilities()`、`source_map()`、编译器及 `BridgeGeneratePanel.tsx`：它们直接消费目录，无须增添字段或组件。

通用性：新增代码只读来源元数据。假数据仅含 `CHARGE / V_CHARGE`、`fee_title`，同样能保留聚合来源并投影精确类型；真实检验类别不变。本机来源资产没有收费类型，此假数据不代表已支持真实收费来源。

## capabilities_hash 与旧内容：测试证明

| 对象 | 已验证的影响 |
| --- | --- |
| 已有草稿确认 | 在相同运行配置下，只增加新目录项，hash 就改变。旧确认原值保留；bridge 读回为 `confirmation_current=false`、`stale_reason=bridge_source_changed`，prepare 返回 409。显式重确认新 hash 后可 prepare，原 `drug_name` 仍冻结为 MEDICATION+V_MEDICATION，不会自动换来源。 |
| 已发布旧版 | 目录变化前后，版本原始数据库行与 `project_baseline_snapshot()` 结果均相同；仍使用自身冻结的混合类型合同。没有迁移或重编译历史版本。 |
| 已发布旧版重开 | 正规 `reopen_version_form()` 成功，作者问题输入与精确旧版本锚点保留。按已有行为派生可编辑草稿，当前 checkpoint 为空，须重新完成确认；不是沿用旧 checkpoint。既有未发布版本重开回归也通过。 |
| 旧结果回读 | 目录变化后，保存版本试跑详情接口仍返回原 `output_object` 和原 `skill_version_id`。另有 J1 的完整合成报告持久化/详情回读及背景交付回归通过。 |
| 新来源完整链路 | 两条同名基础医嘱（长期、临时各一）仍是两个对象；两条展开记录仅作背景。仅展开行出现的名称被名称证明拒绝。预览为 2 对象/4 项/2 背景；编译冻结并经版本 baseline 读回后 selections 恰为 `[MEDICATION]`，背景仍声明 `[CASE_INFO]` 与 `[MEDICATION,V_MEDICATION]`、mode=all。 |

上述均为隔离夹具验证，未重开、生成或读取真实业务版本。本轮没有替任何已有技能切换来源；下一步仍须走创建流程明确选择新项并确认完整背景。

## 测试环境与命令

从工作区根运行，解释器使用主仓 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`，带 `PYTHONPATH="$PWD/backend"`、`PYTHONDONTWRITEBYTECODE=1`。开跑前 `find_spec('app.services.patient_record_snapshots').origin` 断言指向本工作区文件；Bridge PG 的 setUp 也断言 `app.__file__` 位于本工作区，最终全部通过，未误加载主仓代码。

相关测试复用 `scripts/dev/suite_runner.py` 的 `run_backend()`，两组运行上述相关模块；每组自建 `yxdp2_suite_*_test`，test_env 强制测试 DSN、私有 Redis、临时存储及模型 mock。最终全量四组及隔离组的连接审计仅出现各自测试库，`cleanup_errors=[]`。为离线前端检查临时链接主仓已有的两份 node_modules，检查结束已精确移除这两个链接，未安装依赖或修改锁文件。

最终命令：

    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD/backend" PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python scripts/dev/test-affected.sh origin/main --report-dir /tmp/ppi-base-order-code-affected

## 单测、相关测试结果

以下为修正后最终全量收据中的结果，共 131 条通过记录、109 个唯一用例 ID；运行器保留了既有的导入重复用例。

| 测试模块 | 结果 |
| --- | --- |
| `test_b2_junction1` | 8 passed |
| `test_b2_junction1_pg` | 3 passed |
| `test_authoring_runtime_bridge` | 14 passed |
| `test_authoring_runtime_bridge_pg` | 44 passed（22 个用例执行两次） |
| `test_authoring_bridge_f5` | 13 passed |
| `test_b6b_background` | 14 passed |
| `test_b6b_background_pg` | 2 passed |
| `test_b6b_background_grouping` | 15 passed |
| `test_packet_v2_pg` | 18 passed |

开发期失败如实保留：首次 focused 为 29 passed/1 error，新增测试误将整数发布标记赋 boolean；首次 related 为 129 passed/2 errors，同一个新增用例重复执行时误要求发布版派生草稿保留当前 checkpoint。均为新增测试夹具/断言错误，已按真实 schema 与重开合同修正；修正后迁移专项 1 passed，最终上述 131 条全部 passed。原始记录分别在 `/tmp/ppi-base-order-code-focused/summary.json`、`/tmp/ppi-base-order-code-related/summary.json`、`/tmp/ppi-base-order-code-migration/summary.json`。

## test-affected 最终结果与 main 对照

来源 JSON 被策略判为共享非 Python 运行资产，按既有规则退回全量：后端 1,287 个模块；前端叶命令、tsc、dist 共 206 条，未用 backend-only/dry-run。

- 后端有效项：**16,254 passed / 154 skipped / 1 failed**；隔离区另跑：2 passed / 1 error / 1 failed；缺失/异常收据问题为零。
- 前端、tsc、dist：**206/206 exit 0**。
- 整次耗时 **1,245.403 秒**，后端 914.714 秒；退出码 **1（FAIL）**。
- 汇总：`/private/tmp/ppi-base-order-code-affected/summary.json`；选测原因：同目录 `selection.json`；未修改隔离清单或添加豁免。

| 失败项 | main 精确提交 `2f153de73e332aa508803062ec47e2f40a3fc5b5` 对照与判定 |
| --- | --- |
| 有效区 `unit.test_patient_record_p2m2_fix2.Stream.test_transient_pool_timeout_does_not_end_stream` | 全量中第二次读取仍是 running/heartbeat，测试要求立刻 complete。main 独立副本原用例重复 **20 次全部通过**；该测试及 `patient_record_qa_store.py` 与 main 字节一致。`stream_states()` 的 1ms 等待允许继续发心跳，测试存在时序敏感点，但**尚未复现 main 原序失败，不能认定为主干已知失败或宣布根因关闭**。不在本轮许可修改范围，原失败保留并阻断本轮 verdict。 |
| 隔离区 `unit.test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` | main 独立副本同错：`SimpleNamespace` 缺 `parent_run_id`。确认既有失败。 |
| 隔离区 `unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` | main 独立副本同错：`services/batch_report_service.py:85` 未通过投影边界断言。确认既有失败。 |

main 对照使用该提交的 `git archive` 独立副本 `/tmp/ppi-base-order-main-2f153de7`，未动主仓或其他 worktree。四项隔离记录（含两项通过）的状态与错误逐项相同，证据：`/tmp/ppi-base-order-code-main-quarantine/comparison.json`。有效区失败的 main 20 次结果与源码指纹：`/tmp/ppi-base-order-code-main-stream/result.json`、`source-comparison.json`。这些对照测试的自建库也已回收。

## 交付边界

来源小改及针对性自证已完成；最终门禁尚未通过。交 Claude 审核上述有效区失败，并在后续授权步骤整合最新 main 后重新验收；本轮不扩展到问答流代码，也不靠重跑或豁免宣布通过。

回退仅需撤销本轮两个生产文件及三个测试文件的精确 diff，保留任务目录原有方案和证据；没有业务数据需要回退。本轮真实模型调用 0，业务自动结论率/稳定性/模型 token 为 N/A（未试跑）；会话计费额度工具未提供，未估算。

NOT_READY（相关功能测试通过，但 test-affected 全量有 1 项未关闭的有效区失败；未豁免，未宣称最新 main 已验证）
