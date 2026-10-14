# GitHub CI 恢复报告

结论：**PARTIAL / NOT READY**。CI 环境修复和 PR 平台离线验收入口已完成；现行代码仍有 storage guard 违规及一个可复现的前端 DOM 断言失败，不能声称 main 已恢复全绿。

## 目标与边界

- 工作区：`yxdp2-wt-cifix`，分支 `fix/github-ci-green`；检查时 HEAD 为 `160940d8934c300dae5cb1bae6bcc354d6c770da`。
- 完成条件：三个既有工作流能执行原测试；main 的每个 PR 都有平台离线验收及前端类型检查，平台验收保持失败/错误/跳过均为零；不需要真实模型或平台密钥。
- 本次只修改 `.github/` 配置与本报告。没有修改生产代码、测试用例、断言、manifest 或验收脚本；没有 Git 写操作、提交、推送、SSH 或重启现有服务。初始已有的 `.codex-out/` 保留。
- 已阅读 AGENTS.md 的 Decision and Execution Standard 及两份优先架构文档。

## 失败根因与处理

### case-platform-v15-regression

只读证据：`gh run view 38427775921 --json jobs` 和过滤敏感配置后的失败日志；本地执行原 storage guard 复现。

1. **regression 首个失败是 storage guard，不是测试依赖安装。** 失败发生在安装后端依赖之前，后续 Python、前端和 E2E 步骤全部未运行。当前检出 7 处：

| 文件:行 | 规则 |
| --- | --- |
| `backend/app/api/v1/patient_records.py:210` | path_stored_path |
| `backend/app/services/content_deployment_service.py:1104` | path_stored_path |
| `backend/app/services/content_deployment_service.py:1125` | path_stored_path |
| `backend/app/services/content_deployment_service.py:2140` | path_stored_path |
| `backend/app/services/patient_record_snapshots.py:188` | insert_into_files |
| `backend/app/services/table_review_entry_service.py:55` | path_stored_path |
| `backend/app/services/terminology_collection.py:189` | direct_stored_path_io |

   改动：将**原命令原样**移至独立 `storage-guard` job。它仍会失败并使整个工作流失败，同时回归 job 可以独立执行，提供额外信号。没有增加白名单、改扫描范围或容忍失败。修复这 7 处需要生产代码变更，超出本次边界；已发出范围确认，当前未收到授权，不据此扩张。

2. **chart-qc-rule-gate-v2 没有安装 Python 依赖。** `run_micro_regression.sh --mode=ab` 最后导入 unittest 包；其 bootstrap 先导入 psycopg，再启动隔离 Redis、初始化测试库。因此补一个 psycopg 包仍不够。

   改动：Python 3.11、仓库后端完整依赖、Redis 7 二进制、PG 16 专用测试库。移除原 `continue-on-error`，让 A/B 合同失败能够阻止工作流通过。

3. **regression 还存在被 storage guard 遮住的环境缺口。** 即使容器 Redis 已启动，隔离 fixture 也必须在 runner 上找到 `redis-server`。测试 bootstrap 现在拒绝应用 Redis 端口，且只接受回环地址的 `*_test` 库。

   改动：安装 fixture 二进制、显式专用测试库；应用 E2E Redis 服务映射到 16379，避免与 apt 安装的本机 Redis 默认端口冲突。保留应用 E2E 所用数据库及 Qdrant，服务镜像版本不变。

4. **历史“通过/跳过”不等于覆盖。** `chart-qc-micro-regression` 在缺少 replay traces 时会打印跳过并返回 0，且保留原 advisory 设置；`qc-llm-replay` 原本固定关闭。本次未新增跳过，也未擅自删除这两个 job，不能把它们计作有效 replay 验收。

### UI Phase 0 Capability Registry / Unified Capability Center

证据：run `38355265015`、`38355264935` 失败日志均指向 `tests/__init__.py → support/test_env.py → IsolatedRedis.start → subprocess.Popen`，缺少 `redis-server`。

- 两者都缺少 Redis 二进制及 PG 测试服务；旧版手写小依赖清单也没有覆盖 bootstrap 使用的 SQLAlchemy 等依赖，且 cryptography 上限已与当前 pyproject 冲突。
- 两者改用共享 `.github/actions/setup-ci-python/action.yml`，按 `backend/pyproject.toml` 安装完整依赖，提供 PG 16 测试库和 Redis 7 二进制。保留原测试命令；能力中心保留 Chromium 及真实浏览器步骤。
- 补齐共享 action、测试 bootstrap、依赖清单/lockfile 的路径触发，避免环境变化不触发消费者。

**补齐环境后发现的另一阻塞：** Node 22.19.0 下 `npm --prefix frontend run test:capability-center` 在首个 DOM 文件执行 29 项，28 通过、1 失败、0 跳过。失败用例：

`frontend/src/components/skills/SkillDetailPage.dom.test.tsx:148`，`version switching ignores late resource and run responses, resets page and preview`。

第 159 行在延迟 v1 资源请求后切回 v2，等待 `SKILL.md`；实际 DOM 仍显示“正在加载文件…”。单用例复跑及 `/tmp` 中按当前 lockfile 干净安装依赖后均复现。问题已定位到该异步版本切换/资源加载场景；尚不能仅凭测试断言判断应修改组件还是测试同步方式，未将其归咎于 runner，也未修改断言或添加重试。

`offline_manifest.json:309` 包含 `test_ability_details`，其 `AbilityDetailsFrontendTests.test_details_and_entry_dom` 同样执行整个 DOM 文件。因此新平台离线验收预计也会暴露这个失败。需先核对组件行为与测试事件同步，再单独批准最小修复。

## CI 配置改动

共享 setup 固定 Ubuntu 24.04 / Python 3.11，安装 Redis 7 二进制，先从 PyTorch 官方 CPU 索引安装 torch/torchvision，再将已安装版本约束传给 `pip install -e ./backend`，最后执行 `pip check`。完整遵循仓库依赖声明，避免旧手写清单漂移；CPU 约束和 `--no-cache-dir` 避免 CUDA 包及下载缓存挤占 runner 磁盘。没有排除 OCR/embedding 依赖来偷减覆盖。

使用 Node 的 job 固定为 `22.19.0`，与 `agent-runtime/package.json` 的 engines 一致。

新增 `.github/workflows/platform-offline-acceptance.yml`：

- 触发：所有目标为 main 的 PR、main push、手动触发；**没有 paths 过滤**，文档 PR 也产生固定 `platform-offline` 检查。
- 权限只有 `contents: read`；同一 PR 的旧运行可取消。没有 secrets 引用。
- 服务为 compose 同版本的 `postgres:16-alpine`、`redis:7-alpine`、`qdrant/qdrant:v1.11.0`；PG/Redis 健康检查，Qdrant 显式等待 collections 端点。
- 安装前端依赖；安装并构建 Agent Runtime。manifest 中有 Python 测试调用其 `dist/test/*.js`，不能只安装 frontend。
- 原样运行 `scripts/acceptance/run_platform_acceptance.sh`。脚本仍以任意失败、错误或跳过返回非零；日志管道保留 pipefail。
- 前端 `tsc --noEmit --incremental false` 在前面失败后仍运行，独立给出类型信号；最终 job 仍失败。
- 上传平台验收日志及隔离报告；保留完整运行 60 分钟上限用于首轮测量，不把超时当通过。

