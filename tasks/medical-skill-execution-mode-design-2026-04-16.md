# 医疗 Skill 执行模式设计方案（2026-04-16）

## 0. 结论先行

医疗 skill 不应只有一条 “LLM 推理主跑” 路线。

平台应正式支持 4 种执行模式，并把它们做成 **version 级一等公民**：

1. `scripted_deterministic`
2. `declarative_rule`
3. `hybrid_deterministic_first`
4. `llm_reasoning`

其中：

- **病历形式质控 / 医院私有规范核查 / checklist 类 skill**
  - 默认应优先：
    - `scripted_deterministic`
    - 或 `hybrid_deterministic_first`
- **复杂语义型临床判断**
  - 才默认优先：
    - `llm_reasoning`

一句话：

> 医疗 skill 的最佳实践不是统一 LLM 化，而是按问题类型选择执行模式。

---

## 1. 背景与问题

当前仓库里已经同时存在两类能力：

### 1.1 旧的脚本型病历质控能力

典型代表：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage/skill-templates/bingli-zhikong-new/SKILL.md`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage/skill-templates/bingli-zhikong-new/scripts/scan_structure.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage/skill-templates/bingli-zhikong-new/scripts/assemble_report.py`

这类 skill 的特点：

- 逻辑稳定
- 规则固定
- 输入输出契约明确
- 大量步骤可确定性执行
- 运行速度快

### 1.2 平台化的 authoring/runtime 路径

典型代表：

- `section_schema`
- `facts_contract`
- `report_template`
- `compiled_dsl`
- `reasoning_schema`

当前 chart QC 的平台版样例：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/chart_platform/demo_skills/chart_qc_platform_v2.json`

当前运行分流核心逻辑：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/nodes/load_skill_version.py`

当前问题不在于平台化本身，而在于：

1. **“运行载体” 与 “执行策略” 被混在一起**
2. **chart QC 这类本应以确定性为主的问题，被过多导向 LLM 推理主跑**
3. **脚本能力存在，但没有成为正式模式，而更像兼容遗产或深度代理分支**

---

## 2. 目标

本方案目标：

1. 明确把“脚本确定性执行”纳入正式产品能力
2. 让 skill 在创建 / 保存 version 时具备清晰的执行模式
3. 保留平台统一治理能力：
   - `/skill-runs`
   - cancel / retry
   - audit
   - version / publish / rollback
   - maintenance gate
4. 为 chart QC 建立合理默认值：
   - 不再默认走重型 `llm_reasoning`

---

## 3. 设计原则

### P1. 执行模式与运行载体分离

当前已有字段：

- `runtime_mode`
- `runtime_adapter`

它们描述的是：

- 由什么运行器承载
- 走哪条执行基础设施链路

它们不适合直接表达：

- 业务逻辑到底是脚本、规则、混合、还是 LLM

因此需要新增独立字段：

- `execution_mode`

### P2. version 级配置，而不是 skill 级

原因：

- 同一个 skill 的不同版本可能从“脚本模式”演进为“混合模式”
- 版本切换需要可审计、可回滚

因此：

- `execution_mode` 必须落在 `skill_versions`

### P3. 平台负责治理，skill 负责选择策略

平台统一负责：

- 创建 / 运行 / 重试 / 取消 / 详情 / 审计 / 权限 / 发布

skill 自己决定：

- 用脚本
- 用规则
- 用混合
- 用 LLM

### P4. chart QC 默认不走 LLM 主跑

对以下问题类型：

- 文书缺失
- 字段缺失
- 签名缺失
- 时间缺失
- 规范性问题
- 明确 checklist

默认应走：

- `scripted_deterministic`
- 或 `hybrid_deterministic_first`

---

## 4. 字段设计

## D1. `skill_versions.execution_mode`

新增字段：

- `execution_mode TEXT NOT NULL`

枚举值：

- `scripted_deterministic`
- `declarative_rule`
- `hybrid_deterministic_first`
- `llm_reasoning`

语义：

- 描述该 version 的主执行策略
- 不描述前端入口壳
- 不描述运行器基础设施

约束：

- 新版本创建时必须写入
- 历史版本允许回填

建议默认值：

- 若未显式提供，走后端推荐逻辑自动推断

---

## D2. `skill_versions.execution_mode_meta_json`

新增字段：

- `execution_mode_meta_json TEXT NULL`

用途：

- 给不同模式承载模式特定配置
- 避免把所有模式都塞进统一顶层字段

示例：

### `scripted_deterministic`

```json
{
  "script_entry": "scripts/run_chart_qc.py",
  "io_contract": "result_file_v1",
  "timeout_seconds": 120,
  "sandbox_profile": "medical_private"
}
```

### `hybrid_deterministic_first`

```json
{
  "hint_source": "document_field_hints",
  "fail_confidence_min": "high",
  "pass_confidence_min": "medium",
  "unresolved_action": "fallback_to_llm"
}
```

### `llm_reasoning`

```json
{
  "batch_size": 3,
  "max_parallel": 1,
  "reasoning_model": "MiniMax-M2.5"
}
```

