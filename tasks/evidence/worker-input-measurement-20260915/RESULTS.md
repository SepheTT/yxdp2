# Worker 输入计量修复与验证

日期：2026-09-15。分支：`codex/fix-worker-input-measurement`。基线：`0e0378209dc808bfe0da5d2efee7515cce5fc179`。

结论：**本地修复 READY；尚未提交、合并或部署。** 当前本地常驻服务及中间机都未切换此次代码。

## 目标与根因

目标：修复中间机 worker 无法调用输入计量的问题，并禁止将计量执行失败转成成功的完成记录。

现场会话：<https://myclaw.chocwell.com/chat/f574f685-4ce4-4bbc-94fa-1b4a524a524f>。此前只读诊断确认四轮 `document_source_quote` 首次 Query 都返回 `agent_controlled_input_measurement_unavailable`，而完成检查随后通过，最终仅显示“原文检索未完成，本轮未生成摘录。”。

调用链：异步工具在 worker 执行 → 旧客户端请求 worker 自己的 `127.0.0.1:8091` → Node 实际只在 backend 的网络命名空间监听 → 拒绝连接 → 失败被包装为 `retrieval_failed` 发布对象 → finalizer 错误接受该对象，生成成功收尾。

本地原生进程共用回环网络，不能验证这一容器边界。

## 实施

- 新增只读、服务认证的 backend 计量转发路由，worker 使用 Python 服务令牌访问 backend，backend 使用 Node 服务令牌访问回环 Node。
- `AGENT_RUNTIME_PYTHON_GATEWAY_URL` 原生本地默认 `http://127.0.0.1:8000`；生产 Compose 的 Python 服务设置为 `http://backend:8000`。Node 原有回环限制保留。
- worker 客户端超时参数为 3 秒，backend 到 Node 为 2 秒，不重试、不回退估算；原有运行身份及结果哈希校验保留。
- failed receipt 保留私有计量错误码；finalizer 遇到计量失败拒绝生成成功的 finalization/completion receipt。

## 验证结果

| 验证 | 结果 | 证明范围 |
| --- | --- | --- |
| Python 单元测试 | 111 通过 | 测量边界、身份校验、两跳认证、传输错误与可组合问答回归 |
| PostgreSQL 集成测试 | 3 通过 | 计量失败收尾阻断、失败状态投影、原有成功回执唯一性 |
| Node 测试 | 42 通过，无跳过 | 真实计量与投影构造一致、PostgreSQL 挂起调用读取、既有上下文行为 |
| 隔离容器拓扑 | 通过 | worker 独立网络，Node 共用 backend 网络，调用真实 HTTP 路由与真实 PostgreSQL 计量 |
| 已部署基线反证 | 复现 | 同一真实失败发布对象在旧 finalizer 被接受，在修复后被拒绝 |

拓扑测试中，worker 直连 Node 失败，经 backend 转发返回 **116,773 字节**，完整回执与实际计量函数的计算结果相等；错误身份与未认证请求被拒绝；停止测试 Node 后返回明确的计量失败。backend/Node 使用真实就绪检查。测试数据库只含构造的挂起调用，无模型请求、无生产会话数据。测试容器和网络已清理。

证据：`topology.json`、`finalizer-regression.json`。基线错误收尾类型为 `default_agent_composable_evidence_v2`，内容与线上故障文案一致。修复后的数据库测试确认 finalization/completion receipt 均为 0，Host 进入 `lifecycle_blocked`。

复现容器验证：安装项目 Node 依赖，准备本地已有 backend/Node/PostgreSQL 镜像，执行 `python scripts/validate_agent_input_measurement_topology.py --output /tmp/input-measurement-topology.json`。可通过 `--backend-image`、`--node-image` 指定已有镜像。脚本不拉镜像、不映射宿主端口，只创建并清理独立命名的测试资源。

## 发布边界

- Now：本地实现及上述验证已完成，没有混入主工作区其他未提交工作。
- Later：提交、推送、合并与中间机发布；发布后在新一轮中复测原问题，检查实际工具回执和完成状态。这次未执行该线上问答，因此不能把容器验证当作线上答案质量验证。
- Not needed：放宽 192,000 字节上限、改变模型或检索策略、开放 Node 对外监听、新增常驻服务、修改历史失败消息。

发布时须把新 backend 代码与 `AGENT_RUNTIME_PYTHON_GATEWAY_URL=http://backend:8000` 一起交付给 Python 服务，尤其是 worker。中间机使用叠加 Compose 配置时，应确认最终生效配置包含该值。Node 源码与镜像无需重建；但替换 backend 容器时，须重新创建 agent-runtime 容器并沿用原镜像，使 `network_mode: service:backend` 绑定到新的 backend 容器。
