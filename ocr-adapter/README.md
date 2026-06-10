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

For MinerU deployment, the business backend still calls
`/api/paas/v4/layout_parsing` on this adapter. The adapter submits a signed
upload batch to MinerU, uploads the received OCR batch PDF, polls the batch
result, downloads the output zip, and returns the same layout parsing envelope
that the business backend already consumes. The business parser still enforces
its current batch limits; this adapter does not turn on MinerU large-file mode.
