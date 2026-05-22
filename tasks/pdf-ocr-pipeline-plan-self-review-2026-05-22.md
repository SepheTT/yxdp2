# PDF/OCR 简化与 Adapter 计划 - 自查反思（2026-05-22）

> 对应主文档：`pdf-ocr-pipeline-simplification-and-adapter-plan-2026-05-22.md`
>
> 这份反思按"第三人评审视角"重新挑刺。条目按严重度分三档：**🔴 Blocking**（不修会出事）、**🟡 Important**（codex 会问的）、**🟢 Nice-to-have**（可在迭代中补）。

> **rev10 范围说明**：主文档已在 2026-05-22 实施后收敛为 adapter + `zhipu_cloud` 当前路线。下文早期自查中关于 P4 SDK Server / P5 vLLM / shadow replay / 临床打分的建议，均保留为历史 review 记录，不再代表当前待开发事项。

---

## 🔴 Blocking 项 —— 上 codex review 前需在主文档修订

### B1. P1 误把 `docling_parser.py` 列为可删

**问题**：主文档 §3.1.5 写"删除 `docling_parser.py`"。

**事实**：`docling_parser.py` 不仅做 PDF（legacy 5 级 fallback），**还承担了 6 种非 PDF 格式的解析**：

```
backend/app/parsing/docling_parser.py
├── _extract_docx_text()    line 34
├── _extract_xlsx_text()    line 86
├── _extract_csv_text()     line 123  （含 .tsv 分支）
├── pdf 分支                 line 437
└── 其它格式分发              line 408 / 520 / 525
```

KB 上传支持的格式不止 PDF。**直接删 docling_parser.py 会破坏所有 docx/xlsx/csv/tsv 文档的解析路径**。

**修订**：把 P1.5 改为
> 拆 `docling_parser.py`：
> 1. PDF 5 级 fallback 链（pypdf/heuristic/docling/ocrmypdf/paddle）整体删除
> 2. docx/xlsx/csv/tsv/md/txt 处理函数搬到 `backend/app/parsing/non_pdf_parser.py`
> 3. `ParseResult` dataclass 搬到 `types.py`
> 4. 然后才能删 `docling_parser.py` 这个文件名

---

### B2. P3.5 业务侧改动遗漏 worker

**问题**：主文档 §3.3.5 只提到"业务侧改动：`docker-compose.yml` 中 `VLM_OCR_API_BASE`"，但 `backend` / `worker` / `kb_worker` 是**三个独立服务**，各自有自己的 environment 块。

**事实**（grep 验证）：
```
docker-compose.yml:87   ← backend 服务
docker-compose.yml:352  ← worker 服务
docker-compose.prod.yml:111 ← 全局 anchor，prod 用
```

**修订**：把 P3.5 改为
> 业务侧改动 = **3 处** docker-compose env：`backend` / `worker` / `kb-worker` 三个服务的 `VLM_OCR_API_BASE` 都要同步指到 `http://ocr-adapter:8090/api/paas/v4`。dev 用 `docker-compose.yml`、prod 用 `docker-compose.prod.yml`，**两份都改**。

并在验收 checklist 加：
- [ ] `grep -rn 'VLM_OCR_API_BASE' docker-compose*.yml` 命中的所有位置均已切换或显式标记保留

---

### B3. ZHIPU API key 当前是明文写在 docker-compose.yml 里

**问题**：`docker-compose.yml:88` 当前是
```yaml
VLM_OCR_API_KEY: ${VLM_OCR_API_KEY:-ea15d803...真实key...}
```

主文档没提把 API key 从 docker-compose **默认值**移到 `.env`。如果按计划添加 adapter，key 现在分散在 `docker-compose.yml` + `docker-compose.prod.yml` + adapter env，三份冗余且明文。

**修订**：P0 阶段新增一项：
> P0.X. 把 `VLM_OCR_API_KEY` 默认值从 `docker-compose.yml` 移除（仅保留 `${VAR:-}` 而无默认值）。所有真实 key 仅存在于 `.env` / `.env.production`（已在 .gitignore）。adapter 启动时显式从环境变量读取。

并在风险登记册加：
| R11 | 部署时 .env 缺少 ZHIPU_API_KEY 导致 adapter 启动失败 | 低 | 中 | adapter readiness check：启动时若 `OCR_BACKEND=zhipu_cloud` 且 key 为空，立即 exit；docs 写明 |

---

### B4. inline_context 路径不在范围里 —— 但主文档说得不够清楚

**问题**：主文档反复说"业务侧 0 改动"，但 chat 的 inline_context 路径走的是 `ingest_service.extract_inline_context(pdf_mode="text_layer_only")`，**不经过 vlm_ocr，也不经过 adapter**。它本身已经是 pymupdf only。

读 plan 的人（包括 codex）可能误以为 inline_context 也要走 adapter。

**修订**：在 §2.2 "不在范围" 明确加一条：
> - `ingest_service.extract_inline_context(pdf_mode="text_layer_only")` 是 chat 上传的同步抢首屏路径，**不**经过 VLM OCR，**不**经过 adapter，本计划不动它。chat 异步全量解析才会经 adapter。

---

### B5. docker-compose 中 ODL 字段删除可能破坏现网部署

**问题**：主文档 P0 说"删除 docker-compose 中 `ODL_FORCE_OCR` / `ODL_OCR_LANG`"。但现有部署的 `.env.production` 里可能仍 export 这些变量。删 docker-compose 字段后，env 变量仍会被设置（无害），但若 backend 启动 schema 校验严格，删除 Settings 字段会让 `os.getenv("ODL_FORCE_OCR")` 仍能读到值——这没问题；但若有任何运维脚本/CI 引用了这两个变量，会失败。

**修订**：在 P0 加：
> P0.X. 全局 grep `ODL_FORCE_OCR` / `ODL_OCR_LANG` —— 不仅 backend/，还包括 `scripts/` / `.github/workflows/` / `docs/` / `*.example` 文件。确认无引用后再删 docker-compose 字段。

