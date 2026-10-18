# 长文档逐段整理实施汇报（2026-10-18）

已实施：个别段有缺口不再让已完成汇总、导出的整次运行失败；创建表单新增“按文档逐段整理”，自动派生“切段 → 逐段 → 汇总”入口。整理对象是依据资料中绑定的全部文档（source=bound），运行时只收可选补充说明。输出要求须显式列栏目，例如“栏目：条目、内容、出处。”；不能提取时 prepare 给出明确问题项，不猜栏目。

工作区起点：`1167f09352af11fc737c11d80de8092bc23de9e8`，与本地 `origin/main` 一致，起点无改动。没有联网刷新该引用、没有 Git 写操作、没有启动服务或调用真实模型。

## 根因与证据边界

1. 原 `qualify_parent` 把 `completion != complete` 直接覆盖为 `failed/document_sections_incomplete`，即便汇总和文件已成功。已删除该函数和旧调用，保留运行执行状态；覆盖问题通过现有 `completion=partial`、`needs_manual`、`batch_status=completed_with_failures` 呈现。真实执行/导出故障不会被改成成功。
2. 原文未映射判定把所有原始块/表与投影 ID 直接比较，包含投影现行策略明确排除的页眉、页脚、参考信息等，存在误报路径。现复用投影 owner 的排除规则，把这些单元单列到下载清单；未映射正文、表格仍是缺口。不会仅凭表格 ID 就假定其底层块全部覆盖。
3. 原实现把全部未映射单元挂到第 1 段。现按物理页挂到邻近段，保留单元 ID、页码和“需人工”说明；这只是页级定位，不假装证明精确段归属。结果页同时显示段号和来源文档。
4. `boundary_pending` 的现有触发包括补读未完成、引用无法唯一定位、条目起点不属于本段。没有足够原始数据证明它们是假缺口，因此保留相关段和行的人工状态，完成行继续汇总。
5. 新的覆盖说明与分段元数据会改变当前切段哈希；既有结果读取改为核对原冻结账本完整哈希及当前规范源身份（包括 IR、投影与结构注释哈希），继续执行仍保留 prepare 的身份漂移检查。
6. 表单生成回执只保留单段技能身份，不能自动携带逐段入口。现从落库的精确版本读取入口，首次生成和重载一致；修改后派生的入口引用新单段版本；试跑指针只接受该入口的精确版本。

任务提及的 `creation-entry-merge-plan-2026-10-18.md` 和 `goal-2026-10-16.md` 在本工作区不存在。没有取得 run `8ea7cddd-1197-4b91-84b5-d2de7b996107` 的数据库冻结对象、交付窗口和引用原文，不能断言该 run 的两个 partial 都是误判。结论来自当前代码和测试夹具；新增 23 段/94 行测试是按用户提供数字构造的合成复现，明确不是原 run 证据。

## 文件变更（每个文件一句话）

| 文件 | 变更 |
|---|---|
| `backend/app/schemas/authoring_form.py` | 表单和“先说一遍”输出允许 document 类型。 |
| `backend/app/schemas/authoring_dependencies.py` | 分析依赖合同允许 document 输入类型。 |
| `backend/app/services/authoring_form_assembler.py` | document 使用绑定来源、可选 notes 和共用单段规格。 |
| `backend/app/services/authoring_form_compile_service.py` | 栏目与文档缺失在 prepare 阻断，并冻结栏目、投影入口和真实单段提示预览。 |
| `backend/app/services/authoring_form_describe_service.py` | “先说一遍”加入 document 选项并说明固定逐段过程无需自建多步流程。 |
| `backend/app/services/authoring_form_service.py` | 保存试跑指针时校验派生入口的精确版本。 |
| `backend/app/services/document_section_organize.py` | 区分投影排除与真实缺口、按页定位、保留部分完成结果并支持表单入口投影。 |
| `backend/app/services/general_authoring_service.py` | 表单栏目进入 document 意图，修改单段版本后重新派生入口。 |
| `backend/app/services/general_workflow_v2_runtime.py` | 使用结果投影替代原整次失败覆盖逻辑。 |
| `backend/app/services/skill_brief.py` | 抽出纯函数并保留原 brief 确认门禁。 |
| `backend/app/services/table_review_export_service.py` | Excel 明确段号、来源、需人工缺口以及按策略排除的单元。 |
| `backend/tests/unit/test_authoring_form_document.py` | 新增 16 项离线合同回归，覆盖共用规格、prepare/generate、派生/重载、试跑指针、缺口和 23 段/94 行复现。 |
| `backend/tests/unit/test_authoring_form_compile_pg.py` | 新增真实隔离数据库生成、重载及修改后重新派生入口的集成测试。 |
| `backend/tests/unit/test_document_sections.py` | 原部分段失败场景改为验证整次成功、保留缺口和已保存行。 |
| `backend/tests/unit/test_document_section_attempt_cap.py` | 删除已经退场的整次失败语义测试。 |
| `frontend/src/lib/api.ts` | 同步 document 类型与派生入口响应。 |
| `frontend/src/components/skill-studio/authoring-v3/form-content.ts` | 新增类型卡片和七栏通用写法示例。 |
| `frontend/src/components/skill-studio/authoring-v3/FormPage.tsx` | 四类型键盘导航使用实际选项数，并为 document 固定绑定文档来源。 |
| `frontend/src/components/skill-studio/authoring-v3/SectionFields.tsx` | 显示栏目格式及绑定文档就是整理对象的提示。 |
| `frontend/src/components/skill-studio/authoring-v3/TrialCompare.tsx` | 展示单段与逐段入口，下方对派生入口按 notes 试跑。 |
| `frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx` | 验证新卡片、栏目/来源提示、键盘导航、入口展示和精确版本试跑。 |
| `frontend/src/components/skill-run/DocumentSectionResult.tsx` | 显示已汇总但部分段需人工，并列出段号、来源和未覆盖单元。 |
| `frontend/src/components/skill-run/DocumentSectionResult.test.tsx` | 验证部分完成汇总和具体缺口的渲染。 |
| `frontend/package.json` | 将结果组件回归加入现有表单测试脚本。 |
| `scripts/acceptance/offline_manifest.json` | 将新增后端回归登记到文档逐段整理验收组。 |
| `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` | 末尾追加本次退场、保留项与原因。 |
| `tasks/skill-framework-v2/longdoc-document-form-implementation-2026-10-18.md` | 保存实施、测试和后续真实验证步骤。 |

