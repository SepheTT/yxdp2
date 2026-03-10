# 外部技能仓库导入 UI 改造计划

> 状态：已评审（Codex 四轮 + Claude 三轮），待后端核查后定稿
> 日期：2026-03-10

## 背景与问题

当前 `/skills` 页面的"导入"功能只支持上传单个 `.md` 文件，创建 `runtime_mode=default` 的 skill（本质是把 markdown 当 prompt）。对于包含 `scripts/`、`references/`、`assets/` 的真正 skill bundle（如 arxiv-search），这种导入毫无意义——脚本无法执行，skill 变成空壳。

### 后端现有能力

**GitHub 导入链路（PR6，完整实现）：**

| 后端 API | 功能 | 前端 UI |
|----------|------|---------|
| `GET /market/github-sources` | 列出已配置的 GitHub 源 | ❌ 无 |
| `GET /market/github-sources/{id}/skills` | 浏览源中所有 skill | ❌ 无 |
| `GET /market/github-sources/{id}/preview` | 预览 skill（含兼容性扫描） | ❌ 无 |
| `POST /market/import-from-github` | 执行导入（支持 bundle） | ❌ 无 |
| `POST /market/listings/{id}/refresh` | 从 GitHub 刷新已导入 skill | ❌ 无 |

**ClawHub 导入（仅部分实现）：**

| 能力 | 状态 | 说明 |
|------|------|------|
| URL 域名白名单 | ✅ | `clawhub.ai` 已在白名单 |
| URL → GitHub raw 映射 | ✅ | `clawhub.ai/{owner}/{skill}` → `raw.githubusercontent.com/openclaw/skills/.../SKILL.md` |
| Bundle 导入（含 scripts/） | ❌ | URL 导入只抓单个 .md，不含 scripts/ 目录 |
| 独立浏览/发现 API | ❌ | 无 ClawHub 专用 API，完全依赖 GitHub 映射 |

**结论：GitHub 后端 100% 就绪、前端 0%；ClawHub 后端需要补全 bundle 支持。**

## 目标

支持从 **GitHub 仓库** 和 **ClawHub.ai** 两个来源完整导入 skill bundle，包括浏览、预览、一键导入。

## 评审结论（Codex）

方向是对的：ClawHub 应该复用现有 `/market/*` GitHub 导入链路，而不是再做一套独立后端。

但按当前代码核对后，这份方案有 6 个需要先修正的契约问题，否则实现阶段会反复返工：

1. **ClawHub 仓库映射前后不一致**
   - 当前 `backend/app/api/v1/skills.py::_normalize_import_url()` 明确把 `https://clawhub.ai/{owner}/{skill}` 映射到 `openclaw/skills`。
   - 本文 Phase 0 的内置源示例却写成了 `FreedomIntelligence/OpenClaw-Medical-Skills`。
   - 这会导致「URL 快捷导入」和「仓库浏览导入」指向不同仓库，必须统一。

2. **`/skills/import-from-url` 目前是 legacy 单文件导入接口**
   - 现状：它下载一个 `.md` 文件，然后走 `create_skill_from_markdown()`，返回的是 `ImportMarkdownSkillResult`。
   - 如果直接把它改造成 bundle 导入并返回 `GitHubImportResult`，当前 `/skills` 页现有调用契约会一起变化。
   - 建议：保留 legacy URL 导入能力，ClawHub/仓库快捷导入在前端拆成单独函数；必要时后端分支处理或新增 endpoint。

3. **`runtime_mode` 不能传 `"auto"`**
   - 当前后端只接受 `default | deep_agent | null`。
   - UI 里的“自动”应该表示“不传该字段，让后端按扫描建议决定”，不能真的传字符串 `"auto"`。

4. **兼容性状态不止两种**
   - 当前 `compatibility_preview.status` 可能是 `compatible | compatible_with_warnings | incompatible`。
   - UI 不能只做 compatible/incompatible 两态展示。

5. **技能列表接口当前不返回描述等卡片信息**
   - `GET /market/github-sources/{id}/skills` 现在返回的是 `skill_path/name + bundle flags/file_count`。
   - 方案中的列表卡片包含描述、标签、协议，但现有后端并不提供这些字段。
   - 建议：首版列表只展示路径和 bundle 标识；描述等信息放到 preview modal，或补一个 richer list API。

6. **刷新流程缺少“需要升级 runtime_mode”的结构化信号**
   - 当前 `POST /market/listings/{id}/refresh` 在需要 `deep_agent` 升级时会直接返回 422。
   - 如果前端想弹“确认升级”对话框，最好让后端提供错误码或 dry-run 结果；不要依赖解析错误文案。

结论：这份方案可以继续推进，但应该先把上面 6 点修正进计划，再开始做 UI。

## 第二轮评审补充（Codex）

在第一轮基础上，继续对照实现后，又有 5 个需要补进方案的落地问题：

1. **前端当前拿不到结构化错误码**
   - `frontend/src/lib/api.ts` 的 `requestJson()` / `requestFormData()` 现在只会 `throw new Error(message)`。
   - 即使后端给 `refresh` 返回了 `error_code=runtime_upgrade_required`，前端也无法从异常对象里取到。
   - 方案必须补一层：要么为 market API 定义 `ApiRequestError`，要么让 `refreshListing()` 单独手写 fetch 并保留状态码和错误体。

2. **`/skills` 页的仓库导入入口缺少管理员 gating 设计**
   - 当前 `/skills` 页面可以直接打开，但 `/market/github-sources`、`/market/import-from-github`、`/market/listings/{id}/refresh` 都要求 `X-Admin-Token`。
   - 如果用户没配 `ADMIN_TOKEN` 或前端本地没存 `admin_token`，首版不能直接在页面加载时无条件请求这些接口。
   - 方案应明确：无 token 时隐藏入口、禁用按钮、还是弹出 token 输入框。

3. **重复“导入”其实是刷新，不是新建**
   - 当前 `import_skill_from_github()` 在同源同路径已存在 listing 时，会直接委托到 `refresh_from_source()`。
   - 这意味着用户第二次点“导入”，后端语义其实是“更新已导入 skill”，不会创建新 skill/listing。
   - UI 文案和成功提示应体现这种幂等/升级语义，不能默认理解为“又导入了一个新 skill”。

4. **导入/刷新存在“部分成功”状态，不能只做成功/失败两态**
   - import 成功后，`auto_publish_failed`、`auto_publish_failure_reason`、`post_commit_error` 都可能非空。
   - refresh 成功后，也可能带 `post_commit_error`，表示版本已创建但 bundle finalize 或 deep_agent preflight 未完成。
   - UI 需要有第三种反馈：资源已导入/已刷新，但仍处于 draft 或 not-ready，需要管理员后续处理。

5. **仅改前端类型，`admin-market` 仍拿不到当前 commit 信息**
   - `listMarketListings()` / `get_listing()` 现在只查 listing + skill，不 join `skill_versions.source_ref`。
   - 而 listing 表里导入场景的 `source_ref` 初始就是 `NULL`，refresh 也不会回写 listing.source_ref。
   - 如果页面真的要稳定显示“当前 commit”，需要额外后端 join 最新 version，或者只在 refresh 成功 toast 里展示本次 `source_ref`。

