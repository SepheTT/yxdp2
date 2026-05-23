# Private VLM OCR Adapter Backend Plan

> Date: 2026-05-23
> Status: review draft
> Scope: implement a production-usable private VLM OCR backend inside `ocr-adapter` for hospital offline deployment.

## 0. Executive Summary

The current PDF/OCR adapter work solved the business-side boundary:

```text
backend/parser -> ocr-adapter -> OCR backend
```

But the only implemented OCR backend is `zhipu_cloud`. Hospital production cannot depend on public cloud. The hospital endpoint provided for private OCR is:

```text
http://172.18.11.95:8085
```

The captured OpenAPI/curl evidence in `/Volumes/ryantt/Docs/curl.txt` shows this service is **OpenAI/vLLM-compatible**, not zhipu cloud-compatible and not GLM-OCR SDK Server-compatible:

- `GET /openapi.json` -> 200
- `GET /docs` -> 200
- `GET /health` -> 200
- `POST /v1/chat/completions` exists in OpenAPI
- `POST /api/paas/v4/layout_parsing` is absent; direct curl returned 404
- `POST /glmocr/parse` is absent; direct curl returned 404
- `POST /layout_parsing` is absent; direct curl returned 404

Therefore, the next slice must implement a real private OpenAI-compatible VLM backend in the adapter. The business backend must remain unchanged and continue calling:

```text
VLM_OCR_API_BASE=http://ocr-adapter:8090/api/paas/v4
POST /layout_parsing
```

The adapter will convert this layout parsing request into per-page image chat completions against:

```text
VLLM_URL=http://172.18.11.95:8085/v1/chat/completions
```

This is not a full layout engine. The V0 goal is reliable text OCR with page preservation and a zhipu-compatible response envelope.

## 1. Current Code Facts

### 1.1 Business Backend

Current parser path:

- `backend/app/parsing/pdf_router.py`
  - `parse_strategy="vlm_ocr"` routes to `parse_pdf_with_vlm()`.
  - If `VLM_OCR_ENABLED=false`, it degrades to `fast` text-layer parsing.

- `backend/app/parsing/vlm_ocr_parser.py`
  - Extracts text layer with PyMuPDF first.
  - Sends only weak text-layer pages to OCR.
  - Builds a temporary OCR batch PDF from those weak pages before calling adapter.
  - Calls `s.vlm_ocr_api_base.rstrip("/") + "/layout_parsing"`.
  - Sends body:
    ```json
    {
      "model": "<VLM_OCR_MODEL>",
      "file": "data:application/pdf;base64,..."
    }
    ```
  - Requires `VLM_OCR_ENABLED=true` and `VLM_OCR_INTERNAL_TOKEN` non-empty.

### 1.2 Adapter

Current adapter entry:

- `ocr-adapter/app/main.py`
  - Exposes `POST /api/paas/v4/layout_parsing`.
  - Verifies `Authorization: Bearer <ADAPTER_INTERNAL_TOKEN>`.
  - Selects backend by `OCR_BACKEND`.

Current backends:

- `zhipu_cloud`
  - Implemented in `ocr-adapter/app/backends/zhipu_cloud.py`.
  - Calls `{ZHIPU_API_BASE}/layout_parsing`.
  - Requires `ZHIPU_API_KEY`.

- `glmocr_sdk`
  - Placeholder only.
  - Raises `501 backend_not_implemented`.

- `vllm`
  - Placeholder only.
  - Raises `501 backend_not_implemented`.

Current deploy scripts:

- `scripts/deploy.sh`
  - Rejects `OCR_BACKEND=glmocr_sdk|vllm`.

- `scripts/healthcheck.sh`
  - Fails `OCR_BACKEND=glmocr_sdk|vllm`.

### 1.3 Hospital Endpoint Contract

From `/Volumes/ryantt/Docs/curl.txt`:

- It is a FastAPI service behind `istio-envoy`.
- It exposes OpenAI-compatible paths, including:
  - `/v1/models`
  - `/v1/chat/completions`
  - `/v1/responses`
  - `/v1/completions`
- The chat schema supports image input:
  ```json
  {
    "role": "user",
    "content": [
      {"type": "text", "text": "..."},
      {
        "type": "image_url",
        "image_url": {
          "url": "data:image/png;base64,...",
          "detail": "high"
        }
      }
    ]
  }
  ```

