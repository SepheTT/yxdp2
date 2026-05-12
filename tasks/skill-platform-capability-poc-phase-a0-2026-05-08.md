# Phase A0 PoC：v3 之前验证 v2 的 5 个 P0

> 日期：2026-05-08
> 范围：在写 v3 之前，用真实代码 + 真实数据验证 v2 的关键架构假设
> 不在范围：实际编写生产代码、新建 PR、修改 backend/frontend
> 输出：5 份 PoC spike 报告 + 1 份综合报告 → v3 的事实依据

## §0 背景

v0 → v1 → v2 三轮 codex review 持续发现关键代码事实问题（v2 被指出 5 个 P0 全部成立）。原因：plan 写作基于 Explore agent 扫描 + 推测，**没有任何代码被真实运行**。

继续写 v3 大概率被抓到第 4 轮新硬伤。要打破"plan → review → plan → review"循环，必须先做小规模真实代码 spike。

## §1 目标

- 用 **真实代码 + 真实数据** 验证 v2 的 5 个 P0 假设是否成立
- 产出 PoC 综合报告，作为 v3 的事实依据
- 不写生产代码，仅 `scripts/poc/` 探索脚本

## §2 范围与约束

- 5 个 spike，独立可并行
- 总时长：3-4 天（部分可并行）
- **禁止动 backend/frontend 生产代码**——仅 `scripts/poc/` 探索脚本（沿用项目"不擅自改代码"原则）
- 不连生产 DB（用本地或 mock）
- 真实医院 PPI Excel 由用户提供路径
- 不创建 PR

## §3 PoC-1：Route Decision（验证 P0-1）

**问题**：v2 §5.1 设计 `route_input_kind` 在 `ingest_case` 后按 `runtime_adapter` 分流，但 codex 指 `runtime_adapter` 此时不在 `GraphState`。

**验证内容**：
- `state.py` 的 `GraphState` 完整字段——是否真的没有 `runtime_adapter` / `runtime_options` / `runtime_metadata`？
- `load_skill_version.py:811` 何时把 `runtime_adapter` 写进 `skill_meta_bundle`？
- `skill_run_router_service.py:1567` 创建 review_run 时 `selected_skills_json` 是否冻结 `runtime_adapter`？
- `review_runs` / `general_runs` 表是否有 `runtime_adapter` 列？
- 创建 run 时能否把 runtime_adapter 直接写进 `runtime_options_json`，让 ingest_case 可读？

**输出**：
- `tasks/poc-reports/poc1-route-decision.md`：runtime_adapter 时序图 + 可前移性结论
- 决定 v3 §5.1 要 (a) 改 GraphState 加 runtime_adapter 字段、(b) 走 runtime_options_json、还是 (c) 把 load_skill_version 前移到 ingest_case 前

**依赖**：无外部数据，纯代码扫描
**时长**：半天
**可立即启动**：✓

## §4 PoC-2：Cell Provenance（验证 P0-3）

**问题**：v2 §5.2 计划复用 `services/data_table_service.py` 的 `import_excel_as_table()`，但 codex 指它用 `read_only=True + iter_rows(values_only=True)`，**丢失合并区域 / cell.coordinate / 单元格级 provenance**——v2 自己要求的 cell evidence 落空。

**验证内容**：
- 用 `openpyxl` 非 read_only 模式直接解析真实医院 PPI Excel
- 拿到的字段：`merged_cells.ranges` / `cell.coordinate` / `cell.row` / `cell.column` / `cell.value` / `cell.font` / 跨行表头 group
- 设计可用的 cell provenance 数据模型：`{ row_idx, sheet_name, cell_coord, raw_value, merged_from_coord?, header_row_count }`
- 测试合并单元格还原算法：向下填充 / 向右填充 / 跨表头还原
- 测试中文列名 alias 映射可行性

**输出**：
- `tasks/poc-reports/poc2-cell-provenance.md`：可用 provenance schema + 真实 Excel 解析报告（哪些行成功 / 哪些失败 / 共性问题）
- 决定是 (a) 扩展 `skill_data_tables` 元数据 JSON 列、(b) 新增 `table_cell_provenance` 表、还是 (c) 在 parse_table 节点输出独立 JSON 不入库
- 决定是否需要新建 `parsing/table_parser/`（v2 §5 反对，但若 cell provenance 不能塞进现有 importer，可能必须）

**依赖**：用户提供真实医院 PPI Excel 文件路径（最好含合并单元格 + 多 sheet）
**时长**：1 天
**可立即启动**：❌ 需要 Excel 文件

## §5 PoC-3：Case Input Contract（验证 P0-2）

**问题**：v2 §5 钉死 clinical_table_batch → case scope，但 codex 指 case scope 必须有 `case_id` 或 `input_files`，`data_source_scope.table_ids` 不算 case context；ingest_case 又要求 `state["files"]` 非空。

**验证内容**：
- `skill_run_router_service.py:_validate_case_request` 完整逻辑——拒绝条件、数据形态
- `ingest_case.py:39` 对 `state["files"]` 的要求是硬强制还是可绕过
- `SkillRunCreateRequest` 完整 schema（再次核对，与事实矩阵 §13.2 对齐）
- 模拟 5 种请求形态走通 / 拒绝：
  - `case scope + input_files=[xlsx_id]`（现有 PDF 路径替换文件）
  - `case scope + table_ids=[t1,t2] + 无 input_files`（v2 期望但可能 422）
  - `case scope + table_ids + input_files=[xlsx_id]`（混合）
  - `general scope + table_ids`（方向 B baseline）
  - `general scope + input_files`（general 是否接受文件）