## 第三轮评审（Claude）

Codex 第二轮提出的 5 个问题均已织入方案各处，但仍有 7 个落地细节需要补齐或修正：

1. **`requestJson()` 结构化错误码方案未闭合——只提了两个选项，没选定**
   - 第二轮 #1 和 Phase 1 评审修订都提到"要么补 `ApiRequestError`，要么让 `refreshListing()` 单独手写 fetch"，但方案没有**选定**哪条路。
   - Phase 4 第 4 步已经直接写了 `error_code === "runtime_upgrade_required"` 的判断逻辑，前提是前端能拿到 `error_code`，这条链路必须在 Phase 1 就落实。
   - **建议**：定义 `class ApiRequestError extends Error { status: number; error_code?: string; detail?: string }`，在 `requestJson()` 的 catch 分支构造它。这是最小改动且向上兼容——现有 catch 只用 `.message` 的地方不受影响。

2. **`refreshListing()` 函数签名缺 `runtime_mode` 参数**
   - Phase 4 第 4 步描述"用户确认 → 带 `runtime_mode="deep_agent"` 重新调用 `refreshListing()`"。
   - 但 Phase 1 签名是 `refreshListing(listingId, adminToken): Promise<RefreshResult>`——没有 `runtime_mode`。
   - **需确认**：后端 `POST /market/listings/{id}/refresh` 是否接受 `runtime_mode` 参数？如果接受，改签名为 `refreshListing(listingId, adminToken, options?: { runtime_mode?: string })`；如果不接受，Phase 4 的"带 runtime_mode 重新刷新"逻辑就不成立，需要另想方案（比如先手动改 skill 的 runtime_mode 再 refresh）。

3. **`importFromGitHub()` 的"新建 vs 刷新"语义在 `ImportResult` 中无法区分**
   - Phase 3 评审修订说"在结果里提示是新建还是刷新已有 listing"，但 `ImportResult` 类型里没有任何字段区分这两种情况。
   - 后端 `import_skill_from_github()` 在 re-import 时委托到 `refresh_from_source()`，返回结构可能不同于首次导入。
   - **建议**：`ImportResult` 加一个 `is_refresh: boolean` 字段（需后端配合），或前端根据 `listing_id` 是否已存在于本地列表来推断。

4. **`admin_token` 获取方式未规范**
   - Phase 1 所有函数都接受 `adminToken` 参数，"权限与开关 gating"节提到"浏览器本地没有 `admin_token`"，但没说明具体存储位置。
   - **建议**：明确写一句"与现有 `/admin-market` 页保持一致，从 `localStorage.getItem('admin_token')` 读取"（或 cookie/context，视现有实现而定）。

5. **`importRepoShortcutFromUrl()` 的后端对应关系不明**
   - Phase 1 新增 `importRepoShortcutFromUrl(url, adminToken): Promise<ImportResult>`，Phase 0.2 描述后端在 `import_from_url()` 内部做分流。
   - 问题：这个前端函数打的是 `POST /skills/import-from-url`（后端分流）还是前端自己解析 URL 后直接调 `POST /market/import-from-github`？
   - 如果是后者，`importRepoShortcutFromUrl()` 本质上是纯前端 URL 解析 + 转发到 `importFromGitHub()`，不需要新后端接口，Phase 0.2 也可以跳过。
   - **建议**：在 Phase 1 函数注释里明确标注调用的后端 endpoint。

6. **依赖图缺少 `ApiRequestError` 工作项**
   - `ApiRequestError` 改造是纯前端工作，不依赖 Phase 0 后端，可以和 Phase 0 并行做。
   - 建议在依赖图中标注为 Phase 1 的前置子任务，或在 Phase 1 工作量描述中显式提及。

7. **`incompatible` 状态下导入按钮行为未定义**
   - 预览 Modal 展示了三态 status（compatible / compatible_with_warnings / incompatible），但没说 `incompatible` 时用户能不能点"确认导入"。
   - **建议**：`incompatible` 时禁用"确认导入"按钮并显示提示"该技能与当前运行环境不兼容"；或保留按钮但加二次确认警告。同时补一条前端验收 case。

## 第四轮评审（Codex）

在前三轮基础上，再补 5 个当前方案仍未闭合的问题：

1. **GitHub listing 的发布治理仍未纳入范围**
   - 当前 `/admin-market` 页的 draft→发布、published→归档 都走 `PATCH /market/listings/{id}`。
   - 但后端对 `source_type=github` 明确禁止直接改 `status`，必须走 `/publish`、`/unpublish`、`/refresh` 专用接口。
   - 仅在 Phase 4 增加“刷新”按钮，不足以让 GitHub listing 在 UI 中形成闭环。

2. **部分成功后的恢复入口仍是空白**
   - 后端已有 `/market/listings/{id}/revalidate` 和 `/market/listings/{id}/compatibility-report`。
   - 方案虽然提到 `post_commit_error` 和 warning 提示，但没有定义管理员接下来能在 UI 里做什么。
   - 如果不补 recovery 入口，管理员只能看见错误，无法在界面内完成恢复。

3. **`auto_publish` 默认开启的治理风险被低估**
   - GitHub 导入创建的 listing 初始 `trust_level` 是 `untrusted`，展示名称/描述/标签直接来自外部 frontmatter。
   - 一旦自动发布成功，这些外部 metadata 就会直接进入市场可见列表。
   - 方案至少需要明确：默认关闭 `auto_publish`，或把这个默认值限定在可信内置源场景。

4. **feature flag gating 方案现在不可实现**
   - 文档目前写着“feature flag 关闭时直接隐藏入口”，但前端并没有 capability/config 接口可提前知道 `FEATURE_SKILL_MARKET`。
   - 以当前代码结构，更现实的方案是：点击入口后 lazy probe `/market/github-sources`，对 404 呈现“功能未启用”状态。

5. **列表搜索和排序仍按“展示名”假设设计**
   - `listGitHubSkills()` 当前返回的 `name` 是 `skill_path` 最后一级 slug，不是 frontmatter 的 name。
   - 所以搜索框、空状态、排序规则都应基于 `skill_path/slug`，而不是“技能名称”。
   - 建议前端在首版对列表按 `skill_path` 做稳定排序，避免 GitHub tree 返回顺序造成 UI 抖动。

## 第五轮评审（Claude）

第四轮 Codex 把治理闭环、auto_publish 风险、feature flag 落地、slug 排序四个关键问题补入方案，方向正确。但仍有 7 个需要闭合的落地问题：

1. **第三轮 #1 和 #2 仍未闭合——`ApiRequestError` 选型和 `refreshListing` 签名**
   - Phase 1 评审修订仍然只是"要么…要么…"的二选一描述，没有**选定**。Phase 4 第 4 步直接依赖 `error_code` 字段。
   - `refreshListing(listingId, adminToken)` 签名仍然没有 `runtime_mode` 参数，但 Phase 4 第 4 步写"带 `runtime_mode="deep_agent"` 重新调用"。
   - **解决**：这两个问题必须在 Phase 1 **正文**（而非评审修订）中落实。具体见下方 Phase 1 修订。

