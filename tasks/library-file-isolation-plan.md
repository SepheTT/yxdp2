# 资料库文件隔离与分类改造方案

> 状态：修订中
> 日期：2026-03-29
> 关联讨论：KB 直传文件与 Chat 上传文件混合问题 + Artifact 保存到资料库

---

## 1. 问题背景

当前系统里，文件通过 5 条路径进入系统：

| 路径 | 入口 | 当前持久化 | 当前问题 |
|------|------|-----------|---------|
| KB 管理上传 | `/kb` 页面 | `files.source_channel='kb_upload'`，`owner_user_id='system'`，并创建 `kb_documents` | 属于系统/部门知识库，不应混入个人资料库 |
| 资料库上传 | `/library` 页面 | `files.source_channel='library_upload'`，并创建 `kb_documents` placeholder | 这是个人文件，当前会和 Chat 上传文件混在一起 |
| Chat 上传 | Chat 对话附件 | 当前仍写成 `files.source_channel='library_upload'`，并创建 `kb_documents` placeholder | 无法和资料库直传区分，admin 在 `/kb` 会看到用户私有附件 |
| KB 投稿/提交 | `/kb/submissions` | `files.source_channel='kb_submission'`，待审批时只有 `files`/`kb_upload_requests`，直入库时再创建 `kb_documents` | 这类用户文件当前也未纳入资料库分类方案 |
| AI 生成 Artifact | `general_runs.output_artifacts_json` + `storage/artifacts/{run_id}/...` | 不进入 `files` 表 | 只能在 Chat 中下载，关闭会话后缺少统一入口 |

### 当前痛点

1. Chat 上传文件与资料库直传文件共用 `library_upload`，无法从数据层区分
2. `/kb` 管理页当前会把用户私有 Chat 附件一起列出来，管理语义错误
3. Artifact 没有“保存到资料库”的持久化入口，也没有已保存状态来源
4. 当前方案里“删除对话附件”的语义不清晰，容易同时打断资料库展示、KB 检索和历史聊天引用

---

## 2. 目标与非目标

### 2.1 目标

1. 让 Chat 上传、资料库上传、KB 提交、AI 生成文件在数据层可区分、在 UI 上可分栏展示
2. 让 `/kb` 页面只管理系统级/部门级知识库文档，不再承载用户个人文件
3. 为 Artifact 提供“保存到资料库”能力，并保证刷新后仍能正确判断“是否已保存”
4. 在不移动磁盘原文件的前提下，允许用户把 Chat 附件从资料库/KB 中删除，同时保留历史会话读取所需的底层文件

### 2.2 非目标

1. 本次不改 Chat 消息结构，不改 `file_ids` / `referenced_file_ids` 的协议
2. 本次不做 Artifact 自动入 KB，不做 chunk/index
3. 本次不做 Artifact/附件的自动过期清理
4. 本次不重构全部 Library 页面信息架构，只解决个人文件隔离与 Artifact 收口

---

## 3. 设计原则

1. **写入口径优先**：先把新写入数据写对，再处理存量迁移
2. **不要用 `archived` 充当“从资料库删除”语义**：资料库展示状态和底层文件是否仍供历史聊天读取，不是同一件事
3. **Artifact 已保存状态必须以后端持久化映射为准**，不能依赖前端内存
4. **分类展示不要直接把原始 `source_channel` 暴露给前端**：前端使用业务分类，后端负责兼容历史值
5. **迁移只做高置信修正**：不做基于弱特征的批量误分类

---

## 4. 设计方案

### 4.1 文件分类口径

新增两个持久化 `source_channel` 值：

- `chat_upload`：Chat 中作为附件上传的文件
- `chat_artifact`：用户从 Chat/运行记录里手动保存到资料库的 AI 生成产物

保留并识别现有值：

- `library_upload`
- `kb_upload`
- `kb_submission`
- `legacy`

### 4.2 `/library` 页面改为“个人文件工作区”

资料库页面按业务分类展示**当前用户拥有的文件**，不再承担系统知识库浏览职责。页面顶部增加 3 个 Tab：

