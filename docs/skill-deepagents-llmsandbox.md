# 双引擎 Skill Runtime 方案

## Summary

保留现有两类 skill，不新增第三类：

- `medical_strict`：继续走现有严格 DSL / graph 工作流，禁止 agent runtime 与代码执行
- `general_flexible`：保留现有 prompt 模式，并新增可选 `deep_agent` 子模式

`deep_agent` 只作为 `general_flexible` 的运行子模式存在，不替换整个平台 skill 内核。运行时使用：

- `Deep Agents`：agent 编排与文件/命令工具
- `llm-sandbox`：代码执行隔离
- `gVisor`：生产环境容器 runtime 加固
- `DuckDB + openpyxl/xlrd + 文档解析依赖`：文件处理能力

v1 目标不是“完全兼容 Claude Skills”，而是让通用类 skill 获得受控的 agent/code-exec 能力，同时不破坏现有医疗 strict 链路、文件绑定、知识库、审计和 general prompt skill。

## Key Changes

### 1. Skill 模型与配置

- 保留现有 `execution_profile = medical_strict | general_flexible`
- 在 `skill_versions` 上新增：
  - `runtime_mode = default | deep_agent`
  - `agent_policy_json`
  - `runtime_status = ready | failed`
  - `runtime_error_text`
- 约束：
  - `medical_strict` 只能使用 `runtime_mode=default`
  - `general_flexible` 默认 `runtime_mode=default`
  - 只有 `general_flexible` 才允许选 `deep_agent`
  - `runtime_mode=deep_agent` 的版本，`runtime_status` 必须为 `ready` 才可执行；`failed` 状态的版本在 `list_review_skills`、Chat 自动匹配、`run_skill` 中均视为不可运行（runnable=false），执行时返回 400
- `runtime_status` 生命周期（仅 `runtime_mode=deep_agent` 时生效，`default` 模式该字段始终为 `NULL`）：
  ```
  创建/编辑 version（runtime_mode=deep_agent）
    → runtime_status = NULL（未验证）
    │
    ▼
  发布（publish）时触发 preflight 校验（仅校验版本自身不可变属性）：
    1. sandbox_image 存在且可拉取
    2. agent_policy_json 合法（字段完整、max_steps > 0）
    │
    ├── 全部通过 → runtime_status = ready
    └── 任一失败 → runtime_status = failed, runtime_error_text = 具体原因
        发布仍然成功（版本进入 published 状态），但 runnable=false
    │
    ▼
  修复后可手动重新触发校验：
    PUT /skills/{id}/versions/{vid}/revalidate → 重跑 preflight → 更新 status

  注意："至少绑定一个文件"不在 preflight 中校验（绑定关系是 skill 级可变状态，
  不属于版本不可变属性）。绑定文件检查在执行时进行：
    - run_skill / general_runs 入队时解析绑定文件，若结果为空则直接返回错误
      {"error": "no_bound_files", "message": "该技能未绑定任何文件，无法执行"}
    - 这样绑定变更无需触发 runtime_status 重算，也不会出现 ready 版本因绑定变更而静默失效
  ```
  - `runtime_mode=default` 的版本不走此流程，`runtime_status` 保持 `NULL`，runnable 判定不受影响
- `agent_policy_json` v1 固定包含：
  - `allow_code_execution: true`
  - `allow_network: false`
  - `allow_runtime_install: false`
  - `max_steps: 12`
  - `sandbox_image: "skill-runtime:latest"`
  - `allowed_paths: ["/input", "/work", "/output"]`
  - `enabled_tools: ["ls", "read_file", "write_file", "edit_file", "glob", "grep", "execute"]`
- v1 不启用：
  - `web_search`
  - `fetch_url`
  - `task` 子代理
  - 任意外网访问
  - 运行时 `pip install`

### 2. 生成、编辑、发布规则

- Skill 创建/编辑时决定默认运行模式：
  - 医疗类 skill：运行模式隐藏，固定 strict
  - 通用类 skill：可选 `Prompt` 或 `Deep Agent`
- 运行时权限规则：
  - `prompt -> deep_agent` 不允许通过调用参数临时升权
  - `deep_agent` + `safe_mode=true`：**拒绝执行**（不降级到 prompt，因为 prompt 路径不加载绑定文件，语义不等价）
