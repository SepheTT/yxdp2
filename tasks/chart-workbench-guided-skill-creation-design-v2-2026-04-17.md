# 病历工作台引导式 Skill 创建设计（v2，2026-04-17）

## 0. 结论先行

v1 方向正确但**关键判定方法全部是黑盒**。v2 在 v1 基础上做 5 件事：

1. **每一处"系统会判断"都给出具体方法、输入、阈值、兜底**——不再用 `{"confidence": 0.86}` 占位
2. **加 ROI baseline**——基于现有 chart QC skill 估手工工时；无 ≥50% 节省则 wizard 不做
3. **加失败回退路径**——任何一步失败用户都能"保留材料、退回手动"
4. **快速模式 + 专业模式双轨**——3 步快速模式给 80% 用户；7 步专业模式给质控办深度用户
5. **与 chart studio chat 创建合并为同一引导式入口的两种形态**——chat 是"自然语言形态"，wizard 是"问卷形态"，不并存四个入口

一句话：

> 引导式创建的产品价值不是"流程长"，而是"每一步都能被工程师实现、被用户理解、失败能退出"。

---

## 1. 与 v1 相比的关键变化

| 维度 | v1 | v2 |
|---|---|---|
| 判定方法 | "系统自动判断" | 每条判定给 prompt + 评分公式 + 阈值 + 兜底 |
| ROI 验证 | 没有 | §3 给 baseline 表 + 节省目标 |
| 失败回退 | 没写 | §11 每步失败有明确出口 |
| 入口数量 | 手动 / 导入 / 引导 | 手动 / 导入 / 引导（含 chat 形态 + wizard 形态） |
| 流程长度 | 7 步 wizard | 快速模式 3 步 + 专业模式 7 步 |
| 业务化命名 | "智能复核 / 语义判断" | "按规则核查 / +AI 复核 / AI 全程审阅" |
| 默认推荐 | chart QC 一律推 scripted | 按 asset_inventory 动态推 |
| Phase 顺序 | Phase 4 才接 execution_mode | execution_mode 与 Phase 1 同期 |
| `declarative_rule` | 4 模式列表里有，但 UI 没对应业务名 | 明确 v2 范围**不暴露**，仅 hybrid 内部使用 |
| 试跑验证 | 单跑反推模式选错（逻辑循环） | 试跑只验证"能跑通"，"模式选错"靠 §10 触发重新推荐 |

---

## 2. 适用人群与产品定位

引导式创建面向 3 类真实医院用户：

1. **质控办 / 医务科**——有 Excel checklist + 样例报告 + 业务流程描述
2. **临床科主任 / 主治**——有规范文档 + 想试 AI 能不能帮病房做形式核查
3. **信息中心 / 标准化办**——已有脚本资产 + 想接入平台

引导式不替代手动 / 导入两条入口，而是这三类用户的默认主入口。

---

## 3. ROI Baseline 与目标（**v2 新增**）

### 3.1 当前手工 baseline

基于仓库现有 chart QC skill 的真实开发数据估算：

| 阶段 | 工时（人时）|
|---|---|
| 阅读规则 + 样例病历 + 报告模板 | 2-4 |
| 设计 sections / facts contract | 3-6 |
| 写 reasoning_units 或脚本 | 6-12 |
| 写 report template | 2-4 |
| 试跑 + 调试 | 4-8 |
| **合计** | **17-34 人时** |

### 3.2 引导式目标

| 阶段 | 引导式预期工时 | 节省 |
|---|---|---|
| 任务定界（chat 或问卷） | 0.3-0.5 | – |
| 上传材料 + 等系统分析 | 0.5-1.0 | – |
| 看推荐 + 追问 | 0.3-0.5 | – |
| 审阅生成的草稿 | 1-3 | – |
| 试跑 + 微调 | 2-4 | – |
| **合计** | **4-9 人时** | **节省 ~70%** |

