# 资料库“开始文档整理”表单与恢复语义收口开发计划

> 状态：开发完成；Claude 实施、Codex 独立复核与浏览器验收通过；尚未授权提交或发布
> 日期：2026-08-12
> 当前锚点：`branch=main`，`HEAD=main=origin/main=1269ea1a`
> 用户问题截图：`/Users/ryan/Desktop/截屏2026-08-12 12.30.35.png`（608×572，SHA-256 `e533c30330f17f081c1736786827a517f6a8bb30cacf0118627a2ce4efeb942e`）
> 本计划只授权未来实施者修改本计划列出的资料库已有文件入口；计划评审通过不等于授权开发、提交、发布或部署。

## 1. 唯一目标与完成条件

### 1.1 原始问题

资料库已有文件进入“开始文档整理”时，当前复用了上传 intake 表单，导致：

1. “文件”以类似输入框的控件展示，但实际上不可修改。
2. 标题和来源机构实际被前端强制必填，标签却没有必填标记、用途说明和字段级错误。
3. “许可范围”把处理位置“仅本机”和权利状态“已获授权”混成同一互斥选择；当前 Library-file API 只拒绝 UI 不提供的 `blocked`，两个可选值不改变该入口的 canonical ingest 行为。
4. “解析方式”被放入“高级设置”，但 Library-file 路径只用它做 intake 前置 parse-plan 检查；真正 canonical ingest 的 PDF 解析策略由资料库现有记录或系统默认策略决定。
5. `unlinked` 的用户动作已经叫“开始文档整理”，弹窗却叫“建立文档知识”；`recoverable_run/no_run_artifact` 也进入同一个“建立”表单，创建和恢复语义混淆。
6. 两列网格、空白占位、重复文件名和与动作无关的控件共同放大了认知负担。

### 1.2 本轮唯一目标

让资料库已有文件的“开始文档整理”和“恢复文档知识处理”只要求当前动作真正需要的信息，并且让创建、恢复、核对异常三类状态走各自真实的动作合同：

- 第一次开始整理：只确认创建时不可安全推迟的标题和来源机构。
- 恢复已有文档：不再重新填写创建信息，直接恢复原文档。
- 关联身份不明或歧义：继续失败关闭并进入核对，不猜测、不创建第二份文档。

### 1.3 可测量完成条件

1. `unlinked + ready/ready_with_warnings` 点击“开始文档整理”后，只显示文件摘要、`文档标题 *`、`来源机构 *`、说明和 `取消 / 开始整理`。
2. Library existing-file 表单不再出现“文档类型”“许可范围”“高级设置”“解析方式”或 OCR 授权控件。
3. 两个必填字段有可见 `*`、程序化 required 语义、字段级错误；提交失败后焦点落到第一个错误字段。
4. `recoverable_run + no_run_artifact` 点击“恢复文档知识处理”不打开创建表单，直接调用现有 file-scoped idempotent intake，且响应必须复用原 `document_id`。
5. 带真实 retryable run 的恢复继续调用 document-scoped retry，不改成 file-scoped intake。
6. `identity_only_orphan`、`identity_unproven`、`ambiguous`、`binding_drift` 和 terminal failure 继续按冻结后的 inspect/open 合同处理，绝不自动创建或恢复。
7. 同一文件并发或双击仍只产生一个 workbench document；现有 files-row lock 和线性化测试继续通过。
8. `DocumentDistillationIntakeDialog` 的独立上传和已有文档新版本上传行为不变。
9. 不新增数据库表、迁移、解析器、OCR/LLM 调用、权限或后台任务体系。

## 2. 已确认的当前因果链

### 2.1 入口与错误路由

