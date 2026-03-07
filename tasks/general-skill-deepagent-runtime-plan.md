# 通用 Skill Deep-Agent Runtime 与导入兼容层实施方案

## Summary

按两条主线推进，但必须分阶段完成：

- **主线 A：先把自有通用 skill 的 `deep_agent` 运行时做成稳定产品**
- **主线 B：在运行时稳定后，再做外部开源 skill 的导入兼容层**

产品边界固定如下：

- `medical_strict`：完全保持现有严格链路，不接 Deep Agents，不接代码执行
- `general_flexible`：版本级 `runtime_mode`
  - `default`
  - `deep_agent`
- `runtime_mode` 归属于 **skill version**
- `deep_agent` 在线执行时使用：
  - `Deep Agents`
  - `llm-sandbox`
  - Docker backend
  - `gVisor`
- v1 **不做**外部开源 skill 直接导入运行；先完成自有 runtime 闭环

## Phase 1：通用 Skill Deep-Agent Runtime 闭环

### 1. 数据模型与发布门禁

- 在 `skill_versions` 新增：
  - `runtime_mode`
  - `agent_policy_json`
  - `runtime_status`
  - `runtime_error_text`
- 在 `general_runs` 新增：
  - `runtime_mode`
  - `sandbox_session_id`
  - `bound_files_snapshot_json`
  - `caller_is_admin`
  - `agent_trace_json`
  - `output_artifacts_json`
  - `error_stage`
- 复用现有 `general_runs.user_id` 作为调用者身份，不新增 `caller_user_id`
- `runtime_mode` 只允许挂在 version 上，不进入 skill-level create
- `runtime_status` 只对 `runtime_mode=deep_agent` 生效：
  - publish 时做 version-level preflight
  - 通过后 `ready`
  - 失败后 `failed`
- preflight 只检查不可变版本属性：
  - image 可用
  - policy 合法
- “是否绑定文件”不进入 preflight，在执行期检查

### 2. 运行时分流与执行路径

- `medical_strict`
  - 完全不改
- `general_flexible + runtime_mode=default`
  - 继续走现有 prompt 执行路径
- `general_flexible + runtime_mode=deep_agent`
  - 新增 `general_agent_runtime_service`
  - 同步 `run_skill` 与异步 `general_runs` 都走同一套 deep-agent 执行逻辑
  - 同步调用也必须写 `general_runs`
- 执行流程固定：
  1. 读取已发布 version
  2. gate `runtime_status=ready`
  3. 解析当前调用者可读且已绑定的文件
  4. 若无绑定文件，直接返回 `no_bound_files`
  5. 冻结 run 快照：
     - `user_id`
     - `caller_is_admin`
     - `bound_files_snapshot_json`，至少包含 `file_id + stored_path + file_sha256`
  6. 构造 sandbox 输入
  7. 启动 Deep Agents
  8. 收集输出、trace、artifacts、warnings
  9. 落库并返回结果

### 3. 文件边界与安全执行

- 只允许访问：
  - 该 skill 已绑定文件
  - 且当前调用者有权限读取的文件
- `/input`：
  - host 临时目录 staging
  - Docker bind mount `:ro`
  - 不允许 `copy_to_runtime()` 写入 `/input`
- `/work`：
  - 容器内可写工作目录
  - v1 不预置种子文件
- `/output`：
  - agent 写结果
  - 用 `copy_from_runtime()` 导出
- `llm-sandbox` adapter 规则：
  - `execute_command()` 只跑 shell
  - `copy_from_runtime()` 只用于 `/output`
  - `copy_to_runtime()` 只允许未来向 `/work` 写种子文件，v1 默认不用
- sandbox 规则：
  - Docker backend only
  - 无网络
  - 固定镜像依赖
  - CPU / memory / timeout 限制
- host staging 目录清理：
  - run 完成后 finally 清理
  - 启动时 + 周期 janitor 清理超时残留目录

### 4. 作者侧与运营侧能力

- 通用 skill 创建/编辑 version 时可选：
  - `Prompt`
  - `Deep Agent`
- 新增 `revalidate` API，修复后可重跑 preflight
- `list_review_skills` / Chat 自动匹配 / `run_skill` 都要接入 runnable gate：
  - `general_flexible`
  - published + installed
  - published version exists
  - 若 `deep_agent` 则 `runtime_status=ready`
- `safe_mode=true` 时：
  - `default` 正常执行
  - `deep_agent` 直接拒绝执行
  - 不做 prompt fallback
- 前端补：
  - 运行模式选择
  - runtime_status 展示
  - runtime_error_text 展示
  - run trace / artifacts / warnings 展示