---

## 🟡 Important —— codex 会指出但不阻塞

### I1. adapter 是单点 (SPOF)

主文档 R1 提到"部署 2 副本 + nginx upstream"作为缓解，但 docker-compose 示例只画了 1 副本。

**建议**：在 §3.3.4 docker-compose 示例下加注：
> v1 单副本可接受（业务故障域已被 escape hatch `VLM_OCR_ENABLED=false` 兜住）。rev10 后不再绑定 P4；是否扩到 2 副本 + nginx upstream 由生产 QPS/SLO 单独评估。

### I2. adapter 并发数未规划

FastAPI + uvicorn 默认单 worker。业务侧 backend + 2 个 worker 都会同时调 adapter，并发可能撞墙。

**建议**：在 §3.3.4 加：
> adapter 启动命令：`uvicorn app.main:app --host 0.0.0.0 --port 8090 --workers 4`。worker 数按业务并发 = backend 进程 + arq workers 数 + 余量 设定。

### I3. adapter 不需要 GPU，但要写明

读者可能误以为 adapter 也要 GPU。

**建议**：在 §3.3.1 加：
> adapter 是无状态 HTTP 转发层，**CPU only**，无任何 GPU/ML 依赖。Docker image 体积应 < 200MB。

### I4. P4.3 "1000 份真实病历" 来源未定（rev10 后为历史备选）

合规上 PHI 数据使用需要审批；测试集准备工作量未估。

**建议**：rev10 后不纳入当前路线；若未来重启自部署 OCR 比较，再在新方案中定义：
> 测试数据来源：
> - 试点医院已脱敏的历史病历（需提前 1 周与合规方对接审批）
> - 或：用合成数据集（精度上限可能与真实差异较大，仅作 smoke test）
> - 若上线时间紧，先用 50 份脱敏数据完成 P4.3，1000 份目标延期到 P4.4

### I5. adapter readiness/liveness 未写

k8s / docker-compose 都需要健康检查。

**建议**：adapter 实现 `GET /health`（liveness）+ `GET /ready`（readiness，含后端连通性探测）。docker-compose healthcheck 用 `/ready`。

### I6. request_id 链路追踪未提

业务侧已有 trace_id / request_id 体系（grep 验证）。adapter 必须把它们透传给后端，并加到自己日志。

**建议**：在 §4.2 监控里加：
> adapter 必须支持以下 header 透传：`X-Request-Id` / `X-Skill-Id` / `X-User-Id`。若上游未带，adapter 生成 `adapter-<uuid>` 写日志便于关联。

### I7. P3.6 灰度策略"按 case_id hash 分流"未说明实现

主文档说"adapter 内做 A/B 路由"，但没说怎么做。

**建议**：在 §3.3.6 加：
> A/B 分流 v1 不实现。若需要，v2 加 `OCR_BACKEND_ROUTING=hash:case_id:50/50` 类语义，由 adapter 按 hash 值前 50% 走 A、后 50% 走 B。

### I8. timeout 级联未具体化

主文档 R7 提到 timeout 链，但没给具体值。

**建议**：在 §4.3 灰度切换控制点表下方加一张 timeout 表：
> | 层级 | 配置 | 推荐值 |
> |---|---|---|
> | 业务调 adapter | `VLM_OCR_TIMEOUT_SECONDS` | 180s（不变） |
> | adapter 调 backend | `ADAPTER_BACKEND_TIMEOUT` | 160s |
> | adapter 进程 uvicorn `--timeout-keep-alive` | 200s |
> | nginx upstream timeout（若有） | 220s |
>
> 原则：内层 ≤ 外层 - 20s 余量，避免级联超时时上游已经放弃。

### I9. chunker 的 contract 未在 P1 列入测试

`chunker.chunk_pages()` 接受 `ParseResult.pages` 列表。新的 `fast_parser` / `vlm_ocr_parser` 必须保证 pages 字段（含 `page_no` / `text` / `source` 三键）。如果改动后字段缺失，chunker 静默错误。

**建议**：P1 验收加：
- [ ] 新 parser 输出的 `ParseResult.pages` 通过 chunker 单测（含 ≥3 页 PDF）

### I10. CI 集成测试拓扑

主文档没说 adapter 是否进入 CI。如果只本地测，回归会断。

**建议**：在 §4.1 测试策略加：
> CI（GitHub Actions）：
> - 单测：在 backend / adapter 各自的 venv 里跑
> - 集成测试：起最小 docker-compose（adapter + 1 个 mock zhipu server），跑 4 场景 smoke test
> - 端到端：手动触发，跑全 docker-compose

---

## 🟢 Nice-to-have —— 可在迭代中补，但记录在案

### N1. adapter 自己的可观测面板

主文档 §4.2 列了指标，没说面板怎么搭。

**建议**：用 Prometheus + Grafana；面板模板在 `ocr-adapter/dashboards/` 提供。可以 P3.7 之后再补。

### N2. adapter 配置热更新

`OCR_BACKEND` 切换目前要重启 adapter。是否要做配置热加载？

**建议**：v1 不做。重启 adapter 影响域仅 adapter 自己，业务侧不感（HTTP 重连）。

### N3. SDK Server Docker image 构建脚本（rev10 后为历史备选）

P4.1 提到 `yxdp2/glmocr-sdk:0.9b`，但没说 Dockerfile 怎么写。

**建议**：当前不做。若未来重启 SDK Server 路线，再在新方案中补 `ocr-adapter/sdk-server/Dockerfile`、模型源、GPU 镜像与发布脚本。

### N4. parse_strategy 老值 backfill 时机

主文档 §4.4 说"1 个月后跑 backfill 脚本"。脚本本身要写。

**建议**：归入 W7+ 的 cleanup PR。

### N5. 文档示例的 API key 占位符

