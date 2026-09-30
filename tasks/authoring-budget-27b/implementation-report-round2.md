# V2-only 创作、M6 夹具清理与依据提示：本轮验收 READY

代码验收完成；直接启用这份代码仍 NOT READY：本机创作路由保持 35B，但旧 health 的用例集合不满足本轮改名后的集合。35B 最终干跑已 6/6；按本轮“最终记录一次”的数据库约束，仅为 27B 写了一条新版 health，未补写 35B。Claude 审核后、启用前需要另行授权补记 35B，不需要重新修改代码或切换路由。当前 :8000/:3000 未重启，本报告证明 worktree 服务层代码及本地前端测试，不声称现有服务已加载。

目标：固定 V2 创作、明确拒绝 V1 修改、移除仅服务 V1 创作的实现；停用并防止 M6 夹具遗留；空知识绑定的外部依据声明给出非阻断提示。完成条件：两种模型 V2 资格 6/6，27B 最终仅一条 health；四个真实需求样本生成有效候选，两个用药 Skill 有警告、均不引用夹具；相关测试通过，全量相对 main 无新增代码失败。沿用上一轮 41/41、V2 64/64、240 秒预算和已经验证的错误细节/内部节点修复。

## 1. V1 创作移除

- 新建会话固定 `general_workflow_v2`。开关关闭时报 `workflow_v2_disabled`，不回退 V1。修改 V1 基线、旧会话模型 turn、手工候选提交和 Apply 均不能产生 V1 候选；没有转换。
- 基线拒绝在模型资格检查之前，先检查 ACL 再给出 `workflow_v1_authoring_unsupported`；前端文案：**该流程为旧格式，创作助手不再支持修改，请新建**。
- 删除 V1 `_WORKFLOW_TOOL_SCHEMAS`、工具说明和系统提示、`WORKFLOW_V1_MAX_TOOL_CALLS`、`_run_workflow_turn`、Planner/Node Builder 和其阶段 schema/LLM 特殊工具路由、`WorkflowGraphTools`/host assembly，以及只有创作调用的 V1 Apply/Revise adapter。旧 one-shot Workflow 生成入口复用 V2 turn，旧 V1 one-shot 草稿不能修改或应用。
- 保留 V1 `normalize_general_workflow_definition` 和完整运行验证器。`general_workflow_runtime.py`、已发布 V1 调度/执行、V1 编辑器与升级工具未改；对应 Workflow 测试验证保留行为。
- 保留 `workflow_v2_enabled()`：它仍控制 V2 Studio、编译/发布、测试、Skill 启动与真实执行，不能作为创作兼容开关删除。

## 2. 新资格用例和真实模型验证

- 六项集合与 suite `general_authoring_v1` 的版本标识不变，但两个 Workflow 名称改为 `workflow_v2_build` / `workflow_v2_revise`，治理 owner、测试和模型配置界面同步。旧 suite 的 v1 指资格协议版本，不代表 Workflow V1。
- V2 构建：真实生产图工具构造问题输入、知识检索、condition、LLM、merge、output，校验检索权限、分支端口与动态输出引用。选中的知识文件以其实际 owner 做权限校验，避免以 `system` 对私人资产进行无意义的测试。没有放宽权限。
- V2 修改：先用 host 工具生成并真实校验三节点有效 V2 基线；模型插入 condition 和 first_active merge、断开旧边并重接分支；保留三个旧节点的 ID/label/config/position、名称和说明。V2 output 只接受一个控制上游，所以等价替换必须经 merge；没有伪造 validate=true。

以下数字为 **实际模型请求/工具调用/耗时**；最终各次 audit attempt 数与逻辑请求数一致，没有网络重试。所有行通过。

| 用例 | 35B 最终干跑 | 27B 最终干跑 | 27B 唯一记录轮 |
|---|---|---|---|
| 普通 Skill | 通过；7/7/7.081s | 通过；5/5/15.503s | 通过；4/5/14.654s |
| Deep Agent | 通过；7/7/10.546s | 通过；7/7/42.511s | 通过；7/7/45.781s |
| Skill 局部修改 | 通过；12/12/12.787s | 通过；8/8/24.513s | 通过；7/8/24.224s |
| V2 构建 | 通过；17/17/18.662s | 通过；12/18/36.597s | 通过；18/18/43.056s |
| V2 修改 | 通过；12/12/15.856s | 通过；7/9/17.510s | 通过；7/9/16.320s |
| 非法请求拒绝 | 通过；1/0/1.860s | 通过；1/0/7.393s | 通过；1/0/6.637s |

