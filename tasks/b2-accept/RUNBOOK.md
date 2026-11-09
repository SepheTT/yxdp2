# B2 隔离验收环境

本目录只含环境脚本、批准配置副本和脱敏证据。患者来源、账号、连接串、加密密钥和原始回执均在 `.private/` 或 `~/.yxdp2/b2-accept/`，父目录 0700，凭据文件 0600；`.private/` 已由本目录 `.gitignore` 忽略。不要 `cat` 账号或环境文件到共享日志。

E1 环境准备、E2 取证历史与 E3 前置闭环均在本目录；当前进度见 [REPORT-E3.md](REPORT-E3.md)，E2 历史见 [REPORT-E2.md](REPORT-E2.md)。真实模型调用、能力代审和普通成员 J2 闭环由 Claude 后续执行，共用本轮 300 万额度。E1_READY 或 J2_CONFIG_READY 均不代表 J2 能力验收通过。

## 固定边界

| 项目 | 隔离值 |
|---|---|
| PostgreSQL | 同一 127.0.0.1:5432 实例；库和受限 owner 均为 `yxdp2_b2_accept` |
| 后端 | `http://127.0.0.1:8111`，完整 FastAPI，无 reload，无 mock |
| 前端 | `http://127.0.0.1:3111`；客户端 API、服务端 API 和 rewrite 均显式指向 8111 |
| Redis | 独立进程，127.0.0.1:6391，DB 0；不使用正式 6379 |
| 业务文件 | `~/.yxdp2/b2-accept/storage/`，含 uploads、parsed、reports 和 HIS 快照 |
| 外部产物 / 技能资产 / staged | 同一隔离根目录下的 `external/`、`skill-assets/`、`staged/` |
| 前端源码副本 / dist | `~/.yxdp2/b2-accept/frontend/` / `.next-dev-3111/` |
| 日志 / PID / 运行指纹 | 同一隔离根目录的 `logs/`、`pids/`、`runtime-identity.json` |
| Qdrant | 本轮关闭，URL 指向不可用的本机端口 1；保留私有 collection 名 `yxdp2_b2_accept_chunks`，没有创建或访问业务 collection |
| worker | 仅 snapshot-only ARQ：生产 `dispatch_snapshots` / `run_snapshot_sync`，并发 1 |

不运行正式的 `start-local-stack.sh`，因为本任务明确要求另一组端口、数据库和目录。不要启动通用 review、KB、facts、定时、聊天 Node 或 sandbox worker；不访问 OCR。不触碰 8000/3000/8400/3100 等既有服务。

启动器清空继承的应用环境，仅读取 `.private/env.json`，禁止产品配置再次加载仓库 `.env`。只复用主仓 Python 虚拟环境和 node_modules，不安装或修改共享依赖。前端复制 12 MiB 左右的 src 与静态文件后直接运行 Next，避免产品启动包装器删除 `.next` 和 Next 自动改写工作区 tsconfig。

`runtime.py` 仅禁用沙箱 janitor 及两个启动补齐入口（registry 环境型号同步、创建助手路由补齐）；同时将 `DOCKER_HOST` 指向隔离目录中不存在的 socket。实际运行的路由解析、能力门、引用验证和模型运输均未替换。其余启动清理只操作隔离库和隔离目录。

默认启动 `LLM_ENABLED=false`、`LLM_MOCK_MODE=false`，并用进程内网络 guard 拒绝除本机 PostgreSQL/隔离 Redis 之外的出站 socket；没有模型替身或伪造输出。HIS worker 在同一受控进程内调用生产确定性解析 owner，避免子进程丢失隔离环境。

## 首次创建 / 从零重建

以下从工作区根目录执行。Python 固定路径是只读复用的已有依赖。

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-int
TASK_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python

