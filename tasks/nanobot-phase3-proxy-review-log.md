# Phase 3 HMAC Proxy — Codex Review 修复记录

> 从 `nanobot-phase3-proxy-plan-v3.md` 分离。本文件仅记录评审历史，**唯一生效方案**见主文档。

**Round 1（9 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 1 | P0 | backend 缺少 nanobot 配置卷挂载，CRUD 不可用 | compose backend 新增 `./infra/nanobot/config:/app/nanobot_config` + `NANOBOT_CONFIG_DIR` 环境变量 |
| 2 | P0 | 前后端响应协议不一致（裸 dict vs ApiEnvelope） | nanobot_admin.py + nanobot_config.py 成功用 `ok()`、失败用 `fail()` 包装（`app.schemas.common`） |
| 3 | P0 | hmac-proxy 无端口映射，验证 curl 不可达 | compose hmac-proxy 新增 `ports: ["9000:9000"]` |
| 4 | P1 | `TOOL_TO_SKILL` 含 `list_skills`（不在 GLOBAL_WHITELIST） | 移除 `list_skills` 条目，注释说明仅映射 GLOBAL_WHITELIST 6 个工具 |
| 5 | P1 | proxy 无超时/异常处理 | 提取 `_forward()` 辅助函数，`ClientTimeout(total=30)`，异常返回 JSON-RPC error |
| 6 | P1 | `_atomic_write` fd 处理 bug（`os.get_inheritable` 误用） | 改为 `closed` 布尔标记，保证 fd 不泄漏 |
| 7 | P1 | `update_env_var` 无输入验证 | 新增 key 格式校验（字母/数字/下划线）+ value 禁换行 |
| 8 | P1 | gateway 绑定只 INSERT 不修复 stale 记录 | 改为 UPSERT：存在但 role/is_active 不对时 UPDATE |
| 9 | P2 | 计划未覆盖 SSE→IM 推送 + IM_REPORT_STRICT_MODE | Context 节明确标注 Phase 3.5 延后交付 |

**Round 2（5 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 10 | P1 | 错误响应仍用 HTTPException（detail 对象），前端报 `[object Object]` | 全部改为 `JSONResponse(content=fail(msg, code))`，匹配前端 `payload.error.message` 解析路径 |
| 11 | P1 | proxy 对非 dict JSON 体（如 `[]`）调 `.get()` 会 500 | 新增 `isinstance(rpc, dict)` / `isinstance(params, dict)` 防御，不合法返回 JSON-RPC error |
| 12 | P1 | proxy 上游异常丢失 `rpc.id` + 泄露异常类名 | `_forward` 接收 `rpc_id` 参数回写；消息固定为 `"upstream unavailable"` |
| 13 | P2 | `mcp-servers.yaml` 有读无写，文档称"CRUD" | 明确为只读展示（基础设施配置，正常运维无需修改） |
| 14 | P2 | `isalnum()` 放行中文等非 ASCII 字符作 env key | 改为正则 `^[A-Za-z_][A-Za-z0-9_]*$` |

**Round 3（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 15 | P1 | nanobot_admin.py 改 ok()/fail() 后既有单测断言会红 | 补充 `test_nanobot_admin_api.py` 断言迁移说明（`detail.error_code` → `error.code`） |
| 16 | P1 | proxy 新增防御逻辑（类型检查、rpc_id、固定消息）无测试覆盖 | 测试计划从 4 项扩展到 8 项，新增数组 body、非 dict params、非 dict arguments、上游异常 |
| 17 | P2 | 文档口径不一致（"配置 CRUD" vs 只读、"ok() 包装" vs ok()/fail()） | Context 改为"读取与部分更新"；修复记录 #2 改为"成功 ok()、失败 fail()" |

**Round 4（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 18 | P1 | 验证命令漏跑 `test_nanobot_admin_api`（断言迁移后的关键测试） | 验证命令新增 `tests.unit.test_nanobot_admin_api` |
| 19 | P2 | "所有错误都用 fail()" 不准确，403 仍是 FastAPI 默认体 | 补充例外说明：`require_admin` 的 403 走 FastAPI 默认路径，前端通过 `detail` 回退解析 |
| 20 | P2 | 文件清单"新建 11 个"含 2 个更新文件 | 拆分为"新建 9 个" + "更新 2 个" |

