# Step 5 病历报告格式归一化交付

**READY：本轮格式归一化专项完成；全量回归未全绿。**

目标：声明 encounter 输入的 Skill 使用宿主报告格式，模型不再定义独立顶层输出契约。验收覆盖能力目录、两个创作提示词、候选校验、普通 Skill 不受影响、Apply、版本创建和包导入。

## 归一化规则

- encounter Skill 的 `output_schema.result_contract` 固定为 `{"kind":"patient_record_report","description":"系统规定的病历报告格式","required_keys":[]}`。模型自定义的 required_keys 和契约描述被替换；业务检查栏目写在 issues 中。
- `patient_record_result_contract.normalize_result_contract` 是唯一归一化实现。创作 schema 在解析前调用；候选校验更新候选；Apply 的输出投影在保存时再次调用；版本创建、包导入/物化经同一实现归一化。
- 非阻断提示为“已改用系统规定的病历报告格式”，记录在草稿校验 warnings 和导入版本的 validation_messages 中；版本创建发生格式替换时也记录提示。依据来源缺失提示继续保留。
- encounter 的单一必填输入、deep_agent/tool_runtime_v1、evidence_required=true、工具授权和输出禁止 encounter 的限制保留。普通 Skill 的 text/json/file 契约不变；patient_record_report 标识只允许 encounter Skill。
- `report_shape` 同时供运行时报告提示与能力目录摘要使用，目录不另存一份顶层字段列表。两个创作提示词明确宿主字段 encounter_ref/facts/issues/ledger/gaps 与禁止自定义的规则。

## 本轮文件

| 文件 | 改动 |
|---|---|
| `backend/app/services/patient_record_result_contract.py` | 抽出既有报告形状，增加创作格式摘要、统一归一化和提示定义；保留本轮之前的 v0.3 未提交实现 |
| `backend/app/services/runtime_capability_catalog_service.py` | encounter 输入说明加入宿主格式；声明校验归一化输出 |
| `backend/app/services/general_authoring_session_service.py` | 对话提示词、候选归一化、非阻断提示 |
| `backend/app/llm/prompts/tasks/general_capability_authoring_v1.md` | 一次性创作提示词规则 |
| `backend/app/schemas/general_authoring.py` | 支持宿主标识，解析前归一化 |
| `backend/app/services/general_authoring_agent_service.py` | 创作工具 schema 允许宿主标识 |
| `backend/app/services/general_authoring_service.py` | Apply 输出投影归一化，防止导入后覆写恢复自定义字段 |
| `backend/app/services/skill_service.py` | 版本创建归一化，保存/返回非阻断提示；已有包物化路径使用共同归一化 |
| `backend/tests/unit/test_general_authoring_patient_record.py` | 目录和双提示词、自定义字段、普通 Skill、Apply/导入落库、版本创建及真实 6a 包导入测试 |
| 本文件 | 本轮交付与验证记录 |

未修改 6a 开发包、其他 worktree、主库或现有服务；保留本轮之前的其他未提交文件。

## 验证

先运行新增复现用例：归一化断言失败，目录摘要函数缺失；普通 Skill 对照通过。完成实现后，专项 12 项通过；最终该专项也包含在下表通过的创作回归中。

从 `backend/` 使用现有 `.venv/bin/python`，设置 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test`、`PYTHONPATH=.:..`、`PYTHONPYCACHEPREFIX=/tmp/pycache`，运行 `unittest discover -s tests -t . -p '<pattern>'`：

| 检查 | 最终结果 |
|---|---|
| `test_general_authoring*.py` | 295 tests，OK |
| `test_skill*.py` | 896 tests，16 failures、5 errors、3 skipped |
| `test_patient_record*.py` | 806 tests，27 errors、2 skipped；27 个错误全部为历史 replay 文件缺失 |
| `frontend/`: `npx tsc --noEmit` | exit 0 |
| `git diff --check` | 通过 |

Skill 的 16 failures 和 3 errors 使用本 worktree 的 HEAD 代码在内存加载复核，19 项全部复现相同失败，未改工作区文件。涉及旧鉴权测试、旧 mock/工具 schema、创作入口测试和消费名单断言。另 2 errors 为测试硬编码 `backend/app/...` 相对路径，在按要求从 backend/ 启动时找不到文件。未扩展修复这些问题。首次发现的仓库父目录导入路径缺失，已通过测试启动环境 PYTHONPATH 校正后得到上述最终计数。

完整日志位于 `/tmp/yxdp2-p3-authoring-report-format/`：`test_general_authoring-final.log`、`test_skill-final.log`、`test_patient_record-final.log`、`skill-baseline-failures.log`。三个最终测试组的隔离日志数据库集合均仅含 `pharmacy_review_test`，外部网络尝试为零。未调用真实模型、读写主库、重启服务或提交。

## 已导入开发包是否需要重导入

**不因本轮归一化修复而必须重导入。** 根据现有 `phase3-step6a-report.md` 的导入记录，旧版本是 kind=json，required_keys 已为 encounter_ref/facts/issues/ledger/gaps。当前 `deep_agent_tool_runtime_service` 由 encounter_context 启用宿主报告提示与 `validate_report`，不依赖该 kind 标识；结果携带 patient_record_report_active 后，`general_task_service._validate_general_authoring_result_contract` 跳过普通自定义契约检查。

现有数据库版本不会自动迁移到新标识。若以后要统一持久化声明，可通过保存新版本或重新导入触发归一化；无需仅为此次格式修复重建已导入 Skill 及知识绑定。这是依据导入记录和当前代码的兼容性说明，本轮没有查询或修改主库，也不宣称已完成真实病例试跑、临床准确性验收或发布验收。
