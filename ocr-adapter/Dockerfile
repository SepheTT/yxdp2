FROM python:3.11-slim

WORKDIR /app

COPY pyproject.toml ./
RUN --mount=type=cache,target=/root/.cache/pip \
    python3 -c "import tomllib; deps = tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']; open('/tmp/requirements.txt','w').write('\\n'.join(deps))" && \
    pip install -i https://pypi.tuna.tsinghua.edu.cn/simple \
      --trusted-host pypi.tuna.tsinghua.edu.cn \
      -r /tmp/requirements.txt

RUN --mount=type=cache,target=/root/.cache/pip \
    python3 -c "import tomllib; deps = tomllib.load(open('pyproject.toml','rb'))['project']['optional-dependencies']['page-text-candidate']; open('/tmp/page-text-requirements.txt','w').write('\\n'.join(deps))" && \
    pip install -i https://pypi.tuna.tsinghua.edu.cn/simple \
      --trusted-host pypi.tuna.tsinghua.edu.cn \
      -r /tmp/page-text-requirements.txt

COPY app ./app

RUN --network=none python -c "from app.page_text_candidate import verified_model_params; verified_model_params()"

EXPOSE 8090
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090", "--workers", "4"]
