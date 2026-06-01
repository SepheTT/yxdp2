# 医保审核/医保申诉外部 API 接口协议

版本日期：2026-06-01

当前接口 ID：`insurance_appeal.v2`

Base URL：`https://myclaw.chocwell.com/api/v1`

## 1. 接口说明

本接口用于调用医保审核/医保申诉 skill。调用方提交病例结构化数据文件及医保违规通知文本，平台异步生成医保申诉分析结果。

外部 API 的外层返回格式在各 skill 间保持一致；不同业务的结构化结果封装在 `result` 字段内，并通过 `result.schema_version` 或约定的 `external_skill_id` 区分。

当前医保申诉接口的业务结果版本为：

```json
"yibao_appeal_result/v1"
```

## 2. 认证方式

所有接口均需携带调用方 API Key：

```http
Authorization: Bearer <external_api_key>
```

如果 API Key 无效或租户不可用，接口会返回认证或授权错误。

## 3. 创建审核任务

```http
POST /external/skill-runs
Content-Type: multipart/form-data
Idempotency-Key: <唯一请求键>
```

`Idempotency-Key` 必填。它表示“本次创建任务请求”的幂等键，不是病例号，也不是患者 ID。

调用方必须按下面规则使用：

- 同一次请求因为网络超时、连接中断等原因需要重试时，可以复用同一个 `Idempotency-Key`。
- 只要希望平台重新创建并执行一个新任务，就必须使用新的 `Idempotency-Key`。
- 同一个病例、同一个患者、同一个文件，如果要重新跑一次，也必须使用新的 `Idempotency-Key`。
- 不要只用病例号作为 `Idempotency-Key`，例如不要固定使用 `appeal-ZY0010000008371`。

推荐格式：

```text
insurance-appeal-<uuid>
```

或：

```text
appeal-<病例号>-<请求时间戳>-<uuid短串>
```

示例：

```text
appeal-ZY0010000008371-20260601T193500Z-a1b2c3
```

如果相同 `Idempotency-Key` 被重复提交，平台会返回第一次创建任务的响应；这意味着返回的 `external_run_id` 可能是旧任务 ID，不会触发新的执行。如果同一个 `Idempotency-Key` 搭配了不同请求内容，响应头可能包含：

```http
X-Idempotency-Mismatch: true
```

调用方看到该响应头时，应认为本次请求没有创建新任务，需要更换新的 `Idempotency-Key` 后重新提交。

### 3.1 multipart 字段

| 字段名 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `request` | JSON 字符串 | 是 | 任务请求参数 |
| `case_1` | 文件 | 是 | 病例结构化数据文件 |
| `case_2` | 文件 | 否 | 可选补充文件 |

文件字段名可以是调用方自定义的客户端文件 ID，但建议使用 `case_1`、`case_2`。

### 3.2 request 字段

```json
{
  "external_skill_id": "insurance_appeal.v2",
  "input": {
    "input_text": "这里填写医保局违规通知、扣款原因、审核意见等原文"
  },
  "options": {
    "mode": "production",
    "client_reference_id": "ZY0010000007122"
  }
}
```

字段说明：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `external_skill_id` | 是 | 固定传 `insurance_appeal.v2` |
| `input.input_text` | 建议必填 | 医保局违规通知、扣款原因、审核意见等原文 |
| `options.mode` | 否 | 建议传 `production` |
| `options.client_reference_id` | 否 | 调用方侧病例号、住院号或业务流水号 |

疗程、数量、次数、扣款原因等业务信息，不作为独立字段传入；应放在 `input.input_text` 或病例数据库文件中。

### 3.3 文件要求

| 约束 | 当前要求 |
| --- | --- |
| 文件数量 | 1-2 个 |
| 单文件大小 | 最大 80MB |
| 支持 Content-Type | `application/vnd.sqlite3`、`application/x-sqlite3`、`application/octet-stream`、`text/plain` |

通常传入：

- `ENC-*.sqlite` 或 `.db`：结构化病历/费用数据
- `input.input_text`：医保违规通知原文

### 3.4 curl 示例