**输出**：
- `tasks/poc-reports/poc3-case-input-contract.md`：5 种形态结果 + case scope 接受 table_ids 输入需要改的精确触面（行级）
- 决定 v3 §5.2 触面清单是否要再加：`_validate_case_request` / `ingest_case` / `_build_case_review_request`

**依赖**：无外部数据，代码扫描 + mock SkillRunCreateRequest 验证
**时长**：半天
**可立即启动**：✓

## §6 PoC-4：方向 B 可行性（验证 P1-1）

**问题**：v2 在 Phase A 钉死方向 A 不再考虑 B。但 codex 指 general path 已有 `query_data_table` 工具和 data_source，可作低成本 PoC。如果方向 B 能跑出基础 PPI 五维输出（即使不满足 evidence 约束），方向 A 5-6 周改造成本就要重新评估。

**验证内容**：
- 现有 general scope skill 实例（用户提供 ID 或允许 PoC 临时创建一个）
- 简单 PPI 提示词 + `data_source_scope.table_ids` 喂真实 Excel
- 看 PPI 五维（适应证 / 药物选择 / 重复用药 / 用法用量 / DDI）能否在不修软隔离的前提下输出
- 不要求满足 evidence 约束，只看可行性下限：能跑出**有意义的判定**就算 PoC 通过
- 对比方向 A 的评估：cell provenance / evidence binding / publish gate / runtime LangGraph 保护，哪些是方向 B 真的失去、哪些是方向 B 也能补

**输出**：
- `tasks/poc-reports/poc4-direction-b-feasibility.md`：方向 B 最小可行版本 + 与方向 A 对比清单
- 决定 v3 是 (a) 仍坚持方向 A、(b) 改为方向 B + 补 evidence 约束、还是 (c) 混合（如表格 batch 在方向 B 但 evidence 走方向 A 的某层）

**依赖**：
- 真实医院 PPI Excel（同 PoC-2）
- 用户允许临时创建 general scope skill PoC 实例（不影响生产）
- 有效 LLM API key（mock 模式不算）

**时长**：1.5 天
**可立即启动**：❌ 需要 Excel + 用户确认是否允许 LLM 调用

## §7 PoC-5：Privacy / Audit Baseline（验证 P1-5）

**问题**：v2 §5.10 把上传权限、审计日志、30 天清理、脱敏、失败文件清理放在 D.10 约 3 天。codex 指 `audit_log_service.py` 不存在，金标集存 `tasks/golden-cases/...` 有 PHI 风险。

**验证内容**：
- grep 现状：`audit_log` / `audit_log_service` / `audit_persist`（确认是否真的没有 service 层）
- grep 隐私：`mask` / `desensitize` / `redact` / `phi`
- grep 保留：`data_retention` / `cleanup` / `retention_policy` / `purge`
- grep 上传权限：`upload_permission` / RBAC / role check
- 现有 `audit_persist` capability（事实矩阵 §5）是否真的写审计？写到哪个表？
- 金标集去标识化方案：`tasks/golden-cases/` 是否安全？是否需要 git-ignore？是否需要单独存储位置？

**输出**：
- `tasks/poc-reports/poc5-privacy-audit-baseline.md`：现有隐私 / 审计基础设施清单 + 金标集存储推荐方案
- 决定 v3 §5.10 起点：是 (a) 复用 audit_persist node 写 audit_log 表、(b) 必须新建 `audit_log_service.py`、(c) 金标集存 `tasks/golden-cases/` 还是单独私有目录

**依赖**：无外部数据，纯代码扫描
**时长**：半天
**可立即启动**：✓

## §8 PoC 综合报告

5 个 spike 完成后产出 `tasks/poc-reports/poc-phase-a0-summary-2026-05-08.md`，必须回答：

1. **方向 A 是否真可行**？v2 §5.1 路由设计、§5.2 触面清单、§5.10 隐私章节，三者各自需要什么调整？
2. **方向 B 真的不如方向 A 吗**？给出具体取舍数据，不是推测
3. **Cell provenance 数据模型最终是什么**？是否需新建 parsing/table_parser/？
4. **case scope 接受 table batch 输入需要改哪些**？精确到 file:line
5. **隐私审计在 v3 应放在哪个 phase**？现有基础设施够不够？

## §9 完成标准

- [ ] 5 份 PoC 报告齐全（即使某 PoC 推断为"不必继续"也要写一份说明为什么）
- [ ] 综合报告产出 v3 修订建议清单
- [ ] 用户确认 PoC 输出后才启动 v3 写作
- [ ] 任何 PoC 发现"v2 的 P0 修订也不对"都要在综合报告中明列
- [ ] 所有 spike 脚本留在 `scripts/poc/` 可重跑（不删）

## §10 不在 PoC 范围（保持纯 spike）

PoC 不做：
- 修改 backend / frontend 任何生产代码
- 创建新 PR / 改动 main 分支
- 添加 feature flag
- 触碰 chart_platform/ 既有 demo / preset 文件
- 写 production 级单元测试
- 起 v3 plan 的章节内容

PoC 只做：
- `scripts/poc/<name>.py` 探索脚本
- `tasks/poc-reports/<name>.md` 单 spike 报告
- `tasks/poc-reports/poc-phase-a0-summary-2026-05-08.md` 综合报告

## §11 启动顺序

立即启动（不依赖外部数据）：
- PoC-1 Route Decision
- PoC-3 Case Input Contract
- PoC-5 Privacy Baseline

需要用户提供数据后启动：
- PoC-2 Cell Provenance（需真实医院 PPI Excel 路径）
- PoC-4 方向 B 可行性（需 Excel + 真实 LLM API + 用户确认创建临时 skill）
