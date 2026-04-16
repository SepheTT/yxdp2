# 病历工作台引导式 Skill 创建模式设计（2026-04-17）

## 0. 结论先行

病历工作台应新增一种正式的 Skill 创建方式：

- **引导式创建（guided creation）**

它的核心不是让用户先理解底层技术模式，而是：

1. 系统先通过问答收集任务目标
2. 用户上传样例病历、规则文档、脚本、报告模板等材料
3. 系统自动分析材料类型、规则稳定性、输出形态、复杂度
4. 系统推荐最合适的执行模式
5. 系统继续追问缺失信息
6. 系统自动生成 Skill 草稿并做小样本试跑
7. 用试跑结果反向验证“当前模式是否适合”

一句话：

> 用户不该负责理解“该选哪个引擎”；病历工作台应该负责诊断、推荐、解释，并用试跑证明推荐是否成立。

---

## 1. 背景与问题

当前病历工作台创建 Skill 的主路径，仍然偏向：

- 手工配置 `sections / facts_contract / report_template / reasoning_units`
- 或直接围绕 `compiled_dsl + reasoning_schema` 建模

这带来 3 个问题：

### 1.1 用户知道业务，但不知道该选什么模式

真实用户更熟悉的是：

- 我想做病历形式质控
- 我有医院 checklist / 规范文档 / 样例病历 / 报告模板
- 我希望结果快、稳、可解释

而不是：

- `scripted_deterministic`
- `hybrid_deterministic_first`
- `llm_reasoning`

### 1.2 模式判断靠经验，缺少产品化诊断

当前要判断一个 Skill 应走：

- 脚本
- 规则
- 混合
- LLM

往往靠开发者或架构师经验，普通用户无法可靠判断。

### 1.3 没有把“材料驱动建 Skill”做成正式能力

医疗场景里，真实的创建输入通常不是 prompt，而是：

- 样例病历
- 规则 Excel / Word / PDF
- 历史审核报告
- 本院已有 Python 脚本
- section 切分规范
- 字段模板

平台当前对这些材料的吸收能力不够结构化。

---

## 2. 目标

本方案目标：

1. 把“问答 + 上传材料 + 自动推荐 + 试跑验证”做成病历工作台正式创建入口
2. 降低用户理解底层运行模式的门槛
3. 让系统自动推荐：
   - `scripted_deterministic`
   - `declarative_rule`
   - `hybrid_deterministic_first`
   - `llm_reasoning`
4. 让模式推荐具备可解释性
5. 让 Skill 创建结果直接落成可运行草稿，而不是停留在建议层
6. 保留现有手动创建与导入创建路径，不破坏现有能力

---

## 3. 非目标

本方案不直接解决：

1. 立即重构全部病历工作台 runtime
2. 一次性替换现有 Chart Studio / Skill Editor 全部交互
3. 自动把所有历史 Skill 迁移到新模式
4. 让系统完全零人工创建 Skill

本方案的目标是：

- **先把“引导式创建”做成一条正式入口**
- **让模式选择从“手工猜测”变成“系统诊断 + 用户确认”**

---

## 4. 产品定位

病历工作台未来应同时支持 3 条创建路径：

### 4.1 手动创建

适合：

- 已熟悉平台字段与运行模式的高级用户
- 需要精细控制 sections / facts / rules / schema 的用户

### 4.2 导入创建

适合：

- 已有 bundle / 旧脚本 / 旧模板 / 外部仓库资产
- 希望尽量复用既有产物的用户

### 4.3 引导式创建

适合：

- 大多数医院真实业务人员
- 医务科 / 质控办 / 药师 / 医生
- 知道业务问题，但不熟悉平台技术模型的人

建议：

- **病历工作台默认主推引导式创建**
- 手动创建作为高级入口保留

---

## 5. 总体流程

引导式创建流程分 7 步：

1. 任务定界
2. 材料上传
3. 自动分析
4. 模式推荐
5. 追问补全
6. 生成草稿
7. 小样本试跑与适配评估

