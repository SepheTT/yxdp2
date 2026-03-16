# 技能资源树面板实施计划 v8（终版）

> 状态：待实现，评审已收口（八轮 Codex 评审）
> 创建：2026-03-16
> 目标：将技能编辑页的"资料"和"脚本"两个独立 tab 合并为统一的"资源"树形面板

## 修订历史

| 版本 | 核心修订 |
|------|---------|
| v7→v8 | auth smoke test 前置条件改为 AUTH_DEBUG_MODE=true + X-User-Id（P2） |
| v6→v7 | 负向验收 fault-injection 方法（P1）、auth test 前置条件明确（P2）、scriptsQ 错误态 data 改 null（P2） |
| v5→v6 | NO_PUBLISHED_VERSION 结构化判定规则、/data-tables auth smoke test、数据表失败隔离加入手工矩阵、残余风险 + 人工复核 gate、splitBindingsByRole 不导出 |
| v4→v5 | 前端自动化测试从本次移除（仓库无 test runner，P1）、splitBindingsByRole 导出保留供后续测试、published_version_id 改必填、sample 提示改"文件未就绪"、文件清单收窄 |
| v3→v4 | 前端类型同步 published_version_id、补脚本 API 自动化测试、认证 401/403、ScriptInfo→SkillScript |
| v2→v3 | 脚本列表补 published_version_id、sample picker 加 doc_id 检查、/data-tables 删 profile 检查、3 请求 4 分组 |
| v1→v2 | /data-tables 完整契约、脚本 version-level 语义、role-aware picker、失败隔离、测试矩阵 |

## Context

技能编辑页的"资料"和"脚本"分在两个独立 tab，用户看不到资源全貌。合并为统一"资源"tab，Collapsible 树形结构展示四类资源。

## 范围

**覆盖**：完整编辑器（`SkillEditorPage.tsx`）
**不覆盖**：`InlineSkillEditor.tsx`（AI Create 内嵌编辑器，交互模式不同，后续独立任务）
**不覆盖**：前端测试基础设施搭建（当前仓库无 jest/vitest/test script，不在本次范围）

## 目标树形结构

```
📄 参考文档 (2)                         [+ 添加]
│   ├── 处方管理办法.pdf                 [已索引 · 全局] [解绑]
│   ├── 用药指南2024.docx               [已索引 · 专属] [解绑]
│   └── 旧规范文档                       [旧版] [解绑]
📊 数据表 (2)                           ← 仅 general_flexible
│   ├── 药品目录.csv → sdt_xxx (1234行, 8列)
│   └── 价格表.xlsx [Sheet: 门诊价格] → sdt_yyy (500行, 5列)
📎 样例文件 (1)                         [+ 添加]
│   └── 示例处方.pdf                    [解绑]
📜 脚本 [已发布版本] (1)                [上传]  ← 仅 general_flexible
    └── validate.py (2.3KB, .py)       [查看] [删除]
```

## 资源生命周期（冻结）

| 资源类型 | 作用域 | 说明 |
|---------|--------|------|
| 参考文档 | **skill 级** | 所有版本共享，随时增删 |
| 数据表 | **skill 级** | 所有版本共享，只读展示 |
| 样例文件 | **skill 级** | 所有版本共享，随时增删 |
| 脚本 | **published-version 级** | 读写最新已发布版本 bundle，不随顶部版本切换 |

**脚本特殊处理**：
- `[已发布版本]` badge（泛化标识）
- 无已发布版本 → 灰色提示 + 上传 disabled
- 404 `NO_PUBLISHED_VERSION` 是预期业务状态

## 改动清单

### 1. 后端：新增数据表列表端点

**文件**: `backend/app/api/v1/library.py`（~15 行）

```
GET /library/skills/{skill_id}/data-tables
依赖: conn=Depends(get_db), user_id=Depends(get_user_id), _admin=Depends(require_admin)
响应: ok({ "tables": [...], "total": N })
错误: 401/403 由认证依赖拦截
```

不做 execution_profile 检查：非 general_flexible 天然无记录。

### 2. 后端：脚本列表补 published_version_id

**文件**: `backend/app/api/v1/library.py`（~3 行改动）

```python
return ok({"scripts": scripts, "total": len(scripts), "published_version_id": vid})
```

200 响应必定来自"已发布版本存在"的分支，因此 `published_version_id` 是**必填字段**。

### 3. 前端 API 层

**文件**: `frontend/src/lib/api.ts`（~35 行）

