# Plan: Skill 语义匹配与 HTML Artifact 渲染增强

## Context

当前有两类问题，需要分别修复，但不能再用一个"混合补丁"把它们硬绑在一起：

1. Skill 自动匹配对中文 query 的词法理解过弱。
   当前 `backend/app/services/general_task_service.py` 中 `_tokenize` 采用"英文单词 + 中文单字"切分，导致 `"波音737介绍PPT"`、`"学术汇报幻灯片"`、`"公文模板"` 这类 query 的区分度不足，容易把应命中的 PPT skill 误选成公文类 skill。

2. HTML artifact 渲染体验不足。
   当前 `frontend/src/components/chat/wrapHtmlArtifact.ts` 对 iframe 内容采用严格 CSP，聊天卡片和面板里的 HTML artifact 也缺少幻灯片导航和动态高度同步，PPT 类 artifact 体验较差。

**原始用户场景**：用户在 Chat 中要求创建波音737 PPT，skill 匹配选错（选了「公文生成A」而非「学术演讲PPT制作」），且 skill 通过 sandbox 生成的 HTML 引用了 Tailwind CDN 等外部资源，被 CSP 拦截导致样式/交互全坏。

**关键发现**：聊天接口的 `_ARTIFACT_INSTRUCTION`（`chat.py:156-172`）要求 CSS/JS 内联、禁止外部 URL，但此指令**仅约束 chat LLM 直出 artifact**。通过 `run_skill` → sandbox 路径生成的 HTML **不受该指令约束**（sandbox 系统指令 `general_agent_runtime_service.py:342-357` 无任何 HTML 自包含规则）。

---

## Goals

- 修复中文 skill 匹配误判，提升自动路由准确率。
- 保持现有"无匹配则回 recency"的稳定语义。
- **闭环原始用户问题**：确保 skill-generated HTML artifact 要么按自包含协议正常渲染，要么在检测到非内联依赖时安全降级，不再出现"坏掉的 interactive 预览"。
- 为 HTML 幻灯片 artifact 提供翻页、页码和动态高度同步。
- 保持现有 iframe 安全边界，不默认放开任意第三方网络访问。

## Non-Goals

- 不把 `list_general_skills(query=...)` 升级成语义搜索。
- 不在本批次默认支持 `tailwind CDN / jsdelivr / unpkg / 外部图片` 等任意第三方资源。
- 不引入 `allow-same-origin`。

---

## Part 1: Skill 自动匹配增强

### 现状问题

当前 skill 匹配链路有两个共享约束，不能被语义分数直接打破：

- `backend/app/services/general_task_service.py` 中 `list_general_skills(query=...)` 依赖 `_score > 0` 过滤候选。
- `backend/app/services/general_task_service.py` 中 `_resolve_general_skill()` 依赖 `_score == 0` 触发 `auto_recency`。

如果直接把 cosine similarity 混进现有 `_score`：

- 无匹配 query 可能不再回退 recency
- skill 列表搜索可能从"空结果"变成"全都沾边"

因此，必须把"是否命中"与"命中后如何排序"拆成两个阶段。

### 设计原则

1. lexical gate 决定"是否有匹配候选"。
2. semantic rerank 只能对 lexical 候选重排，不能把无关 skill 拉进候选集。
3. 只有真实 embedding 可参与 rerank；placeholder / fallback embedding 一律视为不可用。
4. `list_general_skills()` 与 `_resolve_general_skill()` 必须保持不同语义：
   - 列表搜索：lexical-only
   - 自动路由：lexical gate + optional semantic rerank

### 方案

#### 1a. 用 jieba 替换中文单字切分

修改 `_tokenize`：

- 中文使用 `jieba` 分词。
- 英文、数字、英数混合 token 保留。
- 保留关键缩写和型号，例如 `PPT`、`PDF`、`HTML`、`A4`、`737`、`C++`。
- 使用 skill matching 专用 stopwords，不直接复用 NER stopwords。
- 不采用"所有中文 token 最小 2 字"的硬规则，避免误删关键短词；改为：
  - 过滤纯噪声单字
  - 保留显式白名单缩写 / 数字型号 / 英数混合 token

