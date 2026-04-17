# Stage 1: Install dependencies
FROM python:3.11-slim AS deps

WORKDIR /deps
COPY pyproject.toml ./
RUN --mount=type=cache,target=/root/.cache/pip \
    python3 -c "import tomllib; \
deps = tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']; \
open('/tmp/requirements.txt','w').write('\n'.join(deps))" && \
    pip install -i https://pypi.tuna.tsinghua.edu.cn/simple \
    --trusted-host pypi.tuna.tsinghua.edu.cn \
    -r /tmp/requirements.txt

# Docker CLI: prefer host binary, fallback to Aliyun mirror
ARG TARGETARCH
COPY docker-cli-bin* /tmp/
RUN if [ -f /tmp/docker-cli-bin ]; then \
      mv /tmp/docker-cli-bin /usr/local/bin/docker; \
    else \
      ARCH=$(case ${TARGETARCH:-$(dpkg --print-architecture)} in \
        amd64) echo x86_64 ;; \
        arm64) echo aarch64 ;; \
        *) echo x86_64 ;; \
      esac) && \
      pip install -i https://pypi.tuna.tsinghua.edu.cn/simple \
        --trusted-host pypi.tuna.tsinghua.edu.cn httpx && \
      python3 -c "import httpx,sys,tarfile,io; \
        url=f'https://mirrors.aliyun.com/docker-ce/linux/static/stable/{sys.argv[1]}/docker-27.5.1.tgz'; \
        r=httpx.get(url,follow_redirects=True,timeout=120); \
        r.raise_for_status(); \
        t=tarfile.open(fileobj=io.BytesIO(r.content)); \
        m=t.getmember('docker/docker'); \
        m.name='docker'; \
        t.extract(m,'/usr/local/bin')" "$ARCH"; \
    fi && \
    chmod +x /usr/local/bin/docker

# Stage 2: Final image — clean /app with only source code, no build artifacts
FROM python:3.11-slim

# Copy installed packages and binaries from deps stage
COPY --from=deps /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=deps /usr/local/bin /usr/local/bin

WORKDIR /app
COPY . .

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
