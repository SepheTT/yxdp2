# Nanobot 启动与 MCP 链路热修复记录（2026-03-03）

## 1. 背景与目标

目标：修复“整套系统不能启动 / nanobot 重启循环 / MCP tools/call 返回 INTERNAL_ERROR”的问题，达到本地 docker compose 一键可运行，并通过 smoke test。

本次交付标准：
- `docker compose ps` 所有核心服务正常运行
- `bash scripts/smoke-test.sh` 全部通过

---

## 2. 根因分析（按影响优先级）

### 根因 A：nanobot 启动命令与版本不兼容
- 当前镜像 pin 版本：`nanobot-ai==0.1.4.post3`
- 该版本 CLI 已无 `nanobot run` 子命令（仅有 `gateway`）
- 现状 Dockerfile 仍使用 `ENTRYPOINT ["nanobot", "run", "/app/config"]`
- 结果：`nanobot` 容器持续重启，整条 IM 链路不可用

### 根因 B：配置格式代际不一致
- 现有平台管理的是旧配置形态：`infra/nanobot/config/.env + agents/main.md + mcp-servers.yaml`
- 新版 nanobot 运行读取 `~/.nanobot/config.json`
- 结果：即使命令改为 gateway，仍可能因 provider/mcp 配置缺失无法稳定工作

### 根因 C：MCP 鉴权元字段 `_meta` 透传到 FastMCP
- HMAC 校验依赖 `_meta`，但该字段是传输层字段，不应进入工具参数 schema
- 透传后被 FastMCP 校验拒绝，最终被统一改写成 `INTERNAL_ERROR`

### 根因 D：MCP 工具包装器暴露了内部注入参数
- 工具函数签名含 `conn` / `identity`（后端注入）
- FastMCP 将其当成客户端必填参数，调用时触发参数校验失败
- 直接导致 `search_kb` 等工具返回 `INTERNAL_ERROR`

---

## 3. 代码修改清单

### 3.1 nanobot 兼容启动层

1) `infra/nanobot/Dockerfile`
- 改为使用自定义入口脚本：`/entrypoint.sh`

2) `infra/nanobot/entrypoint.sh`（新增）
- 读取旧配置：`/app/config/.env`、`/app/config/mcp-servers.yaml`、`/app/config/agents/main.md`
- 生成新配置：`/root/.nanobot/config.json`
- 将 `agents/main.md` 正文同步到 workspace `AGENTS.md`
- 校验 `LLM_API_KEY` 非占位符
- 最终用 `nanobot gateway --port 18790` 启动

设计意图：
- 保留现有后台配置管理接口不变（避免大规模改后端/前端）
- 通过启动时“旧→新”转换兼容新版 nanobot

### 3.2 MCP 请求与工具校验修复

3) `backend/app/mcp/auth.py`
- 在签名验证通过后，转发前剥离 `params._meta`
- 增加 unstructured tool error 日志，便于定位非标准错误

4) `backend/app/mcp/tools.py`
- 在 `mcp_tool_wrapper` 中重写 `wrapped.__signature__`
- 从对外 schema 中排除 `conn` 与 `identity`
- 客户端只需传业务参数（如 `query/top_k`）

### 3.3 相关运行环境与容器可用性修正

5) `backend/Dockerfile`, `backend/Dockerfile.worker`
- 移除构建期 `apt-get` 依赖步骤，避免当前网络环境下 Debian 仓库不可达导致 build 失败

6) `docker-compose.yml`
- backend 增加 `FEATURE_MCP=true`, `MCP_HMAC_SECRET=${MCP_HMAC_SECRET:-}`

7) `backend/app/main.py`
- 增加 mounted MCP 子应用生命周期启动/关闭控制，避免 TaskGroup 未初始化问题

8) `backend/app/mcp/server.py`
- MCP stream path 改为 `/`（挂载在 `/mcp` 下避免双前缀问题）
- `host="0.0.0.0"` 规避 host header 检查带来的 421

9) `infra/hmac-proxy/proxy.py`
- 转发请求补充 `Accept: application/json`

10) `frontend/Dockerfile`
- 修正复制 `next.config.js`（不是 `next.config.mjs`）

11) `frontend/package.json`
- `next start` 监听地址改为 `0.0.0.0`

12) `frontend/public/.gitkeep`（新增）
- 保证 Docker build 时 `COPY public ./public` 路径稳定存在

---

## 4. 验证结果

### 4.1 服务状态
执行后：`docker compose ps` 显示
- postgres/redis/qdrant/backend/worker/frontend/hmac-proxy/nanobot 全部 `Up`
- nanobot 不再重启循环

### 4.2 链路验证
执行：`bash scripts/smoke-test.sh`
- Step 1 核心容器健康：通过
- Step 2 backend `/health`：通过
- Step 3 hmac-proxy `/health`：通过
- Step 4 MCP tools/call 真实链路：通过
- Step 5 frontend 可达性：通过

结论：当前提交可恢复“整套系统可运行 + MCP 可调用”的基线。

---

## 5. 思路说明（给 Claude）

本次不是“局部修一处报错”，而是按链路分层治理：

1) **先修启动阻塞**（nanobot 命令不兼容）
2) **再做配置兼容**（旧配置资产可继续使用）
3) **再修协议层**（_meta 只用于鉴权，不参与工具 schema）
4) **最后修工具入参契约**（内部注入参数不暴露给 MCP 客户端）

这四步顺序不可打乱，否则会出现“上一层看似修好，下一层仍报 INTERNAL_ERROR”的假阳性。

---

## 6. 后续建议

- 可在后续 PR 中把 `entrypoint.sh` 的“旧配置→新配置”逻辑下沉到后端配置服务，形成统一配置生成器，减少容器启动时逻辑复杂度。
- 可补一条集成测试：对 `/mcp` 发带 `_meta` 的 `tools/call`，断言后端工具收到的 params 不含 `_meta`。