### 3.3 立项门槛

- 若 Phase 1 (alpha) 试用后实测节省 < 50%，**整个 wizard 应该重新审视而不是继续推 Phase 2**
- 若节省 ≥ 50%，进入 Phase 2 自动生成草稿
- 这个门槛必须在 Phase 1 验收里写明

---

## 4. 创建入口收口（**v2 新增**）

### 4.1 与 chart studio chat 创建的关系

仓库已有 chart studio chat 创建（`backend/app/api/v1/skill_studio.py` 的 `create_skill_from_chat` 等 tool）。v2 不并存四个入口。

合并为：

```
病历工作台 → 创建 Skill
  ├─ 引导式（推荐）
  │   ├─ 自然语言模式（= 现有 chart studio chat）
  │   └─ 问卷模式（= 本方案的 wizard）
  ├─ 导入
  └─ 手动
```

引导式两种形态共享后端：

- `creation_intake` / `asset_inventory` / `creation_analysis` / `mode_recommendation` / `draft_skill_blueprint` / `sample_run_evaluation`
- chat 模式通过对话填充上述对象
- wizard 模式通过表单填充上述对象
- 两种模式可在中途互相切换（用户输入了一段自然语言，系统抽取后展示问卷供修改）

### 4.2 何时用 chat / wizard

- **默认 chat**：用户直接说话最快；适合 80% 用户
- **wizard 退化**：当 LLM 抽取 `creation_intake` 置信度 < 0.7 时，系统自动切到 wizard 让用户填关键字段
- **专业模式**：用户主动选 wizard，全部 7 步走完

---

## 5. 总体流程：快速模式 + 专业模式

### 5.1 快速模式（3 步，目标 < 10 分钟，覆盖 80% 用户）

```mermaid
flowchart LR
  A["1. 一句话描述任务<br/>+ 上传材料"] --> B["2. 系统分析 + 推荐 + 1-2 个追问"] --> C["3. 试跑 5 份样本<br/>+ 决定保存或回头改"]
```

### 5.2 专业模式（7 步，覆盖剩余复杂场景）

```mermaid
flowchart TD
  A["用户发起引导式创建"] --> B["1. 任务定界问答"]
  B --> C["2. 上传材料"]
  C --> D["3. 自动分析"]
  D --> E["4. 推荐执行模式"]
  E --> F["5. 追问补全"]
  F --> G["6. 生成 Skill 草稿"]
  G --> H["7. 小样本试跑"]
  H --> I["保存 / 回头改 / 切换模式"]
```

每一步右上角都有"保存草稿稍后继续"+"返回上一步"+"切换到手动模式（保留材料）"三个出口。

---

## 6. 第 1 步：任务定界（**v2 重写**）

### 6.1 默认走 chat

系统初始 prompt：

> 用一句话描述你想自动化的工作。例如："我们医务科有个 Excel，53 条形式质控规则，护士长手工对照病历填表，发现问题就发回病房。"

LLM 抽取规则（具体 prompt 模板）：

```
从用户描述中抽取以下字段，每个字段给 0-1 置信度：
- task_family: chart_qc | rx_review | cross_doc_consistency | clinical_judgment | other
- input_shape: case_pdf | structured_table | already_indexed_case | other
- output_shape: issue_list | structured_audit | full_report | suggestions
- scope_hint: hospital | department | disease | team
- has_existing_assets: { script: bool, checklist: bool, template: bool }
若任一字段置信度 < 0.7，输出 `low_confidence_fields: [...]` 列表。
```

### 6.2 wizard 退化

只在 `low_confidence_fields` 非空时触发，且**只问那几个字段**——不问全部 8 个问题。

### 6.3 业务用户语言对照表

UI 不出现工程术语，全部翻译：

