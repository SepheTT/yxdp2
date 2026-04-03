# OmniTools 二期能力化计划（MCP / Tool / Skill）

## 1. 背景与目标

OmniTools 一期 Web 集成的目标，是把院内定制版 OmniTools 作为一个可选模块挂到主系统里，供所有已登录用户以页面方式直接使用。它解决的是“人通过页面手工操作工具箱”的问题，核心关注点是入口、iframe 同源代理、可用性探测、模块开关和部署隔离。

OmniTools 二期要解决的是另一类问题：把部分稳定、可参数化、可产出 artifact 的能力抽出来，供 agent / MCP / 少量系统 Skill 以编程方式调用。它不是要替代 OmniTools Web 页面，也不是把整个 OmniTools 前端自动点一遍，而是补出“可编排、可复用、可审计”的后端能力层。

二期必须单独做，原因有三点：

- Web 集成与 Tool/Skill 化的权限模型不同。Web 页面按产品要求给所有登录用户；Tool/Skill 仍要服从现有 `run_skill` 和 MCP 能力边界，不能顺手放开给 `viewer`。
- Web 集成与 Tool/Skill 化的运行模型不同。前者偏页面交互；后者必须走现有 `file_id`、staging、artifact、审计和超时控制链路。
- Web 集成与 Tool/Skill 化的评审粒度不同。把二期能力化直接堆进当前 Web 接入 PR，会把权限、运行时、工具设计、测试面和运维说明全部混在一起，风险过高。

本计划文档的目标，是在当前仓库已有实现基础上，定义 OmniTools 二期的正式开发边界、总体架构、首批工具与 Skill 范围，以及建议的分期与 PR 策略，作为下一步开发执行依据。

## 2. 业务边界

- OmniTools Web 页面继续面向所有已登录用户开放，`viewer/member/admin` 都可访问。这一点沿用一期 Web 接入方案，不因二期能力化而收紧。
- Skill 与 MCP 不默认开放给 `viewer`。二期能力化默认仅面向 `member/admin`，并继续复用现有角色 gating 机制。
- `viewer` 依旧不能使用 `run_skill`。当前仓库中，`backend/app/llm/chat_tools.py` 已将 `run_skill` 设为 `member` 才可调用，`backend/app/api/v1/skill_run.py` 的运行接口也要求 `member`。二期不能突破这个边界。
- 二期不做“把整个 OmniTools SPA 包成一个 Skill”。Skill 只承接少量、明确、稳定的多步工作流。
- 二期不替代一期 Web 页面。Web 页面继续存在并服务交互式使用场景；Tool/Skill 则服务自动化和可编排场景。

## 3. 当前仓库能力盘点

### 3.1 已有 MCP 机制

当前 `backend/app/mcp/tools.py` 已经提供统一的 MCP tool 包装层，包含：

- 身份解析与角色判断
- tool gate 校验
- 审计日志写入
- 统一错误映射

现有和二期最相关的 MCP 能力包括：

- `upload_file`：上传文件并返回 `file_id`
- `run_general_task`：提交一个异步 general task
- `get_general_task_status`：轮询 general task 状态
- `list_available_skills`：列出可运行的通用 Skill

`backend/app/mcp/tool_gate.py` 已经具备白名单、角色 gate、source skill matrix 三层机制。现状里：

- `run_general_task` / `upload_file` / `list_available_skills` 是 `member`
- `get_general_task_status` 可查看已存在任务状态

这说明二期不需要另造一套 MCP 基础设施，可以直接复用现有 wrapper、审计和 gating 模式。

### 3.2 已有 Skill 运行机制

当前仓库已经有两层 Skill 运行入口：

- `backend/app/llm/chat_tools.py` 中的 `run_skill`
- `backend/app/api/v1/skill_run.py` 中的公开运行接口

关键现状如下：

- `run_skill` 角色要求是 `member`，`viewer` 无权调用
- `run_skill` 最终会走 `general_task_service.run_skill_sync(...)`
- `run_skill` 已支持携带 `attachment_file_ids`
- `run_skill` 已支持通过 `_prev_artifact_dir` 继承上一次产物目录，形成多轮 artifact 工作流

此外，`backend/app/api/v1/skill_studio.py` 已明确：