```mermaid
flowchart TD
    A["用户发起引导式创建"] --> B["任务定界问答"]
    B --> C["上传材料"]
    C --> D["系统自动分析"]
    D --> E["推荐执行模式"]
    E --> F["继续追问缺失信息"]
    F --> G["生成 Skill 草稿"]
    G --> H["小样本试跑"]
    H --> I["给出适配结论"]
    I --> J["用户确认并保存/发布"]
```

---

## 6. 第 1 步：任务定界问答

### 6.1 目标

先让系统理解：

- 用户想解决什么问题
- 输入是什么
- 输出是什么
- 速度与稳定性要求是什么

### 6.2 建议提问清单

建议分为 4 组问题。

#### A. 任务类型

1. 这是哪一类任务？
   - 病历形式质控
   - 规则核查
   - 跨文书一致性审核
   - 综合医学判断
2. 目标适用范围是什么？
   - 某个医院
   - 某个科室
   - 某类病种
   - 某个医生团队

#### B. 输入材料

1. 运行时主要输入是什么？
   - 上传病历 PDF
   - 已入库病例
   - 结构化表格
   - 外部规则文件
2. 输入是否稳定？
   - 文书结构基本稳定
   - 不同医院差异较大
   - 规则经常变化

#### C. 输出要求

1. 希望输出什么？
   - 问题清单
   - 结构化审核表
   - 审核报告
   - 修改建议
2. 哪种要求最重要？
   - 速度
   - 稳定性
   - 可解释性
   - 灵活性

#### D. 判断方式

1. 这些规则大多数能不能写成固定 checklist？
2. 是否已有历史脚本或规则引擎？
3. 是否存在大量必须依赖语义判断的问题？
4. 是否需要跨文书全局复核？

### 6.3 输出

这一步输出一个结构化 `creation_intake`：

```json
{
  "task_family": "chart_qc",
  "task_shape": "checklist_plus_cross_doc_review",
  "scope_hint": "hospital_private",
  "priority": ["speed", "stability", "explainability"],
  "input_shape": "case_pdf",
  "output_shape": "audit_report",
  "semantic_complexity": "medium"
}
```

---

## 7. 第 2 步：材料上传

### 7.1 支持的材料类型

用户可上传：

- 样例病历
- 规则文档（Word / PDF / Markdown）
- checklist / Excel 规则表
- 历史审核报告样例
- Python 脚本
- section 定义
- facts contract
- 报告模板
- 说明文档 / SOP

### 7.2 系统自动分类

上传后系统做一次材料识别，归类为：

- `sample_input_case`
- `rule_document`
- `checklist_table`
- `report_template`
- `script_bundle`
- `section_definition`
- `output_example`
- `reference_material`

### 7.3 输出

形成 `asset_inventory`：

```json
{
  "sample_input_case_count": 3,
  "rule_document_count": 2,
  "checklist_table_count": 1,
  "script_bundle_detected": true,
  "report_template_detected": true,
  "section_definition_detected": false
}
```

---

## 8. 第 3 步：自动分析

系统分析分为 4 个维度。

### 8.1 规则稳定性分析

判断规则是否：

- 固定
- 结构清晰
- 可枚举
- 可转换为 deterministic checks

### 8.2 脚本复用性分析

如果用户上传了脚本：

- 是否存在明确入口
- 是否有固定输入输出
- 是否可受控沙箱化
- 是否存在严重环境依赖

### 8.3 语义复杂度分析

判断是否存在大量：

- 语义开放判断
- 跨文书矛盾判断
- 难以规则化的复杂推理

### 8.4 输出契约分析

判断目标输出是否：

- 结构化表格
- findings 列表
- 审核报告
- 需要 evidence 追溯

### 8.5 分析结果结构

```json
{
  "deterministic_coverage_estimate": 0.78,
  "llm_needed_ratio_estimate": 0.22,
  "script_reusability": "high",
  "cross_document_reasoning_need": "medium",
  "expected_output_contract": "clinical_audit_report",
  "confidence": 0.86
}
```

---

## 9. 第 4 步：模式推荐

## 9.1 推荐目标

系统不是只给一个模式，而是给：

- 推荐模式
- 次选模式
- 推荐原因
- 风险提示

### 9.2 模式推荐规则

