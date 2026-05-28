# 医保申诉 External API V2：通用 artifact_json 输出协议计划

日期：2026-05-28

## 0. 目标

把「医保申诉」skill 的外部 API 返回从当前通用 Markdown 输出：

```json
{
  "result": {
    "output": "Markdown 报告文本"
  }
}
```

升级为结构化 JSON：

```json
{
  "result": {
    "schema_version": "yibao_appeal_result/v1",
    "mode": "comprehensive",
    "case_summary": {},
    "notice_points": [],
    "appeal_items": [],
    "reconciliation": [],
    "evidence": [],
    "report_markdown": "...",
    "warnings": []
  }
}
```

但不要为每个 skill 类型在平台代码里硬编码一个分支。本计划优先实现一个可复用的 external `artifact_json` 输出协议：

```json
{
  "result_shape": "artifact_json",
  "result_artifact_path": "yibao_appeal_result.json",
  "result_schema_version": "yibao_appeal_result/v1"
}
```

以后其他文件型 deep_agent skill 只要在 `/output/` 写一个结构化 JSON artifact，并在 external interface 声明该 artifact，就可以复用同一条平台路径。

## 1. 非目标

- 不做新的「医保申诉 2」skill。仍然是同一个 `yibao_appeal` skill，只是发布新版本 / 新 external API 版本。
- 不改变 UI 内部运行页面的展示形态。UI 仍可看 Markdown 报告。
- 不改变其他 skill 的 `general_result`、`case_review_report`、`table_batch_report`、`record_findings` 返回格式。
- 不让模型自由编写结构化事实字段。结构化 JSON 中确定性字段必须来自脚本产物或校验后的结果。
- 不把 `artifact_json` 做成医保专用分支，例如不要写死 `if skill_code == "yibao_appeal"`。

## 2. 当前代码事实

当前医保发布脚本写入的 external interface 是：

- `result_shape = "general_result"`
- `domain_shape = "general_task"`
- 接收文本 + 文件，文件 1-2 个，支持 sqlite/db/txt

证据：`scripts/publish_yibao_appeal_skill.py` 中 `_yibao_external_interface_payload()`。

当前 external API 入口：

- `POST /external/skill-runs` 创建 run，只返回 `external_run_id`、`external_skill_id`、`status=accepted`、`created_at`
- `GET /external/skill-runs/{external_run_id}` 返回最终 `result`

证据：`backend/app/api/v1/external.py`。

当前 general file skill 的 external adapter 行为：

- `GeneralFileSkillAdapter` 复用 `GeneralJsonSkillAdapter.sync_status`
- 成功后读取 `general_runs.output_object_json`
- 如果没有 `output_object_json`，退回 `{ "output": general.output }`

证据：`backend/app/external/adapters.py::_public_general_result()` 和 `GeneralJsonSkillAdapter.sync_status()`。

当前 deep_agent/tool_runtime 运行结果只写 `general_runs.output` 和 `output_artifacts_json`，没有把 `/output/*.json` 自动提升成 `output_object_json`。

证据：`backend/app/services/general_task_service.py` 结束 run 时只更新 `output`、`output_artifacts_json` 等字段。

当前 external interface schema 是 `extra="forbid"`，所以不能直接往 interface JSON 里塞 `result_artifact_path` 等新字段，必须显式扩展 `ExternalInterfaceV1`。

证据：`backend/app/schemas/external_interface.py::ExternalInterfaceV1`。

当前 worker 传给 adapter 的 run row 还不包含 result contract：

- `backend/app/external/worker.py::load_external_run_for_worker()` 只取 `e.adapter_kind`、`e.skill_id`、`e.skill_version_id`、`e.runtime_options_json`
- `backend/app/external/adapters.py::GeneralJsonSkillAdapter.sync_status()` 查询 `general_runs` 时也未取 `output_artifacts_json`

所以 `artifact_json` 能否生效的关键不是读取 JSON 本身，而是先把 exposure 的 `output_schema_json` / result contract 正确带到 `sync_status()`。

