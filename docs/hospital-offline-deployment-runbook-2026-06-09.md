# 院内离线部署操作手册（脚本版）

适用范围：把中间机已经验证通过的程序包、运行数据、skill、资源文件部署到医院内网环境，并让 `病历质控0519`、`病历质控0603` 部署后自动处于外部 API 可调用状态。

这版手册的原则是：运维只需要改一份 `hospital.env`，然后执行 `install.sh`、`import-seed.sh`、`verify.sh`。大段 `docker cp`、容器内 SQL、seed 导入命令都已经封装进脚本。

## 1. 本次交付物

在中间机上执行交付脚本后，会生成一个完整交付目录：

```text
/opt/yxdp2-main.new/offline-delivery/medai-offline-20260609
```

目录里会包含：

| 文件/目录 | 说明 |
|---|---|
| `medai-release-fbf076d5.tar.gz` | 程序离线 release 包，约 7.2GB。 |
| `runtime-seed-949668df-20260609-bound.tar.gz` | 运行数据/skill/资产 seed 包，约 29MB。 |
| `DEPLOYMENT_MANIFEST.json` | 本次交付清单，含包名、SHA256、期望 API ID、来源 commit、生成脚本版本/哈希、应包含的脚本与文档清单。 |
| `hospital.env.example` | 医院内网配置模板，运维复制为 `hospital.env` 后填写。 |
| `install.sh` | 院内安装/升级程序包。 |
| `import-seed.sh` | 院内导入 runtime seed。 |
| `verify.sh` | 院内验证服务、skill 发布状态、external API 暴露状态。 |
| `check-env.sh` | 单独校验 `hospital.env`。 |
| `validate_offline_delivery_dir.sh` | 交付目录自检（manifest/包 SHA256/脚本文档齐全），不依赖 docker/DB，中间机交付前与院内 install 前都可执行。 |
| `scripts/` | 上面 wrapper 调用的实际脚本（含 `scripts/lib/offline-report.sh` 报告公共函数）。 |
| `reports/` | install/import/verify/自检的 JSON 回执报告（成功失败都会写）。 |

本次已验证的源文件路径如下，脚本默认使用这些路径：

| 类型 | 中间机完整路径 | SHA256 |
|---|---|---|
| 程序 release 包 | `/opt/yxdp2-main.new/releases/medai-release-fbf076d5.tar.gz` | `e8827396a76f6b9017049ace10d774dceaea0f5ba3a20b44672b0df9278e62fd` |
| runtime seed 包 | `/var/lib/docker/volumes/medai-os-prod_storage_data/_data/offline-seed/2026-06-09-949668df-bound-strict/runtime-seed-949668df-20260609-bound.tar.gz` | `12d8a9c6da2ac82d643870502f831d1152640b9d3e3defbead0893f60527d016` |

seed 校验结果：

```text
ok=true
missing_assets=0
reference_errors=[]
warning: llm_provider 使用 skeleton 模式，院内必须重新录入模型 provider key
```

## 2. 中间机生成交付目录

在中间机执行：

```bash
cd /opt/yxdp2-main.new
bash scripts/prepare_hospital_offline_delivery.sh
```

成功后检查：

```bash
ls -lh /opt/yxdp2-main.new/offline-delivery/medai-offline-20260609
cat /opt/yxdp2-main.new/offline-delivery/medai-offline-20260609/DEPLOYMENT_MANIFEST.json
```

`prepare_hospital_offline_delivery.sh` 最后会自动执行一次交付目录自检
（`validate_offline_delivery_dir.sh`），自检失败时 prepare 直接报错退出。
也可以随时手工重跑：

> 来源不可证的 release（`DEPLOYMENT_MANIFEST.json` 的 `application.release_git_sha`
> 为 null，即 release 包旁没有 `RELEASE.json` sidecar）会被自检判为 **blocker**：
> 这种包几乎一定是 Phase 1 之前构建的，到院内 `import-seed.sh` 预检也会被拒，
> 所以在中间机打包阶段就拦住。正式交付请用当前 `build.sh` 重新构建 release（会自动
> 生成 sidecar）。仅在验证机演练、确实要用旧包时，才给 prepare 或 validate 传
> `--allow-unprovable-release` 把它降级为 warning——**绝不可用于院内交付**。

```bash
cd /opt/yxdp2-main.new/offline-delivery/medai-offline-20260609
./validate_offline_delivery_dir.sh
```

自检会输出 JSON 报告（schema `offline-delivery-dir-validate-report/v1`）到
`reports/` 并打印到 stdout，内容包括：manifest 可解析、release/seed 包存在且
SHA256 与 manifest 一致、`scripts_included`/`docs_included` 列出的文件齐全且脚本
可执行、`hospital.env.example` 存在。

