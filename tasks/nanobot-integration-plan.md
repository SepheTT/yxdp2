# HKUDS/nanobot 集成评估报告

> WORKING DRAFT（讨论/评审稿）：本文件不作为执行基线。  
> 开发唯一生效版请见：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/nanobot-integration-canonical-2026-03-01.md`

## Context

用户希望将 yxdp2 药学点评平台与开源 AI agent 框架整合，使医院用户既能通过 Web UI 使用现有功能，也能通过飞书/钉钉等 IM 远程调用平台能力（LLM 对话、工具调用、skill 执行、医疗审评）。

原先考虑 nanoclaw（Node.js/TypeScript），因不支持中国 IM 平台而放弃。现改为评估 [HKUDS/nanobot](https://github.com/HKUDS/nanobot)。

---

## 一、nanobot 关键事实（已验证）

| 项目 | 详情 |
|------|------|
| 仓库 | [github.com/HKUDS/nanobot](https://github.com/HKUDS/nanobot) |
| 作者 | 香港大学数据智能实验室 |
| 语言 | Python 3.12+，~4000 行核心代码 |
| 许可 | MIT |
| Stars | 27k |
| 最新版 | v0.1.4.post3 (2026-02-28) |
| 安装 | `pip install nanobot-ai` |

### 核心能力

1. **IM 网关**：飞书（WebSocket 长连接，无需公网 IP）、钉钉（Stream 模式）、WhatsApp、Telegram、Discord、Slack、Email、QQ、Matrix — **共 9+ 平台**
2. **Agent 循环**：感知→思考→行动→循环，最多 25 轮迭代（`max_iterations` 默认值）
3. **多 LLM**：11+ 提供商，包括 Anthropic、OpenAI、DeepSeek、**Qwen**（yxdp2 正在用的）、Moonshot 等
4. **Skill 系统**：`skills/` 目录下的 `SKILL.md` 定义，支持 always-load 和 on-demand 两种模式
5. **MCP 支持**：原生集成 Model Context Protocol
6. **工具系统**：内置文件操作、Shell 命令、Web 搜索；可通过 MCP 扩展
7. **记忆管理**：MEMORY.md 长期记忆 + 会话持久化
8. **Cron 调度**：支持自然语言 + cron 表达式定时任务
9. **部署**：Docker Compose / systemd / CLI 直接运行

### 与 nanoclaw 对比

| 维度 | nanobot (HKUDS) | nanoclaw (qwibitai) |
|------|----------------|-------------------|
| 语言 | **Python** | TypeScript |
| 中文 IM | **飞书+钉钉+QQ** | 无 |
| 与 yxdp2 技术栈匹配 | **完美匹配** | 需跨语言 RPC |
| 容器隔离 | 无 | Docker/Apple Container |
| LLM 提供商 | **11+ 包括 Qwen** | 仅 Claude SDK |
| 代码量 | ~4000 行 | ~500 行 |
| 社区规模 | **27k stars** | 较小 |

**结论：nanobot 在中文 IM 支持与 Python 技术栈匹配上明显优于 nanoclaw；劣势是缺少容器沙箱隔离，且代码量更大意味着更多攻击面。**

---

## 二、集成架构设计

### 产品形态

```
┌─────────────────────────────────────────────────┐
│                  医院内网部署                       │
│                                                   │
│  ┌───────────┐     ┌──────────────────────────┐  │
│  │  飞书/钉钉  │────→│   nanobot Gateway         │  │
│  │  IM 客户端  │←────│   (Python, 长连接)         │  │
│  └───────────┘     │                            │  │
│                    │  ┌──────────────────────┐  │  │
│                    │  │  Intent Router        │  │  │
│                    │  │  (意图识别+路由)        │  │  │
│                    │  └──────┬───────────────┘  │  │
│                    │         │                   │  │
│                    │    ┌────┴────┐              │  │
│                    │    ▼         ▼              │  │
│                    │  自由对话   MCP 工具调用     │  │
│                    │  (LLM直聊) (统一鉴权链路)   │  │
│                    └────────────┬────────────┘  │
│                                 │ MCP (HTTP+SSE) │
│                    ┌────────────▼────────────┐  │
│                    │   yxdp2 MCP Server       │  │
│                    │   (HMAC验签+角色+审计)    │  │
│                    │                          │  │
│                    │  ├ create_review          │  │
│                    │  ├ get_review_status      │  │
│                    │  ├ get_review_report      │  │
│                    │  ├ search_kb              │  │
│                    │  ├ list_skills            │  │
│                    │  └ run_general_task       │  │
│                    ├──────────────────────────┤  │
│                    │   yxdp2 Backend           │  │
│                    │   (FastAPI + LangGraph)   │  │
│                    └────────────────────────┘  │
└─────────────────────────────────────────────────┘
```

### 三种调用路径

**路径 A：自由 LLM 对话（含医疗意图硬拦截）**
- 用户通过 IM 发送普通问题
- nanobot agent 直接用配置的 LLM（Qwen）回答
- 不经过 yxdp2 后端
- 适合日常咨询、**非医疗**知识问答
- **医疗意图硬拦截（当前：Prompt 级，临时方案）**：nanobot system prompt 中注入以下强制规则：
  > 当用户消息涉及药物用量、用药建议、处方审评、药物相互作用、不良反应判断等医疗决策问题时，
  > 你**必须**拒绝直接回答，改为引导用户使用平台工具（如 `search_kb` 或 `create_review`）。
- **未绑定用户的处理**：路径 A（自由对话）中 nanobot 无法判定用户是否已绑定 yxdp2 平台身份（绑定状态在 yxdp2 数据库，路径 A 不经过 yxdp2）。因此：
  - Prompt 中**不再**要求 LLM 判断绑定状态（LLM 没有数据源，会错判）
  - 医疗意图拦截一律引导用户"使用平台工具"，不区分绑定/未绑定
  - 未绑定用户在实际调用 MCP 工具时，由 yxdp2 MCP Server 返回 `IDENTITY_NOT_BOUND` 错误 + 引导绑定文案（这是确定性判断，不依赖 LLM）
  - nanobot 收到此错误后，将引导文案透传给用户
- **⚠️ 临时方案声明**：Prompt 级拦截可降低医疗结论绕过 yxdp2 证据门控的风险（红线 #1），但**不能构成强安全保证**——LLM 可能不遵守指令。升级触发条件：一旦进入**外网部署 / 多租户 / 跨机构**场景，必须升级为代码级策略拦截（pre-intent classifier + post-response guard）

**路径 B：工具/Skill 调用**
- 用户意图匹配到 nanobot skill（如"查药物相互作用"）
- nanobot 通过 MCP Server 调用 yxdp2 的 KB 检索能力
- 或调用 MCP 工具 `run_general_task` 执行 general_flexible skill
- 返回结构化结果

**路径 C：医疗审评触发（统一走 MCP）**
- 用户发送处方图片/PDF + 审评指令
- nanobot 识别意图为医疗审评
- 调用 MCP 工具 `create_review`（**不直连 yxdp2 业务 API**，所有调用经过 HMAC 验签 + 角色权限 + 审计链路）
- 通过 MCP 工具 `get_review_status` 轮询进度，实时推送审评进展到 IM
- 审评完成后调用 MCP 工具 `get_review_report` 获取报告，按 `IM_REPORT_STRICT_MODE` 格式化推送

### 关键组件

#### 1. yxdp2 MCP Server（新建）
将 yxdp2 的核心能力暴露为 MCP 工具，供 nanobot agent 调用：

```python
# 暴露的 MCP 工具
tools = [
    "create_review",      # 创建医疗审评任务
    "get_review_status",  # 查询审评进度
    "get_review_report",  # 获取审评报告
    "search_kb",          # 搜索知识库
    "list_skills",        # 列出可用技能
    "run_general_task",   # 执行通用任务
]
```

#### 2. nanobot Skill（薄路由层，已锁定路径 1）

**设计决策**：nanobot skill 只做意图路由，不映射 yxdp2 的具体 skill。yxdp2 新增/下线 skill 时 nanobot 端无需任何改动。

nanobot 端只需 3 个通用 skill：

```
skills/
├── review-assistant/SKILL.md    → 调 create_review
├── kb-search/SKILL.md           → 调 search_kb
└── general-task/SKILL.md        → 调 run_general_task
```

**yxdp2 后端 skill 匹配协议**（`create_review` MCP 工具被调用时）：

MCP `create_review` 工具参数契约需与现有后端 schema 对齐。现有 API 请求模型（`schemas/reviews.py:47` `CreateReviewRequest`）通过 `runtime_options.selected_skill_ids: list[str]` 传递用户选定的 skill。MCP 工具参数应保持一致：

```python
# MCP create_review 工具参数（与现有 API schema 对齐）
{
    "case_name": "...",
    "file_ids": ["..."],
    "review_types": ["..."],
    "runtime_options": {
        "selected_skill_ids": ["skill_uuid_1"],  # 可选，空列表=自动匹配
        ...
    }
}
```

匹配流程：
1. **用户指定 `selected_skill_ids`**：MCP Server 透传至后端，复用现有 `_assert_selected_skills()` 校验（`review_service.py:814`）+ `_find_selected_published_skill_for_review_type()`（`review_service.py:861`）。找不到返回 400
2. **用户未指定（空列表）**：后端自动匹配（复用 `_resolve_effective_skill_for_review_type()` / `_find_auto_published_skill_for_review_type()`，见 `review_service.py:889` / `review_service.py:937`）
3. **无匹配**：返回明确错误 `NO_MATCHING_SKILL`，nanobot 推送"当前未找到适用的审评规则，请在 Web 端手动选择"
4. **多匹配**：按现有排序规则 `bound_doc_count DESC, created_at DESC` 取第一个，审计日志记录 `matched_skill_id` + `candidate_count`
5. **审计字段**：每次 `create_review` 调用在 `mcp_audit_log` 中记录 `matched_skill_id`（实际使用的 skill）和 `skill_match_method`（`explicit` / `auto`）

示例 `skills/review-assistant/SKILL.md`：
```markdown
# 药学审评助手
当用户发送处方图片/PDF 或明确要求药物审评时激活。
通过 MCP 工具 create_review 发起审评，通过 get_review_status 追踪进度，
通过 get_review_report 获取报告并推送到 IM。
注意：你不需要知道后端有哪些具体审评规则，只需把用户的处方和指令传给 create_review。
```

**两层 skill 的关系**：
```
nanobot skill（路由层）           yxdp2 skill（业务层）
─────────────────────           ─────────────────────
静态 Markdown 文件                PG 数据库动态管理
3 个通用 skill                    N 个具体审评 skill
"什么意图调什么 MCP 工具"          "具体医疗规则+推理+证据"
不含业务逻辑                      包含完整 LangGraph workflow
无需与 yxdp2 同步                 通过 Web 管理后台增删改
```

#### 3. 意图路由
利用 nanobot 的 agent loop + skill on-demand 加载机制自动路由：
- skill 匹配 → 调用对应 MCP 工具
- 无 skill 匹配 → 自由 LLM 对话（含医疗意图硬拦截，见路径 A）

---

## 三、关键优势

1. **Python + Python = 低摩擦集成** — 无跨语言 RPC 开销，共享 Pydantic schema 等类型定义（注意：运行时交互仅通过 API/MCP，禁止直接 import 业务模块，见红线 #4）
2. **飞书/钉钉原生支持** — 医院内网 WebSocket 长连接，无需公网暴露
3. **MCP 标准协议** — yxdp2 暴露 MCP Server，nanobot 作为 MCP Host 消费，解耦清晰
4. **Qwen 模型复用** — nanobot 和 yxdp2 可共用同一个 Qwen 实例，不增加 LLM 成本
5. **4000 行可审计** — 医疗场景需要代码可审计，nanobot 足够小

---

## 四、风险与缓解

| 风险 | 严重度 | 缓解 |
|------|--------|------|
| nanobot 无容器沙箱，skill 代码在主进程执行 | 中 | 医疗 skill 只调 API，不执行任意代码；生产环境 nanobot 跑在独立容器里 |
| nanobot 迭代快，无稳定 API 保证 | 中 | pin 版本；MCP 层隔离使 yxdp2 不直接依赖 nanobot 内部 API |
| 飞书/钉钉 SDK 兼容性随平台更新可能断裂 | 低 | nanobot 社区活跃，27k stars 保证及时跟进 |
| 医疗数据通过 IM 传输的合规性 | 高 | 内网部署；nanobot 会话持久化为本地 JSONL 文件（非 SQLite），需配置 `NANOBOT_DATA_DIR` 指向加密卷或禁用会话持久化；IM 侧仅推送摘要（严格模式）或审计留痕（宽松模式）；敏感数据仅在 yxdp2 PG 中 |
| 意图识别错误导致非医疗请求触发审评 | 中 | 审评 skill 要求明确指令词 + 上传文件双重确认 |

---

## 五、IM 报告详情开关

系统新增配置项 `IM_REPORT_STRICT_MODE`（环境变量 / 管理后台可切换）：

| 模式 | 开关值 | IM 推送内容 | 适用场景 |
|------|--------|-------------|---------|
| **严格模式** | `true`（默认） | `final_outcome` + 问题数量 + Web 查看链接 | 合规要求高、外部 IM、公网环境 |
| **宽松模式** | `false` | 完整报告文件（PDF/Markdown）直接发送到 IM | 内网封闭环境、快速查阅 |

- 默认**严格模式**，保障医疗数据合规
- 管理员可在后台或 `.env` 中切换
- 宽松模式下仍记录审计日志（谁、何时、通过哪个 IM 渠道获取了完整报告）

---

## 六、IM 能力管控面（已锁定方案 B）

### 问题背景

当前 plan 下，飞书消息进入 nanobot 后的完整流程：

```
用户在飞书发消息
     │
     ▼