- 已发布版本冻结 `runtime_mode` 和 `agent_policy_json`
- 通用 skill 现有 `skill_md_path / logic_notes` 继续作为指令来源；`deep_agent` 读取同一份 skill 内容作为 agent instructions，不重造一套 authoring 格式
- v1 不做 Claude Skill bundle 安装兼容；后续如需兼容，再在 `pack_format` 上扩展

### 3. 运行时分流

- `medical_strict`
  - 完全保持现状
  - 继续走 `compiled_dsl_json` + graph workflow
  - 不接入 Deep Agents
  - 不接入代码执行
- `general_flexible + runtime_mode=default`
  - 完全保持现状
  - 继续走 `build_system_prompt()` + `call_llm_raw()`
- `general_flexible + runtime_mode=deep_agent`
  - 新增 `general_agent_runtime_service`
  - 执行流程固定为：
    1. 解析 skill version 与 `agent_policy_json`
    2. 解析该 skill 当前启用的绑定文件
    3. 将可访问的原始文件从受管存储复制到 sandbox `/input`，只读
    4. 创建 `/work` 可写工作目录、`/output` 结果目录
    5. 用 Deep Agents 创建 agent，backend 通过自定义 adapter 接 `llm-sandbox`
    6. agent instructions 由 skill markdown + 文件清单 + 安全规则组成
    7. agent 在 sandbox 内读文件、写临时脚本、执行命令、产出结果
    8. 平台收集文本输出、结构化结果、生成文件清单并返回
- `run_skill` 的同步调用规则：
  - `deep_agent` 也支持同步执行
  - 单次超时 `120s`（多轮 LLM 调用 + sandbox 执行需要足够时间窗口）
  - 超时或 sandbox 失败时返回显式错误
  - **审计要求**：同步 `deep_agent` 调用也必须创建 `general_runs` 记录（status 直接从 running → succeeded/failed），确保 `agent_trace_json`、`bound_files_snapshot_json`、`output_artifacts_json` 落库。不允许出现"同步执行成功但无审计记录"的情况
- 现有异步 `general_runs` 路径同步支持 `deep_agent`
  - 后台 worker 执行 agent run
  - 保留 queued/running/failed/succeeded 状态流转
  - **绑定文件快照**：入队时将当前 resolved 的绑定文件列表（file_id + stored_path + file_sha256）写入 run 记录的 `bound_files_snapshot_json` 字段；worker 执行时使用该快照而非重新查询绑定关系。防止入队后绑定变更导致执行范围漂移，保证审计可追溯
  - **调用者身份快照**：入队时 `user_id`（复用现有字段）记录调用者，新增 `caller_is_admin` 冻结管理员标志。worker 执行时用此组合校验文件访问权限，不依赖 ambient context。审计日志中可追溯"谁授权了这次执行"

### 4. 文件边界、权限和执行隔离

- `deep_agent` 只能访问 skill 已绑定、且当前调用者可读的文件
- 文件来源固定为 `skill_kb_bindings -> kb_documents.source_file_id -> files.stored_path`
- v1 保持现有绑定前提不变：
  - 文件必须已经进入资料库
  - 文件必须 `is_searchable=true` 后才能绑定
- sandbox 文件布局固定：
  - `/input`：绑定文件，只读
  - `/work`：临时代码和中间产物，可写
  - `/output`：最终产物，可写
- 每个路径的唯一传输方式（不允许混用）：
  - `/input`：**Docker bind mount `:ro`**（host 临时目录 → 容器 `/input`，只读，不可绕过）。不使用 `copy_to_runtime()`，避免文件同时存在于 mount 和 copy 两个来源
  - `/work`：容器创建时为空目录；如需预置种子文件（v1 暂无此需求），使用 `copy_to_runtime()` 写入
  - `/output`：容器内 agent 写入；执行完成后平台通过 `copy_from_runtime()` 导出产物
