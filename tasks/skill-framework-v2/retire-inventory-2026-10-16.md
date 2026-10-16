# 新旧并存清理清单（退场清单）

日期：2026-10-16　状态：待用户确认　依据：只读代码盘点（main@7ffa45427，Explore 子任务，Claude 抽查 5 条属实）+ 本机数据库只读计数。
原则（目标稿 §10）：每个新功能必须带退场清单；删除/迁移数据先确认；中间机清理须当次授权；可逆优先（归档、隐藏、重定向优先于物理删除）。

---

## 批次 A：零引用代码，直接删（不影响任何现有功能）

| 内容 | 证据 |
|---|---|
| 前端 SkillStudioAdminActions.tsx | 只有它自己和它的测试引用，测试还断言首页不渲染它 |
| 前端 ChartSkillWorkbench（旧版，377 行）及只被它引用的 4 个面板、ReasoningPolicyPanel | 无任何导入，已被 ChartSkillWorkbenchV2 取代 |
| 前端 SkillRunPanel、SkillRunBar、StructuredInputBar、SkillWorkspacePage、PinnedSkillInputPanel、FileBindingsPanel、DocumentSourceChunkDrawer、DefaultAgentResultCard、ui/multi-select、hooks/use-reviews、use-skills、use-kb | 只有测试引用或无人引用；/skills/[id]/workspace 已重定向到对话（先改 task-first-contract.test.ts:36） |
| 后端 api/v1/skill_studio.py.bak（1021 行，已进 git） | 无人导入 |
| 后端 api/v1/writing.py + 前端 getWritingDraft/updateWritingDraft/deleteWritingDraft | 前端 0 处调用（Claude 核对） |
| 功能开关 agent_workspace_v1、work_context_v1 | 后端零消费，前端只有声明 |
| reviews.py 里 4 个永远返回 410 的端点 | 同步改 test_reviews_api_compat |

## 批次 B：隐藏入口 / 重定向（不删代码，先让用户只看到新入口）

| 内容 | 处理 | 注意 |
|---|---|---|
| /skill-studio/flow 新建（仍建出旧版 v1 工作流） | 重定向到 /skill-studio/create?mode=workflow | 存量 v1 工作流照常可编辑（迁移见批次 C） |
| /skill-studio/prompt 新建页 | 重定向到 /skill-studio/create；prompt/[id] 暂留 | capability_library_service.py:373 仍把管理员的非表单技能派到这里 |
| /skill-studio/chart、/skills/nl-author（页面自称“遗留”）、type-registry、capability-catalog（“历史能力”） | 在能力库里隐藏入口（CapabilityLibraryPage.tsx:122-125） | chart 类旧技能编辑仍派到这里，迁移后再删 |
| 旧侧栏 sidebar-data.ts 里指向旧页面的项 | 删掉旧项 | — |
| /skill-studio/ai-create（“专业模式”） | **暂不动**：成员修改旧技能仍走这里；随“创建入口合并”一起处理（已记提醒） | — |

## 批次 C：迁移后删（先迁存量，再删旧路）