预期样例：

- `"波音737介绍PPT"` -> `波音 / 737 / 介绍 / PPT`
- `"提取PDF文本"` -> `提取 / PDF / 文本`
- `"A4公文模板"` -> `A4 / 公文 / 模板`
- `"C++代码审查"` -> `C++ / 代码 / 审查`

#### 1b. 拆成 lexical gate 和 semantic rerank

重构 `_rank_skills` 的职责，不再让单一 `_score` 同时承担"命中判定"和"排序分"。

**lexical 命中判定规则（冻结）：**
- stopwords 过滤后，query 中至少 1 个非停用 token 在 skill 匹配文档中出现
- 即 `lexical_score > 0`（BM25 分数 > 0 意味着至少有一个有效 token 命中）
- `list_general_skills(query=...)` 和 `_resolve_general_skill()` 共用此判定

**内部匹配结果字段：**

- `lexical_score` — BM25 分数，用于命中判定和列表排序
- `semantic_score` — cosine similarity，仅 rerank 使用
- `ranking_score` — 综合分，仅 lexical 候选间排序使用

注：`match_confidence` 和 `match_reason` 仅写入 trace/log，不对外暴露 API，不扩大实现范围。

执行流程：

1. 对 query 执行 `_tokenize`。
2. 对每个 skill 候选构造统一的匹配文档：
   - `skill_name`
   - `display_name`
   - `display_description`
   - `clinical_intent`
   - `tags`
3. 用现有 BM25 风格逻辑计算 `lexical_score`。
4. 用 `lexical_score > 0` 做命中判定。
5. 只有 lexical 命中的 top-k 候选进入 semantic rerank。
6. 最终只用 `ranking_score` 决定 lexical 候选之间的先后顺序。

约束：

- `list_general_skills(query=...)` 只看 `lexical_score`，无 lexical 命中时返回空列表。
- `_resolve_general_skill()` 在 lexical 无命中时必须继续返回 `auto_recency`。
- semantic rerank 不允许改变"是否命中"的结论。

#### 1c. 新增 `embed_texts_with_status()` 接口

当前 `embed_texts()` 在失败场景静默返回 hash placeholder embedding，调用方无法区分真实结果和降级结果。

**方案：在 `backend/app/llm/embedding.py` 新增函数：**

```python
def embed_texts_with_status(
    texts: list[str], *, model: str | None = None, timeout: float | None = None
) -> tuple[list[list[float]], str]:
    """返回 (vectors, status)。
    status: "remote_ok" | "timeout" | "error" | "placeholder"
    返回顺序固定为 (vectors, status)，与类型标注一致。
    """
```

实现逻辑（返回顺序统一为 `(vectors, status)`）：
- 调用 OpenAI-compatible API 成功 → `(vectors, "remote_ok")`
- `httpx.TimeoutException` → `(placeholder_vectors, "timeout")`
- 其他异常 → `(placeholder_vectors, "error")`
- API 不可用（无 base_url 等） → `(hash_vectors, "placeholder")`

skill matching 只走此新接口。原有 `embed_texts()` 保持不变，不影响 KB retrieval 等其他调用方。

**实现约束（冻结）：**

- `embed_texts_with_status()` **不能**简单包装现有 `embed_texts()` 再从返回向量反推状态。
- 原因是 `embed_texts()` 已经吞掉了大部分失败原因并返回 placeholder vectors，调用方无法再可靠区分 `remote_ok / error / placeholder`。
- 因此 `embed_texts_with_status()` 必须直接掌握底层 HTTP 调用结果和异常分支，或把底层请求逻辑抽到共享私有 helper，再分别供 `embed_texts()` 和 `embed_texts_with_status()` 调用。