## 实际测试结果

后端从工作区根目录运行：

```bash
PYTHONPATH=backend:. backend/.venv/bin/python /tmp/longdoc-tests.py \
  tests.unit.test_authoring_form_document \
  tests.unit.test_document_sections.SectionContracts \
  tests.unit.test_document_section_structure_gap.SectionGapContracts \
  tests.unit.test_document_section_same_source_merge \
  tests.unit.test_organize_section_cost_columns.SectionCostContracts \
  tests.unit.test_authoring_form_assembler \
  tests.unit.test_authoring_form_describe.DescribeTests
```

最终结果：72 通过，0 失败，0 错误，0 跳过。临时运行器屏蔽默认测试初始化（它会启动 Redis 并初始化数据库），禁止网络、子进程和敏感文件访问，只打印计数、失败测试名和异常类型。它没有替代数据库或真实运行验证；prepare/generate 离线测试模拟持久化与模型边界，单段规格、栏目校验、结果合并和 Excel 序列化执行真实代码。

另一次误包含 `SectionCostPG` 的尝试在数据库类初始化时报 `KeyError`，数据库用例没有执行；隔离数据库配置和允许的 PostgreSQL/Redis 测试环境未就绪。本次不启动这些服务，因此新增 PG 集成测试及原完整逐段 PG 链路均未验证，不能计入通过数。

前端目录运行 `npm run test:authoring-forms`：tsx 的通信管道被沙箱以 `listen EPERM` 拒绝，测试尚未开始。随后把该脚本的八个原有测试文件逐个用相同的 `node --import tsx <文件>` 执行，合计 **216 通过、0 失败**，各文件退出码均为 0；最终对修改过的 FormPage 文件又单独复验。新增结果组件脚本另外执行，退出码 0：

```bash
# cwd=frontend
node --import tsx src/components/skill-studio/authoring-v3/TrialPanel.dom.test.tsx
node --import tsx src/components/skill-studio/authoring-v3/TrialTransport.dom.test.tsx
node --import tsx src/lib/authoring-form-api.test.ts
node --import tsx src/lib/authoring-form-analysis-api.test.ts
node --import tsx src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx
node --import tsx src/components/skill-studio/authoring-v3/WorkflowFormPage.dom.test.tsx
node --import tsx src/components/skill-studio/authoring-v3/AnnotatedField.test.ts
node --import tsx src/app/(admin)/skill-studio/import/ImportPage.dom.test.tsx
node --import tsx src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx
node --import tsx src/components/skill-run/DocumentSectionResult.test.tsx
```

工作区根目录执行类型检查：

```bash
node frontend/node_modules/typescript/bin/tsc --noEmit --incremental false --project frontend/tsconfig.json
```

结果：退出码 0、0 类型错误。`git diff --check`：通过。

## 真实验证建议与刻意未做的部分

- 合并后先在可用的隔离 PG/Redis 环境运行新增 `FormCompilePGTests.test_document_prepare_generate_reload_and_revise_derive_exact_section_entry` 和原 `SectionPG.test_create_linked_draft_and_36_page_python_section_loop`，验证真实持久化、精确依赖和部分段补跑。
- 创建 document 表单，选中原长文档（也补一个多文档场景），不写栏目时确认 prepare 明确阻断；填入固定栏目后生成，检查七栏原文、单段规格、绑定文档、入口依赖版本和栏目冻结值。
- 从表单试跑逐段入口，核对所有子运行、94 行场景的行保留、整次 success、completion.partial、needs_manual、未完成段原因、引用原文和 Excel“逐段完成”页；真实模型行数不要求机械等于旧 run 的 94。
- 对原 run 只读导出冻结账本和交付窗口，逐个核对未映射单元的角色/页码以及 boundary_pending 的原始补读错误和引用偏移，再决定旧缺口是真缺口还是误判。
- 刷新表单确认入口与试跑指针能恢复；修改说明后重新生成，确认新入口只引用新单段版本，旧试跑不被当作新版本证据。

Now 已完成当前代码与离线回归；Later 是 Claude 合并后的数据库/真实模型验证。未迁移既有冻结账本；读取旧结果验证原账本哈希和当前源身份，不受新增覆盖说明影响，但旧 run 的继续运行可能被 prepare 的身份漂移门禁拒绝，需要用新 run 验证。Not needed：新运行时、服务、业务专用判断、模型政策调整、对话入口恢复或大规模基准。

READY：代码与离线检查就绪；数据库集成和真实模型运行仍待验证，不宣称已通过真实验收。