### 2.1 验证机完整验收（交付给医院前）

如果有专用验证机，应先在验证机上跑完整验收，再把包交给院内运维。这个步骤不是
简单看 Docker 是否启动，而是把安装、seed 导入、KB/Qdrant、external readiness、
external smoke、医保申诉 fixture 回归串起来，并生成 `offline-acceptance-report/v1`
和底层 JSON 回执。

推荐命令：

```bash
cd /opt/medai-offline/medai-offline-20260609

./acceptance-harness.sh --execute --dedicated-validation-machine \
  --deploy-dir /data/aiqc/medai \
  --env ./hospital.env \
  --base-url http://127.0.0.1 \
  --smoke-file /path/to/representative-multipage.pdf \
  --external-api-token-file /path/to/external-api-token.txt
```

正式验收必须提供代表性多页 PDF 和 external API token，让 `病历质控0519`、
`病历质控0603` 真实走一次 external API、OCR 和运行时模型链路。缺少 smoke 文件或
token 时，harness 默认会把真实 smoke 未执行记为 blocker。

`--accept-skipped-smoke` 只能用于纯离线/静态演练：它会把“没有真实 smoke”降级为
warning，但不会证明 external API、OCR、运行时实际模型可用。正式交付验收不要使用。

`--require-model <model-name>` 只是配置级断言：它检查有效配置里是否精确包含目标模型名，
不能替代真实运行时模型证明。如果要确认“UI 显示 27B，实际也跑 27B”，仍必须看真实
smoke 或运行诊断证据。

默认情况下，大的 release 包使用硬链接放入交付目录，避免在中间机上重复占用 7GB。如果需要真正复制文件，例如交付目录在另一个磁盘上，执行：

```bash
cd /opt/yxdp2-main.new
bash scripts/prepare_hospital_offline_delivery.sh --copy
```

如以后换了新 release 或新 seed，可以显式指定：

```bash
cd /opt/yxdp2-main.new
bash scripts/prepare_hospital_offline_delivery.sh \
  --release /opt/yxdp2-main.new/releases/medai-release-<sha>.tar.gz \
  --seed /var/lib/docker/volumes/medai-os-prod_storage_data/_data/offline-seed/<目录>/runtime-seed-<sha>.tar.gz \
  --output /opt/yxdp2-main.new/offline-delivery/medai-offline-<日期>
```

## 3. 把交付目录传到医院内网

推荐把整个目录传过去，不要只传两个 tar 包，否则院内就没有自动化脚本。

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

如果院内不能 SSH 直连，用 U 盘、堡垒机、文件交换区都可以。最终在医院服务器上应看到：

```text
/opt/medai-offline/medai-offline-20260609/
  medai-release-fbf076d5.tar.gz
  runtime-seed-949668df-20260609-bound.tar.gz
  DEPLOYMENT_MANIFEST.json
  hospital.env.example
  install.sh
  import-seed.sh
  verify.sh
  check-env.sh
  validate_offline_delivery_dir.sh
  scripts/
  reports/
```

在医院服务器上校验交付目录（推荐，物理介质传输后、install 前执行）：

```bash
cd /opt/medai-offline/medai-offline-20260609
./validate_offline_delivery_dir.sh
```

自检只依赖目录自身 + 常规 unix 工具 + python3（不需要 docker/数据库），会按
`DEPLOYMENT_MANIFEST.json` 校验两个包的 SHA256、脚本/文档齐全性，并把 JSON
报告写入 `reports/`。`"ok": true` 才继续部署；失败时按报告里的 `blockers`
重新传包或重新生成交付目录。

也可以手工核对 SHA256：

```bash
sha256sum medai-release-fbf076d5.tar.gz
sha256sum runtime-seed-949668df-20260609-bound.tar.gz
```

期望：

```text
e8827396a76f6b9017049ace10d774dceaea0f5ba3a20b44672b0df9278e62fd  medai-release-fbf076d5.tar.gz
12d8a9c6da2ac82d643870502f831d1152640b9d3e3defbead0893f60527d016  runtime-seed-949668df-20260609-bound.tar.gz
```

## 4. 医院服务器准备

以下命令建议用 `root` 执行。非 root 执行时，账号必须有 Docker 权限，并且对 `/opt/medai`、`/opt/medai-offline`、`/var/yxdp2/storage` 有写权限。

服务器基础要求：

- Linux x86_64。
- Docker 已安装。
- Docker Compose V2 可用。
- Python 3.9+ 可用。
- 磁盘建议至少预留 50GB。
- 80 端口可由 nginx 容器监听，或由医院网关转发到本机 80。

检查命令：