- Skill Studio 对 `file_id` / `file_roles` 有完整校验与自动绑定逻辑
- `tool_runtime_v1` 需要 bundle（版本里要有 `bundle_root_path`）
- AI Create 当前不会生成 bundle，因此不适合直接拿来产出依赖 `tool_runtime_v1` 的 OmniTools Skill

这意味着二期首批 OmniTools Skill 更适合采用“仓库内维护的系统 Skill / 导入式 bundle Skill”，而不是完全依赖 AI Create 生成。

### 3.3 已有文件上传、`file_id`、staging、artifact 流程

当前仓库已经具备比较完整的文件运行时链路：

- 上传侧：
  - `backend/app/api/v1/files.py`
  - `frontend/src/lib/api.ts` 里的 `uploadLibraryFiles(...)`
  - `frontend/src/lib/api.ts` 里的 `uploadChatFiles(...)`
  - MCP 侧 `upload_file`
- 任务提交与查询侧：
  - `frontend/src/lib/api.ts` 已有 `createGeneralTask(...)` / `getGeneralTask(...)`
  - 这说明前端对“run -> status -> artifacts”式结果结构已经有现成消费方式
- 运行时文件解析：
  - `general_task_service._resolve_runtime_files(...)` 会把 `file_id` 解析成受 ACL 保护的运行时文件元数据
- 文件 staging：
  - `general_agent_runtime_service.stage_input_files(...)`
  - 会把绑定文件和 runtime file 一起拷入 staged input 目录
  - 对 PDF runtime file 会额外导出 `.parsed.txt`，便于后续脚本和 agent 消费
- artifact 持久化：
  - `general_agent_runtime_service._persist_artifacts(...)`
  - `deep_agent_tool_runtime_service.py` 也复用了这套逻辑
- 对外返回：
  - `general_task_service.get_general_task(...)` 会对 artifact 做脱敏，去掉内部 `stored_path`

这条链路正是 OmniTools 二期最值得复用的基础设施。二期不应自己再造 `file_id -> 本地文件 -> artifact` 流程。

### 3.4 已有 feature flag 机制

当前 feature flag 机制已经成型：

- 后端：`backend/app/api/v1/features.py`
- 前端：`frontend/src/lib/api.ts` 中的 `FeatureFlags` 与 `DEFAULT_FLAGS`

现状特点：

- 前端默认值是 fail-closed
- `/api/v1/features` 负责把后端开关暴露给前端
- 当前 main 分支里还没有 OmniTools 二期专用 flag

因此二期可以直接沿用这套机制扩展，而不是另做一套配置协议。

### 3.5 可以直接复用的部分

建议直接复用：

- MCP wrapper、tool gate、审计日志机制
- `file_id` 上传与解析机制
- staging 与 artifact 持久化机制
- `general_task` 风格的状态轮询与结果返回结构
- 前后端 feature flag 的 fail-closed 模式
- `tool_runtime_v1` / bundle / `node_runtime` 这套已有思路

建议不要直接复用或不要照搬的部分：

- 不要把 OmniTools 能力伪装成大量“一个 operation 一个 Skill”
- 不要依赖 AI Create 直接生成首批 OmniTools Skill
- 不要把浏览器里的整套 SPA 行为搬进 Skill 运行时

## 4. 总体架构建议

建议采用“统一执行层 + 收敛型 MCP/tool + 少量 Skill”的方案。

### 4.1 不做浏览器自动化

不建议做浏览器自动化或“打开 OmniTools Web 页面再点按钮”的方案，原因是：

- 与现有 `file_id`、artifact、审计链路天然割裂
- 运行稳定性差，测试成本高
- 很难做出清晰的 operation 级输入/输出契约
- 浏览器侧 worker / wasm / 外链依赖会把后端调用链复杂度成倍放大

二期应优先把“可参数化、可复用”的能力抽成后端执行操作，而不是录制 UI 操作。

### 4.2 不把整个 OmniTools SPA 当成一个 Skill

不建议把整套 OmniTools SPA 打包成一个超大 Skill，原因是：

- 输入太粗，输出太粗，无法沉淀为稳定的操作契约
- 一旦失败，难以定位具体是哪类能力失败
- 权限与审计粒度过大，不利于后续治理
- 会把页面交互能力和程序化能力混为一谈

更合理的做法是把稳定能力按“能力域”收敛成少数几个工具族，再由少量 Skill 负责编排。

### 4.3 采用收敛型 MCP/tool