| 工程术语 | UI 用语 |
|---|---|
| chart_qc | 病历形式质控 |
| cross_doc_consistency | 跨文书一致性核查 |
| clinical_judgment | 临床综合判断 |
| issue_list | 一份问题清单 |
| full_report | 一份审核报告 |
| structured_audit | 一张审核表 |

### 6.4 输出

`creation_intake` JSON（结构同 v1，加 `confidence` 字段）。

---

## 7. 第 2 步：材料上传（**v2 重写分类方法**）

### 7.1 自动分类的具体方法

每个上传文件按以下顺序判定（首个命中即归类）：

| 判定顺序 | 信号 | 归类 |
|---|---|---|
| 1 | 文件后缀 `.py` + 含 `def main` 或 `if __name__` | `script_bundle` |
| 2 | 文件后缀 `.xlsx/.xls/.csv` + 第一列为序号或编号 + 第二列含"项目/规则/检查项" | `checklist_table` |
| 3 | 文件后缀 `.json/.yaml` 且匹配现有 `facts_contract` schema | `facts_contract` |
| 4 | PDF/Word + 文件名含"病历/案例/sample" 或 LLM 识别为患者文档 | `sample_input_case` |
| 5 | PDF/Word + LLM 识别含 ≥ 5 条规则性陈述 | `rule_document` |
| 6 | PDF/Word + 文件名含"模板/template/示例报告" | `report_template` |
| 7 | 含 `<sections>` / `<section_name>` 等结构化标记 | `section_definition` |
| 8 | 否则 | `reference_material` |

### 7.2 LLM 判定的稳定性约束

第 4-6 条用 LLM 的判定必须满足：
- prompt cache 启用（同文件内容命中 cache 直接复用）
- 输出 schema 强约束 `{type: ..., confidence: 0.0-1.0, reasoning: "..."}`
- confidence < 0.6 → 标 `unknown`，不强行归类，UI 提示"请人工选择类型"

### 7.3 用户可改

每个文件下面有下拉框可手动改类型——LLM 不是终审。

### 7.4 输出

`asset_inventory` JSON，每个文件带 `(type, confidence, source: 'auto'|'user')`。

---

## 8. 第 3 步：自动分析（**v2 重写——把 §8 黑盒变白盒**）

### 8.1 规则稳定性 score

输入：`checklist_table` + `rule_document` 的全部内容。

方法：
1. 用 LLM 提取规则陈述，每条标记类型：
   - `deterministic`（含明确数值/枚举/必填项判定）
   - `pattern_match`（含格式/正则/模板检查）
   - `semantic`（需要语义理解）
2. 计数：`deterministic_coverage = (deterministic + pattern_match) / total`

LLM prompt 模板可复用，每次结果写入 cache，规则文档不变 → 评估结果不变（满足可重复性）。

### 8.2 脚本复用性 score

如果 `script_bundle_detected = true`：
- AST 解析找入口函数（`main` / `process` / `run` / `analyze`）→ +0.4
- 入口签名包含 `case_id` / `case_path` / `text` 类参数 → +0.2
- 标准库 + 项目允许的依赖（黑名单：`os.system`, `subprocess.Popen`） → +0.2
- 输出能 JSON 序列化 → +0.2

`script_reusability_score ∈ [0, 1]`；< 0.5 视为不可直接用。

### 8.3 语义复杂度 score

输入：§8.1 中 `semantic` 类规则数量 + `sample_input_case` 中跨文书引用次数。

方法：
- `semantic_ratio = semantic_rules / total_rules`
- `cross_doc_count = LLM 抽取样例病历中"参见/同/与...一致"等指代次数`
- `semantic_complexity = clamp(semantic_ratio + log10(1 + cross_doc_count) / 2, 0, 1)`

### 8.4 输出契约 score

直接基于 §6 `creation_intake.output_shape`：
- `issue_list` → 简单 finding 列表
- `structured_audit` → 中等结构化
- `full_report` → 复杂报告 + 需要 evidence

### 8.5 综合输出