```bash
docker --version
docker compose version
python3 --version
df -h
```

创建默认目录：

```bash
mkdir -p /opt/medai
mkdir -p /opt/medai-offline
mkdir -p /var/yxdp2/storage
chmod 755 /opt/medai /opt/medai-offline /var/yxdp2/storage
```

默认目录说明：

| 路径 | 用途 | 是否建议修改 |
|---|---|---|
| `/opt/medai` | 程序部署目录。 | 不建议改。 |
| `/opt/medai-offline` | 离线交付包存放目录。 | 不建议改。 |
| `/var/yxdp2/storage` | 业务持久化文件、skill bundle、external 产物、seed 资产。 | 不建议改；如医院指定数据盘，可改 `STORAGE_HOST_PATH`。 |

## 5. 填写 hospital.env

`hospital.env` 是**唯一人工配置入口**：运维只编辑这一个文件。
`/opt/medai/.env.production` 由 `install.sh` 从发布包模板 + `hospital.env`
自动生成（文件头部记录由哪个 hospital.env、哪个脚本、何时生成），
**不要手工编辑**；改配置一律改 `hospital.env` 后重跑
`./check-env.sh` 和 `./install.sh --mode update`。

`hospital.env.example` 按四层分组（与 `check-env.sh` 回执里的分组一一对应）：

| 分组 | 含义 | 对应回执字段 |
|---|---|---|
| A. 运维必须填写 | 每家医院不同，装机前必填（见 5.1） | `required[]` |
| B. 有默认值通常不用改 | 模板预填，仅站点差异时改（见 5.2/5.3） | `optional_with_default[]` |
| C. 脚本派生 | install/模板派生写入 `.env.production`，运维不要手填 | `derived[]` |
| D. 导入后在管理端重新录入/确认 | DB 级 provider/token 配置（见下） | `secrets[]` 中 `source=secret_required_after_import` |

A 与 D **不是重复填写同一份 secret**：

- A 是 env 级 key（legacy route）：装机前填 `hospital.env`，由 install 写入
  `.env.production`。
- D 是 DB 级 provider/token 配置：runtime seed 以 skeleton/metadata 模式导出，
  不含明文 key；`./import-seed.sh` 之后按**导入回执**的
  `runtime_seed_modes.keys_requiring_manual_entry` 在管理端重新录入
  LLM provider key / 重发 external tenant token。

在医院服务器执行：

```bash
cd /opt/medai-offline/medai-offline-20260609
cp -n hospital.env.example hospital.env
chmod 600 hospital.env
vi hospital.env
```

### 5.1 必须填写的字段

这些值每家医院不同，不能在中间机包里预填。

| 变量 | 示例/生成方式 | 说明 |
|---|---|---|
| `DOMAIN_NAME` | `10.10.10.20` 或 `medai.hospital.local` | 院内访问 IP 或域名。 |
| `JWT_SECRET` | `openssl rand -hex 32` | 登录 token 签名密钥。 |
| `INITIAL_ADMIN_PASSWORD` | 运维自定强密码 | 首次管理员密码。 |
| `POSTGRES_PASSWORD` | `openssl rand -hex 32` | PostgreSQL 密码。 |
| `REDIS_PASSWORD` | `openssl rand -hex 32` | Redis 密码。 |
| `SETTINGS_ENCRYPTION_KEY` | `openssl rand -base64 32` | 加密模型 provider key。必须长期保存。 |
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

### 5.2 建议保持默认的字段

