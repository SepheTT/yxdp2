# 院内离线部署执行单

适用对象：医院内网部署运维同事  
适用版本：2026-06-09 离线交付包  
目标：把中间机已验证通过的系统、运行数据、skill、资源文件部署到医院内网，并让 `病历质控0519`、`病历质控0603` 自动处于 API 可调用状态。

> 请优先按本文档执行。除非脚本报错，否则不需要手工进入容器、不需要手工执行 SQL、不需要手工运行 seed 的 Python 命令。

## 1. 运维需要拿到什么

研发或交付人员会在中间机生成一个完整交付目录：

```text
/opt/yxdp2-main.new/offline-delivery/medai-offline-20260609
```

请把整个目录交给运维，不要只给两个 `.tar.gz` 文件。目录应包含：

```text
medai-offline-20260609/
  medai-release-fbf076d5.tar.gz
  runtime-seed-949668df-20260609-bound.tar.gz
  DEPLOYMENT_MANIFEST.json
  hospital.env.example
  check-env.sh
  install.sh
  import-seed.sh
  verify.sh
  validate_offline_delivery_dir.sh
  scripts/
  reports/
```

其中：

| 文件 | 用途 |
|---|---|
| `medai-release-fbf076d5.tar.gz` | 程序离线包，包含 Docker 镜像、compose、部署脚本。 |
| `runtime-seed-949668df-20260609-bound.tar.gz` | 运行数据包，包含 skill、发布版本、API 暴露配置、资源文件。 |
| `DEPLOYMENT_MANIFEST.json` | 交付清单：包名、SHA256、期望 API ID、来源 commit、应包含的脚本/文档清单。 |
| `hospital.env.example` | 医院配置模板。 |
| `check-env.sh` | 校验医院配置是否填完整。 |
| `install.sh` | 安装或升级程序。 |
| `import-seed.sh` | 导入运行数据、skill、API 暴露配置和资源文件。 |
| `verify.sh` | 验证部署是否成功。 |
| `validate_offline_delivery_dir.sh` | 交付目录自检（包 SHA256、脚本/文档齐全），不需要 docker 和数据库。 |
| `reports/` | 每一步的 JSON 回执报告，成功失败都会写，出问题时把最新一份发给研发。 |

## 2. 中间机生成交付目录

如果交付目录还没有生成，请在中间机执行：

```bash
cd /opt/yxdp2-main.new
bash scripts/prepare_hospital_offline_delivery.sh
```

生成后检查：

```bash
ls -lh /opt/yxdp2-main.new/offline-delivery/medai-offline-20260609
cat /opt/yxdp2-main.new/offline-delivery/medai-offline-20260609/DEPLOYMENT_MANIFEST.json
```

本次默认使用的两个源文件是：

```text
程序包:
/opt/yxdp2-main.new/releases/medai-release-fbf076d5.tar.gz

运行数据包:
/var/lib/docker/volumes/medai-os-prod_storage_data/_data/offline-seed/2026-06-09-949668df-bound-strict/runtime-seed-949668df-20260609-bound.tar.gz
```

## 3. 把交付目录传到医院服务器

目标路径建议固定为：

```text
/opt/medai-offline/medai-offline-20260609
```

如果中间机能 SSH 到医院服务器，在中间机执行：

```bash
HOSPITAL_HOST='<院内服务器IP>'
HOSPITAL_USER='root'
HOSPITAL_PORT='22'

ssh -p "$HOSPITAL_PORT" "$HOSPITAL_USER@$HOSPITAL_HOST" \
  'mkdir -p /opt/medai-offline'

rsync -aP -e "ssh -p $HOSPITAL_PORT" \
  /opt/yxdp2-main.new/offline-delivery/medai-offline-20260609 \
  "$HOSPITAL_USER@$HOSPITAL_HOST:/opt/medai-offline/"
```

如果医院服务器不能直连中间机，可以用 U 盘、堡垒机、内网文件交换区等方式传输。最终医院服务器上必须存在：

```text
/opt/medai-offline/medai-offline-20260609
```

## 4. 医院服务器基础检查

在医院服务器上执行：

```bash
docker --version
docker compose version
python3 --version
df -h
```

要求：

| 项目 | 要求 |
|---|---|
| 系统 | Linux x86_64 |
| Docker | 已安装 |
| Docker Compose | V2 可用 |
| Python | 3.9+ |
| 磁盘 | 建议至少 50GB 可用 |
| 端口 | 默认使用 80 端口 |

创建默认目录：

```bash
mkdir -p /opt/medai
mkdir -p /opt/medai-offline
mkdir -p /var/yxdp2/storage
chmod 755 /opt/medai /opt/medai-offline /var/yxdp2/storage
```

默认路径说明：

