# NanoClaw 开源系统调研报告（供 yxdp2 集成评审）

> 日期：2026-03-01  
> 调研对象：`qwibitai/nanoclaw`  
> 目的：评估在 yxdp2 现有平台基础上引入 NanoClaw 能力的可行性与边界

---

## 1. 结论摘要（先看这个）

1. NanoClaw 适合借鉴“手机入口 + 容器化 agent 执行 + skill 包生命周期”，不适合整体替换 yxdp2 医疗主流程。  
2. yxdp2 的医疗能力（证据门控、blocked/insufficient、审计链）是核心资产，必须保持独立。  
3. 推荐集成策略：能力级融合，不做代码级整体并仓，优先接入 `general_flexible` 路径。

---

## 2. NanoClaw 关键事实（源码核验）

### 2.1 架构与运行模型

- 单 Node.js 进程编排，消息入库（SQLite），轮询触发容器内 agent 执行。
- 每个 group 有独立目录、独立 session、独立 IPC 目录。
- 调度能力内置（cron/interval/once），通过 MCP 工具发 IPC 指令管理任务。

### 2.2 隔离与安全

- 核心安全边界是容器隔离与受控挂载。
- 有挂载白名单机制（外置配置 + 路径校验 + 默认阻断敏感路径）。
- 文档明确存在凭据隔离改进空间，不是医疗合规级别的默认安全模型。

### 2.3 Skill 能力

- 有完整 `skills-engine`：apply / replay / uninstall / update / backup-restore / manifest / structured ops。
- 核心机制是三方 merge + 回放，不是运行时 plugin。
- 适合“可安装 skill 市场”的工程化能力借鉴。

### 2.4 活跃度（截至 2026-03-01）

- 仓库活跃，MIT 许可。
- 无稳定 release tag，迭代节奏偏快。

---

## 3. 与 yxdp2 的匹配分析

### 3.1 高匹配（可直接借鉴）

1. 手机入口能力（WhatsApp/Telegram 等）。  
2. 容器化隔离执行模型（适合 general skill 沙箱化）。  
3. skill 生命周期管理方法（安装、回放、卸载、冲突处理）。

### 3.2 中匹配（需改造）

1. 任务调度与消息编排（需映射到 yxdp2 的 PG/审计模型）。  
2. skill 包格式映射（需对齐现有 `skill_market + execution_profile`）。

### 3.3 低匹配（不建议直接引入）

1. SQLite 主存储模型。  
2. 个人助手导向的默认权限设定。  
3. 直接用于医疗点评主链路。

---

## 4. 明确边界（红线）

1. 禁止用 NanoClaw 替换 yxdp2 医疗主流程。  
2. 禁止把医疗点评改成通用 agent 自由推理。  
3. 禁止外部 skill 直接进入 `medical_strict` 生产链路。  
4. 禁止绕过证据门控、blocked/insufficient、审计快照。

---

## 5. 推荐集成路径（风险最小）

### Phase A（优先，低风险高收益）

- 目标：把“手机入口”接入 `general_flexible`。
- 方式：新增 channel ingress 服务，将消息转成 `general_tasks` 输入。
- 结果：用户可用手机调用平台通用能力，不触碰医疗主链路。

### Phase B

- 目标：给 general engine 增加容器隔离执行。
- 方式：借鉴 NanoClaw 的 per-task/per-group 容器运行与挂载策略。
- 结果：general skill 执行安全边界增强。

### Phase C

- 目标：完善 skill 包安装/回放能力。
- 方式：借鉴 `skills-engine` 的 manifest + replay 思路，映射现有 market 模型。
- 结果：skill 市场的可运维性和可恢复性增强。

---

## 6. 风险与缓解

1. 外部 skill 权限过强风险  
   - 缓解：仅 `general_flexible` 可安装；默认最小工具集；容器只读挂载优先。  

2. 架构耦合风险（硬搬 NanoClaw 编排）  
   - 缓解：抽象能力，不直接迁入其主循环与存储模型。  

3. 产品边界混淆（general 与 medical）  
   - 缓解：前后端显式展示 `engine_profile`；医疗页面保持现有证据规范。

---

## 7. 给 Claude 的评审焦点

请重点检查以下问题：

1. Phase A 的 channel ingress 是否可做到“与医疗链路零耦合”？  
2. Phase B 的容器执行是否能复用现有 `general_tasks`，不改 medical workflow？  
3. Phase C 的 skill 回放机制是否能与 `skill_market_listings/skill_installs` 一致建模？  
4. 是否存在路径导致外部 skill 进入 `medical_strict` 运行？

---

## 8. 参考来源（源码/文档）

- https://github.com/qwibitai/nanoclaw  
- https://raw.githubusercontent.com/qwibitai/nanoclaw/main/README.md  
- https://raw.githubusercontent.com/qwibitai/nanoclaw/main/docs/SECURITY.md  
- https://raw.githubusercontent.com/qwibitai/nanoclaw/main/src/index.ts  
- https://raw.githubusercontent.com/qwibitai/nanoclaw/main/src/container-runner.ts  
- https://raw.githubusercontent.com/qwibitai/nanoclaw/main/container/agent-runner/src/index.ts  
- https://raw.githubusercontent.com/qwibitai/nanoclaw/main/skills-engine/apply.ts  
- https://raw.githubusercontent.com/qwibitai/nanoclaw/main/skills-engine/replay.ts  
- https://raw.githubusercontent.com/qwibitai/nanoclaw/main/skills-engine/update.ts