**Round 5（4 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 21 | P1 | 缺少回滚步骤 | 新增"回滚步骤"小节（改 URL → 重启 nanobot → 停 proxy → 验证） |
| 22 | P2 | 实现顺序 Step 9 未提及 admin 测试迁移 | Step 9 补充"迁移 test_nanobot_admin_api.py 断言" |
| 23 | P2 | 文件清单 API 职责描述不准确 | 改为"GET config, PUT env, PUT agent, POST reload" |
| 24 | P2 | `-32600` invalid params 返回 HTTP 502 语义偏差 | `_jsonrpc_error` 增加 `http_status` 参数，invalid params 返回 400 |

**Round 6（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 25 | P1 | 回滚方案建议 `FEATURE_MCP=false`，实际会卸载整个 /mcp 端点 | 重写为 3 级回滚策略（A: 修复重启 proxy → B: 回退 proxy 版本 → C: 降级只读探活）；明确标注 `FEATURE_MCP=false` 不可用作回滚 |
| 26 | P2 | "一键回退"标题与后文约束冲突 | 改标题为"回滚策略"，方案 C 明确标注"非功能等价回退，仅用于紧急排障" |
| 27 | P2 | 文件清单 API 职责描述不一致（Codex 评审旧快照） | R5 已修复，当前 v3 第 47 行已是正确描述 |

**Round 7（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 28 | P1 | 方案 B 用 `git checkout` 回退单文件，不适合部署环境 | 改为镜像 tag 回退（开发环境 docker tag + 生产环境 registry tag） |
| 29 | P2 | 方案 A "业务零中断"不准确 | 改为"最小中断 ~2-5s"，说明容器替换窗口 |
| 30 | P2 | 验证步骤缺负例覆盖 | 补两条：非法 env key → 400 fail envelope；proxy 非 dict params → 400 JSON-RPC error |

**Round 8（2 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 31 | P1 | 生产回滚路径不完整，build vs image:tag 未明确 | compose 定义处补注释 + 生产部署要求说明；回滚方案 B 简化为 tag 切换 |
| 32 | P2 | "上线前打 tag"未纳入强制检查 | 验证方式新增第 0 步：构建 + `docker tag :pre-deploy`，标注不可跳过 |

**Round 9（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 33 | P1 | pre-deploy tag 打在新构建镜像上，回滚无效 | 调换顺序：先 `docker tag :pre-deploy` 保存旧镜像，再 `docker-compose build` 构建新版 |
| 34 | P2 | 验证步骤编号 4→6 不连续 | 重编号为 0-8 连续 |
| 35 | P2 | "生产必须 image:tag" 与 "Phase 4 交付项" 口径冲突 | 拆分为：Phase 3 交付范围（build）+ Phase 4 范围（image:tag + registry + CI） |

**Round 10（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 36 | P1 | pre-deploy `\|\| true` 静默失败，回滚 B 不可用 | 改为 `docker image inspect` 先探测镜像存在，有则 tag，无则打印 WARN（首次部署场景） |
| 37 | P2 | 镜像名 `yxdp2-hmac-proxy` 硬编码，实际可能因 compose project name 不同 | compose hmac-proxy 服务加 `image: yxdp2-hmac-proxy:latest` 显式固定镜像名 |
| 38 | P2 | 回滚 B `docker-compose up -d` 可能触发 rebuild | 回滚 B 命令统一加 `--no-build` |

**Round 11（1 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 39 | P1 | `inspect && tag \|\| echo WARN` 是 fail-open：inspect 成功但 tag 失败时走 WARN 继续，无有效 pre-deploy 快照 | 改为显式 if/else：镜像存在则 tag（失败 exit 1 中止）；镜像不存在则 WARN 继续（首次部署） |

**Round 12（2 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 40 | P1 | 回滚 B `docker tag pre-deploy latest` 失败后 `up -d` 仍继续，可能拉起坏镜像 | tag 失败则 `exit 1` 中止，前提说明补充"不存在则中止，提示走 A/C" |
| 41 | P2 | "首次部署才允许无 pre-deploy"无法区分真首次 vs 镜像被清理 | 引入 marker 文件方案（后续 R13–R17 证明此方案引入过多复杂度，最终在 R17 砍掉） |