| 路径 | 说明 |
|---|---|
| `/opt/medai` | 程序部署目录。 |
| `/opt/medai-offline` | 离线交付目录。 |
| `/var/yxdp2/storage` | 业务文件、skill bundle、API 产物、资源文件持久化目录。 |

## 5. 校验包完整性

进入交付目录，执行自检脚本（不需要 docker 和数据库）：

```bash
cd /opt/medai-offline/medai-offline-20260609
./validate_offline_delivery_dir.sh
```

自检会按 `DEPLOYMENT_MANIFEST.json` 校验两个包的 SHA256、脚本和文档是否齐全，
并把 JSON 报告写入 `reports/`。看到 `"ok": true` 才能继续部署；失败时按报告里
的 `blockers` 重新传包或联系研发重新生成交付目录。

如果这是交付给医院前的验证机演练，请按部署手册“2.1 验证机完整验收”运行
`./acceptance-harness.sh --execute --dedicated-validation-machine`，并提供代表性多页
PDF 与 external API token。不要在正式验收中使用 `--accept-skipped-smoke`；它只适合
没有真实 token/PDF 时的纯静态演练，不能证明 external API、OCR 或运行时模型可用。
`--require-model` 也只是配置级断言，实际模型以真实 smoke/运行诊断为准。

也可以手工核对 SHA256：

```bash
sha256sum medai-release-fbf076d5.tar.gz
sha256sum runtime-seed-949668df-20260609-bound.tar.gz
```

期望输出：

```text
e8827396a76f6b9017049ace10d774dceaea0f5ba3a20b44672b0df9278e62fd  medai-release-fbf076d5.tar.gz
12d8a9c6da2ac82d643870502f831d1152640b9d3e3defbead0893f60527d016  runtime-seed-949668df-20260609-bound.tar.gz
```

如果 SHA 不一致，不要继续部署，请重新传包。

## 6. 填写医院配置 hospital.env

`hospital.env` 是唯一人工配置入口；`/opt/medai/.env.production` 由
`install.sh` 自动生成（旧文件自动备份），不要手工编辑。模板按
A（必填）/B（默认）/C（脚本派生）/D（导入后管理端录入）四层分组，
详细说明见部署手册第 5 节。

复制模板：

```bash
cd /opt/medai-offline/medai-offline-20260609
cp -n hospital.env.example hospital.env
chmod 600 hospital.env
vi hospital.env
```

必须填写以下字段（即模板 A 组）：

| 变量 | 示例/生成方式 | 说明 |
|---|---|---|
| `DOMAIN_NAME` | `10.10.10.20` 或 `medai.hospital.local` | 院内访问 IP 或域名。 |
| `JWT_SECRET` | `openssl rand -hex 32` | 登录 token 签名密钥。 |
| `INITIAL_ADMIN_PASSWORD` | 运维自定强密码 | 首次管理员密码。 |
| `POSTGRES_PASSWORD` | `openssl rand -hex 32` | PostgreSQL 密码。 |
| `REDIS_PASSWORD` | `openssl rand -hex 32` | Redis 密码。 |
| `SETTINGS_ENCRYPTION_KEY` | `openssl rand -base64 32` | 加密模型 provider key，必须长期保存。 |
| `LLM_API_BASE` | `http://<llm-gateway>/v1` | 院内 OpenAI-compatible LLM 地址。 |
| `LLM_API_KEY` | 院内模型网关 key | 网关无鉴权时也按医院要求填固定值。 |
| `LLM_MODEL_NAME` | `Qwen3.6-27B` 或院内 27B 实际 model id | 院内 27B 模型名；若现场 model id 不同，同时把 `CHAT_AVAILABLE_MODELS` 改成同一值。 |
| `EMBEDDING_API_BASE` | `http://<embedding-gateway>/v1` | 院内 embedding 地址。 |
| `EMBEDDING_API_KEY` | 院内 embedding key | 网关无鉴权时也按医院要求填固定值。 |
| `EMBEDDING_MODEL_NAME` | `bge-m3` | embedding 模型名。 |
| `EMBEDDING_DIM` | `1024` | 必须与 embedding 模型真实维度一致。 |
| `ADAPTER_INTERNAL_TOKEN` | `openssl rand -hex 32` | backend/worker 调 OCR adapter 的内部 token。 |

生成随机值：

```bash
openssl rand -hex 32
openssl rand -base64 32
```

建议保持默认的字段：

