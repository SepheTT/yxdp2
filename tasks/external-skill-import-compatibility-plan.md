# 外部通用 Skill 导入与兼容层开发规划

## Summary

下一阶段的目标不是继续改 `deep_agent` runtime，而是把已经可运行的 `general_flexible` 能力补成一条完整产品链：

- **从 GitHub 导入外部通用 skill bundle**
- **做 compatibility scan，判断能不能在你的平台里跑**
- **把 bundle 映射到现有 `skill / skill_version / listing / install` 模型**
- **让可兼容的 skill 可以 install、运行、升级、回滚**
- **让不兼容的 skill 也能被预览、诊断、拒绝，并给出明确原因**

本期只做：
- `general_flexible`
- GitHub 来源
- Agent Skills / Claude-style `SKILL.md` bundle
- Docker + 现有 deep-agent runtime

本期不做：
- `medical_strict` 外部导入
- zip 上传 / 本地目录导入
- 公开市场推荐、排行榜、评论体系
- “兼容所有 agent 框架私有格式”

## 实施顺序

### Phase 1：把现有 GitHub importer 升级为 bundle-aware importer

目标：从“导入一个 `SKILL.md` 文件”升级为“导入一个完整 skill 目录”。

实现内容：

- 扩展 GitHub source 列表与 preview，不再只识别 `SKILL.md` 文件本身，而是识别 **skill bundle 根目录**
- bundle 结构固定支持：
  - `SKILL.md`
  - `scripts/`
  - `references/`
  - `assets/`
- preview 返回内容固定包含：
  - `skill_path`
  - `resolved_ref`
  - frontmatter 解析结果
  - bundle 文件树摘要
  - 是否包含 `scripts`
  - 是否包含 `references`
  - 是否包含 `assets`
  - 目录大小摘要
- 导入时把整个 bundle 保存到受管存储，形成 **version 级 bundle snapshot**
- version 侧 bundle 语义（`pack_format`、`skill_md_path` 已存在于 `skill_versions` 表，复用即可）：
  - `pack_format = skill_md | agent_skill_bundle`（已有字段，扩展枚举值）
  - `bundle_root_path`（新增字段）
- 已有单文件 `skill_md` 导入能力保持兼容；旧记录不迁移，后续 refresh/import 新版本时可升级到 `agent_skill_bundle`

落地规则：

- bundle 根目录必须包含 `SKILL.md`
- `scripts/ references/ assets/` 都是可选目录
- 只导入 bundle 根目录下的相对路径内容，不允许路径逃逸
- 导入的是 **固定 ref 的快照**，不是 branch 浮动内容
- bundle 总大小上限：**50 MB**（含所有文件）；单文件上限：**10 MB**；超限则拒绝导入并返回明确错误

### Phase 2：增加 compatibility scan 和运行模式建议

目标：导入前先判断“能不能在本平台运行”，不要把所有外部 skill 都当成可安装可运行。

实现内容：

- 新增 compatibility scan，扫描对象是 bundle snapshot
- scan 输出固定为：
  - `compatibility_status = compatible | compatible_with_warnings | incompatible`
  - `required_capabilities`
  - `unsupported_capabilities`
  - `required_dependencies`
  - `missing_dependencies`
  - `network_requirement`
  - `notes[]`
- scan 输入来源：
  - `SKILL.md` frontmatter
  - `allowed-tools` / `compatibility` / `metadata`
  - `scripts/` 文件内容静态扫描（v1 最小规则：检查 shebang 行、`import` 语句中的非白名单包、`subprocess`/`os.system`/`socket` 等危险调用；不做完整 AST 分析）
  - bundle 目录结构
- 运行模式建议规则固定：
  - 没有 `scripts/`，没有 `references/`，没有 `assets/`，且没有明确工具/执行要求 → `suggested_runtime_mode = default`
  - 没有 `scripts/`，但包含 `references/` 或 `assets/` → `suggested_runtime_mode = deep_agent`（因为 `default` 模式只消费 `SKILL.md`，无法挂载 bundle 资源目录，references/assets 会被静默丢弃）
  - 存在 `scripts/`，或明确要求文件执行/命令执行 → `suggested_runtime_mode = deep_agent`