### 无密钥与隔离确认

验收入口强制 mock 模式和禁用 model registry；bootstrap 在 app 导入前启用测试模式，忽略本地环境文件、移除提供者凭据、限制网络到回环地址、约束测试数据库名称，并禁用实际 Qdrant/重排配置。新工作流额外设置 Hugging Face/Transformers 离线开关，不下载模型。

当前 manifest 有 **143 组、295 个选择条目、266 个独立测试模块路径**；静态选择约 **3003 个 test 方法**，实际 unittest 数量以实跑为准（继承/动态生成可能影响计数）。所有选择路径存在，所选范围没有发现 skip 装饰器；原始病历 PDF 才能运行的测试未被 manifest 选中。未发现平台密钥是这些测试的必要输入；这属于入口/选集静态核对，**尚未证明全量套件在 GitHub 无密钥环境中通过**。

Redis/Qdrant service 已按要求启动，但离线 bootstrap 会使用自建的隔离 Redis，并禁用应用 Qdrant；服务就绪不代表本套件做了真实向量检索集成验收。没有为“用上 service”而削弱原隔离。

## 本地验证

| 检查 | 实际结果 |
| --- | --- |
| actionlint 1.7.12 | 4 个 workflow 通过；仅忽略原有固定关闭 replay job 的 `constant expression "false" in condition` 提示，其他规则未忽略。二进制校验了发布 checksums |
| YAML / shell | PyYAML 解析 4 workflow + 1 composite；27 个 run block 的 bash 语法通过；既有 3 个验收启动脚本 bash -n 通过 |
| Linux 后端依赖 | `uv pip compile backend/pyproject.toml --python-platform x86_64-unknown-linux-gnu --python-version 3.11 --torch-backend cpu` 成功，解析 231 个 distribution；没有 CUDA/nvidia 包。不是 Linux 实际安装证据 |
| 本机后端等价解析 | 对既有 Python 3.11 环境执行 `uv pip install --dry-run -e ./backend` 成功；没有改动主仓环境。未执行完整 pip 安装及 pip check |
| 前端干净安装 | `/tmp` 副本，Node 22.19.0 / npm 10.9.3，保留仓库 `.npmrc` 的 legacy-peer-deps 设置，`npm ci` 成功，536 包，热缓存 13 秒 |
| Agent Runtime | `/tmp` 副本 `npm ci --ignore-scripts` 和 Node 22.19.0 `npm run build` 通过；两个选取的编译后 Node 合同文件共 3 项通过、0 失败/跳过 |
| 前端 tsc | 当前工作区源码、现有 node_modules，Node 22.19.0，`tsc --noEmit --incremental false` 退出 0 |
| Phase 0 前端 | 原命令退出 0；77 个物理/受 Git 管理/注册路由一致，其他策略、导航和临床职责检查通过 |
| 能力中心前端 | 首个 DOM 文件 28/29 通过；后续串行子命令未执行。单项及干净安装均复现第 159 行失败 |
| storage guard | 退出 1，7 处现存违规，保留门禁 |
| 数据库及全量 Python | 未运行：沙箱阻止临时 PG initdb 的共享内存创建（Operation not permitted），回环连接现有 PG 也不可用；没有重启或改动现有服务 |

证据日志位于本机 `/tmp/yxdp2-ci-audit/`，属于临时验证材料，未纳入提交。安装副本初次因未带项目 `.npmrc` 触发 peer 冲突，补齐仓库既有设置后干净安装成功；不是修改 CI 为忽略新错误。Node 测试副本初次缺合同目录，补齐同版仓库合同后通过。未把这些早期环境失败写成测试成功。

## 每个 job 的步骤、时长与可能失败点

以下均为**估算，不是 GitHub 实测**；首次冷下载和公开/私有仓库 runner 规格会影响时长。

| Job | 预期步骤 | 估算 | 已知/待验证风险 |
| --- | --- | --- | --- |
| storage-guard | checkout → 原扫描 | <1 分钟 | 当前确定失败：上述 7 处 |
| regression | PG/Redis/Qdrant → CPU 后端依赖 → 导入集成 → frontend/Chromium → Qdrant 就绪 → P0 单测 → 原回归脚本（单测、tsc、样例 E2E） | 15–40 分钟 | 后端冷安装、runner 磁盘、旧样例/持久数据假设及 E2E 结果未实测 |
| chart-qc-rule-gate-v2 | PG → 后端依赖/Redis binary → A/B probes → 原 parity 单测 | 8–20 分钟 | 现行单测结果待 PG 实跑；失败将阻断 |
| chart-qc-micro-regression | 原 replay micro 脚本 | <1 分钟 | 缺 traces 可返回 0，不是有效 replay 通过 |
| qc-llm-replay | 原固定关闭状态 | 0 | 未覆盖 |
| capability-registry | PG → frontend + 后端依赖/Redis binary → 路由/前端检查 → 原后端合同 | 8–22 分钟 | PG bootstrap 和后端合同待实跑 |
| capability-center | PG → frontend + 后端依赖/Redis binary → 原后端合同 → 原前端合同 → Chromium/browser | 10–30 分钟 | 前端 DOM 已知失败；浏览器步骤待实跑 |
| platform-offline | 三服务 → 后端 CPU 依赖 → frontend → Agent Runtime install/build → Qdrant 就绪 → 全 manifest 零跳过 → tsc → artifacts | 20–50 分钟 | DOM 已知失败；全量 PG、CPU 性能阈值、冷安装和磁盘待实跑 |

仓库历史可核查日志：1987 项耗时 609.195 秒，2117 项耗时 621.452 秒，均为当时零跳过；不能冒充当前约 3000 项或 GitHub runner 的耗时。安装预计 5–15 分钟，当前套件在较慢 runner 上估算 15–35 分钟，**有超过 40 分钟的风险**。

### >40 分钟时的分片方案

首轮由 Claude 推送后采集 install、runtime build、acceptance、tsc 的步骤时长。若完整 job >40 分钟，再采用以下有限改造：

1. 仍由当前 manifest 作为唯一选集，以完整 label 组为单位分成四片，按实际组耗时优先分配；未测量前可按静态 test 数量做最长组优先分配。
2. 当前静态方案可分为 **751 / 751 / 751 / 750** 个方法，分别 **33 / 36 / 37 / 37** 组，总计仍为 143 组；不拆组、不删除条目、不消除 manifest 本来存在的重复选择。
3. 为原脚本加显式 shard index/count 参数；默认行为仍跑全部，非法参数/空片直接失败。CI 动态读取 manifest 生成矩阵，不维护另一份测试名单；新增 label 自动归入一片。
4. 各 matrix job 独立提供三服务、专用测试库、依赖与 Agent Runtime；每片继续要求零跳过。`fail-fast: false` 收集全部结果，汇总 job 要求四片全部成功并核对完整组集合；tsc 单独运行一次。预计每片测试 4–12 分钟，加安装总计约 10–28 分钟，累计 runner 分钟会增加。