主文档 §3.3.4 docker-compose 示例里写了 `${VLM_OCR_API_KEY}`。建议明确说"占位符，绝不提交真值"。

### N6. adapter 错误码语义

400 / 401 / 408 / 500 / 502 / 503 / 504 各代表什么？需要定义。

**建议**：在 adapter README.md 里列错误码表。

---

## ⚠️ 主文档行文层面的小修订

| 位置 | 问题 | 建议 |
|---|---|---|
| §0 TL;DR | "总工时估算 3~4 周" 与 §7 时间表 "W1~W6" 不一致 | rev10 后改成当前完成度 + 剩余 P1-B，不再按 P4/P5 估工 |
| §1.2 表格 | "✅ 与 vlm_ocr 合并"在 `adaptive_parser.py` 行；表头是"状态"，但"合并"不是状态。语义错位。 | 改成"⚠️ 与 vlm_ocr 合并后删除" |
| §3 各 Phase | 没明确"前置依赖"。P2 不依赖 P1 吗？理论上 P2 可以并行 P1 | 加一行 "依赖：无 / P0 完成 / etc." |
| §3.4.4 容量规划 | "业务峰值__待测算__" 这是占位符 | 加 TODO 给具体人/日期 |
| §8 开放问题 #6 | "是否在 P1 后清理 chart 专用解析" — 答案其实在文档里：不动 | 闭合掉 |

---

## ✅ 主文档值得肯定的部分（避免反思变全盘否定）

1. **阶段拆解清晰**：P0~P5 风险递增，每段都可独立回滚
2. **adapter 边界是真目标**：Adapter 介入后业务 OCR 调用边界固定，vendor key 与业务进程隔离
3. **保留 escape hatch**：`VLM_OCR_ENABLED=false` 全局开关让 adapter 失败不至于全停
4. **测试策略分层完整**：单测 → 契约 → 集成；灰度 / 临床打分仅在未来自部署 OCR 比较时重启
5. **风险登记册足够诚实**：R2/R4/R7 是真实存在的工程风险，没有粉饰
6. **开放问题（§8）留给决策者**：合规/GPU/临床打分在 rev10 后转为未来自部署 OCR 的新方案问题

---

## 📋 修订动作清单（codex review 前应完成）

主文档需要的最小修订（仅 🔴 + 🟡 高优）：

- [ ] B1：拆 `docling_parser.py`（修 P1.5 描述）
- [ ] B2：worker / kb_worker 的 docker-compose env 改动写明（修 P3.5）
- [ ] B3：API key 移出 docker-compose 默认值（新增 P0 子项 + R11）
- [ ] B4：inline_context 不在范围（修 §2.2）
- [ ] B5：grep 全仓 + 部署脚本（修 P0）
- [ ] I1：adapter 副本数承诺（修 §3.3.4）
- [ ] I2：uvicorn workers 数（修 §3.3.4）
- [ ] I3：adapter 无 GPU 声明（修 §3.3.1）
- [ ] I4：测试数据来源（修 §3.4.3）
- [ ] I5：adapter `/health` `/ready`（新增 §3.3.x）
- [ ] I6：request_id 透传（修 §4.2）
- [ ] I8：timeout 表（新增 §4.3）
- [ ] I9：chunker contract test（修 P1 验收）
- [ ] I10：CI 拓扑（修 §4.1）

修订完后 codex review。

---

## 🧾 Codex 第一轮 Review 反馈应用记录（2026-05-22 晚）

Codex 第一轮 review 后又发现 **8 条独立问题**（在我自查之外），每条都已用 git grep 核实，引用准确无误。

按 codex 建议的修订顺序（**上传语义/认证 → 策略映射/adaptive → 生产脚本/shadow/contract probe**）批量应用到主 plan。本节记录每条问题、严重度、应用方式。

### 🔴 codex-P0（上线级 blocking，已应用）

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C-P0-1 | P2 把 case/sandbox 迁到 library 上传会污染 KB 边界（library 对每文件建 kb_documents+入队 ingest；files 不建不入队） | `backend/app/api/v1/files.py:8`、`backend/app/api/v1/library.py:481` | 主 plan §3.2 完全重写：先在 library 后端实现 `upload_origin in {case, sandbox}` 分支（只存 files、不建 doc、不入队），契约固化、单测覆盖、灰度 1 周后再迁前端 |
| C-P0-2 | adapter compose 暴露宿主端口 + 不鉴权，自相矛盾，PHI 风险 | 主 plan 旧 §3.3.4 `ports: "8090:8090"` ↔ §4.5 "v1 不实现鉴权" | 主 plan §3.3.4 改为 `expose: ["8090"]`（仅 docker network 内可达），不发布宿主端口；P4 上线时若加 nginx，监听 127.0.0.1 |
| C-P0-3 | 认证链路设计不成立。业务 vlm_ocr.py 把 `vlm_ocr_api_key` 直接 Bearer；config.py 有隐式 fallback `vlm_ocr_api_key or llm_api_key`；plan 又写 adapter 有 ZHIPU_API_KEY 又写透传业务 Authorization | `backend/app/parsing/vlm_ocr.py:104`、`backend/app/core/config.py:603` | 主 plan 新增 §3.3.2.1 "认证模型"：业务→adapter 用 internal token（非 vendor key）；adapter→后端由 adapter 自己签发 vendor key；显式拆除 `vlm_ocr_api_key or llm_api_key` 隐式 fallback |