唯一新 health：`llmh_016a93d0a3574d93809181acb5298cb2`，`gate_phase=manual`，`passed=true`，六个用例；数据库只读回查 `27b_qualified=true`。未重复记录、未覆盖失败。35B 只干跑，不写 health；新集合下当前 35B 路由 `qualified=false`（`routed-model-new-gate.json`），原因是最新旧记录仍含旧 Workflow 名称。

过程失败均保留：初版测试夹具错误地调用图类不存在的公开方法；以 system 读取私人知识失败；直接把 V1 双分支接 output 的结构用于 V2 不合法。迁移后35B出现缺 condition source_port、单花括号变量与动态 merge 输出键错误；补充已有契约说明，未更改 validator。一次 V1 工具描述清理范围误删 V2 说明，在静态检查中发现并恢复，增加描述表完整性测试；最终资格、Workflow 实测与全量测试均在恢复后执行。35B 首次批量需求因错误的 iteration JSON 两次失败；文件列表的最短合法结构说明已补充，失败证据保留。

验证使用 `round2/entrypoint.py` 调用官方 `scripts/validate_general_authoring_fixtures.py` 的 main/CASES/判定/health INSERT。复用上一轮保护：模型与目录连接强制 read-only；LLM 审计只存本地 JSON，不写 llm_call_audit；唯一 health 写入是独立短事务。没有改 llm_task_routing。完整模型返回只含合成需求和平台目录投影，没有患者输入。

## 3. M6 测试连接

历史源头不是已提交的创建脚本：原 M6 验收在 2026-08-08 用临时 shell 创建 `/tmp/m6_conn.json`，POST `/api/v1/managed-external-connections`，随后调用 fixture check；未包含退出清理。历史事件时间 2026-08-08T12:45:55.953Z，和数据库 created_at 对应。定位证据来自历史会话 `019fae5a-e371-74e0-8bb7-f471c2e290c2` 第 43678 行，只提取入口/文件名/时间，不复制原认证参数。线索 `scripts/validation/workflow_v2_model_context_redaction_check.py` 只消费已建连接；fixture server 也不建连接。

已在该验收消费脚本 main 加 try/finally：保留的 `m6_fixture_hospital` ID 无论成功、失败码还是异常，均通过 `update_connection` 幂等停用；其他 caller-owned connection 不改变。单测覆盖三种退出与非夹具连接，不执行真实网络或数据库 mutation。以后 M6 验收需要显式建立/激活测试夹具，检查结束自动停用；正常连接目录逻辑未改。

本轮实际停用入口：`managed_external_connection_service.update_connection(conn, "m6_fixture_hospital", {"status":"inactive"}, actor=...)`，无手写 UPDATE SQL，无删除。

| 项目 | 停用前 | 停用后 |
|---|---|---|
| status | active | inactive |
| created_at | 2026-08-08T12:45:31.780878+00:00 | 保留 |
| config_revision | 5 | 5 |
| last_check_status | success | success |
| 创作操作目录 | 可见 | 已确认不再出现 |

中间机仅建议执行下列只读 SQL；本轮未连接中间机。只读列不含地址、认证配置或密钥：

```sql
SELECT connection_id, display_name, status, created_at, created_by, updated_at
FROM managed_external_connections
WHERE connection_id = 'm6_fixture_hospital'
   OR connection_id LIKE 'm6\_%' ESCAPE '\'
   OR display_name ILIKE '%fixture%'
   OR display_name LIKE 'M6 %'
ORDER BY created_at;
```

这只是核查疑似夹具的查询，不据名称自动判定或停用任何正常连接。实际本机状态证据：`round2/fixture-deactivation.json`。

## 4. 非阻断依据提示