- 导入 API 可接受可选 `runtime_mode`
  - 未传时使用 `suggested_runtime_mode`
  - **override 校验规则**：
    - 允许升级：scan 建议 `default`，调用方传 `deep_agent` → 接受（deep_agent 是 default 的超集）
    - 禁止降级：scan 建议 `deep_agent`，调用方传 `default` → 返回 `422 Unprocessable Entity`，错误信息说明 bundle 含 `scripts/` 或 `references/assets`，`default` 模式无法消费这些资源
    - 响应中始终返回 `suggested_runtime_mode` 和实际采用的 `runtime_mode`，让调用方知道是否发生了 override
- compatibility 判定固定：
  - 要求联网 → `incompatible`
  - 要求运行时安装依赖 → `incompatible`
  - 需要访问绑定文件之外的宿主路径 → `incompatible`
  - 依赖不在当前 runtime image 里 → `incompatible`
  - 有 bundle 资源但不影响主执行，可记录 warning → `compatible_with_warnings`

本期支持矩阵固定为：

- 支持的 profile：`general_flexible`
- 支持的 runtime：`default`、`deep_agent`
- 支持的外部 bundle：以 `SKILL.md` 为主，附带参考资源和可执行脚本
- 默认禁止：
  - 外网访问
  - 动态安装依赖
  - 访问绑定文件之外的本地路径
  - 导入为 `medical_strict`

### Phase 3：把外部 bundle 映射进现有 skill/version/listing/install 模型

目标：外部 skill 不是单独一套系统，而是进入你现有 skill 体系。

实现内容：

- importer 继续复用现有：
  - `skills`
  - `skill_versions`
  - `skill_market_listings`
  - `skill_installs`
- 但补齐以下 version/listing 语义：
  - version 字段（标注已有/新增）：
    - `pack_format`（已有，扩展枚举值为 `skill_md | agent_skill_bundle`）
    - `skill_md_path`（已有，复用）
    - `bundle_root_path`（**新增**）
    - `runtime_mode`（已有，复用）
    - `runtime_status`（已有，复用）
  - version 级快照字段（**新增**，解决 listing 可变导致历史版本漂移问题）：
    - `source_ref`（**新增到 version**，导入时冻结该版本对应的 git ref，不随 listing refresh 变化）
    - `compatibility_status`（**新增到 version**，该版本导入时的兼容性判定快照）
    - `compatibility_report_json`（**新增到 version**，该版本导入时的兼容性报告快照）
  - listing 字段（标注已有/新增）：
    - `source_repo`（已有，复用）
    - `source_path`（已有，复用）
    - `source_ref`（已有，复用——指向**最新导入版本**的 ref，随 refresh 更新）
    - `compatibility_status`（**新增**——指向**最新导入版本**的兼容性状态，随 refresh 更新）
    - `compatibility_report_json`（**新增**——指向**最新导入版本**的兼容性报告，随 refresh 更新）
    - `extra_meta_json`（已有，复用）
  - **listing vs version 语义区分**：
    - listing 上的 `source_ref` / `compatibility_*` 始终反映最新导入版本的状态（方便列表展示）
    - version 上的 `source_ref` / `compatibility_*` 是不可变快照（方便审计和回溯）
    - install 绑定 `version_id`，因此 install 的 provenance 通过 version 快照获取，不受 listing 后续 refresh 影响
- 导入行为固定：
  - 首次导入：创建 `skill + version + listing`
  - 重复相同 `source_repo + source_path`：不再创建新 listing，只允许走 refresh/update 流程
  - **幂等导入策略**（防止孤儿记录）：当前 import 流程先创建 skill + version 再创建 listing，若 listing 唯一约束冲突则前面的 skill/version 已写入成为孤儿。修复方案：整个 import 必须在**单个数据库事务**内完成（`BEGIN` → 检查 listing 是否已存在 → 若已存在则转为 refresh 流程 → 若不存在则 `INSERT skill` → `INSERT version` → `INSERT listing` → `COMMIT`）。唯一约束仍保留作为最终防线，但正常流程不应触发约束冲突
  - refresh：基于新 `ref` 创建新 version，并更新 listing 指向最新 source/version