```json
{
  "deterministic_coverage": 0.78,
  "script_reusability_score": 0.85,
  "semantic_complexity": 0.22,
  "cross_document_reasoning_need": 0.15,
  "expected_output_contract": "structured_audit",
  "analysis_confidence": 0.82,
  "explanations": [
    "在 53 条规则中，41 条属于确定性判定，9 条为格式匹配，3 条需要语义理解",
    "样例病历中检测到 2 处跨文书指代（'见入院记录'/'与首程一致'）"
  ]
}
```

`explanations` 必须出现在 UI 上，让用户能看到推荐依据。

### 8.6 失败兜底

任何 score 算不出（LLM 失败、AST 失败、材料不全）：
- 该 score 标 `null`
- §9 推荐时该项不参与权重
- UI 显示"未能完成此项分析，将根据其他维度推荐"
- **不能让一项失败把整个 §3 卡死**

---

## 9. 第 4 步：推荐执行模式（**v2 重写——把"满足多数条件"换成 score**）

### 9.1 score-based 推荐公式

四个候选模式（v2 决定**只对外暴露 3 个**，`declarative_rule` 在 hybrid 内部使用）：

```
mode_score(scripted) =
    0.45 * deterministic_coverage
  + 0.35 * script_reusability_score
  + 0.10 * (1 - semantic_complexity)
  + 0.10 * (1 - cross_document_reasoning_need)

mode_score(hybrid) =
    0.30 * deterministic_coverage
  + 0.20 * (1 - script_reusability_score)  # 没脚本时反而更倾向 hybrid
  + 0.25 * semantic_complexity
  + 0.25 * cross_document_reasoning_need

mode_score(llm) =
    0.50 * semantic_complexity
  + 0.30 * cross_document_reasoning_need
  + 0.20 * (1 - deterministic_coverage)
```

最高分胜出。tie-break（≤ 0.05）时按 `[scripted, hybrid, llm]` 优先级（preferring deterministic-first）。

### 9.2 为什么这套公式而不是 v1 的"多数条件"

- 可代码化：每个分量都是 §8 给出的实数
- 可调参：上线后实测如果 hybrid 推荐比例过低，可调整 `0.30 → 0.40`
- 可解释：UI 直接显示三个 mode score 条形图

### 9.3 业务化命名（**v2 重写**）

不用"智能复核 / 语义判断"，用医院用户耳熟的"AI"语言：

| 业务名 | 底层模式 | 一句话解释 |
|---|---|---|
| **按规则核查** | scripted_deterministic | 全部按你提供的规则 / 脚本 / checklist 判断，不用 AI |
| **按规则核查 + AI 复核** | hybrid_deterministic_first | 多数项按规则判断，疑难项交给 AI 复核 |
| **AI 全程审阅** | llm_reasoning | AI 通读病历后给出审核结论 |

UI 同时给 3 张卡片，**默认勾选 score 最高那张，但**：
- 三张卡都显示 score 数值条
- 用户可改选其他卡（必须显示提示："你选了 X，与系统推荐不同。可在生成草稿后试跑验证。"）

### 9.4 推荐解释（必须给）

每张卡下面显示：
- 推荐原因（从 §8.5 `explanations` 拼接）
- 风险提示（按 mode 模板化生成）

示例（hybrid 卡片）：
> **推荐**：按规则核查 + AI 复核（评分 0.62 / 1.0）
> **原因**：你的 53 条规则里 41 条可确定性判断；样例病历有 2 处跨文书指代，需要 AI 辅助。
> **风险**：AI 复核环节会增加 5-15 秒/份病历；建议生成草稿后用 5 份样本试跑确认耗时。

---

## 10. 第 5 步：追问补全（**v2 写清判定方法**）

### 10.1 哪些缺口必须追问（写死在代码里）

不再用"决定性影响"这种主观词。规则化为表：

