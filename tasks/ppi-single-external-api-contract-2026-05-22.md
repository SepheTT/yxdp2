# PPI-Single 点评外部 API 输入输出协议

文档版本：2026-05-22 rev.2
适用技能：PPI-Single点评
适配器：`clinical_prescription_review`
结果协议：`record_findings_v1`
兼容性说明：本版在 `findings[]` 内新增 `conclusion` 与 `action_recommendation`。`result_schema_version` 仍为 `record_findings_v1`；旧调用方继续读取 `recommendation` 时会得到与 `conclusion` 相同的明确结论。`recommendation = conclusion` 是过渡兼容策略，新接入方应尽快改读 `conclusion` 展示结论、改读 `action_recommendation` 展示建议动作；下一次结果协议大版本或正式 deprecation 公告后，`recommendation` 可恢复为建议动作语义。

## 1. 接口概览

PPI-Single 点评用于接收外部系统提交的结构化处方 JSON。一次任务可包含 1 条或多条处方记录，系统异步受理任务，调用方通过任务 ID 轮询结果。

当前版本不接收 Excel、PDF 或其它文件。请求体必须是 JSON。

| 能力 | 说明 |
|---|---|
| 输入方式 | JSON body |
| 文件上传 | 不支持 |
| 单次提交 | `records[]` 中 1 条或多条处方 |
| 返回方式 | 异步受理 + 轮询查询 |
| 结果粒度 | 按 `record_id` 返回每条处方的点评结果 |
| 证据约束 | 非 `insufficient_info` 问题必须有证据；缺证据的问题会以 `finding_status=blocked` 返回 |

### 1.1 本版输出字段变化

本版重点调整 `findings[]` 中“结论/建议”相关字段，方便调用方直接展示明确判断：

| 字段 | 展示建议 | 说明 |
|---|---|---|
| `conclusion` | 主展示字段，建议标签为“结论” | 明确判断结论，例如“患者诊断为 xxx，处方含 PPI yyy；当前诊断/医嘱与 PPI 支持适应证未匹配，判定为 PPI 适应证需复核”。 |
| `recommendation` | 兼容旧字段，不建议再显示为“建议” | 对 PPI-Single 内置规则，该字段与 `conclusion` 保持一致，用于兼容已经读取 `recommendation` 的旧调用方。 |
| `action_recommendation` | 可选展示，标签可为“建议动作” | 原先泛化的复核/处理建议，例如“请结合说明书蒸馏的给药方案复核剂量、频次、疗程”。 |
| `trigger_reason` | 可选展示，标签可为“触发原因” | 更细粒度说明规则为什么触发，通常包含实际值、期望值或命中条件。 |
| `actual` / `expected` / `violations` | 适合结构化详情页展示 | 保存实际处方、规则期望值和具体超界/缺失项。 |

当 `finding_status=blocked` 时，系统不会输出明确临床结论：`summary`、`conclusion`、`recommendation`、`trigger_reason` 只返回证据不足阻断文本，`actual`、`expected`、`violations` 置空。

## 2. 地址、认证与公共 Header

### 2.1 API 地址

生产或中间环境请使用部署方提供的网关地址，例如：

```text
https://<deployment-domain>/api/v1
```

本文示例使用 `$API_BASE` 表示该前缀。本机开发或联调地址由部署方另行提供，不应作为生产调用地址。

### 2.2 认证

所有外部接口都需要 API Key：

```http
Authorization: Bearer <external-api-key>
```

若 API Key 无效、停用、租户未启用或无权限，接口会返回 `401/403`。

### 2.3 幂等 Header

创建任务时必须传入防重复请求键：

```http
Idempotency-Key: <caller-generated-unique-key>
```

建议规则：

- 同一次请求因为网络超时重试时，保持同一个 `Idempotency-Key`。
- 如果请求内容变了，必须更换新的 `Idempotency-Key`。
- 同一个 `Idempotency-Key` 只能用于同一个 `external_skill_id`。
- 如果同一个 `Idempotency-Key` 搭配不同请求体重复提交，系统会返回第一次请求的受理响应，并在内部记录 replay mismatch；调用方应避免这种用法。

## 3. 创建点评任务

### 3.1 请求

```http
POST $API_BASE/external/skill-runs
Content-Type: application/json
Authorization: Bearer <external-api-key>
Idempotency-Key: platform-ppi-single-json-v1-case-001
```

### 3.2 请求体结构

```json
{
  "external_skill_id": "ppi_single.v1",
  "input": {
    "job_id": "platform-ppi-single-json-v1-case-001",
    "user_id": "hospital-platform-user-001",
    "profile_codes": ["comprehensive"],
    "records": [
      {
        "record_id": "rx-record-001",
        "row_index": 1,
        "prescription_no": "53416",
        "patient": {
          "id": "c0983814",
          "name": "患者姓名",
          "gender": "女",
          "age": 27
        },
        "department": "消化内科门诊",
        "doctor_name": "医生姓名",
        "diagnosis": ["食管炎"],
        "visit_type": "门诊",
        "drugs": [
          {
            "drug_id": "drug-001",
            "drug_name": "艾司奥美拉唑肠溶胶囊",
            "spec": "20mg",
            "dose": 20,
            "dose_unit": "mg",
            "frequency": "qd",
            "freq_per_day": 1,
            "route": "口服",
            "days": 14,
            "quantity": "14",
            "raw_drug": {}
          }
        ],
        "raw_record": {}
      }
    ]
  },
  "options": {
    "mode": "production",
    "client_reference_id": "platform-ppi-single-json-v1-case-001"
  }
}
```