| Tab | 业务含义 | 后端分类规则 | 文件夹树 |
|-----|---------|-------------|---------|
| **我的文件** | 我主动上传/提交的个人文件 | `owner_user_id = 当前用户` 且分类命中 `my_files` | 使用文件夹树 |
| **对话附件** | 我在 Chat 中上传的附件 | `owner_user_id = 当前用户` 且分类命中 `chat_attachments` | 不使用文件夹树，扁平列表 |
| **AI 生成** | 我从 Chat 保存的 Artifact | `owner_user_id = 当前用户` 且分类命中 `ai_generated` | 不使用文件夹树，扁平列表 |

后端新增业务分类参数，而不是让前端直接拼 `source_channel`：

```http
GET /api/v1/library/files?category=my_files|chat_attachments|ai_generated
```

分类规则由后端统一定义：

- `my_files`
  - `source_channel IN ('library_upload', 'kb_submission')`
  - 兼容存量：`source_channel = 'legacy'` 且 `owner_user_id = 当前用户`
  - 兼容少量历史异常：`source_channel = 'kb_upload'` 且 `owner_user_id = 当前用户`
  - 过渡期兼容：若先落地 Artifact 保存能力、后落地独立 Tab，则 `chat_artifact` 在该阶段临时归入 `my_files`
- `chat_attachments`
  - `source_channel = 'chat_upload'`
- `ai_generated`
  - `source_channel = 'chat_artifact'`

说明：

1. admin 通过 `/kb` 管理系统/部门知识库，不再通过 `/library` 管理系统 KB 文件
2. viewer 可进入 `/library`，但页面是只读；上传、重命名、移动、删除按钮对 viewer 隐藏
3. “我的文件”保留当前文件夹树和上传能力；“对话附件”/“AI 生成”按扁平列表展示，不显示文件夹树

### 4.3 `/kb` 页面只展示系统级/部门级文档

`/kb` 仍然是 admin 管理页，但列表服务改为在现有 `list_kb_documents()` 逻辑上追加过滤：

- 保留：
  - `kb_tier IN ('system', 'department')`
  - legacy 行中 `visibility_scope IN ('system', 'shared')`
- 排除：
  - `kb_tier = 'personal'`
  - legacy 行中 `visibility_scope = 'user'`

注意：

1. 这是对现有服务层查询的**附加约束**，不是新写一套裸 SQL 替换掉可见性逻辑
2. `/kb` 不再展示 Chat 附件、资料库个人上传文件、AI 生成文件

### 4.4 Chat 上传写路径修正

#### 4.4.1 `source_channel` 持久化

`backend/app/api/v1/library.py` 的上传接口中，当 `upload_origin == "chat"` 时：

- `files.source_channel = 'chat_upload'`
- 不再写成 `'library_upload'`

#### 4.4.2 `kb_tier` 写入收口

扩展 `create_pending_kb_document()`，新增可选参数：

- `kb_tier: Optional[str] = None`
- `department_id: Optional[str] = None`

Library/Chat 上传写 placeholder `kb_documents` 时按下列规则写入：

| 场景 | `visibility_scope` | `kb_tier` |
|------|--------------------|----------|
| Chat 上传 | `user` | `personal` |
| 资料库个人上传 | `user` | `personal` |
| 资料库系统上传 | `system` | `system` |

调用责任也要明确到接口层，而不只是 service 签名：

1. `backend/app/api/v1/library.py` 在 Chat 上传场景显式传 `kb_tier='personal'`
2. `backend/app/api/v1/library.py` 在资料库个人上传场景显式传 `kb_tier='personal'`
3. `backend/app/api/v1/library.py` 在资料库系统上传场景显式传 `kb_tier='system'`

这样新产生的 `kb_documents` 不再依赖 legacy fallback，也不会出现“service 支持了参数、调用侧却仍然写 NULL”的半落地状态。

### 4.5 Artifact “保存到资料库”

#### 4.5.1 新增持久化映射表

新增表：`library_saved_artifacts`

建议字段：

| 字段 | 说明 |
|------|------|
| `saved_artifact_id` | UUID 主键 |
| `owner_user_id` | 当前保存用户 |
| `run_id` | `general_runs.run_id` |
| `artifact_path` | Artifact 相对路径，如 `output/report.pptx` |
| `artifact_name` | 展示名称，默认取路径 basename |
| `file_id` | 对应资料库文件 |
| `created_at` | 创建时间 |
| `updated_at` | 最后一次重新保存时间 |

唯一约束：

```sql
UNIQUE(owner_user_id, run_id, artifact_path)
```