当前 artifact 入库会保留 `stored_path`：

- `_persist_artifacts()` 会把持久化后的绝对路径写入 artifact dict 的 `stored_path`
- `general_task_service` 将 `result.get("artifacts")` 直接写入 `general_runs.output_artifacts_json`
- `_sanitize_artifacts()` 只发生在读给普通客户端时，不影响入库列

因此 Task 3 可以优先用 `stored_path` 读 result artifact；但仍要测试 `stored_path` 缺失时能否按 artifacts dir + run_id + `path` 重建，避免历史行或异常行失效。

部署现实：生产栈如果仍是 baked backend 镜像，external facade 代码不在 storage bundle 中。Task 1/2/3 是镜像内代码变更，必须先部署含新 schema/projection 的 backend 镜像，再写入带 `result_artifact_path` 新字段的 interface/exposure。否则旧镜像里的 `ExternalInterfaceV1(extra=forbid)` 读到新字段会报错。

## 3. 设计原则

1. 平台只支持通用 `artifact_json` 协议，不认识医保业务。
2. skill 负责生成业务结构化结果文件。
3. external facade 负责读取、校验、脱敏、投影该 JSON。
4. 旧的 `general_result` 行为完全保留。
5. 如果 `artifact_json` 声明了结果文件但文件缺失、非法、超限、非 JSON object、空 object、schema_version 不匹配，必须 fail-closed，不能退回 Markdown 假装成功。

## 4. 输出协议

### 4.1 External Interface 新字段

扩展 `ExternalInterfaceV1`，新增可选字段：

```python
result_artifact_path: Optional[str] = None
result_schema_version: Optional[str] = None
```

校验规则：

- `result_shape == "artifact_json"` 时：
  - `result_artifact_path` 必填
  - `result_schema_version` 必填
  - `domain_shape` 必须是 `general_task`
  - `result_artifact_path` 必须是相对路径，不能以 `/` 开头，不能包含 `..`
  - `result_artifact_path` 必须以 `.json` 结尾
- `result_shape != "artifact_json"` 时：
  - 允许字段为空
  - 如字段非空，保留但不触发运行期读取，避免无意改变旧协议

### 4.2 External Output Schema

在 `backend/app/external/projection.py` 增加：

```json
{
  "schema_version": "external-output/v1",
  "result_shape": "artifact_json",
  "default_projection": "artifact_json",
  "includes_markdown": "depends_on_payload",
  "fields": {
    "schema_version": "string",
    "*": "skill-defined JSON object"
  }
}
```

`normalize_external_output_schema()` 要把 `artifact_json` 纳入规范化范围，否则 admin UI/list skills 里可能只看到原始 metadata，无法形成一致 contract。

### 4.3 医保 V2 Result Schema

医保 skill 产出的 `/output/yibao_appeal_result.json` 建议结构：

```json
{
  "schema_version": "yibao_appeal_result/v1",
  "mode": "self_audit|comprehensive|appeal_text",
  "case_summary": {
    "patient_name": "string|null",
    "admission_date": "YYYY-MM-DD|null",
    "discharge_date": "YYYY-MM-DD|null",
    "enc_db_status": "ok|missing|unreadable|schema_unexpected|not_used"
  },
  "notice_points": [
    {
      "point_id": "string",
      "title": "string",
      "raw_text": "string",
      "confidence": "high|medium|low",
      "parse_status": "parsed|ambiguous|multiple|unparsed",
      "alleged_date": "YYYY-MM-DD|null"
    }
  ],
  "appeal_items": [
    {
      "point_id": "string",
      "conclusion": "support|oppose|partial|insufficient_info|needs_review",
      "strength": "strong|partial|none",
      "reason": "string",
      "suggested_argument": "string|null",
      "simulated_argument": "string|null",
      "simulation_notice": "string|null",
      "simulated": "boolean",
      "evidence_ids": ["string"]
    }
  ],
  "reconciliation": [
    {
      "point_id": "string",
      "check_id": "string",
      "status": "discrepancy|matched|needs_review|not_found",
      "claimed": {},
      "actual": {},
      "db_proof": {},
      "matched_fee_item_ids": ["string"]
    }
  ],
  "evidence": [
    {
      "evidence_id": "string",
      "source_kind": "enc_db|notice|text|rule_db",
      "excerpt": "string",
      "metadata": {}
    }
  ],
  "report_markdown": "string",
  "warnings": ["string"]
}
```