说明：

- `external_skill_id` 由开放 API 配置提供。本文示例使用 `ppi_single.v1`；若实际配置为其它 ID，请以开放配置中的 ID 为准。
- `input.records[]` 是唯一支持的处方输入形态。
- 不要使用 `input_text` 传处方 JSON。
- 不要上传文件。

### 3.3 curl 示例

```bash
curl --max-time 300 -X POST "$API_BASE/external/skill-runs" \
  -H "Authorization: Bearer <external-api-key>" \
  -H "Idempotency-Key: platform-ppi-single-json-v1-case-001" \
  -H "Content-Type: application/json" \
  -d '{
    "external_skill_id": "ppi_single.v1",
    "input": {
      "job_id": "platform-ppi-single-json-v1-case-001",
      "user_id": "hospital-platform-user-001",
      "profile_codes": ["comprehensive"],
      "records": [
        {
          "record_id": "rx-record-001",
          "row_index": 1,
          "prescription_no": "53416",
          "patient": {
            "id": "c0983814",
            "name": "患者姓名",
            "gender": "女",
            "age": 27
          },
          "department": "消化内科门诊",
          "doctor_name": "医生姓名",
          "diagnosis": ["食管炎"],
          "visit_type": "门诊",
          "drugs": [
            {
              "drug_id": "drug-001",
              "drug_name": "艾司奥美拉唑肠溶胶囊",
              "spec": "20mg",
              "dose": 20,
              "dose_unit": "mg",
              "frequency": "qd",
              "freq_per_day": 1,
              "route": "口服",
              "days": 14,
              "quantity": "14",
              "raw_drug": {}
            }
          ],
          "raw_record": {}
        }
      ]
    },
    "options": {
      "mode": "production",
      "client_reference_id": "platform-ppi-single-json-v1-case-001"
    }
  }'
```

## 4. 输入字段说明

### 4.1 顶层字段

| 字段 | 类型 | 必填 | 说明 |
|---|---:|---:|---|
| `external_skill_id` | string | 是 | 外部技能 ID，由开放 API 配置提供。示例为 `ppi_single.v1`。 |
| `input` | object | 是 | PPI-Single 点评输入。 |
| `options` | object | 否 | 调用选项。 |
| `options.mode` | string | 否 | 当前建议固定为 `production`。 |
| `options.client_reference_id` | string | 否 | 调用方业务流水号，用于双方日志对账；不参与幂等判断。 |

### 4.2 `input` 字段

| 字段 | 类型 | 必填 | 说明 |
|---|---:|---:|---|
| `job_id` | string | 否 | 调用方任务 ID 或批次 ID。会原样返回。 |
| `user_id` | string | 否 | 调用方用户 ID。会原样返回。 |
| `profile_codes` | array<string> | 否 | 点评 profile。当前建议传 `["comprehensive"]`。 |
| `records` | array<object> | 是 | 处方记录数组，必须非空。 |

### 4.3 `records[]` 字段

| 字段 | 类型 | 必填 | 说明 |
|---|---:|---:|---|
| `record_id` | string | 是 | 处方记录唯一 ID。同一次请求内必须唯一。结果按此字段回填。 |
| `row_index` | number/string/null | 否 | 调用方原始行号或序号。 |
| `prescription_no` | string | 否 | 处方号，用于人工核对。 |
| `patient` | object | 否 | 患者信息。 |
| `patient.id` | string | 否 | 患者 ID。 |
| `patient.name` | string | 否 | 患者姓名。 |
| `patient.gender` | string | 否 | 性别。 |
| `patient.age` | number/string | 否 | 年龄。 |
| `department` | string | 否 | 科室。 |
| `doctor_name` | string | 否 | 医生姓名。 |
| `diagnosis` | array<string> | 否 | 诊断列表。适应证判断强烈建议提供。 |
| `visit_type` | string | 否 | 就诊类型，例如 `门诊`、`住院`、`急诊`。 |
| `drugs` | array<object> | 是 | 药品医嘱数组，必须非空。 |
| `raw_record` | object | 否 | 原始记录，可放调用方自有字段。 |

### 4.4 `drugs[]` 字段

| 字段 | 类型 | 必填 | 说明 |
|---|---:|---:|---|
| `drug_id` | string | 否 | 药品记录 ID。建议填写，便于定位原始医嘱。 |
| `drug_name` | string | 是 | 药品名称。必须填写。 |
| `spec` | string | 否 | 规格。 |
| `dose` | number/string | 否 | 单次剂量数值。 |
| `dose_unit` | string | 否 | 单次剂量单位，例如 `mg`、`ml`。 |
| `frequency` | string | 否 | 频次文本，例如 `qd`、`bid`、`tid`。 |
| `freq_per_day` | number | 否 | 每日次数。 |
| `route` | string | 否 | 给药途径，例如 `口服`、`静脉滴注`。 |
| `days` | number/string/null | 否 | 用药天数或疗程。 |
| `quantity` | string | 否 | 数量。 |
| `raw_drug` | object | 否 | 原始药品字段，可放调用方自有字段。 |