- `FileBinding` 补 `binding_role: string | null`
- `createFileBinding` payload 补 `binding_role?: string | null`
- `listSkillScripts` 返回类型补 `published_version_id: string`（必填，非 optional）
- 新增 `SkillDataTable` 类型 + `listSkillDataTables` 函数

### 4. FileBindingPicker 改造（role-aware）

**文件**: `frontend/src/components/skill-editor/FileBindingPicker.tsx`（~15 行改动）

新增 `bindingRole` prop（默认 "reference"）：

| | reference（默认） | sample |
|---|---|---|
| 标题 | "选择参考文档" | "选择样例文件" |
| 禁用条件 | 已绑定 or `!is_searchable` | 已绑定 or `doc_id == null` |
| 禁用提示 | "未就绪" | "文件未就绪" |

### 5. 新建 SkillResourcePanel 组件

**文件**: `frontend/src/components/skill-editor/SkillResourcePanel.tsx`（~350 行）

#### 3 个 API Query State → 4 个 UI 分组

```typescript
type QueryState<T> = { loading: boolean; data: T | null; error: string | null };

const [bindingsQ, ...] = ...;  // → 参考文档 + 样例文件（data: FileBinding[] | null）
const [tablesQ, ...] = ...;    // → 数据表（data: SkillDataTable[] | null，仅 general_flexible）
const [scriptsQ, ...] = ...;   // → 脚本（data: {scripts, total, published_version_id} | null，仅 general_flexible）
```

`data` 允许 null：成功时填充真实数据，错误态和业务态时为 null，不用空字符串或占位对象冒充有效字段。

#### 分组辅助函数（模块内，不导出）

```typescript
function splitBindingsByRole(bindings: FileBinding[]) {
  const refDocs = bindings.filter(b => !b.binding_role || b.binding_role === "reference");
  const sampleFiles = bindings.filter(b => b.binding_role === "sample");
  return { refDocs, sampleFiles };
}
```

#### 失败隔离
- 绑定 API 失败 → 参考文档 + 样例两组报错
- 数据表 API 失败 → 仅数据表组报错
- 脚本 404 NO_PUBLISHED_VERSION → 灰色业务提示（见下方判定规则）
- 每组独立重试

#### NO_PUBLISHED_VERSION 判定规则（冻结）

使用 `ApiRequestError` 的结构化字段判断，**不做字符串匹配 message**：

```typescript
try {
  const data = await listSkillScripts(skillId);
  setScriptsQ({ loading: false, data, error: null });
} catch (err) {
  if (err instanceof ApiRequestError && err.status === 404 && err.detail === "NO_PUBLISHED_VERSION") {
    // 业务态：灰色提示，data 为 null
    setScriptsQ({ loading: false, data: null, error: "NO_PUBLISHED_VERSION" });
  } else {
    // 真实系统错误
    setScriptsQ({ loading: false, data: null, error: "加载脚本失败" });
  }
}
```

渲染时按 `scriptsQ.error === "NO_PUBLISHED_VERSION"` 显示灰色业务提示，其他 error 显示红色错误 + 重试。

#### Legacy / Multi-sheet / 脚本约束
- file_id=null → `[旧版]` badge + `doc_title` 回退
- sheet_name 非 null → `[Sheet: xxx]`
- 脚本上传：accept 提示（非严格校验） + 前端 >1MB toast + 20 个上限 disabled + 后端为最终校验

### 6. 修改 SkillEditorPage

**文件**: `frontend/src/components/skill-editor/SkillEditorPage.tsx`（~20 行改动）

- 删 `files` + `scripts` tab → 新增 `resources` tab
- import 替换

## 设计决策（冻结）

| 决策 | 选择 | 原因 |
|------|------|------|
| 聚合方式 | 前端 3 个独立请求 | 复用现有端点 + 失败隔离 |
| 组件策略 | 新建 SkillResourcePanel | 旧组件是 Card，不适合嵌套 |
| 数据表 | 只读 | 创建通过 Studio |
| binding_role=null | 归入参考文档 | 历史兼容 |
| 脚本版本标识 | 泛化 badge，API 返回 published_version_id（必填） | 不渲染版本号，保持契约一致性 |
| Picker | 改造加 bindingRole | 最小改动 |
| InlineSkillEditor | out of scope | 后续独立任务 |
| 前端自动化测试 | **本次不做** | 仓库无 test runner，搭建基础设施超出本次范围。残余风险见下方 |
| splitBindingsByRole | **不导出**，模块内辅助函数 | 等真的补前端测试时再决定是否导出，避免半公开 API |