约束：

- `schema_version` 必须等于 external interface 声明的 `result_schema_version`。
- `artifact_json` 平台层不做医保业务 schema 深校验，只校验顶层 object 非空与 `schema_version` 匹配。业务级非空由 skill 自己负责。
- 医保结构化结果中，`reconciliation` 的确定性字段必须来自 `/work/reconciliation.json`，不能来自模型输出。
- 模拟申诉内容必须和正式申诉字段物理隔离：`simulated=true` 时，正式 `suggested_argument` 应为 `null`，模拟文本只能放入 `simulated_argument`，并带 `simulation_notice`；顶层 `warnings` 必须包含模拟内容说明。这样外部调用方即使只读取 `suggested_argument`，也不会把训练样本当作真实申诉理由。

## 5. 实施任务

### Task 1：扩展 ExternalInterfaceV1

文件：

- `backend/app/schemas/external_interface.py`

修改：

- 增加 `result_artifact_path`
- 增加 `result_schema_version`
- 添加 path 校验函数
- 添加 `artifact_json` 组合校验

测试：

- `artifact_json` 缺 `result_artifact_path` 拒绝
- `artifact_json` 缺 `result_schema_version` 拒绝
- 绝对路径 `/output/result.json` 拒绝
- `../result.json` 拒绝
- `result.txt` 拒绝
- `general_result` 原有 payload 仍通过
- 旧 interface row 缺新字段仍通过。新增可选字段对新镜像向后兼容；真正风险是旧镜像读新字段，见部署顺序约束。

### Task 2：让 readiness/exposure 识别 artifact_json

文件：

- `backend/app/services/external_skill_exposure_readiness_service.py`
- `backend/app/services/external_skill_exposure_admin_service.py`
- `backend/app/external/projection.py`

修改：

- `_derive_interface()` 中支持：

```python
domain_shape == "general_task"
accepts_files == True
result_shape == "artifact_json"
```

并映射为：

```python
adapter_kind = "general_file_skill"
```

- `external_output_schema_for_result_shape()` 支持 `artifact_json`
- `create_external_exposure()` 写入 `external_skill_exposures.output_schema_json` 时保留 `result_artifact_path` / `result_schema_version`
- readiness 返回的 `contract` 中也必须带这两个字段，供 UI 和创建 exposure 使用

注意：

- 不要求 `artifact_json` skill 是 `medical_strict`，因为它是 general file skill 的输出投影协议，不是病例审核临床 runtime adapter。
- 不改变 `general_result` 的 readiness 逻辑。

测试：

- artifact_json general file skill readiness 不被 `EXECUTION_PROFILE_MISMATCH` 阻断
- output_schema 中能看到 `result_shape=artifact_json`、`result_artifact_path`、`result_schema_version`
- 真实 `create_external_exposure()` 后，DB row 的 `output_schema_json` 带 `artifact_json` contract metadata
- 现有 `general_result` readiness 测试不变

### Task 3：通用读取 `/output/*.json` artifact 并投影

文件：

- `backend/app/external/worker.py`
- `backend/app/external/adapters.py`

修改：

- 先改 `worker.py::load_external_run_for_worker()`，把承载 result contract 的字段带进 run row：
  - `e.output_schema_json`
  - 如实现选择直接读 `skill_version_external_interfaces`，也可带 `interface_json`，但推荐以 exposure 创建时冻结的 `output_schema_json` 为准
- `GeneralJsonSkillAdapter.sync_status()` 查询 general run 时额外取：
  - `output_artifacts_json`