推荐不是几十个小工具，而是少数几个收敛型工具：

- `omnitools_pdf`
- `omnitools_image`
- `omnitools_data_transform`
- `omnitools_text_utils`

每个工具内部通过 `operation` 区分具体动作。这样可以：

- 减少权限面与治理面碎片化
- 复用同一类参数校验、artifact 输出、错误码和执行器
- 让 agent 更容易学会调用边界

### 4.4 少量 Skill 承接“多步工作流”

Skill 只负责高层编排，不直接承载所有底层细粒度动作。首批只规划少量系统 Skill，用来把多步处理包装成对业务用户更易理解的能力入口。

### 4.5 为什么不要做“一工具一 Skill”

不建议做“一工具一 Skill”，原因是：

- 同一个底层操作如果既做成 MCP 又再包一层同名 Skill，会产生目录和权限重复
- Skill 列表会迅速膨胀，用户难以分辨何时用 Tool、何时用 Skill
- 大量薄封装 Skill 本质只是参数转发，维护成本高，收益低
- 真正适合做 Skill 的是“多步、带默认策略、面向场景”的工作流，而不是单条命令

## 5. 推荐目录结构

建议二期按下面的目录结构推进：

```text
backend/
  app/
    schemas/
      omnitools.py
    services/
      omnitools_runtime_service.py
      omnitools_operation_registry.py
      omnitools_backend_executor.py
      omnitools_node_executor.py
      omnitools_artifact_service.py
    mcp/
      omnitools_tools.py
    api/
      v1/
        omnitools_tools.py          # 如需 run/status 型接口
  tests/
    unit/
      test_omnitools_runtime.py
      test_omnitools_registry.py
    api/
      test_omnitools_tools.py

storage/
  skill-templates/
    omnitools-document-preprocess/
    omnitools-upload-normalize/
    omnitools-ocr-cleanup/
    omnitools-structured-cleaning/
    omnitools-attachment-pack/

docs/
  omnitools-tools-plan.md
  omnitools-tools-runbook.md

omnitools/
  runner/
  shared/
```

说明：

- `backend/app/services/omnitools_runtime_service.py` 作为统一执行层入口，不让 MCP、Skill、未来批处理各自直接拼命令。
- `omnitools_operation_registry.py` 负责维护“工具族 -> operation -> 执行器”的映射，避免散落在多个文件里硬编码。
- `omnitools_backend_executor.py` 承接适合直接用 Python/后端能力完成的操作。
- `omnitools_node_executor.py` 承接适合复用 JS / Node 生态或 OmniTools 本地 runner 的操作。
- `storage/skill-templates/omnitools-*` 用于沉淀少量系统 Skill 模板或 bundle，而不是生成几十个临时 Skill。

关于 `omnitools/runner/` 与 `omnitools/shared/`：

- 如果一期 Web 接入分支 `feat/omnitools` 尚未合并，建议二期从该分支继续开后续分支，在它已经引入的 `omnitools/` 目录上继续沉淀 runner 与共享代码。
- 不建议在当前 Web 接入 PR 未结束时，把 runner 代码直接继续堆进同一个 PR。

## 6. 统一执行层设计

### 6.1 设计目标

统一执行层要解决三个问题：

- 对上承接 MCP / Skill / 后续批处理，提供一致的输入输出契约
- 对下屏蔽 Python executor 与 Node executor 差异
- 统一接入现有 `file_id`、staging、artifact、审计、超时和 ACL 机制

### 6.2 输入契约

建议定义统一请求模型，例如：

```json
{
  "tool_family": "omnitools_pdf",
  "operation": "extract_text",
  "file_ids": ["file_123"],
  "inline_payload": {},
  "options": {
    "page_range": "1-3",
    "output_format": "markdown"
  },
  "artifact_policy": {
    "persist": true
  },
  "caller": {
    "source": "mcp",
    "user_id": "user_xxx",
    "role": "member"
  }
}
```

输入契约建议包含：

- `tool_family`：收敛型工具名
- `operation`：该工具内部的具体动作
- `file_ids`：输入文件集合
- `inline_payload`：少量非文件型输入
- `options`：operation 专属参数
- `artifact_policy`：是否持久化产物、是否允许多文件输出等
- `caller`：来源、用户、角色、追踪信息

### 6.3 输出契约

建议统一返回如下结构：