启用规则：

- 只有 `remote_ok` 时才计算 `semantic_score`
- `timeout / error / placeholder` 全部退回 lexical-only，log warning
- 不允许 placeholder embedding 参与排序

#### 1d. 语义层只 rerank lexical top-k

避免"query 对所有 skill 全量 embedding"成为默认路径。

- semantic rerank 只对 lexical top-k 候选执行，`k = 10`（固定值）
- skill-match embedding timeout：`1.5s`（固定值）
- skill embedding 进程内缓存键使用 `skill_id + updated_at`
  - 这样 skill 更新后无需额外"自动失效事件"
- query embedding 仅单次请求内复用

#### 1e. 归一化与排序规则（冻结）

- `lexical_norm = lexical_score / max_lexical_score_in_candidates`（若 max 为 0 则 lexical_norm = 0）
- cosine 相似度按 `semantic_norm = max(cosine_sim, 0.0)` 处理
- `ranking_score = 0.4 * lexical_norm + 0.6 * semantic_norm`
- `ranking_score` 只用于 lexical 候选间排序
- no-match 判定不看 `ranking_score`
- lexical tie 仍按 `updated_at` 兜底排序

### 可观测性

新增日志字段（仅写 logger.info / trace，不对外暴露）：

- `skill_match_mode`: `lexical_only` / `lexical_plus_semantic` / `recency_fallback`
- `lexical_candidate_count`
- `semantic_rerank_count`
- `embedding_status`: `remote_ok` / `timeout` / `error` / `placeholder`
- `selected_skill_id`

### Rollout 配置（冻结）

**配置项（在 `backend/app/core/config.py` 新增，可通过环境变量覆盖）：**

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `SKILL_MATCH_SEMANTIC_RERANK` | `true` | semantic rerank 总开关，关闭后回退到纯 jieba lexical |

**冻结常量（硬编码在 `general_task_service.py` 中，不暴露为配置项）：**

| 常量 | 值 | 说明 |
|------|------|------|
| `_SKILL_EMBED_TIMEOUT` | `1.5` | embedding 调用超时（秒） |
| `_SKILL_RERANK_TOP_K` | `10` | lexical top-k 进入 rerank |

### 改动文件

| 文件 | 改动 |
|------|------|
| `backend/app/services/general_task_service.py` | jieba 分词、lexical gate、semantic rerank、结构化匹配字段 |
| `backend/app/llm/embedding.py` | 新增 `embed_texts_with_status()` |
| `backend/app/core/config.py` | 新增 `skill_match_semantic_rerank` 配置项 |
| `backend/tests/unit/test_general_skill_matching.py` | 更新 tokenize 预期，新增 PPT vs 公文、无匹配回退、placeholder/timeout 降级、list query lexical-only 测试 |

---

## Part 2: HTML Artifact 渲染增强

### 现状问题

当前 HTML artifact 渲染的真实问题分成两层：

1. 运行时体验问题：
   - 没有幻灯片翻页
   - 没有页码
   - iframe 高度固定，卡片和面板都不适配内容

2. 外部资源问题：
   - 当前 CSP 会拦截任意第三方资源
   - 平台协议要求 artifact 必须自包含，不应依赖外部 CDN
   - 但 sandbox 路径缺少自包含约束，导致 skill 生成的 HTML 仍可能引用外部 CDN

### 设计原则

1. 默认 HTML artifact 继续按"自包含"协议执行。
2. 运行时增强优先解决导航和高度，不默认新增外部网络能力。
3. `ArtifactCard` 和 `ArtifactPanel` 需要共享同一套 iframe runtime 协议。
4. 普通 HTML artifact 不应被误判成 slides。

### 方案

#### 2a. 补齐 sandbox 路径的自包含约束（P0 闭环）