### 4.5 最小校验规则

系统会在受理前执行以下硬校验：

- `input` 必须是 JSON object。
- `input.records` 必须是非空数组。
- 每条 `records[]` 必须是 object。
- 每条 `records[].record_id` 必填，且同一请求内唯一。
- 每条 `records[].drugs` 必须是非空数组。
- 每条 `records[].drugs[]` 必须是 object。
- 每条 `records[].drugs[].drug_name` 必填。
- `clinical_prescription_review` 不接收任何文件。

## 5. 创建任务返回

创建任务成功后，系统返回异步任务 ID。

```json
{
  "external_run_id": "4c55ef21-12f2-4f66-bccb-4eb3634d22c4",
  "external_skill_id": "ppi_single.v1",
  "status": "accepted",
  "idempotent_replay": false,
  "created_at": "2026-05-22T10:30:00+08:00"
}
```

字段说明：

| 字段 | 类型 | 说明 |
|---|---:|---|
| `external_run_id` | string | 外部任务 ID。后续查询使用它，也可视为 `task_id`。 |
| `external_skill_id` | string | 外部技能 ID。 |
| `status` | string | 外部任务状态。创建成功时为 `accepted`。 |
| `idempotent_replay` | boolean | 是否为幂等重放返回。 |
| `created_at` | string | 创建时间。 |

## 6. 查询点评结果

### 6.1 请求

```http
GET $API_BASE/external/skill-runs/{external_run_id}
Authorization: Bearer <external-api-key>
```

curl 示例：

```bash
curl --max-time 300 -X GET "$API_BASE/external/skill-runs/4c55ef21-12f2-4f66-bccb-4eb3634d22c4" \
  -H "Authorization: Bearer <external-api-key>"
```

### 6.2 查询返回外层结构

```json
{
  "external_run_id": "4c55ef21-12f2-4f66-bccb-4eb3634d22c4",
  "external_skill_id": "ppi_single.v1",
  "status": "succeeded",
  "result": {
    "result_schema_version": "record_findings_v1",
    "task_id": "4c55ef21-12f2-4f66-bccb-4eb3634d22c4",
    "job_id": "platform-ppi-single-json-v1-case-001",
    "user_id": "hospital-platform-user-001",
    "status": "completed",
    "progress": 100,
    "record_count": 1,
    "completed_count": 1,
    "failed_count": 0,
    "finding_count": 1,
    "records": [],
    "error_code": null,
    "error_message": null,
    "retryable": false,
    "updated_at": "2026-05-22T10:31:00+08:00"
  },
  "error": null,
  "cancel_guarantee": {
    "accepted": "guaranteed",
    "running_db_state": "best_effort",
    "running_compute": "best_effort"
  },
  "created_at": "2026-05-22T10:30:00+08:00",
  "started_at": "2026-05-22T10:30:05+08:00",
  "completed_at": "2026-05-22T10:31:00+08:00"
}
```

调用方主要读取 `result`。外层 `status` 是平台任务状态，内层 `result.status` 是 PPI-Single 结果状态。

## 7. `result` 结果结构

### 7.1 顶层字段

| 字段 | 类型 | 说明 |
|---|---:|---|
| `result_schema_version` | string | 固定为 `record_findings_v1`。 |
| `task_id` | string | 与外层 `external_run_id` 相同。 |
| `job_id` | string/null | 请求中的 `input.job_id`。 |
| `user_id` | string/null | 请求中的 `input.user_id`。 |
| `status` | string | 结果状态：`accepted`、`processing`、`completed`、`failed`、`expired`、`cancelled`。 |
| `progress` | integer | 进度。`accepted=0`，`processing=50`，终态为 `100`。 |
| `record_count` | integer | 输入处方记录数。 |
| `completed_count` | integer | 完成记录数。 |
| `failed_count` | integer | 失败、过期或取消的记录数。 |
| `finding_count` | integer | 全部记录的问题总数。 |
| `records` | array<object> | 每条处方的点评结果。 |
| `error_code` | string/null | 任务级错误码。成功时为 null。 |
| `error_message` | string/null | 任务级错误信息。成功时为 null。 |
| `retryable` | boolean | 当前固定为 false。 |
| `updated_at` | string/null | 更新时间。 |

### 7.2 `result.status` 状态枚举

| 状态 | 是否终态 | 说明 |
|---|---:|---|
| `accepted` | 否 | 已接收任务，尚未开始或刚进入队列。 |
| `processing` | 否 | 正在点评，调用方继续轮询。 |
| `completed` | 是 | 点评完成，`records[].findings` 为最终问题列表。无问题时为空数组。 |
| `failed` | 是 | 任务失败，查看 `error_code`、`error_message`。 |
| `expired` | 是 | 任务过期或 worker 心跳超时，调用方应重新提交。 |
| `cancelled` | 是 | 任务已取消。 |

## 8. 单条处方结果 `records[]`

