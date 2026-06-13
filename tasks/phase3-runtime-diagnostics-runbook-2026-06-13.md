# Phase 3 Runtime Diagnostics Runbook

日期：2026-06-13
状态：Phase 3 PR3-5 runbook

## 1. 入口

后台只读入口：

- 页面：`平台配置 -> 运行诊断`
- API：`GET /api/v1/platform/runtime-diagnostics/{run_id}`
- 也可用 `POST /api/v1/platform/runtime-diagnostics/resolve`，body 为 `{"run_id":"..."}`

支持三类 ID：

- `external_run_id`
- `general_runs.run_id`
- `review_runs.run_id`

诊断报告只返回派生摘要和脱敏字段。不要把原始 `request_json`、`result_json`、trace、event detail、病历文件名或截图贴进群里；若需要研发排查，优先发送本诊断报告 JSON。

## 2. 常见诊断分类

### model route not taken

表现：

- 页面 `LLM Route` 显示 `effective_mode=legacy`
- `summary` 里出现 `model_router 硬编码任务默认模型`
- 现场以为配置了 DeepSeek，但运行仍可能走 `MiniMax-M2.7`

处理：

- 查看 `MODEL_REGISTRY_ENABLED` 是否为 `true`
- 查看 `LLM_TASK_MODEL_OVERRIDES` 是否确实覆盖了目标 task
- 若是院内首发保守模式，legacy 路由属于预期，不要把它当运行失败

### OCR failed / parse failed

表现：

- `diagnosis.category=ocr_or_parse_failed`
- `current_qc_run.status=failed`
- 或 timeline 中 OCR/parse 阶段失败

处理：

- 查看 `runtime.ocr.backend_vlm_ocr_max_pages` 与 `runtime.ocr.adapter_vllm_max_pages`
- 若 `truncation_risk=true`，先确认长病历页数是否超过 adapter 上限
- 检查 OCR adapter 是否存活，再重跑相关验证；不要仅凭 `/ready` 通过就判定病历解析一定完整

### finalize failed

表现：

- `diagnosis.category=finalize_failed`
- timeline 中 finalize 阶段失败

处理：

- 检查最终 artifact 生成和收尾逻辑
- 查看 `artifacts.general_output` 是否存在预期 `/output/...` artifact
- 不要在诊断页触发重跑；先把诊断报告发给研发

### result artifact missing

表现：

- `diagnosis.category=artifact_missing`
- artifact 状态为 `missing` / `failed` / `not_found`

处理：

- 检查 skill 模板是否按约定写入 `/output/`
- 检查 external facade 是否成功 import artifact
- 若是 yibao/charts 等模板，先确认 canonical 模板源是否正确

### schema mismatch

表现：

- `diagnosis.category=schema_mismatch`
- external error 摘要中出现 `schema` / `validation` / `invalid` / `mismatch`

处理：

- 核对调用方 payload 与 external interface contract
- 核对最终 artifact 的 schema version
- 如果是新版 seed 或 release 引入的格式变化，确认 release 与 seed 是否成对升级

### worker not running

表现：

- `diagnosis.category=worker_not_running`
- external run 仍处于 `accepted` / `queued` / `running`，但没有 `worker_id` 或 `worker_heartbeat_at`

处理：

- 检查 facade worker、review worker、general worker 是否存活
- 检查 Redis 队列是否堆积
- 若 worker 恢复后状态仍不推进，再把诊断报告和 worker 日志一起发给研发

## 3. 发送给研发的最小材料

优先发送：

- 诊断页显示的 run id
- 诊断报告 JSON
- 运行时间窗口
- 本次是否为 smoke run
- 是否刚做过升级、seed 导入、rollback 或 OCR 配置变更

不要发送：

- 原始病历 PDF、截图、患者姓名、住院号
- 原始 `request_json` / `result_json` / `trace_json`
- event `detail` 或 `payload_json`
- 带真实住院号的本地文件路径

## 4. 边界

本轮诊断能力是只读解释，不是监控/告警/修复平台：

- 不自动重跑
- 不取消任务
- 不修改配置
- 不清队列
- 不做多环境 dashboard
- 不替代 Phase 4 回归