2. **第三轮 #5 仍未闭合——`importRepoShortcutFromUrl()` 到底打哪个 endpoint**
   - 如果是前端 URL 解析 + 转发到 `importFromGitHub()`（推荐），则 Phase 0.2 对前端不是强依赖，`importRepoShortcutFromUrl` 就是纯前端辅助函数。
   - 如果是打 `POST /skills/import-from-url`（后端分流），则后端返回类型变化会影响 legacy 调用方。
   - **建议**：选前端解析方案，Phase 0.2 降级为"可选优化"。见下方 Phase 0.2 和 Phase 1 修订。

3. **Phase 4 治理动作的后端 API 签名与就绪状态需要核实**
   - 新增 `publishListing(listingId, payload, adminToken)` 的 `payload` 结构未定义。后端 `POST /market/listings/{id}/publish` 需要传什么 body？
   - `unpublishListing` / `revalidateListing` / `getListingCompatibilityReport` 的后端 endpoint 路径和就绪状态需确认。
   - Phase 0 只覆盖了 refresh 结构化错误码，没说这些 endpoint 是否需要后端改动。
   - **建议**：在 Phase 0 新增 0.4 子项，列出需要核查或补全的后端治理 endpoint；或在前置条件中声明"这些 endpoint 假设已就绪"。

4. **Phase 4 治理表格中 `source_type` 字段来源不明**
   - Phase 4 反复按 `source_type=github` 做条件分支，但 `listMarketListings()` 返回的 listing 对象是否包含 `source_type` 字段？
   - 如果不包含，前端做不了这个判断。**需确认**后端 listing 响应结构，必要时补到 Phase 0。

5. **`compatible_with_warnings` 状态下的导入交互未定义**
   - 第三轮 #7 补了 `incompatible` 的处理，但 `compatible_with_warnings` 的处理也缺规格。
   - **建议**：允许导入但在兼容性区域显示黄色警告 banner + notes 列表，不需要额外确认；预览 Modal 的 mockup 状态行已覆盖 icon 但缺交互说明。

6. **Phase 1 工作量标注"小"已不准确**
   - Phase 1 现包含 10 个 API 函数 + `ApiRequestError` 改造 + 10+ 个 TypeScript 类型。至少标注"中等"。

7. **`admin_token` 存储位置仍未写入正文**
   - "权限与开关 gating"节只说"浏览器本地没有 `admin_token`"，没明确是 localStorage / cookie / context。
   - **建议**：在"管理员身份"小节一句带过，例如"前端从 `localStorage.getItem('admin_token')` 读取（与现有 `/admin-market` 一致）"。

## 第六轮评审（Codex）

顺着 refresh / publish 的真实后端语义继续核对后，还需要补 4 条非常关键的产品约束：

1. **refresh 只是拉取“候选版本”，不会自动切线上版本**
   - `refresh_from_source()` 只更新 `latest_imported_version_id`，不会更新 listing 的 `version_id` / `status` / `source_ref`。
   - 这意味着已发布 listing 执行 refresh 后，用户侧仍然看到旧版本；新版本只是待发布候选。
   - 方案里“已更新到 commit xxx”这种提示会误导，应该改成“已拉取到候选版本，发布后生效”。

2. **如果想“刷新后立即生效”，当前方案还缺一次 publish**
   - 现有 `POST /market/listings/{id}/refresh` 不接受 `auto_publish`，也不会自动 promote listing。
   - 因此前端若想实现“一键更新线上版本”，必须在 refresh 成功且 ready 后显式再调一次 `publishListing()`。
   - 这个链路现在在 Phase 4 里没有写明。

3. **`取消发布` 的真实语义是“下线 listing”，不是“回滚版本”**
   - `unpublish_listing()` 只把 listing 设回 `draft`，不会删除已导入 version，也不会把 skill/version 回滚到旧状态。
   - 所以治理页按钮文案应使用“取消发布 / 下线”，不要暗示为“回滚”或“删除导入结果”。

4. **治理页必须显式区分“当前线上版本”和“最新候选版本”**
   - 对已发布 GitHub listing，`version_id` 表示当前线上版本，`latest_imported_version_id` 表示最新导入候选。
   - 如果 UI 不把这两个字段区分开，管理员无法判断 refresh 是否已经影响线上流量。
   - 至少需要 badge / tooltip / 二级文案标明“线上版本”和“待发布候选版本”的关系。

## 第七轮评审（Claude）——收敛评审

第六轮 Codex 把 refresh 的"候选版本"语义、publish 二次确认、unpublish 下线语义、线上/候选双版本展示四个关键产品约束纠正到位。方案已可执行，以下是最后一批需要闭合的落地细节：

1. **第三轮 #3 仍无落地方案——`ImportResult` 无法区分"新建 vs 刷新"**
   - 从第三轮提出至今只停留在评审修订里。
   - **推荐方案（b）不依赖后端**：前端在调用 `importFromGitHub()` 前，先用本地已有的 listing 列表匹配 `source_repo + source_path`；命中则成功文案显示"更新"，否则显示"新建"。不需要 `ImportResult` 加字段。
   - 见下方 Phase 3 导入逻辑第 3 步修订。

2. **Phase 4 步骤 6 的"候选 version 已 ready"判断条件不明确**
   - 当前写"refresh 成功且候选 version 已 ready"时展示发布按钮，但 `RefreshResult` 没有 `is_ready` 字段。
   - **推荐判断条件**：`post_commit_error` 为空 且 `compatibility_status !== "incompatible"` → ready，可展示「发布候选版本」按钮。否则展示 warning + 重试校验入口。
   - 见下方 Phase 4 步骤 6 修订。

3. **`publishListing()` 是否需要 `version_id` 参数——给出假设**
   - Phase 0.4 列了待确认项，但 Phase 4 步骤 6 直接调 `publishListing()` 没有说传什么。
   - **当前假设**：publish 默认发布 `latest_imported_version_id`，不需要显式传 `version_id`。如果后端核查结果不同，需改 Phase 1 签名和 Phase 4 调用。
   - 见下方 Phase 4 步骤 6 修订。

4. **Phase 0.4 核查表需补充 `latest_imported_version_id` 字段确认**
   - 第六轮 #4 要求治理页区分线上/候选版本，但 `listMarketListings()` 是否返回 `latest_imported_version_id`？
   - 见下方 Phase 0.4 修订。

5. **整体收敛结论：方案已可执行，剩余 3 个前置 blocker 需后端核查**

   | 待确认项 | 影响范围 | 如果答案是"否" |
   |----------|----------|----------------|
   | `POST /market/listings/{id}/refresh` 是否接受 `runtime_mode` body 参数 | Phase 4 步骤 4 | 改为两步方案（先 PATCH runtime_mode 再 refresh） |
   | `POST /market/listings/{id}/publish` 是否需要 `version_id` body 参数 | Phase 4 步骤 6 | 默认 publish latest，签名不变 |
   | `listMarketListings()` 是否返回 `source_type` + `latest_imported_version_id` | Phase 4 全部治理逻辑 | 需后端补字段，Phase 0 工作量上升 |

   **建议**：先跑一遍 Phase 0.4 核查，拿到确认答案后方案即可定稿进入实施。不需要再做评审轮次。

---

## 架构决策：ClawHub 如何对接