---

## D3. `skill_runs.execution_mode_snapshot`

新增字段：

- `execution_mode_snapshot TEXT NULL`

语义：

- run 创建时，把 version 的 `execution_mode` 快照写入 run

作用：

- 运行审计
- 回放定位
- 统计不同模式的耗时 / 失败率 / 超时率

说明：

- 不参与调度决策
- 纯审计字段

---

## D4. API 模型字段

后端 schema 与前端类型补齐：

- `CreateSkillVersionRequest.execution_mode`
- `SkillVersion.execution_mode`
- `SkillDetail.latest_version.execution_mode`
- `SkillRunDetail.execution_mode_snapshot`

当前位置参考：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/schemas/skills.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/lib/api.ts`

---

## D5. 与现有字段的关系

### 保留不变

- `runtime_mode`
- `runtime_adapter`
- `execution_profile`
- `capability_type`

### 关系说明

- `runtime_mode`
  - 描述运行器基础类型
  - 如：`default` / `deep_agent` / `workflow`

- `runtime_adapter`
  - 描述运行时适配器
  - 如：`clinical_case` / `tool_runtime` / `workflow`

- `execution_mode`
  - 描述业务执行策略
  - 如：脚本 / 规则 / 混合 / LLM

---

## 5. 后端判定逻辑

## 5.1 创建 / 保存 version 时的推荐逻辑

后端在创建 version 时执行：

### R1. 若用户显式指定 `execution_mode`

- 直接采用
- 仅做合法性校验

### R2. 若未显式指定，则自动推断

推断顺序：

#### A. 脚本型

若满足任一条件：

- package / bundle 中存在显式脚本入口
- authoring/meta 标记为 legacy script skill
- runtime bundle 声明了 `script_entry`

则：

- `execution_mode = scripted_deterministic`

#### B. 混合型

若满足：

- 有 `reasoning_schema`
- 且 checkpoint 来源包含 hint-backed deterministic source
- 且 `facts_contract` 含 checklist runtime 输出

则：

- `execution_mode = hybrid_deterministic_first`

#### C. 声明式规则

若满足：

- `compiled_dsl.rules` 非空
- 且不存在 script entry
- 且不存在强语义 reasoning schema

则：

- `execution_mode = declarative_rule`

#### D. 默认 LLM

否则：

- `execution_mode = llm_reasoning`

---

## 5.2 运行时分发逻辑

在 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/nodes/load_skill_version.py`
之后，运行层不再仅按“是否存在 `reasoning_schema`”决定主路径，而是优先读：

- `execution_mode`

推荐分流：

### `scripted_deterministic`

- 走受控脚本执行器
- 允许使用：
  - `tool_runtime`
  - `deep_agent`
  - 或专门的 `clinical_case` 脚本分支

要求：

- 必须有输入输出契约
- 必须产出可校验结果
- 必须纳入 `/skill-runs`

### `declarative_rule`

- 走 `compiled_dsl` / 规则引擎
- 对应现有：
  - `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/skills_runtime/rule_engine.py`
  - `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/nodes/run_rule_engine.py`

### `hybrid_deterministic_first`

- 先跑 deterministic layer
- unresolved 再进入 LLM
- 当前 chart QC 已有局部实现基础，可继续沿用

### `llm_reasoning`

- 走 `reasoning_schema` / platform prompt 主路径

---

## 5.3 推荐映射矩阵

| 场景 | 推荐 `runtime_adapter` | 推荐 `execution_mode` |
|---|---|---|
| 医院私有病历形式质控脚本 | `tool_runtime` / `clinical_case` | `scripted_deterministic` |
| 中小型规则核查 | `clinical_case` | `declarative_rule` |
| chart QC 平台版 | `clinical_case` | `hybrid_deterministic_first` |
| 高语义复杂诊疗推理 | `clinical_case` | `llm_reasoning` |

---

## 5.4 审计与统计

run 创建时，除 `execution_mode_snapshot` 外，建议同步记录：

- `execution_mode_meta_snapshot`
- `runtime_adapter_snapshot`
- `runtime_mode_snapshot`

观测维度：

- p50 / p95 耗时
- timeout rate
- cancel rate
- blocked rate
- evidence completeness

这样才能回答：

- 脚本模式是否真的更快
- 混合模式是否质量/成本最优

---

## 6. UI 交互方案

## 6.1 创建 / 编辑页面新增“执行模式”

适用入口：

- Chart Studio
- 通用 Skill Editor

