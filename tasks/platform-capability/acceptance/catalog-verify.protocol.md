# 目录逐绑定验证口径

目标：核验当前所有 trial 定义，只有满足已有验收机制的条目转为 accepted。
完成条件：全部静态条目与绑定逐项覆盖，记录计数/状态、契约用例、失败语义和限制；真实验收通过才登记 passed；全量测试相对 origin/main 新增失败为 0。

本任务不创建、迁移或改接线 skill，不调用模型，不修改运行授权。`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 已读；这里复用实时 owner 和库存，不进入新 skill 接线设计。判断型临床硬判/非硬判范围：N/A（目录资格核验不作患者临床判断）。

## 已有转正条件

`runtime_capability_catalog_service.build_runtime_capability_catalog` 对每个 binding 检查：

1. `kind=real_data`，`status=passed`，精确 entry id/version/variant、binding id 匹配。
2. `implementation_hash` 等于现场构建值，`dependencies` 与现场依赖映射完全相等。
3. `code_revision/dataset_ref/protocol_ref/result_ref/result_hash/approved_by/approved_at` 全部非空。
4. 同一 entry 的所有 binding 全部满足，才派生 `accepted`；feature、权限、资源 readiness 仍独立生效。

实际代码只检查部分字段存在和 hash 字符串相等，不会读取结果文件验证 hash，也不验证审批人权限。维护者登记时仍必须核对文件、真实运行来源和审批，不可以填占位字符串骗过机制。单测、成功 HTTP、父运行 success、声明过材料、检索命中，都不能替代真实业务验收。契约测试、明确失败语义和限制是本轮逐项评估内容，不把 offline_contract 伪装成 real_data。

## 本次只读证据

用 `catalog-verify.audit.sql`，本机 `pharmacy_review`，repeatable-read/read-only，7 天窗口。数据库哨兵按 `skills.skill_code` 验证。事务时间和窗口见 `catalog-verify.audit.json`。

SQL 只返回计数、状态和白名单能力身份；不返回患者 ID、输入、输出、参数、原文或 result_preview。`tools` 查询只读 step 的 tool/status；未记录状态标 `not_recorded`。`prefetch` 只读 block/version/coverage 数量；这是交付记录，不是逐工具的成功回执。`declared_blocks` 只证明声明，尤其不能证明计算结果正确。`templates` 单列 analysis_completion。`workflow_nodes` 分开 node_status/run_status；父运行 success 不抹去子项失败。`controlled_profiles` 用 contract_version，包含近期活动/入组的老会话。

`binding_provenance` 仅核查两个 trace 根的目录字段存在性；0 不能推断全库任何位置都没有代码来源。当前 trace owner 没有把目录 implementation_hash/依赖写入这些字段；workflow 的 execution_definition_hash/dependency_manifest_hash 是不同对象，材料 declaration_hash/input_hash 也不等于目录实现指纹。可用受控部署版本与冻结配置等外部验收材料补足对应关系，无需新建审计表。

数据集原件和含患者信息的证据只能留在仓库外 `~/.yxdp2/`；目录的 dataset_ref 是仓库内无患者内容的数据集摘要/哈希指针，不是患者文件路径。任何临床业务核对须由获授权人员在仓库外完成。

## Claude 验证与登记

具体分组、每项操作和验收指标见 `../prompts/catalog-verify.report.md` 的 Claude 清单。不得自动调用禁用模型，不得读 `.env` 或任何密钥。用现有 API/已发布资产，查不到 asset、route、权限或绑定就记录缺口；需要新 skill 接线时先按创建协议取得确认。

先保存实际部署 revision、现场目录 entry/binding 指纹、依赖、冻结配置/版本和脱敏数据集身份；执行对应真实路径并核查成功与明确失败。成功样例须完成该能力的业务契约；合法 partial/empty 是失败/降级语义测试，不自动等于完整成功验收。对所有引用检查已交付范围、跨记录/跨项不可混用，无依据不得给硬结论。已知限制必须包含在报告和 AcceptanceRef.limitations。

取得真实核对和审批后，再写现有 `runtime_capability_acceptance.json` 的 real_data passed 记录及真实字段/文件 hash。每个绑定独立验收；24 个历史 profile 不用当前 v24 或 v14 验收互相替代。转正后重跑目录投影/创建选择/保存/编译相应测试，不修改原临床发布事实来伪造通过。

2026-10-20 病历创建链路已将 `material_blocks.templates.assert_template_selection` 的模板选择改为读取同一实时目录判定；常量不授予成员权限。自由声明材料仍要求管理员。尚未登记真实验收，不能据此宣称成员已开放。真实病历取证、登记与复核步骤见 [record-skill-path.acceptance.md](record-skill-path.acceptance.md)。