ClawHub.ai 目前的映射关系：
```
https://clawhub.ai/{owner}/{skill}
  → GitHub 仓库: openclaw/skills, 路径: skills/{owner}/{skill}/SKILL.md
```

**方案：ClawHub 复用 GitHub 导入链路（推荐）**

ClawHub 本质是 GitHub 仓库的门面，不需要独立的后端链路。只需：

1. **后端**：预置一个 ClawHub GitHub 源配置（或在导入时自动创建），映射到 `openclaw/skills` 仓库
2. **前端**：在技能浏览页增加 ClawHub 标签页（或作为源下拉的一个选项），底层复用同一套 GitHub 导入 API
3. **URL 快捷导入**：用户粘贴 `https://clawhub.ai/{owner}/{skill}` 时，前端解析出 `source_id=clawhub, skill_path={owner}/{skill}`，调用 GitHub 导入 API（而非现有的只拉 .md 的 URL 导入）

这样 ClawHub 和 GitHub 共用一套后端 API、一套前端组件，零重复开发。

---

## Phase 0：后端小幅补全

**虽然主体 API 已就绪，但需要两处小改动：**

### 0.1 内置 ClawHub 源配置

在 GitHub 源解析逻辑中增加一个内置的 ClawHub 源，无需用户手动配置：

**文件**：`backend/app/services/github_import_service.py` 的 `_parse_sources()`

```python
# 内置源：ClawHub.ai → openclaw/skills 仓库
BUILTIN_SOURCES = [
    {
        "source_id": "clawhub",
        "owner": "openclaw",
        "repo": "skills",
        "branch": "main",
        "path": "skills",
        "label": "ClawHub.ai"
    }
]
```

用户通过 env 配置的源与内置源合并，内置源可被同 `source_id` 的用户配置覆盖。

**评审修订：**
- 这里必须与当前 `_normalize_import_url()` 的 `openclaw/skills` 映射保持一致；如果要改仓库，必须连同 URL 归一化逻辑和测试一起改。
- 如果前端要按“内置源优先”排序，`GET /market/github-sources` 的返回值还需要带 `builtin: true` 之类的标记，当前文档只改了前端类型，后端返回字段也要同步补上。

### 0.2 URL 导入升级为 bundle 导入（可选，非首版必须）

> **第五轮评审修订**：如果 `importRepoShortcutFromUrl()` 采用"前端 URL 解析 + 转发到 `importFromGitHub()`"方案（推荐），则 Phase 0.2 对首版不是强依赖——前端自己解析 `clawhub.ai/{owner}/{skill}` 即可。Phase 0.2 变成可选优化：让后端 `import_from_url()` 也能分流 ClawHub URL，使得 legacy 调用方也受益。

**文件**：`backend/app/api/v1/skills.py` 的 `import_from_url()`

当识别到 **ClawHub URL** 时，不再只抓 `SKILL.md`，而是转发到 GitHub 导入链路：

```
输入: https://clawhub.ai/FreedomIntelligence/arxiv-search
  ↓ 解析出 owner=FreedomIntelligence, skill=arxiv-search
  ↓ 转换为 import_from_github(source_id="clawhub", skill_path="FreedomIntelligence/arxiv-search")
  ↓ 走完整的 bundle 导入流程
```

**评审修订：**
- 这里只应拦截 `clawhub.ai/{owner}/{skill}` 这种短链接。
- 对 `raw.githubusercontent.com/.../SKILL.md`、`github.com/.../blob/.../SKILL.md`、`gitee.com/.../raw/.../SKILL.md`，建议保留现有 legacy 单文件导入行为，避免把任意 URL 导入都硬绑到 source-based import。
- 如果后续要支持“GitHub 页面 URL 也走 bundle 导入”，前提是该仓库必须能映射到已配置的 source；否则仍应回退到单文件导入或明确报不支持。

**工作量**：小到中等。代码改动不大，但要连同返回类型、前端调用方、回归测试一起处理。

### 0.3 Refresh 接口补充结构化错误码

**文件**：`backend/app/api/v1/market.py` 的 `refresh_listing()`

当前 `POST /market/listings/{id}/refresh` 在需要升级 `runtime_mode` 时直接返回 422，错误信息是纯文本。
Phase 4 的前端刷新功能需要弹出"确认升级"对话框，靠解析错误文案太脆弱。

**改动**：在 422 响应体中增加结构化字段：
```json
{
  "detail": "Skill requires deep_agent runtime mode",
  "error_code": "runtime_upgrade_required",
  "suggested_runtime_mode": "deep_agent"
}
```

前端可通过 `error_code === "runtime_upgrade_required"` 精确判断，不依赖文案解析。

**工作量**：小。只需在现有 422 抛出点补充响应结构。

### 0.4 治理 endpoint 核查与补全（第五轮补充）

Phase 4 依赖以下后端 endpoint，需确认就绪状态：

| Endpoint | 用途 | 就绪？ |
|----------|------|--------|
| `POST /market/listings/{id}/publish` | 发布 github listing | ⚠️ 待确认 |
| `POST /market/listings/{id}/unpublish` | 取消发布 | ⚠️ 待确认 |
| `POST /market/listings/{id}/revalidate` | 重试 runtime 校验 | ⚠️ 待确认 |
| `GET /market/listings/{id}/compatibility-report` | 查看兼容性报告 | ⚠️ 待确认 |

同时确认：
- `listMarketListings()` 返回的 listing 对象是否包含 `source_type` 字段（Phase 4 依赖此字段做条件分支）
- `listMarketListings()` 返回的 listing 对象是否包含 `latest_imported_version_id` 字段（第六轮 #4：治理页需区分线上版本 vs 候选版本）
- `publishListing()` 的请求 body 结构（是否需要 `version_id`？当前假设：默认 publish `latest_imported_version_id`，不需要显式传）
- `POST /market/listings/{id}/refresh` 是否接受 `runtime_mode` body/query 参数（Phase 4 步骤 4 依赖）
- 如果上述 endpoint 未全部就绪或字段缺失，Phase 0 工作量需重新评估。

---

## Phase 1：API 客户端补全

**文件**：`frontend/src/lib/api.ts`

### 1.1 `ApiRequestError` 改造（第五轮闭合：第三轮 #1）

在 `requestJson<T>()` 的错误分支中，用 `ApiRequestError` 替代 `new Error(message)`：

```typescript
// 新增错误类型
class ApiRequestError extends Error {
  status: number
  error_code?: string
  detail?: string

  constructor(status: number, message: string, error_code?: string, detail?: string) {
    super(message)
    this.name = 'ApiRequestError'
    this.status = status
    this.error_code = error_code
    this.detail = detail
  }
}
```

改造 `requestJson` 的 catch：解析响应 body 的 `error_code` 和 `detail` 字段，构造 `ApiRequestError`。现有调用方只用 `.message` 的不受影响（向上兼容）。

### 1.2 API 函数清单

补全 GitHub import/governance 客户端函数，并把”URL 快捷导入”与现有 legacy URL 导入解耦：