```json
{
  "record_id": "rx-record-001",
  "row_index": 1,
  "prescription_no": "53416",
  "patient_id": "c0983814",
  "status": "completed",
  "findings": [],
  "error_code": null,
  "error_message": null,
  "retryable": false
}
```

字段说明：

| 字段 | 类型 | 说明 |
|---|---:|---|
| `record_id` | string | 与输入 `records[].record_id` 对应。 |
| `row_index` | number/string/null | 输入行号或序号。 |
| `prescription_no` | string/null | 处方号。 |
| `patient_id` | string/null | 患者 ID。 |
| `status` | string | `completed`、`failed`、`expired`、`cancelled`。 |
| `findings` | array<object> | 该处方的问题列表。无问题时为空数组。 |
| `error_code` | string/null | 记录级错误码。 |
| `error_message` | string/null | 记录级错误信息。 |
| `retryable` | boolean | 当前固定为 false。 |

常见记录级错误：

| error_code | 说明 |
|---|---|
| `RECORD_SKIPPED_BY_PARSER` | 该处方未形成可点评药品行，请检查 `drugs` 与 `drug_name`。 |

## 9. 问题结构 `findings[]`

### 9.1 示例

```json
{
  "finding_id": "rx-record-001::ppi_dose_route_frequency_required_v1::dose_route_frequency",
  "finding_status": "issue",
  "dimension": "用法用量",
  "rule_id": "ppi_dose_route_frequency_required_v1",
  "severity": "medium",
  "title": "PPI 用法用量需复核",
  "summary": "处方含 PPI「艾司奥美拉唑镁肠溶片」；实际为药品艾司奥美拉唑镁肠溶片，归一化药品艾司奥美拉唑，单次剂量20mg，频次qd，给药途径口服，疗程28天；期望为单次剂量40mg；命中原因：单次剂量20mg超出期望40mg；日剂量20mg超出期望40mg，判定为 PPI 用法用量需复核。",
  "conclusion": "处方含 PPI「艾司奥美拉唑镁肠溶片」；实际为药品艾司奥美拉唑镁肠溶片，归一化药品艾司奥美拉唑，单次剂量20mg，频次qd，给药途径口服，疗程28天；期望为单次剂量40mg；命中原因：单次剂量20mg超出期望40mg；日剂量20mg超出期望40mg，判定为 PPI 用法用量需复核。",
  "trigger_reason": "单次剂量20mg超出期望40mg；日剂量20mg超出期望40mg",
  "actual": {
    "drug": "艾司奥美拉唑镁肠溶片",
    "normalized_drug": "艾司奥美拉唑",
    "dose": "20mg",
    "frequency": "qd",
    "route": "oral",
    "duration": "28天",
    "diluent": "",
    "infusion_minutes": "",
    "reconstitution_elapsed_hours": ""
  },
  "expected": {
    "single_dose": "40mg"
  },
  "violations": [
    {
      "op": "dose_outside_range",
      "actual": {
        "drug": "艾司奥美拉唑镁肠溶片",
        "normalized_drug": "艾司奥美拉唑",
        "dose": "20mg",
        "frequency": "qd",
        "route": "oral",
        "duration": "28天"
      },
      "expected": {
        "single_dose": "40mg"
      },
      "reason": "单次剂量20mg超出期望40mg",
      "matched_prescription_ids": ["53416"]
    },
    {
      "op": "daily_dose_outside_range",
      "actual": {
        "drug": "艾司奥美拉唑镁肠溶片",
        "normalized_drug": "艾司奥美拉唑",
        "dose": "20mg",
        "frequency": "qd",
        "route": "oral",
        "duration": "28天",
        "daily_dose": "20mg"
      },
      "expected": {
        "daily_dose": "40mg"
      },
      "reason": "日剂量20mg超出期望40mg",
      "matched_prescription_ids": ["53416"]
    }
  ],
  "recommendation": "处方含 PPI「艾司奥美拉唑镁肠溶片」；实际为药品艾司奥美拉唑镁肠溶片，归一化药品艾司奥美拉唑，单次剂量20mg，频次qd，给药途径口服，疗程28天；期望为单次剂量40mg；命中原因：单次剂量20mg超出期望40mg；日剂量20mg超出期望40mg，判定为 PPI 用法用量需复核。",
  "action_recommendation": "请结合说明书蒸馏的给药方案，复核给药途径、单次剂量、频次、日剂量、疗程及注射给药约束后，再判断 PPI 用法用量是否合理。",
  "evidence": [
    {
      "source_type": "table_cell",
      "doc_title": "table_cell",
      "doc_version": "uploaded",
      "quote_text": "20mg"
    },
    {
      "source_type": "kb",
      "doc_title": "PPI_说明书包_精简版_20260511/埃索美拉唑.md",
      "doc_version": "structured_asset",
      "paragraph_id": "用法用量",
      "section": "用法用量",
      "quote_text": "艾司奥美拉唑 糜烂性反流性食管炎治疗：单次剂量40mg，频次每日1次，途径oral，疗程4周；未愈或持续症状可再治疗4周",
      "quote_hash": "sha256:6faa6bb24ad3bdab829bf718e74ea20fa8b9337f8cace1ffb8d899e073557a47",
      "structured_asset_ref": {
        "asset_type": "dose_regimen",
        "asset_id": "esomeprazole_oral_erosive_reflux_adult_v1"
      }
    }
  ],
  "error_code": null,
  "error_message": null
}
```