#### 推荐 `scripted_deterministic`

当满足以下多数条件：

- 已上传脚本或规则引擎
- 输入输出契约明确
- checklist / 规则占绝大多数
- 对速度和稳定性要求高
- 语义判断占比低

#### 推荐 `declarative_rule`

当满足以下多数条件：

- 规则量中等
- 规则结构清晰
- 可被 DSL / compiled rules 承载
- 无需复杂脚本

#### 推荐 `hybrid_deterministic_first`

当满足以下多数条件：

- 大多数问题可规则化
- 但存在少量跨文书或全局复核需求
- 希望兼顾速度与灵活性

#### 推荐 `llm_reasoning`

当满足以下多数条件：

- 大量开放性医学判断
- 规则难以穷举
- 需要复杂语义综合判断

### 9.3 推荐呈现方式

面向用户的展示不应先暴露技术名，而应用业务语言：

- **固定规则型**
  - 底层对应：`scripted_deterministic`
- **规则 + 智能复核**
  - 底层对应：`hybrid_deterministic_first`
- **复杂语义判断型**
  - 底层对应：`llm_reasoning`

示例：

> 推荐：规则 + 智能复核  
> 原因：你提供了 checklist、样例报告和固定规则文档，绝大多数问题可确定性判断；同时你要求做少量跨文书一致性复核，因此不建议使用纯脚本模式，也不建议直接走全量 LLM 推理。

---

## 10. 第 5 步：追问补全

模式推荐后，系统不立即创建，而是继续追问缺失信息。

### 10.1 常见缺口

- 有脚本但没有输入输出说明
- 有规则文档但没有目标报告样例
- 有样例病历但没有 section 定义
- 有 checklist 但缺字段映射

### 10.2 追问原则

只追问对生成 Skill 草稿有决定性影响的问题，例如：

- 这个脚本吃整份病历还是切分后的文书？
- 输出是一组 findings 还是完整报告？
- 哪些规则必须确定性判断？
- 哪些问题允许交给智能复核？
- 失败时最不能接受的是漏报还是误报？

### 10.3 输出

形成 `creation_requirements_resolved`。

---

## 11. 第 6 步：自动生成 Skill 草稿

系统应自动生成的不是 prompt，而是一整套 Skill 初稿：

- `skill_scope`
- `capability_type`
- `execution_mode`
- `runtime_adapter`
- `entry_shell_policy`
- resource binding 方案
- section schema
- facts contract
- report template
- reasoning schema 或 script bundle 配置
- 试跑样例集

### 11.1 不同模式的生成策略

#### `scripted_deterministic`

生成内容：

- script entry 配置
- I/O contract
- resource bundle
- 审核报告输出 schema

#### `hybrid_deterministic_first`

生成内容：

- deterministic checks
- unresolved 升级到 LLM 的规则
- reasoning schema
- deterministic hint policy

#### `llm_reasoning`

生成内容：

- reasoning schema
- global review units
- evidence runtime config

---

## 12. 第 7 步：小样本试跑与适配评估

## 12.1 为什么必须试跑

模式是否合适，不应仅靠静态分析判断，而要靠运行结果验证。

### 12.2 建议试跑样本

- 1-3 份代表性病历
- 至少 1 份“正常样本”
- 至少 1 份“有典型问题的样本”

### 12.3 评估指标

系统输出以下指标：

1. 平均耗时
2. timeout / parse failure 次数
3. deterministic 覆盖率
4. LLM 升级比例
5. evidence 覆盖率
6. 输出稳定性

### 12.4 模式适配结论

试跑后给出结论：

- 当前模式适合
- 当前模式偏重
- 当前模式偏轻

示例：

> 当前模式偏重。  
> 原因：deterministic 覆盖率已达 84%，但仍有 68% 的规则进入 LLM，平均耗时过长。建议切换到 `scripted_deterministic` 或进一步收缩为 `hybrid_deterministic_first`。

---

## 13. 与现有创建方式的关系

### 13.1 不替换现有入口

引导式创建不替代：

- 手动创建
- 导入创建

而是新增一条更适合医疗用户的主入口。

### 13.2 与执行模式设计方案的关系