```bash
curl -s -X POST "https://myclaw.chocwell.com/api/v1/external/skill-runs" \
  -H "Authorization: Bearer <external_api_key>" \
  -H "Idempotency-Key: $(uuidgen)" \
  -F 'request={
    "external_skill_id":"insurance_appeal.v2",
    "input":{"input_text":"医保违规通知原文..."},
    "options":{"mode":"production","client_reference_id":"ZY0010000007122"}
  };type=application/json' \
  -F "case_1=@/path/to/ENC.sqlite;type=application/octet-stream"
```

## 4. 创建任务返回

创建成功后，接口返回任务 ID。此时任务通常仍处于排队或执行前状态。

```json
{
  "external_run_id": "49455b49-48a6-4188-b67b-61a53199ae05",
  "external_skill_id": "insurance_appeal.v2",
  "status": "accepted",
  "idempotent_replay": false,
  "created_at": "2026-06-01T10:00:00Z"
}
```

字段说明：

| 字段 | 说明 |
| --- | --- |
| `external_run_id` | 外部任务 ID，用于查询任务状态和结果 |
| `external_skill_id` | 本次调用的接口 ID |
| `status` | 创建后的初始状态，通常为 `accepted` |
| `idempotent_replay` | 是否为幂等重放返回。若为 `true`，表示本次创建请求复用了旧 `Idempotency-Key`，平台返回的是第一次创建任务的响应，没有创建新任务 |
| `created_at` | 任务创建时间 |

## 5. 查询任务结果

```http
GET /external/skill-runs/{external_run_id}
```

示例：

```bash
curl -s "https://myclaw.chocwell.com/api/v1/external/skill-runs/<external_run_id>" \
  -H "Authorization: Bearer <external_api_key>" | python3 -m json.tool
```

任务状态：

| 状态 | 说明 |
| --- | --- |
| `accepted` | 已接收，等待执行 |
| `running` | 正在执行 |
| `succeeded` | 执行成功 |
| `failed` | 执行失败 |
| `cancelled` | 已取消 |

建议调用方每 2-5 秒轮询一次，直到状态进入 `succeeded`、`failed` 或 `cancelled`。

## 6. 成功结果结构

成功时，外层 `status` 为 `succeeded`，`result` 为医保申诉业务 JSON 本体。

```json
{
  "external_run_id": "49455b49-48a6-4188-b67b-61a53199ae05",
  "external_skill_id": "insurance_appeal.v2",
  "status": "succeeded",
  "result": {
    "schema_version": "yibao_appeal_result/v1",
    "status": "succeeded",
    "mode": "comprehensive",
    "source_kind": "structured",
    "case_summary": {},
    "notice_points": [],
    "findings": [],
    "appeal_items": [],
    "reconciliation": [],
    "evidence": [],
    "report_markdown": "...",
    "warnings": []
  },
  "error": null,
  "cancel_guarantee": {
    "accepted": "guaranteed",
    "running_db_state": "best_effort",
    "running_compute": "none"
  },
  "created_at": "...",
  "started_at": "...",
  "completed_at": "..."
}
```

注意：当前 `insurance_appeal.v2` 的 `result` 直接是 `yibao_appeal_result/v1` JSON，不再额外包一层 `output_json`。

## 7. result 顶层字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema_version` | string | 固定为 `yibao_appeal_result/v1` |
| `status` | string | 业务结果状态 |
| `mode` | string | 运行模式，如 `comprehensive`、`self_audit`、`appeal_text` |
| `source_kind` | string | 输入来源类型，如 `structured`、`text` |
| `case_summary` | object | 病例摘要 |
| `notice_points` | array | 从医保违规通知中拆解出的争议点 |
| `findings` | array | 自查/规则判定结果 |
| `appeal_items` | array | 申诉点分析结果，调用方重点消费 |
| `reconciliation` | array | 确定性对账过程和证据 |
| `evidence` | array | 全局证据列表 |
| `report_markdown` | string | 面向人工阅读的 Markdown 报告 |
| `warnings` | array | 警告信息 |

## 8. case_summary 字段

```json
{
  "encounter_id": "ZY0010000007122",
  "encounter_type": "住院",
  "patient_name": "张三",
  "gender": "男",
  "age": 13,
  "region": ""
}
```

字段可能因输入数据缺失而为空字符串或 `null`。

## 9. notice_points 字段

`notice_points` 表示从医保违规通知中解析出的争议点。