### 9.2 字段说明

| 字段 | 类型 | 说明 |
|---|---:|---|
| `finding_id` | string | 问题 ID。 |
| `finding_status` | string | `issue`、`blocked`、`insufficient_info`。 |
| `dimension` | string | 点评维度，例如 `适应证`、`药物选择`、`重复用药`、`用法用量`、`相互作用`。 |
| `rule_id` | string/null | 命中规则 ID。 |
| `severity` | string/null | 严重度，例如 `low`、`medium`、`high`。 |
| `title` | string/null | 问题标题。PPI-Single 对内置 PPI 规则返回中文标题。 |
| `summary` | string/null | 问题摘要。PPI-Single 内置规则通常与 `conclusion` 一致，便于旧展示页直接显示明确结论。 |
| `conclusion` | string/null | 明确判断结论。建议调用方优先展示此字段，标签可命名为“结论”。例如“患者诊断为 xxx，处方含 PPI yyy；当前诊断/医嘱与 PPI 支持适应证未匹配，判定为 PPI 适应证需复核”。 |
| `trigger_reason` | string | 触发原因，说明命中了什么规则、实际值与期望值如何不一致。 |
| `actual` | object | 实际处方信息。字段随规则类型变化。 |
| `expected` | object | 规则期望值。字段随规则类型变化。 |
| `violations` | array<object> | 具体超界或不一致项。结构随规则类型变化。 |
| `recommendation` | string/object/array/null | 兼容字段。PPI-Single 内置 PPI 规则中，该字段与 `conclusion` 保持一致，避免旧调用方仍展示泛化建议。这是过渡策略；调用方应迁移到 `conclusion` + `action_recommendation`。 |
| `action_recommendation` | string/object/array/null | 后续处理建议。若调用方需要展示“建议动作”，请读取此字段。 |
| `evidence` | array<object> | 证据列表。 |
| `error_code` | string/null | 问题级错误码。 |
| `error_message` | string/null | 问题级错误信息。 |

### 9.3 `actual` 与 `expected`

`actual`、`expected` 是结构化对象，不保证所有规则都有相同字段。调用方应按 key 读取，不要假设固定字段全集。

常见字段包括：

| 字段 | 可能出现位置 | 说明 |
|---|---|---|
| `drug` | `actual` | 原处方药品名称。 |
| `normalized_drug` | `actual` | 系统归一化后的药品名称。 |
| `dose` | `actual` | 实际单次剂量。 |
| `daily_dose` | `actual` | 实际日剂量。 |
| `frequency` | `actual` | 实际频次。 |
| `route` | `actual` | 实际给药途径，可能是归一化值，如 `oral`。 |
| `duration` | `actual` | 实际疗程。 |
| `single_dose` | `expected` | 期望单次剂量。 |
| `daily_dose` | `expected` | 期望日剂量。 |
| `duration` | `expected` | 期望疗程。 |
| `components` | `expected` | 期望方案组成，例如 Hp 根除方案组成。 |

### 9.4 `violations[]`

`violations[]` 是更细粒度的触发明细。常见字段：

| 字段 | 类型 | 说明 |
|---|---:|---|
| `op` | string | 触发的规则操作，例如 `dose_outside_range`、`daily_dose_outside_range`、`duration_outside_range`。 |
| `actual` | object | 本条 violation 对应的实际值。 |
| `expected` | object | 本条 violation 对应的期望值。 |
| `reason` | string | 人可读的触发原因。 |
| `matched_prescription_ids` | array<string> | 命中的处方号或处方标识。 |

调用方不要假设 `violations[]` 一定只有一条。同一处方可能同时命中单次剂量、日剂量、疗程、给药途径等多个条件。

### 9.5 `finding_status` 说明

| 状态 | 说明 |
|---|---|
| `issue` | 已形成有效问题，并有证据支撑。 |
| `blocked` | 命中了问题，但缺少必要证据锚点，按证据约束阻断。 |
| `insufficient_info` | 信息不足，无法形成确定判断。 |

当 `finding_status=blocked` 时：

- `evidence` 会返回空数组。
- `error_code` 为 `EVIDENCE_BLOCKED`。
- `error_message` 为阻断原因。
- `summary`、`conclusion`、`recommendation` 仅返回“证据不足已阻断”类非临床判断文本；`actual`、`expected`、`violations` 会置空，避免缺证据问题输出黑盒结论。

blocked 问题示例：

```json
{
  "finding_id": "finding-002",
  "finding_status": "blocked",
  "dimension": "适应证",
  "rule_id": "ppi_indication_required_v1",
  "severity": "high",
  "title": "证据不足已阻断",
  "summary": "该问题缺少必要证据锚点，已按证据约束阻断。",
  "conclusion": "该问题缺少必要证据锚点，已按证据约束阻断。",
  "trigger_reason": "该问题缺少必要证据锚点，已按证据约束阻断。",
  "actual": {},
  "expected": {},
  "violations": [],
  "recommendation": "该问题缺少必要证据锚点，已按证据约束阻断。",
  "action_recommendation": null,
  "evidence": [],
  "error_code": "EVIDENCE_BLOCKED",
  "error_message": "该问题缺少必要证据锚点，已按证据约束阻断。"
}
```