### 🟡 codex-P1（重要，已应用）

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C-P1-1 | legacy → fast 会把存量扫描件能力降级（legacy 真会进 ocrmypdf；DB backfill 所有 PDF 为 legacy） | `backend/app/parsing/docling_parser.py:472`、`backend/app/core/database_pg.py:3614` | 主 plan §3.1.4 重写策略映射：`legacy` **不**静默映射；新文档默认 `vlm_ocr`；存量 legacy 保留 1 个 minor version 的兼容期，期间运行时仍走 ocrmypdf+paddle fallback；最后做一次性 backfill 才删兼容 |
| C-P1-2 | _extract_pdf_adaptive 替换会破坏 selective OCR 语义；inline 抢首屏不能用 `on_page_limit="fail"` | `backend/app/services/ingest_service.py:105`、主 plan §3.1.7 | 主 plan §3.1.3 明确：`parse_pdf_with_vlm` 合并后 = pymupdf selective + 低文本页才送 VLM，**不是整 PDF VLM**；§3.1.7 inline 改用 `on_page_limit="truncate"` + 取首段 |
| C-P1-3 | P2 会丢 KB 元数据（kb.py 支持 version_label/effective_date/kb_tier/department_id 4 字段；library upload 全没） | `backend/app/api/v1/kb.py:75-78`、`frontend/src/lib/api.ts:1955` | 主 plan §3.2 新增 P2.0 "扩 library upload contract"：后端 Form 字段 + 前端 api.ts payload + LibraryUploadResponse 都补齐；前端迁移在这条完成后才能开始 |
| C-P1-4 | 生产部署脚本完全漏了 adapter（build.sh 硬编码 medai-backend/worker/frontend 三个镜像；post-deploy-check.sh 硬编码服务列表） | `scripts/build.sh:148-154`、`scripts/post-deploy-check.sh:64`、`scripts/deploy.sh` | 主 plan §3.3 新增 P3.8 "生产构建/部署/检查脚本改造"：build.sh 加 medai-ocr-adapter 镜像；deploy.sh 加 adapter env；post-deploy-check.sh 加 adapter 到 `expected_services`；RELEASE.json/images.tar 包含 adapter |
| C-P1-5 | shadow 旁路 vs A/B 分流在 P3.6/P4.3/§4.3 三处矛盾 | 主 plan 自相矛盾 | 主 plan §3.3.6 改为 "shadow replay only（adapter 旁路接复制流量、diff 输出但不响应业务）"；§3.4.3 删除 in-flight A/B；§4.3 表统一说明 |

### 🟢 codex-P2（可控，部分应用）

| # | 问题 | 修订 |
|---|---|---|
| C-P2-1 | X-Request-Id 透传需业务侧改动 vlm_ocr.py headers | 主 plan §4.2 降低承诺：adapter 自己生成 request_id 写日志；业务侧 header 透传归到 P3 业务侧 "可选改动"（约 3~5 行） |
| C-P2-2 | P0 checklist 没同步包含 scripts/.github/docs/ 范围 | 主 plan §6 P0 验收 checklist 已加（前面修订已含） |
| C-P2-3 | "100% 行覆盖" 不现实 | 主 plan §4.1 改 "关键契约和失败路径覆盖率 ≥ 95%" |
| C-P2-4 | SDK Server contract 必须 probe 固化（官方 README 主要展示 images 字段，file 字段语义不确定） | 主 plan §3.4 新增 P4.0 "SDK Server contract probe"：列出请求/响应/错误码/超时/页限制 6 项实测点，必须先 probe 再写 backend driver |

### codex 列举但已在我自查中提及的"缺失内容"

- upload_origin=case|sandbox contract → C-P0-1 已含
- adapter 认证模型 → C-P0-3 已含
- prod build/deploy/healthcheck/rollback → C-P1-4 已含
- default parse strategy 迁移 → C-P1-1 已含
- SDK Server contract probe → C-P2-4 已含

### 主 plan 版本

主 plan 文件头将升至 **rev2**，文末 §11 "修订记录" 记录两轮 review 的差异。

---

## 🧾 Codex 第二轮 Review 反馈应用记录（2026-05-22 深夜，升级至 rev3）

Codex 第二轮 review 又发现 **rev2 残留的 6 个真实问题**。每条引用都已用 grep 核实属实。

### 🔴 codex-rev2-P0（rev2 残留 blocking，rev3 修复）

| # | 问题 | 引用 | 修订到主 plan |
|---|---|---|---|
| C2-P0-1 | 安全契约仍自相矛盾。rev2 §2.2 仍写"adapter 不引入鉴权/限流（v1）"；§3.4 glmocr-sdk 又写 `ports: ["5002:5002"]` 暴露宿主端口 | 主 plan line 120 / line 680 | §2.2 删除该条；§3.4.1 glmocr-sdk 改 `expose: ["5002"]`；§6 P3/P4 验收加宿主 curl 必须失败的验证 |
| C2-P0-2 | `VLM_OCR_ENABLED=false` 在 legacy 删除后无可执行语义。当前 router 实际是 `parse_document()`（含 ocrmypdf/paddle），不是 pymupdf only；P1 阶段 B 删 docling/ocrmypdf/paddle 后此 escape hatch 等于断电 | `backend/app/parsing/pdf_router.py:115`、主 plan line 271 / line 584 | §3.1.4.X 新增"最终 router 状态矩阵"：列出 fast/vlm_ocr/legacy 在 P1-A、P3、P1-B、`VLM_OCR_ENABLED=false` 各组合下的行为；明确各场景 fail-closed vs fall-through |

