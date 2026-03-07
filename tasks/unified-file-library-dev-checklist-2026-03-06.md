# 统一资料库开发任务清单（2026-03-06）

基于：

- [统一资料库方案](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/unified-file-library-plan-2026-03-06.md)

用途：

- 作为开发执行清单，不再重复方案论证
- 作为 Claude/Codex 的实施边界
- 作为阶段验收和 PR 拆分依据

执行约束：

- 只按主方案正文实现，不再引入“预绑定”等新分支设计
- 不要把评审记录、修复确认、总评追加回主方案文件
- 每个 Phase 完成后先做阶段验收，再进入下一阶段
- 所有检索入口必须统一走服务端“可读文档解析器”

---

## P0：实施前锁定项

### P0.1 统一实现边界

- 锁定 `file-bindings` v1 规则：
  - facade 只接收 `file_id`
  - 只允许 `is_searchable=true` 文件绑定
  - 未完成 ingest 返回 `409 FILE_NOT_READY_FOR_BINDING`
  - v1 不做预绑定
- 锁定多租户范围：
  - 本期只有 `system` 和 `user`
  - 不做组织级共享
  - `legacy_default` 只允许管理员可见
- 锁定 LinearRAG v1 范围：
  - 词典先做 `DRUG + DISEASE`
  - normalization 只做 `DRUG`
  - canonical form 用中文通用名

### P0.2 代码级前置调查

- 盘点并列出当前 4 个资料检索入口：
  - Chat `search_knowledge_base`
  - MCP `search_kb`
  - Skill 默认资料检索
  - Review evidence retrieval
- 盘点当前旧上传入口：
  - `/api/v1/files`
  - `/api/v1/kb/documents`
- 盘点当前状态字段真实值域：
  - `upload_status`
  - `parse_status`
  - `index_status`
- 输出一份“现网字段值样本”，用于迁移脚本编写

交付物：

- 入口盘点表
- 迁移字段值样本表

阻塞条件：

- 如果发现还有额外资料检索入口未纳入，不得开始 Phase 1

---

## Phase 1：数据模型与权限基座

### 目标

- 先把统一资料资产模型、生命周期、权限过滤基座搭起来

### 任务

- 扩展 `files`
  - 增加 `visibility_scope`
  - 增加 `owner_user_id`
  - 增加 `folder_id`
  - 增加 `source_channel`
  - 增加 `lifecycle_status`
  - 保留 `uploaded_by` 兼容期
- 扩展 `kb_documents`
  - 新增 `visibility_scope`
  - 新增 `owner_user_id`
  - 新增 `source_channel`
  - 新增 `parse_sources_json`
  - 新增 `graph_status`
  - 新增 `graph_built_at`
  - 新增 `is_searchable`
  - 为 `source_file_id` 建唯一约束
- 扩展 PG retrieval 元数据
  - 增加 `visibility_scope`
  - 增加 `owner_user_id`
  - 增加 `file_id`
  - 增加 `folder_id`
  - 增加 `lifecycle_status`
  - 增加 `is_searchable`
- 设计并实现最小可用 `library_folders`
  - 支持建文件夹
  - 支持移动
  - 不做拖拽和复杂权限
- 实现统一“可读文档解析器”
  - 输入：`user_id`
  - 输出：当前用户可读的 `doc_ids`
  - 过滤维度：
    - `visibility_scope`
    - `owner_user_id`
    - `lifecycle_status`
    - `is_searchable`
  - 对 `legacy_default` 做管理员特判

### 验收

- 用户 A 无法看到用户 B 的资料
- 系统资料所有用户可读
- `legacy_default` 普通用户不可见
- `kb_documents.source_file_id` 唯一约束可正常工作

PR 建议拆分：

- PR1：schema + migration
- PR2：可读文档解析器 + 权限单测

---

## Phase 2：统一上传与 ingest pipeline

### 目标

- 统一上传入口
- 建立 `fast path + 异步 ingest` 双路径
- 同步修掉当前 Chat / MCP / Review 的租户泄露风险

### 任务

- 新增 `/api/v1/library/files/upload`
  - 只接收文件本体和通用资料属性
  - 返回稳定响应：
    - `files[]`
    - `file_id`
    - `original_name`
    - `visibility_scope`
    - `folder_id`
    - `source_channel`
    - `doc_id | null`
    - `parse_status`
    - `index_status`
    - `is_searchable`
- 将 `/api/v1/files` 变成兼容 facade
- 将 `/api/v1/kb/documents` 变成兼容 adapter
  - 仍允许管理端补充 `doc_type` 等 KB 元数据
- 落地统一 ingest pipeline
  - 写 `files`
  - 创建/更新 `kb_documents`
  - 进入异步 job
  - 解析
  - chunk
  - 写 PG FTS
  - 写 Qdrant
  - 构图
  - 更新状态
- 对 Chat 上传文件增加 fast path
  - 生成当前轮 `inline_context`
  - 不落长期索引
  - `is_searchable=false` 时只供当前轮回退使用
- 统一修正 4 个资料检索入口，全部接入“可读文档解析器”
  - Chat `search_knowledge_base`
  - MCP `search_kb`
  - Skill 资料检索
  - Review evidence retrieval
- 修正过滤下推
  - PG FTS 在 SQL 层过滤 `lifecycle_status=active`
  - Qdrant 在 query filter 层过滤租户/生命周期/doc
  - 禁止 Python post-filter 作为主过滤策略

### 验收