## 2. Target State

### 2.1 Environment Model

Business backend settings remain the same in all environments:

```env
VLM_OCR_ENABLED=true
VLM_OCR_API_BASE=http://ocr-adapter:8090/api/paas/v4
VLM_OCR_INTERNAL_TOKEN=<ADAPTER_INTERNAL_TOKEN>
VLM_OCR_MODEL=glm-ocr
```

Development / middle machine:

```env
OCR_BACKEND=zhipu_cloud
ZHIPU_API_BASE=https://open.bigmodel.cn/api/paas/v4
ZHIPU_API_KEY=<public-cloud-key>
```

Hospital production:

```env
OCR_BACKEND=vllm
VLLM_URL=http://172.18.11.95:8085/v1/chat/completions
VLLM_MODEL=<hospital-vlm-ocr-model-name>
VLLM_KEY=
```

If the hospital service requires auth later, `VLLM_KEY` must be passed as:

```text
Authorization: Bearer <VLLM_KEY>
```

If it does not require auth, empty `VLLM_KEY` must be valid.

### 2.2 Runtime Flow

```text
backend/vlm_ocr_parser
  -> POST ocr-adapter /api/paas/v4/layout_parsing
     body: {model, file: PDF data URI}

ocr-adapter/vllm backend
  -> decode received OCR batch PDF
  -> render pages to PNG data URI
  -> POST hospital /v1/chat/completions once per page
  -> collect OCR markdown/text per page
  -> return zhipu-like LayoutParsingResponse
```

## 3. Non-Goals

This slice must not expand into:

- Business backend parser redesign.
- Direct backend-to-hospital OCR calls.
- New upload APIs.
- Full table structure reconstruction.
- Full zhipu `layout_details` semantic parity.
- Shadow replay or clinical scoring.
- In-flight A/B routing.
- Independent image-file OCR for `.png/.jpg/.tiff` uploads.
  - This is already the post-P1-B reality after PaddleOCR removal; this plan is not newly removing a working image-file OCR path.
- GPU deployment of the hospital OCR model itself.

The hospital VLM service is assumed to already exist at `172.18.11.95:8085`.

## 4. Backend Design

### 4.1 New Adapter Backend

Implement:

```text
ocr-adapter/app/backends/vllm.py
```

Class:

```python
class VllmBackend:
    def __init__(self, settings: Settings): ...
    async def call(self, req: LayoutParsingRequest, *, trace_headers: dict[str, str]) -> dict[str, Any]: ...
```

`main.py` must pass `settings` into `VllmBackend(settings)`.

### 4.2 PDF Decode And Page Rendering

Input remains `LayoutParsingRequest.file`, which is currently validated as:

```text
data:application/pdf;base64,<payload>
```

Implementation detail:

- Decode base64 to bytes.
- Open with PyMuPDF (`fitz`), already present in the adapter image dependencies.
- Render each page to PNG.
- Use a conservative DPI:
  - Default: `VLLM_RENDER_DPI=180`.
  - Allow env override, but clamp to a safe range such as `96..240`.
- Page limit:
  - Reuse the adapter input max PDF size of 50MB.
  - Add adapter-side `VLLM_MAX_PAGES`.
  - Do not blindly mirror business `VLM_OCR_MAX_PAGES=100`; private vLLM is per-page image OCR and must fit the timeout budget in §4.3.
  - V0 conservative default: `VLLM_MAX_PAGES=4` with `VLLM_CONCURRENCY=2`, `VLLM_PAGE_TIMEOUT_SECONDS=60`, `VLLM_TOTAL_TIMEOUT_SECONDS=150`.
  - Production may raise `VLLM_MAX_PAGES` only together with measured p95 page latency, concurrency capacity, and the timeout budget in §9 R3.
  - If page count exceeds limit, return `413` or `502` through `OcrBackendError` with `error_type="page_limit_exceeded"`; do not silently truncate in adapter.

Rationale: business-side `vlm_ocr_parser` already decides fail/truncate and sends only selected weak-text pages as a temporary PDF batch. Adapter must not invent a second truncation policy.

### 4.3 Chat Completion Request

For each rendered page, call:

```text
POST {VLLM_URL}
```

Request body V0:

```json
{
  "model": "<settings.vllm_model>",
  "messages": [
    {
      "role": "user",
      "content": [
        {
          "type": "text",
          "text": "请对这张病历/医学文档页面进行 OCR。只输出页面中的文字，保持阅读顺序。不要解释，不要总结，不要编造缺失内容。表格可用 Markdown 表格或按行输出。"
        },
        {
          "type": "image_url",
          "image_url": {
            "url": "data:image/png;base64,<page-png>",
            "detail": "high"
          }
        }
      ]
    }
  ],
  "temperature": 0,
  "stream": false
}
```

Config:

```env
VLLM_URL=http://172.18.11.95:8085/v1/chat/completions
VLLM_MODEL=glm-ocr
VLLM_KEY=
VLLM_RENDER_DPI=180
VLLM_MAX_PAGES=4
VLLM_CONCURRENCY=2
VLLM_PAGE_TIMEOUT_SECONDS=60
VLLM_TOTAL_TIMEOUT_SECONDS=150
VLLM_PROMPT=<optional override>
```

Concurrency:

- Default `VLLM_CONCURRENCY=2`.
- Use `asyncio.Semaphore`.
- Preserve output order by page index with index-tagged tasks.
- Wrap the whole batch with `asyncio.wait_for(..., timeout=VLLM_TOTAL_TIMEOUT_SECONDS)`.
- Use per-page `httpx.Timeout(VLLM_PAGE_TIMEOUT_SECONDS)` for each chat completion request.
- Do not exceed page limit.

Implementation shape:

```python
async def _ocr_pages(pages: list[str]) -> list[str]:
    sem = asyncio.Semaphore(settings.vllm_concurrency)

    async def one(idx: int, png_data_uri: str) -> tuple[int, str]:
        async with sem:
            text = await _chat_completion_page(
                png_data_uri,
                timeout=settings.vllm_page_timeout_seconds,
            )
            return idx, text

    tasks = [one(idx, page) for idx, page in enumerate(pages)]
    # gather returns results in task-list order and propagates the first exception.
    # Sorting by idx is kept as an extra guard if the implementation changes later.
    results = await asyncio.wait_for(
        asyncio.gather(*tasks, return_exceptions=False),
        timeout=settings.vllm_total_timeout_seconds,
    )
    return [text for _, text in sorted(results, key=lambda item: item[0])]
```

Failure semantics:

- V0 fails the whole adapter call on any page failure.
- With `asyncio.gather(..., return_exceptions=False)`, the first exception cancels not-yet-finished local tasks, but HTTP requests already accepted by the hospital service may still consume model compute server-side.
- Do not return partial-success page text in V0; partial adapter semantics would be harder to audit than fail-closed OCR failure.

Headers:

- Always send `Content-Type: application/json`.
- Send `Authorization: Bearer <VLLM_KEY>` only if `VLLM_KEY` is non-empty.
- Propagate trace safely:
  - `X-Request-Id` from `trace_headers` if present.
  - Do not forward `X-User-Id` or other user identifiers to the hospital model unless explicitly approved later.

### 4.4 Chat Completion Response Parsing

Accept the common OpenAI-compatible response:

```json
{
  "choices": [
    {
      "message": {
        "content": "..."
      }
    }
  ],
  "usage": {...}
}
```

Also tolerate:

- `choices[0].text`
- content arrays with text blocks, if present

If a page returns empty text, keep the page slot in `layout_details` as:

```json
[{"index": 0, "content": "", "type": "text"}]
```

The business parser only consumes `content`; it does not read custom `source` or `failed` flags inside layout blocks. Empty `content` is automatically skipped from final page text.

If any page request fails:

- V0 should fail the whole adapter call.
- Error mapping:
  - `httpx.TimeoutException` from `VLLM_PAGE_TIMEOUT_SECONDS` -> `504 backend_timeout`
  - `asyncio.TimeoutError` from `VLLM_TOTAL_TIMEOUT_SECONDS` -> `504 backend_timeout`
  - 4xx -> `502 backend_client_error`
  - 5xx -> `502 backend_server_error`
  - invalid JSON/schema -> `502 backend_invalid_schema`

V0 intentionally maps both page timeout and total batch timeout to the same `backend_timeout` type. This keeps the business-side contract simple; adapter logs should still include whether the timeout came from a page request or total batch budget.