## 文件变更清单

| 文件 | 操作 | 行数估算 |
|------|------|---------|
| `backend/app/api/v1/library.py` | 修改 | +20 |
| `backend/tests/unit/test_library_data_tables.py` | **新建** | ~30 |
| `backend/tests/unit/test_library_scripts.py` | **新建** | ~40 |
| `frontend/src/lib/api.ts` | 修改 | +35 |
| `frontend/src/components/skill-editor/FileBindingPicker.tsx` | 修改 | ~15 改动 |
| `frontend/src/components/skill-editor/SkillResourcePanel.tsx` | **新建** | ~350 |
| `frontend/src/components/skill-editor/SkillEditorPage.tsx` | 修改 | ~20 改动 |

总计：7 个文件（3 新建 4 修改），约 500 行净增。

## 验证计划

### 后端自动化测试

**test_library_data_tables.py**：
- `test_returns_empty_for_unknown_skill` — 200 + 空列表
- `test_returns_tables_with_correct_fields` — ok envelope + 完整字段
- `test_rejects_without_admin_token` — 在 `AUTH_DEBUG_MODE=true` 下提供有效 `X-User-Id`（绕过 Bearer 认证），但缺失 `X-Admin-Token` → 返回 403

**test_library_scripts.py**：
- `test_scripts_response_includes_published_version_id` — 验证 200 响应含 published_version_id
- `test_scripts_returns_404_for_no_published_version` — 验证 404 + detail=NO_PUBLISHED_VERSION
- `test_scripts_returns_empty_for_no_scripts_dir` — 空列表 + published_version_id

### 手工验证矩阵

| # | 场景 | 预期 |
|---|------|------|
| 1 | medical_strict 技能 | 仅"参考文档"+"样例文件" |
| 2 | general_flexible 技能 | 全部四组 |
| 3 | 未发布 general_flexible | 脚本组灰色提示 + 上传 disabled |
| 4 | 添加参考文档 | picker 标题"选择参考文档"，!is_searchable disabled |
| 5 | 添加样例文件 | picker "选择样例文件"，doc_id=null disabled 提示"文件未就绪"，!is_searchable 可选 |
| 6 | 解绑文件 | 从列表消失 |
| 7 | 上传合法脚本 | 列表刷新 |
| 8 | 上传 >1MB 脚本 | 前端 toast |
| 9 | 已有 20 个脚本 | 上传 disabled |
| 10 | 查看/删除脚本 | Dialog / 消失 |
| 11 | legacy (file_id=null) | [旧版] badge |
| 12 | multi-sheet 数据表 | [Sheet: xxx] |
| 13 | 绑定 API 失败 | 仅参考文档+样例组报错，数据表和脚本正常 |
| 14 | 数据表 API 失败 | 仅数据表组报错，其他组正常 |
| 15 | 脚本 NO_PUBLISHED_VERSION | 灰色业务提示（非红色错误） |
| 16 | 各分类空状态 | 空提示 |

### 负向场景 fault-injection 方法

验收 #13-#15 需要稳定制造"单接口失败、其他正常"。方法：在浏览器 DevTools Network 面板中，对目标请求设置 Block：

```
# Chrome DevTools → Network → 右键请求 → Block request URL
# 或 Network conditions → Block request domain / URL pattern

场景 #13（绑定 API 失败）：
  Block: /library/skills/*/file-bindings
  预期：参考文档+样例组报错 + 重试按钮，数据表和脚本正常加载

场景 #14（数据表 API 失败）：
  Block: /library/skills/*/data-tables
  预期：数据表组报错 + 重试，其他组正常

场景 #15（脚本 NO_PUBLISHED_VERSION）：
  使用一个从未发布的 general_flexible 技能即可自然触发，无需注入
```

DevTools Block 方式不需要改任何代码，第二人可直接在浏览器操作。

### 残余风险与人工复核 gate

**已接受残余风险**：前端无自动化测试，以下高风险分支仅靠手工矩阵覆盖：
- sample picker 的 doc_id 禁用规则
- NO_PUBLISHED_VERSION 灰态 vs 真实错误的区分
- 分组逻辑（binding_role=null 归参考文档）
- 单组失败不拖垮整页

**人工复核 gate**：合并前由第二人按上述手工矩阵（#3-#16）完整走一遍，重点关注 #5（sample doc_id）、#14（数据表失败隔离）、#15（脚本灰态）。

### 回滚

旧组件保留未删，恢复 SkillEditorPage import 即可退回。