## 10. 证据结构 `evidence[]`

### 10.1 知识库证据示例

```json
{
  "source_type": "kb",
  "doc_title": "PPI_说明书包_精简版_20260511/埃索美拉唑.md",
  "doc_version": "structured_asset",
  "paragraph_id": "用法用量",
  "section": "用法用量",
  "quote_text": "艾司奥美拉唑 糜烂性反流性食管炎治疗：单次剂量40mg，频次每日1次，途径oral，疗程4周；未愈或持续症状可再治疗4周",
  "quote_hash": "sha256:6faa6bb24ad3bdab829bf718e74ea20fa8b9337f8cace1ffb8d899e073557a47",
  "structured_asset_ref": {
    "asset_type": "dose_regimen",
    "asset_id": "esomeprazole_oral_erosive_reflux_adult_v1",
    "label": "糜烂性反流性食管炎治疗",
    "doc_title": "PPI_说明书包_精简版_20260511/埃索美拉唑.md",
    "section": "用法用量",
    "paragraph_id": "用法用量",
    "source_type": "drug_label_kb_distillation",
    "quote_hash": "sha256:6faa6bb24ad3bdab829bf718e74ea20fa8b9337f8cace1ffb8d899e073557a47"
  },
  "retrieval_score": 1.27
}
```

### 10.2 处方字段证据示例

```json
{
  "source_type": "table_cell",
  "doc_title": "table_cell",
  "doc_version": "uploaded",
  "quote_text": "20mg"
}
```

说明：

- `source_type="table_cell"` 表示证据来自调用方提交的处方 JSON 字段。
- `source_type="kb"` 表示证据来自知识库、说明书蒸馏资产或临床规则资产。
- `quote_hash` 通常只在结构化资产证据中出现，普通 KB 证据可能没有。
- `structured_asset_ref` 仅在证据可追溯到结构化资产时出现，例如 dose regimen、DDI catalog、Hp regimen 等。
- `source_label`、`citation_label`、`location_text` 是展示辅助字段；当前后端不保证产出，管理端外部调用结果页会由 `source_type`、`doc_title`、`page_no`、`paragraph_id`、`section` 和 `structured_asset_ref` 派生展示文本。
- 管理端外部调用结果页会过滤既没有标题/来源、也没有原文或定位信息的空证据对象，避免展示 `{ "source_type": "kb" }` 这类无审计价值的占位项；原始 API JSON 当前仍按后端结果返回，调用方自行渲染时也应忽略这类空对象。
- 在不改后端投影的当前版本中，`table_cell` 证据通常只能展示处方字段原值，不保证包含上传表格的行号、列号或 sheet 名。
- 如果只剩 seed 规则兜底证据，对外标题会使用中性名称 `PPI 规则筛查参考依据`。
- 对外结果不应出现旧批量技能的参考依据名称。

### 10.3 字段说明

| 字段 | 类型 | 说明 |
|---|---:|---|
| `source_type` | string | `kb` 或 `table_cell`。 |
| `doc_id` | string/null | 知识库文档 ID。可能为空或缺省。 |
| `doc_title` | string/null | 知识库文档标题或证据来源名称。 |
| `doc_version` | string/null | 文档版本或证据类型标记。 |
| `source_label` | string/null | 可选展示标签，例如 `说明书/指南/文献依据`、`处方原始输入`。当前后端不保证产出，缺省时调用方可由 `source_type` 派生。 |
| `citation_label` | string/null | 可选引用标题。当前后端不保证产出，缺省时调用方可使用 `doc_title` 或结构化资产标题。 |
| `location_text` | string/null | 可选人类可读定位，例如章节、页码、段落或处方表格行列。当前后端不保证产出，缺省时调用方可由定位字段派生。 |
| `source_chunk_id` | string/null | 来源 chunk ID。可能为空或缺省。 |
| `page_no` | number/null | 页码。 |
| `paragraph_id` | string/null | 段落 ID。 |
| `section` | string/null | 章节。 |
| `quote_text` | string/null | 证据原文片段或处方字段原值。 |
| `quote_hash` | string/null | 证据片段哈希。仅结构化资产证据通常会有。 |
| `structured_asset_ref` | object/null | 结构化资产引用，例如 regimen、DDI、SUP 风险因素等。 |
| `retrieval_score` | number/null | 检索或证据排序分数。 |

## 11. 常见错误码

### 11.1 创建任务阶段