```json
{
  "status": "succeeded",
  "summary": "已提取 3 页 PDF 文本",
  "structured_output": {},
  "artifacts": [],
  "warnings": [],
  "trace": {
    "tool_family": "omnitools_pdf",
    "operation": "extract_text",
    "executor": "python"
  }
}
```

输出契约至少包含：

- `status`
- `summary`
- `structured_output`
- `artifacts`
- `warnings`
- `trace`
- `executor` / `execution_backend`

artifact 元数据建议尽量对齐现有 `general_task` 返回风格，继续避免把内部 `stored_path` 直接暴露给客户端。

### 6.4 `file_id` 如何进入执行层

建议完全复用现有链路：

1. 文件从现有上传入口进入系统：
   - HTTP 上传
   - chat 上传
   - MCP `upload_file`
2. 统一拿到 `file_id`
3. 通过 `_resolve_runtime_files(...)` 做 ACL 校验与元数据解析
4. 通过 `stage_input_files(...)` 把文件拷入 staged 运行目录
5. 如输入是 PDF，可复用现有 `.parsed.txt` 导出逻辑

这样做的好处是：

- 不需要 OmniTools 二期单独再管用户可见性
- 能直接复用现有文件审计与 artifact 下载链路
- Skill、MCP 和未来异步任务对文件的理解保持一致

### 6.5 如何产出 artifact

建议统一执行层直接复用 `_persist_artifacts(...)` 的设计思想：

- 执行器只往 staged output 目录写结果
- 统一执行层负责收集产物清单
- 再由 artifact service 负责持久化到 `storage/artifacts/...`
- 最终返回脱敏后的 artifact 元数据给调用方

artifact 建议覆盖：

- 中间清洗后的文本
- 新生成的 PDF / 图片 / 表格
- 打包 zip
- 结构化 JSON 结果
- 诊断日志或 warning 摘要

### 6.6 与现有 `deep_agent` / tool runtime 思路如何兼容

兼容点主要有四个：

- 复用 staging 与 artifact 持久化
- 复用 bundle / `tool_runtime_v1` / `node_runtime` 思路
- 复用审计、超时、结果结构和异步轮询风格
- 复用 Skill 运行时对 runtime file 和前序 artifact 的承接方式

但不建议把所有 OmniTools 操作都硬塞进现有 `general_runs` 语义里。更合理的方案是：

- 直接 MCP/tool 调用走 OmniTools 统一执行层，必要时可有自己的 run/status 记录
- Skill 场景在编排层调用同一执行层
- 对外结果风格尽量向 `general_task` 看齐，但内部记录可以独立为 `omnitools_runs`

这样可以避免把“不是 Skill 的能力调用”全部伪装成 Skill 执行。

### 6.7 哪些能力适合 Node/JS runner，哪些直接用后端实现

更适合直接用后端实现的能力：

- `file_id` 解析、ACL 校验、审计、artifact 注册
- 轻量文本清洗、正则抽取、Markdown 归一化
- 简单表格清洗、打包、格式转换
- 与现有 OCR / 文本解析结果的衔接

更适合 Node/JS runner 的能力：

- 明显依赖 JS 生态、适合复用 OmniTools 前端侧算法或共享模块的处理
- 需要沿用现有 worker / parser / npm 包能力的文件转换
- 需要和未来 `omnitools/` 目录里的共享代码直接复用的能力

建议策略是：优先把“运行链路”统一，再按 operation 选择 Python 或 Node executor；而不是先决定所有东西都必须跑在 Node 或都必须跑在 Python。

### 6.8 同步与异步

考虑到现有 MCP 代理调用存在超时约束，二期应支持两类执行模式：

- 快速 operation：允许直接同步返回
- 慢 operation：走 `run -> status` 异步轮询模式

判断原则：

- 预计 5 到 10 秒内能完成的，优先同步
- 涉及多页 PDF、批量图片、表格打包等操作的，优先异步

## 7. MCP 工具设计

首批建议只做 4 个收敛型工具，不继续拆成几十个小工具。

### 7.1 `omnitools_pdf`

用途：

- 处理 PDF 级能力，供 agent 在“看文档、拆文档、转文档、产出文档 artifact”时调用

operation 列表：

- `inspect`
- `extract_text`
- `render_pages`
- `split`
- `merge`
- `normalize_for_upload`

典型输入：

- 一个或多个 PDF `file_id`
- `page_range`
- 输出格式参数