**Round 13（2 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 42 | P1 | marker 写在仓库根目录，污染工作区 | **误判**移到 `.claude/`（`.claude/` 实际不在 .gitignore）；R14 #44 更正 |
| 43 | P2 | 预检/回滚硬编码 `:latest`，Phase 4 切版本化 tag 需再改 | 引入 `HMAC_PROXY_TAG` 参数化 |

**Round 14（2 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 44 | P1 | `.claude/` 不在 .gitignore，marker 仍污染 | marker 移到 `infra/hmac-proxy/.deployed` + .gitignore |
| 45 | P2 | `HMAC_PROXY_TAG` 与 `HMAC_PROXY_VERSION` 并存 | 全文统一为 `HMAC_PROXY_TAG` |

**Round 15（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 46 | P1 | .gitignore 未实际追加 marker | 验证第 0 步新增 grep 前置检查 |
| 47 | P2 | 文件计数 7→8 不匹配 | 改为 8 个 |
| 48 | P2 | R13 #42 记录与事实矛盾 | 追加"误判"标注 |

**Round 16（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 49 | P1 | .gitignore 无 marker 条目，Step 0 卡住 | Step 0 注释明确依赖 Step 2 |
| 50 | P2 | `grep -q` 中 `.` 当正则通配 | 改为 `grep -Fxq` |
| 51 | P2 | 开发回滚 B 用 `HMAC_PROXY_TAG`，与 compose `latest` 不一致 | 开发环境硬编码 `latest` |

**Round 17（2 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 52 | P1 | marker 方案引入 .gitignore 依赖导致连锁问题 | **砍掉 marker 方案**，回归简洁逻辑 |
| 53 | P2 | Step 0 用 `HMAC_PROXY_TAG` 与"开发固定 latest"冲突 | Step 0 硬编码 `latest` |

**Round 18（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 54 | P1 | Step 0 只操作 `:latest`，生产回滚口径不闭环 | Step 0 限定为 Phase 3 开发环境专用；生产回滚明确标注 Phase 4 范围 |
| 55 | P2 | 快照按 tag 而非运行容器 image ID，存在错快照风险 | 改为 `docker-compose ps -q` 取容器 ID → `docker inspect` 取 image ID → `docker tag` |
| 56 | P2 | 修复日志与实施方案混在同一文件，已废弃描述易误导 | 修复记录分离到 `nanobot-phase3-proxy-review-log.md`，主文档只保留生效方案 |

**Round 19（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 57 | P1 | `MCP_HMAC_SECRET` 缺失时 compose 替换为空字符串，proxy 启动成功但签名全部无效 | compose 改为 `${MCP_HMAC_SECRET:?required}`；proxy.py 启动时校验 SECRET 非空，空则 `SystemExit` |
| 58 | P1 | `.env` 脱敏仅 4 个固定 key，`FEISHU_VERIFICATION_TOKEN` 等敏感项会明文泄露 | 改为模式脱敏：正则匹配 `KEY\|SECRET\|TOKEN\|PASSWORD\|CREDENTIAL`（大小写不敏感）+ 白名单放行机制 |
| 59 | P2 | 快照脚本只检查运行容器，容器 stopped 但镜像存在时误判为 first deploy | CID 为空时回退检查 `yxdp2-hmac-proxy:latest` 镜像，有则按 tag 打快照 |

**Round 20（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 60 | P1 | bootstrap UPSERT 是 SELECT+INSERT 两步，并发启动触发唯一约束冲突 | 改为 `INSERT ... ON CONFLICT (im_platform, im_user_id) DO UPDATE SET`，单条 SQL 原子操作 |
| 61 | P2 | 前端 Sidebar 直接追加"IM 助手"，但后端路由在 `feature_mcp` gate 下（默认 false），404 空白页 | 页面 `useEffect` 捕获 404 降级显示"MCP 功能未启用"提示，菜单项始终可见但降级处理 |
| 62 | P2 | `_atomic_write` 用 `os.write(fd, ...)` 单次调用，存在部分写入风险 | 改为 `os.fdopen` + 高层 `f.write()` + `f.flush()` + `os.fsync()`，保证写满并持久化 |