1. `frontend/src/components/library/FileDetailPanel.tsx:498-510` 根据 resolver 状态生成资料库文件动作。
2. `frontend/src/lib/document-distillation-workbench.ts:412-447` 已把可用的 `unlinked` 文件描述为“开始文档整理”，并明确上传已自动解析和索引。
3. `frontend/src/lib/document-distillation-workbench.ts:587-614` 仍把 create、`no_run_artifact` recovery 和 `identity_only_orphan` 都归入 `kind="intake"`。
4. `frontend/src/app/(admin)/library/page.tsx:204-235` 收到 `intake` 后设置 `intakeFileId`。
5. 同页 `489-510` 以 `mode="existing_file"` 挂载共享 `DocumentDistillationIntakeDialog`。
6. `frontend/src/components/document-distillation/DocumentDistillationIntakeDialog.tsx:120-137` 强制标题、来源机构和非 fast OCR 授权；`168-217` 同时渲染文档类型、许可范围和解析方式。

### 2.2 字段的真实消费关系

| 字段 | Library-file 路径真实用途 | 本轮判断 |
|---|---|---|
| 文件 | 已由 `file_id` 和 files-row lock 精确确定 | 只读摘要 |
| 标题 | 新建 `distilled_documents.title`；当前没有文档标题编辑入口 | **Now 必填** |
| 来源机构 | 参与 `distilled_documents` 身份、manifest/文档一致性和后续稳定知识项键 | **Now 必填并解释用途** |
| 文档类型 | 当前 Library-file canonical 路径不消费 payload 值创建 workbench document；canonical placeholder 走默认 `other` | 不显示，提交内部值 `other` |
| 许可范围 | 当前 UI 只提供 `local_only/cleared`，API 仅对 `blocked` 拒绝；不决定 canonical ingest 的位置或解析策略 | 不显示，保留内部 `local_only` 兼容值 |
| 解析方式 | 只在 file-scoped intake 的 `build_parse_plan` 前置检查中消费；canonical ingest 由既有文档或系统默认策略决定 | 不显示，保留内部 `fast` 兼容值；不声称改变真实解析策略 |
| OCR 授权 | 仅随上述 intake parse-plan 选择触发；不是 canonical ingest 的用户级授权入口 | 不显示，内部 `false` |

### 2.3 为什么本轮不做完全零输入直达

完全零输入会把新文档的 `source_authority` 固定为 `unknown`，而当前：

- `create_document()` 的文档身份包含 `source_authority`。
- source run 恢复要求 manifest 与文档的 `source_authority` 一致。
- 后续知识项稳定键会使用来源机构。
- 当前详情页没有安全修改标题/来源机构并重算相关身份的合同。

因此本轮不把来源机构悄悄降级为 `unknown`，也不扩大到“可编辑 provenance + 发布前 gate + 身份迁移”。第一次创建保留两个必要字段；恢复已有文档则不重复询问。

### 2.4 首轮评审后补强的代码证据

以下是对 Claude 首轮 P0 的当前代码复核，不把待实施行为写成既成事实：

| 需核实的前提 | 当前代码证据 | 结论 |
|---|---|---|
| Library page 是否确实复用 shared intake | `DocumentDistillationIntakeDialog.tsx:27-61` 定义 `mode="upload" / "existing_file"`；`library/page.tsx:489-510` 传入 `mode="existing_file"` | 属实，本轮可以拆出资料库专用表单 |
| 截图中的字段是否都由 existing-file 分支渲染并提交 | `DocumentDistillationIntakeDialog.tsx:120-137` 校验并提交六类值；`168-217` 渲染文件、标题、来源机构、文档类型、许可范围、高级设置、解析方式与 OCR 授权 | 属实，删除范围和回归边界明确 |
| `no_run_artifact` 是否已经复用原 workbench document | `backend/app/api/v1/document_distillation.py:1728-1777` 将无 run 的 `recoverable_run` 标为 `orphan_recovery`，锁定 `knowledge["document_id"]`；只有 `unlinked` 才在 `1778-1788` 调用 `create_document`；`1790-1800` 返回既有 id 和 `reused_existing_document=true` | 属实，本轮无需新增后端恢复逻辑 |
| 该复用行为是否已有自动化断言 | `backend/tests/unit/test_document_distillation_api.py:1111-1135` 明确断言返回 `doc-1`、`reused_existing_document=true`、`created.assert_not_called()` 且只确保 canonical ingest | 属实；本轮保留并重跑该合同测试 |
| `identity_only_orphan` 是否能从 Library 文件 refs 投影出来 | `library_file_service.py:940-954` 明确不传 `source_authority`；resolver `document_distillation_workspace_service.py:1291-1312` 在无 exact binding 且没有 authority 时返回 `identity_unproven`，只有唯一 authority 匹配后才返回 `identity_only_orphan` | 当前 Library refs 路径不可达；仍在状态矩阵显式失败关闭，防止未来投影变化误走创建 |

