# HIS 无事实绑定与就绪拦截补修

目标：原文读取消费者可在事实尚未发布时绑定；依赖分类/用药的消费者仍在绑定写入前拒绝。指定 6 项 PG 回归及原有就绪回归是完成条件。本沙箱不能连接本机 PG，因此 PG 完成条件尚未验证。

## 证据与规则选择

选择 **b，按实际材料依赖收窄拦截**，不能仅凭当前可读版本都有已发布事实，推断生产链路永远同步发布。

- HIS 查询：`backend/app/services/patient_record_snapshots.py:96` 使用只读、可重复读事务查询 HIS 主记录及其明细；查询本身不发布事实。
- 快照：`backend/app/services/patient_record_snapshots.py:366` 发布内容单元、解析成功状态和目录；`:394` 先提交快照，再于 `:398` 调度事实，`:400` 允许事实调度失败后延迟处理。因此有合法的“原文/目录就绪、事实尚未发布”窗口。
- 当前事实映射：`backend/app/services/patient_record_facts_storage.py:155` 对当前 HIS 映射执行确定性发布；`backend/app/services/patient_record_his_facts_publish.py:54` 发布代次并在 `:58` 切换版本指针。这是调度成功后的行为，不是快照可读的先决条件。
- 运行前刷新：`backend/app/services/patient_record_prerun_refresh.py:48` 新版本存在时拒绝新启动；`:51` 源不可达时允许沿用选中的旧版本。这个兜底只确定版本是否可沿用，不保证该消费者所需的事实已经就绪；依赖事实的运行仍必须过事实门禁。
- 原文资料问答：`backend/app/services/patient_record_chat.py:142` 的独立聊天上下文允许无事实代次，`:151` 显式保存空代次。本次未改该入口，不能用它证明所有检查运行都可以缺事实。
- 绑定技能的合法非事实路径：`backend/app/services/material_blocks/skill_input.py:145` 验证材料计划；`:177` 仅在用药账本模式枚举用药，其余材料按声明准备。`backend/app/services/material_blocks/registry.py:80` 的原文块仅依赖原文工具，不需要事实分类。故完整结构加显式原文计划可以合法运行，不应被一刀切拦截。
- 冻结声明真源：`backend/app/services/general_task_service.py:439` 已把材料计划、读取契约和输入结构写入运行快照。本次复用它，不查询可变的实时技能，不修改创建或发布链路。

| 消费者 | 结构/目录 | 已发布事实代次 |
| --- | --- | --- |
| 默认材料、分类材料、用药账本 | 需要 | 需要；分类块依赖见 `material_blocks/registry.py:55` |
| `bound_document_*` | 需要 | 需要；`tool_runtime/bound_document_input.py:105` 主动读取用药清单，不受表面计划省略用药块影响 |
| 明确且有效的 `skill_loop_v1` 原文计划 | 需要完整、一致的目录；`tool_runtime/bound_record_reader.py:40` 用冻结目录划分文书 | 不需要；按原文生成可核验回执 |
| 用药工具 | 需要 | 必须；`patient_record_medication_tool.py:34` 缺任一标识即拒绝，不会因原文运行获准而静默返回空药表 |
| 原文报告引用 | 用冻结上下文及原文定位核验 | 不需要；`patient_record_result_contract.py:199` 按实际交付回执及版本/解析/文档核验，不把事实代次当原文证据 |
| 独立聊天资料问答 | 保留既有目录处理 | 不需要；独立聊天上下文已有显式空代次行为 |

## 改动文件

- `backend/app/services/patient_record_run_context.py`：复用冻结材料声明和现有校验器判断事实依赖，保留目录一致性门禁，无事实原文运行保留结构并显式冻结空事实代次。
- `backend/tests/support/his_snapshot.py`：提供明确声明原文材料用途的运行夹具，不发布或伪造事实。
- `backend/tests/unit/test_his_prerun_refresh_pg.py`：2 项刷新/旧版本测试使用原文消费者，验证冻结结构及空事实代次。
- `backend/tests/unit/test_his_snapshot_runtime_pg.py`：4 项原文读取/回执/问答测试使用原文消费者，用药测试继续使用原事实要求。
- `backend/tests/unit/test_record_processing_nul_readiness.py`：为原有拒绝测试补运行声明查询的离线模拟，保留原拒绝断言。
- `backend/tests/unit/test_record_run_fact_requirements.py`：覆盖原文放行、默认/分类/用药拒绝、缺失/无效声明拒绝、目录一致性、已有发布代次、工具调用拒绝，以及真实适配器在空代次下先交导航再按需读取原文。
- `scripts/acceptance/offline_manifest.json`：新测试登记到“病历处理NUL清理、发布失败收尾与运行事实就绪”组。
- `tasks/skill-framework-v2/retire-inventory-2026-10-16.md`：追加本次删除的一刀切判断、替换的旧夹具和保留边界。
- 本报告：记录决策证据、实测结果与未完成验收。