这些已经在 `hospital.env.example` 里写好，除非医院网络或模型方案不同，否则不要改：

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
```

说明：

- `MODEL_REGISTRY_ENABLED=false` 表示先走 legacy 环境变量路由，部署最稳定。
- `LLM_FORCE_DEFAULT_MODEL_FOR_TASKS=true` 会让 legacy 任务路由全部使用 `LLM_MODEL_NAME`。院内 27B 交付不要关闭它。（`model_router` 的任务默认值已全部迁至 `deepseek-v4-flash` / `qwen3.6-27b`，本文档早期版本提到的"历史 MiniMax 任务默认值"已不复存在。）
- **MiniMax-M2.7 为本项目永久禁用模型**：不得选用、路由、配置为可用模型，MiniMax 供应商端点同样禁用。判定与错误信息的单一真源是 `backend/app/core/forbidden_models.py`。启动时硬失败的受检字段（任一命中即拒绝启动）：

      LLM_MODEL_NAME              CHAT_AVAILABLE_MODELS       LLM_TASK_MODEL_OVERRIDES_JSON
      LLM_API_BASE / OPENAI_BASE_URL
      EMBEDDING_MODEL_NAME        EMBEDDING_API_BASE
      VLM_OCR_MODEL               VLM_OCR_API_BASE
      WEB_SEARCH_API_BASE

  除配置层外，registry 写入（新建/更新/启用/设默认/写路由）、模型解析出口、以及 chat/structured 的最终出站目标各有拦截。交付前若在配置或 registry 中发现 M2.7，必须替换为非 M2.7 模型，不得静默沿用。
- `RERANKER_ENABLED=false` 表示本包不启用在线/未打包的 reranker 模型；除非另行提供并验证离线模型资产，否则不要改成 `true`。
- `OCR_BACKEND=mineru_selfhost` 使用院内自部署 MinerU 的开源 `/tasks` 协议。默认 `pipeline`，这是当前院内部署最稳的解析路径。
- `VLM_OCR_BATCH_MAX_PAGES` / `VLM_OCR_BATCH_MAX_SIZE_MB` 控制 backend/worker 发给 OCR adapter 的单批大小；默认按代表性多页病历配置，避免继承旧 vLLM 的 4 页上限。

### 5.3 OCR 配置

方案 A：院内独立部署 MinerU（默认，开源 `/tasks` 协议，非云端 batch）。

```text
OCR_BACKEND=mineru_selfhost
MINERU_SELFHOST_API_BASE=http://<院内mineru-api>:8000
MINERU_SELFHOST_BACKEND=pipeline
MINERU_SELFHOST_AB_ENABLED=false
VLM_OCR_RETRY_LOCAL_TIMEOUT=false
VLM_OCR_MAX_PAGES=100
VLM_OCR_BATCH_MAX_PAGES=100
VLM_OCR_BATCH_MAX_SIZE_MB=50
MINERU_APPLY_TIMEOUT_SECONDS=15
MINERU_POLL_TIMEOUT_SECONDS=600
MINERU_DOWNLOAD_TIMEOUT_SECONDS=20
VLM_OCR_TIMEOUT_SECONDS=700   # 须 >= APPLY+POLL+DOWNLOAD+20
```

`MINERU_SELFHOST_BACKEND` 不要改成 `hybrid-auto-engine`，除非医院 GPU/VLM MinerU 已经通过代表性多页 PDF 的真实 smoke 验收。

方案 B：院内 vLLM OCR 回退方案。

```text
OCR_BACKEND=vllm
VLLM_URL=http://<院内-vllm-ocr>/v1
VLLM_KEY=<如无鉴权可按医院网关要求填固定值>
VLLM_MODEL=glm-ocr
VLLM_MAX_PAGES=4
VLM_OCR_MAX_PAGES=4
VLM_OCR_RETRY_LOCAL_TIMEOUT=true
```

方案 C：云端 MinerU（mineru.net batch 协议）。

```text
OCR_BACKEND=mineru_api
MINERU_API_BASE=https://mineru.net
MINERU_API_TOKEN=<MinerU token>
VLM_OCR_RETRY_LOCAL_TIMEOUT=false
```

注意：云端 mineru.net 用 `mineru_api`+`MINERU_API_BASE`；院内开源 MinerU 用 `mineru_selfhost`+`MINERU_SELFHOST_API_BASE`。二者协议不兼容，不能互换，也不要把私有地址填进 `MINERU_API_BASE`。

### 5.3.1 回滚

如果 `mineru_selfhost` 上线后院内 MinerU 服务异常，把 `hospital.env` 改回下列任一方案，然后 `docker compose up -d ocr-adapter` 重启，再跑 `hospital-offline-verify.sh` 确认 OCR 自检通过：

- 回滚到云端 MinerU：`OCR_BACKEND=mineru_api`（需联网 + `MINERU_API_TOKEN` + `VLM_OCR_RETRY_LOCAL_TIMEOUT=false`）。
- 回滚到院内 vLLM OCR：`OCR_BACKEND=vllm`（`VLLM_URL` + `VLM_OCR_RETRY_LOCAL_TIMEOUT=true`，见方案 B）。

### 5.3.2 OCR 页数和批次调参

这些变量**分属两个组件**，名字像但不是同一个开关：

| 变量 | 属于 | 含义 | 代码默认值 |
|---|---|---|---|
| `VLM_OCR_MAX_PAGES` | backend / worker | backend 侧单次 OCR 任务允许送出的页数上限 | 100（`backend/app/core/config.py:639`） |
| `VLM_OCR_BATCH_MAX_PAGES` | backend / worker | backend 侧每批实际提交给 OCR adapter 的页数上限 | 24（compose 默认；院内模板设为 100） |
| `VLM_OCR_BATCH_MAX_SIZE_MB` | backend / worker | backend 侧每批实际提交给 OCR adapter 的 PDF 大小上限 | 8（compose 默认；院内模板设为 50） |
| `VLLM_MAX_PAGES` | OCR adapter | adapter 侧单批接收的页数上限，超过直接拒绝（413） | 4（`ocr-adapter/app/config.py:134`） |

要点：

- `mineru_selfhost` 默认不走 vLLM adapter 页数限制，院内模板把 backend 批次设为 100 页 / 50MB，并把 timeout 放宽到 700 秒。
- 只有切到 `OCR_BACKEND=vllm` 时，才需要同时关注 `VLLM_MAX_PAGES` 和
  `VLM_OCR_MAX_PAGES`，并始终保持 `VLM_OCR_MAX_PAGES <= VLLM_MAX_PAGES`。
- 改完 `hospital.env` 后按本手册流程重跑 `./check-env.sh` 和 `./install.sh --mode update`
  （重新生成 `.env.production` 并重建容器），再 `./verify.sh`。
- 不一致时各层的行为（均已实现，引用即可，不要靠人记）：
  - `check-env.sh`：`OCR_BACKEND=vllm` 下 `VLM_OCR_MAX_PAGES > VLLM_MAX_PAGES` 直接**报错阻断**
    （`scripts/hospital-offline-check-env.sh:175-181`）。
  - `deploy.sh`：同样条件给出 **warning**，提示超出 adapter 单批上限的批次会被 413
    （`scripts/deploy.sh:210-214`）。
  - `verify.sh`：effective config 摘要会把两侧实际生效值并列展示，不一致计入
    `effective_config` 的 warning（`scripts/hospital-offline-verify.sh:649-655`、
    `scripts/report_effective_offline_config.py:157-180`）。

### 5.4 可选：external API token 验证

runtime seed 会导入 external API key 的 hash，不会导出明文 token。

如果调用方沿用原 token，可以在 `hospital.env` 里临时填：

```text
EXTERNAL_API_TOKEN=<调用方现有 Bearer token>
```

这个值只给 `verify.sh` 用来请求 `/api/v1/external/skills`。不填也不影响系统部署，只是会跳过调用方 token 维度的接口验证。

## 6. 执行安装、导入、验证

### 6.1 校验配置

```bash
cd /opt/medai-offline/medai-offline-20260609
./check-env.sh
```

成功时会看到：

```text
[check-env] OK: /opt/medai-offline/medai-offline-20260609/hospital.env
[check-env] OCR_BACKEND=mineru_selfhost MODEL_REGISTRY_ENABLED=false
```

同时会在 `reports/` 写出 JSON 回执（`offline-config-check-report/v1`，
成功失败都写）：`required[]`/`optional_with_default[]`/`derived[]`/`secrets[]`
分别对应第 5 节的 A/B/C/D 四层，每项标注是否已设置（`set`）、来源
（`manual`/`default`/`derived`/`secret_required_after_import`）、是否写入
`.env.production` 与缺失时的 `next_action`。secret 只有 `set`/`masked`
标记，**值不会进回执**。

如果报错，按提示（或回执 `blockers`/`next_actions`）补齐 `hospital.env`，
不要继续安装。

### 6.2 安装或升级程序

```bash
cd /opt/medai-offline/medai-offline-20260609
./install.sh
```

脚本会自动做这些事：

1. 校验 `hospital.env`。
2. 校验 release 包 SHA256。
3. 把 release 包和 seed 包复制到 `/opt/medai-offline/`。
4. 解出部署脚本到 `/opt/medai`。
5. 用 `hospital.env` 生成 `/opt/medai/.env.production`（若已存在，先备份为
   `.env.production.bak.<时间戳>`，权限 600；install 回执的
   `env_production_diff` 记录新旧 key 级差异——只列 key 名，不含值）。
6. 自动判断是首次 `install` 还是已有环境 `update`。
7. 调用 `/opt/medai/scripts/deploy.sh install|update` 导入镜像并启动服务。

如果要显式指定首次安装：

```bash
./install.sh --mode install
```

如果要显式指定升级：

```bash
./install.sh --mode update
```

### 6.3 导入 runtime seed

先做 dry-run：

```bash
cd /opt/medai-offline/medai-offline-20260609
./import-seed.sh
```

确认 dry-run 没有报错后，执行真实导入：

```bash
./import-seed.sh --execute
```

脚本会自动做这些事：

1. 获取并发锁（同一时间只允许一个导入/回滚在跑）。
2. 校验交付目录 `DEPLOYMENT_MANIFEST.json` 的 `seed_format_version` 是否被本 release 支持。
3. 找到 backend 容器，把 seed 包和脚本复制进容器临时目录。
4. 运行 `validate_runtime_seed.py`（包完整性）。
5. 运行 schema 兼容性审计（`audit_offline_schema_compatibility.py`），不通过直接阻断。
6. 运行替换范围审计（`audit_runtime_seed_replace_scope.py`，只读），判断目标库是否已有院内业务数据。
7. 运行 `import_runtime_seed.py --dry-run --force`（替换模式见下）。
8. 带 `--execute` 时：必要时先做强制全量备份并校验备份产物，然后运行真实导入。
9. 重启 `backend`、`worker`、`external-worker`、`kb-worker`、`frontend`、`nginx`、`ocr-adapter`。

**替换模式（`--replace-runtime`）安全规则：**

- 替换导入（TRUNCATE seed 涉及的 runtime 表后重灌）现在是**显式开关**，不再默认开启。
- **全新部署（库里没有院内业务数据）**：不传任何开关时自动启用替换（回执里记录
  `replace_decision=auto_fresh_install`），首装体验不变；传 `--no-replace-runtime` 可显式关闭。
- **已有业务数据的活库**：必须同时满足两个条件，否则脚本直接拒绝：
  1. 显式传 `--replace-runtime`；
  2. 用 `--scope-audit <审计报告.json>` 提供一份**人工签核过**的替换范围审计报告。
     报告必须是对**同一个 seed 包**（SHA256 一致）生成的，且
     `manual_confirmation.accepted=true`、`confirmed_by` 填了签核人。
     脚本每次运行都会把现场审计写到 `reports/runtime-seed-replace-scope-audit-<时间戳>.json`，
     人工评审 `confirmation_required` 和 `existing_data_assessment.evidence` 后，
     在该文件副本里填好签核字段即可作为 `--scope-audit` 入参。
- 活库 + 替换 + `--execute` 时脚本会**强制先跑全量备份**（`/opt/medai/scripts/backup.sh`），
  并校验备份目录里 postgres/qdrant/redis/storage 四类产物齐全非空，缺任何一项都会中止导入。
  备份前会做磁盘空间预检（估算 storage + postgres 体积 × 1.2）。
- `--skip-backup` **仅用于验证机演练**（省时间），院内环境**禁止使用**；
  使用后回执里会留下大写 WARNING。

活库升级的标准命令：

```bash
./import-seed.sh                      # 活库上该命令会以失败退出（预期门禁行为），
                                      # 同时生成现场审计报告与三步 next_actions，不会执行 dry-run