本轮已按第 6.2 节命令运行三个现有后端合同测试模块：`2026-08-12` 共 `98 tests`，`Ran 98 tests in 4.988s`，结果 `OK`。这只证明当前后端基线合同成立，不代表未来前端实施与新增测试已经通过。

## 3. 冻结后的交互合同

### 3.1 状态—动作矩阵

| Resolver / availability | 用户动作 | 点击后行为 | 是否弹表单 |
|---|---|---|---|
| `unlinked + ready/ready_with_warnings` | 开始文档整理 | 打开紧凑创建表单，成功后进入原文件对应的单文档详情 | 是，仅两个必填字段 |
| `unlinked + processing` | 正在自动解析 | 禁用，保留现有状态说明 | 否 |
| `unlinked + deferred` | 索引暂缓 | 禁用，保留现有恢复条件说明 | 否 |
| `unlinked + failed` | 自动解析失败 | 禁用/引导重新处理，沿用现有合同 | 否 |
| `ready + knowledge available` | 打开文档知识 | 进入既有单文档详情 | 否 |
| `active_run` | 查看文档知识处理进度 | 进入既有单文档详情 | 否 |
| `recoverable_run + retryable run_id` | 恢复文档知识处理 | 调用 document-scoped retry，并进入/等待原文档 | 否 |
| `recoverable_run + no_run_artifact` | 恢复文档知识处理 | 直接调用 file-scoped intake；必须复用响应中的原 `document_id` | 否 |
| `identity_only_orphan` | 需要核对关联 | 当前 Library refs 路径不可达；若未来受信投影返回该值，进入核对入口，不调用 create/recover API | 否 |
| `terminal_not_recoverable` | 查看失败原因 | 打开原文档失败状态 | 否 |
| `identity_unproven / ambiguous / binding_drift` | 需要核对关联 / 关联异常 | 前往既有任务/核对入口，失败关闭 | 否 |

`identity_only_orphan` 当前不会从不带 `source_authority` 的 file references 读路径中被证明；本轮不新增猜测式自动恢复入口。虽然前端现有类型和合成测试中保留了该值，本轮会把它从含糊的 `intake` 映射改为 `inspect`，防止未来投影变化时误创建或误恢复。

### 3.2 第一次开始整理表单

弹窗目标宽度约 `480–520px`，单列布局：

```text
开始文档整理                                      ×
确认文档名称和来源后进入整理工作区。

[文件图标] 口服抗栓药物相关消化道损伤防治专家共识.pdf

文档标题 *
[口服抗栓药物相关消化道损伤防治专家共识]

来源机构 *
[例如：中华医学会]
用于标识文档来源和后续知识溯源，不是访问权限。
当前创建后暂不能在资料库修改，请按文档标注填写。

                                  取消  [开始整理]
```

交互要求：

- 文件名是只读摘要，不使用 input 外观，不显示“已选择”徽标。
- 标题默认取文件名去扩展名，允许修改。
- 来源机构不提供虚假的默认值；placeholder 不能被当作提交值。
- 辅助文案明确说明该值用于来源身份与知识溯源、不是访问权限，并提示当前资料库入口创建后暂不能修改，避免暗示可以事后随意修正。
- 顶部说明不重复解释解析实现；不使用整块蓝色信息卡。
- 主按钮用文档/整理语义图标或无图标，不使用上传图标。
- 提交期间关闭两个按钮和右上角关闭，主按钮显示“正在准备…”，防止重复请求。
- `Escape` 和关闭按钮在非提交状态可关闭；关闭不产生任何后端写入。

