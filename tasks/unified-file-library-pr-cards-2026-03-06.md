# 统一资料库 PR 级任务卡片（2026-03-06）

基于：

- [统一资料库方案](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/unified-file-library-plan-2026-03-06.md)
- [统一资料库开发任务清单](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/unified-file-library-dev-checklist-2026-03-06.md)

用途：

- 给 Claude/Codex 直接下达开发任务
- 作为按 PR 推进的执行卡片
- 作为每轮 review 的边界

全局执行规则：

- 一次只做一个 PR 卡片，不要跨卡片混做
- 每张卡片都必须：
  - 开独立分支
  - 只解决本卡片范围内问题
  - 提交前跑本卡片要求的测试
  - 输出变更摘要、测试结果、残余风险
- 不要把评审记录追加回方案文件
- 不要引入方案外新设计，尤其不要引入“预绑定”

分支命名规则：

- 建议每张卡片单独开分支
- 分支名建议：
  - `feat/unified-library-pr1-schema-migration`
  - `feat/unified-library-pr2-readable-doc-resolver`
  - `feat/unified-library-pr3-upload-facade`
  - 依此类推

---

## PR1：Schema 与迁移基座

### 目标

- 建立统一资料库所需的数据字段和最小迁移能力

### 范围

- `files` 表扩展
- `kb_documents` 表扩展
- `retrieval_chunks` 元数据扩展
- `library_folders` 最小表结构
- 迁移脚本骨架

### 必做项

- 为 `files` 增加：
  - `visibility_scope`
  - `owner_user_id`
  - `folder_id`
  - `source_channel`
  - `lifecycle_status`
- 为 `kb_documents` 增加：
  - `visibility_scope`
  - `owner_user_id`
  - `source_channel`
  - `parse_sources_json`
  - `graph_status`
  - `graph_built_at`
  - `is_searchable`
- 为 `kb_documents.source_file_id` 增加唯一约束
- 为 PG retrieval 元数据增加：
  - `visibility_scope`
  - `owner_user_id`
  - `file_id`
  - `folder_id`
  - `lifecycle_status`
  - `is_searchable`
- 新增 `library_folders` 表，先支持最小可用结构
- 保留旧字段兼容：
  - `uploaded_by`
  - `upload_status`
  - 现有 `parse_status/index_status`

### 不做

- 不实现业务路由
- 不实现前端页面
- 不实现检索逻辑切换

### 通过标准

- 本地迁移可重复执行
- 历史库不会因重复加列报错
- 新字段和约束可以正常建成

### 建议测试

- 迁移测试
- schema smoke test
- 若项目已有数据库单测，补一条最小建表/加列验证

### Review 重点

- 迁移是否幂等
- 唯一约束是否会打爆现有脏数据
- 新字段默认值是否可支持灰度上线

---

## PR2：可读文档解析器与权限基座

### 目标

- 建立统一的“当前用户可读 doc_ids”解析能力

### 范围

- 服务端 resolver
- `legacy_default` 权限特判
- 最小单测

### 必做项

- 实现“可读文档解析器”
  - 输入：`user_id`
  - 输出：可读 `doc_ids`
  - 过滤：
    - `visibility_scope`
    - `owner_user_id`
    - `lifecycle_status`
    - `is_searchable`
- 支持：
  - `system` 对所有用户可读
  - `user` 只对 owner 可读
  - `legacy_default` 只对管理员可读
- 将该解析器做成可复用服务，不要嵌在单一路由里

### 不做

- 不改 Chat/MCP/Review 调用方
- 不改 Qdrant / PG 查询实现

### 通过标准

- 用户 A 只能拿到自己的 user 文档 + system 文档
- 用户 B 无法读到用户 A 文档
- 普通用户看不到 `legacy_default`
- 管理员可看到 `legacy_default`

### 建议测试

- resolver 单测
- 权限矩阵测试

### Review 重点

- 是否真的可复用
- 是否把 `legacy_default` 管死了

---

## PR3：统一上传服务与 `/library/files/upload`

### 目标

- 新建正式上传入口，形成稳定返回契约

### 范围

- upload service
- `/api/v1/library/files/upload`
- `/api/v1/files` facade

### 必做项

- 新增 `/api/v1/library/files/upload`
- 响应至少返回：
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
- `/api/v1/files` 内部转为兼容 facade
- 上传后写入 `files`
- 初始状态可用：
  - `parse_status`
  - `index_status`
  - `graph_status`
  - `is_searchable=false`

### 不做

- 不接 Chat 前端
- 不切旧 KB 页面

### 通过标准

- 新上传接口可正常保存文件并返回稳定结构
- 旧 `/files` 仍可工作

### 建议测试

- API 契约测试
- 上传集成测试

### Review 重点

- 返回值字段是否稳定
- 是否把旧入口平稳代理过去

---

