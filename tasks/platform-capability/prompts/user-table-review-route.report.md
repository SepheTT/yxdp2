# 用户自写表格逐对象审核：实施报告

状态：**READY（实现及离线验证完成；真实模型/浏览器验收待 Claude 执行）**。

## 目标与根因

完成条件：有权限账号的创建助手可选择独立表格，用户原始业务说明进入可编译、可应用和按原发布门槛发布的 V2 Skill；运行上传 CSV/XLSX，经确定性列映射和用户指定分组键形成对象，逐对象调用用户说明，保存结论、真实工具返回和引用；汇总/动态 Excel 可回查；PPI 回归通过。

根因不是 admin 权限缺失：能力目录没有注册可选的运行时 `file` 输入；表格入口、编译器、执行器和展示链又只接受固定 PPI 图。仅放开页面按钮会把用户送入不可编译、不可执行的路线。

新路线为 `user_table_review/v1`，复用 `general_workflow_v2`、上传文件 ACL、确定性坐标解析、iteration 存储、`search_skill_kb`、引用 receipt 和 Excel writer。固定 PPI 默认分支不变，未修改其业务规则、结论或模型策略。

## 实现与取舍

- 创建助手的“独立表格”自动落到 Workflow Skill。确认需求后确定性生成通用图，无须生成模型；原始业务说明逐字保留在每对象的判断提示中。没有新增业务模板。后续编辑仍使用现有助手/流程编辑器。
- 图为 `start(file,mapping) → table_prepare → iteration → output`；对象内为可选的用户查询模板/绑定知识检索、用户说明模型步骤、引用底线步骤。用户可改业务说明、检索查询模板和知识范围；平台校验固定的通用执行拓扑，拒绝删除底线、绕过输出或改变并发。业务字段与检查项不由宿主列举。
- CSV/XLSX 共用现有坐标、合并单元格锚点和公式拒绝机制。映射字段来自用户表头，`group_key_field` 由用户指定；相同非空键即使不连续也合并，不选择键则逐行。空键独立成对象并记录缺口，不推断归属，不写死处方号。文件/映射预览指纹在实际运行重核。
- 已有供药天数/每日剂量计算按用户可选列映射复用，保留确定性结果、原输入引用、词表来源和缺口；没有据此增加任何业务合理性规则。没有新增命令沙箱或服务；V2 内未接通任意命令执行工具，本次使用现有 KB 工具与上述计算能力。
- 每对象使用独立 receipt registry；原文必须出自本次、本对象实际 `search_skill_kb` 返回且真正交付模型的片段，并满足原 receipt 的来源、解析/投影和 canonical 层身份约束。只在通用模式跳过 PPI 专用排除文档列表；PPI 默认仍执行原规则。
- 结果采用通用合同 `findings[]`，每项 `verdict/reason/basis` 加用户自定义字段。`不合理` 无有效依据、伪引用/未交付引用、未知判定或输入分组缺口，均改为 `需人工`，伪引用从有效依据中移除并记录原因。空 findings/错误结构不能伪装为全合理。
- 每对象先保存冻结输入，执行后 CAS 保存规范结论、工具调用、真实返回/交付与错误；模型调用审计带对象身份。汇总/导出重新检查运行、文件、绑定知识的当前权限；前端读取失败清除旧结果。Excel 明细列由结果字段集合决定，不包含固定 PPI 列。
- Studio 未发布版本仅允许 owner/admin inspect/preview；正式 start 仍要求可运行的已发布版本。完整 Studio 测试、当前定义/依赖/输入指纹及当前实际模型身份匹配的原发布门槛保留，节点测试/旧模型证明不准发布。通用路线使用现有普通 Workflow 模型路由，未使用 PPI 专用路由。
- **Now**：单文件单工作表、1–60 个对象、串行执行；完整流程测试；保存/回查、取消、汇总、动态 Excel。单对象输入最多 60,000 字符、时限 480 秒，父运行预算按对象数量扩展。
- **Later**：两张独立上传表联接、任意执行图扩展、失败项单独续跑/自动恢复、真实模型和真实业务数据验收。当前失败项保留记录，修正后新建运行；任一对象技术失败会使完整运行失败，不能拿不完整运行作发布证明。
- **Not needed**：新业务样板、PPI 专用规则迁移、新模型策略、新服务、命令沙箱接线、大规模性能评测。医院部署此版本后，用户在上述通用合同内写业务说明、字段、分组/计算映射与知识范围，无须修改程序。