### 🟡 codex-rev2-P1（重要，rev3 修复）

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C2-P1-1 | `fast` 策略没进 settings API / UI / 类型系统。当前 `_VALID_PDF_STRATEGIES = {"legacy", "opendataloader", "vlm_ocr"}`；UI 硬编码 Legacy/ODL/GLM-OCR 三选项；前端类型也没 fast | `backend/app/services/system_settings_service.py:15`、`frontend/src/app/(admin)/kb/page.tsx:465`、`frontend/src/lib/api.ts:1299` | §3.1 新增 P1.4.1 "settings/UI/类型迁移"：改 `_VALID_PDF_STRATEGIES`、改 UI SelectItem、改前端类型、改单测 |
| C2-P1-2 | P2 的 case/sandbox 响应契约与现状不兼容。`/api/v1/files` 返 `{file_ids: []}`、前端 `Promise<string[]>`；library 返 `{summary, files, skipped, failed}`；不能直接套 `LibraryUploadResponse(documents=[])` | `backend/app/api/v1/files.py:47`、`frontend/src/lib/api.ts:1893`、`backend/app/api/v1/library.py:541` | §3.2.0 重写返回契约：library 增加 `case/sandbox` 响应适配；前端补 `uploadCaseFiles()` / `uploadSandboxFiles()` 封装（从 library response 抽 file_ids 返回 `string[]` 保持调用方签名兼容）；明确 source_channel / dedup / extension check / duplicate 语义 |
| C2-P1-3 | vlm_ocr.py 改不改前后冲突。文头说改 8 行；P3.5 又说"vlm_ocr_parser.py 0 行改动"；目标态又说"vlm_ocr.py 一行不动" | 主 plan line 23 / line 113 / line 582 | 全文清理"一行不动" / "0 行改动" 文案；按执行顺序写清楚：若 P3 先于 P1.3 合并，改当前 `vlm_ocr.py`；若 P1.3 已完成，改合并后的 `vlm_ocr_parser.py` |
| C2-P1-4 | selective OCR 页映射测试不够硬。当前 `vlm_ocr.py` 无原页索引映射；`adaptive_parser.py:87` 才有 batch 页回填。计划没说怎么测页码保序 | `backend/app/parsing/adaptive_parser.py:87` | §3.1 验收加：5 页混合 PDF（第 2/4 页 OCR），最终 `pages[].page_no / source / text` 必须保持原页序；写一个 fixture 进 `backend/tests/unit/test_vlm_ocr_parser_selective.py` |

### 🟢 codex-rev2-P2（一般问题）

| # | 问题 | 修订 |
|---|---|---|
| C2-P2-1 | P4 TODO 未冻结（测试数据日期、业务峰值、GPU 资源） | §3.4 W5 前置为硬 gate；§8 开放问题加 deadline 字段 |
| C2-P2-2 | "byte-for-byte schema diff" 对含 request_id/usage 的响应不现实 | §4.1 改成 "normalized contract diff"（剥 request_id / created / usage / id 后比对） |
| C2-P2-3 | P1.5 目标态文字写"5 个文件"但列了 7 个 | 已在 rev2 §3.1.5 阶段 B 段订正过；rev3 再扫一遍清掉残留 |

### Rev2 → Rev3 必修清单（按 codex 建议顺序）

1. **安全契约 + P4 端口暴露**（C2-P0-1）
2. **Router/strategy 最终状态矩阵 + VLM_OCR_ENABLED 行为**（C2-P0-2）
3. **settings API/UI/类型迁移**（C2-P1-1）
4. **case/sandbox upload contract**（C2-P1-2）
5. **vlm_ocr.py 文案清理**（C2-P1-3）
6. **selective OCR 页映射测试**（C2-P1-4）
7. **P4 gate / normalized diff / 文件数订正**（C2-P2-1/2/3）

主 plan 升级至 **rev3** 后才可让 codex 跑第三轮 review。

---

## 🧾 Codex 第三轮 Review 反馈应用记录（2026-05-22 凌晨，升级至 rev4）

Codex 第三轮 review：**rev3 已无 P0** —— 大方向收口，结论从"风险较高"降到"可行但需小修"。剩 3 个 P1 + 3 个 P2，按 codex 建议 **"不要扩大范围"** 最小化修订到 rev4。

### 🟡 codex-rev3-P1（rev3 残留 P1，rev4 修复）

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C3-P1-1 | P3 仍声明"不依赖 P1/P2"，但 P3 改业务侧 `VLM_OCR_INTERNAL_TOKEN` 会让 `adaptive_parser.py:89` 和 `ingest_service.py:149` 的 `s.vlm_ocr_enabled and s.vlm_ocr_api_key` guard 读不到新 key → OCR 静默跳过 | `backend/app/parsing/adaptive_parser.py:89`、`backend/app/services/ingest_service.py:149`、主 plan §3.3 line 535 | §3.3 改"依赖 P1.3 + P1.7 完成（或 P3.5 同步改这两处 guard）"；§3.3.5 业务侧改动清单加这两处 guard 改造 |
| C3-P1-2 | **`skip_dedup` 语义完全写反**。我 rev3 写"skip_dedup=true 不去重每次新 file_id"，**真实语义**：`skip_dedup=True` 即"跳过已存在文件返回 existing_file_id"，即**去重**（见 `upload_service.py:75-78` docstring） | `backend/app/services/upload_service.py:75-78`、`backend/app/services/upload_service.py:164-180`、`backend/app/api/v1/files.py:57-73`（_resolve_uploaded_file_id 把 deduped 当 file_id 返） | §3.2.0 c 修正：case/sandbox 复用旧 `/files` 行为 = "重复上传返回 existing_file_id"；前端 wrapper 必须读 `files[]` + `deduped[]` 两个集合（或后端为 case/sandbox 直接返回平铺的 `file_ids` 列表保持兼容） |
| C3-P1-3 | trace header 方案缺上下文传递路径。当前 `parse_pdf_with_vlm(path, on_page_limit)` 入口无 trace 参数；review 的 run_id/user_id 在 GraphState，KB worker 在 doc 行。计划只写"加 5 行 header"实操拿不到值 | `backend/app/graph/nodes/parse_pdf.py:108`、`backend/app/kb_worker.py:50` | §3.3.2.1 加窄契约：`parse_pdf_with_vlm(path, ..., trace_context: dict \| None = None)`；review 节点传 `{run_id, user_id, selected_skill_ids}`；KB worker 传 `{doc_id, owner_user_id}`；adapter 内把这些字段转 header 发后端 |

### 🟢 codex-rev3-P2（小修）