**问题**：`_ARTIFACT_INSTRUCTION`（`chat.py:156-172`）仅约束 chat 直出 artifact。sandbox 系统指令（`general_agent_runtime_service.py:342-357`）无任何 HTML 自包含规则，导致 skill 生成的 HTML 自由引用外部 CDN → 被 CSP 拦截 → 样式全坏。

**方案：两层防御 — prompt 约束 + 输出侧强制校验**

**第一层：prompt 约束（尽力而为）**

在 `general_agent_runtime_service.py` 的 sandbox 系统指令中追加 HTML 输出规则：

```
## HTML 输出规则
如果生成 HTML 文件到 /output 或输出 HTML 内容：
- 禁止引用外部 URL（CDN、远程图片、fetch 等），运行时环境不保证外部网络可用
- 所有 CSS 必须用 <style> 内联
- 所有 JS 必须用 <script> 内联
- 图片使用 SVG 内联或 data: URI
- 如需生成幻灯片/PPT 样式的 HTML，在 <body> 标签上添加 data-artifact-mode="slides"，每页用 <section class="slide"> 包裹
```

**第二层：输出侧强制校验（保底）**

prompt 约束不能保证 LLM 100% 遵守。必须在渲染前增加**非内联依赖检测**。检测目标不是“只拦 `http://` / `https://`”，而是**凡是依赖当前 artifact 之外的资源或网络请求，都视为不可安全交互预览**。

在 `frontend/src/components/chat/` 新增 `detectExternalResources.ts`：

```typescript
function isNonInlineAssetUrl(url: string): boolean {
  // 允许：空值、#anchor、data:、blob:、about:blank
  // 视为外部依赖：http(s)://、//cdn...、/foo.css、./foo.css、../foo.css 等
}

export function hasExternalResources(html: string): boolean {
  // 1. DOMParser 扫描资源属性：
  //    script[src], link[href], img[src|srcset], source[src|srcset],
  //    iframe[src], video[src|poster], audio[src]
  // 2. <style> / style="" 扫描：
  //    url(...), @import
  // 3. <script> 文本扫描网络 API：
  //    fetch(, XMLHttpRequest, navigator.sendBeacon, WebSocket,
  //    EventSource, new Image().src=, 动态 script/link 注入
}
```

**检测边界（冻结）：**

- 任何 `http://`、`https://`、`//cdn...` 协议相对 URL 都算外部依赖。
- 任何相对路径资源 `/foo.css`、`./foo.css`、`../foo.css` 也算外部依赖。
  - 原因：artifact iframe 没有稳定的宿主静态资源根路径，渲染同样会失败。
- 资源属性包括但不限于：
  - `script[src]`
  - `link[href]`
  - `img[src|srcset]`
  - `source[src|srcset]`
  - `iframe[src]`
  - `video[src|poster]`
  - `audio[src]`
- CSS 检测包括：
  - `url(...)`
  - `@import`
- JS 文本检测包括：
  - `fetch(`
  - `XMLHttpRequest`
  - `navigator.sendBeacon`
  - `WebSocket`
  - `EventSource`
  - `new Image().src =`
  - 动态创建 `<script>` / `<link>` 并赋 `src` / `href`
- 不计入外部依赖的仅限：
  - `data:`
  - `blob:`
  - `about:blank`
  - `#anchor`

在 `ArtifactCard.tsx` 渲染决策中接入：

- `hasExternalResources(content)` 为 `true` 时：
  - 不渲染为 interactive iframe
  - 降级为代码块展示 + 黄色警告 banner：「此内容引用了外部资源，无法交互预览」
  - 保留"查看源码"和导出功能
- `hasExternalResources(content)` 为 `false` 时：正常渲染为 interactive iframe

`ArtifactPanel.tsx` 同样接入此检测，行为一致。

**不修改 CSP**。`wrapHtmlArtifact.ts` 保持现有安全默认值。

#### 2b. 同步更新 chat 直出路径的 artifact 指令

在 `chat.py` 的 `_ARTIFACT_INSTRUCTION` 中追加 slide 协议：