能力目录的离线政策编译器同步登记 `input.file`，并增加明确为 **pending** 的真实数据验收记录；离线成功没有冒充 accepted，普通账号仍须具有现有 trial 授权。功能开关和资格门槛没有自动打开。

## 验证

- 新路线：24 项离线测试，包含通用编译/防绕过、CSV 非连续分组/空键、XLSX 合并锚点/公式拒绝、mock 逐对象真实 PG 持久化、完整 V2 coordinator、真实 receipt 交付与对象隔离、无依据降级/伪引用拒绝、动态导出/公式注入防护、创建确认并真实 Apply、草稿权限、现有 profile 约束升级幂等、现有计算复用、绑定资源不可丢失、发布完整证明与普通模型路由。
- 新路线 + 能力库入口 + 能力目录/验收索引定向：70 项通过（6.083 秒）。PPI 定向：93 项通过（6.785 秒）。首轮全量暴露旧 SimpleNamespace 上下文、catalog fixture/policy/index 及能力库可编辑入口等兼容缺口，已修正；最终全量结果见下方。
- 前端：`npm run test:workflow`（包含 `test:skill-platform`）通过；`npm run test:execution-view` 通过（其中运行详情 9 场景及固定 PPI 对照）；`UserTableReview.dom.test.tsx` 与 `SkillBrief.dom.test.tsx` 通过；`tsc --noEmit --incremental false -p frontend/tsconfig.json` 通过。
- 最终仓库根全量：**12,833 项，114 项跳过，0 失败/0 错误，553.366 秒，进程 exit 0**（实际通过 12,719 项）。跳过项为仓库 opt-in 集成、缺历史真实材料或已退役路径，不宣称这些已验证。仅连接新建 `user_table_route_20261007_verified_test` 数据库；隔离日志没有其他库名，外网尝试 0。仓库 test bootstrap 隔离 Redis、存储、模型和网络，并禁止读 `.env`。
- 未调用真实生成模型，未启动/重启现有本机应用服务，未 commit/push。测试专用基础设施不替换本机运行服务。未修改用户既有 `.codex-out/` 文件。

