# 轮询日志降噪

READY。最小修复与要求的验证已完成；尚未部署。

目标：成功内部轮询不逐条刷屏；失败、runtime 慢请求仍可诊断；提高容器日志容量。不改变请求、响应、异常转换或业务状态。分支 `fix/polling-log-noise`，起始 HEAD = 本地 `origin/main` = `f3e9b73c6b06083223620bce28fb25f434c2cae0`；原有 `.codex-out/` 保留。

根因：`main.py` 挂载 MCP → `app/mcp/server.py` 初始化 FastMCP → MCP 依赖默认 INFO + RichHandler 配置 root logger → httpx 每个响应的 INFO 被多行放大；runtime 的 HTTP `finish` 回调也无条件输出。配置链已从本机依赖源码核对，未 SSH 核对中间机版本；现有测试/诊断脚本未发现依赖这些 INFO 行。

- 后端 `backend/app/services/agent_runtime_node_client.py`：只过滤客户端目标地址上的 2xx GET `/internal/v1/runs/<id>`、`/events`、`/live` 的 httpx INFO；其他记录、未知格式保留。非 2xx、请求异常、响应解码/JSON 异常追加 WARNING，仅含方法、脱敏路由、状态、异常类名。原异常语义不变；损坏 gzip 的成功响应先静默 INFO、再记录失败，已有专项回归。
- runtime `src/server.ts` → `src/http-request-log.ts`：仅省略上述路由的 2xx GET 且耗时 ≤1000ms 的记录；非 GET、非 2xx、>1000ms、其他路由照常记录。TS 与 `dist/` 产物同步。
- `docker-compose.prod.yml`：共用 `x-runtime-logging`，backend / agent-runtime 均为 `json-file`、`max-size: "50m"`、`max-file: "5"`，约250 MB/容器。

部署位置：`scripts/build.sh` 将 compose 放入发布包；中间机 `scripts/deploy-main-fast.sh` 复制 compose 并重建受影响容器；院内 `scripts/prepare_hospital_offline_delivery.sh` 分发发布包，`scripts/deploy.sh` 安装 compose。现有链路已覆盖，无须改脚本或环境模板。后续须同时更新两侧镜像并重建容器；单纯 restart 不应用 logging 配置。本任务未部署。

| 验证 | 结果 |
| --- | --- |
| 后端定向回归 | 8 项通过，0 跳过 |
| runtime 日志回归 / 全套 | 2 / 273 项通过，失败、取消、跳过均0 |
| runtime 编译 | `npm run build` 通过；Node 22.22.0 |
| 最终平台验收 | 2124 项；失败、错误、跳过均0 |
| 最终 `test-all` | exit 0；后端14450项，14336通过、114既有条件跳过，失败/错误0；HMAC proxy 3项通过 |

所有整套检查串行；PG ≥60 时每分钟重查，低于60才启动（实际曾60→53）。manifest 仅末尾追加本题模块。首次平台缺 ESM 依赖软链；runtime 首轮缺 Python 解释器、次轮遇到 shared memory/并发创建冲突，补临时解释器并在独立空测试库全套通过。补齐解码异常日志后已重跑定向与平台，最终全量通过；各轮退出码与原始输出保留。

一分钟估算：独立 loopback HTTP 测试会话，60.65秒、2094次真实成功 GET，同批请求比较原日志与新规则。后端80列 Rich **6282→0行**，runtime 编译日志函数 **2094→0行**，最大请求耗时13.92ms。属于受控采样，不是生产会话/中间机实测，未热加载现有服务。

原30 MB / 约3分钟 ≈10 MB/分钟；新250 MB在原流量下仅约25分钟。若成功轮询占写入量90%，消除后约1 MB/分钟，可回看约4.2小时；达到4小时需剩余总写入量 ≤约1.04 MB/分钟。部署后应核对真实剩余流量，容量本身不保证固定时长。

Now：日志过滤、失败诊断与容量配置。Later：部署后核对回看时长。Not needed：全局降低 logger 等级、改轮询频率/业务、引入日志服务。

[完整证据、测量脚本、文件哈希](../evidence/polling-log-noise/)。未读取敏感配置，未改主仓、未重启现有服务、未 SSH、未 commit/push；五个本次测试库及三处临时依赖软链均已删除，删除前库连接数均0，删除后存在性查询均为空；见 `cleanup.json`。