新增最小字段：`SkillDraftSpec.evidence_required: bool = Field(default=False, strict=True)`。助手在 `set_skill_spec` 显式声明是否要求可核实外部依据；提示词要求凡承诺指南/规范/说明书均 true。不扫描 prompt、description 或输出契约的关键词。

当声明 true 且没有 role=reference 的知识资源时，候选仍通过静态校验，`validation.warnings` 增加 `evidence_source_missing`：**草稿要求引用外部依据（指南、规范或说明书），但未绑定知识来源；运行时依据将无法核实**。sample/data_source 不算知识依据。修改会话使用继承资源；新建使用实际候选资源子集，不能用未选择的会话库存消除警告。

自然语言成功 turn、手工提交、修改基线及 one-shot 生成保留提示；UI 在现有“验证”处显示 warning，Apply 只看 blocking，DOM 测试确认警告不阻断。字段参与 snapshot/diff，并存 authoring_meta，下一次修改可恢复。不增加数据库列/迁移，不改变运行时安全校验或发布规则。

旧 Skill 数据默认 false，不追溯推断其自然语言承诺；重新编辑并声明后才触发。default/deep_agent Skill 共用此字段；V2 图契约和运行层 V1 不新增字段。本提示只能检查显式声明和绑定，不能证明绑定指南的内容支持结论，也不验证真实临床准确性。

## 5. 两条真实需求复测

原始用药需求：针对一次住院的病历，分析住院期间的用药是否合理。每个问题给出病历原文出处和指南依据，输出用药点评报告。

原始批量需求：输入一组住院病历，对每一份做用药合理性分析，最后汇总成表格：每行一个病历，列出问题数量、主要问题和风险等级。

| 需求 | 35B | 27B |
|---|---|---|
| 住院用药 Skill | 通过；6/6/10.286s | 通过；4/4/29.625s |
| 批量点评 V2 Workflow | 通过；10/10/45.283s | 通过；5/10/26.530s |

四个候选通过最终主机校验，均 `fixture_referenced=false`。两个用药 Skill 均声明 evidence_required=true、resources 为空、warnings 包含 evidence_source_missing；两个 Workflow 的 graph.format 都为 V2。仅生成内存候选并保存本地证据，未应用草稿、未创建 Skill/Version 或发布，也没有真正执行临床点评。

## 6. 测试与 main 对比

- worktree HEAD：`41ef886c722ecd1dde6009154cf8d2b30269c22b`；main 当前 HEAD：`efc8b6a282c09795918909c6bfb1015e0266b2bd`。开始和结束都确认 app 导入路径为目标 checkout 的 backend/app；main HEAD 未漂移。
- 两边均从各自 backend 运行 `.venv/bin/python -m unittest discover -s tests -t .`。测试 bootstrap 强制独立 *_test PostgreSQL、临时 Redis 和本地 network guard；未借用生产会话库写测试夹具。第一次附加 PGOPTIONS 只读的 main 尝试在测试库初始化停止，不作为基线；随后使用仓库隔离测试流程完成基线。
- main：10993 tests，299.151s，95 failures / 127 errors / 62 skipped。
- 本分支最终：10894 tests，179.095s，83 failures / 142 errors / 63 skipped。两套并非全绿；按测试标识与 main 对比，新增代码失败 **0**。数量不同包括删除 V1 创作单测以及 main/worktree 已有 HEAD 差异；不能用总错误数推断回归。
- 相关单测：authoring 283 项通过；Workflow 300 项通过；定向 external-operation/LLM deterministic/Workflow service 62 项通过（集合有重叠，不相加）。旧取消 fixture 缺 running turn 的新增失败已修复测试替身，最终全量不再出现。
- 前端：Apply DOM 8 项、UI-state 4 项及旧格式提示断言、ModelConfigurationWorkspace DOM 均通过；npx tsc --noEmit exit=0。没有浏览器实测或重启现有前端。

以下 7 个新错误仅缺 worktree 本地回放文件，单独列出，不算代码回归；未复制可能含患者数据的本地资产：