- `sync_status()` 必须从 `run_row.output_schema_json` 解析 result metadata。不要在单测里手搓一个只含 result_shape 的 run_row 就算完成；必须证明真实 worker load path 能把 contract 喂进 adapter。
- 当 exposure `output_schema_json` 显示 `result_shape == "artifact_json"`：
  - 从 `output_artifacts_json` 里找到 `path == result_artifact_path`
  - 优先使用 artifact 的 `stored_path` 读取 JSON
  - 如果 `stored_path` 缺失，但有 `general_run_id`/internal run ref 和 artifact `path`，按持久化 artifacts 目录 + run_id + path 重建路径，并为历史/异常行留测试
  - JSON 必须是 object
  - JSON object 不能为空
  - 顶层 `schema_version` 必须等于 `result_schema_version`
  - 移除内部字段：`stored_path`、`storage_key`、`file_id`、以下划线开头的 key
  - 返回该 object 作为 external `result`
- 如果找不到 artifact：
  - run 标记 failed
  - `error.code = "RESULT_ARTIFACT_MISSING"`
- 如果 JSON 无法解析：
  - failed
  - `error.code = "RESULT_ARTIFACT_INVALID_JSON"`
- 如果 JSON 不是 object：
  - failed
  - `error.code = "RESULT_ARTIFACT_NOT_OBJECT"`
- 如果 JSON object 为空：
  - failed
  - `error.code = "RESULT_ARTIFACT_EMPTY"`
- 如果 `schema_version` 与声明不匹配：
  - failed
  - `error.code = "RESULT_ARTIFACT_SCHEMA_MISMATCH"`
- 设置大小上限，建议 5MB：
  - 超限 failed
  - `error.code = "RESULT_ARTIFACT_TOO_LARGE"`

重点：

- 这条逻辑只对 `result_shape == "artifact_json"` 生效。
- `general_result` 继续返回 `{ "output": general.output }`。

测试：

- 真实 exposure `output_schema_json` 带 `result_shape=artifact_json` → worker `load_external_run_for_worker()` → adapter `sync_status()` 能触发 artifact_json 分支
- artifact_json 成功读取 artifact JSON
- artifact_json 缺 artifact fail-closed
- artifact_json 非法 JSON fail-closed
- artifact_json JSON array fail-closed
- artifact_json 空 `{}` fail-closed
- artifact_json `schema_version` 不匹配 fail-closed
- artifact_json `stored_path` 缺失时路径重建可用，或明确 fail-closed 且错误可诊断
- artifact_json 超限 fail-closed
- general_result 不读 artifacts，行为不变

### Task 4：医保 skill 生成结构化 result artifact

文件：

- `backend/app/data/skill_templates/yibao_appeal/scripts/assemble_comprehensive_report.py`
- `backend/app/data/skill_templates/yibao_appeal/scripts/assemble_self_audit_report.py`
- 可能需要新增：`backend/app/data/skill_templates/yibao_appeal/scripts/assemble_external_result.py`

修改：

- 在最终报告阶段写：

```text
/output/yibao_appeal_result.json
```

- Markdown 报告继续写原路径。
- JSON 中的权威字段只从已有脚本产物组装。当前代码没有 `validated_result.json`；不要引用这个不存在的文件：
  - `notice_points.json`
  - `reconciliation.json`
  - `validation.json`：只用于确认 validate_result 通过，不作为业务事实源
  - `audit_result.json`：模型输出，只能读取叙述类字段，且必须在 `validation.json.valid == true` 后使用
  - `evidence_candidates.json`：证据池 / evidence id 映射
  - final report markdown

建议做法：

- 新增 `assemble_external_result.py`，被综合报告和文本报告最后调用。
- 避免在多个 assemble 脚本中重复拼 JSON。
- 医保业务级非空在 `assemble_external_result.py` 内处理：如果 `report_markdown` 为空且 `appeal_items` / `reconciliation` / `notice_points` 均为空，应 fail-closed，不写成功 artifact，或写出带明确 `status` / `warnings` 的可诊断失败对象。不要把这些医保 key 写进通用 external adapter。

测试：