```text
STORAGE_HOST_PATH=/var/yxdp2/storage
MODEL_REGISTRY_ENABLED=false
LLM_FORCE_DEFAULT_MODEL_FOR_TASKS=true
CHAT_AVAILABLE_MODELS=Qwen3.6-27B
LLM_MOCK_MODE=false
RERANKER_ENABLED=false
VLM_OCR_ENABLED=true
OCR_BACKEND=mineru_selfhost
MINERU_SELFHOST_BACKEND=pipeline
MINERU_SELFHOST_AB_ENABLED=false
VLM_OCR_RETRY_LOCAL_TIMEOUT=false
VLM_OCR_MAX_PAGES=100
VLM_OCR_BATCH_MAX_PAGES=100
VLM_OCR_BATCH_MAX_SIZE_MB=50
MINERU_APPLY_TIMEOUT_SECONDS=15
MINERU_POLL_TIMEOUT_SECONDS=600
MINERU_DOWNLOAD_TIMEOUT_SECONDS=20
VLM_OCR_TIMEOUT_SECONDS=700
DOCUMENT_IR_UNIFIED_INGEST_MODE=active
```

默认 OCR 是院内自部署 MinerU `/tasks` 协议，运维只需要补：

```text
MINERU_SELFHOST_API_BASE=http://<院内mineru-api>:8000
MINERU_SELFHOST_TOKEN=<无鉴权可留空>
```

不要把 `MINERU_SELFHOST_BACKEND` 改成 `hybrid-auto-engine`，除非医院 GPU/VLM MinerU 已经通过代表性多页 PDF 的真实 smoke 验收。

如果医院使用院内 vLLM OCR，才改成：

```text
OCR_BACKEND=vllm
VLLM_URL=http://<院内-vllm-ocr>/v1
VLLM_KEY=<如无鉴权可按医院网关要求填固定值>
VLLM_MODEL=glm-ocr
VLLM_MAX_PAGES=4
VLM_OCR_MAX_PAGES=4
VLM_OCR_RETRY_LOCAL_TIMEOUT=true
```

如果医院使用云端 MinerU，才改成：

```text
OCR_BACKEND=mineru_api
MINERU_API_BASE=https://mineru.net
MINERU_API_TOKEN=<MinerU token>
VLM_OCR_RETRY_LOCAL_TIMEOUT=false
```

### 6.3 资料库 PDF 的 MinerU 激活前置条件

资料库上传的 PDF 固定使用 MinerU 精确解析（表格优先）；病例分析和沙箱仍使用各自的 PDF 默认策略。要让新资料库版本在验证后成为可检索依据，除了上面的 MinerU adapter 就绪外，还必须同时满足：

1. `DOCUMENT_IR_UNIFIED_INGEST_MODE=active` 已作为部署环境变量显式写入；缺失或 `shadow` 只会验证并暂缓激活。
2. 管理员在“平台设置 → 文档”中点击“确认院内 MinerU 授权”，保存 `knowledge_document_ocr_policy=local_trusted`。这是对院内处理边界的审计决策，不是密钥配置，也不会自动重跑历史文件。
3. 页面“资料库 MinerU 精确解析”显示“可激活资料库版本”。若仍有阻断原因，先修复该部署/授权条件，不要手工修改数据库指针或批量重试旧文档。

完成这三项后，用一份无敏感的代表性资料库 PDF 做真实验收，确认 Document IR、表格结构、PG/Qdrant 当前版本和检索结果都来自同一个新 parse run。

可选：如果需要验证调用方原 external API token 是否可用，在 `hospital.env` 里临时填写：

```text
EXTERNAL_API_TOKEN=<调用方原 Bearer token>
```

说明：`EXTERNAL_API_TOKEN` 只用于 `verify.sh` 做接口验证，不会写入系统生产配置。

## 7. 执行部署

### 7.1 校验配置

```bash
cd /opt/medai-offline/medai-offline-20260609
./check-env.sh
```

成功示例：

```text
[check-env] OK: /opt/medai-offline/medai-offline-20260609/hospital.env
[check-env] OCR_BACKEND=mineru_selfhost MODEL_REGISTRY_ENABLED=false
```

同时 `reports/` 会写出 `offline-config-check-report/v1` JSON 回执
（成功失败都写），按 A/B/C/D 四层列出每个配置项的状态与缺失项的
`next_action`；secret 只有 set/masked 标记，不含值。

如果失败，按提示（或回执 `blockers`/`next_actions`）补齐 `hospital.env`，
不要继续执行安装。

### 7.2 安装或升级程序

```bash
cd /opt/medai-offline/medai-offline-20260609
./install.sh
```

脚本会自动：

1. 校验 `hospital.env`。
2. 校验 release 包 SHA256。
3. 把 release 包和 seed 包复制到 `/opt/medai-offline/`。
4. 解出部署脚本到 `/opt/medai`。
5. 用 `hospital.env` 生成 `/opt/medai/.env.production`（已存在时先备份为
   `.env.production.bak.<时间戳>`；install 回执 `env_production_diff`
   记录 key 级差异，不含值）。
6. 自动判断首次安装还是升级。
7. 调用 `/opt/medai/scripts/deploy.sh install|update` 导入镜像并启动服务。