当前未加入未经实测证明必要的分片实现；上述静态分配已经计算，但尚未证明测试组之间没有共享顺序依赖。若主要时间来自重复安装，应先利用测量结果判断缓存收益，不能只靠加分片掩盖安装开销。

## 交给 Claude 的下一步

**Now：** 检查本次 `.github/` diff 并提交/推送，由 GitHub 实跑四个工作流；保留失败和 artifacts。另行批准并修复 storage guard 7 处与 DOM 版本切换问题，再跑原失败复现和相关测试。即使新平台 job 失败，也应检查其 tsc 步骤及完整测试汇总。

**Later：** 完整 job 实测 >40 分钟再分片。通过后可将无路径过滤的 `Platform Offline Acceptance / platform-offline` 设为 main 必需检查（实际 check 名以 GitHub 界面为准）；本次没有修改分支保护。三个旧工作流有路径过滤，不宜直接把它们作为所有 PR 必需检查，否则不触发时可能一直等待。

**Not needed：** 本次不删旧 workflow，不补真实 replay traces，不做模型/部署策略调整，不更改平台验收选集。平台 manifest 未包含整个旧 P0、A/B parity、路由 ledger 和浏览器样例集合，不能宣称完全覆盖后直接下线旧工作流。固定关闭 replay 与无 traces 的 micro 可后续单独清理。

## 第二轮：storage guard 与 Node 22 DOM 阻塞修复

结论：**PARTIAL**。7 处 storage guard 和指定 DOM 用例已修复并通过；完整平台验收实际执行 3134 项，11 个失败、0 错误、0 跳过，不能称 CI 全绿。本节记录用户“修吧”授权后的最小生产修复；第一轮描述保留作为历史。

### 7 处逐条结论

先读取 `tools/check_storage_guard.py`、现有 allowlist 和存储防漂移设计的 §3.1–3.4 / §10.3。guard 是 best-effort 静态检查：路径规则防止旧 shadow `stored_path` 越过以 `storage_backend + storage_key` 为真值的 resolver；直接 I/O 规则同样覆盖第三方 parser；INSERT 规则限制文件登记入口，避免漏写存储引用和生命周期字段。现行 guard 仅支持按文件、按规则的 allowlist，没有逐行注释豁免。本轮没有修改 guard、allowlist 或扫描范围。

下表位置是第一轮检出时的行号。

| 位置 | 结论与理由 | 修法与保持的行为 | 回归 |
| --- | --- | --- | --- |
| `patient_records.py:210` | 改：刚上传的文件仍直接依赖 shadow 路径 | `require_local_path(file_row)`；PDF 页数、上传版本与异常清理逻辑保持 | 新增 API 用例使返回的 shadow 路径失效，仍读出正确页数；复用上传、重试、权限测试 |
| `content_deployment_service.py:1104` | 改：只读核对也必须解析逻辑存储引用，否则迁移后会误报漂移 | SQL 补齐 storage 字段，走 resolver；保留 system 权限、hash、symlink、元数据核对和原漂移错误码 | 新增有效 key / 失效 shadow、实际 hash 漂移及不安全 key 回归；复用发布安装和恢复测试 |
| `content_deployment_service.py:1125` | 改：候选复用直接读旧位置，绕过统一接口 | SQL 补齐 storage 字段，走 resolver；保留个人资料不复用、system 范围和歧义拒绝 | 新增候选复用、个人范围不扩大与不安全 key 拒绝回归 |
| `content_deployment_service.py:2140` | 改：证明材料指纹直接 hash shadow 路径，迁移后可错误失败 | 补齐 storage 字段，解析后 hash；指纹内容/格式保持，解析失败映射原 unreadable 错误码 | 新增按字节计算的指纹等值断言与 traversal 拒绝回归 |
| `patient_record_snapshots.py:188` | 改：原写入已具备存储字段和原子落盘，但登记入口仍在业务服务内 | 从现有 `register_copied_file` 提取登记逻辑到同一 upload service 的 `register_stored_file`，两者共用；无平行存储机制。快照路径仍是 `patient_record_snapshots/<version_id>/original.json`，ID、字节/hash、owner、私有 scope、source channel、checked-at 空值以及事务/rollback 清理保持 | 新增真实 PG 导入/冻结断言和统一登记的字节、位置、ID、路径拒绝测试；复用快照重试/幂等与复制登记，新增复制登记失败清理回归 |
| `table_review_entry_service.py:55` | 改：已有 `_resolve_runtime_files` 的 ACL 和 resolver，属于安全封装后的本地转换；无需整文件豁免 | 接收同一文件 row 后用 `require_local_path` 返回 Path；保留原 ACL、私有来源排除和 active 检查 | 新增有效 key 与旧 shadow、不可见文件拒绝回归；复用完整表格 PG 回归 |
| `terminology_collection.py:189` | 改：源 hash 核对和 fitz 读取都直接使用 shadow 路径 | 一次 resolver 解析，同一路径用于原 hash 核对与 fitz；术语扫描、页数和 gap 语义保持 | 新增真实合成 PDF 的页数/缺口验证及不安全 key 在扫描前拒绝；复用 S4 收集回归 |

新测试 `test_ci_storage_paths` 共 10 项；API 和快照各新增 1 项。没有登记新豁免。生产范围只涉及上述业务读取/登记接口及同一 upload service 的必要提取。

### DOM 根因与修法

原用例在 Node 22.19.0 下单项失败，Node 25.5.0 的最终用例通过。原步骤切回 v2 后立即进入 `waitFor(() => assert.ok(...))`，尚未提交立即返回的加载 Promise。临时副本插桩证明：第一次为 falsy 条件构造无消息断言错误阻塞 **15,702 ms**，超过 waitFor 默认 1,000 ms；v2 Promise 回调随后才执行。仅在诊断副本给同一断言添加显式消息，等待条件保持，断言构造降至 **0 ms**，原事件序列在 **341.7 ms** 内通过。该对照定位到测试断言/事件同步的运行时差异，未发现组件实际取消或错用版本。

正式改动把两次切换各自放入 `await act(async () => select(...))`，在检查 DOM 前提交 React 更新和立即返回的加载 Promise；增加旧 v1 延迟请求确已开始的断言。保留原 SKILL.md、v2 正式记录、页码重置、迟到 v1 资源/运行结果和 v2 原文断言；没有放宽断言、增加重试/超时或修改组件。

### 本轮验证