Rationale: the business parser already handles OCR failure; adapter partial-success semantics would be harder to reason about and could corrupt page evidence.

### 4.5 LayoutParsingResponse Normalization

Return a zhipu-compatible envelope:

```json
{
  "md_results": "page 1 text\n\npage 2 text",
  "layout_details": [
    [
      {
        "index": 0,
        "content": "page 1 text",
        "type": "text"
      }
    ],
    [
      {
        "index": 0,
        "content": "page 2 text",
        "type": "text"
      }
    ]
  ],
  "data_info": {
    "num_pages": 2,
    "backend": "vllm",
    "model": "<VLLM_MODEL>"
  },
  "usage": {
    "prompt_tokens": <sum if available>,
    "completion_tokens": <sum if available>,
    "total_tokens": <sum if available>
  },
  "request_id": "<X-Request-Id or generated>"
}
```

Important compatibility note:

- `backend/app/parsing/vlm_ocr_parser.py` currently accepts `md_results` as `str | list`.
- For multi-page OCR it consumes `layout_details` for page alignment; `md_results` is mainly a non-empty fallback path and single-page fallback.
- Returning a single joined `md_results` string is enough and closer to the existing cloud response shape.
- Therefore V0 must return `layout_details` as a list with one item per page.
- Each page list must contain at least one dict with `content`.
- Page count must match the OCR batch PDF page count received by adapter. This may be a subset of the original user PDF because the business parser sends only weak-text pages for OCR.
- `data_info.backend` and `data_info.model` are adapter extension fields. Business code currently consumes `data_info.num_pages`; extra fields are diagnostic only.

## 5. Configuration Changes

### 5.1 Adapter Config

Update `ocr-adapter/app/config.py`:

- Keep `VALID_BACKENDS = {"zhipu_cloud", "glmocr_sdk", "vllm"}` for now.
- For `OCR_BACKEND=vllm`, require `VLLM_URL`.
  - Parse with `urllib.parse.urlsplit`.
  - Scheme must be `http` or `https`.
  - `url_parts.path.rstrip("/")` must end with `/v1/chat/completions`.
  - Trailing slash and query string are allowed, for example `/v1/chat/completions/` and `/v1/chat/completions?tenant=...`.
  - Do not accept bare host values such as `http://172.18.11.95:8085`; fail fast with `AdapterConfigError("VLLM_URL must point at /v1/chat/completions")`.
- Add:
  - `vllm_model: str`
  - `vllm_render_dpi: int`
  - `vllm_max_pages: int`
  - `vllm_concurrency: int`
  - `vllm_page_timeout_seconds: float`
  - `vllm_total_timeout_seconds: float`
  - `vllm_prompt: str`
- `VLLM_KEY` remains optional.
- Do not add `VLLM_AUTH_MODE` in V0. `VLLM_KEY=""` means no Authorization header; non-empty `VLLM_KEY` means bearer auth.

Do not require `ZHIPU_API_KEY` unless `OCR_BACKEND=zhipu_cloud`.

### 5.2 Compose

Update both compose files:

- `docker-compose.yml`
- `docker-compose.prod.yml`

Add adapter environment:

```yaml
VLLM_URL: ${VLLM_URL:-}
VLLM_KEY: ${VLLM_KEY:-}
VLLM_MODEL: ${VLLM_MODEL:-glm-ocr}
VLLM_RENDER_DPI: ${VLLM_RENDER_DPI:-180}
VLLM_MAX_PAGES: ${VLLM_MAX_PAGES:-4}
VLLM_CONCURRENCY: ${VLLM_CONCURRENCY:-2}
VLLM_PAGE_TIMEOUT_SECONDS: ${VLLM_PAGE_TIMEOUT_SECONDS:-60}
VLLM_TOTAL_TIMEOUT_SECONDS: ${VLLM_TOTAL_TIMEOUT_SECONDS:-150}
```

Hospital production example:

```env
OCR_BACKEND=vllm
VLLM_URL=http://172.18.11.95:8085/v1/chat/completions
VLLM_MODEL=<actual model from /v1/models>
VLLM_KEY=
VLM_OCR_ENABLED=true
ADAPTER_INTERNAL_TOKEN=<shared internal token>
```

### 5.3 Deploy And Healthcheck