约束语义：

1. “已保存”判断以后端映射表为准
2. v1 幂等性以 `(owner_user_id, run_id, artifact_path)` 为准，不做跨 Artifact 的全局 SHA 去重
3. `files.file_sha256` 仍正常写入，但只作为文件元数据，不作为“是否已保存”的唯一依据

这样可以避免以下问题：

- 两个不同 run 生成了相同字节内容，但用户仍希望在资料库里看到两个不同保存动作
- 同一 Artifact 首次保存后刷新页面，前端仍能准确知道“已保存”
- 用户删除已保存文件后，可以再次保存，并更新映射到新的 `file_id`

#### 4.5.2 后端 API

新增接口：

```http
POST /api/v1/library/files/save-artifact
```

请求体：

```json
{
  "run_id": "xxx",
  "artifact_path": "output/report.pptx",
  "artifact_name": "report.pptx"
}
```

处理逻辑：

1. 使用与 `/api/v1/chat/artifacts/{run_id}/{filename:path}` 相同的权限模型，校验当前用户对 `general_runs.run_id` 有读权限
2. 使用与现有 Artifact 下载接口相同的相对路径校验逻辑，拒绝绝对路径、`..`、空段等非法路径
3. 若 `library_saved_artifacts` 中已存在 `(owner_user_id, run_id, artifact_path)` 且对应 `files.lifecycle_status != 'deleted'`，直接返回已有记录
4. 否则，将 `storage/artifacts/{run_id}/{artifact_path}` 复制到 `storage/uploads/{file_id}.ext`
5. 写入 `files`：
   - `source_channel = 'chat_artifact'`
   - `visibility_scope = 'user'`
   - `owner_user_id = 当前用户`
   - `lifecycle_status = 'active'`
6. **不创建 `kb_documents`**
7. upsert `library_saved_artifacts`
8. 返回：

```json
{
  "file_id": "xxx",
  "original_name": "report.pptx",
  "saved_to_library": true,
  "already_saved": false
}
```

错误约定：

- `400 invalid_artifact_path`
- `403 artifact_access_denied`
- `404 artifact_run_not_found`
- `404 artifact_not_found`

#### 4.5.3 已保存状态查询

新增接口：

```http
GET /api/v1/library/files/saved-artifacts?run_id=xxx
```

返回：

```json
{
  "items": [
    {
      "artifact_path": "output/report.pptx",
      "file_id": "xxx",
      "original_name": "report.pptx"
    }
  ]
}
```

规则：

1. 只返回当前用户自己的映射
2. 只返回关联 `files.lifecycle_status != 'deleted'` 的记录
3. 前端按钮状态以此接口为唯一来源；前端本地状态只做乐观更新，不做持久真相

### 4.6 Chat 附件从资料库删除的语义

“对话附件” Tab 中的删除，不再使用 `archived`。

删除语义定义为：

1. 删除关联的 `kb_documents`
2. 删除关联的 `kb_chunks`
3. 将 `files.lifecycle_status` 设为 `'deleted'`
4. **不删除磁盘文件**

原因：

- `deleted` 可以让资料库列表默认不再显示该文件
- 保留磁盘文件可以继续满足历史聊天所需的底层文件读取
- 该文件不再参与资料库选择、KB 检索和后续引用
- 系统中已存在完整的 `deleted` 生命周期语义与默认过滤规则，本次复用现有机制，不引入新的生命周期状态

说明：

1. 本次只把这套“删除即摘出 KB + 软删除文件”的语义应用于 `chat_upload` 文件
2. 不新增“恢复对话附件”能力；若后续需要恢复，另起需求

---

## 5. 数据迁移与兼容策略

### 5.1 迁移原则

1. **先修正新写入路径，再处理存量**
2. **只迁移高置信 Chat 上传文件**
3. 无法高置信识别的历史行保留原值，通过 `my_files` 的 legacy 兼容规则兜底

### 5.2 存量 Chat 上传识别

不使用“没有 skill 绑定的大概率是 Chat 上传”这类弱特征。

改为两步：

1. 生成审计报表
   - 找出 `files.source_channel='library_upload'`
   - 且 `file_id` 明确出现在 `chat_messages.attachment_ids_json` 中的记录