# 人工评审 + 签核 reports/runtime-seed-replace-scope-audit-*.json 的副本
./import-seed.sh --execute --replace-runtime --scope-audit /path/to/signed-audit.json
```

注意：第一条命令在活库上**不是 dry-run**——脚本检测到院内业务数据后会直接拒绝并退出
（这是预期的安全门禁），退出前已把现场替换范围审计报告写入 `reports/`，回执的
`next_actions` 里给出后续三步（评审审计 → 签核副本 → 带 `--replace-runtime --scope-audit`
重跑）。只有全新部署/空库才会走到 dry-run。

**升级失败回滚：**

```bash
./import-seed.sh --rollback /opt/medai/backups/<时间戳>            # 只做检查并打印将执行的动作
./import-seed.sh --rollback /opt/medai/backups/<时间戳> --execute  # 真正恢复（破坏性，先清后恢复）
```

回滚走 `/opt/medai/scripts/restore.sh`，会停掉全部服务、删库重灌再恢复 storage/Redis/Qdrant，
执行前务必确认备份目录正确。回滚回执 schema 为 `offline-rollback-report/v1`。

有 Compose 覆盖文件的部署，备份与恢复必须使用相同的环境变量，例如 `export MEDAI_COMPOSE_ARGS='-p medai-os-prod --profile agent-runtime -f docker-compose.prod.yml -f docker-compose.reranker-local.yml -f releases/<rel>/compose.patient-record.override.yml -f releases/<rel>/compose.images.override.yml'`（相对路径基于部署根目录，含空格路径需在值内加引号；脚本自动添加原有 `--env-file .env.production`）。未设置时保持原命令；恢复验收会在 120 秒窗口内重试 nginx `/health`，单次请求最多 5 秒，再执行原有功能门禁。

### 6.3.1 KB 检索重建（reingest）时序

runtime seed 只携带 `kb_documents` 等 DB 行和 storage 原始文件，**不携带检索索引**
（PG `retrieval_chunks` 全文索引和 Qdrant 向量都不在 seed 表清单里，
见 `scripts/runtime_seed_lib.py:35-58` 的 `TABLE_ORDER`）。`import-seed.sh` 也**不会自动重建索引**
（它最后只重启服务）。所以含 KB 文档的交付，导入后必须按以下时序补一步重建：

1. **import seed**（6.3 完成，服务已重启且 backend / kb-worker / redis 正常）。
2. **触发 reingest**（在 backend 容器内执行，脚本随 release 装在 `/opt/medai/scripts/`）：

   ```bash
   cd /opt/medai
   backend_container="$(docker compose -f docker-compose.prod.yml --env-file .env.production ps -q backend)"
   docker cp scripts/reindex_kb.py "$backend_container:/tmp/reindex_kb.py"
   docker exec -e PYTHONPATH=/app "$backend_container" python /tmp/reindex_kb.py --all
   ```

   `--all` 重排全部 KB 文档；不加 `--all` 只补 pending/failed。脚本只是**入队**
   （把文档置为 `parse_status='pending'` / `index_status='queued'` 后交给 kb-worker 异步处理）。
3. **等待完成**：目标 KB 文档全部达到 `is_searchable=true` **且** `index_status='success'`
   （`'success'` 是 `backend/app/kb_worker.py:218、:331` 写入的真实成功值；
   `queued/pending/running` 都是在途，`failed` 要看 kb-worker 日志）。观察方式：

   ```bash
   docker compose -f docker-compose.prod.yml --env-file .env.production logs -f kb-worker
   ```

4. **复跑 `./verify.sh`**：其 `retrieval_index` 检查（见 6.4）会核对
   `kb_documents`/`retrieval_chunks`/Qdrant 三方数量，在途文档报 warn、缺索引报 fail，
   只有真正建完才会 pass。

前提条件（缺任何一项 reingest 都会失败或空转）：

- KB 原始文件已随 seed 落在 storage（import 回执无 `file asset missing` 类 warning）；
- kb-worker 容器在运行、Redis 可达；
- embedding 配置可用（`EMBEDDING_API_BASE` / `EMBEDDING_API_KEY` / `EMBEDDING_DIM` 正确，
  否则向量写入会失败）；
- 扫描件类 PDF 还需要 OCR adapter 正常（5.3 配置 + verify 的 OCR 自检通过）。

**禁止在"仅入队"状态把部署标记为最终通过**——入队 ≠ 完成，必须等到第 3 步的
终态再以第 4 步的 verify 结果为准。

### 6.4 验证部署结果

```bash
cd /opt/medai-offline/medai-offline-20260609
./verify.sh
```

脚本会检查：

1. `/opt/medai/scripts/deploy.sh status`。
2. `http://127.0.0.1/health`。
3. DB 中 `chart_qc_0519`、`chart_qc_0603` 是否 published。
4. 已发布版本的 `runtime_status`、`bundle_status` 是否 ready。
5. external interface 是否已 materialized。
6. `chart_qc_0519.v1`、`chart_qc_0603.v1` 是否存在 active exposure。
7. 如果 `EXTERNAL_API_TOKEN` 已填写，则调用 `/api/v1/external/skills` 检查调用方 token 能否看到两个 API。

