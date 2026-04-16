# 病历类 Skill（技能）平台化改造执行清单（2026-04-04）

## 1. 目的

这份清单是对正式方案

- [medical-record-skill-platformization-plan-2026-04-04.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/medical-record-skill-platformization-plan-2026-04-04.md)

的执行拆解版。

目标不是重复方案，而是把方案拆成：

- `Milestone（里程碑）`
- `PR（合并请求）`
- 依赖顺序
- 主要文件
- 验收项
- 风险提示

便于：

1. 开始实际开发
2. 分批评审
3. 避免范围膨胀
4. 保证前后端同步推进
5. 保证默认交付路径面向 `Doctor Mode（医生模式）`，而不是只面向技术创作

---

## 2. 执行总原则

1. 先做 `Milestone A（里程碑 A）`，确保出现一个“中途被打断也有独立价值”的最小可发布单元
2. 任何新增后端能力，必须同步给出最小前端入口或最小只读展示
3. 不在执行中破坏旧版病历类 `skill（技能）`
4. 任何会影响版本保存的新增字段，都必须先解决 `carry-forward（缺字段继承）`
5. `Phase（阶段）` 之间避免“后做的 `UI（界面）` 反向依赖前做的后端”这种顺序倒置
6. 病历类 `skill（技能）` 的默认创建入口必须优先服务 `Doctor Mode（医生模式）`；底层 `JSON（结构文本）` 与结构化技术对象只作为 `Authoring Mode（创作模式）` 的高级能力出现

---

## 3. 里程碑切分

### 3.1 `Milestone A（里程碑 A）`

范围：

- `Phase 1（阶段一）`
- `Phase 2（阶段二）`
- `Phase 4a（阶段四A）`

发布目标：

1. 新平台病历类 `skill（技能）` 已能保存：
   - `section_schema（文书切分方案）`
   - `facts_contract（事实契约）`
   - `report_template（报告模板）`
2. case workflow（病例工作流）能跑新的 `section engine（文书切分引擎）`
3. 前端已存在最小可用的病历类工作台入口，且默认展示 `Doctor Mode（医生模式）`
4. `Doctor Mode（医生模式）` 在本里程碑内是“业务语言 + 手动高层配置”的中间态，不以 `LLM（大模型）` 自动草稿生成为放行前提
5. 即使项目暂停，系统也不会停留在“后端有能力、前端完全不可用”的状态

### 3.2 `Milestone B（里程碑 B）`

范围：

- `Phase 3（阶段三）`
- `Phase 4b（阶段四B）`
- `Phase 4c（阶段四C）`
- `Phase 5（阶段五）`
- `Phase 6（阶段六）`

发布目标：

1. 病历类 `skill（技能）` 具备完整 authoring（创作）体验
2. `extension_facts（扩展事实）` 跑通首批方向
3. 运行页与结果页能完整展示平台底座上下文
4. 医生可通过“少量点选 + 自然语言说明”生成可运行草稿
5. 首批示范技能完成并行验证
6. `Doctor Mode（医生模式）` 从“手动高层配置”升级为“自助草稿生成”目标态

---

## 4. `Milestone A（里程碑 A）` 执行拆解

## PR-A1：版本真源与保存兼容打底

### 目标

把新对象真正落到 `skill_versions（技能版本表）`，并解决旧编辑器保存不丢字段。

### 主要改动

后端：

- `backend/app/schemas/skills.py`
- `backend/app/services/skill_service.py`
- `backend/app/graph/nodes/load_skill_version.py`
- `backend/app/services/skill_config_service.py`

前端：

- `frontend/src/lib/api.ts`
- `frontend/src/components/skill-editor/types.ts`
- `frontend/src/components/skill-editor/useSkillEditorState.ts`
- `frontend/src/components/skill-editor/SkillEditorPage.tsx`

数据库：

- 给 `skill_versions（技能版本表）` 增加：
  - `section_schema_json`
  - `facts_contract_json`
  - `report_template_json`
  - `authoring_meta_json`

### 必做点