### 3.3 恢复态

恢复按钮本身已经表达用户意图，不再增加第二次确认：

```text
恢复文档知识处理
上一次处理没有留下可重试记录；将在原文档上恢复，不会新建文档。
```

点击后：

1. 当前文件动作以 `file_id` 为 owner 进入 busy，禁止重复点击；快速双击只能发出一次请求。
2. 调用 file-scoped existing-file intake。
3. 成功响应必须同时满足 `reused_existing_document=true` 且 `document_id` 与 refs 中已知 `document_id` 相同；不满足时前端不导航并显示稳定错误，后端测试必须防止该情况发生。
4. 成功后进入该原文档详情；若 stage 是 queued/deferred，详情展示现有处理状态。
5. 409/503 时停留文件详情，保留可读错误；不能仅显示会消失的 toast。
6. 请求发出后若用户已切换到另一文件或关闭详情，后台恢复可以完成，但过期响应不得把当前视图强制导航走；重新打开原文件时以重新获取的 refs 为准。

## 4. 实施范围

### 4.1 Frontend：拆开上传表单与资料库已有文件表单

预计修改：

- `frontend/src/components/document-distillation/DocumentDistillationIntakeDialog.tsx`
- 新增 `frontend/src/components/document-distillation/LibraryDocumentOrganizationDialog.tsx`，或在实施时选择同等范围的资料库专用组件名
- `frontend/src/app/(admin)/library/page.tsx`
- `frontend/src/components/library/FileDetailPanel.tsx`
- `frontend/src/lib/document-distillation-workbench.ts`
- `frontend/src/lib/api.ts`

要求：

1. `DocumentDistillationIntakeDialog` 恢复为 upload/new-version 专用组件，移除 `mode="existing_file"` 分支及相应 existing-file API import；不改变 upload 模式的字段、默认策略和新版本行为。
2. 资料库第一次创建使用专用的紧凑组件，只接收 `file_id/original_name`、onCreated 和 open 状态。
3. `DocumentKnowledgeNavigation` 不再用含糊的 `intake` 同时表示创建与恢复；至少拆成 `create_metadata` 和 `recover_file_source`（具体枚举名可调整，但语义必须闭合）。
4. `no_run_artifact` recovery 直接执行 file-scoped API，不打开组件。
5. 资料库专用 API wrapper 拆成两个调用合同：首次创建只暴露 `source_title/source_authority`；精确 `no_run_artifact` 恢复只接收 `file_id/original_name/expected_document_id`，并在 wrapper 内校验返回 id。现有 DTO 仍要求的 `other/local_only/fast/false` 兼容值集中在 wrapper，不散落在组件或页面；恢复请求使用文件名作为不会被该分支写入的兼容 `source_title`，使用 `unknown` 作为不会改变 exact binding 的兼容 authority。
6. 页面保留 `entry=library&library_file_id=...` 返回路径。
7. 页面维护按 `file_id` 归属的恢复 pending 状态；响应只允许更新发起文件的状态，若当前选中文件已变化则不导航。

### 4.2 Backend：本轮保持现有线性化与恢复合同

本轮默认不改生产后端逻辑和数据库 schema。必须保留：

- `POST /document-distillation/library-files/{file_id}/intake` 的 files-row `FOR UPDATE` 线性化边界。
- ready 复用、retryable run 精确重试、`no_run_artifact` 原文档恢复。
- `identity_unproven/ambiguous/binding_drift` 失败关闭。
- canonical ingest 唯一 owner；不得重新引入第二条 source-ingest。

这里的“现有恢复合同”已有直接实现和测试证据：API `1728-1800` 在 exact `no_run_artifact` 分支读取并返回既有 document，测试 `1111-1135` 断言不调用 `create_document`。若实施时该事实因并行改动不再成立，立即停止并重新评审，不允许前端用新建结果冒充恢复。