典型输出：

- PDF 元数据（页数、尺寸、是否扫描件）
- 提取后的文本或 Markdown
- 页面图片 artifact
- 拆分后 PDF artifact
- 合并后 PDF artifact

什么时候适合被 agent 调用：

- 用户上传病历、知情同意书、检查报告后，需要先做基础预处理
- Skill 编排前需要知道 PDF 是否可直接抽文本、是否需要转图片/OCR
- 需要给后续流程产出标准化 PDF 或页面图像

为什么不继续拆更细的小工具：

- 这些操作共享同一类输入、同一类依赖和同一套 artifact 输出方式
- 拆成 `pdf_split`、`pdf_merge`、`pdf_extract_text` 这类工具会迅速碎片化
- 对 agent 来说，先学会一个 `omnitools_pdf(operation=...)` 比学 6 个近似工具更稳

### 7.2 `omnitools_image`

用途：

- 处理扫描图、截图、照片等图像型输入

operation 列表：

- `inspect`
- `ocr`
- `normalize_scan`
- `crop_regions`
- `convert_format`

典型输入：

- 图片 `file_id`
- OCR 语言或版面参数
- 需要裁剪的区域描述

典型输出：

- 图像元数据
- OCR 文本
- 归一化后的图片 artifact
- 裁剪后的局部图片 artifact
- 格式转换后的图片或 PDF artifact

什么时候适合被 agent 调用：

- 用户上传的是拍照件、扫描件、截图
- 需要先去噪、旋转、纠偏、裁剪，再进入 OCR 或文本整理
- 需要把多种图片格式统一成下游可消费格式

为什么不继续拆更细的小工具：

- 图像类能力天然共享预处理链路
- 单独拆成十几个图像工具会增加参数学习成本和权限治理成本

### 7.3 `omnitools_data_transform`

用途：

- 处理 CSV / XLSX / TSV / JSON 之间的结构化数据转换与清洗

operation 列表：

- `inspect_table`
- `normalize_headers`
- `convert_sheet`
- `filter_map`
- `package_dataset`

典型输入：

- 一个或多个结构化文件 `file_id`
- 字段映射规则
- 过滤条件
- 输出格式偏好

典型输出：

- 字段信息、样例行、空值统计
- 清洗后的 CSV / XLSX / JSON artifact
- 字段映射结果
- 打包后的数据集 artifact

什么时候适合被 agent 调用：

- 用户上传检验结果表、处方导出、统计表格，需要统一列名和编码
- Skill 需要在后续分析前先把结构化数据整理成固定 schema

为什么不继续拆更细的小工具：

- 这些操作本质上都围绕“结构化表数据整理”
- 使用一个收敛工具更利于后续沉淀字段映射策略和错误处理约定

### 7.4 `omnitools_text_utils`

用途：

- 处理纯文本与轻结构文本的清洗、拼接、抽取和归一化

operation 列表：

- `clean_text`
- `segment_text`
- `regex_extract`
- `markdown_normalize`
- `merge_fragments`

典型输入：

- 文本内容本身，或由 `file_id` 解析出的文本
- 正则或规则参数
- 输出风格参数

典型输出：

- 清洗后的纯文本
- 分段结果
- 结构化抽取结果
- 归一化 Markdown
- 合并后的正文 artifact

什么时候适合被 agent 调用：

- OCR 结果噪声较大，需要清洗、去重、重排
- 多段文本需要合并成可进一步分析的稿件
- 需要快速抽取固定模式字段

为什么不继续拆更细的小工具：

- 文本工具过碎会造成命名重复和 agent 选型混乱
- 这一类 operation 非常适合共享同一输入输出契约

## 8. Skill 设计

首批只规划 5 个 Skill，并明确它们是“多步工作流 Skill”，不是底层 operation 的同义包装。

这些 Skill 建议作为仓库维护的系统 Skill / 模板 Skill 引入，而不是依赖 AI Create 临时生成。

### 8.1 文档预处理

依赖的底层工具：

- `omnitools_pdf`
- `omnitools_image`
- `omnitools_text_utils`

为什么适合做成 Skill：

- 它通常包含“判断 PDF 类型 -> 转页图 / OCR -> 清洗文本 -> 输出标准化附件”的多步流程
- 单个工具不足以表达完整业务意图

适合的用户场景：