- 此策略依赖 Docker backend，与 v1 只支持 Docker 的决定一致。v2 Kubernetes backend 可改用 PVC `readOnly: true`
- **host 临时目录清理策略**（staged input 和导出的 output 均为用户文档副本，必须及时清理）：
  - 正常完成/失败：`general_agent_runtime_service` 在 run 结束的 finally 块中删除该 run 的 host 临时目录
  - 进程崩溃/未正常清理：启动时 + 每小时运行一次 janitor，扫描 `{STAGED_DIR}/` 下超过 2 小时的目录并删除
  - 临时目录命名规则：`{STAGED_DIR}/{run_id}/`，便于 janitor 识别归属
- host 文件系统、环境变量、密钥、仓库目录都不挂进 sandbox
- `llm-sandbox` adapter API 使用规则：
  - `execute_command()`：执行 shell 命令（不能误用 `run()`）
  - `copy_from_runtime()`：仅用于从 `/output` 导出产物
  - `copy_to_runtime()`：仅用于向 `/work` 写入种子文件（v1 不使用）
  - 禁止向 `/input` 使用 `copy_to_runtime()`（`/input` 由 mount 独占）
- v1 运行后端：
  - **v1 只支持 Docker backend**（降低实现复杂度）
  - Kubernetes backend 留待 v2，届时 `/input` 只读可改用 `readOnlyRootFilesystem` 或 PVC `readOnly: true`
- 生产运行要求：
  - Docker backend + `gVisor`（v1）
  - sandbox 无网络
  - CPU / memory / wall-clock timeout 限制
- DuckDB 安全配置固定（通过镜像预置 `/etc/duckdb_init.sql` 注入，不依赖 agent 行为）：
  - `enable_external_access=false`
  - 仅允许 `/input`、`/work`
  - 禁止自动扩展安装/加载
  - `SET lock_configuration = true`（锁定后不可被 agent 代码覆盖）
- 依赖镜像固定预装：
  - `duckdb`
  - `openpyxl`
  - `xlrd`
  - `PyMuPDF`
  - `python-docx`
  - `python-pptx`
  - `Pillow`
  - `reportlab`
  - `defusedxml`

### 5. 结果、审计与前端

- 扩展 `general_runs`：
  - `runtime_mode`
  - `sandbox_session_id`
  - `bound_files_snapshot_json`（入队时冻结的绑定文件列表，worker 执行时使用此快照）
  - `caller_is_admin`（入队时冻结的管理员标志，决定是否可访问系统级文件）
  - 注意：调用者身份复用现有 `user_id` 字段（已存在于 general_runs 表），不新增 `caller_user_id`。`user_id` + `caller_is_admin` 共同构成完整的授权快照
  - `agent_trace_json`（schema 见下方）
  - `output_artifacts_json`
  - `error_stage`
- `agent_trace_json` v1 schema：
  ```json
  {
    "steps": [
      {
        "step": 1,
        "tool": "execute",
        "command_summary": "python /work/analyze.py",
        "exit_code": 0,
        "duration_ms": 2300,
        "timestamp": "2026-03-07T10:00:00Z"
      }
    ],
    "total_llm_calls": 3,
    "total_duration_ms": 45000
  }
  ```
  v1 只记录 tool call 摘要，不记录完整 LLM prompt/response（数据量过大）。
- `run_skill` / general run 返回补充：
  - `runtime_mode`
  - `artifacts[]`
  - `warnings[]`
- 前端创建/编辑通用 skill 时新增运行模式选择：
  - `Prompt`
  - `Deep Agent`
- 前端运行结果页新增：
  - 运行模式标记
  - 生成文件列表
  - 警告/超时/被拒命令摘要
- 审计必须记录：
  - 使用了哪些绑定文件
  - 运行模式
  - sandbox image
  - 关键命令摘要
  - 产物列表
- `safe_mode=true` 时：
  - `runtime_mode=default` 的 skill：正常执行，无影响
  - `runtime_mode=deep_agent` 的 skill：**拒绝执行**，返回错误 `{"error": "deep_agent_disabled", "message": "该技能需要代码执行能力，当前处于安全模式，无法运行。请关闭安全模式后重试。"}`
  - 不降级到 prompt 路径（因为 prompt 路径不加载绑定文件，降级后语义不等价，会产生误导性结果）

## Public Interfaces / Types

