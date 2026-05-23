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
- `OCR_BACKEND`: `zhipu_cloud` or `vllm`.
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

For hospital private deployment, the business backend still calls
`/api/paas/v4/layout_parsing` on this adapter. The adapter decodes the received
OCR batch PDF, renders each page to PNG, calls the private
OpenAI-compatible `/v1/chat/completions` endpoint once per page, and returns a
zhipu-like layout parsing envelope.