只有当前端无法在不伪造字段语义的前提下调用现有 API 时，实施者才可先回到计划评审，提出最小 request DTO 收窄；不得在开发中顺手改路由、表结构或解析策略所有权。

### 4.3 错误与可访问性

- 标题或来源机构为空：字段下方直接显示错误，设置 `aria-invalid` / `aria-describedby`，焦点移到第一项错误。
- API 400/403/404/409/503：使用现有可本地化错误映射；表单创建失败时不关闭，恢复失败时文件详情保留错误。
- dialog 标题和描述必须由 `aria-labelledby/aria-describedby` 关联；不再使用 `aria-describedby={undefined}`。
- 所有 label 必须通过 `htmlFor/id` 关联输入框；必填输入设置 `required` / `aria-required`。
- 键盘可达顺序：标题 → 来源机构 → 取消 → 开始整理；关闭按钮可命名。
- 200% zoom 和窄屏 Sheet 下不得横向溢出；长文件名截断但可通过 `title` 或等价可访问文本读取全名。

## 5. 明确非目标

### Now

- 只收口资料库 existing-file 的第一次创建和 `no_run_artifact` 恢复交互。
- 明确两个必填字段、删除五个无关控件、拆开状态语义。
- 保持现有后端幂等和导航合同。

### Later（需要独立问题与批准）

- 文档详情编辑标题、来源机构、文档类型。
- 自动从原文提取来源机构并让用户确认。
- 把 provenance 完整性变成发布前 gate。
- 收窄或版本化 Library-file intake request DTO，删除兼容字段。
- 为 `identity_unproven` 建立专用关联核对/合并界面。

### Not needed

- 在本弹窗显示许可范围、解析方式、高级设置、模型或 OCR provider。
- 新建权限/许可治理平台。
- 更换解析器、系统默认解析策略或 OCR 授权策略。
- 改造独立上传、新版本上传、文档详情 IA、任务列表、问答或发布流程。
- 数据库迁移、worker/queue 改造、真实 OCR/LLM 运行。

## 6. 测试与验收

### 6.1 前端自动化

扩展或新增 DOM 测试，至少覆盖：

1. `unlinked + ready` 显示“开始文档整理”，点击打开资料库专用表单。
2. 表单只出现文件摘要、标题、来源机构；明确断言不存在文档类型、许可范围、高级设置、解析方式和 OCR 授权。
3. 两个字段空值分别触发字段级错误和 focus；有效值快速双击只提交一次。
4. long filename、窄屏状态不破版。
5. `recoverable_run + no_run_artifact` 不出现创建表单，调用 file-scoped API；动作立即 busy，快速二次点击只发出一次请求；响应复用同一 document 后导航。
6. retryable run 继续命中 document-scoped retry。
7. `identity_only_orphan`、terminal、identity_unproven、ambiguous 不调用 create/recover API，并进入 open/inspect 的冻结路径。
8. 恢复请求 pending 时切换或关闭文件详情，响应不得把新的当前视图导航走；重新打开原文件后以最新 refs 投影状态。
9. `DocumentDistillationIntakeDialog` upload 测试继续覆盖 PDF 默认完整识别、手动策略不被 rerender 覆盖、非 PDF 回到 fast。

建议重点文件：

- `frontend/src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx`
- `frontend/src/components/document-distillation/DocumentDistillationProductUx.dom.test.tsx`
- 资料库 page/新专用 dialog 的新 DOM 测试（若现有 runner 无法覆盖 page 状态）

### 6.2 后端回归

即使本轮无后端改动，也运行与合同直接相关的既有测试：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_distillation_api \
  backend.tests.unit.test_document_knowledge_file_resolver \
  backend.tests.unit.test_library_document_knowledge_linearization -v
