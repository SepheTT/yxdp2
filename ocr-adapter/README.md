# OCR Adapter

Internal HTTP adapter for PDF OCR layout parsing. The business backend calls
this service with `ADAPTER_INTERNAL_TOKEN`; the adapter signs requests to the
selected OCR vendor with its own vendor key.

## Endpoints

- `GET /health`: liveness only.
- `GET /ready`: validates backend configuration.
- `POST /api/paas/v4/layout_parsing`: schema-compatible layout parsing entry.

The service is intended to be reachable only inside the Docker network. Use
`expose`, not host `ports`, in the default compose files.

## Required Environment

- `ADAPTER_INTERNAL_TOKEN`: shared internal token for business callers.
- `OCR_BACKEND`: defaults to `mineru_api`; `mineru_selfhost` (院内 MinerU 解析) targets a hospital-hosted open-source MinerU `/tasks` service; `zhipu_cloud` and `vllm` remain explicit rollback/private-provider options.
- `MINERU_API_BASE`: defaults to `https://mineru.net`.
- `MINERU_API_TOKEN`: required when `OCR_BACKEND=mineru_api`.
- `MINERU_MODEL_VERSION`: defaults to `vlm`; the PDF adapter supports `pipeline` or `vlm`.
- `MINERU_IS_OCR`: defaults to `true`.
- `MINERU_ENABLE_TABLE` / `MINERU_ENABLE_FORMULA`: default to `true`.
- `MINERU_POLL_TIMEOUT_SECONDS`: batch result polling budget, defaults to `100`.
- `MINERU_ZIP_MAX_COMPRESSED_MB` / `MINERU_ZIP_MAX_UNCOMPRESSED_MB`: zip download and extraction limits, both default to `80`.
- `MINERU_SELFHOST_API_BASE`: required when `OCR_BACKEND=mineru_selfhost`; base URL of the hospital-hosted MinerU `/tasks` service (incompatible with the cloud `mineru_api` batch protocol — do not interchange).
- `MINERU_SELFHOST_TOKEN`: optional bearer token for the self-hosted MinerU service.
- `MINERU_SELFHOST_BACKEND`: MinerU engine name, defaults to `hybrid-auto-engine`.
- `ZHIPU_API_BASE`: defaults to `https://open.bigmodel.cn/api/paas/v4`.
- `ZHIPU_API_KEY`: vendor key used only by the adapter.
- `VLLM_URL`: required when `OCR_BACKEND=vllm`; must point to `/v1/chat/completions`.
- `VLLM_MODEL`: model name for the private OpenAI-compatible VLM OCR service.
- `VLLM_KEY`: optional bearer token for the private VLM endpoint.
- `VLLM_RENDER_DPI`: page render DPI for PDF-to-image conversion, clamped to `96..240`.
- `VLLM_MAX_PAGES`: adapter-side page cap for each received OCR batch PDF.
- `VLLM_CONCURRENCY`: per-request page OCR concurrency.
- `VLLM_PAGE_TIMEOUT_SECONDS`: timeout for one page chat completion.
- `VLLM_TOTAL_TIMEOUT_SECONDS`: timeout for the whole OCR batch.
- `ADAPTER_BACKEND_TIMEOUT`: defaults to `160`.

## MinerU backends (two incompatible protocols)

`mineru_api` and `mineru_selfhost` target **different services with different,
non-interchangeable protocols**. Do not point `MINERU_API_BASE` at a hospital
MinerU host (or vice versa) — the request/response contracts do not match.

### `OCR_BACKEND=mineru_api` (cloud mineru.net)

Talks to the hosted MinerU cloud service via its **v4 batch contract**:

1. `POST /api/v4/file-urls/batch` to obtain a `batch_id` plus signed upload URLs.
2. Signed `PUT` of the OCR batch PDF to the returned URL (no `Content-Type`).
3. Poll `GET /api/v4/extract-results/batch/{batch_id}` until `state=done`.
4. Download the result **zip** and unpack the layout output.