```typescript
// 源管理
listGitHubSources(adminToken): Promise<SkillSource[]>
listGitHubSkills(sourceId, adminToken): Promise<SkillEntry[]>
previewGitHubSkill(sourceId, skillPath, adminToken): Promise<PreviewResponse>

// 导入与治理
importFromGitHub(payload, adminToken): Promise<ImportResult>
refreshListing(listingId, adminToken, options?: { runtime_mode?: “default” | “deep_agent” }): Promise<RefreshResult>
publishListing(listingId, adminToken, payload?: Record<string, unknown>): Promise<{ listing_id: string; version_id: string; status: “published” }>
unpublishListing(listingId, adminToken): Promise<{ listing_id: string; status: “draft” }>
revalidateListing(listingId, adminToken): Promise<{ runtime_status: string; runtime_error_text?: string }>
getListingCompatibilityReport(listingId, adminToken): Promise<{ compatibility_status: string; compatibility_report: Record<string, unknown> }>

// URL 快捷导入——纯前端 URL 解析 + 转发到 importFromGitHub()
// 不调新后端 endpoint，不依赖 Phase 0.2
// endpoint: POST /market/import-from-github（与 importFromGitHub 相同）
importRepoShortcutFromUrl(url, adminToken): Promise<ImportResult>
```

> **第五轮闭合（第三轮 #2）**：`refreshListing` 签名已补 `options?: { runtime_mode? }` 参数。需先确认后端 `POST /market/listings/{id}/refresh` 是否接受 `runtime_mode` body/query 参数。如果不接受，Phase 4 的”带 runtime_mode 重新刷新”需改为”先调 `PATCH skill runtime_mode`，再调 `refreshListing`”两步方案。
>
> **第五轮闭合（第三轮 #5）**：`importRepoShortcutFromUrl` 明确为纯前端辅助函数：解析 ClawHub URL → 提取 `source_id=clawhub, skill_path={owner}/{skill}` → 调用 `importFromGitHub()`。不打 `POST /skills/import-from-url`，不依赖 Phase 0.2。

**评审修订（保留）：**
- 现有 `importSkillFromUrl(url): Promise<ImportMarkdownSkillResult>` 不改签名，拆函数更稳。
- 新增 market API 直接复用 `requestJson<T>()` 封装。

**第四轮评审修订（保留）：**
- 函数清单已把 publish/unpublish/revalidate/report 纳入 Phase 1。

对应 TypeScript 类型：

```typescript
interface SkillSource {
  source_id: string
  owner: string
  repo: string
  branch: string
  path: string
  label?: string
  builtin?: boolean          // 需后端 get_sources() 一并返回
}

interface SkillEntry {
  skill_path: string
  name: string
  download_url?: string
  is_bundle: boolean
  has_scripts: boolean
  has_references: boolean
  has_assets: boolean
  file_count: number
}

interface PreviewResponse {
  skill_path: string
  resolved_ref: string
  frontmatter: Record<string, any>
  body_preview: string
  raw_size: number
  is_bundle: boolean
  compatibility_preview: {
    status: string               // "compatible" | "compatible_with_warnings" | "incompatible"
    suggested_runtime_mode: string
    required_capabilities: string[]
    network_requirement: boolean
    notes: string[]
    bundle_manifest: Record<string, number>
  }
  bundle_summary: {
    file_count: number
    has_scripts: boolean
    has_references: boolean
    has_assets: boolean
  }
}

interface ImportFromGitHubPayload {
  source_id: string
  skill_path: string
  runtime_mode?: "default" | "deep_agent"  // 不传 = 后端按扫描结果自动决定，不可传 "auto"
  auto_publish?: boolean                   // 后端默认 true；若 UI 采用更稳妥策略，首版应显式传 false
}

interface ImportResult {
  skill_id: string
  version_id: string
  listing_id: string
  source_repo: string
  source_path: string
  source_ref: string
  pack_format: string           // "skill_md" | "agent_skill_bundle"
  is_bundle: boolean
  compatibility_status: string
  runtime_mode: string
  auto_publish_failed: boolean
  auto_publish_failure_reason?: string
  post_commit_error?: string
}

interface RefreshResult {
  listing_id: string
  version_id: string
  source_ref: string
  compatibility_status: string
  suggested_runtime_mode: string
  runtime_mode: string
  pack_format: string
  is_bundle: boolean
  post_commit_error?: string
}
```

**工作量**：中等（第五轮修订：10 个 API 函数 + `ApiRequestError` 改造 + 10+ TypeScript 类型）。

---

## Phase 2：技能仓库浏览页

**位置**：`/skills` 页面新增"从仓库导入"入口（按钮或 Tab）

**新增组件**：`frontend/src/app/(admin)/skills/SkillRepoImportPanel.tsx`

### UI 布局

> 评审修订：当前 `listGitHubSkills()` 不返回描述/标签/license，下面卡片里的说明文案只能在扩 API 后成立。首版建议先展示 `skill_path + bundle 标识 + file_count`，描述放到预览弹窗。
> 第四轮补充：`name` 目前只是 slug，不是 frontmatter 展示名；搜索与排序都应围绕 `skill_path/slug` 设计。

```
┌──────────────────────────────────────────────────────┐
│  从技能仓库导入                                        │
├───────────┬──────────────────────────────────────────┤
│ 技能源     │ [ClawHub.ai ▼]  [OpenClaw GitHub ▼]  …  │
├───────────┴──────────────────────────────────────────┤
│ ┌──────────────────────────────────────────────────┐ │
│ │ 🔍 搜索 skill 路径或 slug...                      │ │
│ └──────────────────────────────────────────────────┘ │
│ ── 或粘贴 URL 直接导入 ──                             │
│ ┌──────────────────────────────────────┬──────────┐ │
│ │ https://clawhub.ai/...               │  导入    │ │
│ └──────────────────────────────────────┴──────────┘ │
├──────────────────────────────────────────────────────┤
│                                                      │
│  📦 arxiv-search                       [预览] [导入]  │
│     FreedomIntelligence/arxiv-search                 │
│     Bundle · 3 files · scripts ✓                     │
│                                                      │
│  📄 weather                            [预览] [导入]  │
│     FreedomIntelligence/weather                      │
│     单文件 · 1 file                                   │
│                                                      │
│  📦 pdf-analyzer                       [预览] [导入]  │
│     FreedomIntelligence/pdf-analyzer                 │
│     Bundle · 5 files · scripts ✓ · references ✓      │
│                                                      │
│  （描述/标签/协议等信息通过「预览」按钮查看，           │
│    首版列表 API 不返回这些字段）                       │
└──────────────────────────────────────────────────────┘
```

### 两种导入入口

1. **浏览模式**：选择源 → 列表 → 点击导入（适合发现新 skill）
2. **URL 模式**：
   - `https://clawhub.ai/xxx/yyy` → 走 source-based bundle 导入
   - 命中已配置 source 的 GitHub 仓库页面 URL → 可选走 source-based bundle 导入
   - `raw/blob/.../SKILL.md` → 继续走 legacy 单文件 URL 导入

### 入口形式（执行前必须决策）

| 方案 | 实现 | 优点 | 缺点 |
|------|------|------|------|
| **A. 按钮 → 侧边 Drawer**（推荐） | `/skills` 页面顶部增加"从仓库导入"按钮，点击弹出右侧 Drawer | 不离开当前页面，导入后直接看到列表刷新 | Drawer 空间有限 |
| **B. 新增 Tab** | `/skills` 页面增加"仓库"Tab | 空间充裕 | 切换 Tab 时技能列表和仓库列表互斥 |