通过时会看到：

```text
[offline-verify] verification passed
```

### 6.5 JSON 回执报告

`install.sh` / `import-seed.sh` / `verify.sh` 每次执行（无论成功失败）都会写一份
JSON 回执到交付目录 `reports/`（可用 `--report-dir DIR` 改写出位置）：

- `offline-install-report-<时间戳>.json`（schema `offline-install-report/v1`）
- `offline-import-report-<时间戳>.json`（schema `offline-import-report/v1`）
- `offline-rollback-report-<时间戳>.json`（schema `offline-rollback-report/v1`，`--rollback` 模式）
- `offline-verify-report-<时间戳>.json`（schema `offline-verify-report/v1`）

import 回执额外包含：`replace_runtime` / `replace_decision`、`replace_scope_audit`
（现场审计摘要）、`scope_audit_binding`（签核报告防伪校验结果）、`schema_audit`、
`runtime_seed_modes`（seed 的 llm/external key 模式与需手工补录的 key 清单）、
`disk_preflight` 和 `backup`（{required, status, backup_dir, artifacts}）。

统一字段：`ok`、`stages_completed`、`failed_stage`、`warnings`、`blockers`、
`next_actions`。失败时 `ok=false`，`failed_stage`/`blockers` 指明卡在哪一步。
报告不含任何 key/token/password 明文，可直接发给研发排查。