"$TASK_PY" tasks/b2-accept/manage.py init
"$TASK_PY" tasks/b2-accept/manage.py schema
"$TASK_PY" tasks/b2-accept/manage.py registry-seed
"$TASK_PY" tasks/b2-accept/manage.py start
"$TASK_PY" tasks/b2-accept/seed.py
"$TASK_PY" tasks/b2-accept/copy_reference.py
"$TASK_PY" tasks/b2-accept/e4_reference_seed.py --apply
"$TASK_PY" tasks/b2-accept/verify.py
"$TASK_PY" tasks/b2-accept/apply_model_config.py
```

`init` 拒绝覆盖现有库、角色或凭据。管理 DDL 连接 `postgres` 维护库；来源连接强制 `default_transaction_read_only=on`，查询使用 `REPEATABLE READ READ ONLY` 并 rollback。只提取 MC01674、MC03463 的 `mda_medcase_info/data` 和精确依据行，不克隆业务库，不复制真实用户、会话或口令。

`seed.py` 在隔离库创建普通成员，由该成员通过真实 HTTP HIS read、快照 worker、identity-candidates 和 identity-confirmation API 重建版本及身份；成员是病历 owner，具有产品实际的读取权限。账号文件 `.private/accounts.json`；来源及版本映射 `.private/seed-receipts.json`。

`copy_reference.py` 只复制 PPI 指导原则文档的当前精确版本、PDF、IR、结构、检索投影和分块，复制文件后逐字节核 hash，再用生产 `load_document_ir` 和成员可读 owner 验证。保留文档/parse/projection ID 与内容 hash；所有路径改至隔离 storage。历史入库任务和图谱不复制，其任务指针清空；不是重新入库或重新调用模型。检验样本已有每测次原始值、单位及参考范围；本轮不另造临床规则资料。

向量查询没有启用、没有验收。后续若实际稿件需要向量检索，应先建立私有 collection 并复制/构建精确依赖；不得临时改用业务 collection。若选用其他依据资料，也须先做精确依赖和成员 ACL 核验。

## 启动 / 停止 / 重启

```sh
# 默认 E1 零模型模式。端口占用时拒绝覆盖已有监听。
"$TASK_PY" tasks/b2-accept/manage.py start

# 只停止持有隔离日志且 cwd 匹配的本轮进程；保留数据库和文件。
"$TASK_PY" tasks/b2-accept/manage.py stop

# 确认仅这三个端口已释放后重启；不操作其他服务。
lsof -nP -iTCP:8111 -iTCP:3111 -iTCP:6391 -sTCP:LISTEN
"$TASK_PY" tasks/b2-accept/manage.py start
"$TASK_PY" tasks/b2-accept/verify.py
```

当前 Codex 管理沙箱对部分已启动进程发送 TERM 返回 `Operation not permitted`。`stop` 会报失败，不宣称停止成功、不自动升级权限或强杀。遇到此限制，在本机普通终端运行同一停止命令；停止完成后再执行 start。本轮因此未完成最终重启，实际状态见 REPORT-E1.md。

日志追加保存，PID 文件只是线索。以 `lsof` 实际监听者、cwd 和 `verify.py` 对照 `pg_stat_activity.client_port` 的结果为准。Next 的 worker PID可能因配置热更新改变，不能把启动 parent PID当作实际 listener。

`start` 会重新复制前端源码，并记录应用源文件、依赖文件、HEAD 与最小环境的 SHA-256。sol A/C 改完代码后必须停止并重启本环境，重新取证；旧进程的 cwd 或旧 HEAD 不能证明已加载新代码。

## 健康检查与隔离证明

```sh
"$TASK_PY" tasks/b2-accept/verify.py
curl --fail --silent http://127.0.0.1:8111/health
curl --silent --output /dev/null --write-out '%{http_code}\n' http://127.0.0.1:3111/login
lsof -nP -iTCP:8111 -iTCP:3111 -iTCP:6391 -sTCP:LISTEN
git check-ignore tasks/b2-accept/.private/accounts.json
```

`verify.py --phase e1` 检查写配置前的隔离状态（容量 NULL、路由空、调用与运行均为零），输出 `evidence.json` / E1_READY。`verify.py --phase j2` 检查配置后的隔离状态，严格比对本目录 final JSON、唯一 35B 型号和精确病历技能路由，输出 `evidence-j2-config.json` / J2_CONFIG_READY；不再要求容量为空，也不清零已有用量。默认期望后端禁用模型；Claude 真实执行阶段才用 `--expect-models enabled` 核对实际进程模式。异常只输出类型和私有错误文件位置。

核验内容：真实 admin/member 登录和 member 访问 admin API 的 403；完整 bridge 路由；前端实际 rewrite 登录和编译客户端的 8111 常量；独立 Redis；快照及 IR hash、身份和成员 ACL；普通受限角色没有业务库 HIS 读取/注册表更新权；实际后端 TCP 连接对应的数据库与角色；所有文件路径、仅回环监听、关闭 janitor、审计调用 0、技能运行 0，以及日志无本轮凭据。

详细回执在 `.private/verification.json`，源码/依赖启动清单在 `~/.yxdp2/b2-accept/runtime-source-manifest.json`。不要输出 `.private/env.json`、accounts.json 或带口令 PG_DSN。

## 管理员配置（E1 交付时未 apply；Claude 已在 E2 前完成）

先等待 sol A 修复完成、确认最新代码已被隔离实例加载，并独立核对重启/其他病历解析入口不再覆盖显式获准路由。不得把本启动器禁用的两项启动补齐入口，当作产品路由修复通过的证据。

```sh
# GET 当前 config_version、精确型号、NULL 容量；只校验本目录 final PATCH，不写。
"$TASK_PY" tasks/b2-accept/apply_model_config.py

