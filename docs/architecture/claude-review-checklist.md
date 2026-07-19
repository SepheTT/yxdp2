# yxdp2 v2.1 架构与实施 Review Checklist

> Canonical decisions: [`architecture-decisions.md`](./architecture-decisions.md)

## 1. Review 结论等级

只能使用：

```text
通过
有条件通过
不通过
```

必须同时给出：

- P0/P1/P2；
- 对应代码或数据证据；
- 影响；
- 可执行修改；
- 是否阻断下一 Epic。

## 2. 自动不通过项

出现任一项，方案直接不通过：

- 引入 Organization/Workspace/Membership；
- 引入 Agent/Agent Version/Agent Skill 表；
- 引入 Department Agent，但未完整扩展 Skill visibility/runtime policy；
- 把 `department_id` 当成普通成员的 Skill 分发授权；
- Agent list/detail/launch 不共用 `resolve_runtime_policy`；
- Agent 模式允许动态伴随 Skill；
- 自动生成或猜测 Product Profile；
- 新建通用 Task/Run/Artifact 主表；
- 用当前 Skill Version/Method 补写历史缺失；
- 破坏无证据 Finding 的 blocked 约束；
- WorkContext 进行权限并集或返回 PHI；
- Feature Flag 只存在于文档、没有服务器权威机制；
- Phase 0 未通过就开始 Agent 页面或 API。

## 3. Canonical 决策一致性

检查所有文档和实现是否符合：

- `agent_key == skill_id`；
- 一个 Agent 对应一个 Skill；
- Agent lifecycle = Skill lifecycle；
- Multi-capability = Workflow Skill；
- Agent scope = system/shared/user；
- 无 Department Agent；
- Product Profile 位于 `skills.agent_product_profile_json`；
- input/output/file/entry shell 来自 resolved Skill Version；
- Run/Artifact 仅统一读取；
- Workspace 仅为 WorkContext 页面。

任何文档重复完整决策表而不是引用 canonical 文件，应作为 P2 一致性风险。

## 4. Agent Product Profile

必须回答：

- 是否有唯一持久化来源？
- `agent_enabled=true` 是否强制完整校验？
- 谁可以编辑，谁可以启用？
- 是否错误复制 input/output/runtime 字段？
- 缺 Profile 是否明确排除？
- 是否禁止 LLM/前端自动编造文案？
- Skill 归档/取消发布是否自动下线？
- Run 是否保存 Product Profile 快照？

P0：缺少唯一来源、缺少 Gate、缺失时仍进入普通目录。

## 5. Agent Exposure

检查 AgentExposureContract 是否同时包含：

```text
Published/active
not archived/drift
valid Product Profile
visibility authorization
resolve_runtime_policy.can_run
resolved version ready
launch contract ready
output contract ready
not hidden substrate
```

检查：

- `/agents` 是否只显示已授权可用 Agent；
- Viewer 是否只浏览不启动；
- install_required 是否进入 Market 而不是 Agents；
- Admin Diagnostics 是否能解释排除原因；
- 普通 API 是否隐藏内部配置。

## 6. 权限矩阵

必须按以下真实 scope 测试：

```text
system
shared
user
```

必须覆盖：

- Viewer；
- Member；
- Owner；
- Department Head；
- Admin；
- user install；
- system distribution pin。

重点：

- 普通 Member 不得因为同 Department 看见/运行 user Skill；
- Department Head 旧读取分支不得被扩张为 Member 分发；
- shared 不得被误写成 department；
- `external_tenants` 不得进入医院权限模型。

## 7. 版本解析

必须确认：

- list/detail/launch 都调用 `resolve_runtime_policy`；
- 没有 Agent 专用 latest version SQL；
- user pin/system pin/explicit version 语义一致；
- bundle/runtime readiness 被检查；
- 多 Published Version 有数据质量告警；
- stale pin 有稳定 reason code；
- 启动时再次 resolver；
- 实际 Run 保存最终版本；
- 页面版本变化有明确处理。

P0：页面显示版本和实际启动版本可能不一致且无检测。

## 8. Agent Workspace 单 Skill

必须检查真实代码，而不是只看 UI 设计：

- `UnifiedSkillRunPage` 是否存在 companion selector；
- `mode=agent` 是否隐藏且不请求 options；
- payload 是否强制 `skill_ids=[]`；
- 后端是否拒绝非空 companion list；
- reason code 是否为 `agent_multi_skill_not_allowed`；
- Workflow Skill 是否作为单 Skill 启动；
- 旧 Skill 页面组合行为是否与 Agent 路由隔离。

只做前端隐藏属于 P0。

## 9. Runtime Matrix

Epic 001 前必须存在经过审核的 Runtime Matrix。

每一行必须有：

```text
source_kind
physical table/view
create/read service
permission function
raw statuses
canonical mapping
outcome mapping
skill/version source
method/evidence source
artifact source
agent snapshot target
legacy missing semantics
detail URL
fixture/test
```

