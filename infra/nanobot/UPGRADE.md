# Nanobot 版本升级 / 回滚

## 当前版本

`nanobot-ai==0.1.4.post3` — pin 在 `infra/nanobot/Dockerfile` 第 2 行。

## 升级步骤

1. 修改 `Dockerfile` 中的 pin 版本号
2. 重新构建镜像：`docker compose build nanobot`
3. 重启容器：`docker compose up -d nanobot`
4. 运行 smoke test：`bash scripts/smoke-test.sh`
5. 通过 IM 发送测试消息，验证 MCP 工具调用链路
6. 确认无误后 commit Dockerfile 变更

## 回滚步骤

1. `git revert <升级提交的 commit hash>`（生成一个新 commit 恢复旧 pin）
   - 或者手动编辑 `Dockerfile` 将版本号改回旧值，然后 commit
2. `docker compose build nanobot`
3. `docker compose up -d nanobot`
4. `bash scripts/smoke-test.sh`

## Smoke 验收项

- [ ] `docker compose ps` 中 nanobot 容器状态正常（running）
- [ ] nanobot 日志无连接报错：`docker compose logs nanobot --tail=20`
- [ ] hmac-proxy 健康：`curl -sf http://localhost:9000/health`
- [ ] MCP 工具调用链路通：`bash scripts/smoke-test.sh`（检查第 4 步 MCP 真实链路）
- [ ] `mcp_audit_log` 表有新记录（通过管理端或直接查 DB）