> 建议选 A：导入是低频操作，不值得占一个永久 Tab 位。

### 权限与开关 gating（必须补）

- `FEATURE_SKILL_MARKET=false` 时，访问 `/market/*` 会直接 404。
- `ADMIN_TOKEN` 未配置或浏览器本地没有 `admin_token` 时，不应自动请求 `/market/github-sources`。
- 推荐做法：
  - 入口仍可见，但点击后先检查 `admin_token`
  - 无 token 时显示轻量提示或内联输入框
  - 打开 Drawer 后 lazy probe `/market/github-sources`
  - 如果返回 404，则在 Drawer 内显示“技能市场功能未启用”
- 不建议复用 `/admin-market` 页整块 token banner；`/skills` 页应使用更轻的 gating 组件。
- 如果产品坚持“feature flag 关闭时直接隐藏入口”，则需要额外 capability/config 暴露给前端；当前代码里没有这个抓手。

### 交互流程

1. 页面加载 → 调用 `listGitHubSources()` 获取源列表（含内置的 ClawHub）
2. 默认选中 ClawHub（内置源优先展示）
3. 选择源 → 调用 `listGitHubSkills(sourceId)` 获取技能列表
4. 每个技能卡片首版显示：名称、`skill_path`、类型标识（Bundle/单文件）、文件数
5. 支持按名称过滤（首版可前端过滤；若源规模继续增长，再补后端搜索/分页）
6. URL 输入框：前端先识别 URL 类型，再决定走 repo shortcut import 还是 legacy `importSkillFromUrl()`

**评审修订：**
- 第 1 步应改成“用户打开 Drawer 且通过 admin gating 后，再调用 `listGitHubSources()`”；不建议在 `/skills` 页首屏就请求。
- GitHub 页面 URL 的 shortcut import 只有在它能明确映射到某个已配置 source 的 `owner/repo/path/branch` 时才成立；否则只能回退到 legacy URL 导入或提示不支持。
- 技能列表首版建议前端按 `skill_path` 做稳定排序；当前后端未承诺返回顺序。

### 异常状态规格

| 状态 | 展示 |
|------|------|
| **加载中** | 技能列表区域显示 Skeleton 占位（3 行卡片骨架） |
| **列表为空** | Empty 状态："该源暂无可用技能" |
| **API 错误（通用）** | Alert 错误提示 + 重试按钮 |
| **GitHub 限流（403/429）** | Alert 警告："GitHub API 请求频率超限，请配置 GITHUB_TOKEN 以提高配额" |
| **URL 无法识别** | URL 输入框下方红色提示："不支持的 URL 格式，请输入 ClawHub 或 GitHub 链接" |
| **URL 格式合法但导入失败** | Toast 错误通知，显示后端返回的错误信息 |

**工作量**：中等。

---

## Phase 3：预览 + 导入对话框

点击「预览」→ 调用 `previewGitHubSkill()` → 弹出 Modal。

### 预览 Modal

```
┌───────────────────────────────────────────────┐
│  arxiv-search                                  │
├───────────────────────────────────────────────┤
│                                                │
│  基本信息                                       │
│  ─────────                                     │
│  名称：arxiv-search                             │
│  来源：ClawHub.ai                               │
│  描述：Search arXiv preprints using semantic... │
│  标签：arxiv, preprints, ai-research           │
│  协议：MIT                                      │
│  commit：abc1234                                │
│                                                │
│  文件结构                                       │
│  ─────────                                     │
│  📄 SKILL.md (2.1 KB)                          │
│  📁 scripts/                                   │
│     📄 search (bash wrapper)                   │
│     📄 search.mjs (Node.js)                    │
│                                                │
│  兼容性扫描                                     │
│  ─────────                                     │
│  状态：✅ compatible / ⚠️ compatible_with_warnings / ❌ incompatible │
│  建议运行模式：deep_agent                        │
│  需要网络访问：是                                │
│  备注：                                         │
│    - Uses fetch() for HTTP requests            │
│    - Requires Node.js 18+                      │
│                                                │
│  SKILL.md 预览                                  │
│  ─────────                                     │
│  # arXiv Search                                │
│  Search the complete arXiv database of         │
│  preprints across physics, mathematics...      │
│  (前 500 字符)                                   │
│                                                │
│  ── 导入设置 ──                                  │
│  运行模式：[自动（推荐 deep_agent）▼]            │
│  自动发布：[ ]                                   │
│                                                │
│            [取消]        [确认导入]               │
└───────────────────────────────────────────────┘
```

### 导入逻辑

1. 点击「确认导入」→ 调用 `importFromGitHub({ source_id, skill_path, runtime_mode, auto_publish })`
2. Loading 状态（导入涉及网络请求 + bundle 下载，可能需要几秒）
3. 成功 → 判断是"新建"还是"更新"（第七轮闭合：第三轮 #3）：
   - 前端在调用前，用本地已有的 listing 列表匹配返回的 `listing_id`；命中已有 listing → 文案显示"已更新技能 xxx"，否则 → "已导入新技能 xxx"
   - 不依赖后端加 `is_refresh` 字段，纯前端推断
   - 显示结果摘要（skill_id, runtime_mode, pack_format），关闭 Modal，刷新技能列表
4. 失败 → 显示错误信息（兼容性不通过、网络超时等）

**评审修订：**
- “自动”模式下不要传 `runtime_mode: "auto"`；应直接省略 `runtime_mode` 字段。
- `previewGitHubSkill()` 当前返回的是 preliminary compatibility preview，UI 文案里最好标出“预扫描/预估”，避免被理解为最终运行结果。
- `importFromGitHub()` 对“已存在 listing”并不是报重，而是刷新已有 listing。确认框和成功文案建议改成“导入/更新”，并在结果里提示是“新建”还是“刷新已有 listing”。
- 成功回调不能只用 toast `"导入成功"` 收尾；如果 `auto_publish_failed` 或 `post_commit_error` 存在，应展示“导入完成，但未自动发布/未就绪”的部分成功提示。

**第五轮评审修订——兼容性三态交互规格：**
- `compatible`：兼容性区域显示绿色 ✅，"确认导入"按钮正常启用。
- `compatible_with_warnings`：兼容性区域显示黄色 ⚠️ + `notes` 列表作为 warning banner，"确认导入"按钮正常启用但 banner 明确提示"该技能存在兼容性风险，导入后可能需要额外配置"。
- `incompatible`：兼容性区域显示红色 ❌ + `notes` 列表，"确认导入"按钮**禁用**，下方提示"该技能与当前运行环境不兼容，无法导入"。

**第四轮评审修订：**
- `auto_publish` 默认值建议重新评估：
  - 更稳妥的默认：`false`
  - 如果坚持默认 `true`，至少在 UI 上明确提示：这会直接发布到市场，且当前 listing 的 trust level 仍是 `untrusted`
- 否则管理员很容易在未复核 metadata / tags / trust 的情况下直接公开外部导入 skill。

### 点击「导入」（跳过预览的快捷操作）