**Round 21（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 63 | P1 | 降级方案依赖区分 404 vs 403，但 `requestJson()` 只抛 `Error(message)` 不暴露 status | 改为不区分 status：catch 统一降级，显示 Alert + `e.message` 原始错误；明确标注"不依赖 HTTP status code" |
| 64 | P2 | Step 11 标题"条件追加"与代码注释"始终可见"矛盾 | 统一为"无条件追加"，降级逻辑在页面内处理 |
| 65 | P2 | 模式脱敏规则无测试约束 | 测试清单从 1 项扩展为 4 组：SECRET 命中、TOKEN 命中（大小写）、非敏感明文放行、白名单放行 |

**Round 22（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 66 | P1 | UPSERT 依赖唯一约束，但未处理历史重复行导致 ALTER TABLE 失败 | 新增 Step 4a：UPSERT 前先用 `DELETE ... NOT IN (DISTINCT ON ...)` 清理重复行 |
| 67 | P2 | 降级提示固定引导"确认 FEATURE_MCP=true"，403/网络错误时误导 | 改为仅透传 `e.message` 原始错误，不附加引导文案 |
| 68 | P2 | UPSERT DO UPDATE 只修 role/is_active，platform_user_id/display_name 脏值保留 | ON CONFLICT 分支补充 `platform_user_id = EXCLUDED.platform_user_id, display_name = EXCLUDED.display_name` |

**Round 23（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 69 | P1 | 去重放在 `ensure_seed_data()`（Step 4a），但 `init_db()` 先执行 ADD CONSTRAINT UNIQUE，有重复行时直接失败 | 去重 SQL 移到 `database_pg.py` 的 ADD CONSTRAINT 代码**前面**；文件清单新增 `database_pg.py` |
| 70 | P2 | DISTINCT ON 只按 `updated_at DESC`，同值时保留不稳定 | 补 `binding_id DESC` 作为确定性 tie-break |
| 71 | P2 | 测试描述写"3 组"但列了 4 条用例 | 改为"4 组" |

**Round 24（2 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 72 | P2 | 去重按 `updated_at DESC` 排序，但该列为字符串，历史格式不一致时排序失真 | 移除 `updated_at` 排序，仅按 `binding_id DESC` 做确定性选择 |
| 73 | P2 | 注释写"仅首次迁移需要"，但实际每次 `init_db()` 都会执行 | 改为"每次启动执行，唯一约束建立后为 no-op" |

**Round 25（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 74 | P1 | 去重 `binding_id DESC` 可能保留 inactive 记录（id 大但已禁用），导致权限回退 | 改为 `is_active DESC, binding_id DESC`：优先保留活跃绑定，再按 binding_id 确定性 tie-break |
| 75 | P1 | 验证计划缺"历史重复数据迁移"场景测试 | 新增 `test_dedup_migration.py`（2 项）：有重复行时去重+约束成功、无重复行时 no-op+约束成功 |
| 76 | P2 | 前端降级文案仅透传 `e.message`，原始 HTTP 状态文本（如 "Not Found"）不够可读 | 文案尾部追加固定兜底指引："如需排查请查看后端日志。" |

**Round 26（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 77 | P1 | `is_active DESC` 在 NULL 值时 PostgreSQL 默认 NULL 排最前，会把 NULL 记录优先保留 | 改为 `is_active DESC NULLS LAST`，NULL 排在 false 之后 |
| 78 | P2 | 新增 `test_dedup_migration.py` 但实现顺序 Step 9 未包含 | Step 9 追加 `test_dedup_migration.py` |
| 79 | P2 | 验证命令"新增单测"列表未显式包含 `test_dedup_migration` | 验证命令追加 `tests.unit.test_dedup_migration` |

**Round 27（3 项）：**

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 80 | P1 | 去重 `is_active DESC, binding_id DESC` 在 active-active 冲突时按 binding_id 选，可能丢弃更新的记录 | ORDER BY 改为 4 级：`is_active DESC NULLS LAST, updated_at DESC NULLS LAST, created_at DESC NULLS LAST, binding_id DESC`，binding_id 仅作最终 tie-break |
| 81 | P2 | `test_dedup_migration.py` 仅覆盖 active vs inactive 和 no-op，缺 active-active 冲突场景 | 扩展为 4 项：active vs inactive、active-active（updated_at 不同）、updated_at 相同/NULL 回退到 created_at→binding_id、no-op |
| 82 | P2 | 头部"82 项"与尾部"73 项"计数不一致 | 统一为 82 项（以 review log 为准） |