如果明确是全新机器，也可以执行：

```bash
./install.sh --mode install
```

如果明确是升级已有机器，也可以执行：

```bash
./install.sh --mode update
```

### 7.3 导入运行数据、skill 和 API 暴露配置

先 dry-run：

```bash
cd /opt/medai-offline/medai-offline-20260609
./import-seed.sh
```

确认 dry-run 没有报错后，执行真实导入：

```bash
./import-seed.sh --execute
```

脚本会自动：

1. 找到 backend 容器。
2. 把 seed 包复制进 backend 容器。
3. 运行 seed 校验 + schema 兼容性审计 + 替换范围审计（只读）。
4. dry-run 导入。
5. （需要时）强制全量备份并校验备份产物。
6. 真实导入。
7. 重启 backend、worker、external-worker、kb-worker、frontend、nginx、ocr-adapter。

注意：

- 全新院内部署（库里没有业务数据）：上面两条命令即可，脚本自动启用替换导入。
- **已有生产数据的环境**：脚本会拒绝直接覆盖，必须先人工评审并签核
  `reports/runtime-seed-replace-scope-audit-*.json`，再执行
  `./import-seed.sh --execute --replace-runtime --scope-audit <签核报告.json>`
  （详细规则见 runbook 6.3）。此时脚本会强制先做全量备份。
- `--skip-backup` 仅用于验证机演练，院内禁止使用。
- 升级失败回滚：`./import-seed.sh --rollback /opt/medai/backups/<时间戳> --execute`。
- **本次交付含 KB 文档时**：导入完成后必须按 runbook 6.3.1 触发 KB 检索重建（reingest）
  并等待文档达到 `is_searchable=true` 且 `index_status='success'`，再做 7.4 的验证；
  仅入队不算完成。

### 7.4 验证部署结果

```bash
cd /opt/medai-offline/medai-offline-20260609
./verify.sh
```

成功示例：

```text
[offline-verify] verification passed
```

`verify.sh` 会检查：

1. 服务状态。
2. `/health`。
3. `病历质控0519` 是否已发布且 ready。
4. `病历质控0603` 是否已发布且 ready。
5. `chart_qc_0519.v1` 是否 active。
6. `chart_qc_0603.v1` 是否 active。
7. 如果填写了 `EXTERNAL_API_TOKEN`，会用调用方 token 请求 `/api/v1/external/skills`。

## 8. 部署完成后的预期状态

| 检查项 | 期望 |
|---|---|
| Web 入口 | `http://<DOMAIN_NAME>/` 可访问。 |
| 健康检查 | `http://<DOMAIN_NAME>/health` 正常。 |
| `病历质控0519` | 已发布，runtime ready，bundle ready。 |
| `病历质控0603` | 已发布，runtime ready，bundle ready。 |
| external API | `chart_qc_0519.v1` 和 `chart_qc_0603.v1` active。 |
| 调用方 token | 可以继续使用原 `Authorization: Bearer <token>`。 |

## 9. 出错时怎么收集信息

每次执行 `install.sh` / `import-seed.sh` / `verify.sh`，无论成功失败，都会在
交付目录 `reports/` 写一份 JSON 回执（`offline-install-report-*.json` /
`offline-import-report-*.json` / `offline-verify-report-*.json`）。报告里的
`ok`、`failed_stage`、`blockers` 指明卡在哪一步；报告不含密码和密钥，
出错时请先把最新一份报告发给研发：

```bash
cd /opt/medai-offline/medai-offline-20260609
ls -t reports/ | head -5
```

如果 `install.sh` 失败：

```bash
cd /opt/medai
./scripts/deploy.sh status
docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 backend
docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 ocr-adapter
```

如果 `import-seed.sh` 失败：

```bash
cd /opt/medai-offline/medai-offline-20260609
./import-seed.sh
```

如果 `verify.sh` 失败：

```bash
cd /opt/medai
./scripts/deploy.sh status
docker compose -f docker-compose.prod.yml --env-file .env.production ps
docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 backend
docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 external-worker
```

把以上输出发给研发排查。

## 10. 最短操作清单

中间机：

```bash
cd /opt/yxdp2-main.new
bash scripts/prepare_hospital_offline_delivery.sh
```

传输目录：

```text
/opt/yxdp2-main.new/offline-delivery/medai-offline-20260609
  -> /opt/medai-offline/medai-offline-20260609
```

医院服务器：

```bash
cd /opt/medai-offline/medai-offline-20260609
./validate_offline_delivery_dir.sh
cp -n hospital.env.example hospital.env
vi hospital.env
./check-env.sh
./install.sh
./import-seed.sh --execute
./verify.sh
```

执行到 `./verify.sh` 显示 `verification passed`，本次院内离线部署完成。
