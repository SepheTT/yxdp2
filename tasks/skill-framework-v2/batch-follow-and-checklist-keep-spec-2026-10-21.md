# 规格：批量入口跟随单张发布 + 重新整理保留手动勾选（2026-10-21）

用户已批准修这两个问题。基线 origin/main（含 #1100）。

## 问题一：单张技能发布后，自动生成的“·表格批量”新版本不发布
现象：PPI 单张技能 632aac98 发布新版本 c891cf4e 后，authoring_table_batch_service.materialize_table_batch_after_publish（约 :29-91）为批量入口 fc3f0e33 生成新版本 bd7caebf，但它停在草稿；批量入口仍是旧发布版本，固定调用旧的单张版本。要发布还得另做一次完整流程测试，且发布证明只认“技能所有者”本人跑的测试（general_workflow_v2_service.match_workflow_v2_proof_runs，约 :3491），所有者是 default（本地调试身份）时，浏览器里的管理员测试不算，界面显示“尚未测试”。

要求：在 materialize_table_batch_after_publish 生成（或找到）新批量版本后，满足以下全部条件时，用正式发布入口自动发布该版本（不新增绕过发布门的旁路；如现有 publish_version 的 workflow 证明门会拒绝，增加一个窄的、可审计的“跟随发布”判定，写在 general_workflow_v2_service 的证明门里，只认下列条件）：
- 批量入口当前存在已发布版本；
- 新版本与当前已发布版本的工作流定义，在把 judge 节点的 skill_version_id 归一后完全相同（用现有 compute_execution_definition_hash 比较），且两者都通过 user_table_review.qualified_definition；
- 新版本 judge 指向的单张版本正是本次刚发布的版本（is_published）；
- 发布说明写明“跟随单张版本 <id> 自动发布”，并在版本或审计记录中留下来源（单张版本 id、被替换的批量版本 id）。
不满足时保持现状（草稿），并让单张技能发布结果/页面明确提示“批量入口新版本需测试后发布”。
内容发布（content_release，_materialize_content_release_batch）路径不改。

## 问题二：“整理检查项”会覆盖手动调整的“未见问题需先查过”
现象：编辑页第 03 栏点“整理检查项/重新整理”，助手重新生成清单，并重新推断每项的 no_concern_requires_tools（以及 no_concern_basis_roles）；用户之前手动取消的勾选被恢复。
要求：重新整理时，对“原文（source_quote / 原文片段）与上次清单中某项完全相同”的检查项，沿用上次清单里该项用户最终的 no_concern_requires_tools 与 no_concern_basis_roles；原文变了或新增的项才用助手建议。找到整理接口与前端 ChecksReview 的状态来源后，选最小改动的一侧实现（前端合并或后端合并均可，说明理由）。

## 测试
- 问题一：单元/集成测试覆盖 自动发布成功（批量版本已发布、judge 指向新单张版本、旧批量版本转历史）；定义有其他差异时不自动发布；批量入口从未发布过时不自动发布；content_release 路径不受影响。
- 问题二：重新整理后，原文未变的项保留手动取消的勾选；原文改变的项采用新建议。
- 跑相关后端模块（authoring_table_batch / general_workflow_v2 publish / user_table_review / authoring_form*）与前端 tsc、authoring-forms 测试。

## 交付
在给定 worktree 分支提交，不推送、不合并、不部署。禁止读取或打印 .env/密钥；禁止选择或调用 MiniMax-M2.7。汇报改动、测试命令与结果、偏离及原因。
