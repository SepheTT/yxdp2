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
- `OCR_BACKEND`: `zhipu_cloud` for v1.
- `ZHIPU_API_BASE`: defaults to `https://open.bigmodel.cn/api/paas/v4`.
- `ZHIPU_API_KEY`: vendor key used only by the adapter.
- `ADAPTER_BACKEND_TIMEOUT`: defaults to `160`.