- `CreateSkillVersionRequest` / 编辑 version 请求增加（`runtime_mode` 的唯一归属是 version，不在 skill 级设置）：
  - `runtime_mode?: "default" | "deep_agent"`
  - `agent_policy?: object`
- `CreateSkillRequest` 不包含 `runtime_mode`（首版本创建时通过 `CreateSkillVersionRequest` 指定）
- `general task` 请求增加：
  - `safe_mode?: boolean`
- `run_skill` 工具返回增加：
  - `runtime_mode`
  - `artifacts`
  - `warnings`
- 新增 API：
  - `PUT /skills/{id}/versions/{vid}/revalidate`：重新触发 deep_agent preflight 校验，更新 `runtime_status`
- 新增内部 service：
  - `general_agent_runtime_service`
  - `sandbox_backend_adapter`
- 新增运行时约束：
  - 当 `execution_profile="medical_strict"` 时，提交 `runtime_mode="deep_agent"` 直接 400
  - 当 `runtime_mode="deep_agent"` 且 `safe_mode=true` 时，拒绝执行并返回 `deep_agent_disabled` 错误
  - 当 `runtime_mode="deep_agent"` 且 `runtime_status!="ready"` 时，拒绝执行并返回 400

## Test Plan

- 医疗类 skill 创建、发布、执行完全不变
- 通用类 `runtime_mode=default` 的 skill 执行结果与当前行为一致
- 通用类 `runtime_mode=deep_agent` 可读取绑定的 Excel / PDF / Word / txt 文件并返回结果
- `deep_agent` 无法读取未绑定文件、仓库文件、环境变量、宿主路径
- `deep_agent` 无法联网、无法运行时安装依赖
- `safe_mode=true` 时 `deep_agent` skill 被拒绝执行（返回明确错误），不降级到 prompt
- `runtime_status=failed` 的 `deep_agent` 版本在 list/match/run 中均不可用
- 发布 `deep_agent` 版本时 preflight 校验：镜像不存在 → failed；policy 非法 → failed（不校验绑定文件，该检查在执行时进行）
- 执行 `deep_agent` skill 时若无绑定文件，返回 `no_bound_files` 错误（不依赖 publish preflight）
- `revalidate` 接口可将 failed 版本重新校验为 ready
- 异步 run 记录中 `user_id` 和 `caller_is_admin` 均正确持久化，与入队时一致
- 绑定文件权限仍然有效：不可读文件不会被复制进 sandbox
- 异步 run 入队后修改绑定文件，worker 执行仍使用入队时的快照（不漂移）
- `deep_agent` skill 无绑定文件时执行返回 `no_bound_files` 错误（不依赖 runtime_status）
- 异步 run 记录中 `user_id` 和 `caller_is_admin` 均正确持久化
- host 临时目录在 run 完成后被清理；janitor 能清理超时的残留目录
- `run_skill` 同步调用在超时、命令失败、沙箱失败时返回稳定错误结构
- 同步 `deep_agent` 调用完成后 `general_runs` 中存在对应记录，含 trace/artifacts/snapshot
- 后台 `general_runs` 对 `deep_agent` 的 queued/running/succeeded/failed 流转正确
- 结果页能看到 artifacts、warnings、runtime_mode
- 审计日志能追踪所用文件、关键命令和输出产物
- 现有 library upload / file binding / chat reference / medical review 主流程不回归

## Assumptions And Defaults

- v1 不改 `medical_strict` 的任何执行语义
- v1 不做 Claude Skill bundle 安装兼容，只做通用 skill 的 deep-agent 子模式
- v1 不启用子代理、网页工具、外网访问
- v1 允许 agent 在 sandbox 内临时写 Python 并执行
- v1 的 agent 只围绕 skill 绑定文件工作，不接受任意本地路径
- v1 的运行模式由 skill 版本在创建/编辑时确定；运行时不允许升权，safe_mode 下 deep_agent 拒绝执行而非降级
- v1 `deep_agent` 模式预期性能：
  - 冷启动（含 Docker 容器创建）：3-8s
  - 单次执行端到端：15-60s（取决于 LLM 轮次和数据量）
  - LLM 调用次数：2-6 次/execution
  - 成本约为 prompt 模式的 3-5 倍