```json
{
  "point_id": "P1",
  "raw_text": "医保违规通知原文片段",
  "notice_text": "医保违规通知原文片段",
  "alleged_item": "贝米肝素钠注射液",
  "alleged_code": null,
  "alleged_count": null,
  "alleged_date": null,
  "alleged_violation_type": "药品儿童禁用",
  "dispute_label": "药品儿童禁用",
  "parse_status": null,
  "involved_items": [],
  "matched_items": [],
  "keywords": [],
  "note": null
}
```

## 10. appeal_items 字段

`appeal_items` 是调用方最应关注的申诉点列表。

```json
{
  "point_id": "P1",
  "alleged_item": "贝米肝素钠注射液",
  "support_status": "partial_support",
  "reasoning": "程序判断依据",
  "suggested_argument": "可用于正式申诉的论点；若不适合申诉可为 null",
  "simulated": false,
  "simulated_argument": null,
  "simulation_notice": null,
  "evidence_ids": ["EV-xxx"],
  "evidence": [],
  "policy_basis": {
    "rule_id": null,
    "basis": null
  },
  "policy_limit": null,
  "next_action": "下一步建议",
  "required_materials": ["需补充的材料"],
  "risk_note": null,
  "simulated_materials": []
}
```

### 10.1 support_status 枚举

| 取值 | 说明 |
| --- | --- |
| `strong_support` | 证据较强，支持申诉 |
| `partial_support` | 部分支持申诉，仍需人工复核或补材料 |
| `risk_for_appeal` | 当前事实对申诉不利，不建议直接申诉 |
| `insufficient_info` | 信息不足，无法判断 |

### 10.2 suggested_argument 说明

`suggested_argument` 是可用于申诉材料的建议论点，但它可能为 `null`。

常见为 `null` 的情况：

- `support_status = risk_for_appeal`
- 证据不足，不适合形成正式申诉依据
- 仅生成了训练/启发用的 `simulated_argument`

调用方不应只用 `suggested_argument` 判断任务是否成功，应结合：

- `support_status`
- `reasoning`
- `next_action`
- `required_materials`
- `risk_note`
- `evidence`

## 11. reconciliation 字段

`reconciliation` 是程序的确定性对账过程，适合调用方做证据识别、标注、复核和质检。

```json
{
  "point_id": "P1",
  "check_id": "P1-count",
  "check_type": "count",
  "status": "valid",
  "discrepancy": false,
  "claimed_count": 6,
  "actual_count": 6,
  "policy_limit_count": 5,
  "policy_basis_status": "basis_missing",
  "count_scope": "per_visit",
  "date_range": null,
  "claimed_mi_code": "xxx",
  "actual_mi_code": "xxx",
  "rule_id": null,
  "rule_applicability_status": null,
  "matched_fee_item_ids": [],
  "source_evidence_ids": [],
  "source_evidence": [],
  "db_proof": "数据库核对说明",
  "absence_checked": null,
  "match_criteria": null,
  "charge_summary": null,
  "detail": "通知称per_visit 6次，病历 6次；通知同时声称政策上限为5次，但本地规则库未命中该上限依据",
  "discount_status": null,
  "actual_discount_applied": null,
  "actual_discount_summary": null,
  "involved_items": []
}
```

常见 `check_type` 如下。该字段是开放枚举，调用方应对未知 `check_type` 做容错处理。

| check_type | 说明 |
| --- | --- |
| `existence` | 项目是否存在 |
| `count` | 次数核对 |
| `rule_applicability` | 政策/规则适用性核对 |
| `same_incision_discount` | 同切口同台手术折价核对 |
| `same_type_overlap` | 同类型项目同日重叠核对 |
| `charge_summary` | 收费净额/冲销核对 |

示例语义：

- 实际收费 6 次
- 通知声称上限 5 次
- 但本地规则库未命中“上限 5 次”的政策依据
- 正向金额、负向金额、最终净额、是否全额冲销

## 12. evidence 字段

`evidence` 包含病历、费用、违规通知、政策或确定性对账过程中的证据。

```json
{
  "evidence_id": "EV-xxx",
  "evidence_type": "fee_item",
  "excerpt": "原文或数据库证明片段",
  "location": "fee_item",
  "source_table": "fee_item",
  "source": "reconciliation",
  "metadata": {}
}
```