```
- 如需生成幻灯片/PPT 样式的内容，在最外层元素上添加 data-artifact-mode="slides" 属性，每页用 <section class="slide"> 包裹
```

这样两条路径（chat 直出 + skill sandbox）的 slide 生产端协议一致。

#### 2c. 注入受控 slide runtime

在 `wrapHtmlArtifact.ts` 的 `</body>` 前注入通用 runtime，负责：

- slide mode 检测
- 上一页 / 下一页切换
- 左右方向键翻页
- 当前页 / 总页数显示
- 内容高度测量
- `postMessage` 向父页面同步状态

runtime 要求：

- 幂等，重复注入不重复绑定事件
- 不修改非 slide artifact 的 DOM 结构
- 保留当前 iframe 内阻止自导航的逻辑

#### 2d. slide mode 检测规则（冻结）

检测优先级从"显式协议"开始，启发式只做兜底：

1. **显式标记（最高优先级）**：
   - `<body data-artifact-mode="slides">` 或 `[data-artifact-mode="slides"]`
   - 或根节点 `[data-artifact-slides]`
   - → 直接进入 slide mode，选择器优先用 `section.slide, .slide`；找不到时回退到顶层 `> section`（仅直接子 section，避免嵌套语义 section 被误分页）
2. **高置信度启发式**：
   - `.slide` / `[data-slide]` / `.swiper-slide` 元素数量 >= 2
   - → 进入 slide mode
3. **低置信度兜底**：
   - 顶层 `<section>`（非嵌套）数量 >= 3
   - 且页面不存在已知自带幻灯片 runtime 标记（如 reveal.js 的 `.reveal`）
   - → 进入 slide mode

未匹配任何规则 → 不注入导航 UI，不修改 DOM。

#### 2e. `postMessage` 协议（冻结）

**消息格式：**

```typescript
interface ArtifactMessage {
  type: "artifact:ready" | "artifact:resize" | "artifact:slide-change";
  height: number;        // document.body.scrollHeight
  slideIndex?: number;   // 当前页（0-based），仅 slide-change 时
  slideCount?: number;   // 总页数，仅 slide-change 时
}
```

**iframe → parent 发送：**
- `artifact:ready` — DOM 加载完成时发送一次，包含初始 height
- `artifact:resize` — `ResizeObserver` 监测到 body 高度变化时发送
- `artifact:slide-change` — slide 切换时发送，包含 slideIndex / slideCount

**parent 端安全约束：**
- 必须校验 `event.source === iframeRef.current.contentWindow`，防止多 iframe 串扰
- 必须校验 `event.data.type` 以 `"artifact:"` 开头
- height 做 clamp：`Math.min(Math.max(height, 200), 2000)`（最小 200px，最大 2000px）
- 卡片默认高度 `520px`，收到 `artifact:resize` 后更新
- 面板保留 `min-h-[400px]`，以运行时高度同步为主

#### 2f. ArtifactCard 和 ArtifactPanel 共享逻辑

提取共享 hook `useArtifactMessaging(iframeRef)` 处理：
- `message` 事件监听 + source 校验
- height state 管理 + clamp
- slide state 管理（currentSlide / totalSlides）
- 清理逻辑（组件卸载时 removeEventListener）

`ArtifactCard.tsx` 和 `ArtifactPanel.tsx` 都使用此 hook，避免逻辑重复。

### 改动文件

