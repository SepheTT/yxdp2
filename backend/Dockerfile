FROM python:3.11-slim AS base

# Docker CLI is needed for deep_agent sandbox execution.
# deploy.sh copies the host docker binary into the build context
# before running `docker compose build`.
COPY docker-cli-bin /usr/local/bin/docker
RUN chmod +x /usr/local/bin/docker

WORKDIR /app

COPY pyproject.toml ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn .

COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