## 实际测试

工作区没有 `backend/.venv`。使用主仓虚拟环境的解释器，但所有测试均从本工作区根目录以 `PYTHONPATH=backend:.` 运行。临时运行器 `/tmp/recordproc-safe-tests.py` 不执行会启动 Redis/建库的标准引导，阻止私密文件读取，隐藏断言操作数及异常正文；无服务模式禁止网络，PG 模式只允许本机测试数据库端口。它不替代完整离线验收。

聚焦回归命令：

```sh
PYTHONPATH=backend:. PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python /tmp/recordproc-safe-tests.py tests.unit.test_record_processing_nul_readiness tests.unit.test_record_run_fact_requirements
```

最终结果：19 执行、19 通过、0 失败、0 错误、0 跳过。

扩大相关无服务回归命令（排除 PG 测试类）：

```sh
PYTHONPATH=backend:. PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python /tmp/recordproc-safe-tests.py --unit-only tests.unit.test_record_processing_nul_readiness tests.unit.test_record_run_fact_requirements tests.unit.test_his_prerun_refresh tests.unit.test_his_snapshot_runtime tests.unit.test_his_snapshot_reading tests.unit.test_his_snapshot_facts tests.unit.test_his_snapshot_medications tests.unit.test_record_skill_input tests.unit.test_patient_record_tool_catalog tests.unit.test_bound_record_reader
```

最终结果：106 执行、106 通过、0 失败、0 错误、0 跳过。它包含上述 19 项，不应相加为独立用例总数。

指定 PG 命令：

```sh
PYTHONPATH=backend:. PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python /tmp/recordproc-safe-tests.py --pg tests.unit.test_his_prerun_refresh_pg.RefreshPG.test_changed_queues_once_no_half_finished_binding_and_old_run_frozen tests.unit.test_his_prerun_refresh_pg.RefreshPG.test_unreachable_source_falls_back_and_launch_still_binds_old tests.unit.test_his_snapshot_runtime_pg.RuntimePG.test_bound_section_continuations_complete_and_run_local_actual_send tests.unit.test_his_snapshot_runtime_pg.RuntimePG.test_receipt_security_live_authority_window_and_forged_locator tests.unit.test_his_snapshot_runtime_pg.RuntimePG.test_slim_unit_and_document_read_obey_budget_and_continue_without_loss tests.unit.test_his_snapshot_runtime_pg.RuntimePG.test_sourceqa_publication_to_pg_and_new_read_keeps_old_chat_and_report
```

- 指定 PG：0 项测试体执行、0 通过、0 断言失败，2 个测试类初始化错误（`OperationalError`，`backend/tests/unit/test_patient_record_api.py:44`）。单独测试本机 5432 TCP 连接返回 `PermissionError errno 1`。6 项须由可连接真实本机测试 PG 的环境补跑，不能声称恢复通过。
- `git diff --check`：通过。
- 修改的 6 个 Python 文件 AST 解析：6 通过；清单 JSON 可解析且包含新测试。

## 边界与未验证事项

Now：本次只修绑定依赖判定和对应夹具。已有事实刷新时仍使用当前结构匹配的已发布代次；旧运行冻结和回执权限复核不变。

Later：在可访问本机测试 PG 的环境补跑指定 6 项及完整验收，之后才能判断验收 READY。

Not needed：不补发真实病案事实、不改变导入/技能创建/发布、NUL/失败落库、前端和模型策略，不启动服务、不访问远端、不做任何 git 写操作。未读取真实病案或重验 Claude 提供的 8 份版本统计；本次规则依据代码调用链及离线合成测试。
