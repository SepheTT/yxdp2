# Skill / Workflow 对话式创作实现复核（Codex Round 1）

结论：`CHANGES REQUIRED`

本轮只复核冻结计划已经要求的能力，不扩展产品边界。现有后端会话骨架、版本不原地修改、Workflow 图工具和聚焦测试已经成立，但以下问题直接阻断冻结目标，必须在下一轮实现中关闭。

## P1-1 统一会话 UI 尚未接线

- `CapabilityAuthoringShell.tsx` 的新建入口仍调用旧 `/drafts/generate` 链路，没有使用 `/general-authoring/sessions` 和 `AuthoringSessionPanel`。
- `AuthoringSessionPanel` 的右栏候选视图依赖可选 `renderCandidate`，现有调用方均未传入，因此看不到 Skill 配置或 Workflow 图。
- Workflow 高级画布只提供跳转到对话修改；会话内的画布编辑没有提交到 `/candidate`。
- 通用 Skill 的实际 Prompt 编辑器没有“用对话修改”入口。

关闭条件：

1. 新建 Skill / Workflow 与修改现有版本均进入同一 session-v2 三步体验；首轮失败保留 revision 0 并可继续对话。
2. 右栏始终显示真实候选：Skill 配置或 Workflow 图；Workflow 本地拖拽/编辑只在用户明确保存时提交 `/candidate`。
3. `general_flexible` 的 default/deep_agent 编辑器有基于当前选中版本的“用对话修改”，存在未保存修改时禁用。
4. session id 只用于同一浏览器恢复临时会话，不恢复已 Apply / Discard / 过期会话。

## P1-2 模型资格门禁未覆盖真实生产轨迹

- 当前目录只有四个 fixture，且全部调用旧的整份 `GeneralAuthoringModelDraft` 一次性生成。
- 没有覆盖 Skill 工具循环、Skill 局部修改、Workflow Planner/Node Builder、Workflow 图工具修改、非法请求 fail-closed。
- `route_is_qualified` 只要求同 suite 下存在非空且全通过的用例，单个通过用例也可放行；SQL 使用 `case_results::text LIKE`。
- 脚本遇到异常会在写入失败健康记录前退出，导致旧通过记录继续生效。

关闭条件：

1. 固定并严格校验六个 case：default Skill 工具循环、deep_agent Skill 工具循环、Skill 局部修改、Workflow 初建 Planner/Builder、Workflow 图工具修改、非法/越界请求拒绝。
2. 六项直接走生产 Authoring agent / graph tool 路径，但不写 Skill/Version 业务对象。
3. 最新 manual 记录必须包含完整六项且全部通过；使用 JSONB 查询，不接受任意子集。
4. 每项异常被转换为 `passed=false` 并仍记录最新失败行，脚本最终非零退出；新失败阻断旧成功。

## P1-3 Workflow 分阶段结构化输出与通用 Draft schema 冲突

- `LLMClient.call_structured_exact` 对任务 `general_capability_authoring_v1` 无条件应用整份 Draft schema 变换。
- `_remote_response` 无条件把该任务命名为 `submit_general_authoring_draft_v1`。
- 同一路由的 Workflow Planner 和 Node Builder 实际要求 `WorkflowPlan` / `WorkflowNodeBuildResult`，当前 prompt 仍要求只提交完整 Draft。

关闭条件：

1. 只在输出模型确实是 `GeneralAuthoringModelDraft` 时应用 Draft schema 变换和 Draft 工具名；Planner/Builder 使用各自 schema 和准确工具语义。
2. task prompt 按 `context.stage` 明确默认草稿、`plan_workflow_skeleton`、`build_workflow_node` 三种输出契约。
3. 单测证明 Planner/Builder schema 未被改写为完整 Draft，并证明 prompt 包含 stage 约束。

## P1-4 公开 session 泄露内部字段

- `_public_session` 直接返回内部 `base`，包含 owner、visibility 和 snapshot hash。
- 直接返回 provider/model/config/fingerprint provenance，并暴露内部 system conversation 事件。

关闭条件：

1. `base` 只保留显示所需的 skill_id、version_id、runtime_mode、workflow_format、was_active_published、skill_name。
2. 普通响应只暴露 `authoring_route_ready` / `runtime_model_ready` 这类布尔状态，不暴露 Registry 内部标识和指纹。
3. 过滤 system conversation 事件；失败原因从稳定的 validation / active_turn 字段展示。

## P1-5 环境变量声明未进入版本元数据，且默认值缺少秘密检测

- Apply 的 `_authoring_meta` 未保存 `environment_requirements`。
- revise 基线查询不读取 `authoring_meta_json`，环境声明恒为空。
- 目前主要拦截秘密类变量名，未拦截 PEM、Bearer、JWT、`sk-`、`ghp_`、`xox*`、AWS key 等秘密形态的默认值。

关闭条件：

1. 非敏感环境声明写入现有 `authoring_meta_json`，修改既有版本时能投影回来；不改 DB schema。
2. 秘密类变量名或秘密形态默认值均 fail-closed，且不进入 Redis、diff、Version。
3. 增加 create Apply 持久化、revise 投影和秘密值拒绝测试。

## P1-6 Skill 创建时资源绑定计划被忽略

- `set_resource_plan` 修改 candidate 的资源子集，但 Apply 使用 session 的完整授权资源目录。
- 手动画布提交也会把候选资源覆盖为完整目录。

关闭条件：

1. session resources 明确是“允许选择的目录”；create Skill candidate 默认全选，但 `set_resource_plan` 可改成授权子集。
2. Apply 只绑定当前有效快照里的子集；注入未授权 file_id 必须失败。
3. create 的 diff/UI 显示资源计划变化；revise 仍保持 Skill 级资源继承只读。

