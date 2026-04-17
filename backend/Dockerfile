FROM python:3.11-slim AS base

# Install Docker CLI (needed for deep_agent sandbox execution)
# Use static binary to avoid apt/network issues
ARG TARGETARCH
RUN ARCH=$(case ${TARGETARCH:-$(dpkg --print-architecture)} in \
      amd64) echo x86_64 ;; \
      arm64) echo aarch64 ;; \
      *) echo x86_64 ;; \
    esac) && \
    pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn httpx && \
    python3 -c "import httpx,sys,tarfile,io; \
      url=f'https://download.docker.com/linux/static/stable/{sys.argv[1]}/docker-27.5.1.tgz'; \
      r=httpx.get(url,follow_redirects=True,timeout=60); \
      t=tarfile.open(fileobj=io.BytesIO(r.content)); \
      m=t.getmember('docker/docker'); \
      m.name='docker'; \
      t.extract(m,'/usr/local/bin')" "$ARCH" && \
    chmod +x /usr/local/bin/docker

WORKDIR /app

COPY pyproject.toml ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn .

COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