Config: `MINERU_API_BASE` (defaults to `https://mineru.net`),
`MINERU_API_TOKEN` (required), `MINERU_MODEL_VERSION`, `MINERU_IS_OCR`,
`MINERU_ZIP_MAX_COMPRESSED_MB` / `MINERU_ZIP_MAX_UNCOMPRESSED_MB`. The business
backend still calls `/api/paas/v4/layout_parsing` on this adapter and the adapter
returns the same layout parsing envelope. The business parser still enforces its
current batch limits; this adapter does not turn on MinerU large-file mode.

### `OCR_BACKEND=mineru_selfhost` (hospital open-source MinerU)

Talks to a hospital-hosted **open-source MinerU `/tasks` JSON service** — a
different protocol from the cloud batch API:

1. `POST /tasks` (multipart upload, `return_md=true&return_content_list=true`,
   `response_format_zip=false`) to obtain a `task_id`.
2. Poll `GET /tasks/{task_id}` until a terminal state.
3. `GET /tasks/{task_id}/result` and read inline JSON (`md_content` +
   `content_list`) — **no zip download**.

Config: `MINERU_SELFHOST_API_BASE` (required; the `/tasks` service base URL),
`MINERU_SELFHOST_TOKEN` (optional bearer), `MINERU_SELFHOST_BACKEND` (engine
name, defaults to `hybrid-auto-engine`), and explicit timeouts
(`MINERU_APPLY_TIMEOUT_SECONDS`, `MINERU_POLL_TIMEOUT_SECONDS >= 300`,
`MINERU_DOWNLOAD_TIMEOUT_SECONDS`, `VLM_OCR_TIMEOUT_SECONDS >= 360`). Do **not**
fill the hospital `/tasks` address into `MINERU_API_BASE`; the two protocols are
incompatible.

## 页批并发与进度（知识库）

- `VLM_OCR_BATCH_CONCURRENCY`：业务 backend / kb-worker 与 OCR adapter 均默认 `3`，范围 `1..4`；应在两端配置相同值。业务端按文档限制执行与提交窗口，适配器按单进程共享同一 MinerU 任务预算，覆盖提交、轮询、下载，保护 `mineru_api` 与 `mineru_selfhost`。
- 未改变 `VLM_OCR_BATCH_MAX_PAGES`、`VLM_OCR_BATCH_MAX_SIZE_MB` 和解析质量策略。进程各自打开源 PDF；按批准备临时 PDF，不渲染或预读整份文档的全部页图。大小拆分、旋转重试、表格修复仍在同一并发槽内串行执行。
- 核心页批解析预算为 1740 秒，低于原有 KB ARQ 1800 秒任务时限（后续既有质量校验仍由原任务时限约束）；取消/超时会终止页批子进程并删除批临时文件。提供方已提交任务可能继续完成；现有两种协议没有被接入远端取消操作，不重新提交这些任务。
- 进度保存在现有 `document_ingest_requests.stage_receipts_json.parser_progress`，不是完成阶段回执。已识别包括已完成 OCR / 已读取文字层 / 已确认空白页；失败页另计。按批成功回传后更新，等待某个长批期间数值可以暂时不变。无新表、无新列、无新增启动 DDL。
- 多个适配器进程/副本有各自预算，不提供跨副本账号全局限流；扩容时应按账号总量预算配置。

云端限制核查（2026-10-10）：[官方限流文档](https://mineru.net/doc/docs/limit/)列出提交共用 300 次/分钟、结果查询共用 1000 次/分钟，且可动态调整；[精准 API 文档](https://mineru.net/doc/docs/)列出每日 2000 页最高优先级额度，超额降低优先级。未见公开的同时解析任务数上限或并发附加收费规则。相同页批与有限重试的提交页数不因并发增加；旋转/表格修复与重试仍可能重复消耗页额度，实际计费以账号方案为准。
