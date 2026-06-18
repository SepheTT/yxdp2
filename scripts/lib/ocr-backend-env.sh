#!/usr/bin/env bash
# Pure library. Sourcing MUST NOT execute anything (no top-level commands).
#
# check_ocr_backend_env: validates ONLY provider-specific OCR env.
#   On error prints message to stdout and returns 1 (never exits / never `die`).
#   This keeps healthcheck-style aggregation working (callers decide die vs fail).
#
#   deploy:      _e=$(check_ocr_backend_env) || die "$_e"
#   healthcheck: if msg=$(check_ocr_backend_env); then pass ...; else fail "$msg"; fi
#
# Script-level checks (e.g. ADAPTER_INTERNAL_TOKEN) stay in the calling scripts.
check_ocr_backend_env() {
  local py="${PYTHON_BIN:-python3}"
  case "${OCR_BACKEND:-mineru_api}" in
    mineru_api)
      [[ -n "${MINERU_API_TOKEN:-}" ]] || { echo "OCR_BACKEND=mineru_api 时 MINERU_API_TOKEN 不能为空"; return 1; }
      [[ "${VLM_OCR_RETRY_LOCAL_TIMEOUT:-true}" == "false" ]] || { echo "OCR_BACKEND=mineru_api 时 VLM_OCR_RETRY_LOCAL_TIMEOUT 必须为 false，避免本地 timeout 后重复提交 MinerU"; return 1; }
      ;;
    mineru_selfhost)
      [[ -n "${MINERU_SELFHOST_API_BASE:-}" ]] || { echo "OCR_BACKEND=mineru_selfhost 时 MINERU_SELFHOST_API_BASE 不能为空"; return 1; }
      [[ -n "${MINERU_SELFHOST_BACKEND:-}" ]] || { echo "OCR_BACKEND=mineru_selfhost 时 MINERU_SELFHOST_BACKEND 不能为空；默认建议 pipeline"; return 1; }
      [[ -n "${MINERU_SELFHOST_AB_ENABLED:-}" ]] || { echo "OCR_BACKEND=mineru_selfhost 时 MINERU_SELFHOST_AB_ENABLED 必须显式设置为 false/true；默认建议 false"; return 1; }
      [[ "${MINERU_SELFHOST_AB_ENABLED:-}" == "false" || "${MINERU_SELFHOST_AB_ENABLED:-}" == "true" ]] || { echo "OCR_BACKEND=mineru_selfhost 时 MINERU_SELFHOST_AB_ENABLED 只能为 false 或 true；默认建议 false"; return 1; }
      [[ "${VLM_OCR_RETRY_LOCAL_TIMEOUT:-true}" == "false" ]] || { echo "OCR_BACKEND=mineru_selfhost 时 VLM_OCR_RETRY_LOCAL_TIMEOUT 必须为 false，避免本地 timeout 后重复提交 MinerU"; return 1; }
      # 一次调用预算 = submit(apply)+poll+download；VLM_OCR_TIMEOUT 须覆盖三段 + 20s
      "$py" -c "import sys,os
g=lambda k,d:int(float(os.environ.get(k,d)))
a=g('MINERU_APPLY_TIMEOUT_SECONDS','15'); p=g('MINERU_POLL_TIMEOUT_SECONDS','300'); d=g('MINERU_DOWNLOAD_TIMEOUT_SECONDS','20'); v=g('VLM_OCR_TIMEOUT_SECONDS','180')
sys.exit(0 if v>=a+p+d+20 else 1)" \
        || { echo "VLM_OCR_TIMEOUT_SECONDS 必须 >= MINERU_APPLY+POLL+DOWNLOAD_TIMEOUT_SECONDS + 20"; return 1; }
      # 硬下限：院内开源 MinerU VLM 单文档解析 ~120s+，POLL>=300/VLM>=360，防 100/180 三段公式假绿
      "$py" -c "import sys,os
g=lambda k,d:int(float(os.environ.get(k,d)))
p=g('MINERU_POLL_TIMEOUT_SECONDS','300'); v=g('VLM_OCR_TIMEOUT_SECONDS','180')
sys.exit(0 if (p>=300 and v>=360) else 1)" \
        || { echo "OCR_BACKEND=mineru_selfhost 时 MINERU_POLL_TIMEOUT_SECONDS 必须 >= 300 且 VLM_OCR_TIMEOUT_SECONDS 必须 >= 360（院内解析 ~120s+，防 100/180 假绿）"; return 1; }
      "$py" -c "import sys,os
for k in ('VLM_OCR_MAX_PAGES','VLM_OCR_BATCH_MAX_PAGES','VLM_OCR_BATCH_MAX_SIZE_MB'):
    v=os.environ.get(k,'')
    if (not v.isdigit()) or int(v)<=0:
        sys.exit(1)
sys.exit(0)" \
        || { echo "OCR_BACKEND=mineru_selfhost 时 VLM_OCR_MAX_PAGES / VLM_OCR_BATCH_MAX_PAGES / VLM_OCR_BATCH_MAX_SIZE_MB 必须为正整数"; return 1; }
      ;;
    zhipu_cloud)
      [[ -n "${ZHIPU_API_KEY:-}" ]] || { echo "OCR_BACKEND=zhipu_cloud 时 ZHIPU_API_KEY 不能为空"; return 1; }
      [[ "${VLM_OCR_RETRY_LOCAL_TIMEOUT:-true}" == "true" ]] || { echo "OCR_BACKEND=zhipu_cloud 回滚旧 provider 时 VLM_OCR_RETRY_LOCAL_TIMEOUT 必须为 true，保留旧 timeout retry 行为"; return 1; }
      ;;
    vllm)
      [[ -n "${VLLM_URL:-}" ]] || { echo "OCR_BACKEND=vllm 时 VLLM_URL 不能为空"; return 1; }
      [[ "${VLM_OCR_RETRY_LOCAL_TIMEOUT:-true}" == "true" ]] || { echo "OCR_BACKEND=vllm 回滚旧 provider 时 VLM_OCR_RETRY_LOCAL_TIMEOUT 必须为 true，保留旧 timeout retry 行为"; return 1; }
      ;;
    *)
      echo "OCR_BACKEND 取值非法（允许 mineru_api / mineru_selfhost / zhipu_cloud / vllm）：${OCR_BACKEND:-}"; return 1
      ;;
  esac
  return 0
}