- **导入后 runtime_status 生命周期**（解决 deep_agent 版本可运行性）：
  - `runtime_mode=default` 的版本：导入后 `runtime_status=NULL`，无需 preflight，直接可运行
  - `runtime_mode=deep_agent` 的版本：导入后 `runtime_status=pending`，**不可运行**
  - importer 在创建 version 后必须立即触发 version-level preflight（与自有 skill 发布时的 preflight 相同逻辑：检查 image 可用、policy 合法）
  - preflight 通过 → `runtime_status=ready`，可运行
  - preflight 失败 → `runtime_status=failed` + `runtime_error_text`，需管理员 revalidate
  - **不复用** `create_skill_from_markdown()` 的 auto-publish 路径（该路径不设置 `runtime_status`），而是走独立的 bundle import 路径：`create_version` → `run_preflight` → `update_runtime_status`
- **导入后 publish 状态转换**（解决 install 前置条件）：
  - 当前 `market_service.install_skill()` 要求 `skills.status=published`、`skill_market_listings.status=published`、`skill_versions.is_published=true` 三者同时满足
  - bundle import 路径必须在事务内同步设置这三个 publish 状态：
    - `skills.status = 'published'`
    - `skill_versions.is_published = true`
    - `skill_market_listings.status = 'published'`
  - 对于 `deep_agent` 版本：publish 状态与 `runtime_status` 独立——publish 表示"已审核可上架"，`runtime_status=ready` 表示"运行环境就绪"。install 要求 published，run 额外要求 `runtime_status=ready`
  - 若希望导入后人工审核再上架，可增加 `auto_publish` 参数（默认 `true`），设为 `false` 时三者均保持 draft/unpublished
  - **手动 publish 路径**（`auto_publish=false` 时使用）：
    - `POST /api/v1/market/listings/{listing_id}/publish`
    - 该操作在单个事务内同时将 `skills.status → published`、`skill_versions.is_published → true`、`skill_market_listings.status → published` 三者一起推进
    - 前置校验：`compatibility_status` 必须为 `compatible` 或 `compatible_with_warnings`；若为 `deep_agent` 则还需 `runtime_status=ready`
    - 反向操作：`POST /api/v1/market/listings/{listing_id}/unpublish`（将 listing 退回 draft，已有 install 不受影响但不可新增 install）
- install 行为固定：
  - install 只安装 listing 对应的某个已导入 version
  - install 必须绑定 `listing_id + version_id`（`source_ref` 通过 version JOIN 获取，不冗余存储）
  - 不允许”安装一个漂移的 branch head”
- **version-aware install 合约**（解决版本切换问题）：
  - `POST /api/v1/market/listings/{listing_id}/install` 请求体增加可选 `version_id`
    - 未传 `version_id`：安装 listing 当前指向的最新 published version
    - 传了 `version_id`：安装指定版本（必须属于该 listing 且 published）
  - `skill_installs` 表维持 `UNIQUE(user_id, listing_id)` 约束不变（一个用户对一个 listing 只有一条 install 记录）
  - **版本升级/回滚**：`PUT /api/v1/market/installs/{install_id}/switch-version`，body 携带 `version_id`
    - 直接 `UPDATE skill_installs SET installed_version_id = %s, updated_at = NOW()`，原地更新
    - 不创建新 install 记录，保持一 listing 一 install 的模型
    - 切换前校验目标 version 的 `is_published` 和 `compatibility_status`
  - install 历史追溯：v1 不建 install_history 表，依赖 `general_runs` 中冻结的 `version_id` 快照追溯每次执行用了哪个版本
- run gating 固定：
  - `default` skill：要求 compatible + installed
  - `deep_agent` skill：要求 compatible + installed + `runtime_status=ready`
- **版本解析规则（关键）**：
  - 所有 list / match / run 路径必须从 `skill_installs.installed_version_id` 解析要执行的版本，**不得**使用 `SELECT ... FROM skill_versions WHERE skill_id = %s ORDER BY created_at DESC LIMIT 1`（当前代码的 latest-published 逻辑）
  - 具体影响的代码路径：`general_task_service`（run_skill）、`chat_tools`（list_review_skills / execute_skill）、`skill_service`（list_review_skills）
  - 若用户未安装任何版本（无 install 记录），该 skill 不出现在可执行列表中
  - refresh 创建新 version 后，已安装旧版本的用户不受影响，直到用户主动升级 install 指向新 version
  - 这确保了 rollback、provenance 追溯、compatibility 快照的完整性