Update:

- `scripts/deploy.sh`
- `scripts/healthcheck.sh`
- `scripts/post-deploy-check.sh` only if it validates OCR backend env directly
- `scripts/smoke-test.sh` only if it validates OCR backend env directly

Rules:

- `OCR_BACKEND=zhipu_cloud` requires `ZHIPU_API_KEY`.
- `OCR_BACKEND=vllm` requires `VLLM_URL`.
- This slice only relaxes `vllm`; `OCR_BACKEND=glmocr_sdk` remains rejected with the same "not implemented in current slice" failure.
- Invalid backend still fails fast.

Do not make deployment succeed with `OCR_BACKEND=vllm` if `VLLM_URL` is empty.

## 6. Tests

### 6.1 Adapter Unit Tests

Extend `ocr-adapter/tests/test_adapter_contract.py` or add a new test file.

Required tests:

1. `test_vllm_ready_requires_url`
   - `OCR_BACKEND=vllm`, empty `VLLM_URL` -> `/ready` 503 and lifespan fail-closed.
   - Bare `VLLM_URL=http://172.18.11.95:8085` -> `/ready` 503 and lifespan fail-closed.
   - Valid `VLLM_URL` accepts exact `/v1/chat/completions`, trailing slash, and query string forms.

2. `test_vllm_renders_pdf_pages_and_calls_chat_completions`
   - Use a tiny generated 2-page PDF fixture.
   - Mock `httpx.AsyncClient.post`.
   - Assert calls go to `{VLLM_URL}`.
   - Assert request body contains `messages[0].content` with one text part and one `image_url` part.
   - Assert `image_url.url` starts with `data:image/png;base64,`.

3. `test_vllm_response_normalizes_to_layout_parsing_schema`
   - Mock two page responses.
   - Assert response has `md_results`, `layout_details`, `data_info.num_pages`.
   - Assert `layout_details` has exactly one list per page.

4. `test_vllm_optional_auth_header`
   - Empty `VLLM_KEY` -> no Authorization header.
   - Non-empty `VLLM_KEY` -> `Authorization: Bearer ...`.

5. `test_vllm_timeout_maps_to_504`

6. `test_vllm_invalid_schema_maps_to_502`

7. `test_vllm_max_pages_exceeded_fails_closed`

8. `test_vllm_render_dpi_is_clamped`

9. `test_vllm_trace_does_not_forward_user_identifiers`
   - `X-Request-Id` may be forwarded.
   - `X-User-Id`, skill IDs, owner IDs, and other user identifiers must not be forwarded to hospital VLM.

10. `test_vllm_one_page_failure_fails_whole_batch`
   - A single page timeout/schema/error must reject the whole adapter call.
   - No partial-success `layout_details` should be returned.

11. Existing `zhipu_cloud` tests must still pass unchanged.

### 6.2 Backend Parser Tests

No broad backend rewrite is needed. Add one regression if useful:

- `test_vlm_ocr_parser_still_posts_layout_parsing_to_adapter`
  - Ensure business side still posts to `/layout_parsing`.
  - This protects against accidentally moving vLLM conversion into backend.

### 6.3 Deployment Script Tests

Update existing deployment string tests if present:

- `OCR_BACKEND=vllm` no longer dies when `VLLM_URL` is set.
- `OCR_BACKEND=vllm` dies when `VLLM_URL` is empty.
- `OCR_BACKEND=glmocr_sdk` remains rejected unless implemented.
- `OCR_BACKEND=zhipu_cloud` still requires `ZHIPU_API_KEY`.

## 7. Manual Contract Probe

Before merge, if the network is available from a test host that can reach `172.18.11.95`, run:

```bash
curl -sS http://172.18.11.95:8085/v1/models | jq .
```

Record the model name and set `VLLM_MODEL`.

Then test one image chat completion directly:

```bash
IMG_B64=$(base64 < page1.png | tr -d '\n')
curl -sS http://172.18.11.95:8085/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "'"$VLLM_MODEL"'",
    "messages": [{
      "role": "user",
      "content": [
        {"type": "text", "text": "请对这张图片进行OCR，只输出文字。"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,'"$IMG_B64"'", "detail": "high"}}
      ]
    }],
    "temperature": 0,
    "stream": false
  }' | jq .
```