# 仅 Claude 在审核完 sol A 回执后执行；不是本轮 sol D 操作。
"$TASK_PY" tasks/b2-accept/apply_model_config.py --apply \
  --route-fix-receipt /absolute/path/to/claude-reviewed-sol-a-receipt.md
```

脚本使用 `.private/accounts.json` 中管理员的真实登录 token，只存在内存中。API 地址固定为 8111，不能传入正式实例地址。按现有本机管理员 API 合同附 `X-Forwarded-Proto: https`；这只是回环开发头，不声称启用了 TLS，`AUTH_DEBUG_MODE` 始终 false。

顺序：GET registry 取最新 `global_config_version` → 用 `If-Match` PATCH 35B，body 取 `approval-patch-final.json` → GET 检查容量和新版本 → 用新 `If-Match` PUT 唯一 `patient_record_skill_run/chat` 路由 → GET 校验精确型号/容量/路由/版本。原值、每步回执和审核文件 hash 保存在 `.private/model-config-apply.json`。任何 412、部分失败、版本变化都停下核实，禁止盲目重发。

本地 final JSON 与旧工作区原件逐字节相同，SHA-256 `2a103d5a475c7d8055cf37eefc25978dcb8a2c281422fce24092e67a9f7194be`。它含工程输出预留，不是已验证网关物理输出硬界；不据此提前调用模型或宣布预算足够。

管理员写配置后，使用 `verify.py --phase j2`；E1 的“容量为空/路由为空”断言仍保留，不能为通过旧阶段而清空配置。E2 现场读回 config_version=6，唯一 35B 容量与路由均等于获准值。

进入真实调用前，Claude 仍须核准材料/配置/能力门与总计 300 万的余额，再执行：

```sh
"$TASK_PY" tasks/b2-accept/manage.py stop
"$TASK_PY" tasks/b2-accept/manage.py start --allow-models
```

这只解除 E1 网络/LLM 禁令，不批准任何能力、不填 passed，也不自动发起模型请求。仍保留禁用 janitor、私有 DB/Redis/目录、显式模型配置和正式服务隔离。管理员取证、Claude 代审、普通成员最终验收分别取证；两份独立 preview 共用会话 300 万额度，不能借新 run 清零。

浏览器入口：`http://127.0.0.1:3111/login?next=/skill-studio/create`；普通成员查看病历用 `/patient-records`。账号文件 `.private/accounts.json`，私有种子版本映射 `.private/seed-receipts.json`。不要把 admin 成功当作 member 通过。

## E4：原始范围种子已恢复，停在试跑前

**当前 E4_READY：PPI 已保存未发布，生产冻结单次上限 1,000,000，0 + 1,000,000 ≤ 3,000,000；没有试跑。** [REPORT-E4.md](REPORT-E4.md) 是当前回执；E1/E2/E3 报告和证据保留为历史。E3 所要求的“新增产品共享迁移入口”已由本轮 Claude 裁定替换为环境种子修正，不修改产品权限。

业务库精确原始范围是 **file.visibility_scope=system；KB visibility_scope=user / kb_tier=personal；两者 owner 均为管理员；folder/department 均为空**。`e4_reference_seed.py --apply` 已原位恢复，并将原管理员 principal 映射到隔离管理员；doc/file/parse/projection 身份、全部内容 hash 不变，没有新种替代文档。只在隔离库修改 file 的 owner/uploaded_by/visibility_scope 和 KB owner。不要重复 init/schema/seed/copy_reference/apply-model-config。

管理员、成员的生产 `bindable_file_where` 和 `_resolve_resources` 都为 true；**KB resolver 的成员可读性为 false，与业务库原始 personal 层级一致**。不能把“文件可绑定”当成“成员可检索 KB”；成员完整 PPI 终验仍需另行核对该前提，不得为通过验收擅自提升 KB 范围。`verify.py` 读取 E4 source-scope 回执，严格校验原始范围和两种角色的实际 ACL，不再断言所有依据必须 member-readable。

本轮复用 E3 revision 23 的有效十题 checkpoint，经真实管理员 API 重走五块选择、source-only preview、prepare → generate；没有重走旧 `/complete`。PPI version `ad6e3525-db13-4fc4-8a15-b93df74f7ebd`，检验 version `3359b842-24ee-4ad9-a5f6-1cd090fd4ba9` 未改变，均未发布。状态沿用 `.private/admin-evidence/{domain}/state.json`；E4 前备份在 `.private/e4-before/`。新证据写 `e4-evidence/`，不覆盖 E3。

### 当前零模型复核命令

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-int
TASK_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python