| 内容 | 迁移 | 再删 |
|---|---|---|
| 表格类新建默认编译到检查器（CHECK_RUNNER_AUTHORING 默认开） | 按用户决定改为“模型调工具”默认；检查器改为显式选择（对照基线） | check_items/v1 回退分支 |
| 旧版 v1 工作流 | 用现有 general_workflow_v1_to_v2_upgrade.py 升级存量 | GeneralWorkflowEditorPage、LegacyWorkflowEditorPage、workflow_legacy 派发 |
| 旧 prompt 编辑器的“评测”页（/skill-studio/eval/* 三页 + 后端 skill_eval 路由） | 新试跑（TrialPanel/TrialCompare）已覆盖 | 三页与路由；历史评测数据去留见“待确认” |
| check_items/v1 报告仍在产出（general_authoring_agent_service.py:200） | 停止新产出 | CheckItemsReport 只读保留给历史运行 |
| 病历旧台账 LegacyPatientRecordReport（全列所有药品） | 改为只列问题、其余计数（目标稿 §3.3） | 旧台账组件 |
| PPI 专用界面：RunReportTableBatch（标题写死“PPI…Pilot 报告”）、TableReviewPrepare 的 PPI 分支、TableReviewSummary | PPI 改为用户写规则的普通技能后 | 这些界面 |
| PPI 专用后端：table_prescription_material.py 非通用分支、ppi_review_content/workflow/io_control/reason_cleanup（约 1600 行，嵌在 v2 执行器里）、prescription_review_engine 的 ppi_*.yaml、数据库约束 'ppi_table_review/v1' | 同上（PPI 用新方式重做并通过验收 §7 第 1 条） | 这些代码与钩子；_table_supply_days_legacy.py 保留（历史运行重放要用） |
| reviews.py 其余接口（前端已全部改走 skill_runs） | 确认无外部调用方 | 整个文件；同步改 docs/API_MAPPING_SPEC.md |

## 批次 D：启动播种（每次启动都跑 bootstrap）

| 内容 | 处理 |
|---|---|
| DEFAULT_SKILLS（卒中、肺炎、PPI、抗菌药点评；规则为空却作为已发布系统技能） | 停止播种；本机与两机已有记录由管理员归档（种子尊重归档） |
| SAMPLE_SKILLS 4 个及种子知识库、规则、目录表 | 改为可选（开关或脚本），默认不播 |
| 5 个平台演示技能（3 个 PPI）、PPI 种子知识库、PPI 规则资产、PPI Single Agentic | 停止播种；先确认两机上有无用户在用 |

## 批次 E：本机数据（只归档，不物理删除；两机另行盘点并当次授权）

| 内容 | 数量 | 处理 |
|---|---|---|
| 测试草稿：“Chart QC”系列 | 59 | 归档 |
| 已标“【旧测试草稿】”的草稿 | 13 | 归档 |
| 其他开发期草稿（走查-流程复验、表格批量审核、绑定资料整理等） | 约 9 | 逐个看后归档；“住院病历 PPI 用药点评”保留（实跑在用） |
| 已发布的 PPI 旧版本：PPI处方点评·表格批量（2542306c）、PPI处方点评（通用逐项版）（3bf06e57） | 2 | 归档；现行为 be897856 + 3b707dd2（新方式验收） |
| 源文件已删除但检索仍在用的资料 | 6 | 从检索中下线（文件已删，不应再被引用） |
| 历史运行、对话会话（480） | — | 保留（历史可追溯）；开发期会话可按日期批量归档，待确认 |

## 批次 F：仓库与开发产物（不影响产品，影响维护）

| 内容 | 处理 |
|---|---|
| 仓库根已提交的旧产物：design-qa*.png/.md、*.md.resolved、needhelp.md、2026-02-25 简报与评审报告、DB_DDL_DRAFT.sql、backup-bingli-zhikong-20260327/ | 移到 archives/ 或删除（确认后） |
| 未纳入版本管理的文件 455 个（tasks/ 365、scripts/ 77 等） | tasks/ 下的说明与证据：有用的提交，其余归档；scripts/ 下一次性验证脚本：归档 |
| 本机工作区 6 个（yxdp2-wt-*）+ Codex 工作区 4 个 | 按 9-26 归档做法打包后移除；**review-envelope-hotfix 工作区里有向量库工作目录、labelsec 工作区的 storage 被本机库引用，不能删** |
| 冷归档盘上的 67 个工作区 | 已归档，不动 |

---

## 待用户确认
1. 批次 A、B 是否直接做（我建议直接做：零风险或可逆）。
2. /reviews、/writing、/agents、/skill-run/[id]、/skills/[id]/workspace 这些只做重定向的旧路由：中间机有真实使用者可能存了书签，建议保留重定向一个发布周期再删？
3. /sandbox、/releases、/skill-assets、/skill-packages 与新发布、试跑功能重叠：哪个是唯一的发布入口？（我需要再核一次各自用途后给建议）
4. 旧 prompt 编辑器的历史评测数据：保留只读还是随页面一起下线？
5. 批次 E 归档范围；开发期对话会话是否按日期批量归档。
6. 两机（中间机、验证机）上的同类清理：本机做完、再盘点两机，当次授权后执行。
7. PPI 专用代码（批次 C）的删除时点：建议在 PPI 用新方式重做并通过验收后。

---

## 用户决定（10-16）
1. 批次 A、B 直接做（Codex 第一批，工作区 yxdp2-wt-retire1）。
2. 只做跳转的旧路由直接删除。
3. 发布相关：内容发布（/skill-assets）保留为唯一跨环境发布通道；发布中心（/releases）的回滚与“对话自动选用”并入能力详情后删除；沙箱测试（/sandbox）、Skill Packages（/skill-packages）删除。
4. 旧提示词编辑器的评测页与历史评测数据一起下线。
5. 开发期对话会话按日期归档。
6. 两机清理：本机做完后盘点，每次当次授权。
7. **追加原则**：旧技能、旧版的东西一律清除；不为旧产物保留旧能力（删除旧引擎时，它产出的历史运行、报告格式、“只读兼容/历史重放”分支一并删除）。

## 保留清单（清单外一律清除；待用户核对）
- 对话：默认助手、资料问答/增强核验、在对话中使用技能。
- 创建：表单创建页（含工作流卡片）、试跑、发布；“专业模式”保留到入口合并。
- 执行：模型调工具（deep_agent + tool_runtime_v1）、工作流 v2（逐份/批量/表格批量入口）。
- 检查器：保留作对照，只留 PPI 新方式两个技能（be897856、3b707dd2）作基线。
- 病历中心：病历导入（PDF/院内病案）、文书整理、事实抽取、病历工具、新版病历报告。
- 资料：资料库、说明书库、相互作用库、内容发布。
- 其他：能力详情、我的能力、运行记录、定时任务、用药写法词库、用户权限、模型管理、平台配置。
- 现行病历技能：围手术期抗菌药物预防用药检查（2b37e769）、逐份病历检查（a24a56ef）、住院病历 PPI 用药点评（f79dd4b3）。

## 执行顺序
1. 本机数据库整体备份：~/.yxdp2/backups/local-pg-before-retire-20261016-1720.dump（1.8GB，pg_restore 可读 412 张表数据）✅
2. 第一批代码清理（A、B + 旧路由 + 沙箱/Skill Packages + 旧评测）：Codex 进行中。
3. 用户核对保留清单后：本机旧技能及其运行/产物清除；旧版 PPI“通用逐项版”的规则文字先导出留作新版 PPI 素材。
4. 第二批代码清理（随本机旧数据清除一起）：旧工作流 v1、旧提示词/病历质控编辑页、发布中心（先迁回滚与自动选用）、check_items/v1 与病历旧台账、病历质控图管线与旧审核接口、PPI 专用代码（只服务被删的旧 PPI 技能）、启动播种。每项先确认保留清单里的现行功能（含 PPI 基线 be897856/3b707dd2）不依赖它。
5. 两机盘点与清理（当次授权）。

## 第二批补充（第一批审查时发现）
- frontend/src/lib/api.ts 中 40 多个导出函数在前端零调用（如 listAgentCatalog、chartStudio*、generalAuthoringDraft 系列、旧 KB 绑定与提交、旧审核进度订阅、市场与兼容报告等；部分内容发布相关函数需核对是否改由页面直调）。逐个复核后删除。
- 后端 POST /skills/{id}/run-stream（skill_run.py:85）：前端唯一调用方随第一批删除；确认无外部调用方（agent-runtime、院内对接）后删除。

## 本机数据清理结果（10-16，用户亲自执行脚本；脚本在 ~/.yxdp2/retire/）
- 备份：~/.yxdp2/backups/local-pg-before-retire-20261016-1720.dump。
- 旧技能：156 个删除（已归档 74、草稿 80、已发布 2），连带运行 2920、运行事件 8.3 万、病历问答记录 1.5 万、工作流逐项 3537、版本 216 等（purge_skills.py，按外键连带删除，保留清单 6 个技能的版本/运行数前后一致）。样板技能 14 个保持管理员归档（停播种合并后再删）。旧版 PPI“通用逐项版”规则已导出：tasks/skill-framework-v2/ppi-general-rules-archive-2026-10-16.md。
- 残留资料：源文件已删除的 7 份资料彻底清除（数据库 4.02 万条 / 19 张表 + 检索切片 3451 + 向量库），复查 54 个外键无悬空，在用 47 份不变（purge_kbdocs.py）。
- 旧评测数据：随旧技能清空（5 张表 0 条），表结构随第二批删除。
- 开发期会话：401 个归档（今天之前最后更新的、或固定在已删技能上的），今天的 75 个保留（archive_sessions.py）。
- 现存技能：20 个 = 保留 6 + 归档样板 14。

## 第二批补充（数据清理中发现的缺陷）
- 资料库文件“删除”只把文件标为已删，只有对话上传的文件会连带删资料与索引（library_file_service.py soft_delete_file）→ 资料库文件删后仍可被检索。修：所有渠道删除文件时都清资料、切片与索引。
- 平台自带的 delete_skill 漏了 7 类关联表（旧质控一致性、工作流逐项、导入包、旧质控运行、发布审计、对外接口登记），删已有运行的技能会失败 → 修为按外键完整删除（随第二批）。

## 更正（10-16 晚，第二批合并验收发现）
- **check_items/v1（逐项检查报告格式）不是旧东西，属于保留清单**：盘点称其“已被检查器 check_runner/v1 取代”，但检查器只覆盖表格；病历链路（逐对象 fanout、分包 per_check_packet、逐项标记的病历技能、病历批量汇总）现行使用它作为结果格式与覆盖账本。2a 删除后验收 135 项失败（3411 项中），已交 Codex 恢复（表格回退分支仍删除），展示仍按“只列有意义的”。