- 对上传病历、检查单、出院小结做通用预处理
- 为后续药学点评、质控或归档生成标准化输入

### 8.2 上传材料标准化

依赖的底层工具：

- `omnitools_pdf`
- `omnitools_image`
- `omnitools_data_transform`

为什么适合做成 Skill：

- 它强调“按上传批次统一规范”，属于场景化多文件工作流
- 需要默认策略，例如统一命名、统一格式、统一输出目录

适合的用户场景：

- 护士站、药学部、质控侧一次上传一批混合附件，希望自动整理成标准格式

### 8.3 OCR 文本整理

依赖的底层工具：

- `omnitools_image`
- `omnitools_text_utils`

为什么适合做成 Skill：

- 核心价值不在 OCR 本身，而在 OCR 之后的去噪、重组、分段、保留版面痕迹等处理
- 这类策略适合以 Skill 模板沉淀，而不是让 agent 每次重新拼参数

适合的用户场景：

- 纸质扫描病历、拍照上传单据、表单截图转文字

### 8.4 结构化数据清洗

依赖的底层工具：

- `omnitools_data_transform`
- `omnitools_text_utils`

为什么适合做成 Skill：

- 字段归一、空值处理、列名映射、格式修正往往是一整套规则
- 做成 Skill 后更适合结合业务语境复用

适合的用户场景：

- 检验明细、处方导出、表格附件标准化

### 8.5 附件整理打包

依赖的底层工具：

- `omnitools_pdf`
- `omnitools_image`
- `omnitools_data_transform`

为什么适合做成 Skill：

- 本质是“多输入、多输出、带打包”的工作流
- 需要按既定目录结构和命名规范产出 artifact

适合的用户场景：

- 交付一个整理好的附件包给后续审核、归档或外部交换系统

## 9. 权限与开关设计

### 9.1 Web 页面权限与 Skill 权限差异

建议明确分离三类开关和权限：

- `FEATURE_OMNITOOLS`
  - 只控制 OmniTools Web 页面与 iframe 代理能力
  - 页面继续按“一期要求”给所有已登录用户
- `FEATURE_OMNITOOLS_TOOLS`
  - 控制 OmniTools MCP/tool 能力
  - 默认仅 `member/admin` 可用
- `FEATURE_OMNITOOLS_SKILLS`
  - 控制首批 OmniTools Skill 是否可见、可发布、可运行
  - 默认仅 `member/admin` 可用，且仍复用现有 `run_skill` 权限边界

这两个二期开关建议叠加在现有全局能力开关之上：

- `FEATURE_OMNITOOLS_TOOLS` 仅在现有 MCP 总开关开启时才有意义
- `FEATURE_OMNITOOLS_SKILLS` 仅在现有 Skill / general engine 运行能力开启时才有意义

### 9.2 角色建议

建议首批能力边界如下：

- `viewer`
  - 可使用 OmniTools Web 页面
  - 不可调用 OmniTools MCP/tool
  - 不可调用 OmniTools Skill
- `member/admin`
  - 可使用 OmniTools Web 页面
  - 可调用 OmniTools MCP/tool
  - 可运行 OmniTools Skill

这与当前仓库既有边界一致，也能避免“因为 Web 放开了，所以 Skill 也顺手放开”的权限漂移。

### 9.3 fail-closed 行为

默认关闭时应表现为：

- `FEATURE_OMNITOOLS=false`
  - Web 页面入口不显示或不可访问
- `FEATURE_OMNITOOLS_TOOLS=false`
  - OmniTools MCP tool 不注册或调用即返回 disabled / forbidden
- `FEATURE_OMNITOOLS_SKILLS=false`
  - OmniTools Skill 不出现在可运行列表中，运行接口 fail-closed

前端如需展示相关入口，应同步扩展 `FeatureFlags` 与默认值，继续沿用当前 `frontend/src/lib/api.ts` 的 fail-closed 做法。

## 10. 分期开发建议

### Phase 0：能力盘点与接口确定

目标：

- 完成能力盘点
- 确认首批 4 个 MCP 工具和 5 个 Skill 的边界
- 确认统一执行层输入/输出契约
- 确认 Python executor 与 Node executor 的拆分原则

交付物：

- 本计划文档
- schema 草案
- operation registry 草案

### Phase 1：统一执行层

目标：