兼容性边界固定：

- 外部 skill 若声明/推断为 `medical_strict`，preview 可以展示，但 import 直接拒绝
- 外部 skill 只能进入 `general_flexible`
- 旧的本地 general skill / markdown-import skill 不受影响

### Phase 4：运行时消费 bundle，并补治理能力

目标：导入之后不仅能“看到”，还要能运行和管理。

实现内容：

- `default` 模式运行规则：
  - 只消费 `SKILL.md`
  - 不挂 `scripts/ references/ assets`
- `deep_agent` 模式运行规则：
  - 除绑定文件外，再把 bundle 挂到 sandbox 固定目录 `/skill`（Docker bind mount `:ro`，只读）
  - `/skill/SKILL.md` 作为 instructions
  - `/skill/scripts`、`/skill/references`、`/skill/assets` 可按规则读取
  - **重要**：`/skill` 必须加入 `general-skill-deepagent-runtime-plan.md` 中 `allowed_paths` 白名单（当前白名单只有 `/input`、`/work`、`/output`）。具体做法：`allowed_paths` 扩展为 `/input`、`/work`、`/output`、`/skill`（只读）
- `deep_agent` 仍然遵守现有约束：
  - 只能访问绑定文件 + bundle 资源（`/skill`）
  - bundle 是额外运行资源，不是额外权限来源
  - 不得越过 sandbox 边界
- bundle 与绑定文件优先级：
  - 绑定文件挂到 `/input`（用户数据，执行对象）
  - bundle 资源挂到 `/skill`（skill 自带资源，辅助执行）
  - 若 bundle 中存在与绑定文件同名的文件，以绑定文件（`/input`）为准
  - agent instructions 中明确告知两个来源的路径和用途
- 新增治理动作：
  - refresh from source
  - re-scan compatibility
  - revalidate runtime
  - disable listing
  - rollback installed version
- 管理端必须能看到：
  - 来源仓库 / path / ref
  - compatibility 状态与原因
  - runtime 状态与原因
  - 当前 installed version
  - 最新 imported version
  - warning / incompatibility 详情

### Phase 5：最小可用管理界面（可选，视产品需求决定是否实施）

目标：让这个能力可运营，而不是只暴露 API。

实现内容：

- 在现有 market/admin 入口上补四块能力：
  - source browser
  - bundle preview
  - compatibility report
  - import / refresh / revalidate / install / disable 操作
- 列表必须展示：
  - `skill_path`
  - `source_repo`
  - `source_ref`
  - `runtime_mode`
  - `compatibility_status`
  - `runtime_status`
  - `installed/uninstalled`
- 详情必须展示：
  - frontmatter
  - bundle 文件树摘要
  - 兼容性报告
  - 最新运行状态
  - 最新 source refresh 结果

## Public Interfaces / Types

### 扩展现有 GitHub import 接口

- `GET /api/v1/market/github-sources/{source_id}/skills`
  - 返回 bundle 根目录列表，而不是仅 `SKILL.md` 文件名
- `GET /api/v1/market/github-sources/{source_id}/preview?skill_path=...`
  - 返回：
    - `resolved_ref`
    - `frontmatter`
    - `bundle_summary`
    - `compatibility_preview`
- `POST /api/v1/market/import-from-github`
  - body 增加：
    - `runtime_mode?`
    - `auto_publish?`（默认 `true`，设为 `false` 时 listing 保持 draft）
  - 返回：
    - `skill_id`
    - `version_id`
    - `listing_id`
    - `source_repo`
    - `source_path`
    - `source_ref`
    - `compatibility_status`
    - `suggested_runtime_mode`

### 新增管理接口

- `POST /api/v1/market/listings/{listing_id}/install`
  - body: `{ version_id?: uuid }`（未传则安装最新 published version）
- `PUT /api/v1/market/installs/{install_id}/switch-version`
  - body: `{ version_id: uuid }`（升级或回滚到指定版本）
- `POST /api/v1/market/listings/{listing_id}/compatibility-scan`
- `GET /api/v1/market/listings/{listing_id}/compatibility-report`
- `POST /api/v1/market/listings/{listing_id}/refresh-from-source`
- `POST /api/v1/market/listings/{listing_id}/revalidate-runtime`
- `POST /api/v1/market/listings/{listing_id}/publish`（手动 publish skill+version+listing 三者）
- `POST /api/v1/market/listings/{listing_id}/unpublish`（退回 draft）