| # | 问题 | 修订 |
|---|---|---|
| C3-P2-1 | P2.3 仍写"组件改成 uploadLibraryFiles(...)"，与新增的 `uploadCaseFiles()` / `uploadSandboxFiles()` wrapper 表述脱节 | §3.2.3 表格列改成调 wrapper 函数 |
| C3-P2-2 | `ZHIPU_API_KEY: ${...:?...}` 在 compose 插值阶段无条件必填，未来 `OCR_BACKEND=glmocr_sdk` 时也会被拦 | §3.3.4 compose 改成 `${ZHIPU_API_KEY:-}` 空 default；adapter 启动 readiness check 按 `OCR_BACKEND` 条件校验 |
| C3-P2-3 | 风险登记册 R4 仍 byte-for-byte；R7 仍 ADAPTER_TIMEOUT_SECONDS | §5 R4 改 normalized diff；R7 改 `ADAPTER_BACKEND_TIMEOUT` |

### Rev3 → Rev4 改动范围

Codex 明确建议 **"不要再加新阶段"**。rev4 严格做 6 处小修，不引入新章节。

---

## 🧾 Codex 第四轮 Review 反馈应用记录（2026-05-22，升级至 rev5）

**Codex 评语**："rev4 已比 rev2/rev3 稳很多，无新 P0，但还不建议直接开工：剩 2 个 P1 都是'计划内部契约还没收口'。"

### 🟡 codex-rev4-P1（rev4 残留 P1，rev5 修复）

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C4-P1-1 | KB 迁到 library 会被 `doc_type ∈ {other, paper}` 校验挡住；旧 KB 默认 `guideline`，UI 允许 `guideline/paper/consensus/policy` 四值 | `backend/app/api/v1/library.py:319`、`backend/app/api/v1/kb.py:75`、`frontend/src/app/(admin)/kb/page.tsx:98` | §3.2.0 a 加 "library doc_type enum 对齐 KB 旧入口"：扩到 `{guideline, paper, consensus, policy, other}`；加 default guideline 上传回归测试 |
| C4-P1-2 | case/sandbox 响应契约**内部自相矛盾**：rev4 推荐 flat `{file_ids}`，但骨架代码又返 `{summary, files, documents, skipped, failed}`；wrapper 示例读 `resp.deduped`，但 `LibraryUploadResponse` 类型顶层无 `deduped` 数组（只有 `summary.deduped: number` 计数）；验收仍写"重复返不同 file_id"（语义反） | 主 plan §3.2.0 line 452/457/470/497；`frontend/src/lib/api.ts:1943` `LibraryUploadResponse` 类型 | §3.2.0 全节重写：**删旧 skeleton**，唯一保留 flat `{file_ids: []}` 方案；wrapper 简化为 `return resp.file_ids`；验收改"重复返 existing_file_id"（与 /api/v1/files 一致） |

### 🟢 codex-rev4-P2（rev4 残留 P2）

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C4-P2-1 | source_channel 测试值写错。计划写 `kb=library / chat=chat`；实际 library 是 `library_upload`/`chat_upload`，旧 KB 是 `kb_upload`，files 是 `legacy` | `backend/app/api/v1/library.py:322`、`backend/app/api/v1/kb.py:101`、`backend/app/api/v1/files.py:64` | §3.2.0 d 修：`case/sandbox=legacy（沿用 /files）`；`kb=kb_upload（注：library 当前是 library_upload；迁移后需统一到 kb_upload 否则 dedup scope 乱）`；`chat=chat_upload` |
| C4-P2-2 | trace header 残留两套：§3.3.2.2 新增 `trace_context dict → X-<KebabCase>`，但 §3.3.5 / §4.2 仍写固定 `X-Request-Id / X-Skill-Id / X-User-Id` | 主 plan §3.3.5 line 750、§4.2 line 1013 | §3.3.5 + §4.2 改"业务侧调 `trace_context` 参数；adapter 内部映射到 X-* header（X-Request-Id 仅作 adapter 自生成兜底 ID）" |
| C4-P2-3 | deploy required_env 不一致：compose 改 ZHIPU_API_KEY 条件校验，但 RELEASE/deploy 仍写 `ZHIPU_API_KEY` 无条件 required | 主 plan §3.3.8 line 824/829 | §3.3.8 改"backend-specific required_env"：`OCR_BACKEND=zhipu_cloud` 时要求 ZHIPU_API_KEY；`=glmocr_sdk` 时要求 GLMOCR_SDK_URL；统一在 RELEASE.json 标 conditional_required |

### Rev4 → Rev5 改动范围

按 codex 评语"修完后可以进入实现"。rev5 做 5 处小修，**全部是统一已有口径，不引入新契约**。

---

## 🧾 Codex 第五轮 Review 反馈应用记录（2026-05-22，升级至 rev6）

**Codex 评语**："剩下的问题不是大方向，而是 P2 上传统一这块还有 3 个容易实现返工的契约洞。修法都很窄。"

### 🟡 codex-rev5-P1（rev5 残留契约洞，rev6 修复）

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C5-P1-1 | `upload_origin` 默认 `kb` 与当前 library 普通上传混淆。`UploadDialog.tsx:145` 普通 library 上传**不传** `upload_origin`，后端当前 default 行为是 `library_upload` source_channel。改 default='kb' 会让普通 library 上传变 `kb_upload`，破坏 dedup scope | `frontend/src/components/library/UploadDialog.tsx:145`、`backend/app/api/v1/library.py:322` | §3.2.0 b 改 default='library'（保持现 library 行为不变）；新增 origin: `library`（默认）/ `kb`（管理员 KB 入口显式）/ `chat` / `case` / `sandbox`；KB 迁移时 `kb/page.tsx` 显式传 `upload_origin="kb"` |
| C5-P1-2 | **`{file_ids}` 顺序契约伪代码不可实现**。我写的 `_resolve_uploaded_file_id_for_input(result, i)` 函数根本不存在；`UploadBatchResult` 只有 `uploaded/deduped/skipped/failed` 列表，**无 input_index 字段**；dedup 命中进另一个列表，按 `range(len(files))` 拿不到原顺序 | `backend/app/services/upload_service.py:51-58`、`backend/app/api/v1/files.py:57-73`（当前是逐文件循环才保顺序） | §3.2.0 c 重写：case/sandbox 后端实现**逐文件循环**调 `save_uploaded_files(files=[file])`（与 `/api/v1/files:57` 一致），不批量；验收加"5 文件含 3 重复"的顺序回归 |
| C5-P1-3 | P2.3 前端迁移清单**漏入口**。我只列 4 个手写组件，实际 grep 显示还有 `(admin)/sandbox/page.tsx:98` 和 `ChartSkillWorkbenchV2.tsx:211` 也调 `uploadFiles()` | `grep -rn "uploadFiles\|uploadKbDocuments" frontend/src` | §3.2.3 改 **grep 驱动清单**：列出当前所有 `uploadFiles()` / `uploadKbDocuments()` 调用点，逐个标注 origin；验收加 grep 检查无遗漏 |