报告同时会 best-effort 复制一份到 `${STORAGE_HOST_PATH}/offline-reports/`
（默认 `/var/yxdp2/storage/offline-reports/`，每类最多保留 30 份，
`DEPLOYMENT_MANIFEST.json` 也会在 install 成功生成 `.env.production` 后复制过去，
只保留最新一份）。storage 目录不存在或不可写时只提示 warning，不影响部署结果。

## 7. 预期最终状态

完成后，院内环境应满足：

| 项目 | 期望 |
|---|---|
| Web 入口 | `http://<DOMAIN_NAME>/` 可访问。 |
| 后端健康检查 | `http://<DOMAIN_NAME>/health` 返回成功。 |
| `病历质控0519` | 已发布，runtime ready，bundle ready。 |
| `病历质控0603` | 已发布，runtime ready，bundle ready。 |
| external API | `chart_qc_0519.v1` 和 `chart_qc_0603.v1` 为 active。 |
| 调用方 token | 如果沿用原 token，调用方继续使用 `Authorization: Bearer <原 token>`。 |
| 模型密钥 | 院内重新配置，不从中间机导出明文 key。哪些 secret 仍需院内录入以**导入回执**的 `runtime_seed_modes.keys_requiring_manual_entry` 为准（verify 回执的 `effective_config_summary` 只报告 env 级 key 是否 configured，不重复列 DB 级待录入项）。 |