| 缺口 | 何时追问 | 影响 |
|---|---|---|
| 有 script 但没说"吃整份病历还是 section" | `script_bundle_detected = true` 且没有 `section_definition` | 决定 §11 草稿的 I/O 契约 |
| 有 checklist 但缺字段映射 | `checklist_table_count > 0` 且无对应 facts_contract | 决定 facts contract 自动生成的字段 |
| 推 hybrid 但缺"哪些必须确定性、哪些允许 AI" | mode = hybrid 且没显式划分 | 决定 deterministic_first 边界 |
| 输出形态选了 full_report 但没 report_template | `output_shape = full_report` 且 `report_template_detected = false` | 决定模板生成方式 |
| 失败时优先级不明 | mode ∈ {hybrid, llm} 且 §6 没问 | 决定 LLM unresolved 升降级策略 |

### 10.2 追问形式

每个缺口对应一个固定问题模板（不是 LLM 现编的）：

```yaml
gap: script_io_unclear
question: "你提供的脚本是处理整份病历，还是处理切分后的某个章节？"
options:
  - "整份病历"
  - "切分后的某个章节"
  - "我也不清楚，请系统看脚本判断"
```

### 10.3 输出

`creation_requirements_resolved` JSON，包含每个 gap 的回答。

---

## 11. 第 6 步：生成 Skill 草稿（**v2 加失败回退**）

### 11.1 不同模式生成清单

同 v1 §11.1，不重复。

### 11.2 失败回退路径（**v2 关键新增**）

| 失败场景 | 回退动作 |
|---|---|
| facts contract 自动推不出 | 用 §6 `output_shape` 默认模板 + 提示"请人工校对" |
| section schema 推不出 | 用平台默认 sections + 提示 |
| reasoning schema 生成失败（LLM 超时） | 重试 3 次（10s/30s/60s 退避）；仍失败 → 切到 wizard "选模板"模式 |
| script bundle 配置失败 | 提示"脚本可能不兼容沙箱，可手动修复后重试，或转手动模式" |
| 任何阶段总耗时 > 5 分钟 | 显式提示"生成耗时较长，可保存现有进度后台继续" |

### 11.3 草稿可见性

生成后立即展示：
- 完整 facts_contract（折叠 + 可编辑）
- 完整 reasoning_units 列表（带每条来源标注："from rule_document.pdf:p3"）
- 报告模板预览
- 草稿可一键导出为完整 bundle，便于在 git 里 review

---

## 12. 第 7 步：试跑（**v2 修正循环依赖 + 加样本数下限**）

### 12.1 试跑只验证"能跑通"

v1 试图用单跑结果反推"模式选错了"——逻辑不成立。v2 明确：

- 试跑通过 = 生成的 Skill 在样本上能稳定运行、输出符合 schema
- 试跑失败 = 生成的 Skill 有问题（不一定是模式选错）
- "模式是否合适"由 §10 用户主动追问触发"重新推荐"，**不靠试跑反推**

### 12.2 样本要求

下限：**5 份病历**（v1 的 1-3 份不够说服医务用户）。组成：
- ≥ 1 份正常样本
- ≥ 1 份典型问题样本
- ≥ 1 份边界样本（缺失字段 / 格式怪 / 跨文书引用）
- 其余用户自选

### 12.3 评估指标（医务用户能看懂）

| 工程指标 | UI 显示名 |
|---|---|
| 平均耗时 | 每份病历平均处理时间 |
| timeout / parse failure 次数 | 处理失败次数 |
| deterministic 覆盖率 | 按规则直接判断的比例 |
| LLM 升级比例 | 交给 AI 复核的比例 |
| evidence 覆盖率 | 每条问题都有原文出处的比例 |
| **模拟漏报数** | 系统未发现 / 用户标注的问题 |
| **模拟误报数** | 系统报错 / 用户认为没问题 |

最后两条需要用户在试跑结果上人工标注（每份病历 5-10 分钟）。

### 12.4 试跑结论