直接弹出简化确认框：
- 显示技能名称和类型（bundle/单文件）
- 运行模式默认“自动（不传 runtime_mode，由后端按扫描结果决定）”
- 自动发布默认关闭（若业务坚持默认开启，需在确认框里明确展示发布风险）
- 确认后直接调用 `importFromGitHub()`

**工作量**：中等。

---

## Phase 4：已导入 Listing 的治理

**位置**：`/admin-market` 页面

**改动**：对 `source_type=github` 的 listing，单独实现治理动作；不能复用本地 listing 的 `PATCH status` 逻辑。

### 交互

1. 点击「刷新」→ 调用 `refreshListing(listingId)`
2. 后端从 GitHub 拉取最新 commit，创建一个新的候选 version（更新 `latest_imported_version_id`，不直接替换线上 `version_id`）
3. 成功 → 提示"已拉取到候选版本 commit xxx，发布后生效"，刷新列表
4. 如果刷新返回 422 且 `error_code === “runtime_upgrade_required”`（Phase 0.3 已实现）：
   - 弹出确认对话框：”该技能新版本需要升级到 deep_agent 运行模式，是否确认升级？”
   - 用户确认 → 带 `runtime_mode=”deep_agent”` 重新调用 `refreshListing()`
   - 用户取消 → 关闭对话框，不执行刷新
5. 如果 refresh 成功但返回 `post_commit_error`：
   - 提示“已拉取到新版本，但 bundle/runtime 尚未 ready”
   - 保留手动处理入口，而不是显示普通成功
6. 如果 refresh 成功且候选 version 已 ready（第七轮补充 ready 判断条件：`post_commit_error` 为空 且 `compatibility_status !== "incompatible"`）：
   - 提供「发布候选版本」按钮，显式调用 `publishListing(listingId, adminToken)`
   - 当前假设：publish 默认发布 `latest_imported_version_id`，不需要显式传 `version_id`（待 Phase 0.4 核查确认）
   - 只有 publish 成功后，线上 `version_id` / `source_ref` 才会切到新版本
7. `admin-market` 列表若要展示 commit 信息，不能只改前端类型；需要后端 list/detail API join 最新 version 的 `source_ref`，或仅在 refresh 成功提示中展示本次 `source_ref`

### 第四轮评审修订：GitHub listing 的治理动作必须重做

当前 `/admin-market` 页面现有行为：

- draft → “发布”：走 `PATCH /market/listings/{id}` 设置 `status=published`
- published → “归档”：走 `PATCH /market/listings/{id}` 设置 `status=archived`

这套逻辑对 `source_type=github` 不成立，后端会直接拒绝。

因此这里至少要改成：

- `source_type=github && status=draft`
  - 展示「发布」按钮，调用 `POST /market/listings/{id}/publish`
  - 如果 latest version 未 ready，则展示具体错误，并提供「查看报告 / 重试校验」
- `source_type=github && status=published`
  - 展示「取消发布」或「下线」按钮，调用 `POST /market/listings/{id}/unpublish`
  - 不要复用“归档”语义，除非后端明确支持 github listing archive
- `source_type=github`
  - 显式区分“当前线上版本(version_id)”和“最新候选版本(latest_imported_version_id)”
  - 额外展示「刷新」「发布候选版本」「重试校验」「查看兼容性报告」

如果不把这部分纳入本次改造，方案里应明确写“GitHub listing 的发布治理另开任务”；否则当前范围定义不闭环。

**工作量**：中等。

---

## 文件改动汇总

| 文件 | 改动类型 | 内容 |
|------|----------|------|
| **后端** | | |
| `backend/app/services/github_import_service.py` | 修改 | `_parse_sources()` 增加内置 ClawHub 源 |
| `backend/app/api/v1/skills.py` | 修改 | ClawHub URL 导入转发到 GitHub bundle 导入链路 |
| `backend/app/api/v1/market.py` | 修改 | `refresh_listing()` 返回结构化错误码 `runtime_upgrade_required` |
| `backend/tests/unit/test_github_import.py` | 修改 | 增加内置源、ClawHub URL 分流、legacy URL 回归、refresh 错误码测试 |
| **前端** | | |
| `frontend/src/lib/api.ts` | 修改 | 补 GitHub import/refresh/publish/unpublish/revalidate/report API + repo shortcut URL 导入函数 + TypeScript 类型 |
| `frontend/src/app/(admin)/skills/page.tsx` | 修改 | 增加"从仓库导入"入口按钮 |
| `frontend/src/app/(admin)/skills/SkillRepoImportPanel.tsx` | 新建 | 源选择 + URL 输入 + 技能列表 |
| `frontend/src/app/(admin)/skills/SkillPreviewModal.tsx` | 新建 | 预览 + 导入确认 Modal |
| `frontend/src/app/(admin)/admin-market/page.tsx` | 修改 | GitHub/ClawHub listing 改用 publish/unpublish/refresh/revalidate/report 治理动作 |

> 评审修订：如果本次只做 refresh 而不补 publish/unpublish/revalidate/report，这个治理流仍然是不闭环的。

---

## 实施顺序与依赖

```
Phase 0.1 (内置源) ──┐
Phase 0.3 (refresh 错误码) ──┤── 后端必须
Phase 0.4 (治理 endpoint 核查) ──┘
Phase 0.2 (URL 后端分流) ──── 可选优化，首版可跳过
                              │
Phase 1.1 (ApiRequestError) ──┤── 纯前端，可与 Phase 0 并行
Phase 1.2 (API 函数 + 类型) ──┘
    ↓
Phase 2 (浏览页 + URL 导入) ← 依赖 Phase 0.1 + Phase 1
    ↓
Phase 3 (预览 + 导入 Modal) ← 依赖 Phase 2
    ↓
Phase 4 (GitHub listing 治理) ← 依赖 Phase 0.3 + 0.4 + Phase 1，可与 Phase 2/3 并行
```

---

## 前置条件

### 功能开关

```bash
FEATURE_SKILL_MARKET=true
```

否则 `/market/*` 路由会直接返回 404。

### 管理员身份

- 这些导入/刷新接口都要求管理员权限。
- 前端当前是通过本地 `admin_token`（`X-Admin-Token`）调用 `/market/*` 和 `/skills/import-from-url`。
- **token 存储位置**（第五轮补充）：与现有 `/admin-market` 页一致，从 `localStorage.getItem('admin_token')` 读取。所有 Phase 1 函数的 `adminToken` 参数由调用方从 localStorage 取值后传入。

### 内置源（零配置即可用）

ClawHub 作为内置源，用户无需任何配置即可浏览和导入。

### 自定义 GitHub 源（可选）

如需添加其他 GitHub 仓库，在 `.env` 中配置：

```bash
SKILL_MARKET_GITHUB_SOURCES='[{"source_id":"my-org","owner":"my-org","repo":"my-skills","branch":"main","path":"skills","label":"My Skills"}]'
```

如果 GitHub 仓库是 private：

```bash
GITHUB_TOKEN=ghp_xxx
```

## 安全约束（后端已实现，前端需展示）