| 检查 | 实际结果 |
| --- | --- |
| `python3 tools/check_storage_guard.py` | 退出 0；规则、allowlist 和范围未修改 |
| 相关后端单测 | 228 项，0 失败/错误/跳过；包含 `test_ci_storage_paths`、`test_content_deployment_service`、`test_upload_service`、`test_patient_record_api`、`test_his_snapshot_import_pg`、`test_terminology_collection_s4`、`test_table_review_pg`、`test_storage_guard`、`test_storage_phase1` |
| 原 DOM 单项，Node 22.19.0 | 改前 1/1 失败；改后 1/1 通过、0 跳过 |
| 原 DOM 单项，本机 Node 25.5.0 | 改后 1/1 通过、0 跳过 |
| `npm run test:capability-center` 与 tsc，Node 22.19.0 | 两个命令退出 0；其中完整 SkillDetail DOM 为 29/29、0 跳过 |
| 相同前端命令，本机 Node 25.5.0 | 两个命令退出 0；SkillDetail DOM 为 29/29、0 跳过 |
| 干净依赖，Node 22.19.0 / npm 10.9.3 | 按当前 lockfile `npm ci` 成功，536 包；完整能力中心命令和 `tsc --noEmit --incremental false` 退出 0，SkillDetail DOM 29/29、0 跳过 |
| 完整平台离线验收 | 新建专用测试库、Node 22.19.0，原脚本完成 **3134 项 / 11 失败 / 0 错误 / 0 跳过**，1390.950 秒（23 分 11 秒），退出 1 |
| CI YAML / shell / actionlint | 4 workflow + 1 composite 解析通过，27 run block 与 3 个原脚本的 bash 语法通过；actionlint 通过，仅保留第一轮对原固定 false job 的单一已说明忽略 |
| Git | HEAD 仍为 `160940d8934c300dae5cb1bae6bcc354d6c770da`，分支仍为 `fix/github-ci-green`，暂存区为空；`git diff --check` 通过 |

### 全量验收留下的阻塞

以下未计作通过，也没有删选集、改断言/门限、增加测试重试或修改这些产品路径。

**8 个报告格式失败：** 子进程均退出 0、内部全部通过且零跳过；Python 包装器却只接受 Node 25 的 spec 符号。Node 22 默认 TAP 使用 `#` / `ok`，无法匹配包装器的 `ℹ` / `✔`。这是包装器输入格式问题，不是这些 DOM/合同断言失败。

| Python 包装器 | 子进程实际数字 | 包装器失败位置 |
| --- | --- | --- |
| `test_workflow_form_page_frontend` | 40/40，fail/cancelled/skipped/todo 均 0 | :23，要求字面 `ℹ fail 0` |
| `test_deep_retrieval_post_explain_failure` | 4/4，失败/跳过 0 | :27，要求名称前的 `✔` |
| `test_workflow_cards_runs_frontend`，projection / DOM 两项 | 各 11/11，失败/跳过 0 | :19–20，仅用 `ℹ` 提取计数 |
| `test_workflow_detail_runs_frontend`，input / toast 两项 | 5/5、2/2，失败/跳过 0 | :18，仅用 `ℹ` 提取计数 |
| `test_authoring_walkthrough_ux`，form-model / workflow-input 两项 | 4/4、2/2，失败/跳过 0 | :83，计数识别为 0 |

**其余 3 个实际断言失败：**

1. `test_record_per_object_fanout.py:434 → exercise:341`：取消用例尚未进入取消断言就失败；预期 12 对完成，实际 8，对象 o0 的缺口是 PG `FATAL: sorry, too many clients already`。独立测试库单跑整个 `FanoutEntriesPG` 类 26/26 通过，不能据此声称全套通过。此前复用库运行出现 5 个 fanout 失败，曾怀疑持久状态；最终新建库仍记录同一 PG server 的容量错误，库隔离没有隔离 server 连接数上限。没有关闭主应用连接、调整 PG 容量或重启服务。
2. `test_lexical_generic_term_scoring.py:106`：原 2.5 秒性能门限未达标；热运行三次是 **2.823802 / 2.968208 / 3.030741 秒**，最快仍为 2.823802 秒。其后的行数上限和外部排序断言因前置性能失败而没有执行。没有改门限，也不能把本机结果推断成 GitHub runner 结果。
3. `test_per_check_packet_pg.py:206 → exercise:126`，`failure='cancel'`：`assertIsNotNone` 失败，说明为 `user_stop`。尚未独立确定是否由前面的容量/套件状态影响，不能归因到本轮 storage 修复，也不能宣称已关闭。

**Now：** 两个已授权修复已交付；保持 PARTIAL，下一轮处理报告格式兼容，并在充分隔离的 PG 环境核对上述三个断言后才判全绿。报告格式可显式固定 reporter 或严格识别两种格式，仍须校验正数 tests、pass=tests、fail/cancelled/skipped/todo=0；本轮没有扩改这 5 个包装器。

**Later：** 若容量或性能问题在 GitHub 的独立 PG service 复现，再按失败证据确定最小修复。当前没有授权新增服务、调整主机数据库或改变性能门限。

**Not needed：** 为绿色扩大存储 allowlist、改扫描范围、删 manifest 项或容忍失败/跳过。

manifest 仅在末尾追加“CI 存储接口防漂移回归”一组（73 项），原 143 组的顺序、选择和内容逐项核对完全不变；当前完整选集 144 组 / 3134 项。新增组复用存储、复制登记和发布部署回归；既有 API/快照组自动纳入各新增用例。

验证日志位于 `/tmp/yxdp2-ci-round2/`。干净前端副本按 lockfile 执行 npm ci；最初该副本的路线检查缺 Git 上下文而失败，随后只给只读 route-ledger 提供本 worktree 的 GIT_DIR / GIT_WORK_TREE，使用副本的干净依赖执行全套；没有 Git 写操作。平台首次运行发现 worktree 缺 Agent Runtime 依赖而失败，主动中止；补齐依赖后复用库运行出现 fanout 失败并中止，随后新建库完成原完整脚本。两次中止均不计作完整通过。Agent Runtime 的 package/lock 与隔离安装完全相同，177 个已跟踪 dist 文件与 Node 22 构建产物逐字节相同；未修改 dist。

未打开项目环境文件或 secrets，没有真实模型调用、应用服务重启、主仓修改、Git 写操作或推送。`agent-runtime/node_modules` 是工作区内指向 `/tmp` 同版隔离安装的测试依赖链接，不纳入提交。提交、推送与 GitHub 实跑仍由 Claude 执行。

## 第三轮：Node 22 TAP / Node 25 spec 包装器兼容（closure-only）

结论：**READY（本轮范围）**。第二轮的 8 个报告格式失败已关闭；同类包装器统一严格校验。整体 CI 仍保留第二轮另 3 个实际断言失败的 PARTIAL 状态，本轮没有重新判定或修复它们，没有执行全量平台验收。

### 根因与选择

先用未改的 `test_workflow_form_page_frontend` 在 Node **22.19.0** 复现：Node TAP 子进程 **40/40 通过，fail/cancelled/skipped/todo 均 0**，Python 因要求字面 `ℹ fail 0` 判失败。根因是包装器把 reporter 的显示格式当成测试结果，而非子进程断言失败。

选择 **(b) 共用小函数**，新增 `backend/tests/support/node_test_result.py::assert_node_tests_passed`。理由：单独固定 spec 能解决符号差异，但现有包装器对 cancelled/todo/正数 tests 的校验不一致，部分仅核对名称或退出码；共用函数能一次关闭格式误判并保持统一的全部通过、零跳过要求，无需依赖默认 reporter。没有新增 reporter 环境设置或改变 Node 用例选择。

