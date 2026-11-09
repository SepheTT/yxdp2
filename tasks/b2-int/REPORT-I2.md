# I2：7 项整合回归修复

**I2_READY。7 项原始回归全部修复；29 个显式模块/类选择共 369 次测试执行通过，干净源码导出另有 38 项通过。真实模型请求 0。**

2026-11-10，工作区 `yxdp2-wt-b2-int`，分支 `b2/integration-20261110`，HEAD 仍为 `fec3f44ae4810662193d2f35c41f5cd888585ea9`。完成条件：点名 7 项恢复通过，指定桥接、汇合一、轻量问卷、I1 路由及 v2 运行回归通过；不扩展运行或模型策略。

## 根因与最小修复

| 根因 | 修复与原因 | 证明 |
|---|---|---|
| I1 漏迁 gate 辅助函数 | 在 `backend/tests/support/b2_gate.py` 补回 `admit_replacement`，以及该测试下一步使用的 `start_clock`。只读核对旧实现后迁入；测试不加载旧 CLI、私有产物或旧工作区。技术预览继续走当前 owner，重新冻结合同，保持原版本、输入与祖先费用池；模型入口和 HTTP 入口均设断言陷阱。 | 原点名 narrative PG 测试通过：新运行、当前合同、相同输入、旧页账和旧报告保留；续跑复用准备缓存。干净导出中同样通过。 |
| 路由测试的假连接不完整 | `test_missing_route_fails_closed` 原断言是 `PATIENT_RECORD_QWEN_NOT_REGISTERED`，实际意图是“路由缺失且没有可用种子模型时明确失败”。I1 必须先读路由，才能支持完整显式配置不依赖 27B 种子；旧夹具只 stub 了候选查询。补 `fetch_one=None`，并断言零 seed 写入；不改 I1 实现，也不调回旧查询顺序。 | 单测明确抛原错误；真实 PG 验证完整 35B 显式配置不依赖种子、缺失且无种子时失败且路由/配置版本不变、恢复种子后仅补缺失项。两处启动钩子、显式配置与冲突保护均通过。 |
| 旧问卷误入十题桥接投影 | `complete_question_form → question_project → project_bridge → effective_checkpoint_hash → core_answers`。旧 v1/v2 检查点没有十题 `core_rules`，无条件桥接投影因此返回 409 `bridge_checkpoint_invalid`。在 `authoring_form_service.question_project` 用 `is_light(state)` 限定桥接投影，恰好只接受 `authoring_questions/v3`。十题哈希和校验本身保持原样。 | v1/v2 完成通过，并用断言陷阱证明不调用桥接投影；旧响应不附带 `runtime_bridge`。v3 完成仍返回对应检查点的桥接投影；桥接、汇合一和 J2 测试全部通过。 |

修复前根因记录见 [ROOT-CAUSE.md](i2/ROOT-CAUSE.md)。I2 只修改 **1 个生产文件、6 个测试/测试辅助文件**；清单见 [source-files.txt](i2/source-files.txt)。`patient_record_models.py` 等 I1 生产改动本轮未再修改，平台代码没有新增业务规则或业务词。

## 7 项逐项闭合

下列测试先在本工作区原样复现，再修复、重跑。完整模块名、前后状态和耗时见 [seven-receipt.json](i2/seven-receipt.json)。

| 测试方法 | 修复前 | 修复后 |
|---|---|---|
| `test_gate_replacement_admission_uses_fresh_contract_same_input_and_original_pool` | `admit_replacement` 缺失，ERROR | PASS |
| `test_missing_route_fails_closed` | 假连接缺 `execute`，ERROR | PASS，原明确失败语义成立 |
| `test_checkpoint_retries_title_change_and_immutable_history` | 桥接检查点 409 | PASS，幂等、改名和不可变历史保持 |
| `test_manual_full_roundtrip_zero_model_and_zero_business_records` | 桥接检查点 409 | PASS，桥接未调用、零业务运行记录 |
| `test_source_acl_revocation_redacts_completed_history_and_retry_cannot_revive_it` | 桥接检查点 409 | PASS，撤权后历史脱敏且重试不复活 |
| `test_two_full_synthetic_case_manifests_fit_storage_without_the_old_cap` | 桥接检查点 409 | PASS，两份完整 v1 合成案例与容量断言通过 |
| `test_t28_two_full_synthetic_packages_real_roundtrip_and_revision` | 桥接检查点 409 | PASS，两份完整 v2 包、修订、回读与 ACL 断言通过 |

## 验证结果

| 证据 | 结果 |
|---|---|
| [reproduce.log](i2/reproduce.log) | 7 项，166.522 秒，5 failures + 2 errors；与提供日志一致。 |
| [fixed-seven.log](i2/fixed-seven.log) | 同 7 项，511.202 秒，OK。通过轮走完原先提前失败之后的完整案例、修订和回读步骤，耗时不能与提前退出轮直接作性能比较。 |
| [targeted-tests.log](i2/targeted-tests.log) / [选择清单](i2/targeted-modules.txt) | 29 个显式模块/类选择，369 次执行，852.695 秒，OK，无跳过。含 unittest 重复加载的 15 次桥接 PG 测试；去重为 354 个测试 ID。 |
| [clean-tests.log](i2/clean-tests.log) / [clean-receipt.json](i2/clean-receipt.json) | 38 项，22.369 秒，OK。仅导出 HEAD 跟踪文件，再覆盖 I1 与 I2 显式源码清单；无 `.git`、真实 `.env` 或旧 gate 目录。导出覆盖文件 SHA 与最终工作区逐项一致。 |
| [verification.json](i2/verification.json) | 源码、Git、隔离日志检查通过；其他初始文件未被本轮改写，暂存区为空，HEAD/分支未变。`git diff --check` 通过。 |

定向执行覆盖：

| 范围 | 通过次数 |
|---|---:|
| `test_authoring_runtime_bridge*`、`test_authoring_bridge_f5` | 54 |
| `test_b2_junction1*` | 8 |
| `test_authoring_light*` | 35 |
| J2 准备、普通成员链路与配置 | 24 |
| I1 路由、结构单测与检查器路由 | 50 |
| v2 合同、容量、PG 运行、运输、叙述准备、gate 策略 | 135 |
| 旧 v1/v2 问卷与分组，含两个完整 PG 模块 | 63 |

复跑使用现有后端 Python：`python tasks/b2-int/i2/run-targeted.py`；干净导出复核：`python tasks/b2-int/i2/run-clean.py`。脚本只运行显式选择，不使用后端全量 discover。

全部写入限定于 I2 专用的 `b2_i2_test`、`b2_i2_regression_test`、`b2_i2_clean_test` 和私有 schema/临时存储；四组隔离日志的非本机连接尝试均为 0。模型入口使用替身或断言陷阱，运输测试替换 HTTP。未写业务库，未操作正式 API、启停现有服务，未修改 sol D 的 `tasks/b2-accept/` 或停止其进程；未打印密钥、未使用禁用模型、未 git add/commit。

Now：本轮 7 项回归与指定非模型测试已闭合，`tasks/b2-int/files.txt` 已追加本轮源码、报告和证据。Later：Claude 的后端全量测试及 sol D 的隔离验收。Not needed：业务库修复、服务或基础设施调整、模型策略变更、问卷迁移和桥接协议扩展。本结论仅签收 I2 非模型回归。

verdict: I2_READY