nanobot 收到消息
     │
     ▼
LLM（Qwen）做意图判断 ← nanobot agent loop
     │
     ├─ 匹配 kb-search skill      → 调 yxdp2 MCP search_kb
     ├─ 匹配 review-assistant skill → 调 yxdp2 MCP create_review
     ├─ 匹配 nanobot 内置工具       → 直接执行（web_search, shell, 文件操作...）
     └─ 无匹配                      → LLM 自由回答（可能产生幻觉）
```

**谁决定哪些能力可以被触发？** 按当前 plan 是 **nanobot 自己决定**：
- `skills/` 目录里有什么 skill，就能触发什么
- `NANOBOT.md` 里配了什么 MCP server，就能调什么工具
- nanobot 内置工具（shell 命令、文件操作、web 搜索）**默认全部可用**

### 风险

1. **yxdp2 管理员无法控制 IM 侧暴露了哪些能力** — 必须去改 nanobot 配置文件
2. **nanobot 内置的危险工具（如 shell 命令）也可能被 LLM 触发** — 用户发一句话就可能执行系统命令
3. **LLM 意图识别出错时没有业务层拦截** — 全靠 LLM 判断，无白名单机制

### 两种方案

#### 方案 A：分离（备选方案，仅在方案 B 工期不可接受时降级使用）

- nanobot 和 yxdp2 各管各的配置
- 能力管控：改 nanobot 配置文件（DevOps 操作）
- 危险工具拦截：靠 nanobot 配置禁用
- 适合有 DevOps 的团队
- 实现复杂度：**低**
- 安全可控性：**低**

#### 方案 B：耦合（yxdp2 管理后台统一管控）

在 yxdp2 的 `(admin)/` 路由下新增 **IM 网关配置** 页面：

```
┌─ yxdp2 管理后台 ─────────────────────────────┐
│                                               │
│  IM 能力配置：                                 │
│                                               │
│  ☑ 知识库搜索 (search_kb)                      │
│  ☑ 通用任务 (run_general_task)                  │
│  ☐ 创建审评 (create_review)     ← 管理员关掉了  │
│  ☐ Web 搜索 (web_search)        ← 不暴露       │
│  ☐ Shell 命令 (shell)           ← 绝对禁止     │
│                                               │
│  IM 渠道配置：                                 │
│  ├ 飞书 App ID / Secret         [已配置 ✓]     │
│  └ 钉钉 App Key / Secret        [未配置]       │
│                                               │
│  LLM 配置（nanobot 用）：                       │
│  ├ Provider: [Qwen ▼]                         │
│  └ Model:    [qwen3-32b ▼]                    │
│                                               │
│  报告推送模式：[严格模式 ▼]                      │
│                                               │
└───────────────────────────────────────────────┘
```

- yxdp2 后端生成/更新 nanobot 的配置文件
- 能力白名单存储在 yxdp2 PG 中，MCP Server 层根据白名单过滤可用工具
- 适合医院普通 IT 人员
- 实现复杂度：**中高**
- 安全可控性：**高**

### 对比

| 维度 | 方案 A（分离） | 方案 B（耦合） |
|------|--------------|--------------|
| 能力管控 | 改 nanobot 配置文件 | yxdp2 管理界面勾选 |
| 危险工具拦截 | 靠 nanobot 配置 | yxdp2 白名单过滤 |
| 适合谁运维 | 有 DevOps 的团队 | 医院普通 IT |
| 实现复杂度 | 低 | 中高 |
| 安全可控性 | 低 | **高** |
| LLM/IM 配置 | 分别在两套系统配 | yxdp2 管理界面统一配 |

> **已锁定方案 B**：医疗场景要求安全可控，统一管控面是必要的。Phase 1 的身份映射 + 工具白名单已按方案 B 设计；Phase 3 补充管理后台 UI。方案 A 留作降级 fallback，仅在方案 B 工期不可接受时重新评估。

---

## 七、身份映射与审计链路（P0 — 必须落地）

### 问题

没有 IM 用户到 yxdp2 用户的映射，所有 MCP 调用只能以 `system` 身份执行，审计日志无法追责到具体操作人。

### 方案

1. **IM 用户映射表**（yxdp2 PG）：
   ```
   im_user_bindings (
     id UUID PK,
     im_platform TEXT NOT NULL,       -- 'feishu' | 'dingtalk'
     im_user_id TEXT NOT NULL,        -- 飞书 open_id / 钉钉 staffId
     im_user_name TEXT,               -- 显示名
     yxdp2_user_id UUID FK → users,   -- 关联的平台用户（可选）
     role TEXT DEFAULT 'viewer',       -- 'viewer' | 'reviewer' | 'admin'
     created_at TIMESTAMPTZ,
     UNIQUE(im_platform, im_user_id)
   )
   ```

2. **传输方式（已锁定：HTTP + SSE）**：
   - yxdp2 MCP Server 采用 **MCP Streamable HTTP transport**（`mcp` Python SDK 原生支持）
   - 选择理由：nanobot 和 yxdp2 是独立容器，stdio 不适用；HTTP 天然支持 HMAC 鉴权和负载均衡
   - 端口：`MCP_SERVER_PORT`（默认 8100），容器内监听 `0.0.0.0`；通过 Docker internal network + network policy 限制仅 nanobot 容器可达，不暴露到宿主机或外部网络

3. **服务到服务鉴权 + 身份传递**（防止 im_user_id 伪造，与传输无关）：
   - 签名信息**嵌入 MCP 请求的 `_meta` 字段**（而非 HTTP header），确保即使未来切换传输方式也能生效：
     ```json
     {
       "method": "tools/call",
       "params": {
         "name": "create_review",
         "arguments": { ... },
         "_meta": {
           "gateway_signature": "<hex_digest>",
           "gateway_timestamp": "<unix_epoch_seconds>",
           "gateway_nonce": "<uuid4>",
           "im_platform": "feishu",
           "im_user_id": "ou_xxxx",
           "source_skill": "review-assistant"
         }
       }
     }
     ```
   - **签名串 canonicalization 规范**：
     ```
     string_to_sign = TOOL_NAME + "\n"
                    + IM_PLATFORM + "\n"
                    + IM_USER_ID + "\n"
                    + SOURCE_SKILL + "\n"
                    + TIMESTAMP + "\n"
                    + NONCE + "\n"
                    + SHA256(ARGUMENTS_CANONICAL_JSON)
     signature = HMAC-SHA256(MCP_GATEWAY_SECRET, string_to_sign)
     ```
     - 编码：全程 UTF-8
     - `TOOL_NAME`：MCP 工具名，如 `create_review`
     - `IM_PLATFORM`：身份来源平台，如 `feishu`（必须与 `_meta.im_platform` 一致）
     - `IM_USER_ID`：IM 用户标识，如 `ou_xxxx`（必须与 `_meta.im_user_id` 一致）
     - `SOURCE_SKILL`：调用来源 skill 名称，如 `review-assistant`（必须与 `_meta.source_skill` 一致）
     - `ARGUMENTS_CANONICAL_JSON`：工具参数（不含 `_meta`）JSON key 按字母升序排列（`json.dumps(args, sort_keys=True, separators=(',', ':'))`）
     - 空参数：`SHA256("")`（即空字符串的 SHA256）
     - **身份字段纳入签名**：确保 `im_platform` 和 `im_user_id` 不可被中间层篡改
   - yxdp2 MCP Server 验签逻辑（HTTP 中间件层，在 MCP JSON-RPC 解析之前执行；失败返回 HTTP 401 + 纯 JSON body `{"error_code": "...", "detail": "..."}`，非 JSON-RPC 格式）：
     1. 检查 `_meta.gateway_timestamp` 在 ±300 秒窗口内，否则 → HTTP **401**（`error_code: TIMESTAMP_EXPIRED`）
     2. 检查 `_meta.gateway_nonce` 未在 Redis 5 分钟窗口内重放，否则 → HTTP **401**（`error_code: NONCE_REPLAYED`）
     3. 按上述规范重建 `string_to_sign`，计算 HMAC，不匹配 → HTTP **401**（`error_code: SIGNATURE_MISMATCH`）
   - **错误响应结构**（两种格式，按阶段区分）：

     **验签失败**（HTTP 中间件层，非 JSON-RPC）：
     ```json
     HTTP 401
     {"error_code": "TIMESTAMP_EXPIRED", "detail": "..."}
     ```
     可能的 error_code：`TIMESTAMP_EXPIRED` / `NONCE_REPLAYED` / `SIGNATURE_MISMATCH`

     **授权失败**（MCP SDK 层，`error.code = -32001`）：
     ```json
     HTTP 200
     {
       "jsonrpc": "2.0",
       "id": "...",
       "error": {
         "code": -32001,
         "message": "Authorization failed",
         "data": {
           "error_code": "IDENTITY_NOT_BOUND | FORBIDDEN | OWNER_MISMATCH | UNKNOWN_SOURCE_SKILL | SKILL_TOOL_MISMATCH",
           "detail": "人类可读的错误描述"
         }
       }
     }
     ```

     **业务失败**（MCP SDK 层，`error.code = -32002`）：
     ```json
     HTTP 200
     {
       "jsonrpc": "2.0",
       "id": "...",
       "error": {
         "code": -32002,
         "message": "Business error",
         "data": {
           "error_code": "NO_MATCHING_SKILL | ...",
           "detail": "人类可读的错误描述"
         }
       }
     }
     ```
     - **协议层**：`error.code` 使用应用自定义码（`-32001` = 授权失败，`-32002` = 业务错误），避免与 JSON-RPC 保留码（`-32600` Invalid Request 等）冲突
     - **业务层**：自定义错误码放入 `error.data.error_code`
     - HTTP 状态码策略（Streamable HTTP transport 层）：
       - **验签阶段**（在 MCP JSON-RPC 解析之前，HTTP 中间件层拦截）：
         - 鉴权失败（`TIMESTAMP_EXPIRED` / `NONCE_REPLAYED` / `SIGNATURE_MISMATCH`）：HTTP **401**，body 为纯 JSON `{"error_code": "...", "detail": "..."}`（非 JSON-RPC 格式，因为请求尚未进入 MCP 层）
         - 此阶段的 401 对 nanobot 而言是传输层错误，nanobot 应视为"网关配置错误"而非"工具调用失败"，不会重试
       - **MCP 工具执行阶段**（验签通过后，进入 MCP SDK 处理）：
         - 授权失败（`IDENTITY_NOT_BOUND` / `FORBIDDEN` / `OWNER_MISMATCH` / `UNKNOWN_SOURCE_SKILL` / `SKILL_TOOL_MISMATCH`）：HTTP **200** + JSON-RPC error response（`error.code = -32001`, `error.data.error_code = "..."`）
         - 业务错误（`NO_MATCHING_SKILL` 等）：HTTP **200** + JSON-RPC error response
         - 这遵循 JSON-RPC over HTTP 的标准约定：传输成功 = 200，业务错误在 body 内表达，确保 nanobot MCP 客户端能正确解析错误并向用户展示友好提示
       - **设计原则**：验签是传输层关切（HTTP 中间件），授权和业务错误是应用层关切（MCP SDK）。两层各用各的错误表达方式，避免 MCP 客户端将 403 误判为网络故障而触发无意义重试
   - `MCP_GATEWAY_SECRET` 仅存在于 nanobot 容器和 yxdp2 容器的环境变量中，不入库不入日志
   - **验签失败是硬拦截**：不返回任何工具列表，不执行任何操作
   - **验签失败必须落审计**：HTTP 中间件在返回 401 之前，必须写入 `mcp_audit_log`，记录：`im_platform`（从 `_meta` 尽力提取，解析失败填 `'unknown'`）、`im_user_id`（同上，填 `'unknown'`）、`mcp_tool_name`（从请求 body 尽力提取，失败填 `'unknown'`）、`result_status = 'auth_failed'`、`error_code`（`TIMESTAMP_EXPIRED` / `NONCE_REPLAYED` / `SIGNATURE_MISMATCH`）、`params_hash`（请求 body 的 SHA256）。**容错规则**：审计写入失败（DB 不可用等）不得改变鉴权结果，仍返回 HTTP 401，同时将写入失败记录到应用日志（`logger.error`）以便运维排查

4. **用户身份认证流程**：
   - nanobot 收到 IM 消息时，从平台 SDK 获取 `im_user_id`（飞书 open_id / 钉钉 staffId 由平台签发，nanobot 无法伪造）
   - MCP 调用时身份信息统一通过 `_meta` 字段传递（`_meta.im_platform` + `_meta.im_user_id`），**不使用其他载体**
   - yxdp2 MCP Server 从 `_meta` 提取身份，查 `im_user_bindings` 表，确认用户存在且有权限
   - **未绑定用户**：禁止调用任何 MCP 工具，返回引导绑定消息
   - **已绑定用户**：按 `role` 字段控制可调用的工具集

5. **对象级授权**（防止跨用户读取报告）：
   - **主体标识格式**：`owner_im_subject = "{im_platform}:{im_user_id}"`（如 `feishu:ou_xxx`、`dingtalk:staff_123`），避免跨平台 ID 碰撞
   - `create_review`：创建时自动记录 `owner_im_subject = f"{_meta.im_platform}:{_meta.im_user_id}"`
   - `get_review_status` / `get_review_report`：
     - 构造请求方 subject：`f"{_meta.im_platform}:{_meta.im_user_id}"`
     - 校验 `run.owner_im_subject == 请求方 subject`，通过 → 正常返回
     - `admin` 角色例外，可访问任意报告
     - `owner_im_subject IS NULL`（Web 端创建的历史 run）→ 仅 `admin` 可通过 IM 访问，普通 IM 用户返回 JSON-RPC error（`OWNER_MISMATCH`）
     - 其他情况 → JSON-RPC error（`OWNER_MISMATCH`），写审计日志（`access_denied=true`, `run_id=target_run_id`，请求方身份由 `im_platform` + `im_user_id` 两列记录）
   - 这是工具级权限之外的第二层校验，防止 IDOR 漏洞
   - **`owner_im_subject` 迁移规范**：
     - 列定义：`Column("owner_im_subject", String, nullable=True)` — **必须 nullable**，Web 端创建的 run 不含 IM 身份
     - 迁移 SQL：`ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS owner_im_subject VARCHAR`（加入 `database_pg.py` 的 `_migrations` 列表）
     - 历史数据回填：**不回填**。历史 run 的 `owner_im_subject` 保持 NULL，表示"非 IM 渠道创建"
     - Web 端创建链路不受影响：现有 `POST /reviews` API 不传此字段，列保持 NULL
     - 仅 MCP `create_review` 工具在创建时写入此字段

6. **审计记录**（新建 `mcp_audit_log` 表，不扩展 `audit_runs`）：
   - **不扩展 `audit_runs` 的原因**：现有 `audit_runs`（`database_pg.py:212`）的 `run_id`、`skill_version_bundle_json`、`kb_snapshot_id`、`model_name` 均为 NOT NULL，MCP 调用（如 `search_kb`、`list_skills`）不关联 review run，无法提供这些值，强行塞入会导致插入失败或脏占位数据。
   - **新表定义**（SQLAlchemy Core，与现有 `database_pg.py` 风格一致）：
     ```python
     mcp_audit_log = Table(
         "mcp_audit_log",
         metadata,
         Column("id", String, primary_key=True),            # 应用层生成（Python uuid4）
         Column("im_platform", String, nullable=False),     # 'feishu' | 'dingtalk'
         Column("im_user_id", String, nullable=False),      # 飞书 open_id / 钉钉 staffId
         Column("mcp_tool_name", String, nullable=False),   # 'create_review' | 'search_kb' | ...
         Column("params_hash", String, nullable=False),     # 正常调用：SHA256(canonical arguments JSON)；验签失败：SHA256(raw request body)
         Column("result_status", String, CheckConstraint("result_status IN ('ok', 'forbidden', 'auth_failed', 'error')"), nullable=False),
         Column("access_denied", Boolean, server_default="false"),  # IDOR 拒绝标记
         Column("run_id", String),                          # 仅 create_review/get_review_* 时有值
         Column("matched_skill_id", String),                # create_review 实际使用的 skill UUID
         Column("skill_match_method", String),              # 'explicit' | 'auto' | null（非 create_review 时为 null）
         Column("report_id", String),                       # 宽松模式推送报告时记录
         Column("recipient_im_id", String),                 # 宽松模式推送目标
         Column("error_code", String),                      # TIMESTAMP_EXPIRED / NONCE_REPLAYED / ... / null
         Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),  # TIMESTAMPTZ
         Index("idx_mcp_audit_im_user", "im_platform", "im_user_id"),
         Index("idx_mcp_audit_tool", "mcp_tool_name"),
         Index("idx_mcp_audit_run_id", "run_id"),
     )
     ```
   - `audit_runs` 保持不变，继续服务 review workflow 内部审计
   - **时间字段约定**：新建表统一使用 `DateTime(timezone=True)`（PostgreSQL `TIMESTAMPTZ`）；现有旧表保持 `String` 风格不回改，避免迁移风险
   - 两张表通过 `run_id` 可关联查询（当 MCP 调用触发了 review 时）

7. **实施阶段**：Phase 1（与 MCP Server 同步交付）
   - **状态：P0 实施项，设计已定义，代码未实现**
   - **前置依赖**：Redis（nonce 防重放需要），yxdp2 现有架构已用 Redis（arq worker），Phase 1 直接复用
   - DoD：
     - `backend/app/mcp/auth.py` — HMAC 验签（含 canonicalization）+ nonce 重放检测（Redis SET + TTL 5min）
     - `backend/app/mcp/identity.py` — im_user_bindings 查询 + 角色判定
     - `backend/app/mcp/object_acl.py` — 对象级授权（owner 校验 + admin 例外）
     - DB migration: `im_user_bindings` 新表 + `mcp_audit_log` 新表（含全部字段及索引）+ `review_runs` 表增加 `owner_im_subject` 字段
     - 验收命令：`python -m pytest backend/tests/unit/test_mcp_auth.py backend/tests/unit/test_mcp_identity.py backend/tests/unit/test_mcp_object_acl.py backend/tests/unit/test_mcp_tool_gate.py -v`

---

## 八、工具安全门禁（P0 — 必须落地）

### 原则

**默认禁用一切，白名单放行。** nanobot 内置的危险工具（shell、文件操作）在医疗场景中绝对禁止通过 IM 触发。

### 实现

1. **nanobot 配置层**（第一道门）：
   - `NANOBOT.md` 中显式禁用所有内置危险工具：
     ```markdown
     ## Disabled Tools
     - shell: DISABLED
     - file_write: DISABLED
     - file_delete: DISABLED
     ```
   - 仅保留 MCP 工具（指向 yxdp2 MCP Server）

2. **MCP Server 层**（第二道门）：
   - MCP Server 根据 `im_user_bindings.role` + 工具白名单配置，动态返回可用工具列表
   - 未在白名单中的工具对 nanobot 不可见（`list_tools` 不返回）
   - **`tools/call` 硬校验（强制条款）**：`list_tools` 过滤仅为 UX 优化，**不构成安全边界**。MCP Server 在每次 `tools/call` 执行前必须重新校验：① 全局白名单 ② 角色门控 ③ source_skill 矩阵。三项任一不通过 → 拒绝执行 + 返回 JSON-RPC error。禁止仅依赖 `list_tools` 隐藏来实现访问控制
   - 白名单分两层：**全局启用** + **角色门控**
     - 全局启用列表（初始部署模板）：`search_kb`, `create_review`, `get_review_status`, `get_review_report`, `run_general_task`（与路径 1 三个 skill 所需工具对齐）
     - `list_skills` 默认关闭，管理员按需开启
   - 角色门控（全局启用的工具仍需角色检查）：
     - `search_kb`：`viewer` 以上角色
     - `create_review`, `run_general_task`：`reviewer` 以上角色
     - `get_review_status`, `get_review_report`：`viewer` 以上角色
     - `list_skills`：`viewer` 以上角色（需先在全局启用列表中开启）
   - **调用来源校验（红线 #2 落地）**：
     - MCP `_meta` 中必须携带 `source_skill` 字段（nanobot 端填写当前激活的 skill 名称）
     - yxdp2 MCP Server 校验 `source_skill` 必须在允许列表内：`review-assistant` / `kb-search` / `general-task`
     - 未知 `source_skill` 或字段缺失 → JSON-RPC error（错误码 `UNKNOWN_SOURCE_SKILL`）
     - **威胁模型边界**：`source_skill` 是 nanobot 网关自声明的字符串标识，信任依赖于以下链条：
       - **外部伪造**：HMAC 签名覆盖 `source_skill`（见第七节 §3），无 `MCP_GATEWAY_SECRET` 不可伪造 → **已防御**
       - **网关内部冒充**（恶意/被注入 skill 使用合法名称）：当前方案不提供不可伪造的来源标识。此场景的前提是 nanobot 进程本身被入侵或注入恶意 skill，此时攻击者已在 nanobot 进程内，`MCP_GATEWAY_SECRET` 同样可被读取，任何基于共享密钥的方案均无法防御。**缓解措施**：nanobot 跑在独立容器中，skill 目录只读挂载（`docker --read-only`），skill 文件变更通过 CI/审批流程管控。若需升级到不可伪造标识，需引入进程级隔离（每个 skill 独立进程 + 独立密钥），当前阶段不做，列为 Phase 5 演进方向
       - **矩阵兜底**：即使名称被冒充，下方 source_skill → allowed_tools 矩阵仍限制每个名称只能访问特定工具，攻击面被约束在该 skill 的职责范围内
   - **source_skill → allowed_tools 强制矩阵**（最小权限约束）：
     | source_skill | 允许调用的 MCP 工具 |
     |---|---|
     | `review-assistant` | `create_review`, `get_review_status`, `get_review_report` |
     | `kb-search` | `search_kb` |
     | `general-task` | `run_general_task` |
     - MCP Server 在验签通过后、执行工具前，检查 `(source_skill, tool_name)` 是否在矩阵内
     - 不在矩阵内 → JSON-RPC error（错误码 `SKILL_TOOL_MISMATCH`）
     - 矩阵配置方式：代码内硬编码 dict，修改需代码变更+审批（不走运行时配置，防止意外放权）
     - 这确保即使 nanobot 存在同名 skill 或被注入 skill，每个 skill 也只能访问其职责范围内的工具

3. **验收测试**（Phase 1 交付条件）：
   - [ ] 测试：IM 发送 `"执行 ls -la"` → 不触发任何 shell 命令
   - [ ] 测试：未绑定用户调用 MCP 工具 → HTTP 200 + JSON-RPC error（`error.data.error_code == IDENTITY_NOT_BOUND`，消息体含引导绑定文案）
   - [ ] 测试：`viewer` 角色调用 `create_review` → JSON-RPC error（`error.data.error_code == FORBIDDEN`）
   - [ ] 测试：`reviewer` 角色调用 `create_review` → 正常执行
   - [ ] 测试：审计日志记录完整且可查询
   - [ ] 测试（IDOR）：用户 A 调用 `get_review_report` 读取用户 B 的报告 → JSON-RPC error（`OWNER_MISMATCH`），审计日志记录 `access_denied`
   - [ ] 测试（IDOR）：`admin` 角色调用 `get_review_report` 读取任意报告 → 正常返回
   - [ ] 测试（签名-key顺序）：同语义 JSON 参数但 key 顺序不同 → 签名一致（验证 canonicalization 正确性）
   - [ ] 测试（签名-过期）：`timestamp` 超出 ±300s 窗口 → HTTP **401** + `{"error_code": "TIMESTAMP_EXPIRED"}`，且 `mcp_audit_log` 新增一条 `result_status='auth_failed'` 记录
   - [ ] 测试（签名-重放）：同一 `nonce` 发送两次 → 第二次 HTTP **401** + `{"error_code": "NONCE_REPLAYED"}`，且 `mcp_audit_log` 新增一条 `result_status='auth_failed'` 记录
   - [ ] 测试（签名-不匹配）：篡改 `_meta.im_user_id` → HTTP **401** + `{"error_code": "SIGNATURE_MISMATCH"}`，且 `mcp_audit_log` 新增一条 `result_status='auth_failed'` 记录
   - [ ] 测试（签名-畸形请求）：发送非 JSON body（如纯文本 `"hello"`）→ HTTP **401**，且 `mcp_audit_log` 新增一条记录：`mcp_tool_name='unknown'`、`im_platform='unknown'`、`im_user_id='unknown'`、`result_status='auth_failed'`
   - [ ] 测试（签名-审计容错）：mock DB 写入失败（如连接超时），发送合法但签名错误的请求 → 仍返回 HTTP **401**（不变为 500），应用日志记录审计写入失败
   - [ ] 测试（来源校验）：`_meta.source_skill = "unknown-skill"` 调 `create_review` → JSON-RPC error（`error.data.error_code == UNKNOWN_SOURCE_SKILL`）
   - [ ] 测试（来源校验）：`_meta.source_skill` 缺失 → JSON-RPC error（`error.data.error_code == UNKNOWN_SOURCE_SKILL`）
   - [ ] 测试（矩阵越权）：`source_skill = "kb-search"` 调用 `create_review` → JSON-RPC error（`error.data.error_code == SKILL_TOOL_MISMATCH`）
   - [ ] 测试（矩阵越权）：`source_skill = "general-task"` 调用 `get_review_report` → JSON-RPC error（`error.data.error_code == SKILL_TOOL_MISMATCH`）

---

## 九、红线

1. **禁止** nanobot 绕过 yxdp2 证据门控直接生成医疗结论
2. **禁止** 外部 skill 进入 `medical_strict` 执行路径
3. ~~**禁止** 医疗审评报告在 IM 侧存储~~ → 改为由 `IM_REPORT_STRICT_MODE` 开关控制（见第五节）
4. **禁止** nanobot 直接访问 yxdp2 数据库（只通过 API/MCP）
5. **禁止** nanobot 内置危险工具（shell / file_write / file_delete）在 IM 网关可用（`web_search` 等安全只读工具允许开放，见 canonical 文件）
6. **禁止** 未绑定身份的 IM 用户调用任何 MCP 工具（见第七节）
7. **禁止** nanobot 直连 yxdp2 业务 API（如 `POST /reviews`），所有调用必须走 MCP 工具（统一鉴权/审计链路）

---

## 十、实施路径建议

### Phase 1: MCP Bridge + 身份 + 门禁（2 周）
- **前置依赖**：Redis（复用现有 arq worker 的 Redis 实例，nonce 防重放需要）
- 在 yxdp2 中新建 `backend/app/mcp/` 目录
- 实现 MCP Server，暴露全部 6 个工具：`search_kb`、`list_skills`、`run_general_task`、`create_review`、`get_review_status`、`get_review_report`
- 实现 HMAC 服务间鉴权（含 canonicalization 规范，见第七节 §3）
- 实现 `im_user_bindings` 表 + 身份映射查询（见第七节 §4）
- 实现对象级授权：owner 校验 + admin 例外（见第七节 §5）
- 实现工具白名单 + 角色权限过滤（见第八节）
- 实现审计日志写入
- 单元测试验证工具调用 + 门禁验收测试（第八节 checklist）+ 对象级授权测试

### Phase 2: nanobot 部署 + IM 接入（1 周）
- `pip install nanobot-ai`，配置 Qwen 作为 LLM provider
- `NANOBOT.md` 中显式禁用 shell/文件操作等内置危险工具
- 配置飞书/钉钉 channel（WebSocket 长连接）
- 验证基础 LLM 对话能力
- 验证 MCP 连接 yxdp2 Server

### Phase 3: nanobot Skill + IM 功能开发（1-2 周）
- 创建 3 个薄路由 skill：`review-assistant`、`kb-search`、`general-task`（见第二节 §2）
- nanobot skill 只做意图路由，不映射 yxdp2 具体 skill
- 实现 SSE → IM 消息的进度推送桥接（协议见下方）
- 实现 `IM_REPORT_STRICT_MODE` 开关逻辑
- 实现医疗意图硬拦截规则（nanobot system prompt 注入）
- 管理后台 UI：IM 能力配置页面（方案 B 前端部分）

#### SSE → IM 桥接协议（Phase 3 前置定义）

**事件类型映射**：
| yxdp2 SSE 事件 | IM 推送动作 | 去重/幂等 |
|----------------|------------|----------|
| `progress` (node_name, pct) | 更新 IM 消息卡片进度条（合并相邻 <3s 的事件） | 按 `run_id` + `node_name` 去重 |
| `finding` (finding_id, summary) | 追加到卡片 findings 列表 | 按 `finding_id` 幂等 |
| `completed` (report_id) | 发送最终报告摘要/文件（按 strict_mode） | 按 `report_id` 幂等 |
| `error` (error_code, message) | 推送错误通知 | 按 `run_id` + `error_code` 幂等 |

**幂等键**：`{run_id}:{event_type}:{entity_id}`，存 Redis SET，TTL = 1 小时

**超时策略**：
- SSE 连接超时：30 秒无事件 → 发送心跳 ping
- 审评总超时：5 分钟无 `completed`/`error` → 向 IM 推送"审评超时，请在 Web 端查看"
- SSE 连接断开重试：指数退避，最多 3 次（1s → 2s → 4s），之后放弃并通知用户

**失败处理**：
- IM 推送失败（飞书/钉钉 API 5xx）：重试 3 次，间隔 2s
- IM 推送失败且重试耗尽：记录到 `mcp_audit_log`，不阻塞审评流程

### Phase 4: 生产加固 + 升级策略（1-2 周）
- Docker Compose 编排（nanobot + yxdp2 backend + PG + Qdrant + Redis）
- nanobot 会话持久化：配置 `NANOBOT_DATA_DIR` 指向加密卷，或禁用会话持久化
- 内网部署文档
- 端到端集成测试（含门禁、审计、身份映射）

#### nanobot 升级策略

**版本管理**：
- `requirements.txt` / `pyproject.toml` 中 pin `nanobot-ai==0.1.4.post3`
- 每季度评估上游 changelog，决定是否升级

**升级影响面分析**：
| nanobot 更新类型 | 对 yxdp2 的影响 | 升级动作 |
|-----------------|----------------|---------|
| IM SDK 适配（飞书/钉钉 API 变更） | 零影响 — nanobot 内部消化 | 直接升级 |
| LLM provider 新增/调整 | 零影响 — nanobot 配置层 | 直接升级 |
| Agent loop 内部重构 | 零影响 — MCP 协议不变 | 直接升级 |
| MCP client 实现变更 | 可能影响 — 协议行为变化 | 需回归测试 |
| Skill/工具系统 API 变更 | 可能影响 — SKILL.md 格式 | 需改 skill 定义 |
| 配置文件格式变更（NANOBOT.md） | 需适配 — 管理后台配置生成依赖格式 | 需改配置生成逻辑 |

**最大耦合点**：方案 B 中 yxdp2 管理后台生成 nanobot 配置文件。如果 nanobot 改了配置格式，生成逻辑要跟着改。

**缓解措施**：
1. **配置生成版本适配层**：`backend/app/mcp/nanobot_config.py` 中按 nanobot 版本号分支输出不同格式，避免硬编码单一格式
2. **升级前自动回归脚本**：`scripts/nanobot_upgrade_check.sh`，内容包括：
   - 在隔离环境安装新版 nanobot
   - 跑全部 MCP 工具调用测试（6 个工具 × 正常/异常用例）
   - 跑门禁验收测试（第八节全部 20 项 checklist，含 IDOR + 签名安全 + 来源校验用例）
   - 跑 SSE→IM 桥接测试
   - 全部 pass 才允许更新 pin 版本号
3. **回滚方案**：Docker image 打 tag，升级失败时 `docker-compose` 回退到上一个 image

---

## 十一、验证方式

```bash
# 1. 安装 nanobot
pip install nanobot-ai
nanobot onboard  # 配置 LLM + 飞书/钉钉