最低覆盖：review/case、general、chat/session、external、scheduled relation。

必须验证：

- case view 中 `skill_version_id=NULL` 的真实处理；
- `partial_failed` 未丢失；
- `insufficient_info` 与 failed 分离；
- historical missing 返回 null + availability + reason；
- 不使用当前版本补历史。

Runtime Matrix 有未知阻塞项时，Epic 001 不通过。

## 10. Artifact 与 Evidence

必须检查：

- ArtifactReference 是否保留 source kind/run；
- 是否调用原预览/下载权限；
- 是否复制文件；
- Evidence/Method availability 是否诚实；
- 无证据非 insufficient finding 是否 blocked；
- legacy_unavailable 是否明确显示；
- 当前 Product Profile 是否覆盖历史显示。

## 11. Feature Flag 与回滚

每个阶段必须定义：

- flag 名称；
- 默认值 false；
- 服务器权威来源；
- API 关闭行为；
- 前端 fail-closed；
- allowlist/灰度对象；
- 旧入口；
- 指标；
- 回滚门槛；
- flag 删除条件。

检查 flags：

```text
feature_agent_catalog_v1
feature_agent_workspace_v1
feature_execution_view_v1
feature_work_context_v1
```

必须触发立即回滚：

- 越权；
- 版本错误匹配；
- Agent 模式 companion Skill 成功提交；
- WorkContext PHI 泄漏；
- 新入口破坏旧入口。

## 12. WorkContext

必须检查：

- 每个 section 使用原服务和原权限；
- agents≤6、runs≤10、artifacts≤5、scheduled≤5；
- knowledge 只返回 counts/status；
- `status/has_more/next_url/error_code`；
- 单 section 失败隔离；
- 无 N+1；
- 禁止患者姓名、住院号、身份证号、原始文件名、原文、诊断明细；
- 不安全标题使用 Agent 名称 + 时间；
- Admin Department Filter 传入全部下游并审计；
- 不支持过滤的 section 返回 unsupported，不能静默忽略。

## 13. 真实组件和代码路径

Review 必须核对实际路径，不允许把设计概念写成不存在的组件。

当前关键前端路径包括：

```text
frontend/src/components/chat/ChatView.tsx
frontend/src/components/chat/ChatSessionSidebarNav.tsx
frontend/src/components/chat/RunHistoryDrawer.tsx
frontend/src/components/chat/ArtifactPanel.tsx
frontend/src/components/chat/SessionFilesPanel.tsx
frontend/src/components/workflow/WorkflowTracePanel.tsx
frontend/src/components/skill-run/SkillWorkspacePage.tsx
frontend/src/components/skill-run/UnifiedSkillRunPage.tsx
frontend/src/components/skill-run/SkillRunDetailPage.tsx
```

当前关键后端服务包括：

```text
backend/app/services/review_evidence_preview_service.py
backend/app/services/finding_evidence_anchor_service.py
backend/app/services/case_processing_inspector_service.py
backend/app/services/skill_runtime_policy.py
backend/app/services/visibility_policy.py
```

Phase 0 基线必须写出复用边界和真实文件名。

## 14. 真实需求试点

Epic 001 前必须记录：

```text
product_pilot_status=deferred_until_real_business_requirement
```

不得要求历史 Skill 补 Profile、制造运行或成为产品试点。某个普通 Agent 入口准备开放时，检查每个真实业务试点：

- Product Profile；
- resolver；
- Launch/Output Contract；
- successful Run；
- failure/blocked/partial_failed/insufficient sample；
- Evidence/Artifact；
-权限；
- single-Skill behavior。

没有真实业务需求时明确延期属于完成；Catalog/Workspace 必须保持关闭。真实入口准备开放却没有对应实际 ID，或只写“选择一个”，才属于未完成。

## 15. 产品指标

必须有：

```text
agent_catalog_empty_rate
agent_card_to_detail_rate
agent_detail_to_launch_rate
first_launch_success_rate
time_to_first_successful_launch
launch_failure_rate_by_reason
version_resolution_mismatch_count
permission_denial_rate
artifact_open_or_download_rate
evidence_complete_rate
```

初始门槛：

- 试点空目录率 0；
- 首次成功启动率 ≥95%，样本≥20；
- 版本 mismatch 0；
- 越权 0；
- Agent companion submit 0；
- `/agents` p95≤800ms；
- `/work-context` p95≤1500ms。

## 16. 最终 Review 输出格式

```text
1. 总体结论与等级
2. 已核实代码/数据事实
3. P0
4. P1
5. P2
6. 对 canonical decisions 的一致性检查
7. Phase 0 门禁状态
8. 可进入的下一个 Epic
9. 明确禁止实施的部分
10. 修改建议及验收条件
```

Review 不得只说“方向正确”或“建议完善”；必须给出是否允许进入下一个 Epic。