### 数据语义（标注已有/新增）

- `skill_versions`
  - `pack_format`（已有，扩展枚举值）
  - `skill_md_path`（已有）
  - `bundle_root_path`（**新增**）
  - `runtime_mode`（已有）
  - `runtime_status`（已有）
  - `source_ref`（**新增**，版本级不可变快照）
  - `compatibility_status`（**新增**，版本级不可变快照）
  - `compatibility_report_json`（**新增**，版本级不可变快照）
- `skill_market_listings`
  - `source_repo`（已有）
  - `source_path`（已有）
  - `source_ref`（已有，指向最新版本，随 refresh 更新）
  - `compatibility_status`（**新增**，指向最新版本，随 refresh 更新）
  - `compatibility_report_json`（**新增**，指向最新版本，随 refresh 更新）
  - `extra_meta_json`（已有）
- `skill_installs`
  - 安装记录必须固定到具体 `listing_id + version_id`（`source_ref` 通过 JOIN 获取，不冗余存储）

## Test Plan

### 导入与解析

- GitHub source 能列出嵌套 bundle 根目录
- preview 能返回 `resolved_ref`、frontmatter、bundle 文件树摘要
- 没有 `SKILL.md` 的目录不被识别为 bundle
- 非法路径、过大文件、非法 YAML、缺必填字段时错误稳定

### 兼容性扫描

- 无 `scripts/`、无 `references/`、无 `assets/`、无联网要求的 bundle → `compatible` + `suggested_runtime_mode=default`
- 无 `scripts/` 但含 `references/` 或 `assets/` 的 bundle → 建议 `deep_agent`（default 无法挂载）
- 含 `scripts/` 或明确执行要求的 bundle → 建议 `deep_agent`
- 要求联网 / 动态安装依赖 / 越权访问路径 → `incompatible`
- 仅有可忽略资源问题的 bundle → `compatible_with_warnings`

### 模型映射与安装

- 外部 bundle 只能进入 `general_flexible`
- external bundle 不能导入为 `medical_strict`
- 首次 import 创建 `skill + version + listing`
- refresh 只新增 version，不重复创建 listing
- install 只能安装 compatible 的版本
- `deep_agent` 版本若 `runtime_status!=ready` 则不可 install/run
- 导入 `deep_agent` 版本后自动触发 preflight，通过后 `runtime_status=ready`
- 导入 `deep_agent` 版本 preflight 失败后 `runtime_status=failed`，revalidate 可重试
- version 级 `source_ref` / `compatibility_*` 快照不随 listing refresh 变化
- 已安装的旧版本 provenance 通过 `version_id` JOIN 获取，不受 listing 更新影响
- run path 从 `skill_installs.installed_version_id` 解析版本，而非 latest-published
- refresh 后未升级 install 的用户仍执行旧版本
- 重复导入同一 `source_repo + source_path` 不产生孤儿 skill/version 记录（事务保护）
- 成功导入后 skill/version/listing 均为 published 状态，install 前置条件满足
- `auto_publish=false` 时三者保持 draft/unpublished，install 被拒绝直到管理员调用 publish API
- 手动 publish 校验 compatibility + runtime_status 前置条件
- `runtime_mode` override 降级（scan=deep_agent, 传 default）返回 422
- `switch-version` 能升级到新版本，也能回滚到旧版本
- `switch-version` 校验目标 version 的 published + compatibility 状态

### 运行与治理

- `default` 外部 skill 只走 `SKILL.md`
- `deep_agent` 外部 skill 能读取 bundle 资源并正常运行
- 运行时仍然只能访问绑定文件和 bundle，不得越权
- compatibility / runtime 失败原因能在管理端和 API 中看到
- refresh / revalidate / rollback / disable 行为正确
- 旧 `skill_md` 单文件导入 skill 不回归

## Assumptions And Defaults

- v1 只支持 GitHub 来源
- v1 只支持外部通用 skill
- v1 不做公开市场能力，先做导入和治理闭环
- v1 不承诺“所有开源 skill 都能直接导入运行”
- v1 的目标是：**兼容一类受控的 Agent Skills / Claude-style bundle**