| error | HTTP | 说明 |
|---|---:|---|
| `REQUEST_VALIDATION_FAILED` | 400 | 请求结构、文件策略或字段不合法。 |
| `INVALID_JSON_SCHEMA` | 400 | `input.records` 等 JSON schema 不合法。 |
| `MISSING_RECORD_ID` | 400 | `records[].record_id` 缺失。 |
| `DUPLICATE_RECORD_ID` | 400 | `records[].record_id` 重复。 |
| `UNAUTHORIZED` | 401 | API Key 无效、缺失或已停用。 |
| `FORBIDDEN` | 403 | 租户或 API Key 无权限访问该技能。 |
| `MODE_NOT_ALLOWED` | 403 | 请求的 `options.mode` 不在 API Key 允许范围内。 |
| `EXTERNAL_SKILL_NOT_FOUND` | 404 | `external_skill_id` 不存在或未开放。 |
| `CONFLICT_SKILL_MISMATCH` | 409 | 同一个 `Idempotency-Key` 曾用于另一个技能。 |

错误响应示例：

```json
{
  "detail": {
    "error": "MISSING_RECORD_ID",
    "message": "records[0].record_id is required."
  }
}
```

认证失败示例：

```json
{
  "detail": {
    "error": "UNAUTHORIZED",
    "message": "invalid external API key"
  }
}
```

### 11.2 查询结果阶段

| error_code | 说明 |
|---|---|
| `TASK_EXPIRED` | 任务过期或外部 worker 心跳超时，请重新提交。 |
| `INTERNAL_RUN_FAILED` | 内部点评任务失败。 |
| `INTERNAL_RUN_BLOCKED` | 内部点评任务因前置条件或证据约束被阻断。 |
| `EVIDENCE_BLOCKED` | 问题缺少必要证据锚点，已阻断。 |
| `RECORD_SKIPPED_BY_PARSER` | 单条处方未形成可点评药品行。 |

## 12. 取消任务

如需取消任务，可调用：

```http
POST $API_BASE/external/skill-runs/{external_run_id}/cancel
Authorization: Bearer <external-api-key>
```

说明：

- 若任务仍在 `accepted` 阶段，取消通常可保证生效。
- 若任务已进入运行中，数据库状态会尽量标记取消，但计算任务可能已经开始，属于 best effort。
- 已完成、失败或过期的任务再次取消不会改变最终结果。

## 13. 调用建议

1. 创建任务后保存 `external_run_id`，作为后续查询的 `task_id`。
2. 建议每 2-5 秒轮询一次查询接口。
3. 当 `result.status` 为 `accepted` 或 `processing` 时继续轮询。
4. 当 `result.status` 为 `completed`、`failed`、`expired` 或 `cancelled` 时停止轮询。
5. 业务侧对账建议同时保存：`job_id`、`record_id`、`prescription_no`、`external_run_id`、`Idempotency-Key`。
6. 无问题处方会返回 `findings: []`，表示点评完成且未发现问题。
7. `blocked` 不等于无问题，而是表示“命中问题但证据不足，系统按证据约束阻断”。
8. 解析 `actual`、`expected`、`violations` 时请按 object/array 处理，不要假设它们是字符串。
9. 展示点评问题时，优先展示 `conclusion`，不要把 `action_recommendation` 当成问题结论。
10. `recommendation` 是兼容字段，PPI-Single 内置规则中与 `conclusion` 一致；新接入方建议直接读取 `conclusion`，并把 `action_recommendation` 作为建议动作展示。
11. `recommendation = conclusion` 仅为过渡兼容策略；下一次结果协议大版本或正式 deprecation 公告后，`recommendation` 可恢复为建议动作语义。
12. 当 `finding_status=blocked` 时，不要把 `conclusion/recommendation` 当成临床结论；此时它们只是证据不足阻断提示。

## 14. 完整成功返回示例