本方案依赖：

- `execution_mode` 成为 version 级正式字段
- 详见：
  - `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/medical-skill-execution-mode-design-2026-04-16.md`

引导式创建负责：

- 收集问题
- 推荐模式
- 生成草稿

执行模式设计负责：

- 定义模式
- 定义 runtime 分流
- 定义平台治理边界

---

## 14. UI 方案

### 14.1 入口设计

在病历工作台创建页新增 3 个入口：

1. 手动创建
2. 导入创建
3. 引导式创建（推荐）

### 14.2 引导式创建页面结构

建议采用 wizard：

1. 任务目标
2. 上传材料
3. 系统分析
4. 推荐模式
5. 补充问题
6. Skill 草稿预览
7. 试跑结果
8. 保存 / 发布

### 14.3 推荐模式卡片

每张卡片显示：

- 业务名称
- 推荐指数
- 适用理由
- 风险提示

例如：

- 固定规则型
- 规则 + 智能复核
- 复杂语义判断型

用户可以改，但系统要保留推荐说明。

---

## 15. 后端能力设计

建议新增一个“创建诊断”后端流程。

### 15.1 新增对象

- `creation_intake`
- `asset_inventory`
- `creation_analysis`
- `mode_recommendation`
- `draft_skill_blueprint`
- `sample_run_evaluation`

### 15.2 新增接口建议

1. `POST /api/v1/chart-studio/guided-create/sessions`
   - 创建引导会话

2. `POST /api/v1/chart-studio/guided-create/{session_id}/intake`
   - 保存问答结果

3. `POST /api/v1/chart-studio/guided-create/{session_id}/assets`
   - 上传并归类材料

4. `POST /api/v1/chart-studio/guided-create/{session_id}/analyze`
   - 执行自动分析与模式推荐

5. `POST /api/v1/chart-studio/guided-create/{session_id}/draft`
   - 生成 Skill 草稿

6. `POST /api/v1/chart-studio/guided-create/{session_id}/trial-run`
   - 用样例做试跑

7. `POST /api/v1/chart-studio/guided-create/{session_id}/commit`
   - 保存成正式 skill/version

---

## 16. chart QC 默认策略

对病历形式质控类任务，默认推荐顺序应为：

1. `scripted_deterministic`
2. `hybrid_deterministic_first`
3. `llm_reasoning`

除非系统明确判断：

- 没有稳定规则
- 没有脚本资产
- 语义复杂度非常高

否则不应默认推荐纯 `llm_reasoning`。

---

## 17. 兼容性与风险

### 17.1 兼容性

本方案对现有 Skill 不构成强制迁移要求。

现有 skill 可继续：

- 手动维护
- 按原运行模式执行

### 17.2 风险

1. 推荐错误导致用户过度信任系统
2. 材料自动分类不准确
3. 上传脚本解析失败或依赖复杂
4. 试跑样本不足导致判断失真

### 17.3 风险缓解

1. 推荐结果必须解释原因
2. 允许用户手动改模式
3. 必须附带小样本试跑
4. 结果必须显示置信度和风险提示

---

## 18. 实施分期

### Phase 1：产品原型

- 增加引导式创建入口
- 完成问答 + 上传 + 推荐模式展示
- 暂不自动生成完整 Skill，仅输出推荐与分析结果

### Phase 2：草稿生成

- 自动生成 Skill 草稿
- 能落成 draft version

### Phase 3：试跑闭环

- 加入样例试跑
- 给出模式适配结论

### Phase 4：生产级收口

- 与 `execution_mode` 正式字段打通
- 与 case runtime 分流打通
- 对 chart QC 做默认推荐策略上线

---

## 19. 最终建议

病历工作台不应继续把 Skill 创建理解成“让用户配字段 / 写 units / 猜模式”。

更合理的产品方向是：

- 让用户描述任务
- 让用户上传真实材料
- 由系统做诊断、推荐、解释
- 最后自动生成 Skill 初稿并试跑验证

一句话总结：

> 病历工作台未来最重要的 Skill 创建能力，不是“更多配置项”，而是“更少技术负担的引导式建模”。