| 文件 | 改动 |
|------|------|
| `backend/app/services/general_agent_runtime_service.py` | sandbox 系统指令追加 HTML 自包含规则 + slide 协议 |
| `backend/app/api/v1/chat.py` | `_ARTIFACT_INSTRUCTION` 追加 slide 生产端协议 |
| `backend/tests/unit/test_deep_agent_runtime.py` | 断言 sandbox 指令包含 HTML 自包含规则 + slide 协议 |
| `backend/tests/unit/test_chat_artifact_prompt.py` | 断言 `_ARTIFACT_INSTRUCTION` 包含自包含要求 + slide 协议 |
| `frontend/src/components/chat/wrapHtmlArtifact.ts` | 保持收敛 CSP、注入 slide runtime + postMessage 发送逻辑；签名改为 `wrapHtmlArtifact(body, opts?: { slidesEnabled })` |
| `frontend/src/components/chat/detectExternalResources.ts` | 新增外部资源检测函数 `hasExternalResources()` |
| `frontend/src/components/chat/ArtifactCard.tsx` | 默认高度 520px、接入 `useArtifactMessaging` hook、外部资源检测降级 |
| `frontend/src/components/chat/ArtifactPanel.tsx` | 接入 `useArtifactMessaging` hook、外部资源检测降级 |
| `frontend/src/components/chat/useArtifactMessaging.ts` | 新增共享 hook（postMessage 监听、source 校验、height clamp、slide state） |

---

## Rollout 与回滚

### 交付拆分

拆成两个 PR，降低单次交付风险：

- **PR1: Part 1** — jieba 分词 + lexical gate + semantic rerank + `embed_texts_with_status` + 测试
- **PR2: Part 2** — sandbox HTML 约束 + slide 生产端协议 + slide runtime + postMessage 高度同步 + 前端改动

PR1 和 PR2 无代码依赖，可并行开发，独立验收。

### Skill 匹配

- `SKILL_MATCH_SEMANTIC_RERANK=false` 可立即关闭 semantic rerank，仅保留 jieba lexical gate
- 若线上出现误命中增加，先关闭此开关观察

### Artifact runtime

- slide runtime kill switch：由父应用控制，`wrapHtmlArtifact(body, { slidesEnabled: boolean })` 接受显式参数
- React 层通过 feature flag 或 prop 决定是否传入 `slidesEnabled: true`
- `slidesEnabled: false` 时，`wrapHtmlArtifact` 不注入 slide runtime 和 postMessage 逻辑，只保留原有安全脚本
- 若出现误判或高度抖动，修改调用方传入 `slidesEnabled: false` 即可立即回退

---

## 降级策略

### Skill 匹配

- lexical 无命中：
  - `_resolve_general_skill()` -> `auto_recency`
  - `list_general_skills(query)` -> 空列表
- embedding `timeout / error / placeholder`：
  - 严格退回 lexical-only，log warning

### Artifact 渲染

- 非 slide artifact：
  - 不显示导航 UI
- 未收到 `artifact:resize`：
  - 使用默认高度（卡片 520px，面板 min-h-400px）
- 非内联依赖：
  - 前端 `hasExternalResources()` 检测到非内联依赖 → 降级为代码块 + 警告
  - 未检测到 → 正常渲染，CSP 作为最后一道防线

---

## 验证

### Backend

运行：

`python3 -m unittest backend.tests.unit.test_general_skill_matching -v`

以及 prompt 回归测试：

`python3 -m unittest backend.tests.unit.test_deep_agent_runtime -v`

`python3 -m unittest backend.tests.unit.test_chat_artifact_prompt -v`

至少覆盖以下测试：

1. `_tokenize`
   - 中文词语分词
   - 中英混合
   - 数字型号
   - 缩写与特殊 token
2. lexical gate
   - `"提取PDF文本"` 命中 PDF skill
   - `"设计海报"` 命中设计类 skill
   - `"波音737介绍PPT"` 命中 PPT 类 skill
3. no-match 与泛词测试
   - 完全无关 query 继续走 `auto_recency`
   - `"生成一个模板"` — 泛词，不应误命中特定 skill（验证走 `auto_recency` 或返回合理结果）
   - `"帮我处理文档"` — 泛词，不应因"文"字匹配全部 skill
   - `"做个东西"` — 极泛词，应走 `auto_recency`