```json
{
  "external_run_id": "4c55ef21-12f2-4f66-bccb-4eb3634d22c4",
  "external_skill_id": "ppi_single.v1",
  "status": "succeeded",
  "result": {
    "result_schema_version": "record_findings_v1",
    "task_id": "4c55ef21-12f2-4f66-bccb-4eb3634d22c4",
    "job_id": "platform-ppi-single-json-v1-case-001",
    "user_id": "hospital-platform-user-001",
    "status": "completed",
    "progress": 100,
    "record_count": 1,
    "completed_count": 1,
    "failed_count": 0,
    "finding_count": 1,
    "records": [
      {
        "record_id": "rx-record-001",
        "row_index": 1,
        "prescription_no": "53416",
        "patient_id": "c0983814",
        "status": "completed",
        "findings": [
          {
            "finding_id": "rx-record-001::ppi_dose_route_frequency_required_v1::dose_route_frequency",
            "finding_status": "issue",
            "dimension": "用法用量",
            "rule_id": "ppi_dose_route_frequency_required_v1",
            "severity": "medium",
            "title": "PPI 用法用量需复核",
            "summary": "处方含 PPI「艾司奥美拉唑镁肠溶片」；实际为单次剂量20mg，频次qd，疗程28天；期望为单次剂量40mg；命中原因：单次剂量20mg超出期望40mg；日剂量20mg超出期望40mg，判定为 PPI 用法用量需复核。",
            "conclusion": "处方含 PPI「艾司奥美拉唑镁肠溶片」；实际为单次剂量20mg，频次qd，疗程28天；期望为单次剂量40mg；命中原因：单次剂量20mg超出期望40mg；日剂量20mg超出期望40mg，判定为 PPI 用法用量需复核。",
            "trigger_reason": "单次剂量20mg超出期望40mg；日剂量20mg超出期望40mg",
            "actual": {
              "drug": "艾司奥美拉唑镁肠溶片",
              "normalized_drug": "艾司奥美拉唑",
              "dose": "20mg",
              "frequency": "qd",
              "route": "oral",
              "duration": "28天"
            },
            "expected": {
              "single_dose": "40mg"
            },
            "violations": [
              {
                "op": "dose_outside_range",
                "actual": {
                  "drug": "艾司奥美拉唑镁肠溶片",
                  "normalized_drug": "艾司奥美拉唑",
                  "dose": "20mg",
                  "frequency": "qd",
                  "route": "oral",
                  "duration": "28天"
                },
                "expected": {
                  "single_dose": "40mg"
                },
                "reason": "单次剂量20mg超出期望40mg",
                "matched_prescription_ids": ["53416"]
              },
              {
                "op": "daily_dose_outside_range",
                "actual": {
                  "drug": "艾司奥美拉唑镁肠溶片",
                  "normalized_drug": "艾司奥美拉唑",
                  "dose": "20mg",
                  "frequency": "qd",
                  "route": "oral",
                  "duration": "28天",
                  "daily_dose": "20mg"
                },
                "expected": {
                  "daily_dose": "40mg"
                },
                "reason": "日剂量20mg超出期望40mg",
                "matched_prescription_ids": ["53416"]
              }
            ],
            "recommendation": "处方含 PPI「艾司奥美拉唑镁肠溶片」；实际为单次剂量20mg，频次qd，疗程28天；期望为单次剂量40mg；命中原因：单次剂量20mg超出期望40mg；日剂量20mg超出期望40mg，判定为 PPI 用法用量需复核。",
            "action_recommendation": "请结合说明书蒸馏的给药方案，复核给药途径、单次剂量、频次、日剂量、疗程及注射给药约束后，再判断 PPI 用法用量是否合理。",
            "evidence": [
              {
                "source_type": "table_cell",
                "doc_title": "table_cell",
                "doc_version": "uploaded",
                "quote_text": "20mg"
              },
              {
                "source_type": "kb",
                "doc_title": "PPI_说明书包_精简版_20260511/埃索美拉唑.md",
                "doc_version": "structured_asset",
                "paragraph_id": "用法用量",
                "section": "用法用量",
                "quote_text": "艾司奥美拉唑 糜烂性反流性食管炎治疗：单次剂量40mg，频次每日1次，途径oral，疗程4周；未愈或持续症状可再治疗4周",
                "quote_hash": "sha256:6faa6bb24ad3bdab829bf718e74ea20fa8b9337f8cace1ffb8d899e073557a47",
                "structured_asset_ref": {
                  "asset_type": "dose_regimen",
                  "asset_id": "esomeprazole_oral_erosive_reflux_adult_v1",
                  "label": "糜烂性反流性食管炎治疗",
                  "doc_title": "PPI_说明书包_精简版_20260511/埃索美拉唑.md",
                  "section": "用法用量",
                  "paragraph_id": "用法用量",
                  "source_type": "drug_label_kb_distillation",
                  "quote_hash": "sha256:6faa6bb24ad3bdab829bf718e74ea20fa8b9337f8cace1ffb8d899e073557a47"
                },
                "retrieval_score": 1.27
              }
            ],
            "error_code": null,
            "error_message": null
          }
        ],
        "error_code": null,
        "error_message": null,
        "retryable": false
      }
    ],
    "error_code": null,
    "error_message": null,
    "retryable": false,
    "updated_at": "2026-05-22T10:31:00+08:00"
  },
  "error": null,
  "cancel_guarantee": {
    "accepted": "guaranteed",
    "running_db_state": "best_effort",
    "running_compute": "best_effort"
  },
  "created_at": "2026-05-22T10:30:00+08:00",
  "started_at": "2026-05-22T10:30:05+08:00",
  "completed_at": "2026-05-22T10:31:00+08:00"
}
```

## 15. 对接检查清单

- 使用开放配置中实际的 `external_skill_id`。
- 请求体使用 `input.records[]`，不要使用 `input.input_text`。
- 请求不上传文件。
- 每条 `record_id` 必填且同一次请求内唯一。
- 每条 `drugs[]` 至少提供 `drug_name`，建议尽量提供 `dose`、`dose_unit`、`frequency`、`freq_per_day`、`route`、`days`、`diagnosis`。
- 保存 `external_run_id`、`job_id`、`record_id`、`prescription_no`、`Idempotency-Key` 以便对账。
- 按 `result.status` 判断是否继续轮询。
- 按 `records[].findings[]` 展示点评问题。
- 展示问题结论时优先读取 `conclusion`；若旧页面只能读取 `recommendation`，PPI-Single 内置规则中该字段也会返回同一结论。
- 若需要展示“建议动作”，读取 `action_recommendation`，不要继续把 `recommendation` 标成“建议”。
- 对 `actual`、`expected`、`violations` 使用 JSON object/array 解析。
- 对 `evidence[]` 区分 `table_cell` 与 `kb`。
- 把 `blocked` 视为“命中但证据不足被阻断”，不要当成“无问题”。
