# Stage 1: Install dependencies
FROM python:3.11-slim AS deps

ARG RERANKER_MODEL_REPO=BAAI/bge-reranker-v2-m3
ARG RERANKER_MODEL_LOCAL_PATH=/opt/medai/models/bge-reranker-v2-m3
ARG PREFETCH_RERANKER_MODEL=1
ARG HF_ENDPOINT=
ENV HF_HOME=/opt/medai/hf_cache \
    TRANSFORMERS_CACHE=/opt/medai/hf_cache/transformers \
    HF_HUB_DISABLE_TELEMETRY=1

WORKDIR /deps
COPY pyproject.toml ./
# Tsinghua mirror for apt (trixie / Debian 13)
RUN rm -f /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources && \
    echo "deb https://mirrors.tuna.tsinghua.edu.cn/debian/ trixie main contrib non-free non-free-firmware" > /etc/apt/sources.list.d/tuna.list && \
    echo "deb https://mirrors.tuna.tsinghua.edu.cn/debian/ trixie-updates main contrib non-free non-free-firmware" >> /etc/apt/sources.list.d/tuna.list && \
    echo "deb https://mirrors.tuna.tsinghua.edu.cn/debian-security trixie-security main contrib non-free non-free-firmware" >> /etc/apt/sources.list.d/tuna.list && \
    apt-get update && \
    apt-get install -y --no-install-recommends build-essential zlib1g-dev && \
    rm -rf /var/lib/apt/lists/*
RUN --mount=type=cache,target=/root/.cache/pip \
    python3 -c "import tomllib; \
deps = tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']; \
open('/tmp/requirements.txt','w').write('\n'.join(deps))" && \
    pip install -i https://pypi.tuna.tsinghua.edu.cn/simple \
    --trusted-host pypi.tuna.tsinghua.edu.cn \
    -r /tmp/requirements.txt

RUN mkdir -p /opt/medai/models /opt/medai/hf_cache && \
    if [ "$PREFETCH_RERANKER_MODEL" = "1" ]; then \
      if [ -n "$HF_ENDPOINT" ]; then export HF_ENDPOINT; else unset HF_ENDPOINT; fi; \
      RERANKER_MODEL_REPO="$RERANKER_MODEL_REPO" RERANKER_MODEL_LOCAL_PATH="$RERANKER_MODEL_LOCAL_PATH" python3 -c "import os; from huggingface_hub import snapshot_download; repo=os.environ.get('RERANKER_MODEL_REPO','BAAI/bge-reranker-v2-m3'); local_path=os.environ.get('RERANKER_MODEL_LOCAL_PATH','/opt/medai/models/bge-reranker-v2-m3'); snapshot_download(repo_id=repo, local_dir=local_path, local_dir_use_symlinks=False); print(f'prefetched reranker model {repo} -> {local_path}')" ; \
    fi

# Docker CLI must match the image target architecture.  Never copy the build
# host's binary: an ARM macOS builder otherwise produces an x86 image with an
# ARM docker CLI, which only fails later when the worker opens a sandbox.
ARG TARGETARCH
RUN ARCH=$(case ${TARGETARCH:-$(dpkg --print-architecture)} in \
      amd64) echo x86_64 ;; \
      arm64) echo aarch64 ;; \
      *) echo x86_64 ;; \
    esac) && \
    pip install -i https://pypi.tuna.tsinghua.edu.cn/simple \
      --trusted-host pypi.tuna.tsinghua.edu.cn httpx && \
    python3 -c "import httpx,sys,tarfile,io; \
      url=f'https://download.docker.com/linux/static/stable/{sys.argv[1]}/docker-29.7.2.tgz'; \
      r=httpx.get(url,follow_redirects=True,timeout=120); \
      r.raise_for_status(); \
      t=tarfile.open(fileobj=io.BytesIO(r.content)); \
      m=t.getmember('docker/docker'); \
      m.name='docker'; \
      t.extract(m,'/usr/local/bin')" "$ARCH" && \
    chmod +x /usr/local/bin/docker

# Stage 2: Final image — clean /app with only source code, no build artifacts
FROM python:3.11-slim

ARG YXDP2_GIT_COMMIT=unknown

# Runtime identity receipts intentionally bind pid, start time and cwd.  The
# slim base image omits the read-only process tools used by that verifier.
# Checked-page text uses ICU's Traditional-Simplified C API via ctypes.
# Debian trixie provides the runtime library (including transliteration data).
COPY --from=deps /etc/apt/sources.list.d/tuna.list /etc/apt/sources.list.d/tuna.list
RUN rm -f /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources && \
    apt-get update && \
    apt-get install -y --no-install-recommends procps lsof libicu76 && \
    rm -rf /var/lib/apt/lists/*

ENV HF_HOME=/opt/medai/hf_cache \
    TRANSFORMERS_CACHE=/opt/medai/hf_cache/transformers \
    HF_HUB_DISABLE_TELEMETRY=1 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    RERANKER_MODEL_NAME=/opt/medai/models/bge-reranker-v2-m3 \
    RERANKER_USE_FP16=false \
    EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false \
    YXDP2_GIT_COMMIT=${YXDP2_GIT_COMMIT}

# Copy installed packages and binaries from deps stage
COPY --from=deps /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=deps /usr/local/bin /usr/local/bin
COPY --from=deps /opt/medai /opt/medai

WORKDIR /app
COPY . .

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