### 🟢 codex-rev5-P2

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C5-P2-1 | trace_context 调用点表写"给 _extract_pdf_adaptive 传 trace"，但 P3 依赖 P1.7 删它 | 主 plan §3.3.2.2 line 678 | 改为 P1.7 后真实调用点：`ingest_service.extract_inline_context()`（pdf_mode=legacy 时内部走 selective OCR） |
| C5-P2-2 | 标题第一行仍 rev4，版本块是 rev5 | 主 plan line 1 | 改成 rev6（含本次） |
| C5-P2-3 | P2.3 KB 迁移示例最好显式补 `doc_type=uploadDocType` | 主 plan §3.2.3 | KB 行加 `doc_type` 显式 |

### 🔵 codex-rev5 缺失内容

| # | 问题 | 修订 |
|---|---|---|
| C5-Miss-1 | 缺 "现有 /library/files/upload 普通上传不被迁移破坏" 回归用例 | §3.2.0 d 验收加：`UploadDialog.tsx` 普通 library 上传（不传 upload_origin）后行为 100% 等价于改造前；source_channel 仍是 `library_upload`，dedup scope 不变 |

### Rev5 → Rev6 改动范围

按 codex "不需要加新阶段"，rev6 做 7 处小修；改完即可进入实现。

---

## 🧾 Codex 第六轮 Review 反馈应用记录（2026-05-22，升级至 rev7）

**Codex 评语**："rev6 已经接近可实现版……没看到新的 P0，但还有 3 个 P1，都是契约细节，修完就可以进入实现。"

### 🟡 codex-rev6-P1（rev6 残留契约细节，rev7 修复）

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C6-P1-1 | KB 迁移**行为不等价**。旧 `/kb/documents` 调 `save_uploaded_files()` 不传 `skip_dedup/check_extension`（默认 False/False，每次上传都建新 file 行，不校验扩展名）；当前 library 默认 `skip_dedup=True / check_extension=True`（去重 + 校验） | `backend/app/api/v1/kb.py:97`、`backend/app/services/upload_service.py:69`、`backend/app/api/v1/library.py:308/422/454` | §3.2.0 b 新增 per-origin 行为矩阵：明确每个 origin 的 `skip_dedup` / `check_extension` 值；`kb` 显式 `skip_dedup=False / check_extension=False`（与旧端点等价） |
| C6-P1-2 | **case/sandbox 暗冲突**：rev6 代码片段一边写 `_resolve_uploaded_file_id(result)`（只看 uploaded 和 skipped_duplicate，不看 deduped），一边在 d 验收写 `dedup_as_success=True`（会让重复文件进 result.deduped）—— helper 拿不到 file_id 会 raise 500 | `backend/app/api/v1/files.py:27-46`、主 plan §3.2.0 line 470/509 | §3.2.0 c 删除 `dedup_as_success=True`；§3.2.0 d 把 dedup 描述改"与 /api/v1/files 完全等价：skip_dedup=True，不传 dedup_as_success" |
| C6-P1-3 | KB/NL 前端迁移响应映射缺失。旧 `uploadKbDocuments` 返 `{doc_ids: string[]}` + `partial_success`；新 library 返 `{summary, files[], skipped, failed}`，doc id 在 `files[].doc_id`；rev6 只写"改成 uploadLibraryFiles"，没说怎么拼回 doc_ids 形状 | `frontend/src/app/(admin)/kb/page.tsx:199-217` 用 `result.doc_ids.length`/`result.partial_success`；`frontend/src/lib/api.ts:3563` 旧类型；`api.ts:1904` LibraryFileUploadResult.doc_id | §3.2.3 新增 `uploadKbLibraryDocuments()` wrapper：内部调 `uploadLibraryFiles({upload_origin:"kb",...})`，从 `files[].doc_id` 组装旧 `{doc_ids, failed, skipped, partial_success}` 形状返回；kb/page.tsx 与 SourceBinder.tsx 调用方零改动 |

### 🟢 codex-rev6-P2

| # | 问题 | 修订 |
|---|---|---|
| C6-P2-1 | P2.2 文档化表漏 library origin（rev6 新增 default=library 后变成 5 个 origin） | §3.2.2 表加 `library` 行 |
| C6-P2-2 | "4 个 upload_origin" 残留文案（rev6 起是 5 个） | 全文 grep "4 个 upload_origin" 改成 5 个 |
| C6-P2-3 | P3 "P3 先于 P1.3" 旧时间表残留 | §3.3.5 删除"按 rev3 时间表是这个顺序"；只保留 escape path |
| C6-P2-4 | trace_context 口径轻微差：一处说 dict 转 X-* header 发给 adapter；另一处说业务发 X-Trace-Context | §3.3.2.2 / §3.3.5 / §4.2 统一以 X-Trace-Context JSON 为业务侧契约 |

### Rev6 → Rev7 改动范围

按 codex "修完后可以进入实现，不需要继续开新范围"。rev7 做 7 处小修。

---