只给 3 种结论：

- **可保存**：所有 5 份样本运行成功 + 漏报误报数 ≤ 用户预设阈值
- **建议调整**：运行成功但漏报误报偏高 → 提示用户回到 §10 追问 / §11 改 facts contract / §9 改模式
- **建议切手动**：运行失败 ≥ 2 份 → 提示用户切手动模式继续，材料和草稿全部保留

---

## 13. 后端能力设计

### 13.1 新增对象（同 v1）

`creation_intake` / `asset_inventory` / `creation_analysis` / `mode_recommendation` / `draft_skill_blueprint` / `sample_run_evaluation`

### 13.2 新增接口（v2 加 fallback / continue）

| 接口 | 说明 |
|---|---|
| `POST /api/v1/chart-studio/guided-create/sessions` | 创建引导会话；支持 `?mode=quick\|professional\|chat` |
| `POST .../{session_id}/intake` | 保存问答（chat 形态走 `messages`，wizard 走 `form_fields`） |
| `POST .../{session_id}/assets` | 上传并归类材料 |
| `POST .../{session_id}/analyze` | 执行 §8 分析（异步） |
| `GET .../{session_id}/analysis-status` | 轮询分析状态（**v2 新增**，前端 wizard 用） |
| `POST .../{session_id}/recommend` | 给推荐结果 |
| `POST .../{session_id}/draft` | 生成 Skill 草稿（异步，含失败回退） |
| `POST .../{session_id}/trial-run` | 用样例做试跑 |
| `POST .../{session_id}/commit` | 保存成正式 skill/version |
| `POST .../{session_id}/fallback-to-manual` | **v2 新增**：保留材料 + 草稿，切到手动创建页 |
| `GET .../{session_id}/resume-link` | **v2 新增**：返回"稍后继续"的链接 |

### 13.3 与 chat creation 共享后端

chat 创建（`chart studio chat`）调相同的 `intake` / `assets` / `analyze` / ...，区别只在前端形态。

---

## 14. UI 方案（**v2 简化**）

### 14.1 入口（**3 个，不是 4 个**）

```
病历工作台 → + 创建 Skill
  ├─ 引导式（推荐）
  ├─ 导入
  └─ 手动
```

引导式打开后：

```
┌─────────────────────────────────────────┐
│  和系统对话创建（推荐）  [打开 chat 形态]│
│  按问卷创建              [打开 wizard]  │
└─────────────────────────────────────────┘
```

### 14.2 wizard 每步固定布局

```
┌─────────────┬──────────────────────────┐
│  步骤导航    │  当前步骤内容            │
│  1 ✓ 任务定界│                         │
│  2 ✓ 上传材料│  [主内容区]              │
│  3 ▶ 自动分析│                         │
│  4 ○ 推荐模式│                         │
│  5 ○ 追问    │                         │
│  6 ○ 生成草稿│                         │
│  7 ○ 试跑    │                         │
│              │ ─────────────────────── │
│  [保存稍后继续]│ [上一步] [下一步]      │
│  [切到手动]   │                       │
└─────────────┴──────────────────────────┘
```

每步右下角的"切到手动"是 §11.2 失败回退之外的**主动出口**——任何时候用户都能带着已有材料退到手动模式。

### 14.3 推荐卡片

3 张并列：

```
┌──── 按规则核查 ────┐  ┌─ 按规则核查 + AI 复核 ─┐  ┌──── AI 全程审阅 ────┐
│  评分 ████░ 0.45  │  │  评分 ██████ 0.62 [推荐]│  │  评分 ██░░░ 0.18    │
│                   │  │                        │  │                     │
│ 适用：你的 53 条规│  │ 适用：你的多数规则可确│  │ 适用：规则少且开放性 │
│ 则中 12 条无法被规│  │ 定，但有跨文书引用，需│  │ 判断多。但你的样本不│
│ 则化，可能漏判。  │  │ AI 辅助。             │  │ 满足这一条件。      │
│                   │  │                        │  │                     │
│ 风险：12 条规则需│  │ 风险：每份病历多 5-15 │  │ 风险：耗时长、不稳 │
│ 用户审视。       │  │ 秒。                  │  │ 定、可解释性差。   │
│                   │  │                        │  │                     │
│ [选择此模式]      │  │ [✓ 已选]              │  │ [选择此模式]        │
└───────────────────┘  └────────────────────────┘  └─────────────────────┘
```