1. `create_skill_version（创建技能版本）` 实现 `carry-forward（缺字段继承）`
2. `load_skill_version（加载技能版本）` 扩展 `SELECT（查询）`，把新字段带入 `GraphState（图状态）`
3. 现有编辑器状态层直接引入独立 draft（草稿）字段：
   - `section_schema（文书切分方案）`
   - `facts_contract（事实契约）`
   - `report_template（报告模板）`
   - `authoring_meta（创作元信息）`
4. hydration（回填）与 payload merge（载荷合并）在 `PR-A1（合并请求 A1）` 一次做对，不走“先 passthrough（透传）后返工”的路线
5. 即使当前 UI（界面）只显示最小摘要，也必须保证旧编辑器保存时不把新字段冲掉

### 验收

1. 新建版本时可保存新字段
2. 不传新字段时可从上一版本继承
3. `load_skill_version（加载技能版本）` 能在状态中读到新字段
4. 旧编辑器保存无关改动时，新字段不会丢失
5. 旧版 `skill（技能）` 继续可运行

### 风险提示

- `undefined（缺失）` 与 `{}`（空对象）语义必须用测试锁住

---

## PR-A2a：`section engine（文书切分引擎）` 核心平台化

### 目标

先把旧版 `scan_structure.py（文书切分脚本）` 的核心切分算法抽成平台公共服务，并先用一个基础 preset（预设）跑通。

### 主要改动

后端：

- 新增 `backend/app/services/document_section_service.py`
- 新增 `backend/app/chart_platform/presets/sections/*.json`
- `storage/skill-templates/bingli-zhikong-new/scripts/scan_structure.py` 作为对照来源，不在本 PR（合并请求）里移除

### 必做点

1. 把 `SECTION_DEFS（文书定义）` 改为由 `section_schema（文书切分方案）` / preset（预设）驱动
2. 把 sandbox（沙箱）文件系统 I/O（输入输出）改成纯函数输入/输出，不再依赖：
   - `/work`
   - `sys.argv`
   - 本地 `checklists/（检查表目录）`
3. 先只支持一个基础 preset（预设）：
   - `inpatient_cn_base_v1（住院病历中文基础版）`
4. 保留旧版核心行为：
   - 正则 / 关键词匹配
   - 50 字符去重窗口
   - 短 section（短文书）合并
   - 多实例文书处理
   - batch（批次）分组基础语义

### 验收

1. 用基础 preset（预设）可生成稳定的 section（文书）结果
2. 核心 service（服务）输出不依赖 sandbox（沙箱）文件路径
3. 至少 2 份标准病历样本的核心切分结果，与旧版 `scan_structure.py（文书切分脚本）` 做对照通过
4. 旧版 `bingli-zhikong-new（病历质控 new）` 不受影响

### 风险提示

- 这是 `Milestone A（里程碑 A）` 中代码量级最大的单项重构，不要按普通小 PR（合并请求）排期

---

## PR-A2b：缓存、workflow（工作流）集成与对照测试

### 目标

把 `PR-A2a（合并请求 A2a）` 的核心引擎接入 case workflow（病例工作流），并把缓存与旧版对照测试补齐。

### 主要改动

后端：

- 新增 `backend/app/graph/nodes/build_document_sections.py`
- `backend/app/graph/workflow.py`
- `backend/app/services/document_section_service.py`

数据库：

- 新增 `case_document_sections（文书切分缓存表）`

测试：

- section engine（文书切分引擎）与旧版 `scan_structure.py（文书切分脚本）` 的对照样例测试

### 必做点

1. section（文书）缓存键：
   - `case_id + case_version + section_schema_hash`
2. 缓存状态机：
   - `pending（处理中）`
   - `ready（可复用）`
   - `failed（失败）`
3. 只复用 `ready（可复用）`
4. 在 case workflow（病例工作流）中接入 `build_document_sections（构建文书分段）` 节点
5. 用至少 2 份标准病历样本，验证新引擎与旧版 `scan_structure.py（文书切分脚本）` 的分段结果对齐

### 验收