## 非阻断但应顺手关闭

- Workflow Node Builders 按冻结计划实现最大并发 3；若不能证明线程安全，可保持串行并在交付说明中明确偏差。
- Workflow edit 中的 validator 应传递真实 `is_admin`，不要硬编码 `False`。
- UI 应显示安全的 runtime model readiness 布尔状态，并在 Apply 前给出明确阻断原因。

## 已关闭的复核项

- `CreateSkillVersionRequest` 未暴露 `bundle_root_path`，外部版本 API 不能直接注入本地 bundle 路径。
- session CAS、取消后的 late commit 防护、Apply 创建新未发布 Version、同一 session 单步 undo 已有聚焦测试覆盖。
- 当前 `git diff --check` 通过；聚焦后端 113 tests、前端 workflow tests 与 TypeScript 检查通过，但这些结果不覆盖上述 P1。

---

# Round 2 闭环复核

结论：`READY`

本轮按冻结目标只复核 Round 1 的六个 P1、实现后暴露的运行链路问题，以及 Skill / Workflow 真实 UI 数据流；未重开架构，也未把清理性建议加入开发范围。

## Round 1 六项结论

1. **统一会话 UI：已关闭。** 新建与修改统一进入 session-v2；候选、差异、校验、单步撤销和 Apply 状态在同一界面展示。Skill 编辑器和 `general_workflow_v1` 画布均提供“用对话修改”，未保存编辑会阻止跳转。
2. **模型资格门：已关闭。** `general_capability_authoring_v1` 最新人工资格记录必须完整包含固定六项且全部通过，最新失败不能回落旧成功；当前通过记录为 `llmh_9d31c4f1536a4750a2c6269200c75ae7`，6/6，配置版本 23。
3. **分阶段结构化输出：已关闭。** 默认 Skill 草稿、Workflow Planner、Workflow Node Builder 使用各自 schema 和工具语义，未再被整份 Draft schema 覆盖。
4. **公开 session 投影：已关闭。** owner、visibility、snapshot hash、Registry 标识、模型指纹和 system 事件不进入普通响应。
5. **环境声明与秘密检测：已关闭。** 非敏感声明写入现有版本元数据并可投影；秘密类名称和秘密形态默认值 fail-closed，未改 DB schema。
6. **资源计划子集：已关闭。** session resources 是可选目录，Apply 只绑定有效候选子集，未授权 file id 被拒绝；revise 保持既有 Skill 资源只读。

## 实现后阻塞项结论

- 合法 `frozen_versions={}` 不再被折叠成 `None`；含 Skill 节点且冻结表缺项时发布直接失败，不回退到最新版本。
- TestRunner 的真实已保存版本 Preview 必须显式 opt-in；旧编辑器与 `medical_strict` 不会因存在 id 而改变原试跑语义。
- 旧版本 revise 基线会先投影为可表达候选；无法表达的 deep-agent 基线明确阻断。Apply 在写库前由服务端重新校验，不信任 Redis 中的候选状态。
- 旧 `/drafts/generate` 也受同一精确模型路由与六项资格门控制。
- Apply 返回的 Skill / Workflow 编辑地址均携带精确 `version_id`；两个编辑器优先打开该未发布版本。
- 已保存版本 Preview 的可用性与输入表单均来自持久化的 selected Version，不受未保存草稿 runtime/schema 影响。
- 版本级发布状态只依据 `selectedVersion.is_published`；“Skill 已发布但当前版本未发布”的组合现在显示“草稿未发布”，Skill 整体已有正式版本只作为说明。

## 独立验证证据

- 后端：12 个聚焦模块共 **216 tests，全部通过**。
- 前端：`npx tsc --noEmit`、`npm run test:workflow`、`npm run test:skill-builder` 全部通过；saved-version Preview 15/15，Skill overview 19/19。
- 静态检查：`git diff --check` 通过；暂存区为空。
- Default Skill 真实 Runtime：`ce07d701-cfd0-478a-83f5-c3c8daea3f56` 成功，结构化结果契约满足。
- Deep Agent 真实 Runtime：`06671617-adf7-4324-9b4a-388635a8c670` 成功，Docker 沙箱执行三步并持久化 `studio_eval`。
- Workflow 知识分支：`1bdac2de-20e9-4481-bc10-a5a4fce23bd7` 成功，执行 start → condition yes → knowledge retrieval → llm → output；`knowledge_grounding.status=used`，来源 `yxdp2-selection-repeat.md`。
- Workflow Skill 分支：`5e9c6735-d5e0-4927-8d4d-a84484e90d08` 成功，执行 start → condition no → pinned child Skill → output；未产生 `knowledge_grounding`，未伪造引用。
- 浏览器：精确未发布 Skill 版本显示“草稿未发布”；Workflow 真实 Preview 的知识分支在答案下展示“参考来源 / yxdp2-selection-repeat.md”，未选中的 Skill 分支显示“未执行”。
- 本地运行：`127.0.0.1:3000` 与 `127.0.0.1:8000` 健康，监听进程 cwd 均为隔离 worktree。

一个刻意保留的负向证据：最早的弱 Default 草稿运行 `f89ff5a7-9d67-4434-8fc5-93639e84b372` 因缺少 `summary,decisions,action_items` 被结果契约拒绝。这证明真实 Preview 按宿主契约 fail-closed，不是把弱模型输出伪装成成功。

## 边界确认

- 未修改 DB schema、全局 RAG 参数、临床证据门、`DocumentGroundedAnswer`、`medical_strict` 或旧 `workflow_v1` 的产品语义。
- 未 stage、commit、push、merge 或发布。
- 未继续处理不影响本冻结目标的命名可读性清理。

最终判定：`READY`