调用方可用 `appeal_items[].evidence_ids`、`appeal_items[].evidence`、`reconciliation[].source_evidence_ids`、`reconciliation[].source_evidence` 做证据定位和标注。

## 13. warnings 字段

`warnings` 用于提示结果中的特殊情况。

例如存在模拟申诉论点时：

```json
{
  "code": "SIMULATED_ARGUMENT_PRESENT",
  "point_id": "P1",
  "message": "simulated_argument 仅供医生训练/参考，不代表已核实事实，不得作为真实证据或正式申诉依据。"
}
```

调用方不得将 `simulated_argument` 当作正式证据或正式申诉依据。

## 14. 失败返回

失败时，外层 `status` 为 `failed`，`result` 为 `null`，错误信息在 `error` 中。

```json
{
  "external_run_id": "49455b49-48a6-4188-b67b-61a53199ae05",
  "external_skill_id": "insurance_appeal.v2",
  "status": "failed",
  "result": null,
  "error": {
    "code": "INTERNAL_RUN_FAILED",
    "message": "internal review failed"
  },
  "cancel_guarantee": {
    "accepted": "guaranteed",
    "running_db_state": "best_effort",
    "running_compute": "none"
  },
  "created_at": "...",
  "started_at": "...",
  "completed_at": "..."
}
```

常见错误：

| code | 说明 |
| --- | --- |
| `REQUEST_VALIDATION_FAILED` | 请求格式、文件类型、文件数量不符合要求 |
| `UNAUTHORIZED` | API Key 无效 |
| `EXPOSURE_NOT_FOUND` | external_skill_id 不可用 |
| `EXTERNAL_CAPACITY_EXCEEDED` | 当前并发容量满 |
| `INTERNAL_RUN_FAILED` | 内部审核失败 |
| `RESULT_ARTIFACT_MISSING` | 结果文件缺失 |
| `RESULT_ARTIFACT_SCHEMA_MISMATCH` | 结果 schema 与接口契约不一致 |

## 15. 取消任务

```http
POST /external/skill-runs/{external_run_id}/cancel
```

取消任务返回同样的外层任务结构。当前医保申诉接口的取消保证为：

```json
{
  "accepted": "guaranteed",
  "running_db_state": "best_effort",
  "running_compute": "none"
}
```

## 16. 调用方对接建议

1. 固定使用 `external_skill_id = insurance_appeal.v2`。
2. 不要使用旧的 `insurance_appeal.v1`。
3. 每次希望重新执行任务时，都必须使用新的 `Idempotency-Key`；同一病例重跑也不能复用旧 key。
4. `Idempotency-Key` 不能只填病例号或患者 ID；推荐使用 `insurance-appeal-<uuid>`，或 `appeal-<病例号>-<时间戳>-<uuid短串>`。
5. 轮询间隔建议 2-5 秒。
6. 成功时主要消费：
   - `result.appeal_items`
   - `result.reconciliation`
   - `result.evidence`
   - `result.report_markdown`
7. `suggested_argument = null` 不代表任务失败，应结合 `support_status`、`reasoning`、`next_action`、`required_materials` 判断下一步动作。
8. 正式申诉材料优先使用 `support_status = strong_support` 或 `partial_support` 且已绑定证据的条目。
9. `risk_for_appeal` 表示当前事实对申诉不利，不建议直接形成正式申诉。
10. `insufficient_info` 表示信息不足，应补充材料后再判断。

## 17. 与其他 skill 的统一返回关系

外部 API 的外层任务结构在不同 skill 间保持一致：

```json
{
  "external_run_id": "...",
  "external_skill_id": "...",
  "status": "accepted|running|succeeded|failed|cancelled",
  "result": {},
  "error": null,
  "cancel_guarantee": {},
  "created_at": "...",
  "started_at": "...",
  "completed_at": "..."
}
```

不同 skill 的差异在 `result` 内部业务 JSON。调用方应根据 `external_skill_id` 或 `result.schema_version` 选择对应解析逻辑。

注意：旧 exposure 或旧接口版本可能仍使用历史输出契约。当前医保申诉调用方应以 `insurance_appeal.v2` 为准。