1. 相同病例 + 相同 schema（方案）命中缓存
2. schema（方案）变化可得到不同 section（文书）结果
3. run（运行）失败不会误复用坏缓存
4. 对照测试能覆盖：
   - 关键词匹配
   - 去重窗口
   - 多实例文书
   - 短 section（短文书）处理
5. 旧版 `bingli-zhikong-new（病历质控 new）` 不受影响

---

## PR-A3：`Phase 2（阶段二）` 最小前端承接

### 目标

不给工作台增加依赖，先在现有编辑器中开放最小的 `section_schema（文书切分方案）` 入口。

### 主要改动

前端：

- `frontend/src/components/skill-editor/SkillEditorPage.tsx`
- `frontend/src/components/skill-editor/useSkillEditorState.ts`
- 可能新增一个简单：
  - `SectionSchemaJsonPanel.tsx（文书切分 JSON 面板）`

### 必做点

1. 可读取当前版本的 `section_schema（文书切分方案）`
2. 可最小编辑并保存
3. 明确标注这是临时入口，完整可视化在工作台中提供

### 验收

1. 用户无需工作台也能完成 `section_schema（文书切分方案）` 最小编辑
2. 后端新能力不是黑盒

---

## PR-A4：病历类工作台 `4a（阶段四A）`

### 目标

做出可进入、可编辑、可校验、可发布的最小工作台闭环。

### 主要改动

前端：

- `frontend/src/app/(admin)/skill-studio/chart/page.tsx`
- `frontend/src/app/(admin)/skill-studio/chart/[skillId]/page.tsx`
- `frontend/src/components/chart-skill/ChartSkillWorkbench.tsx`
- `frontend/src/components/chart-skill/IntentPanel.tsx`
- `frontend/src/components/chart-skill/CaseReadingPanel.tsx`
- `frontend/src/components/chart-skill/ValidationPanel.tsx`
- `frontend/src/components/chart-skill/DraftPipelineSidebar.tsx`

后端：

- 新增 `backend/app/api/v1/chart_studio.py`
- 可能新增 `backend/app/schemas/chart_studio.py`
- `GET /skill-studio/chart/presets`
- `GET /skill-studio/chart/{skill_id}/authoring`
- `PUT /skill-studio/chart/{skill_id}/authoring`
- `POST /skill-studio/chart/{skill_id}/validate`

### MVP（最小可用产品）边界

1. 只支持：
   - `Intent（意图）`
   - `CaseReading（病例读取）`
   - `Validation（验证）`
2. 默认进入 `Doctor Mode（医生模式）`，用户先看到业务语言摘要和高层配置
3. `Authoring Mode（创作模式）` 可作为高级入口存在，但不应成为默认首屏
4. 不做：
   - `LLM（大模型）` 草稿生成
   - 报告模板设计器
   - 完整事实扩展编辑器
   - 完整临床逻辑编辑器

Doctor Mode（医生模式）边界：

1. 本 PR（合并请求）交付的是“医生可理解、但仍需手动完成高层配置”的中间态
2. 真正“少量点选 + 自然语言说明 -> 自动生成可运行草稿”的目标，放在 `PR-B3（合并请求 B3）`
3. 在此之前，不把该工作台对外表述为“医生已可完全自助创建技能”

### 验收

1. 病历类 `skill（技能）` 可以通过工作台创建与发布
2. 默认首屏以 `Doctor Mode（医生模式）` 展示任务目标、重点文书、当前缺口与发布阻断
3. `CaseReadingPanel（病例读取面板）` 必须先交付医生模式下的文书卡片视图：
   - 重点文书
   - 必需文书
   - 当前缺失文书
   - 是否多实例
4. `CaseReadingPanel（病例读取面板）` 的结构化 / 技术细节编辑只能作为高级展开，不得成为首屏默认形态
5. `Doctor Mode（医生模式）` 下，用户从进入工作台到得到“可发布草稿”所需的核心操作步骤不超过 5 步：
   - 选择任务类型
   - 选择或上传规则 / 资料
   - 描述目标与本地特色
   - 确认文书范围
   - 发布