函数只接受一次完整结果：退出码必须 0，六个计数必须齐全且唯一，tests > 0、pass = tests、fail/cancelled/skipped/todo = 0。计数同时识别 `ℹ` spec 和 `#` TAP；通过名称识别 spec 的 `✔ name (duration)` 与 TAP 的 `ok N - name`，不把 TAP SKIP/TODO 行当通过名称。缺计数、空结果、重复结果、非零退出或不通过的计数均拒绝。

### 全仓搜索与改动

搜索排除环境文件、secrets、依赖目录；核对 Python 测试中 Node/tsx 调用及输出计数/名称解析，找到 **10 个测试模块、11 个 test 方法、13 个实际子进程调用**：

- 第二轮 5 个模块：`test_workflow_form_page_frontend`、`test_deep_retrieval_post_explain_failure`、`test_workflow_cards_runs_frontend`、`test_workflow_detail_runs_frontend`、`test_authoring_walkthrough_ux`。
- 另外 5 个同类模块：`test_authoring_form_frontend`、`test_ability_details`、`test_authoring_annotation_user_facing`、`test_deep_retrieval_tool_deadline_closeout`、`test_middle_retest_defects`。

以上均接入同一函数。保留原 DOM/合同断言、超时、调用路径和用例筛选；post-explain 仍要求原四个通过名称；middle-retest 的三个来源类型改为核对完整通过名称；annotation 仍要求精确 2 项。已显式指定 spec 的 ability-details 保留原调用参数。仅返回码检查或源码静态断言的其他 Python 测试不属于本次格式解析修复；历史 evidence 运行脚本及 Phase 6 实跑容量 CLI 也不属于 Python 测试包装器，未扩改。

新增 `test_node_test_result` **4 项**，在现有 manifest 的共用填写页组追加该模块，使反例在 GitHub 平台验收中持续执行；原选择项和顺序保留，第二轮的 storage 回归组保留。没有更改生产代码、TypeScript、编译产物或 CI 配置。

### 验证与反例

| 检查 | 实际结果 |
| --- | --- |
| 改前 Node 22.19.0 原包装器 | 1 项失败；内部 40/40 通过、零跳过，确认格式误判 |
| 改后 Node 22.19.0 包装器 | **11/11 通过，0 失败/错误/跳过**，40.016 秒；覆盖 13 次 Node/tsx 调用 |
| Node 22.19.0 反例与解析边界 | **4/4 通过，0 失败/错误/跳过**，2.572 秒 |
| 本机 Node 25.5.0 包装器与反例 | **15/15 通过，0 失败/错误/跳过**，30.108 秒；同样覆盖全部 13 次包装器子进程调用 |
| 前端 tsc，Node 22.19.0 / 25.5.0 | 两版 `tsc -p frontend/tsconfig.json --noEmit --incremental false` 均退出 0 |
| Agent Runtime tsc，Node 22.19.0 / 25.5.0 | 两版 `tsc -p agent-runtime/tsconfig.json --noEmit` 均退出 0；未重建 dist |
| Git / 工作区 | HEAD 和分支未变，暂存区为空，`git diff --check` 通过；前两轮无关改动逐文件 hash 保持 |

反例使用临时真实 Node 测试文件，对 **spec 与 TAP 各自**产生一个失败或一个跳过。将真实输出注入全部 11 个包装器方法并收集 unittest 的 failure（含 subTest），确保失败不会被漏记：1 个失败的非零退出必须拒绝；把相同失败结果的退出码强制改为 0 仍拒绝；1 个跳过的真实退出码为 0 也必须拒绝。每个 Node 版本验证 **66 次包装器拒绝**。另验证真实全通过结果及完整名称、缺名称拒绝，并覆盖缺计数、空计数、重复计数、cancelled/todo 非零的拒绝。反例没有通过跳过来“通过”。

本地使用 `/tmp/yxdp2-ci-round3/run_targeted.py` 执行原包装器 test 方法；runner 清理继承环境、设置测试/mock 模式，仅绕过全局数据库/Redis bootstrap，未改包装器、未模拟正向 Node/DOM 执行。所选类不调用数据库，避免为格式验证启动服务或增加主机负载；这不构成全套 PG bootstrap/平台验收的证据。原始日志及 11 项选择清单位于 `/tmp/yxdp2-ci-round3/`：`before-node22.log`、`wrappers-node22.log`、`counterexamples-node22.log`、`wrappers-and-counterexamples-node25.log`、两版前端/Runtime tsc 日志、`labels.txt`。

**Now：** 本轮完成，由 GitHub 实跑现有全量入口。**Later：** 第二轮剩余 3 个实际断言失败按 GitHub 隔离环境证据另行处理。**Not needed：** 全量本机验收、服务重启、修改性能门限、放宽失败/跳过要求、生产功能扩改。

本轮没有打开 `.env` / `.env.*` / secrets，没有模型调用、主仓写入、应用服务重启、SSH、Git 写操作、commit 或 push。一次早期搜索误输出了 test_env 的默认测试连接串源码行，已向用户说明并收窄后续检索；没有打印实际密钥。


## 第四轮：PR #919 GitHub 实跑剩余失败

结论：**READY（本轮修复交付）**。本地原失败与定向回归均已关闭；GitHub 新 run 尚未执行，**不能称 PR 已全绿**。基线为 `85e0b99ef10caf7b764e6013b3e4d6dfc0cbb9d3` / `fix/github-ci-green`。两个 GitHub run 的 headSha 均已核对等于该基线。本节处理 GitHub 已执行的失败，不以本机旧结果推断 CI 全绿。

### 实跑清单与证据