## 8. 常见问题

### 8.1 `check-env.sh` 提示缺变量

说明 `hospital.env` 没填完整。按错误列表补齐后重新执行：

```bash
./check-env.sh
```

最常见遗漏：

- `SETTINGS_ENCRYPTION_KEY`
- `LLM_API_BASE`
- `LLM_API_KEY`
- `EMBEDDING_API_BASE`
- `EMBEDDING_API_KEY`
- `ADAPTER_INTERNAL_TOKEN`
- `VLLM_URL` 或 `MINERU_API_TOKEN`
- 院内独立部署 MinerU 场景下的 `MINERU_SELFHOST_API_BASE`

### 8.2 `install.sh` 卡在 backend health

先看状态和日志：

```bash
cd /opt/medai
./scripts/deploy.sh status
docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 backend
docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 ocr-adapter
```

优先检查：

- `SETTINGS_ENCRYPTION_KEY` 是否 base64 32 字节。
- `LLM_MOCK_MODE=false` 下 LLM 配置是否完整。
- OCR 配置是否匹配 `OCR_BACKEND`。
- `/var/yxdp2/storage` 是否存在。

### 8.3 `import-seed.sh` 失败

先看 dry-run：

```bash
cd /opt/medai-offline/medai-offline-20260609
./import-seed.sh
```

如果 dry-run 失败，不要加 `--execute`。常见原因：

- backend 容器没启动。
- seed 包没传完整。
- `/opt/medai/scripts/` 不是本次 release 的脚本。
- `/var/yxdp2/storage` 不可写。
- `seed_format_version` 不被本 release 支持（需要程序包和 seed 配套升级）。
- schema 兼容性审计阻断（回执 `blockers` 里以 `schema-audit:` 开头，先执行
  `./install.sh --mode update` 升级程序再重试）。
- 目标库判定为活库但没带 `--replace-runtime` + 签核过的 `--scope-audit`
  （按回执 `next_actions` 三步走：评审现场审计 → 人工签核 → 带参数重跑）。
- 另一个导入/回滚还在跑（锁 `/tmp/medai-import-seed.lock` 存在；确认没有别的
  实例后手工删除该目录再重试）。
- 备份产物校验失败（`backup-verify:` 开头的 blocker）：检查磁盘空间和
  `/opt/medai/backups/` 下最新目录，修复后重跑，此时**还没有**导入任何数据。

### 8.4 `verify.sh` 看不到 0603 或 0519

重新执行 seed 导入后再验证：

```bash
cd /opt/medai-offline/medai-offline-20260609
./import-seed.sh --execute
./verify.sh
```

如果仍失败，导出状态给研发：

```bash
cd /opt/medai
./scripts/deploy.sh status
docker compose -f docker-compose.prod.yml --env-file .env.production ps
docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 backend
docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 external-worker
```

### 8.5 调用方 token 验证跳过

如果 `verify.sh` 输出：

```text
EXTERNAL_API_TOKEN not set; skipped caller-token API check
```

说明只跳过了“用调用方 token 请求 API 列表”的验证。系统本身仍会检查 DB 中 active exposure。

如需验证调用方 token，在 `hospital.env` 增加：

```text
EXTERNAL_API_TOKEN=<调用方 Bearer token>
```

然后执行：

```bash
./verify.sh
```

## 9. 运维只需要记住的最短流程

中间机：

```bash
cd /opt/yxdp2-main.new
bash scripts/prepare_hospital_offline_delivery.sh
```

把目录传到医院服务器：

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

这就是标准交付路径。除非脚本报错，否则不需要手工进入容器、不需要手工写 SQL、不需要手工执行 seed 的 Python 命令。每一步的 JSON 回执都在 `reports/`，出问题时把最新一份发给研发。