6. 工作台右侧能显示发布阻断和摘要

---

## 5. `Milestone B（里程碑 B）` 执行拆解

## PR-B1：`facts pipeline（事实管线）` 与扩展事实框架

### 目标

把 `extension_facts（扩展事实）` 跑起来，但控制 V1（第一版）范围。

### 主要改动

后端：

- `backend/app/graph/nodes/build_extension_facts.py`
- `backend/app/chart_platform/presets/facts/*.json`
- `facts_contract（事实契约）` 校验器

前端：

- `frontend/src/components/skill-editor/SkillEditorPage.tsx`
- 可能新增：
  - `FactsContractJsonPanel.tsx（事实契约 JSON 面板）`

### V1（第一版）范围建议

首批只保证真正有示范技能需求的扩展包，不把所有包一次做满。

建议优先：

1. `document_structure_facts（文书结构事实）`
2. `medication_context_facts（用药上下文事实）`
3. `gastro_facts（消化领域事实）`
4. `neurology_facts（神经领域事实）`

可以后置：

- `infection_facts（感染领域事实）`
- `discharge_facts（出院领域事实）`

### 验收

1. `semantic_roles（语义角色）` 到 `extension_facts（扩展事实）` 的消费路径跑通
2. 不会因一个 section（文书）多 role（角色）重复抽取
3. 至少支撑 `PPI（质子泵抑制剂）` 与神经内科两个方向
4. 在现有编辑器中可最小查看 / 编辑 `facts_contract（事实契约）`，后端新能力不是黑盒

### 风险提示

- `extractor_mode（抽取模式）` 的数量必须控住，优先做最少可用实现

---

## PR-B2：工作台 `4b（阶段四B）`

### 目标

补齐事实层和临床逻辑层编辑能力。

### 主要改动

前端：

- `InputAssetsPanel.tsx（输入资产面板）`
- `FactBuildingPanel.tsx（事实构建面板）`
- `ClinicalLogicPanel.tsx（临床逻辑面板）`
- `ReasoningPolicyPanel.tsx（判定策略面板）`

后端：

- authoring（创作数据）接口补：
  - `facts_contract（事实契约）`
  - `rule_binding（规则绑定）`
  - `local_policy_notes（本地策略说明）`

### 验收

1. 可编辑 facts extensions（事实扩展包）
2. 可绑定规则与本地策略说明
3. `Doctor Mode（医生模式）` 下，这些能力以“系统会自动抽哪些信息 / 采用哪些规则方向 / 本地特色说明”的业务语言呈现
4. 右侧摘要能反映这些配置

---

## PR-B3：工作台 `4c（阶段四C）`

### 目标

补齐自动草稿生成和报告设计。

### 主要改动

后端：

- `POST /skill-studio/chart/draft`

前端：

- `ReportDesignPanel.tsx（报告设计面板）`
- 草稿生成摘要卡

### 验收

1. 可从自然语言生成结构化草稿建议
2. 生成结果有来源标识
3. 报告模板可视化配置与预览可用
4. `Doctor Mode（医生模式）` 达到目标体验：用户通过少量点选 + 自然语言说明，可得到一条可运行草稿，而不需要理解 `section_schema（文书切分方案）` / `facts_contract（事实契约）`

---

## PR-B4：运行页与结果页

### 目标

把后端病历底座能力完整暴露给用户。

### 主要改动

前端：