2. 仅对审计结果中的**精确命中**记录执行更新：
   - `files.source_channel = 'chat_upload'`
   - 对应 `kb_documents.source_channel = 'chat_upload'`
   - 对应 `kb_documents.kb_tier = 'personal'`（若为空）

命中实现要求：

1. `attachment_ids_json` 字段已存在，可作为迁移事实来源
2. 迁移脚本应按 JSON 数组成员匹配，或至少按带引号的 `file_id` 做精确匹配，避免裸 `LIKE '%file_id%'` 的子串误命中
3. 可沿用当前系统已有基于 `attachment_ids_json` 的查询思路，但迁移脚本必须比运行时统计更严格

其余未命中的 `library_upload` 历史行：

- 暂不迁移
- 继续在 `/library?category=my_files` 中展示
- 后续如有需要，再通过人工抽样后二次清理

### 5.3 Artifact 无需历史迁移

旧 Artifact 不回填入 `files` 表，也不批量导入资料库。

规则：

1. 只有用户主动点击“保存到资料库”时，才创建 `files` + `library_saved_artifacts`
2. 这是显式用户动作，不做隐式批处理

### 5.4 发布前后校验

发布前：

1. 统计 `files` 中各 `source_channel` 行数
2. 统计 `/kb` 页面当前 personal/system/department 文档数量
3. 生成迁移 dry-run 报表并人工抽样

发布后：

1. 新 Chat 上传应立即写成 `chat_upload`
2. `/kb` 页面不再展示 personal 文档
3. “保存到资料库”后刷新页面仍显示“已保存”
4. 删除对话附件后，该文件从资料库列表消失，但历史会话不受影响

---

## 6. 改动清单

### 6.1 数据库

| 改动 | 说明 |
|------|------|
| 新表 `library_saved_artifacts` | 持久化 Artifact 保存映射 |
| 新增唯一索引 | `UNIQUE(owner_user_id, run_id, artifact_path)` |
| 新增迁移脚本 | 高置信 Chat 上传文件回写 `chat_upload` |

### 6.2 后端

| 文件 | 改动 | 说明 |
|------|------|------|
| `backend/app/api/v1/library.py` | 上传接口写入 `chat_upload` | `upload_origin == "chat"` 时改写 `source_channel` |
| `backend/app/api/v1/library.py` | 上传接口显式传入 `kb_tier` | Chat / 资料库个人 / 资料库系统上传分别传 `personal` / `personal` / `system` |
| `backend/app/api/v1/library.py` | 新增 `POST /library/files/save-artifact` | 保存 Artifact 到资料库 |
| `backend/app/api/v1/library.py` | 新增 `GET /library/files/saved-artifacts` | 查询某个 run 下已保存的 Artifact |
| `backend/app/api/v1/library.py` | `GET /library/files` 支持 `category` | 由后端统一做业务分类映射 |
| `backend/app/services/upload_service.py` | `create_pending_kb_document()` 增加 `kb_tier` | 新文件不再走 legacy fallback |
| `backend/app/services/upload_service.py` | 新增“从本地路径注册文件”辅助函数 | 供 save-artifact 复用文件写入逻辑 |
| `backend/app/services/library_file_service.py` | 增加 `category` 过滤 | 支撑资料库 3 个 Tab |
| `backend/app/services/library_file_service.py` | `chat_upload` 删除补充 KB 摘除逻辑 | 删除时先清理 `kb_documents` / `kb_chunks` |
| `backend/app/services/kb_service.py` | `list_kb_documents()` 增加 personal 排除 | `/kb` 仅展示 system/department |
| `backend/app/api/v1/chat.py` 或公共服务 | 抽出 Artifact ACL + 路径校验 helper | save-artifact 与下载接口共用 |

### 6.3 前端

| 文件 | 改动 | 说明 |
|------|------|------|
| `frontend/src/app/(admin)/library/page.tsx` | 增加 3 个 Tab | “我的文件” / “对话附件” / “AI 生成” |
| `frontend/src/components/library/FileTable.tsx` | 支持 `category` 查询 | 对话附件/AI 生成使用扁平列表 |
| `frontend/src/components/chat/ChatView.tsx` | Artifact 增加“保存到资料库”按钮 | 调用 save-artifact + saved-artifacts |
| `frontend/src/components/chat/RunHistoryDrawer.tsx` | 运行记录里的 Artifact 也可展示已保存状态 | 与 ChatView 统一 |
| `frontend/src/lib/api.ts` | 新增 `saveArtifactToLibrary` / `getSavedArtifacts` / `listLibraryFiles({ category })` | API 客户端调整 |