- `medical_strict` profile 的 skill 拒绝从外部导入
- 路径校验：拒绝绝对路径、`..` 遍历
- 单文件最大 10MB，bundle 总计最大 50MB
- 兼容性扫描会标记危险操作（subprocess、eval 等）
- URL 导入仅限 HTTPS，域名白名单：github.com、clawhub.ai、gitee.com

## 风险

### GitHub API 限流

未配置 `GITHUB_TOKEN` 时，GitHub API 限流为 **60 次/小时**（按 IP 计）。`listGitHubSkills()` 和 `previewGitHubSkill()` 每次都会调用 GitHub API，用户频繁切换源或刷新列表容易触发限流。

**前端处理**：当 `listGitHubSkills` / `previewGitHubSkill` 返回 403 或 429 时，显示明确提示："GitHub API 请求频率超限，请在 `.env` 中配置 `GITHUB_TOKEN` 以提高配额（5000 次/小时）"。

**可选优化**：前端对 `listGitHubSkills` 结果做短期缓存（React Query 默认 staleTime 即可），减少重复请求。

### 部分成功的用户认知风险

import/refresh 在后端是“先落库，再 finalize / preflight / auto-publish”的两阶段流程，因此会出现：

- listing/version 已创建，但 bundle finalize 失败
- version 已创建，但 deep_agent preflight 未 ready
- 导入成功，但 auto_publish 失败，listing 仍是 draft

如果前端只做“成功/失败”两态提示，管理员会误以为该 skill 已可用，后续排障成本会很高。

**前端处理**：把 `auto_publish_failed` / `post_commit_error` 视为 warning 级结果，toast 或结果弹窗要明确提示“已导入但未发布/未就绪”。

### 自动发布的治理风险

当前外部导入 listing 初始是：

- `trust_level = untrusted`
- `display_name / display_description / tags` 直接取自外部 frontmatter

如果 UI 继续把 `auto_publish` 设为默认开启，那么管理员一次点击就可能把未经复核的外部 metadata 直接发布到市场。

**建议**：
- v1 默认关闭 `auto_publish`
- 或仅对明确受信的内置源开启默认自动发布
- 至少在确认框里明确展示“这会直接发布到市场”

### GitHub URL shortcut 误判风险

仓库页面 URL 不一定能唯一映射到 source-based import：

- source 可能不是 `main`
- source 根路径可能不是 `skills/`
- 同仓库下可能存在多个 source 配置

**前端处理**：只有在能无歧义映射到某个 source 时才走 shortcut import；否则提示用户改用浏览模式或直接粘贴 `SKILL.md` URL。

### 治理流不闭环风险

如果本次改造只覆盖“导入 + 刷新”，但不覆盖 GitHub listing 的：

- publish / unpublish
- revalidate
- compatibility report 查看

那么管理员会停留在“导进来了，但后续无法在 UI 里完成治理”的半成品状态。

### refresh 语义误解风险

对已发布 GitHub listing 来说，refresh 只会生成一个新的候选 version，不会自动替换线上版本。

如果 UI 把 refresh 成功提示写成“已更新到最新 commit”，管理员会误以为线上流量已经切到新版本，实际并没有。

**前端处理**：
- refresh 成功提示写成“已拉取候选版本，发布后生效”
- 在治理页同时展示“当前线上版本”和“最新候选版本”
- 只有在显式执行 `publishListing()` 后，才提示“已发布到市场”

---

## 测试与验收建议

### 后端测试

- 内置源与 env 源合并：默认有 `clawhub`，且允许被同 `source_id` 覆盖。
- `clawhub.ai/{owner}/{skill}` 仍映射到与内置源一致的仓库路径。
- `raw/blob/gitee` 的 legacy URL 导入不回归，仍返回 `ImportMarkdownSkillResult` 对应结构。
- `import-from-github` 在 `runtime_mode` 缺省、显式 `deep_agent`、非法 `"auto"` 三种情况下行为正确。
- `refresh` 在需要 runtime 升级时返回结构化错误码，或至少有稳定可断言的错误信息。
- 重复导入同一 `source_id + skill_path` 时，验证走的是 refresh 语义而不是新建重复 listing。
- import / refresh 返回 `post_commit_error` 时，version/listing 的落库状态与 draft/not-ready 语义一致。
- `publish/unpublish` 对 github listing 走专用 endpoint 成功，且 `PATCH status` 仍被拒绝。
- `revalidate` / `compatibility-report` 在 deep_agent not-ready 和部分成功场景下可正常使用。
- `refresh` 仅更新 `latest_imported_version_id`，不会误改线上 `version_id` / `status`。

### 前端验收

- 预览弹窗能正确区分 `compatible_with_warnings`。
- 选择“自动”导入时，请求体里不发送 `runtime_mode`。
- ClawHub URL、source 内 GitHub URL、raw/blob URL 三类输入能走对分支。
- 刷新 GitHub listing 后，成功提示能带 commit 或至少能带新版本信息。
- `refreshListing()` 能拿到结构化错误体，而不是只收到一个 `Error(message)`。
- 无 `admin_token`、无 `ADMIN_TOKEN`、feature flag 关闭三种情况下，仓库导入入口的展示和错误提示符合预期。
- 导入成功但 `auto_publish_failed/post_commit_error` 非空时，前端展示 warning 而不是普通 success。
- `incompatible` 状态的 skill，预览 Modal 中"确认导入"按钮应禁用或二次确认（第三轮 #7）。
- GitHub listing 在 `/admin-market` 中能正确使用「发布 / 取消发布 / 刷新 / 重试校验 / 查看报告」，而不是误走 `PATCH status`。
- 搜索框按 `skill_path/slug` 工作，文案不再暗示搜索的是 frontmatter 展示名。
- 已发布 GitHub listing 执行 refresh 后，UI 能明确显示“线上版本未变、候选版本已更新”，并提供后续 `publishListing()` 入口。
- `compatible_with_warnings` 状态的 skill，预览 Modal 显示黄色 warning banner + notes，但允许导入（第五轮 #5）。
- `ApiRequestError` 改造后，现有的非 market API 调用方仍正常工作（向上兼容验证）。
- `admin_token` 从 localStorage 读取，与 `/admin-market` 页行为一致。
- 导入成功后，文案能正确区分"新建"和"更新"——前端通过本地 listing 列表匹配 `listing_id` 推断（第七轮 #1）。
- Phase 4 中，refresh 成功后「发布候选版本」按钮仅在 `post_commit_error` 为空 且 `compatibility_status !== "incompatible"` 时出现（第七轮 #2）。

### 手工 smoke case

- 导入一个带 `scripts/` 的 bundle skill。
- 导入一个只有 `SKILL.md` 的单文件 skill。
- 对已导入的 GitHub listing 执行 refresh。
- 对已导入的 skill 再次点击"导入"，验证走 refresh 语义且 UI 提示为"更新"而非"新建"（第三轮 #3）。
- 导入一个 `incompatible` 的 skill，验证导入按钮被禁用或弹出二次确认（第三轮 #7）。
- 导入一个外部 skill 且关闭 `auto_publish`，验证在 `/admin-market` 中可继续完成 publish / revalidate / report 查看等治理动作。
- 对一个已发布 GitHub listing 执行 refresh，验证 refresh 后仍保留旧线上版本，只有手动 publish 候选版本后才切到新 commit。