- Chat 上传后 3 秒内有本轮可用内容
- 普通 PDF ingest 30 秒内完成
- 超大文档 ingest 120 秒内完成
- Chat / MCP / Review 不再使用 `index_status='success'` 全表扫描
- 归档文件不会再出现在新检索结果中

PR 建议拆分：

- PR3：统一 upload service + 新 upload API
- PR4：ingest pipeline + fast path
- PR5：四个检索入口统一切到可读文档解析器

阻塞条件：

- 未完成 PR5，不得开始 Chat/Skill 上层功能接入

---

## Phase 3：资料库页面与基础运维能力

### 目标

- 把“上传即入库、状态可见、失败可重处理”完整打通

### 任务

- 新增资料库页面
  - 文件夹树
  - 文件列表
  - 详情侧栏
- 列表支持过滤：
  - `scope`
  - `folder_id`
  - `q`
  - `lifecycle_status`
  - `linked_skill_id`
  - `index_status`
- 详情展示：
  - 所属 scope
  - 当前 owner
  - `parse_status`
  - `index_status`
  - `graph_status`
  - 最近处理时间
  - 失败原因
  - 关联 Skill 数
- 支持文件操作：
  - 重命名
  - 移动文件夹
  - 归档
  - 恢复
  - 软删除
  - `reprocess`

### 验收

- 资料库列表 2 秒内完成加载
- JOIN 聚合状态可正常展示
- 失败文件可触发 `reprocess`
- 管理员可看到并处理 `legacy_default`

PR 建议拆分：

- PR6：资料库 API
- PR7：资料库页面

---

## Phase 4：Skill 文件绑定

### 目标

- Skill 只绑定“可检索文件”，不绑定原始未就绪文件

### 任务

- 新增 `file-bindings` facade
  - `GET /skills/{skill_id}/file-bindings`
  - `POST /skills/{skill_id}/file-bindings`
  - `DELETE /skills/{skill_id}/file-bindings/{binding_id}`
- 服务端绑定逻辑
  - `file_id -> source_file_id -> doc_id`
  - 校验当前用户可读
  - 校验 `is_searchable=true`
  - 不满足时返回 `409 FILE_NOT_READY_FOR_BINDING`
- Skill 编辑器接入文件绑定选择器
- 资料库页展示“被几个 Skills 关联”

### 验收

- 可绑定系统文件和个人文件
- 未完成 ingest 的文件不能绑定
- 资料库页可显示关联数和关联详情

PR 建议拆分：

- PR8：binding facade + backend service
- PR9：Skill 编辑器接入

---

## Phase 5：Chat 文件引用与检索升级

### 目标

- Chat 从“全文注入附件”主路径切到“显式引用 + 自动检索 + fast path 回退”

### 任务

- Chat 请求模型新增 `referenced_file_ids`
- 前端增加“引用资料”入口和 chips
- 保留 `file_ids` 一版兼容期，仅表示本轮新上传文件
- 实现本轮新上传文件的双路径规则：
  - `is_searchable=true` 走正式检索
  - `is_searchable=false` 用 `inline_context` 回退
- 调整 Chat 检索优先级：
  - 显式引用
  - 本轮新上传
  - Skill 默认绑定
  - 个人资料库
  - 系统资料库
- Chat 不再以全文注入为主路径

### 验收

- Chat 上传文件后会进入资料库
- 本轮能用，后续轮次能正式检索
- 显式引用文件优先命中
- 历史消息不会重复注入整份全文

PR 建议拆分：

- PR10：Chat API / request model
- PR11：Chat 前端引用 UI + 检索切换

---

## Phase 6：LinearRAG 中文增强

### 目标

- 不扩大范围，只把 v1 做成可测、可回退、对中文资料有增益

### 任务

- 明确 spaCy 为可选补充，不再当主路径
- 实现 `DRUG + DISEASE` 词典主路径
  - 药品词典先覆盖国家基本药物目录
  - 疾病词典先覆盖常见 ICD-10 中文疾病名
- 保留现有 regex 兜底
- 只做 `DRUG` canonicalization
  - canonical form 固定为中文通用名
  - alias 来源：国家基本药物目录 + 人工校验后的 KB 药名映射
  - ingest 时写 canonical 字段
  - query 时只做查询词归一化
- 收紧 query router
  - 仅对药学关系问题启用
  - 至少识别到一个 `DRUG` 或 `DISEASE`
- 建立最小评测集
  - 至少 100 段中文资料文本
  - 标注药品/疾病/检验/操作

### 验收

- `DRUG recall >= 80%`
- `DISEASE recall >= 70%`
- LinearRAG 失败稳定回退 hybrid
- 中文关系型问题相对纯 hybrid 有可见增益

PR 建议拆分：

- PR12：词典 + rule NER
- PR13：DRUG normalization + router
- PR14：评测集与评测脚本

---

## 收尾清单

- 更新 API 文档和前端类型
- 为每个新接口补权限测试
- 为每个迁移脚本补回滚策略说明
- 把旧入口标记为 deprecated，但不在本期删除
- 补一份上线检查单：
  - schema 已迁移
  - payload index 已建
  - `legacy_default` 数据量已盘点
  - 资料检索四入口已统一

---

## 最终阻塞门槛

以下任一未完成，不得宣称“统一资料库一期完成”：

- `file-bindings` 仍可绑定 `is_searchable=false` 文件
- Chat / MCP / Skill / Review 任一入口仍绕过可读文档解析器
- Qdrant 仍依赖 Python post-filter 做主权限过滤
- `legacy_default` 普通用户仍可见
- LinearRAG 没有最小评测集与量化结果