当前相关入口：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/api/v1/chart_studio.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/components/skill-editor/InlineSkillEditor.tsx`

新增字段：

- `execution_mode`

UI 选项文案：

1. `脚本确定性`
   - 适合固定 checklist、医院私有规则、时延敏感场景
2. `声明式规则`
   - 适合 DSL 规则、结构化条件判断
3. `混合模式`
   - 先跑确定性规则，再让 LLM 处理疑难项
4. `LLM 推理`
   - 适合高语义复杂度和开放问题

---

## 6.2 推荐模式提示

创建 / 保存 version 时，UI 展示：

- `推荐模式：混合模式`
- `推荐原因：检测到 checklist + facts_contract + field_hints`

说明：

- 平台推荐，不强制锁死
- 用户可手动改

---

## 6.3 高级配置面板

不同模式展示不同配置：

### `scripted_deterministic`

- 脚本入口
- timeout
- 输入输出契约
- 需要的预热文件

### `declarative_rule`

- 规则来源
- 规则数量
- evidence policy

### `hybrid_deterministic_first`

- hint policy
- unresolved fallback 策略
- 单批 checkpoint 上限

### `llm_reasoning`

- reasoning model
- batch size
- 并发度
- 超时

---

## 6.4 变更模式时的提示

如果用户从一种模式切到另一种模式，给出阻断提示：

- 从 `scripted_deterministic` 切到 `llm_reasoning`
  - 可能忽略现有脚本入口
- 从 `llm_reasoning` 切到 `scripted_deterministic`
  - 需要补齐脚本入口与输出契约
- 从 `hybrid` 切到 `llm_reasoning`
  - 将失去 deterministic-first 的性能优势

---

## 7. chart QC 默认策略迁移方案

## 7.1 总体原则

chart QC 不再默认推向 `llm_reasoning`。

默认策略：

- **有脚本 bundle 的 chart QC**
  - 默认 `scripted_deterministic`
- **有 checklist + hints 的平台 chart QC**
  - 默认 `hybrid_deterministic_first`

---

## 7.2 新建 chart QC skill 的默认值

对：

- `capability_type = chart_qc`
- `skill_scope = case`

创建时推荐值：

### 若检测到脚本入口

- `execution_mode = scripted_deterministic`

### 否则若检测到：

- `facts_contract.outputs[].checklist`
- `reasoning_schema` 中存在 hint-backed checkpoint

则：

- `execution_mode = hybrid_deterministic_first`

### 其他情况

- 才降到 `llm_reasoning`

---

## 7.3 历史版本迁移

对历史 chart QC version 做只读扫描：

### M1. legacy script chart QC

命中条件示例：

- 来源包含 `bingli-zhikong-new`
- `compat_mode = legacy_chart_qc_adapter`
- bundle 中存在 `scan_structure.py` / `assemble_report.py` 一类脚本入口

迁移动作：

- 回填 `execution_mode = scripted_deterministic`

### M2. 当前平台化 chart QC

命中条件：

- `capability_type = chart_qc`
- `reasoning_schema` 存在
- `facts_contract` 含 checklist

迁移动作：

- 回填 `execution_mode = hybrid_deterministic_first`

### M3. 极少数纯语义 chart QC

仅当：

- 不存在脚本入口
- 不存在 checklist/hint 驱动
- 主要依赖语义推理

才：

- 保持 `execution_mode = llm_reasoning`

---

## 7.4 运行时兼容策略

迁移期允许：

- 历史版本未回填时，运行时按现有自动推断兼容

但目标是：

- 新版本创建即写入显式 `execution_mode`
- 老版本逐步补齐

也就是说：

- **兼容推断是桥接，不是长期真源**

---

## 8. 分阶段落地计划

## Phase 1：字段与后端真源

1. 新增 `skill_versions.execution_mode`
2. 新增 `skill_versions.execution_mode_meta_json`
3. 新增 `skill_runs.execution_mode_snapshot`
4. 创建 / 保存 version 时加入自动推荐与持久化

## Phase 2：运行时分流

1. `load_skill_version` / runtime dispatcher 改为优先读 `execution_mode`
2. chart QC 主路径按 execution_mode 分流
3. 统一观测 execution_mode 维度

## Phase 3：UI 接入

1. Skill Editor 显示执行模式
2. Chart Studio 显示推荐模式
3. 模式切换告警与高级设置

## Phase 4：chart QC 回填

1. 扫描历史 chart QC version
2. 回填 legacy script / hybrid / llm
3. 观察耗时与稳定性指标

---

## 9. 风险与边界

### R1. 不能把“脚本模式”做成无治理特权模式

脚本可以正式支持，但必须纳入：

- 沙箱
- timeout
- 结果 schema
- 审计
- 权限

### R2. 不能把“混合模式”再次做成全量 LLM

混合模式的核心是：

- deterministic 先决
- unresolved 才给 LLM

否则会再次退化成当前 chart QC 的慢路径。

### R3. `execution_mode` 不应替代 `runtime_mode`

两者职责不同：

- `runtime_mode` = 运行器
- `execution_mode` = 业务执行策略

---

## 10. 最终建议

正式产品策略建议冻结如下：

1. skill 平台正式支持 4 种执行模式
2. `execution_mode` 成为 version 级正式字段
3. chart QC 默认推荐：
   - `scripted_deterministic`
   - 或 `hybrid_deterministic_first`
4. `llm_reasoning` 不再作为 chart QC 默认主路径
5. 脚本 skill 被视为正式模式，而不是 legacy fallback

一句话：

> 平台不应该消灭脚本，而应该把脚本纳入治理；不应该统一 LLM 化，而应该按医疗问题类型选择执行模式。