# 2. 启动 yxdp2 MCP Server
cd backend && python -m app.mcp.server

# 3. 启动 nanobot gateway
nanobot gateway  # 连接 IM 平台

# 4. 测试路径 A：IM 发送 "你好" → 收到 LLM 回复
# 5. 测试路径 B：IM 发送 "搜索阿莫西林用药指南" → 收到 KB 搜索结果
# 6. 测试路径 C：IM 发送处方图片 + "请审评" → 收到审评进度 + 报告摘要
```

---

## 十二、决策记录与待讨论问题

### 已锁定决策（仅留存记录，不需再讨论）

1. **MCP Server 实现方式** → `mcp` Python SDK + Streamable HTTP transport（见第七节 §2）
2. **SSE → IM 桥接** → 协议已定义（见 Phase 3 小节：4 种事件映射 + 幂等键 + 超时策略 + 失败重试），代码待实现
3. **认证与权限** → 第七节 P0 实施项。完整验收命令：`python -m pytest backend/tests/unit/test_mcp_auth.py backend/tests/unit/test_mcp_identity.py backend/tests/unit/test_mcp_object_acl.py backend/tests/unit/test_mcp_tool_gate.py -v`
4. **分离 vs 耦合架构** → 已锁定方案 B（yxdp2 管理后台统一管控）
5. **IM 能力白名单** → 第八节 P0 实施项。验收测试分布：
   - `test_mcp_tool_gate.py`：shell 拦截、未绑定用户 JSON-RPC error、viewer/reviewer 角色权限、审计日志完整性、来源校验（unknown skill + 缺失）、矩阵越权（kb-search→create_review + general-task→get_review_report）（9 项）
   - `test_mcp_auth.py`：签名 canonicalization（key 顺序）、timestamp 过期 HTTP 401、nonce 重放 HTTP 401、签名不匹配 HTTP 401、畸形请求体 HTTP 401、审计容错（mock DB fail）（6 项）
   - `test_mcp_object_acl.py`：IDOR 越权 JSON-RPC error、admin 例外访问（2 项）

### 仍需讨论

1. **医疗数据合规**：`IM_REPORT_STRICT_MODE` 默认值和 UI 交互仍需讨论。宽松模式下，完整报告文件是否应设置自动过期？
2. **nanobot 版本锁定策略**：27k stars 项目迭代快，建议 pin 到 `v0.1.4.post3`，每季度评估升级。是否同意？

---

Sources:
- [HKUDS/nanobot - GitHub](https://github.com/HKUDS/nanobot)
- [nanobot README](https://github.com/HKUDS/nanobot/blob/main/README.md)
- [nanobot 官网](https://nanobot.club/index.html)
- [nanobot Roadmap](https://github.com/HKUDS/nanobot/discussions/431)

---

## 十三、Codex 评审记录

经 Codex 多轮评审（31 项 P0/P1/P2），所有约束已写入正文对应章节。评审结论：

- 项目可进入开发，所有硬约束已纳入正文 + DoD + 验收测试（20 项 checklist）。
- 医疗拦截先走 Prompt 级（临时方案，用户已同意）；升级触发条件：外网部署 / 多租户 / 跨机构。

完整评审历史追溯 → [`tasks/nanobot-integration-codex-review-log.md`](./nanobot-integration-codex-review-log.md)