- 落 `omnitools_runtime_service`
- 打通 `file_id -> staging -> execute -> artifact -> response`
- 落基础 run/status 能力与错误模型

交付物：

- 统一执行层 service / schema / tests
- 与现有 artifact 链路打通

### Phase 2：首批 MCP 工具

目标：

- 上线 4 个收敛型工具
- 接入现有 MCP wrapper、tool gate、审计日志
- 支持同步与异步两类调用

交付物：

- `omnitools_tools.py`
- operation 校验
- 角色 gating
- API / MCP 测试

### Phase 3：首批 Skill

目标：

- 以系统 Skill / 模板 Skill 形式落 5 个高层工作流
- 接入统一执行层
- 保持 `viewer` 不可运行

交付物：

- Skill 模板或 bundle
- Skill 运行测试
- 场景样例文档

### Phase 4：测试、文档、运维说明

目标：

- 完成权限、artifact、超时、回归测试
- 补运行说明、配置说明、运维说明
- 完成与一期 Web 集成边界的最终核对

交付物：

- 测试补齐
- runbook
- 部署与开关说明

### 建议的后续分支 / PR 策略

二期开发不应与当前 Web 接入 PR 混在一起。

建议策略如下：

- 如果 `feat/omnitools` 还在评审中：
  - 从 `feat/omnitools` 继续切后续分支，而不是继续往当前 Web 接入 PR 直接堆功能
  - 建议分成 stacked PR：
    - `feat/omnitools-runtime`
    - `feat/omnitools-mcp-tools`
    - `feat/omnitools-skills`
- 如果 `feat/omnitools` 已合并到 `main`：
  - 再从 `main` 开等价后续分支

这样做的原因是：

- 二期需要复用一期引入的 `omnitools/` 目录和相关配置思路
- 但权限、运行时、测试面已经明显超出“Web 接入”主题
- 分 PR 更利于把运行层、工具层、Skill 层分别评审

## 11. 验收标准

- `viewer` 仍不能使用 Skill
- `viewer` 默认不能调用 OmniTools MCP/tool
- `member/admin` 能调用 OmniTools 能力
- `FEATURE_OMNITOOLS` 与 `FEATURE_OMNITOOLS_TOOLS` / `FEATURE_OMNITOOLS_SKILLS` 边界清晰
- 文件输入链路可跑通：上传后得到 `file_id`，并能进入统一执行层
- artifact 输出链路可跑通：执行结果能持久化并以脱敏元数据返回
- Web 页面与 Tool/Skill 能力边界清晰，不把页面交互逻辑塞进 Skill
- 首批工具维持收敛型设计，不出现几十个重复小工具
- 首批 Skill 维持少量高价值场景，不出现大量“operation 同义 Skill”
- 统一执行层可同时支撑 Python executor 与 Node executor

## 12. 风险与暂不纳入范围

首批不建议纳入的能力：

- 强交互式图片编辑器
- 强交互式 PDF Editor
- 需要复杂拖拽、可视化编排、实时画布反馈的工具
- 明显依赖浏览器状态和用户即时交互的功能

原因是：

- 这类能力更适合留在 Web 页面，不适合首批后端化
- 很难抽象成清晰稳定的 MCP 输入/输出契约
- 后端化后测试与回归成本会非常高

潜在技术难点：

- OmniTools 前端生态里部分 wasm / worker / npm 依赖在服务端场景下不一定能直接复用
- 某些文件转换能力如果依赖浏览器 API，需要额外做 Node 侧替代实现
- 大文件、多页 PDF、批量图像处理可能引入更严格的超时和资源隔离要求
- artifact 继承和多轮处理虽然已有基础，但如果跨运行链路设计不严，容易带来权限与数据泄漏风险

因此首批建议聚焦：

- 可后端化、可参数化、可审计、可产出 artifact 的稳定能力
- 先做 PDF / 图像 / 结构化数据 / 文本四大能力域
- 把复杂交互型工具继续留在 OmniTools Web 页面中使用

---

结论：OmniTools 二期应作为一期 Web 接入之后的独立能力化项目推进，采用“统一执行层 + 4 个收敛型 MCP/tool + 5 个系统 Skill”的方案，严格保持 Web 权限与 Skill 权限分离；开发上建议从 `feat/omnitools` 再开后续分支或在其合并后另开分支，以 stacked PR 方式推进，不与当前 Web 接入 PR 混做。