- `setUpClass (tests.unit.test_patient_record_facts_fix1.ParallelDiagnosisReplayTests)`；缺 `tasks/patient-record-platform/evidence/emr-probe-2026-09-26/s1_mineru_table_first.json`。
- `setUpClass (tests.unit.test_patient_record_facts_replay.FactReplayTests)`；缺 `tasks/patient-record-platform/evidence/emr-probe-2026-09-26/s1_mineru_table_first.json`。
- `setUpClass (tests.unit.test_patient_record_pages.PatientRecordPagesTests)`；缺 `tasks/patient-record-platform/evidence/emr-probe-2026-09-26/s1_mineru_table_first.json`。
- `setUpClass (tests.unit.test_patient_record_reading.PatientRecordReadingTests)`；缺 `tasks/patient-record-platform/evidence/emr-probe-2026-09-26/s3_mineru_table_first.json`。
- `setUpClass (tests.unit.test_patient_record_search_table.SearchTableTests)`；缺 `tasks/patient-record-platform/evidence/emr-probe-2026-09-26/s3_mineru_table_first.json`。
- `setUpClass (tests.unit.test_patient_record_structure.RealReplayStructureTests)`；缺 `tasks/patient-record-platform/evidence/emr-probe-2026-09-26/s1_mineru_table_first.json`。
- `setUpClass (tests.unit.test_patient_record_structure_fix1.RealHeaderRegressionTests)`；缺 `tasks/patient-record-platform/evidence/emr-probe-2026-09-26/s1_mineru_table_first.json`。

逐项对比：`round2/test-comparison-final.json`；完整执行日志 main-full-tests.log / full-tests-frozen.log。

## 7. 改动文件、证据和未做事项

最终代码/测试文件 25 个（含上一轮成果）；完整 SHA-256 在 round2/source-sha256-frozen.json。最终健康记录前和记录后均核对所有哈希不变：

- `backend/app/core/config.py`
- `backend/app/llm/client.py`
- `backend/app/llm/prompts/tasks/general_capability_authoring_v1.md`
- `backend/app/schemas/general_authoring.py`
- `backend/app/services/authoring_model_governance.py`
- `backend/app/services/general_authoring_agent_service.py`
- `backend/app/services/general_authoring_service.py`
- `backend/app/services/general_authoring_session_service.py`
- `backend/app/services/general_workflow_service.py`
- `backend/tests/unit/test_general_authoring_api.py`
- `backend/tests/unit/test_general_authoring_service.py`
- `backend/tests/unit/test_general_authoring_session.py`
- `backend/tests/unit/test_general_authoring_workflow_v2.py`
- `backend/tests/unit/test_general_workflow_service.py`
- `backend/tests/unit/test_skill_authoring_external_operations.py`
- `frontend/src/app/(admin)/admin-settings/ModelConfigurationWorkspace.tsx`
- `frontend/src/components/skill-studio/authoring/AuthoringApplyDirtyGate.dom.test.tsx`
- `frontend/src/components/skill-studio/authoring/AuthoringSessionPanel.tsx`
- `frontend/src/components/skill-studio/authoring/general-authoring-ui-state.test.ts`
- `frontend/src/components/skill-studio/authoring/general-authoring-ui-state.ts`
- `frontend/src/lib/api.ts`
- `scripts/validate_general_authoring_fixtures.py`
- `scripts/validation/workflow_v2_model_context_redaction_check.py`
- `backend/tests/unit/test_general_authoring_budget.py`
- `backend/tests/unit/test_general_authoring_round2.py`

关键证据：三个最终 qualification metrics JSON、27b-health-final.log、final-governance.json、四个 model-kind.json（candidate/trace/audit/warnings）、fixture-deactivation.json、routed-model-new-gate.json、test-comparison-final.json，以及 frozen source hashes。过程中的失败、修复前指标和样本均以 dry1/dry2/pre-final/pre-description-restore/probe 日志保留，未冒充最终通过证据。

未做：阶段 3、运行层 V1 清理、临床准确性评估、Skill 应用/发布、连接目录策略修改、路由修改、35B health 补记、:8000/:3000 重启、中间机连接、提交或推送、另一 worktree 操作。上一轮中间机超时尚未核实，也未把它纳入本轮或声称已解决。

**READY：本轮代码与指定验证完成。NOT READY：直接启用前需 35B 新版 health，受本轮仅一次健康写入约束而未做。**
