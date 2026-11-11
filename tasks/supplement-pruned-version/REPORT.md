# 正文旧版本检索数据已清理时禁止退回

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prunedver`  
分支：`fix/supplement-pruned-version`  
基线：`bd84e5571d8beb665b4c6fc2a36d8c372e6c806f`；开始时工作区干净。  
状态：修复及本机离线验证完成，`FIX_READY`；未提交，交由 Claude 提交。

## 目标与根因

已清理旧检索数据的正文版本，在列表中直接显示“这个版本的检索数据已清理，不能退回。”，不提供退回按钮；预览或执行退回时返回带同一文案的 JSON 409。保留上一版的正常退回能力，以及其他错误的原有分类。

本机核对的因果链与清理报告第 73–86 行一致：

1. 清理只移除检索数据，投影状态仍为 `superseded`，正文产物保留。旧列表仅判断投影状态与权限，因此仍给出 `can_rollback=true`。
2. 预览调用 `_verify_three_way_v3` 时，缺数据触发 `CanonicalIngestError(code=three_way_mismatch)`；该异常直接继承 `Exception`，不在原来的 `(ValueError, OSError, RuntimeError)` 捕获范围内。API 只转换 `SupplementError`，最终为 500。
3. 执行退回会先重新预览，也会受到上述漏洞影响。真正执行阶段原本已捕获 `CanonicalIngestError`，但返回的是技术错误字符串，没有约定的中文提示。
4. 前端已有隐藏退回按钮和显示 `blocked_reason` 的逻辑，但原因藏在折叠的“查看改动”中；API 错误解析器只读取 `detail.message`，不会把 `blocked_reason` 自动显示为错误提示。

## 改法与范围

- 列表仅对非当前、状态为 `superseded` / `verified` 的版本增加一次批量 PG 查询：按 `source_scope='kb'`、`doc_id`、目标 `projection_id` 集合读取尚有行的版本。复用 `pg_fts.py` 已有的文档范围索引，不增加索引，不逐版本访问 Qdrant。没有检索行则禁止退回；只有当前版本时不增加查询。
- 预览和执行阶段只把已核实的 `three_way_mismatch`、`rollback_target_unavailable` 转成约定文案的 `SupplementError` 409。`blocked_reason` 与前端实际读取的 `message` 同时提供；沿用原有 `supplement_rollback_unavailable` 代码。
- 其他预览阶段的 `CanonicalIngestError` 继续原样抛出；执行阶段其他错误继续保留原有 409 与原错误详情。没有将服务不可用、并发冲突或其他一致性错误误写为“已清理”。
- 前端仅将已有原因文字移到折叠区外，沿用现有样式和按钮条件。
- 列表判断只说明 PG 是否还保留检索行；能否真正退回仍由原有完整校验决定，没有放宽校验或修改清理策略。

## 改动文件

| 文件 | 改动 |
|---|---|
| `backend/app/services/text_supplement_service.py` | 批量检查旧版本检索行；预览、执行退回转换缺数据异常；提供用户文案 |
| `backend/tests/unit/test_text_supplement_pruned_version.py` | 新增 9 项 API / PostgreSQL 回归测试 |
| `backend/tests/unit/test_document_retrieval_boundary.py` | 登记并约束新增的资料范围只读存在性查询；不允许读取正文或检索排序 |
| `frontend/src/components/library/text-supplement/BodyVersionsDialog.tsx` | 不能退回原因在列表直接可见 |
| `frontend/src/components/library/text-supplement/TextSupplementEditor.dom.test.tsx` | 增加已清理版本的可见原因、无按钮及保留版本按钮回归 |
| `tasks/supplement-pruned-version/REPORT.md` | 本报告 |

## 验证

新增后端测试覆盖：预览缺数据返回 JSON 409；执行前重新预览发现数据缺失即阻断；预览后数据才缺失时执行返回 JSON 409 且不写成功审计；两个缺数据错误代码；其他错误保持原有身份/详情；正常预览及执行仍成功；列表一次查询覆盖旧版本；排除其他资料及其他来源范围的干扰行；当前版本和只读权限不变。

SQL 测试在 runner 自建的 `yxdp2_suite_*_test` 数据库内使用临时表，未访问业务数据。首轮针对性运行 9/9 通过；最终代码的针对性测试加检索边界和 Node 依赖复核 19/19 通过，结果见 `/Users/ryan/.yxdp2/logs/tests/supplement-pruned-version-closure/summary.json`。

前端 DOM 离线脚本退出码 0，新增回归通过，日志：`/Users/ryan/.yxdp2/logs/tests/supplement-pruned-version-dom-verified.log`。实际 `api.ts` 的两个请求函数另用合成 409 响应验证，预览和执行的 `ApiRequestError.message` 均为完整中文文案，2/2 通过。`tsc --noEmit --incremental false` 单独执行退出码 0，日志：`/Users/ryan/.yxdp2/logs/tests/supplement-pruned-version-tsc.log`。

最终选测命令：

    scripts/dev/test-affected.sh --report-dir /Users/ryan/.yxdp2/logs/tests/supplement-pruned-version-verified --timeout 1800

选测范围为 1042 个后端模块、41 条前端离线命令及 `tsc --noEmit --incremental false`。最终脚本退出码 0，原始摘要：

    后端有效项：{'passed': 14219, 'skipped': 119}；隔离项单独执行：{'error': 1, 'passed': 2, 'failed': 1}；前端失败 0；耗时 670.376 秒；PASS；/Users/ryan/.yxdp2/logs/tests/supplement-pruned-version-verified/summary.json

41 条前端离线命令和 TypeScript 检查共 42 项，退出码全部为 0。后端未出现非隔离项失败，runner 的 `problems` 和 `cleanup_errors` 均为空；119 项跳过不是通过，本次新增的 9 项没有跳过。隔离项由脚本实际执行并按原有登记匹配，不计为本次新增失败。测试文件指纹保存在同目录 `tested-files.json`。

原有隔离项逐项结果（未新增或修改隔离清单）：

| 测试 | 结果 | 说明 |
|---|---|---|
| `unit.test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` | ERROR | 命中原登记：旧夹具缺少 `parent_run_id` |
| `unit.test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results` | PASS | 本轮未复现原登记计数差异 |
| `unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` | FAIL | 命中原登记：`batch_report_service.py` 已有写边界问题；该文件本轮未修改 |
| `unit.test_table_check_items.TableItems.test_forged_quote_and_foreign_object_are_local` | PASS | 本轮未复现原登记引用拒绝码差异 |

前两轮分别为补上 `message` 字段、处理新增查询的边界登记和缺少 Node 依赖而主动中止，不作为通过证据。已将工作树缺少的 `agent-runtime/node_modules` 软链至主工作区现有依赖，不安装或修改包；该目录受 gitignore 排除。已核对并同步现有边界测试的精确 owner、资料与投影范围约束，未删除测试或放松检索入口限制；相关测试 19/19 通过后重新启动最终选测。

## 前端截图与验证边界

前端有最小改动：原因文字移出折叠区。已用当前真实组件和现有样式构建纯合成数据预览，不连接业务 API。截图未取得：Playwright CLI 无权创建 `/Users/ryan/Library/Caches/ms-playwright`；内置浏览器返回 `The browser access host is unavailable`。没有绕过权限或重启服务；临时预览已关闭。截图路径：无。DOM 离线验证不能代替真实浏览器验收，本轮没有宣称真实浏览器验收通过。

本轮未调用外部模型、未修改业务库、未重启应用服务、未接触两台测试机、未打印密钥，也未执行 git stage / commit / push / merge。测试库由 runner 创建并负责回收。仅有离线代码及合成数据测试，不声称已在部署环境验证修复。

## 回退与剩余事项

这批只修复正文历史版本的退回可用性提示。无数据库迁移、数据修复、服务配置或清理策略变更；回退相应代码改动即可，不涉及数据回滚。提交和后续部署由 Claude / 主会话按原授权安排；本轮不部署。

FIX_READY