- comprehensive 模式生成 `yibao_appeal_result.json`
- appeal_text 模式生成 `yibao_appeal_result.json`，且 `enc_db_status=not_used`
- self_audit 模式生成 `yibao_appeal_result.json`，无 notice 时 `notice_points=[]`
- `appeal_items[].evidence_ids` 都能在 `evidence[]` 中找到，除非 `conclusion=insufficient_info`
- simulated argument 必须 `simulated=true`，不得混入 `evidence`
- `simulated=true` 时 `suggested_argument is null`，模拟文本只能在 `simulated_argument`，且顶层 `warnings` 有模拟说明
- 三段业务主结果全空时，医保脚本层 fail-closed；平台层仍只负责通用的空 object / schema_version 校验
- `{schema_version}` 存在但 `report_markdown`、`appeal_items`、`reconciliation`、`notice_points` 均为空时，医保脚本层必须 fail-closed，不产出成功 artifact；这条测试用于防止业务空壳被平台通用非空 object 校验误放行。

### Task 5：发布脚本改为医保 V2 artifact_json

文件：

- `scripts/publish_yibao_appeal_skill.py`

修改：

- `YIBAO_EXTERNAL_INTERFACE_SOURCE` 改成：

```text
manual:yibao_appeal.artifact_json.v2
```

- `_yibao_external_interface_payload()` 改成：

```json
{
  "result_shape": "artifact_json",
  "result_artifact_path": "yibao_appeal_result.json",
  "result_schema_version": "yibao_appeal_result/v1"
}
```

- dry-run 输出中明确显示：
  - external result shape
  - result artifact path
  - result schema version

发布策略：

- 执行前先查 DB：是否已有 active `yibao_appeal.v1` exposure、是否已有 `external_skill_runs` 调用记录。
- 如果没有 v1 exposure 或没有调用方，优先单版切换到 artifact_json，避免为不存在的调用方维护双版本。
- 如果已有调用方依赖旧 `{result: {output}}`，则新增 `yibao_appeal.v2`，保留 v1 Markdown 兼容入口。
- 如果直接更新现有 exposure，发布报告中必须明确“breaking output change”。

测试：

- dry-run 显示 artifact_json contract
- `--stage-from/--stage-to` 仍可用
- 发布后 readiness 能识别为 general_file_skill

### Task 6：文档与调用示例

新增文档：

- `tasks/yibao-external-api-v2-contract-2026-05-28.md`

内容：

- multipart 调用示例
- accepted response 示例
- succeeded response 示例
- failed response 示例
- 字段解释
- v1 vs v2 差异
- 幂等键说明

## 6. 测试计划

### 单测

建议新增或扩展：

- `backend/tests/unit/test_external_interface_schema.py`
- `backend/tests/unit/test_external_output_projection.py`
- `backend/tests/unit/test_external_general_file_artifact_json.py`
- `backend/tests/skill_templates/yibao_audit/test_external_result_artifact.py`

覆盖：

- schema 校验
- readiness
- exposure output_schema
- worker load path 将 `output_schema_json` 传入 adapter，不允许只手搓假 run_row
- adapter success/fail-closed
- 医保 result JSON 结构
- general_result 回归

### 集成/本地 smoke

运行：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_external_interface_schema \
  backend.tests.unit.test_external_output_projection \
  backend.tests.unit.test_external_general_file_artifact_json \
  -v
```

医保模板测试：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest discover \
  -s backend/tests/skill_templates/yibao_audit \
  -p 'test_*.py' -v
```

真实本地 smoke：

1. 发布医保 skill 新版本。
2. 创建 `yibao_appeal.v2` exposure。
3. multipart 上传通知文本 + ENC sqlite。
4. 轮询 external run 到 `succeeded`。
5. 断言 `GET /external/skill-runs/{id}` 的 `result.schema_version == "yibao_appeal_result/v1"`。
6. 断言不存在 `result.output` 作为唯一输出。
7. 断言 `report_markdown` 完整，不受 `general_runs.output[:32000]` 截断影响。
8. 断言真实 exposure 的 `output_schema_json` 是触发 artifact_json 的来源。