---

## 7. 测试与验收

### 7.1 单元测试

1. `upload_origin == "chat"` 时写入 `chat_upload`
2. `backend/app/api/v1/library.py` 在 Chat / 资料库个人 / 资料库系统上传场景都会正确传入 `kb_tier`
3. `create_pending_kb_document()` 能正确写入 `kb_tier`
4. `list_library_files(category=...)` 的分类规则覆盖 `library_upload` / `kb_submission` / `legacy` / `chat_upload` / `chat_artifact`
5. `save-artifact` 的 ACL、路径校验、重复保存、删除后重存
6. `chat_upload` 删除时会清理 `kb_documents` / `kb_chunks` 并把文件置为 `deleted`

### 7.2 集成测试

1. Chat 上传新文件后：
   - `files.source_channel = 'chat_upload'`
   - `kb_documents.kb_tier = 'personal'`
   - `/kb` 页面不再返回该文档
2. 资料库上传文件后：
   - 出现在“我的文件”
   - 不出现在“对话附件”
   - `kb_documents.kb_tier` 为 `personal` 或 `system`，与上传作用域一致
3. KB 投稿文件后：
   - 出现在“我的文件”
   - 待审批场景不要求 `kb_documents` 存在
4. 保存 Artifact 后：
   - 生成 `files` 行
    - 生成 `library_saved_artifacts` 行
   - 刷新后仍显示“已保存”
   - 若独立 “AI 生成” Tab 尚未上线，则在 “我的文件” 中临时可见
5. 删除对话附件后：
   - `/library?category=chat_attachments` 不再返回该文件
   - 历史聊天消息仍能读取原附件内容

### 7.3 手工验收

1. member：
   - 能看到自己的 3 个 Tab
   - 不能看到别人的个人文件
2. viewer：
   - 能进入 `/library`
   - 只能查看，不能上传/删除/重命名
3. admin：
   - `/kb` 只看到 system/department 文档
   - `/library` 中只按当前登录用户查看个人文件，不混入系统 KB 文档

---

## 8. 实施顺序

### PR 1：写路径修正 + `/kb` 隔离

内容：

1. Chat 上传持久化为 `chat_upload`
2. `create_pending_kb_document()` 支持写入 `kb_tier`
3. `backend/app/api/v1/library.py` 在不同上传场景显式传入正确的 `kb_tier`
4. `/kb` 列表排除 personal 文档
5. `GET /library/files` 支持 `category`

验证：

1. 新 Chat 上传不再出现在 `/kb`
2. 新资料库上传文件不再产生 `kb_tier = NULL` 的 placeholder
3. 新个人文件能按 `category` 正确分类

### PR 2：Artifact 保存能力 + 资料库 3 个 Tab + 对话附件删除语义

内容：

1. 新增 `library_saved_artifacts`
2. 新增 save-artifact / saved-artifacts API
3. ChatView + RunHistoryDrawer 增加“保存到资料库”按钮与已保存状态
4. `/library` 页面接入 3 个 Tab
5. “对话附件”/“AI 生成”扁平列表化
6. `chat_upload` 删除时执行 KB 摘除 + 软删除文件

验证：

1. 同一 Artifact 重复点击只产生一次保存映射
2. 刷新页面后按钮状态仍正确
3. 保存后的 Artifact 当天就有可见入口，不存在“保存成功但无处查看”的空窗
4. 删除对话附件后资料库里消失
5. 历史聊天仍能正常读取附件

### PR 3：存量迁移与灰度

内容：

1. 迁移 dry-run 报表
2. 高置信 `chat_upload` 回写脚本
3. 发布前后数据校验

验证：

1. 迁移后 `/kb` 不再包含历史 Chat 私有附件
2. 未命中的旧数据仍能在“我的文件”中被看到，不会直接丢失

---

## 9. 本次不做

1. 不批量把历史 Artifact 自动导入资料库
2. 不给 Artifact 建 KB 索引
3. 不增加对话附件“恢复删除”能力
4. 不处理系统文件在 `/library` 的长期产品形态，只先把个人文件工作区和 `/kb` 管理职责切开