## Phase 2：稳定性与通用文件处理能力

### 1. 文件处理能力做实用化

- 先覆盖：
  - `.xlsx`
  - `.xls`
  - `.csv`
  - `.tsv`
  - `.pdf`
  - `.docx`
  - `.txt`
  - `.md`
- 镜像依赖固定：
  - `duckdb`
  - `openpyxl`
  - `xlrd`
  - `PyMuPDF`
  - `python-docx`
  - `python-pptx`
  - `Pillow`
  - `reportlab`
  - `defusedxml`
- 结果约定统一：
  - 文本输出
  - `artifacts[]`
  - `warnings[]`
  - `agent_trace_json`

### 2. 通用 skill 的适用边界产品化

- 明确区分：
  - `default` 适合轻量 prompt 任务
  - `deep_agent` 适合文件处理、脚本执行、表格查询、生成产物
- skill 列表与详情页展示运行模式
- Chat / 调用方清楚知道当前调用的是哪种 runtime

### 3. 稳定性强化

- 增加失败归因：
  - preflight failed
  - sandbox startup failed
  - deep-agent timeout
  - no bound files
  - permission denied
  - artifact export failed
- 增加 trace 摘要和关键命令审计
- 增加 staged 目录 janitor 的监控与日志

## Phase 3：开源 Skill 导入兼容层

### 1. 导入目标

- 不是“直接导入所有开源 skill”
- 而是支持一类受控的外部通用 skill bundle
- v1 目标格式：
  - `SKILL.md`
  - 可选 `scripts/`
  - 可选 `templates/`
  - 可选 `resources/`

### 2. 需要补的导入能力

- skill bundle importer
- `SKILL.md` / frontmatter 解析
- 外部包字段映射到你自己的：
  - `skills`
  - `skill_versions`
  - `runtime_mode`
  - `agent_policy_json`
- source metadata：
  - `source_repo`
  - `source_ref`
  - `source_type`
  - `trust_level`
- capability 检查：
  - 是否要求联网
  - 是否依赖未安装包
  - 是否要求非绑定文件访问
- 导入失败报告：
  - 缺依赖
  - 权限不兼容
  - 需要网络
  - 不支持的工具能力

### 3. 导入策略

- 只允许导入到 `general_flexible`
- 导入结果默认：
  - `runtime_mode=deep_agent`
  - `runtime_status=NULL/failed` 直到完成 preflight
- 不导入到 `medical_strict`
- 不承诺与 Claude 官方 runtime 行为完全一致，只承诺：
  - 包格式兼容
  - 能力映射后在本平台运行

## Public Interfaces / Types

- `CreateSkillVersionRequest` / 编辑 version：
  - `runtime_mode?: "default" | "deep_agent"`
  - `agent_policy?: object`
- `CreateSkillRequest`
  - 不包含 `runtime_mode`
- `PUT /skills/{id}/versions/{vid}/revalidate`
- `general task` 请求增加：
  - `safe_mode?: boolean`
- `run_skill` 返回增加：
  - `runtime_mode`
  - `artifacts`
  - `warnings`
- `general_runs` 新字段按上文固定，不再引入额外 actor 字段

## Test Plan

- `medical_strict` 创建、发布、执行完全不回归
- `general_flexible/default` 与当前执行结果一致
- `general_flexible/deep_agent` 能处理绑定文件并返回结果
- `runtime_status=failed` 的 deep-agent version 不可 list/match/run
- `safe_mode=true` 时 deep-agent 返回 `deep_agent_disabled`
- 无绑定文件时执行返回 `no_bound_files`
- 同步 `run_skill` 也会创建 `general_runs`
- 异步 run 使用入队时文件快照，不受后续绑定变化影响
- `general_runs.user_id + caller_is_admin` 持久化正确
- `/input` 真正只读，`/output` 可导出产物
- staged 目录 finally 清理 + janitor 清理都有效
- `revalidate` 可将 failed 版本重新校验为 ready
- 导入兼容层阶段：
  - 能正确解析 bundle
  - 能拒绝不兼容 skill
  - 能产出明确失败原因

## Assumptions And Defaults

- v1 先完成 Phase 1 和 Phase 2，不直接开发外部 skill 导入
- v1 只支持 Docker backend，不支持 Kubernetes backend
- v1 不启用子代理、网页工具、外网访问
- v1 不做 Claude Skill bundle 全兼容，只做未来兼容层预留
- `medical_strict` 永远不接 Deep Agents
- `general_flexible` 的运行模式由 version 决定，运行时不允许升权