- [capability-center run 38507385606](https://github.com/SepheTT/yxdp2/actions/runs/38507385606)：16 项中 13 通过、3 失败。`gh run view --log-failed` 与完整 log 已读取；`gh run download` 返回无可下载 artifacts，API 也确认该 run 无 artifacts。
- [platform-offline run 38507385663](https://github.com/SepheTT/yxdp2/actions/runs/38507385663)：**3154 项，16 failures、24 errors、2 skips**，测试步骤 2348.956 秒。已下载 `platform-offline-evidence`，包含完整 acceptance log、database-connections 与 nonlocal-attempts 日志。
- 24 errors = 附件类 22 项 + 横表存储 1 项 + script/readme 编译 1 项。16 failures = batch API 1 项 + lexical 性能 14 项（batched 的 12 个 subTest + 单查询 + 大 TOAST）+ OCR 并发 1 项。两项 skip 都来自未随仓库提供的真实病历夹具。
- `cannot join current thread` 是 `ConnectionPool.__del__` 的 unraisable 异常；该处测试随后 `ok`，不属于上面的 24 errors，也不是附件路径错误的原因。

### 逐项根因、改动与 GitHub 预期

| 失败 | 根因与性质 | 本轮最小改动 | GitHub 预期 |
| --- | --- | --- | --- |
| Studio 创建入口元素不存在 | 近期创建流程已进入统一表单，名称改为创建能力/创建流程；旧 e2e 仍找新建 Skill/Workflow，属于预期过期 | 更新两个精确 href 和 accessible name；验证三个主入口、专业模式、无推荐区块 | 原断言按当前产品行为通过 |
| viewer Studio URL | 当前 AuthGuard 留在原 URL 显示无权访问；旧断言要求跳首页，属于预期过期 | 精确验证原 URL、拒绝访问标题/说明、无创建/导入入口，保留不可编辑/运行断言 | 浏览权限与拒绝访问同时通过 |
| agents 兼容路由 query | mock features 缺 `agent_catalog_v1`，registry fail-closed 权限壳阻止服务端兼容跳转 | 补齐该启用场景的 mock flag；原精确 URL/query 断言不变 | 支持的 query 保留，ignored 参数仍移除 |
| BundleAssetTests 22 errors | `TemporaryDirectory(dir='/private/tmp')` 依赖 macOS 目录；Ubuntu 不存在，全部在 setUp 失败 | 使用平台默认临时目录，继续执行原字节/hash/权限/symlink/路径拒绝等断言 | 22 项实际执行，不通过创建 macOS 目录掩盖依赖 |
| 横表 UnboundLocalError + 两项 skip | 真实夹具是 opt-in 私有归档，GitHub 没有；subTest 内 skip 后块外访问未赋值 row | 两项存储测试使用明确合成的原生分列 blocks、完整/截断横表；保留发布、重新校验、物理来源、坐标、coverage、8/0 数量与禁止模型调用；横表断言移入 subTest | 两项均零跳过执行；真实病历 QA 的 opt-in 测试另行保留，不能把合成验证称为真实夹具实跑 |
| script/readme 编译 ERROR | script 使真实 preflight 检查 Docker 镜像，本机有 `skill-runtime:latest`，CI 无；该测试目标是保存原字节，不是执行脚本 | 只在该方法 stub 外部镜像可用性与 backend 选择，保留真正的 policy/bundle/script-reference preflight、PG/Redis/编译/字节校验；严格核对确实调用 image inspect | 不依赖预装 sandbox；二进制/扩展名非法输入仍拒绝 |
| batch continue API 401 | GitHub FastAPI 0.143.0 / Starlette 1.8.0 使用延迟 router，遍历 app.routes 无法找到并覆盖嵌套身份依赖 | 直接覆盖共享 get_current_user；保留 require_role、owner 与 ledger 的真实校验 | 继续/取消 200，原 ledger 与 submit 次数保持 |
| OCR 最大并发 2≠3 | 以 120 ms sleep 观察真实 spawn，请求启动差超过 sleep 时前一请求已完成；混淆启动速度与容量 | 首批三次请求用 Barrier 同步，仍要求最大并发恰为 3、乱序完成、页序与单调进度；其他 retry/cancel/timeout 断言不变 | 稳定观测真实三路请求，少启动一路仍失败 |
| 🔴 **真实生产问题：pool 首次初始化竞态** | 未加锁的 get_pool 能并发创建并覆盖多个 pool；独立改前回归实测 2 个 owner，重复 init 也创建 2 次。丢失 owner 后在 pool worker GC 析构与日志自 join 相符，但未独立复现完全相同的 unraisable 栈 | 初始化和关闭共用 Lock，init 幂等；新增并发唯一 owner、一次关闭、构造失败后无残留回归并接入原 manifest 组 | 避免失去 owner 的池；需 GitHub 全量日志确认析构异常消失 |
| 🔴 **真实生产性能问题：lexical 原门限未达标** | GitHub 热查询 5.151s>2.5s，12 个 batched 4.395–6.932s>4s，大 TOAST 5.523s>4s；执行计划主要耗时在 coarse scan 长文本重复 lower，JIT 对照无收益 | 同一 SQL 内每个源字符串只转小写一次；search_text 与 chunk_text 相同时共用结果，再组合原 match/facet/content 字段；授权/版本/lifecycle、召回、评分、排序、candidate limit 与性能门限保持 | 原门限的本地完整回归通过；预期 CPU 时间下降，GitHub 原生 x86 上是否满足门限仍须实跑，不预报 CI 已绿 |

### 本地验证

| 检查 | 实际结果 |
| --- | --- |
| Debian Linux / Node 22.19.0 / Chromium 145 e2e | **16/16，通过；51.8 秒，零重试**。完整原浏览器选集；截图与日志在隔离证据目录 |
| 第一版 Linux Python 3.11.15，附件/编译/batch/OCR 四模块 | **64/64，通过；139.824 秒，零跳过**；改前精确复现附件 22 errors、batch 401、OCR 并发 2≠3 |
| GitHub 同版 FastAPI 0.143.0 / Starlette 1.8.0，两项存储 + 原 API 失败 | **3/3，通过；27.133 秒，零跳过** |
| pool 原失败复现 | **3 项中 2 失败**：并发创建 2 个 pool、重复 init 创建 2 次；修复后 3/3，通过 |
| pool / content deployment / qualification / text delivery 相关回归 | **44/44，通过；2.701 秒，零跳过**，无自 join 日志；这不能取代全量 CI 的析构验证 |
| 完整 patient_record_facts_storage 模块 | **23/23，通过；36.645 秒，零跳过** |
| lexical 第一次优化全模块 + pool | **16/16，通过；201.122 秒，零跳过** |
| lexical 最终优化全模块，显式新建原生 ARM PG 测试库 | **13/13，通过；241.934 秒，零跳过**；2.5s / 4s 原门限、12 query 的 top12、TOAST、上限/无外部排序、越权/错误版本等全部保留 |
| SQL 等值对照 | 第一次优化 **24 个场景**逐字段比较完整返回行、分数、顺序完全相同（12 query × 两种 facet/ranking 模式）；最终版本在显式新建原生 ARM PG 测试库中也完成 **24/24 等值对照**；每次同时比较原始 SQL 返回行和应用完整 hit 字段/分数/顺序，不重复执行查询来凑通过 |
| 最终 Linux / 原生 ARM PostgreSQL 16.15 / GitHub 同版 FastAPI、Starlette、pool | **69/69，通过；64.444 秒，零跳过**。覆盖四个功能模块、新 pool 回归、两项病历存储原失败；150ms batch deadline 的额外失败也消失，门限不变 |
| Linux 非 root UID/GID 1001、umask 022，附件 22 项 | **22/22，通过；1.616 秒，零跳过**；原生 PG / 非 root Redis / 默认临时目录 |
| frontend tsc，Node 22.19.0 | 退出 0，使用 noEmit / incremental false |
| storage guard / JSON / 语法 / Git diff | 退出 0；manifest 原组与选择逐项保留，只加新回归模块；最终 diff 检查通过；HEAD/分支不变，暂存区为空 |

本地证据目录：`/private/tmp/pr919-round4/`，最终关键日志为 `browser-linux-final.log`、`native-functional-final.log`、`bundle-nonroot.log`、`native-pg-lexical-final.log`、`lexical-equivalence-final.log`、`tsc-final-node22.log`、`storage-guard-final.log`，以及 `evidence-index.json`。浏览器前两次 macOS 尝试分别在 Watchpack/MachPort 启动阶段失败，不计断言验证；首次 Linux 复跑发现本轮新增的专业模式定位同时匹配侧栏和页面，已按真实失败上下文限定到开始新工作区块，最终 16/16 通过。所有 test runner 的重试数保持 0。

验证来源必须分开理解：最初 macOS runner 设置 PG_DSN，却由 test bootstrap 的 TEST_PG_DSN 覆盖，实际使用已有 *_test 数据库；上述 macOS PG 结果不能说成新建 Docker 数据库结果。已纠正最终 runner 为显式 TEST_PG_DSN；不会读取环境文件。Linux 功能验证使用新建容器 PG，与本机应用无关。

Linux PG 的旧镜像为 amd64，在 ARM 主机通过模拟运行。一个较宽复跑为 **69 项 / 1 failure / 0 errors / 0 skips**，新增观测失败是 batch 测试的 150ms child deadline 内第二个合成任务也超时，原 GitHub run 该项通过；没有改其 deadline/断言。模拟环境性能诊断还出现 wall 20.729s / SQL 12.123s，不能作为 GitHub 原生 x86 性能证据。并发开展的模拟性能套件已中止，不计通过；最终改用同版 ARM PostgreSQL 16.15、显式新建 `pr919_round4_test` 数据库后，69/69 全部通过。此前模拟环境的额外失败不被算作绿色证据，也没有针对它改测试或产品。

### 范围与交接

Now：本轮必要修复与原失败验证。Later：由 Claude 提交/推送并重跑上述两个 workflow，尤其核对性能门限和 unraisable 线程异常。Not needed：分片、增加服务/模型政策、真实患者夹具入库/入 Git、性能门限调整、测试 skip/删除、重试掩盖。

所有原 manifest 组、选择项与顺序保留，仅原 CI 存储回归组新增 3 项 pool 生命周期测试；当前可发现 **146 组 / 3157 项**。本轮未执行完整 3157 项验收，不把定向回归当作完整平台验收。没有 Git 写操作、commit/push、主仓写入、应用服务重启、SSH、环境文件/secrets 读取、真实模型调用。测试源副本排除所有环境文件及私有病历夹具；测试环境使用独立临时 PG/Redis，与本机应用端口隔离。GitHub 原始日志/artifacts 仅保存在 `/private/tmp/pr919-*`，没有把原始可能敏感内容写入仓库。

本轮创建的 5 个临时测试容器已全部停止；没有停止或重启用户的既有服务。

## 第 5 轮：取消竞态修复，性能差异待 CI 阶段证据

结论：**NEEDS_DECISION**。取消路径的生产缺陷已确定性复现并修复；性能三个假设已做本地对照，但缺少 GitHub 当次 SQL 计划/阶段耗时，不能确认纯算力不足，也不能声称 PR 已全绿。没有修改 lexical 生产代码、性能门槛、manifest 或最终 CI 配置。

### 目标与基线

- 工作区 `yxdp2-wt-cifix` / `fix/github-ci-green`，HEAD `a423285618e1018e1ac6fa6b1d5a7b6baf8e0c70`。初始仅有未跟踪 `.codex-out/`，保留原样；暂存区保持为空。
- 本轮只处理 run [38519036900](https://github.com/SepheTT/yxdp2/actions/runs/38519036900) 的两类失败：3217 项，12 failures、0 errors、0 skips；其中 lexical 11 个失败计数，取消 1 个。已读脱敏失败日志，并重新获取完整 CI 日志核对服务启动元数据。
- 完成条件：原门槛、召回、候选上限和取消账本约束保留；同版 Python/PG 的 Linux 与本机目标模块通过；无法闭合的 CI 性能因果链交由 Claude 决定下一步，不能自行放宽。

### 性能：已确认/排除的证据

**a. 夹具漏 ANALYZE：排除。** 原文件 `test_lexical_generic_term_scoring.py` 第 46 / 125 行已经分别 ANALYZE 普通临时表与 TOAST 表；计时前执行，且查询使用同一连接。没有新增 ANALYZE 来掩盖已存在的操作。

另在 PG 16.15 / Python 3.11.17 的独立测试库，用原 300×220 行 COPY 夹具做“刚灌完、拦截 ANALYZE”与“执行原 ANALYZE 后”的连续对照，执行真实 `EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON)`：

| 指标 | 刚灌完，未 ANALYZE | ANALYZE 后 |
| --- | --- | --- |
| 三次热查询秒数 | 3.125 / 2.522 / 2.457 | 1.853 / 1.946 / 1.914 |
| Planning / Execution，ms | 1.233 / 2928.504 | 1.352 / 1928.315 |
| scope_titles 估计 / 实际行数 | 1 / 300 | 6600 / 300 |
| scope_titles 顶层节点 | Unique，包含额外排序 | Aggregate |
| scope_titles 临时块 read / written | 574 / 575 | 0 / 0 |
| scored / bounds / evaluated 实际行数 | 各 4320 | 各 4320 |

统计信息确实改变计划和执行，但当前夹具属于右列。EXPLAIN 有计时开销，其 Execution Time 不等于无插桩热查询时间，不能相减来杜撰客户端耗时。

**b. PG 配置：尚未发现能解释 CI 失败的配置根因。** CI 完整服务日志确认 **PostgreSQL 16.15、x86_64、Alpine 15.2.0、locale `en_US.utf8`**；Python traceback 确认为 **3.11.17**。最终 Linux 验收使用同版 PG/Python、原镜像默认 locale；PG 为 ARM 原生，Python 容器为 Debian 13，不能冒充 GitHub 的 Ubuntu 24.04 / 原生 x86 硬件实测。

本地镜像的默认配置为 shared_buffers=128MB、work_mem=4MB、jit=on、jit_above_cost=100000、default_statistics_target=100、max_parallel_workers_per_gather=2；workflow 未传额外 PG 参数。本机原生 PG 的前三项也相同。300 文档计划无 JIT；12 个原查询本地计划总 cost 为 71929.87–77090.67，均低于 JIT 阈值。jit=off 对照没有提速，work_mem=64MB 消除了最终 CTE 的临时块读写但没有证明稳定提速；不据此改 CI。**CI 当次实际 SHOW 值及每个批次的计划仍未记录，不能把本地 cost 当作 CI cost。**

本机应用库 catalog 确认为 `C.UTF-8`。最初混有并行功能负载的 locale 对照看似有较大收益，连续无本轮并行测试负载的重测推翻了该判断：

| 同一 Linux PG / SQL / 数据 / 默认配置 | en_US.utf8 | C.UTF-8（Alpine catalog 显示 collate=C、ctype=C.UTF-8） |
| --- | --- | --- |
| 三次热查询秒数 | 1.933 / 1.885 / 1.994 | 1.832 / 1.789 / 1.806 |
| EXPLAIN Execution，ms | 2148.208 | 1900.939 |
| 总 plan cost | 77090.67 | 77090.67 |

该差异不足以解释 4.330s→<2.5s。已撤销本轮尝试的 `POSTGRES_INITDB_ARGS` 改动，workflow 最终与 HEAD 完全相同；不把未经证实的 locale 调整作为修复交付。

**c. 计时口径：排除连接建立/夹具灌入/首次冷执行。** helper 先执行一次预热，再计三次真实 operation，断言在计时之外；复用 `setUpClass` 连接，每次真实提交 SQL，不缓存结果。正常 helper 行为未改，临时 runner 只包裹 operation 记录相同四次调用的时间。

| 原门槛 | GitHub 原失败热最小值，s | 最终 Linux 原 CI 默认配置，s | 本机原生 PG，s |
| --- | --- | --- | --- |
| 300 文档 <2.5s | 4.330 | 2.349 | 1.500 |
| batched <4s | 9 个失败 query 为 4.112–6.091；另外 3 个没有成功耗时日志 | 12 个 query 各自最小值 1.614–2.657，全部通过 | 12 个 query 为 1.274–1.958，全部通过 |
| 大 TOAST <4s | 4.431 | 1.961 | 1.500 |

同一 300 文档查询的阶段证据如下；节点时间为累计时间，包含依赖，**不能相加**：

| 阶段 | Linux 同 CI 默认配置 EXPLAIN，ms | GitHub 当次 |
| --- | --- | --- |
| Planning | 1.482 | 未采集 |
| scope_titles | 48.157 | 未采集 |
| matched | 1610.058 | 未采集 |
| coarse | 1659.963 | 未采集 |
| scored | 1860.731 | 未采集 |
| bounds | 1874.584 | 未采集 |
| evaluated | 2129.638 | 未采集 |
| Execution | 2148.208 | 未采集；现有 4.330s 是 operation 总时间 |

因此目前只能确认“CI 比本地慢”，**不能证明同计划、同配置、各阶段均匀变慢**。没有把它定性成已确认的 GitHub 算力不足，没有继续优化 SQL，也没有放宽时间门槛。

### 取消：生产缺陷，非测试预期过期

CI 原 traceback 的因果链：父 `check()` 抛 InterruptedError → dispatcher 对在途 packet 调用 `cancel_packets` 并提交 → 迟到响应在 `save_packet_attempt → packet_row` 触发 `packet_attempt_conflict` → stopping drain 的 `future.result()` 用该 RuntimeError 覆盖原取消异常 → 父 packet 报告未走正常封存，最终取消记录的 `output_object_json` 为空。

复现使用真实 Linux PG 和真实线程，在原测试加入 `threading.Event`：模型提交取消标记后等待，只有父 `cancel_packets` 的真实提交完成才放行响应。没有 sleep、随机负载或修改取消预期。修生产前，Python 3.11.17 下原两种 cancel/cancel_retry 子场景均稳定失败，日志出现与 CI 相同的 CAS/drain 链；修复后两种均通过。

最小生产修改：`execute_packet` 的一般异常处理在 rollback 后**先检查父权威状态，再决定是否抛 CAS 冲突**。已取消父运行使迟到 CAS 转回 InterruptedError，父层继续封存报告；仍运行的父运行继续抛原冲突。原 ItemIdentityError / HTTPException 分支及账本 CAS 本身未放宽。

原测试同时核对 12 条取消账本、完整 host_missing 分母、迟到响应未写入 attempts。新增一个测试方法，用单槽和相同 Event 同步，分别执行 stream / sync / worker：先完成并消费第一个 packet，再让第二个响应等到账本取消后返回；三种入口都保留原成功结果字节，父报告 resolved/model_submitted=1、host_missing=11，剩余 11 条为取消，公共封印验证仍由原 exercise 执行。已有跨连接 CAS、取消 latch、输入冻结取消、scope 取消、未知结果恢复测试继续真实执行。

### 最终改动与验收

最终只改三个文件：

1. `backend/app/services/per_check_packet_service.py`：异常后重新核对父状态的顺序。
2. `backend/tests/unit/test_per_check_packet_pg.py`：确定性迟到响应同步及三入口部分完成保留回归。
3. 本报告：仅追加本节。manifest 已选择整个 packet 模块，新方法自动进入原组选集；没有新增/删除选择项。

| 实际执行 | 结果 |
| --- | --- |
| Linux Python 3.11.17 / PG 16.15、en_US.utf8、原 CI 默认配置，两个完整目标模块 | **33/33，281.904s；0 failures/errors/skips**；全部原时间门槛、top12、候选上限、禁止磁盘排序等断言保留 |
| macOS Python 3.11.14 / 原生 PG 16.14、C.UTF-8，两个完整目标模块 | **33/33，222.058s；0 failures/errors/skips** |
| Linux 同版 Python/PG，完整 packet 模块及相关回归 | **135/135，49.411s；0 failures/errors/skips**；覆盖全部 13 个 per_check_packet 模块、general_run_lifecycle、heartbeat_skip_locked、per_object_scope_fanout_pg |
| 确定性竞态改前 / 改后，Python 3.11.17 | 1 方法的两个子场景均失败 / **全部通过**，分别 3.539s / 3.305s |
| 初次 C locale Linux 诊断选集 | 32/32，228.105s；当时尚未加载新增方法，不把该结果冒充最终原 CI 配置验收 |
| 静态检查 | Python AST、workflow YAML、actionlint 1.7.12、git diff --check 通过；最终无 workflow diff，HEAD/暂存区未变 |

临时证据目录 `/private/tmp/pr919-round5/`：`targets-linux-ci-default-final.log`、`targets-mac-final.log`、`packet-related-linux-final.log`、`packet-race-before-py31117.log`、`packet-race-after-py31117.log`、`profile-stats-isolated.log`、`profile-linux-en-us-isolated.log`、`profile-linux-c-isolated.log`、`plan-matrix.log` 及相应完整 plan JSON。`profile.py` / `plan_matrix.py` 和隔离 runner 保留在该目录，供复核；早期混负载日志不作为 locale 根因证据。未执行完整平台 3217+ 选集，没有启动浏览器或调用真实模型。

### Claude 需要决定的点

**Now：** 提交/推送已验证的取消修复与回归；决定下一次 CI 是否临时采集同一 300 文档、batched、大 TOAST 查询的 `EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON)`、实际 PG 配置、warm/SQL/client 分段时间和 CPU 基准。当前日志没有这些数据，不能完成“纯算力”的判定。

**条件满足后的方案：** 若 CI 与本地计划/配置相同且阶段均匀变慢，由 Claude 选择按实测机器基准换算**仅 CI 的绝对性能门槛**，本机原门槛保持不变；或在固定性能机器上保留原门槛。不能直接拿一项 4.330/2.349 的比值当校准系数；召回、安全、候选上限、排序和取消断言均不能随机器放宽。

**Not needed：** 当前不改 lexical SQL、ANALYZE 夹具、JIT/work_mem/locale 配置，不增加 skip、重试或大规模 benchmark。GitHub 再跑前不能宣称 CI 全绿。

没有 Git 写操作、commit/push/merge、SSH/SCP、应用服务启停、主仓写入、环境文件/secrets 读取或模型调用。早期一次 workflow 输出误带默认测试连接串和口令，已在对话说明并纠正，此后输出先脱敏；不把该错误描述成“全程无敏感配置输出”。本轮测试容器在验收后停止，保持初始服务状态。