4. semantic fallback
   - `embed_texts_with_status` 返回 `timeout` → lexical-only
   - `embed_texts_with_status` 返回 `error` → lexical-only
   - `embed_texts_with_status` 返回 `placeholder` → lexical-only
5. `list_general_skills(query)`
   - 无 lexical 命中时返回空列表
   - 不因 semantic 分数误保留候选
6. `SKILL_MATCH_SEMANTIC_RERANK=false`
   - 所有匹配走纯 lexical，无 embedding 调用
7. prompt 回归测试
   - sandbox 系统指令包含 HTML 自包含规则 + slide 协议
   - `_ARTIFACT_INSTRUCTION` 包含“禁止外部 URL”与 slide 生产端规则

### Frontend

至少覆盖以下验证：

1. 多页 slide artifact（手工验证 + 最小自动化脚本）
   - 卡片中可翻页
   - 面板中可翻页
   - 左右方向键可用
   - 页码正确
   - `postMessage` source 校验：同页面多个 artifact iframe 不串扰
2. 普通 HTML artifact
   - 不显示 slide 导航
   - 3 个 `<section>` 的普通文章不应误判（需无显式 slide 标记）
3. 动态高度
   - 长内容高度被上调（不超过 2000px clamp）
   - 短内容不会出现明显大面积留白（不低于 200px clamp）
   - 未收到 postMessage 时使用默认高度
4. 安全回归
   - 默认第三方资源仍被拦截
   - iframe 仍不可跳转父页面
   - 不引入 `allow-same-origin`
5. 外部资源检测（P0 失败路径）
   - HTML 含 `<script src="https://cdn.tailwindcss.com">` → 降级为代码块 + 警告 banner
   - HTML 含 `<link href="https://cdnjs.cloudflare.com/...">` → 同上
   - HTML 含 `<script src=\"//cdn.example.com/app.js\">` → 同上
   - HTML 含 `<img src=\"/assets/logo.png\">` 或 `./logo.png` → 同上
   - HTML 含 `url(https://...)` CSS 引用 → 同上
   - HTML 含 `@import "https://fonts.googleapis.com/..."` → 同上
   - HTML 含 `fetch("https://api.example.com")` / `new Image().src = "https://..."` → 同上
   - 纯内联 HTML → 正常渲染为 interactive iframe
6. kill switch
   - `wrapHtmlArtifact(body, { slidesEnabled: false })` 时不注入 slide runtime

### 自动化测试入口

- **Backend**：`backend/tests/unit/test_general_skill_matching.py`（单元测试）
- **Backend prompt 回归**：
  1. `backend/tests/unit/test_deep_agent_runtime.py`：
     - sandbox system instructions 包含 HTML 自包含规则
     - sandbox system instructions 包含 slide 生产端协议
  2. `backend/tests/unit/test_chat_artifact_prompt.py`：
     - `_ARTIFACT_INSTRUCTION` 包含“禁止外部 URL”
     - `_ARTIFACT_INSTRUCTION` 包含 `data-artifact-mode="slides"` 协议
- **Frontend**：
  1. `frontend/src/components/chat/__tests__/useArtifactMessaging.test.ts`：
     - postMessage source 校验逻辑
     - height clamp 逻辑
     - slide state 更新逻辑
  2. `frontend/src/components/chat/__tests__/detectExternalResources.test.ts`：
     - 各类非内联依赖检测（绝对 URL、协议相对 URL、相对路径、srcset、url()、@import、fetch）
     - 内联 data: URI、blob:、SVG、`#anchor` 不误报
     - 无外部资源的 HTML 返回 false
  3. `frontend/src/components/chat/__tests__/wrapHtmlArtifact.test.ts`：
     - `slidesEnabled: true` 时输出 HTML 包含 slide runtime 脚本片段
     - `slidesEnabled: false` 时输出 HTML 不包含 slide runtime
     - slide 检测逻辑：显式标记、高置信度启发式、低置信度兜底的预期行为（可用 JSDOM 或字符串匹配验证注入的 JS 逻辑）
     - 注：运行时真实翻页与 `postMessage` 行为仍以浏览器手工验证为准