全量命令（仓库根）：

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/user_table_route_20261007_verified_test \
TEST_ISOLATION_REPORT_DIR=/tmp/user-table-verified-isolation \
PYTHONPYCACHEPREFIX=/tmp/user-table-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v
```

日志：`/tmp/user-table-full-verified.log`、`/tmp/user-table-final-focused.log`、`/tmp/user-table-ppi-focused.log`、`/tmp/user-table-workflow-final.log`、`/tmp/user-table-execution-view-final.log`、`/tmp/user-table-tsc-final.log`。日志未写入业务库或业务报告。最终全量期间 45 个实现/测试文件的 SHA256 与启动前冻结清单完全相同（`/tmp/user-table-final-code-hashes.json`）；之后仅更新本报告。

## Claude 真实验证步骤

**本轮未部署，也未做真实模型/UI 浏览器验证。** Claude 验证时须先让本 worktree 的代码实际服务该环境；已有实例仍显示旧行为不能视为新代码失败。实际启用/部署由验证阶段另行执行。

前置：创建助手与普通 V2 Workflow 功能已开启；admin 或已有目录 trial 权限的账号；现有创作/普通 Workflow 模型路由资格通过、使用允许的模型；绑定文档已可检索。新数据库 profile 约束由现有初始化迁移自动扩展。不得配置用户禁止的模型/provider。

1. 登录，打开 `/skill-studio/ai-create?kind=skill`，选择“独立表格/核对独立表格”，写完整业务审核说明及想要的结果字段。确认“整理需求，先核对”可用，结果类型为结构化数据；需要依据时选择并绑定知识文档/集合。
2. 核对需求并确认生成；检查草稿逐对象判断步骤保留原说明，点击应用进入未发布 Workflow Skill。编辑业务说明/检索查询模板时保持通用平台步骤和结果合同。
3. 在 Studio 完整测试上传 CSV/XLSX，核对列对应，选择任意业务字段为分组键（例如订单号）；预览同键多行对象和合并单元格，勾选确认、点“确认测试输入”，再测试整个流程。查看对象结果/工具/引用并完成现有发布流程；节点单测不能替代完整测试。
4. 发布后从 Skill 运行页上传表格，映射、分组、预览确认、开始审核。进入运行详情，核对逐对象状态、原行、用户字段、工具返回和依据原文，再下载 Excel 对照；Excel 的业务栏目应来自用户结果。
5. 负例：未绑定依据时要求给“不合理”；或者故意引用未返回片段，必须最终 `需人工` 且有效 basis 不含伪原文。空分组键单列需人工。同一真实来源不同对象的 receipt 不得互借。还须人工检查真实判断与依据是否语义匹配；本平台合同验证来源/原文，不证明业务判断正确。
6. 对照：运行原固定 PPI 已发布版本，确认原列映射、规则、判断维度及导出仍可用。

API 替代验证（均沿用现有认证）：

- 上传文件取得 `file_id`，`POST /api/v1/skill-runs/table-review/inspect`，body：`skill_id, skill_version_id, file_id`。草稿仅 owner/admin 可用。
- `POST /api/v1/skill-runs/table-review/preview`，同上加 `mapping`；通用映射示例：

```json
{"sheet":"CSV","header_rows":[1],"data_start_row":2,"column_mapping":{"订单":"A","项目":"B","价格":"C"},"mapping_version":"user-table-coordinates/v1","group_key_field":"订单"}
```

- 已发布版本 `POST /api/v1/skill-runs/table-review/start`，同上加 preview 原样返回的 `material_hash`。不可复用已变化文件的旧 hash。
- `GET /api/v1/skill-runs/{run_id}/table-review/summary`、`GET /api/v1/skill-runs/{run_id}/table-review/export`。取消沿用 `POST /api/v1/skill-runs/{run_id}/cancel`。通用路线 `/continue` 返回需新建运行。

实现基线：`feat/user-table-review-route`，HEAD `120419d4703b2eaf2ee4d6dc8ef09e82924d1821`。结束时本地 `origin/main` 已前进至 `1dd877e5929d8000b602e15adaec8117bfdd4c30`（分支落后 2 个提交）；本轮保留现有分支和改动，未进行 rebase/merge。

## 改动文件

下列清单为本任务实际改动，不包含用户原有 `.codex-out/`。

- `backend/app/api/v1/skill_runs.py`
- `backend/app/core/database_pg.py`
- `backend/app/services/capability_library_service.py`
- `backend/app/services/general_authoring_session_service.py`
- `backend/app/services/general_workflow_v2_executors.py`
- `backend/app/services/general_workflow_v2_registry.py`
- `backend/app/services/general_workflow_v2_runtime.py`
- `backend/app/services/general_workflow_v2_service.py`
- `backend/app/services/runtime_capability_acceptance.json`
- `backend/app/services/runtime_capability_catalog_policy.json`
- `backend/app/services/runtime_capability_catalog_service.py`
- `backend/app/services/runtime_capability_catalog_sources.py`
- `backend/app/services/skill_brief.py`
- `backend/app/services/skill_run_service.py`
- `backend/app/services/table_prescription_material.py`
- `backend/app/services/table_review_entry_service.py`
- `backend/app/services/table_review_export_service.py`
- `backend/app/services/table_review_result_contract.py`
- `backend/app/services/table_review_service.py`
- `backend/app/services/user_table_review.py`
- `backend/app/services/workflow_v2_iteration_store.py`
- `backend/tests/unit/test_general_workflow_v2_node_contract_snapshots.py`
- `backend/tests/unit/test_ppi_review_s5.py`
- `backend/tests/unit/test_user_table_review.py`
- `frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2Inspector.tsx`
- `frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2LibraryEntry.dom.test.tsx`
- `frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2TestWorkbench.tsx`
- `frontend/src/components/skill-editor/workflow-mode/v2/__fixtures__/workflow-v2-catalog.json`
- `frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-catalog.test.ts`
- `frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-copy.ts`
- `frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-definition.test.ts`
- `frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-definition.ts`
- `frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-node-visuals.ts`
- `frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-renderers.ts`
- `frontend/src/components/skill-run/RunResultRenderer.tsx`
- `frontend/src/components/skill-run/SkillRunDetailPage.tsx`
- `frontend/src/components/skill-run/TableReviewPrepare.tsx`
- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
- `frontend/src/components/skill-run/UserTableReview.dom.test.tsx`
- `frontend/src/components/skill-run/UserTableReviewSummary.tsx`
- `frontend/src/components/skill-run/table-review-types.ts`
- `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`
- `frontend/src/components/skill-studio/authoring/SkillBrief.dom.test.tsx`
- `frontend/src/components/skill-studio/authoring/SkillBriefEditor.tsx`
- `scripts/build_runtime_capability_catalog_policy.py`
- `tasks/platform-capability/prompts/user-table-review-route.report.md`