```

重点不是“测试文件通过”这一表面结果，而是保留以下断言：

- 同一 file 不重复上传、不创建第二个 canonical source ingest。
- ready 打开既有文档。
- retryable run 重试原 run。
- no-run artifact 恢复原 document。
- 并发调用仍由 files-row lock 串行化。
- identity/binding 异常失败关闭。

计划阶段基线证据：上述命令已于 `2026-08-12` 在锚点 `1269ea1a` 运行，`98 tests` 全部通过（`Ran 98 tests in 4.988s`，`OK`）。开发后必须重新运行，不能把该基线结果当作实施后回归结果。

### 6.3 前端构建与视觉验收

```bash
cd frontend
npm run build
```

在 canonical local stack 上用真实浏览器检查，不触发真实 OCR/LLM：

1. 桌面 `/library`，管理员“我的文件”，选中一份已完成资料库索引但尚未关联文档知识的 PDF。
2. 点击“开始文档整理”，截图确认单列紧凑表单、必填和辅助文案。
3. 分别验证空标题、空来源机构、API 失败和提交 busy。
4. 验证成功后 URL 带 `entry=library&library_file_id=...`，返回仍选中原文件。
5. 使用 fixture/mock 或既有测试数据验证 `no_run_artifact` 恢复态；不得为了视觉验收破坏真实数据库制造孤儿。
6. 在窄屏 Sheet 和 200% zoom 下复查无横向溢出、焦点顺序和错误可见性。
7. 确认来源机构辅助文案不会把它描述成访问权限，也不会暗示当前可以在创建后编辑；用户填错后的修改能力明确属于 Later。

视觉通过条件：

- 首屏没有两列错位和大块空白。
- 文件、两个输入和主动作形成单一自上而下阅读顺序。
- 不出现内部枚举、假许可选择或解析策略选择。
- 用户能在不提交的情况下回答“我要整理哪份文件、必须补什么、点击后会发生什么”。

## 7. 实施顺序与停止条件

1. 先补/改 action routing 测试，冻结创建、恢复、核对三类语义。
2. 提取资料库专用表单并补字段、验证、可访问性测试。
3. 将 `no_run_artifact` 改为直接恢复；保留 retryable run 的现有路径。
4. 移除 library page 对 `DocumentDistillationIntakeDialog mode="existing_file"` 的依赖。
5. 运行相关 DOM、后端回归和 frontend build。
6. 启动/复用 canonical local stack 做浏览器视觉与交互验收。
7. 一旦 1.3 的九项完成条件全部有证据即停止；不得顺手实现 Later 项。

若实施中发现必须改变 `source_authority` 身份语义、request DTO、数据库结构或 canonical parse policy，立即停止并回到计划评审，不得用隐藏默认值掩盖契约变化。

## 8. 回滚与发布边界

- 无数据库迁移，回滚应只需要恢复前端路由、专用组件和 API wrapper。
- 后端 intake 幂等与恢复合同保持不变，因此回滚不应需要数据修复。
- 本计划不授权 commit、push、PR、merge 或 deploy；这些阶段分别等待用户授权。
- 开发完成后的浏览器截图、DOM 测试、后端测试和 build 是不同证据，报告时不得互相替代。

## 9. 评审门禁

Claude 首轮必须重点检查：

1. 来源机构是否确实属于创建时不可推迟字段，还是仍可安全移出首次动作。
2. 隐藏兼容值 `other/local_only/fast/false` 是否会造成真实后端行为或合规语义漂移。
3. `no_run_artifact` 直接恢复能否在不重新询问 authority 的情况下保持 exact binding。
4. 状态矩阵是否遗漏会创建第二 document、 rival run 或错误导航的路径。
5. 前端 busy/error ownership 是否足以阻止双击与异步响应竞态。
6. 测试和视觉验收是否能证明用户截图中的问题闭合，而不是只证明组件渲染。

评审结论只有在没有 P0/P1、无未闭合的开发阻断项，并明确给出 `APPROVE / READY FOR DEVELOPMENT` 时才视为可进入开发确认阶段。

## 10. Claude 首轮评审闭环记录

首轮结论：`CHANGES_REQUIRED`。本次修订逐项处理如下：

| Finding | 处理结果 |
|---|---|
| P0 F1：评审环境未能核实文件与行号 | 第 2.4 节补入当前代码的逐项证据账本；闭环复审必须基于这些证据复查，不把首轮工具失败当作代码缺陷 |
| P0 F2：原 document id 复用与“不改后端”可能矛盾 | 已核实 API `1728-1800` 与单测 `1111-1135`；现有后端确实复用原 id 且不调用 create，本轮无需后端生产改动 |
| P1 F3：恢复防重复点击缺测试 | 第 3.3、4.1、6.1 节补入 keyed busy、双击单请求和对应 DOM 断言 |
| P1 F4：状态矩阵遗漏 `identity_only_orphan` | 第 3.1 节新增显式失败关闭行，并要求将现有含糊 intake 映射改为 inspect |
| P2 F5：来源机构填错后的限制不透明 | 第 3.2、6.3 节补入“不是权限、当前创建后暂不可编辑”的诚实文案与视觉验收 |
| Missing：pending 期间切换文件可能被旧响应导航 | 第 3.3、4.1、6.1 节冻结按 file id 归属、过期响应不导航的合同与测试 |

闭环复审范围仅限以上首轮 finding 是否已关闭，以及修订是否引入新的 P0/P1；不得借复审重新扩大到 Later 项。

## 11. Claude 闭环复审结论

Claude 使用只读 `Read/Grep/Glob` 亲自复核计划引用的当前仓库代码与测试，结论如下：

- F1、F2 两个 P0：`CLOSED`。
- F3、F4 和 pending 异步 ownership 三个 P1：`CLOSED`。
- F5 P2：`CLOSED`，且不阻塞开发。
- 新增 P0/P1：无。
- 额外核验：`fast/false` 兼容值不会触发外部解析授权分支，不引入新的 409 回归。
- Final Decision：`READY`（即 `READY FOR DEVELOPMENT`）。

本结论只表示计划具备开发条件，不授权修改生产代码、commit、push、PR、merge、发布或部署；下一步等待用户明确确认开发。

## 12. 开发闭环结果（2026-08-12）

- Claude 在隔离 worktree 中实施；Codex 将范围内改动逐文件同步到当前 `main` 工作区并独立复核，没有 commit、push、PR、merge 或 deploy。
- Codex 首轮代码复核关闭两个 P1：retryable 状态缺失 `run_id` 时不得误走 file-scoped 恢复；切换文件后旧异步响应不得用滞后的 selected-file ref 强制导航。
- 浏览器首轮复核关闭两个 P2：桌面弹窗从共享 `sm:max-w-lg` 的 448px 修正为批准的 520px；200% 缩放错误态增加视口高度上限与内部滚动，表单和动作均可达。
- 当前实现没有生产后端或数据库 schema 改动；上传和新版本入口仍由原共享 intake 组件负责。

最终证据：

1. `node_modules/.bin/tsx src/components/document-distillation/LibraryDocumentOrganizationDialog.dom.test.tsx`：通过。
2. `node_modules/.bin/tsc --noEmit -p tsconfig.json`：通过。
3. `npm run test:library-document-knowledge`：9 个资料库/文档知识入口测试全部通过；仅保留既有 `AlertDialogOverlay` ref warning。
4. 本计划第 6.2 节三个后端模块：98 tests，`OK`。
5. `npm run build`：通过，55 个静态页面生成成功。
6. canonical local stack 浏览器：1280×720 默认态 520×360.39px、无横向溢出；375×667 真实 Sheet 路径内表单完整；640×360（200% 等效）错误态限制在 332px 高、内部可滚动 51px，滚到底后两个动作按钮完整可见。
7. 视觉与交互明细见 `tasks/library-document-organization-design-qa-2026-08-12.md`，结论 `final result: passed`。

停止条件已满足。后续若要 commit、推送、PR 或部署，必须另行授权。