## PR4：统一 ingest pipeline 与 fast path

### 目标

- 打通上传后的异步 ingest 和 Chat 当前轮 fast path

### 范围

- ingest job
- `kb_documents` 状态推进
- Chat fast path 轻量提取

### 必做项

- 上传后创建/更新 `kb_documents`
- 异步执行：
  - parse
  - chunk
  - 写 PG FTS
  - 写 Qdrant
  - 构图
  - 更新状态
- 对 Chat 上传文件支持 fast path：
  - 只生成当前轮 `inline_context`
  - 不写长期检索索引
  - ingest 完成后不再复用旧 `inline_context`

### 不做

- 不做 Chat UI 改造
- 不做 Skill 绑定

### 通过标准

- Chat 上传后 3 秒内有当前轮可用内容
- 普通 PDF ingest 在 30 秒内完成

### 建议测试

- ingest job 单测
- fast path 集成测试

### Review 重点

- `inline_context` 是否只限本轮
- 状态流转是否闭合

---

## PR5：检索四入口统一接入可读文档解析器

### 目标

- 关闭当前最大的租户泄露风险

### 范围

- Chat `search_knowledge_base`
- MCP `search_kb`
- Skill 资料检索
- Review evidence retrieval

### 必做项

- 所有入口先走“可读文档解析器”
- 禁止旧逻辑：
  - `index_status='success'` 全表扫描
- PG FTS 过滤必须下推到 SQL
- Qdrant 过滤必须下推到 query filter
- Tri-Graph 保持 doc-scoped，但只允许在授权 doc_ids 范围内运行

### 不做

- 不做 Chat 前端显式引用 UI

### 通过标准

- Chat / MCP / Review 都无法跨租户读资料
- 归档文件不会再出现在新检索里
- 不再依赖 Python post-filter 做主权限过滤

### 建议测试

- 三到四个入口的权限回归测试
- lifecycle_status 回归测试
- Qdrant filter 生效测试

### Review 重点

- 这是当前最高优先级安全卡口
- 未通过 review 不允许进入后续上层功能开发

---

## PR6：资料库 API

### 目标

- 提供资料库页所需的后端接口

### 范围

- `GET /library/files`
- `PATCH /library/files/{id}`
- `DELETE /library/files/{id}`
- `GET /library/files/{id}/references`
- `POST /library/files/{id}/reprocess`
- folders API

### 必做项

- 文件列表分页与过滤
- 文件夹 CRUD 最小能力
- 文件 rename / move / archive / restore / soft delete
- references 查询
- reprocess 入口

### 通过标准

- 列表和过滤可用
- `reprocess` 可触发
- references 能看到 Skill / Chat / Review 引用统计

### 建议测试

- API 集成测试
- filter 组合测试

---

## PR7：资料库页面

### 目标

- 上线最小可用资料库 UI

### 范围

- 文件夹树
- 文件列表
- 详情面板
- 状态展示

### 必做项

- 文件夹树
- 文件列表
- 详情侧栏
- 状态展示：
  - parse/index/graph
  - owner/scope
  - 最近处理时间
  - 失败原因
  - 关联 Skill 数
- 文件操作入口：
  - rename
  - move
  - archive
  - restore
  - delete
  - reprocess

### 通过标准

- 列表 2 秒内可用
- 状态聚合展示正确
- 管理员能看到 `legacy_default`

### 建议测试

- 前端交互测试
- 关键页面 smoke test

---

## PR8：Skill file-bindings facade

### 目标

- 建立 Skill 与文件的正式绑定入口

### 范围

- backend facade
- `file_id -> doc_id` 转换
- 409 错误语义

### 必做项

- `GET/POST/DELETE file-bindings`
- 绑定前校验：
  - 当前用户可读
  - `is_searchable=true`
- `source_file_id=file_id -> doc_id`
- 未完成 ingest 返回 `409 FILE_NOT_READY_FOR_BINDING`
- 底层仍写 `skill_kb_bindings`

### 不做

- 不做预绑定

### 通过标准

- 已可检索文件可绑定
- 未完成 ingest 文件不能绑定

### 建议测试

- binding service 单测
- 409 错误测试

---

## PR9：Skill 编辑器接入文件绑定

### 目标

- 让 Skill 编辑器能选择默认资料文件

### 范围

- 文件绑定 UI
- 列表与移除交互

### 必做项

- 编辑器中接入资料文件选择器
- 只显示当前用户可读文件
- 对未 ready 文件禁用绑定操作
- 展示当前绑定列表

### 通过标准

- 系统文件、个人文件都能绑定
- 未 ready 文件不可绑定

### 建议测试

- 前端交互测试
- 绑定列表回放测试

---

## PR10：Chat 请求模型升级

### 目标

- 区分“本轮新上传文件”和“引用已有资料文件”

### 范围