---

## 15. chart QC 默认推荐策略（**v2 重写**）

v1 写"chart QC 一律推 scripted"——产品决策错误。v2 改为**按 asset_inventory 动态推**：

| `asset_inventory` 命中信号 | 默认推 |
|---|---|
| `script_bundle_detected = true` 且 `script_reusability_score ≥ 0.6` | 按规则核查 |
| `checklist_table_count > 0` + `cross_document_reasoning_need < 0.3` | 按规则核查 |
| `checklist_table_count > 0` + `cross_document_reasoning_need ≥ 0.3` | 按规则核查 + AI 复核 |
| 只有 `sample_input_case` + `rule_document` 非结构化 | 按规则核查 + AI 复核 |
| 只有 `sample_input_case` 没有规则材料 | AI 全程审阅 |

**没有"chart QC 一律推 X"的硬编码**。task_family = chart_qc 仅作为 §8 评分的一个 weak prior（轻微提高 deterministic 维度的权重）。

---

## 16. 实施分期（**v2 重排 Phase 顺序**）

### 16.1 Phase 0（前置依赖）：execution_mode 字段先落

- `execution_mode` 作为 `skill_versions` 一等字段
- runtime 分流读它而不是推断
- 详见 `tasks/medical-skill-execution-mode-design-2026-04-16.md`
- **不完成 Phase 0，Phase 1 不能动**——避免 v1 中"草稿写不进 DB"的孤儿问题

### 16.2 Phase 1：alpha—快速模式 + chat 形态

- 引导式入口上线
- chat 形态可用（复用现有 chart studio chat）
- 快速模式 wizard 可用（3 步：定界 + 上传 + 推荐）
- §8 分析、§9 推荐、§10 追问、§11 草稿生成全部按 v2 §8/§9/§10/§11 实现
- 试跑暂时用平台默认样本（不要求用户传 5 份）
- **验收**：1-2 个种子用户完成完整流程，节省 ≥ 50% 工时
- 不通过 → §3.3 重审项目

### 16.3 Phase 2：草稿质量提升

- §11 草稿生成质量评估（用真实 chart QC skill 对照）
- §11.2 失败回退完整实现
- LLM cache 强制启用
- §13.2 `fallback-to-manual` 接口

### 16.4 Phase 3：试跑闭环

- 用户上传 ≥ 5 份样本能力
- §12.3 漏报 / 误报标注 UI
- §12.4 三种结论展示

### 16.5 Phase 4：专业模式 + UI 完善

- 专业 wizard 7 步全部上线
- §14.3 三卡片推荐 UI
- §15 chart QC 默认推荐策略上线
- §13.2 resume-link 等增强接口

---

## 17. 测试与可观测性（**v2 新增**）

### 17.1 必须的端到端测试

- 5 份样本完整流程（chat + wizard 各一遍）
- §8 分析每个 score 的 mock 输出测试（保证 §9 推荐的可重复性）
- §9 推荐 score 公式的边界测试（tie-break 触发）
- §11 草稿生成失败时所有 fallback 路径
- §13.2 `fallback-to-manual` 后材料和草稿确实保留

### 17.2 必须的 metrics

- `guided_create.session_started_total{mode=quick|professional|chat}`
- `guided_create.session_completed_total{outcome=saved|fallback_manual|abandoned}`
- `guided_create.analysis_duration_seconds` (histogram)
- `guided_create.draft_generation_failure_total{reason=...}`
- `guided_create.user_overrode_recommendation_total`
- 用户走完整个流程的 ROI 实测：`guided_create.session_duration_minutes` p50/p95