# 只读重新查业务原始范围及隔离资料；不开模型、不改种子。
"$TASK_PY" tasks/b2-accept/e4_reference_seed.py
"$TASK_PY" tasks/b2-accept/verify.py --phase j2
"$TASK_PY" tasks/b2-accept/test_admin_evidence.py -v

# 仅需要再次核对现有 PPI 作者稿时；沿用有效 checkpoint，保存仍未发布。
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain medication \
  --evidence-dir tasks/b2-accept/e4-evidence
```

`e4_reference_seed.py` 默认只读；`--apply` 是本轮已完成的环境修正命令。其写连接固定为受限隔离角色/库，业务连接从建立起强制 READ ONLY；只允许精确两行 scope 字段，事务内外校验生产 load_document_ir、11 个文件和 17 个非 scope 表。原始范围发生变化时应重新判断，不把它当通用共享迁移工具。`e3_reference_probe.py` 保留历史，不再使用它将“两个角色均 KB 可读”作为 E4 门。

### Claude 后续真实执行（本轮未执行）

sol A 正在改产品源码；E4 结束时 `backend/app/services/authoring_form_service.py` 与当前进程启动清单存在差异。**本轮按要求没有停止或重启隔离栈。** Claude 须等 sol A 完成并审核、在后续获准的阶段加载新代码，先恢复/保持零模型完成上面的复核，再核对运行源码身份：

```sh
"$TASK_PY" -c 'import sys; sys.path.insert(0,"tasks/b2-accept"); from common import install_env; install_env(); from admin_evidence import assert_runtime_identity; assert_runtime_identity()'
```

这一步当前会因源码漂移拒绝；不得把 E4 的真实旧进程 API 成功当作 sol A 新代码已部署的证据。运行清单一致、资料和版本复核通过、模型调用已另行获准后，Claude 才执行以下启用步骤；不要在本轮运行：

```sh
"$TASK_PY" tasks/b2-accept/manage.py stop
"$TASK_PY" tasks/b2-accept/manage.py start --allow-models
"$TASK_PY" tasks/b2-accept/verify.py --phase j2 --expect-models enabled

# 先 PPI，仅一次 execute；之后只对相同运行 collect。
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain medication --execute \
  --evidence-dir tasks/b2-accept/e4-evidence
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain medication --collect \
  --evidence-dir tasks/b2-accept/e4-evidence

# 仅 PPI full_success=true、终态、费用结清后，才继续检验。
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain laboratory --execute \
  --evidence-dir tasks/b2-accept/e4-evidence
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain laboratory --collect \
  --evidence-dir tasks/b2-accept/e4-evidence
```

每次启动前重新 freeze 和扫描全隔离库：known + unknown + inflight + 本次冻结 total_token_limit ≤ 3,000,000。祖先 attempt 去重、历史调用和实际超预占完整计费；缺失用量、活动运行、配置漂移继续阻断。单次上限不保证完整完成；cap-hit partial 保留实际结果，full_success=false，不开下一域。叙述 plan 不是实际交付/封签。

有 launch intent / run_id 后遇失败、断流或未知费用，不重发 execute；取消既有运行、等终态、collect 结算。两类管理员真实完整成功后，才能用下列清单检查进入独立代审；当前清单缺少真实运行证据是预期结果，不能填 passed 或登记批准：

```sh
"$TASK_PY" tasks/b2-runtime/offline/prepare_c_acceptance.py \
  --output-dir tasks/b2-int/e4-c-check \
  --evidence tasks/b2-accept/e4-evidence/admin-evidence.json
```

管理员取证、独立代审和成员终验继续扣同一 300 万。成员阶段还须解决/确认上文原始 KB personal 可读性限制。完成或失败后，先保留终态核算证据，再由后续执行者恢复零模型：

```sh
"$TASK_PY" tasks/b2-accept/manage.py stop
"$TASK_PY" tasks/b2-accept/manage.py start
"$TASK_PY" tasks/b2-accept/verify.py --phase j2
```

## 销毁（破坏性；仅在明确决定丢弃隔离数据时执行）

```sh
"$TASK_PY" tasks/b2-accept/manage.py stop
lsof -nP -iTCP:8111 -iTCP:3111 -iTCP:6391 -sTCP:LISTEN
"$TASK_PY" tasks/b2-accept/manage.py destroy
```

`destroy` 要求三个端口全部空闲、ownership 回执匹配且隔离根目录不是 symlink；只 DROP `yxdp2_b2_accept` 库/角色，并删除精确的 `~/.yxdp2/b2-accept/` 和本目录 `.private/`。存在数据库连接时 DROP 失败，不自动终止其他连接。不执行正式库 DROP、不删正式 storage、不碰 Docker/Colima。销毁后按首次创建顺序重建；保留的脚本/脱敏报告不删除。