- `SendMessageRequest`
- 后端 message 处理链路

### 必做项

- 新增 `referenced_file_ids`
- 保留 `file_ids` 兼容期
- 明确语义：
  - `file_ids` = 本轮新上传
  - `referenced_file_ids` = 已有资料引用

### 通过标准

- 后端可同时处理两类文件输入

### 建议测试

- schema/API 测试
- request parsing 测试

---

## PR11：Chat 前端引用资料 UI 与检索切换

### 目标

- Chat 正式切到“显式引用 + 自动检索 + fast path 回退”

### 范围

- 前端引用资料入口
- chips
- 检索优先级接线

### 必做项

- 增加“引用资料”入口
- 已引用文件以 chips 展示
- 支持移除
- 按规则处理：
  - `is_searchable=true` 正式检索
  - `is_searchable=false` fast path 回退
- 不再以全文注入为主路径

### 通过标准

- Chat 上传的文件自动进入资料库
- 当前轮可用，后续轮次正式检索
- 显式引用优先命中

### 建议测试

- Chat 交互测试
- fast path / 正式检索切换测试

---

## PR12：LinearRAG 词典化 NER

### 目标

- 把中文 NER 从“几乎 rules-only”提升到可用基线

### 范围

- `DRUG + DISEASE` 词典
- regex 保底
- spaCy 降级为可选补充

### 必做项

- 建立药品词典
- 建立疾病词典
- 保留 regex 兜底
- 不扩大到全实体类型

### 通过标准

- 无后缀中文药名能识别
- 常见疾病名能识别

### 建议测试

- NER 单测
- 小规模标注样本评测

---

## PR13：DRUG normalization 与 query router

### 目标

- 把图检索范围收紧到可控版本

### 范围

- DRUG canonicalization
- query router 收紧

### 必做项

- 只对 `DRUG` 做 canonicalization
- canonical form 用中文通用名
- ingest 时写 canonical 字段
- query 时只做查询词归一化
- 收紧 router 词表：
  - 禁忌
  - 相互作用
  - 适应证
  - 联合用药
  - 配伍
  - 剂量调整
  - 肝功能
  - 肾功能
  - 不良反应
  - 药代动力学
- 至少识别到一个 `DRUG` 或 `DISEASE` 才触发

### 通过标准

- “为什么/关系”这类泛词不再单独触发图路由
- DRUG 别名能稳定收敛

### 建议测试

- router 单测
- normalization 单测

---

## PR14：LinearRAG 评测集与量化验收

### 目标

- 给 LinearRAG v1 一个明确的可交付门槛

### 范围

- 标注样本
- 评测脚本
- 最小指标输出

### 必做项

- 建立最少 100 段中文资料标注集
- 标注类型：
  - 药品
  - 疾病
  - 检验
  - 操作/处置
- 输出至少这些指标：
  - `DRUG recall`
  - `DISEASE recall`
  - `entity precision`
  - `canonicalization hit rate`

### 通过标准

- `DRUG recall >= 80%`
- `DISEASE recall >= 70%`
- fallback 仍稳定

### 建议测试

- 评测脚本可重复运行
- 指标输出格式稳定

---

## 给 Claude 的直接执行指令

可以直接把下面这段发给 Claude：

```text
请按以下方式开始开发统一资料库：

1. 先从 main 拉一个新分支，分支名：
   feat/unified-library-pr1-schema-migration

2. 本轮只做这张卡片：
   /Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/unified-file-library-pr-cards-2026-03-06.md
   中的“PR1：Schema 与迁移基座”

3. 开发约束：
   - 只做 PR1 范围内内容，不要顺手实现 PR2+
   - 不要引入方案外新设计
   - 不要引入预绑定机制
   - 不要把评审记录追加到任何方案文件
   - 改动后先自测，再汇报

4. 完成后请按以下格式汇报：
   - 改了什么
   - 改了哪些文件
   - 跑了什么测试
   - 还有哪些已知风险
   - 是否可以进入下一张 PR 卡片

5. 如果中途发现当前卡片无法完成，先停下来，明确说明：
   - 被什么阻塞
   - 需要我确认的决策是什么
   - 你建议的解决方案是什么
```

如果你希望 Claude 一次接两张卡片，建议最多只放：

- PR1 + PR2

不要一开始就让它把 PR1 到 PR5 混在一个大分支里做。

---

## 推荐推进顺序

推荐按下面顺序推进：

1. PR1
2. PR2
3. PR3
4. PR4
5. PR5
6. PR6 + PR7
7. PR8 + PR9
8. PR10 + PR11
9. PR12
10. PR13
11. PR14

其中：

- PR5 是安全和隔离的关键卡点
- PR8 是 Skill 绑定契约卡点
- PR11 才是 Chat 用户可感知的大改动
- PR14 是 LinearRAG 是否能宣称“可交付”的门槛