这些 metric 是 §3.3 立项门槛的判定依据。

---

## 18. 兼容性与风险（**v2 写明缓解动作**）

### 18.1 兼容性

- 不强制迁移现有 skill
- 现有手动 / 导入入口保留
- chart studio chat 接入引导式后端 = chat 形态，不破坏既有 UI

### 18.2 风险与缓解

| 风险 | 缓解 |
|---|---|
| 推荐错误导致用户过度信任 | §9.4 必须显示推荐原因 + 风险；§14.3 三卡片并列展示 |
| 材料自动分类不准 | §7.3 用户可改类型 |
| 脚本解析失败 / 依赖复杂 | §11.2 fallback 到模板 + 提示用户修复 |
| 试跑样本不足 | §12.2 下限 5 份 + 漏报误报标注 |
| LLM 成本失控 | §7.2 / §8.1 强制 cache；§17 metrics 监控 |
| 用户中途流失 | §11.2 / §13.2 / §14.2 全链路保存 + 切手动出口 |
| `declarative_rule` 模式被排除 | v2 决定不暴露；如未来需要可作 hybrid 内部子选项加回 |

---

## 19. 最终建议

引导式创建的产品价值不在于"流程长 + 配置全"，而在于：

1. **每一步系统都能告诉用户"为什么"**（§8.5 explanations + §9.4 推荐原因）
2. **每一步用户都能退出 / 退回 / 改类型 / 切手动**（§11.2 / §13.2 / §14.2）
3. **整个流程的 ROI 必须可验证**（§3.3 + §17 metrics）
4. **chat 形态和 wizard 形态共享后端，不并存四个入口**（§4.1）
5. **判定方法不是黑盒**（§7.1 / §8.1-8.4 / §9.1 / §10.1 都给具体方法）

一句话：

> 引导式创建不是"少写一些字段"，而是"系统替用户做诊断、解释、推荐、兜底，并随时允许用户拿回控制权"。

---

## 附录 A：v1 → v2 修改对照（评审 finding 闭环）

| v1 评审 finding | v2 落地章节 |
|---|---|
| R1 §8/§9/§10/§12 判定黑盒 | §7.1 分类规则表 / §8.1-8.4 score 公式 / §9.1 mode_score 公式 / §10.1 缺口规则表 / §12.1-12.3 评估口径 |
| R2 没有 ROI baseline | §3 baseline 表 + §3.3 立项门槛 + §17.2 metrics |
| R3 试跑循环依赖 | §12.1 明确"试跑只验证能跑通，不反推模式" |
| R4 declarative_rule 没业务名 | §1 决定不对外暴露；§18.2 写明回收路径 |
| U1 §6.2 工程师视角 | §6.1 chat 起手 + §6.3 用语对照表 |
| U2 业务化命名偏技术 | §9.3 改"按规则核查 / +AI 复核 / AI 全程审阅" |
| U3 7 步太长 | §5 拆"快速模式 3 步 + 专业模式 7 步" |
| U4 试跑 1-3 份不够 | §12.2 下限 5 份 + 漏报误报标注 |
| U5 没有"克隆现有 Skill" | 仍未加入 v2，作为 follow-up（§19 之外） |
| U6 与 chat creation 关系 | §4.1 合并为引导式两种形态 |
| P1 没失败回退 | §11.2 草稿生成 fallback 表 + §13.2 fallback-to-manual 接口 + §14.2 每步切手动出口 |
| P2 chart QC 默认硬编码 | §15 改 asset 动态推荐表 |
| P3 Phase 与 execution_mode 解耦 | §16.1 Phase 0 前置 |
| P4 chart QC 命中条件不明 | §15 表格化判定 |
