# 外部 API 调用与可调用状态说明

适用范围：院内部署后的病历质控 0519、病历质控 0603，以及可选的医保申诉接口。

## 1. 调用方真正使用的地址

院内部署后，调用方使用院内反向代理或服务器地址：

```text
http://<院内IP或域名>/api/v1
```

如果医院统一配置了 HTTPS，则按院内网关提供的 HTTPS 地址替换。`external_skill_id` 不会因为部署到院内而变化。

## 2. 当前交付 profile

| 名称 | external_skill_id | skill_code | 是否必需 |
| --- | --- | --- | --- |
| 病历质控0519 | `chart_qc_0519.v1` | `chart_qc_0519` | required |
| 病历质控0603 | `chart_qc_0603.v1` | `chart_qc_0603` | required |
| 医保申诉 | `insurance_appeal.v2` | `insurance_appeal` | optional |

调用方提交任务时填写的是 `external_skill_id`，不是仓库内部的 `skill_code`。

## 3. 提交任务

```bash
curl -X POST "$API_BASE/external/skill-runs" \
  -H "Authorization: Bearer $EXTERNAL_API_TOKEN" \
  -H "Idempotency-Key: caller-unique-id-001" \
  -H "Content-Type: application/json" \
  -d '{
    "external_skill_id": "chart_qc_0603.v1",
    "input": {},
    "options": {
      "client_reference_id": "hospital-case-001"
    }
  }'
```

文件型接口使用 multipart/form-data，`request` 字段放 JSON，文件字段名使用调用方自己的 `client_file_id`。

## 4. 查询结果

```bash
curl "$API_BASE/external/skill-runs/<external_run_id>" \
  -H "Authorization: Bearer $EXTERNAL_API_TOKEN"
```

返回结构仍以接口实际返回为准。调用方不要依赖内部 `skill_code`、数据库主键或中间机路径。

## 5. 运维如何确认“API 已可调用”

管理端只读页面：

```text
/platform-config/api-readiness
```

它展示三类信息：

- `deployment_profile`：本次交付要求开放哪些 external_skill_id。
- readiness：required 接口是否已发布、runtime/bundle 是否 ready、global exposure 是否 active、token scope 是否可见。
- smoke：真实提交一次外部 API 后的回执。smoke 的幂等键每次必须唯一，不能复用固定 key。

命令行回执文件位于：

```text
<STORAGE_HOST_PATH>/offline-reports/
```

主要文件：

- `offline-external-api-readiness-report-<timestamp>.json`
- `offline-external-api-smoke-receipt-<timestamp>.json`

readiness 通过表示 required API 的平台开放状态正确；smoke 通过表示外部调用链路也真实跑通。