## 7. 风险与防护

### 风险 1：误伤其他 general_file_skill

防护：

- `artifact_json` 分支必须由 exposure/interface 的 `result_shape` 显式触发。
- 现有 `general_result` 单测必须证明仍返回 `{ "output": "..." }`。

### 风险 2：结构化 JSON 由模型编造

防护：

- 医保 JSON 组装由脚本完成。
- 权威字段从 `reconciliation.json`、`notice_points.json`、`evidence_candidates.json` 读取。
- `audit_result.json` 只能在 `validation.json.valid == true` 后作为叙述字段来源。
- 模型叙述字段必须经过现有 `validate_result.py` 约束。

### 风险 3：artifact 丢失但 external run 仍成功

防护：

- `artifact_json` 模式下缺 artifact 必须将 external run 投影为 failed。
- 不允许 fallback 到 Markdown。

### 风险 4：结果太大

防护：

- artifact_json 读取设置大小上限，建议 5MB。
- 超限返回明确错误。

### 风险 5：旧镜像读新 interface 字段失败

防护：

- 先部署包含 `ExternalInterfaceV1` 新字段的 backend 镜像，再写入 artifact_json interface/exposure。
- 禁止在旧 backend 镜像仍服务时先创建带 `result_artifact_path` 的 v2 interface。

### 风险 6：v1 调用方被破坏

防护：

- 发布前查询 `external_skill_exposures` 和 `external_skill_runs`，确认是否已有真实 v1 调用。
- 没有调用方时可单版切换，避免 YAGNI 双版本。
- 有调用方时新增 `yibao_appeal.v2` 并保留 v1；若直接替换，必须标记 breaking change。

## 8. 部署顺序约束

这套生产栈如果仍采用 baked backend 镜像，external facade 代码在镜像内，skill 脚本才走 storage bundle。因此上线顺序必须是：

1. 先合并并部署包含 Task 1/2/3 的 backend 镜像。
2. 确认新镜像已在目标环境运行，且 readiness 能解析 `artifact_json` interface。
3. 再发布医保 skill 新版本 / 写入 `artifact_json` external interface。Task 4 的医保脚本走 storage bundle，可与 backend 镜像分开发布，但必须在 exposure 切换前完成 staging。
4. 再创建或更新 external exposure。
5. 再做真实 external API smoke。

回滚顺序：

1. 先停用或回滚 `artifact_json` exposure。
2. 再回滚 backend 镜像。

不能反过来，否则旧镜像可能因为 `extra=forbid` 不认识新字段而在 readiness/materialize 路径报错。

## 9. 推荐开发顺序

1. 先做平台通用 `artifact_json` schema + projection 单测。
2. 立刻做 worker contract 注入：`worker.py` 加 `output_schema_json`，并用集成测试证明真实 load path 能触发 adapter 分支。
3. 再做 adapter 读取 artifact JSON + fail-closed 单测。
4. 再让医保 skill 生成 `yibao_appeal_result.json`。
5. 最后改发布脚本和 external API 文档。
6. 部署新 backend 镜像后，再发布新 interface/exposure 并 smoke。

## 10. Claude Review 重点问题

请重点 review：

1. `artifact_json` 是否足够通用，是否会变成另一个隐形医保专用协议？
2. 是否真的不会影响其他 `general_file_skill` 的返回？
3. fail-closed 设计是否完整，尤其 artifact 缺失 / 非法 JSON / 空 object / schema_version 不匹配 / 超限。
4. `ExternalInterfaceV1(extra=forbid)` 扩展对新镜像是否向后兼容，以及旧镜像 forward-compat 风险是否已被部署顺序覆盖。
5. readiness / exposure materialize 是否能正确把 `artifact_json` 映射到 `general_file_skill`。
6. 医保结构化字段是否仍遵守“确定性字段来自脚本权威源，不信模型”的原则。
7. 是否应先查询 v1 exposure / run 事实，再决定单版切换还是保留 v1 + 新增 v2。