- `frontend/src/lib/api.ts`
- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`

后端：

- `backend/app/api/v1/skill_runs.py`
- `backend/app/api/v1/reviews.py`
- `backend/app/services/skill_run_router_service.py`

新增 / 扩展字段：

- skill run detail（技能运行详情）补：
  - `section_schema_summary（文书切分摘要）`
  - `facts_contract_summary（事实契约摘要）`
  - `document_sections_summary（文书分段摘要）`
  - `derived_views_summary（派生视图摘要）`
  - `resolved_rule_collections（已解析规则集）`
  - `execution_context_json（执行上下文 JSON）`
- `ReviewDetail（评审详情）` 补：
  - `patient_facts_summary（患者事实摘要）`
  - `clinical_facts_summary（临床事实摘要）`
  - `extension_facts_summary（扩展事实摘要）`
  - `document_sections_summary（文书分段摘要）`
  - `report_preview（报告预览）`

### 验收

1. 运行页能展示：
   - `section_schema_summary（文书切分摘要）`
   - `facts_contract_summary（事实契约摘要）`
   - `derived_views（派生视图）`
   - `resolved_rule_collections（已解析规则集）`
2. 结果页能展示：
   - facts（事实）摘要
   - sections（文书）摘要
   - findings（结论）
   - report（报告）预览
3. 旧版技能仍能兼容显示

---

## PR-B5：首批示范技能构建与对照

### 目标

用真实技能验证平台能力，而不是只做空架子。

### 首批示范

1. `病历质控（平台版 V2）`
2. `神经内科用药风险评估（平台版 V1）`
3. `PPI（质子泵抑制剂）用药分析（平台版 V1）`

### 验收

1. 三条示范技能都能通过前端完整创建、编辑、运行、查看
2. 病历质控新版与旧版可并行对照
3. 至少两条示范技能达到内部试用标准

---

## 6. 推荐分支 / PR（合并请求）顺序

建议顺序：

1. `PR-A1`
2. `PR-A2a`
3. `PR-A2b`
4. `PR-A3`
5. `PR-A4`
6. `PR-B1`
7. `PR-B2`
8. `PR-B3`
9. `PR-B4`
10. `PR-B5`

原因：

1. 先稳住真源与版本兼容
2. 再抽最昂贵的 `section engine（文书切分引擎）`
3. 再补最小可用前端入口
4. 再逐层加事实、逻辑、草稿生成和结果展示

---

## 7. 每个里程碑的放行条件

### `Milestone A（里程碑 A）` 放行条件

1. 旧版 `skill（技能）` 可运行
2. 平台版病历技能可保存 `section_schema（文书切分方案）`
3. section（文书）引擎在 case workflow（病例工作流）中可运行
4. 至少 2 份标准病历样本上，新 `section engine（文书切分引擎）` 与旧版 `scan_structure.py（文书切分脚本）` 的分段结果核对通过
5. 有最小前端工作台入口，且默认首屏为 `Doctor Mode（医生模式）`
6. `Doctor Mode（医生模式）` 的核心交互步骤控制在 5 步内，但此时仍允许手动确认高层配置
7. `carry-forward（缺字段继承）` 已被单测锁住

### `Milestone B（里程碑 B）` 放行条件

1. facts（事实）扩展框架支撑首批示范技能
2. 工作台具备完整 authoring（创作）体验
3. 运行页与结果页具备完整可视化
4. 医生可通过 `Doctor Mode（医生模式）` 在不理解底层技术对象的前提下创建可运行草稿
5. 首批示范技能完成对照验证

---

## 8. 建议给执行者的提醒

1. 不要一开始就实现所有 `facts extension pack（事实扩展包）`
2. 不要让 `Phase 4a（阶段四A）` 继续膨胀
3. 不要在 `workflow.py（工作流）` 里硬塞 legacy（旧版）/ platform（平台版）分流
4. 不要让前端等到 `Milestone B（里程碑 B）` 才第一次看到后端新能力
5. 任何与旧版 `bingli-zhikong-new（病历质控 new）` 能力对齐有关的改动，都要带对照样例验证
6. `PR-A2a（合并请求 A2a）` 是 `Milestone A（里程碑 A）` 最大的技术风险点，排期时不要压成普通小 PR（合并请求）
7. 不要把现有 `PlatformAuthoringPanel（平台创作面板）` 直接当作医生默认界面；它最多是 `Authoring Mode（创作模式）` 的过渡承接
8. 在 `Phase 4a（阶段四A）` 完成前，不对非技术用户宣传“病历类技能已可自助创建”；若仍需暴露 `PlatformAuthoringPanel（平台创作面板）`，必须显式标注“高级技术配置”
