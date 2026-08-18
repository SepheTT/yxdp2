# BGE Reranker 离线部署说明

本项目证据重排使用 `FlagEmbedding` 的 `FlagReranker`，默认模型为
`BAAI/bge-reranker-v2-m3`。为了避免院内正式环境无外网时首次运行失败，
生产发布包采用构建机预取、镜像内置、生产机离线导入的方式。

## 标准 Docker 发布路径

在有网构建机执行：

```bash
./scripts/build.sh <git-ref>
```

构建过程会做三件事：

1. 从 `backend/pyproject.toml` 安装 `FlagEmbedding==1.4.0` 和与其评分 API
   兼容的 `transformers==4.57.6`。禁止让依赖解析自动升级到 transformers 5.x。
2. 下载 `BAAI/bge-reranker-v2-m3` 到 `/opt/medai/models/bge-reranker-v2-m3`。
3. 在统一的 `medai-backend` runtime 镜像内运行
   `python -m app.cli.reranker_check --load-model`；`medai-worker` 及其他 worker
   服务只是该镜像的别名，启动命令由 Compose 覆盖。

生成的 `releases/medai-release-<sha>.tar.gz` 包含镜像层，因此生产机不需要
`pip install`，也不需要访问 HuggingFace。

生产 `.env.production` 推荐保持：

```env
RERANKER_ENABLED=true
RERANKER_MODEL_NAME=/opt/medai/models/bge-reranker-v2-m3
RERANKER_USE_FP16=false
EVIDENCE_RERANK_STRATEGY=hybrid
EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false
HF_HOME=/opt/medai/hf_cache
HF_HUB_OFFLINE=1
TRANSFORMERS_OFFLINE=1
```

`deploy.sh` 和 `post-deploy-check.sh` 会在 worker 容器内再次执行模型加载校验。
如果 `EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=true` 且策略不是 `llm`，部署会失败，
避免 BGE 缺失时静默退回高成本 LLM rerank。

## 构建机网络镜像

如果构建机不能直连 HuggingFace，可设置：

```bash
HF_ENDPOINT=https://hf-mirror.com ./scripts/build.sh <git-ref>
```

也可以显式覆盖模型仓库或容器内路径：

```bash
RERANKER_MODEL_REPO=BAAI/bge-reranker-v2-m3 \
RERANKER_MODEL_LOCAL_PATH=/opt/medai/models/bge-reranker-v2-m3 \
./scripts/build.sh <git-ref>
```

`PREFETCH_RERANKER_MODEL=0` 只应用于临时调试构建。生产发布包不要关闭预取，
否则 `deploy.sh` 的 reranker 校验会失败。

## 源码/venv 离线补装路径

如果现场不是 Docker 镜像部署，而是源码和虚拟环境部署，可以在有网机器额外准备
补充资产包：

```bash
./scripts/prepare-reranker-offline-assets.sh
```

默认 wheelhouse 面向 Linux x86_64 / CPython 3.11：

```env
RERANKER_TARGET_PLATFORM=manylinux2014_x86_64
RERANKER_TARGET_PYTHON_VERSION=3.11
RERANKER_TARGET_IMPLEMENTATION=cp
RERANKER_TARGET_ABI=cp311
```

如果要给 ARM64 或其它 Python 版本准备资产，先覆盖这些变量。只有在构建机和目标机
OS/arch 完全一致时，才建议设置 `RERANKER_DOWNLOAD_CURRENT_PLATFORM=true` 使用当前平台。

该脚本会生成：

```text
releases/reranker-offline-assets-<timestamp>/
  wheelhouse/
  models/bge-reranker-v2-m3/
  README.txt
releases/reranker-offline-assets-<timestamp>.tar.gz
```

在无网机器安装：

```bash
PYTHON_BIN=/path/to/backend/.venv/bin/python \
TARGET_MODEL_DIR=/opt/medai/models/bge-reranker-v2-m3 \
./scripts/install-reranker-offline-assets.sh reranker-offline-assets-<timestamp>.tar.gz
```

安装脚本会从 `wheelhouse` 离线安装 `FlagEmbedding`，复制模型目录，并执行：

```bash
python -m app.cli.reranker_check --load-model
```

## 常见故障

- `No module named 'FlagEmbedding'`：镜像或 venv 没装 `FlagEmbedding`，重新构建发布包或运行离线安装脚本。
- `XLMRobertaTokenizer ... prepare_for_model`：安装了不兼容的 transformers 5.x；
  使用发布包固定的 `transformers==4.57.6` 重新构建，加载校验也必须完成一次真实评分探针。
- `local reranker model path does not exist`：`RERANKER_MODEL_NAME` 指向的模型目录不存在，检查镜像构建是否预取模型，或检查现场 `TARGET_MODEL_DIR`。
- 运行时间突然变长：检查 `EVIDENCE_RERANK_LLM_FALLBACK_ENABLED` 是否被旧 `.env.production` 保留为 `true`。
- 模型下载失败：构建机配置 `HF_ENDPOINT`，或先用 `prepare-reranker-offline-assets.sh` 验证网络和镜像源。
- 自定义 compose service 名称：部署脚本默认对 `worker` service 执行 reranker gate；如果改名，需要同步调整 `deploy.sh`、`post-deploy-check.sh`、`healthcheck.sh` 和 `smoke-test.sh`。