Also run the same direct chat completion with a real A4 scanned medical page rendered to PNG:

```bash
ls -lh real-a4-page.png
IMG_B64=$(base64 < real-a4-page.png | tr -d '\n')
time curl -sS http://172.18.11.95:8085/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "'"$VLLM_MODEL"'",
    "messages": [{
      "role": "user",
      "content": [
        {"type": "text", "text": "请对这张图片进行OCR，只输出文字。"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,'"$IMG_B64"'", "detail": "high"}}
      ]
    }],
    "temperature": 0,
    "stream": false
  }' | jq .
```

Record:

- PNG file size.
- Base64 request size estimate.
- Wall-clock latency.
- Whether ingress/model context limits reject the request.

If this direct probe fails, do not implement guesses in adapter. First resolve the hospital service prompt/model/API requirement.

After adapter implementation, run through adapter from the same network:

```bash
PDF_B64=$(base64 < sample.pdf | tr -d '\n')
curl -sS http://<adapter-host>:8090/api/paas/v4/layout_parsing \
  -H "Authorization: Bearer $ADAPTER_INTERNAL_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "glm-ocr",
    "file": "data:application/pdf;base64,'"$PDF_B64"'"
  }' | jq .
```

Expected:

- `md_results` non-empty.
- `layout_details` page count equals the OCR batch PDF page count.
- `data_info.num_pages` equals the OCR batch PDF page count.

## 8. Rollout Plan

### Development / Middle Machine

Keep current public cloud config:

```env
OCR_BACKEND=zhipu_cloud
ZHIPU_API_BASE=https://open.bigmodel.cn/api/paas/v4
ZHIPU_API_KEY=...
```

Run existing adapter and parser tests.

### Pre-Rollout Dry Run

Before setting hospital production `VLLM_MAX_PAGES`, use 10-20 representative real medical PDFs from the trial environment and run the business parser in a diagnostic mode that records how many weak-text pages would be sent to the adapter per OCR batch.

Record:

- `weak_pages_per_batch_p50`
- `weak_pages_per_batch_p95`
- `weak_pages_per_batch_max`
- observed single-page OCR latency p50/p95 from the manual probe

Use those numbers to choose the initial hospital production `VLLM_MAX_PAGES` and then recompute the §9 R3 timeout budget. Do not raise `VLLM_MAX_PAGES` independently of the timeout chain.

### Hospital Production

Use private backend:

```env
OCR_BACKEND=vllm
VLLM_URL=http://172.18.11.95:8085/v1/chat/completions
VLLM_MODEL=<confirmed model>
VLLM_KEY=
VLM_OCR_ENABLED=true
VLM_OCR_API_BASE=http://ocr-adapter:8090/api/paas/v4
VLM_OCR_INTERNAL_TOKEN=<ADAPTER_INTERNAL_TOKEN>
```

Acceptance gate:

- Adapter `/ready` returns 200 with `backend=vllm`.
- Backend container can reach `http://ocr-adapter:8090/ready`.
- One scanned 1-page PDF returns OCR text.
- One scanned multi-page PDF preserves OCR batch page count and page order.
- KB ingest with `parse_strategy=vlm_ocr` succeeds.
- Review parse path with `parse_strategy=vlm_ocr` succeeds.

## 9. Risks And Mitigations

### R1. VLM output is not deterministic OCR text

Risk: The model may summarize or hallucinate.

Mitigation:

- Use strict OCR-only prompt.
- Temperature 0.
- Reject empty response.
- Keep page-level output; do not merge pages before chunking.
- In manual probe, inspect output on real scanned medical pages.

### R2. Layout details are simplified

Risk: Existing zhipu `layout_details` may include richer block geometry/types; V0 will only provide text blocks.

Mitigation:

- Current business parser primarily needs page text and page count.
- Return one `content` block per page to satisfy parser contract.
- Document that table/layout fidelity is V1, not V0.

### R3. Large PDFs cause high latency

Risk: Rendering and per-page VLM calls can be slow.

Mitigation:

- Respect `VLLM_MAX_PAGES`.
- Use bounded concurrency.
- Use per-page timeout and total batch timeout.
- Keep business-side selective OCR, so only weak pages are sent to adapter.

Timeout budget:

| Setting | V0 conservative value | Notes |
| --- | ---: | --- |
| `VLM_OCR_TIMEOUT_SECONDS` | 180 | Business -> adapter client timeout |
| `ADAPTER_BACKEND_TIMEOUT` | 160 | Existing adapter -> backend timeout budget |
| `VLLM_TOTAL_TIMEOUT_SECONDS` | 150 | Must be lower than adapter/backend client timeout with margin |
| `VLLM_PAGE_TIMEOUT_SECONDS` | 60 | Per page chat completion cap |
| `VLLM_CONCURRENCY` | 2 | Hospital model load cap |
| `VLLM_MAX_PAGES` | 4 | `floor(150 / 60) * 2`; raise only with measured p95 latency or larger timeout budget |

Budget rule:

```text
page_timeout_seconds * ceil(vllm_max_pages / vllm_concurrency)
  <= min(VLLM_TOTAL_TIMEOUT_SECONDS, ADAPTER_BACKEND_TIMEOUT) - safety_margin
```

If production needs 30+ scanned pages per OCR batch, do not keep the V0 conservative timeout settings. Either raise the whole timeout chain deliberately, lower measured page latency, increase approved concurrency, or accept fail-closed page-limit errors.

### R4. Hospital endpoint may require a different prompt/model name

Risk: `/v1/models` may expose a non-`glm-ocr` model.

Mitigation:

- Require manual `/v1/models` probe before production rollout.
- Make `VLLM_MODEL` explicit in production.

### R5. Auth behavior is unknown

Risk: Hospital endpoint may require no token, a bearer token, or ingress-level auth.

Mitigation:

- Make `VLLM_KEY` optional.
- Add no-auth and bearer-auth tests.
- Do not forward business internal token to hospital VLM.

## 10. Implementation Checklist

- [ ] Implement `ocr-adapter/app/backends/vllm.py`.
- [ ] Pass `Settings` into `VllmBackend(settings)`.
- [ ] Add VLLM config fields and env parsing.
- [ ] Add VLLM URL shape validation and timeout budget fields.
- [ ] Add PDF decode/render helpers with resource cleanup.
- [ ] Add chat completion request builder.
- [ ] Add response parser for `choices[0].message.content`.
- [ ] Add zhipu-like response normalizer.
- [ ] Add bounded concurrency and ordered page collection.
- [ ] Add per-page timeout and total batch timeout.
- [ ] Add error mapping.
- [ ] Add adapter tests.
- [ ] Update compose env blocks.
- [ ] Update deploy/healthcheck scripts.
- [ ] Update `ocr-adapter/README.md`.
- [ ] Update main PDF/OCR plan rev12 or add an amendment: "private VLM backend is required for hospital production; zhipu_cloud remains dev/middle-machine backend".

## 11. Suggested Validation Commands

```bash
cd ocr-adapter
python -m unittest discover -s tests -p 'test_*.py' -v
```

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_pdf_router \
  backend.tests.unit.test_config_pdf_ocr_defaults \
  backend.tests.unit.test_system_settings_pdf_strategy -v
```

```bash
docker compose -f docker-compose.yml config --quiet
docker compose -f docker-compose.prod.yml config --quiet
bash -n scripts/deploy.sh scripts/healthcheck.sh scripts/post-deploy-check.sh scripts/smoke-test.sh
```

If hospital network is reachable:

```bash
curl -sS http://172.18.11.95:8085/v1/models
```

Then run the manual adapter probe in §7.

## 12. Review Questions For Claude

1. Is the plan correctly scoped to `OCR_BACKEND=vllm` rather than `glmocr_sdk`, given `/glmocr/parse` is 404 and `/v1/chat/completions` exists?
2. Is the simplified `layout_details` contract sufficient for `backend/app/parsing/vlm_ocr_parser.py`?
3. Should adapter fail the whole request on one page failure, or return partial page errors?
4. Is `VLLM_CONCURRENCY=2` safe as a default for hospital production?
5. Is optional `VLLM_KEY` enough for V0, given the probed hospital endpoint currently works without auth, or is there a real operational requirement to add auth-mode governance later?
6. Are deploy/healthcheck gates strict enough to prevent accidentally shipping `OCR_BACKEND=vllm` without `VLLM_URL`?
7. Are there any current tests that assume `OCR_BACKEND=vllm` is rejected and need to be updated?
