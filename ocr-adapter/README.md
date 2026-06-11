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