## 🧾 Codex 第七轮 Review 反馈应用记录（2026-05-22，升级至 rev8）

**Codex 评语**："可行，但还需小修。没有新的 P0；P2 上传统一已经基本收口。不过 kb / chat 的行为矩阵还有两处和当前代码事实冲突。"

### 🟡 codex-rev7-P1（rev7 行为矩阵与代码事实冲突，rev8 修复）

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C7-P1-1 | KB origin 矩阵缺关键 **admin/system/owner** 强制规则。旧 `/kb/documents:71` 是 `require_role("admin")`；旧 `/kb/documents:97-99` 强制 `visibility_scope="system" + owner_user_id="system"`。rev7 矩阵只列 source_channel/doc_type/skip_dedup/check_extension，没列权限和归属 | `backend/app/api/v1/kb.py:71/97-99`、`backend/app/api/v1/library.py:269/304` | §3.2.0 b 矩阵补 3 列：`required_role` / `visibility_scope_forced` / `owner_forced`；kb origin 强制 admin + system scope + owner=system；§3.2.0 d 加非 admin 403 回归 |
| C7-P1-2 | **chat skip_dedup=False 与现实反**。rev7 矩阵写 chat `skip_dedup=False`，但 `uploadChatFiles()` 真实传 `skip_dedup: true`，重复时从 `skipped[0].existing_file_id` 复用旧 file_id | `frontend/src/lib/api.ts:2004`（明确 `skip_dedup: true`） | §3.2.0 b 改 chat `skip_dedup=True`；§3.2.0 d 加"重复 chat 上传复用 existing_file_id" 回归 |
| C7-P1-3 | rev7 内部 dedup 语义残留打架。矩阵说 kb `skip_dedup=False`，但后文 §3.2.0 dedup 节仍写"kb/chat 走 library 默认按 hash 去重"（暗示 True）；测试也写"library/kb 重复上传进 summary.deduped"（暗示 True） | 主 plan §3.2.0 line 515/534 | 后文/测试统一以矩阵为准：library/chat 走 dedup（True）进 summary.deduped；kb 不去重（False），重复上传**新建** file_id（与旧 `/kb/documents` 完全等价） |

### 🟢 codex-rev7-P2

| # | 问题 | 修订 |
|---|---|---|
| C7-P2-1 | `_resolve_uploaded_file_id` 是 `files.py:27` 的 router 私有 helper；library router 跨 import 不干净 | 把它**搬到 `backend/app/services/upload_service.py`** 作为公共 helper（同时被 files.py 和 library.py 复用），实现该函数迁移的 3 步：1) 从 files.py 抽出 2) 搬到 upload_service 3) files.py 改 import |
| C7-P2-2 | P2.3 仍写"前端 4 个场景手测"（rev6 起是 5 个 origin） | 改"5 个场景手测" |

### 🔵 codex-rev7 缺失内容

| # | 问题 | 修订 |
|---|---|---|
| C7-Miss-1 | 缺 kb origin 权限/归属验收 | §3.2.0 d 验收加：非 admin 调 `upload_origin=kb` 应 403；admin 调后文件落 `visibility_scope=system`、`owner_user_id=system`、`kb_tier=system`（默认） |

### Rev7 → Rev8 改动范围

按 codex "修完后可以进入实现，不需要再扩大 review 范围"。rev8 做 6 处小修，完成后理论可开工。

---

## 🧾 Codex 第八轮 Review 反馈应用记录（2026-05-22，升级至 rev9，最终版）

**Codex 评语**："rev8 已经可以进入实现前的最后小修阶段……修完后我建议停止继续方案 review，直接进入实现和 contract tests。"

### 🟡 codex-rev8-P1（rev8 残留契约文案，rev9 最终修复）

| # | 问题 | 引用 | 修订 |
|---|---|---|---|
| C8-P1-1 | **library/chat 重复上传结果位置仍写错**。`upload_service.py:188-205` 显示分流：`dedup_as_success=True → result.deduped`、`False → result.skipped[reason=skipped_duplicate, existing_file_id]`。`library.py:392/421/455` 全部传 `dedup_as_success=is_system_kb_upload` —— 即**只有 system_kb 上传走 deduped**；普通 library/chat 走 skipped。`uploadChatFiles api.ts:2018` 从 `skipped[0].existing_file_id` 取值证实 | `backend/app/services/upload_service.py:188-205`、`backend/app/api/v1/library.py:392/421/455`、`frontend/src/lib/api.ts:2018` | §3.2.0 d dedup 描述改：普通 library/chat 重复 → `summary.skipped_duplicate + skipped[].existing_file_id`；**仅 dedup_as_success=True 的 system_kb 类路径**才进 `summary.deduped/files[].dedup_hit` |
| C8-P1-2 | extension check 文案与矩阵冲突。矩阵 kb/case/sandbox `check_extension=False`；但后文还写"library 现有白名单对所有 origin 同样适用" | 主 plan §3.2.0 line 538 | 改为"library/chat 当前白名单（library 现行 `check_extension=True`）；kb/case/sandbox 为兼容旧端点暂不校验扩展名（与矩阵一致）；后续如要收紧需单独 PR" |

### 🟢 codex-rev8-P2

| # | 问题 | 修订 |
|---|---|---|
| C8-P2-1 | kb 实现要点需明示"必须在 scope/folder 校验和 save_uploaded_files() 前完成" | §3.2.0 b 代码片段加注释 "**MUST be before scope/folder validation and save_uploaded_files()**" |
| C8-P2-2 | library/chat 没真正"老端点"，对比措辞不准 | §3.2.0 d 验收改"library/chat 与当前 /library/files/upload 行为基线对比；kb/case/sandbox 与各自老端点（/kb/documents / /api/v1/files）对比" |

### Rev8 → Rev9 改动范围

按 codex 评语**"修完后停止 review，直接进入实现和 contract tests"**。rev9 做 4 处小修，**这是 plan 的最终版**。下一步是 P0 实施。