---

## 成功指标

| 指标 | 当前 | 目标 | 采集方式 |
|------|------|------|----------|
| PPT 类 query 命中正确 skill | 失败（命中公文类） | 命中「学术演讲PPT制作」 | 单元测试 + 手工 Chat 验证 |
| skill-generated HTML artifact 渲染 | 样式全坏（CDN 被拦截） | 自包含内容正常渲染；含非内联依赖时安全降级为代码块 + 警告 | `detectExternalResources` 测试 + 手工验证 |
| 幻灯片 artifact 翻页 | 不可用 | 可翻页 + 键盘支持 | `wrapHtmlArtifact` 测试 + 手工验证 |
| 无关 query 回退 recency | 正常 | 保持正常（无回归） | 单元测试（含泛词样例） |
| skill_match_mode 日志 | 无 | 每次匹配输出 mode + embedding_status | 本批验收时查看后端日志 |

---

## 完整改动清单

| # | PR | 文件 | 改动内容 |
|---|-----|------|----------|
| 1 | PR1 | `backend/app/services/general_task_service.py` | jieba tokenization、lexical gate、semantic rerank |
| 2 | PR1 | `backend/app/llm/embedding.py` | 新增 `embed_texts_with_status()` |
| 3 | PR1 | `backend/app/core/config.py` | 新增 `skill_match_semantic_rerank` 配置（仅此一项，timeout/top-k 为代码内冻结常量） |
| 4 | PR1 | `backend/tests/unit/test_general_skill_matching.py` | tokenize / no-match / rerank / placeholder / list query 测试 |
| 5 | PR2 | `backend/app/services/general_agent_runtime_service.py` | sandbox 系统指令追加 HTML 自包含规则 + slide 协议 |
| 6 | PR2 | `backend/app/api/v1/chat.py` | `_ARTIFACT_INSTRUCTION` 追加 slide 生产端协议 |
| 7 | PR2 | `backend/tests/unit/test_deep_agent_runtime.py` | sandbox 指令回归测试 |
| 8 | PR2 | `backend/tests/unit/test_chat_artifact_prompt.py` | chat artifact 指令回归测试 |
| 9 | PR2 | `frontend/src/components/chat/wrapHtmlArtifact.ts` | 签名扩展 + slide runtime + postMessage |
| 10 | PR2 | `frontend/src/components/chat/detectExternalResources.ts` | 新增外部资源检测 |
| 11 | PR2 | `frontend/src/components/chat/useArtifactMessaging.ts` | 新增共享 hook |
| 12 | PR2 | `frontend/src/components/chat/ArtifactCard.tsx` | 默认高度 520px + hook + 外部资源降级 |
| 13 | PR2 | `frontend/src/components/chat/ArtifactPanel.tsx` | hook + 外部资源降级 |
| 14 | PR2 | `frontend/src/components/chat/__tests__/useArtifactMessaging.test.ts` | postMessage 自动化测试 |
| 15 | PR2 | `frontend/src/components/chat/__tests__/detectExternalResources.test.ts` | 外部资源检测测试 |
| 16 | PR2 | `frontend/src/components/chat/__tests__/wrapHtmlArtifact.test.ts` | runtime 注入测试 |

## Assumptions

- `jieba` 已在 backend 依赖中存在，可直接用于 skill matching。
- 当前 skill 数量仍适合 lexical top-k rerank，不需要先引入独立向量索引。
- 本批目标是"匹配正确 + 自包含 HTML 幻灯片体验可用"，不把"任意外部 CDN 支持"混进同一批次。
- sandbox 追加 HTML 自包含指令是尽力而为，不依赖 LLM 100% 遵守；前端 `hasExternalResources()` 检测器作为保底机制，目标是识别任何非内联依赖并触发安全降级。
