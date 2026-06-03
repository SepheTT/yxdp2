# 病历质控0603 LLM-first Skill 实施计划 v5

日期：2026-06-03  
目标 skill：病历质控0603  
基于：v4 计划与第四轮代码级/运行时级严格评审修订  
当前结论：以 v5 为准。

## 0. v5 关键结论

v4 的 B 路方向正确，但有一个 P0 假设错误：

> 标准 `finalize_run` 不会自动搬运 0603 的主结果，也不会保留 0603 的 `result_schema_version`。

代码实态是：

- `finalize_run` 会本地重算 `result_schema_version` 为 `case_platform_v1` 或 `table_batch_report_v2`。
- `analysis_result_json` 是固定结构，当前没有 `chart_qc_0603_result` 槽位。
- `final_outcome` 只从 `report.final_outcome` 或通用 `compute_final_outcome` 取。

因此 v5 把 finalize 的 0603 带 guard 搬运列为硬任务。

v5 还补上四个实现期会静默失效的点：

- `rebuild_medical_record_map` 必须加入 case runtime options 白名单，否则传不到 GraphState。
- 0603 的列表/详情 `final_outcome` 标签必须补前端映射，否则会显示成空或原始值。
- 0603 第一版导出明确割舍或禁用，避免导出空报告。
- `uncertain` 信号第一版按真实可得信号和轻量疑似召回落地，同时允许一个很小的核心文书高可信缺失白名单。

## 1. 不变原则

1. 0603 是新的 yxdp2 标准业务 skill，不是 0519 的补丁。
2. Excel 是规则源。
3. `CODE` 是质控编号。
4. `NAME` 只展示。
5. `检查规则` 是唯一执行依据。
6. `检查规则` 为空默认 `PASS`，不调用 LLM。
7. 第一版 LLM-first，但必须结构化输出。
8. 结果状态：`pass` / `issue` / `na` / `review_needed`。
9. `issue` 必须有可落地证据。
10. 文书识别不稳时，不能报明确缺失，只能 `review_needed`。
11. 病历地图只有当前态，不做用户可见版本/hash。
12. 不把病例 PDF 当知识库资料。

## 2. v5 对第四轮评审的采纳

### 2.1 P0：finalize_run 必须带 guard 承载 0603 主结果

采纳。

v5 明确：B 路不等于绕过 finalize。0603 仍需要标准 run 完成、状态落库、结束时间和 duration，因此会经过 `finalize_run`。必须给 `finalize_run` 加 0603 专用、窄作用域的 guard。

最小改动：

1. 如果 `state["result_schema_version"]` 存在，则优先使用它；否则保持现有逻辑。
2. 如果 `state["chart_qc_0603_result"]` 存在，则写入 `analysis_result["chart_qc_0603_result"]`。
3. 0603 runner 在进入 finalize 前必须写好：
   - `state["result_schema_version"] = "chart_qc_0603_v1"`
   - `state["chart_qc_0603_result"] = {...}`
   - `state["report"]["final_outcome"]`
   - `state["report"]["overall_summary"]`

伪代码：

```python
result_schema_version = state.get("result_schema_version") or existing_schema_logic(...)

chart_qc_0603_result = state.get("chart_qc_0603_result")
if isinstance(chart_qc_0603_result, dict):
    analysis_result["chart_qc_0603_result"] = chart_qc_0603_result
```

红线：

- 这个 guard 只在 state 中存在 `chart_qc_0603_result` 时生效。
- 不改变 0519。
- 不改变普通 case review。
- 不改变 table batch。

验收：

- 0603 run 完成后，DB 中 `review_runs.result_schema_version = "chart_qc_0603_v1"`。
- 0603 run 完成后，DB 中 `analysis_result_json.chart_qc_0603_result` 存在。
- 0603 的 `result_schema_version` 不被覆盖成 `case_platform_v1`。

### 2.2 P1：rebuild_medical_record_map 必须加入 case runtime options 白名单

采纳。

现有 case run 会通过 `_build_case_runtime_options` 重建 runtime options，只保留白名单字段。`rebuild_medical_record_map` 如果不加入白名单，会被静默丢弃。

v5 明确：

- API 入参可以是 `runtime_options.options.rebuild_medical_record_map`。
- 进入 GraphState 后必须拍平成：

```json
{
  "runtime_options": {
    "rebuild_medical_record_map": false
  }
}
```

实现任务：

- 在 `_build_case_runtime_options` 白名单加入 `rebuild_medical_record_map`。
- 加单测确认 API 入参能到 `state["runtime_options"]["rebuild_medical_record_map"]`。

### 2.3 P1：uncertain 信号比 v4 设想更薄，需要实测和小白名单

采纳。

v4 已收窄 uncertain 信号，但仍需要更实际：

- A 群 parse/OCR/section 告警需要 Phase 0 实测哪些字段真实可用。
- B 群 `has_surgery/has_death/has_anesthesia/has_transfusion` 不是现成全局字段，需要在地图生成阶段轻量派生。
- C 群疑似相关文本召回是净新增，必须作为 Phase 2 交付物。

为了避免第一版“几乎全是 review_needed”，v5 加一个小白名单：

在满足以下全部条件时，允许判高可信 `absent -> issue`：

- 文书属于无条件核心必需文书小白名单。
- parse/OCR/section 没有相关告警。
- 没有疑似相关文本召回命中。
- 当前地图整体可用。

第一版小白名单建议只包含：

- 病案首页
- 入院记录
- 出院记录

其他条件性文书，例如手术记录、麻醉记录、死亡病例讨论、输血记录，默认更保守：如果缺失但病例特征或疑似文本提示可能相关，优先 `review_needed`。

红线：

- 白名单外，单纯 `not_found` 不得直接判高可信缺失 issue。
- 白名单内，也必须满足 parse 干净、无疑似召回、无相关告警。

### 2.4 P1：final_outcome 标签和列表展示必须适配

采纳。

0603 runner 可以写：

- `final_outcome = "issue"`
- `final_outcome = "review_needed"`
- `final_outcome = "ok"`

但前端现有标签可能只认识旧值。v5 明确 Phase 4 必须补：

- run list outcome 标签。
- 详情页 final outcome 标签。
- TypeScript 类型或映射。

如果后端通用 `compute_final_outcome` 不会产生这些值没关系，因为 0603 直接写 `report.final_outcome`，但前端必须认识。

建议文案：

- `issue`：不符合
- `review_needed`：需人工复核
- `ok`：未发现明确问题

### 2.5 P1：导出第一版明确割舍或禁用

采纳。

0603 第一版不做导出报告适配。

原因：

- 现有导出服务主要基于 legacy report/findings。
- 0603 主结果在 `analysis_result_json.chart_qc_0603_result`。
- 如果不适配，导出可能得到空报告或“暂无结构化 findings”。

v5 决策：

- 第一版 UI 禁用 0603 导出按钮，或显示“0603 结果请在详情页查看，导出将在下一版支持”。
- 不把导出做进第一版完成标准。
- 后续单独做 0603 导出。

### 2.6 P2：quote 校验必须取全文，不用 text_preview

采纳。

地图只存 `text_preview`，不能用 preview 做 quote 命中校验。否则合法 quote 可能被误判不命中。

v5 明确：

- quote 校验通过 `source_section.section_index` 或当前地图 doc_id 找回 section 全文。
- 去空白宽松匹配。
- 如果全文取不到，不能直接判 issue，应降级 `review_needed`。

## 3. 0603 独立瘦结果链 v5

### 3.1 运行路径

0603 继续使用 `clinical_case` adapter，不新增 adapter。

早分叉点：

```text
_select_loaded_skill_path
```

路径：

```text
ingest_case
  -> parse_pdf / OCR
  -> chunk_and_index
  -> extract_patient_facts
  -> load_skill_version
  -> build_document_sections
  -> populate_chart_assets
  -> build_extension_facts
  -> derive_skill_views
  -> _select_loaded_skill_path
      -> if chart_qc_0603:
           ensure_current_medical_record_map
           run_chart_qc_0603
           finalize_run
      -> else:
           existing path
```

0603 分支必须绕开：

- `run_reasoning_units`
- `checkpoint_evidence_selector`
- `retrieve_evidence`
- `bind_evidence`
- `aggregate_findings`
- `generate_report`
- `rule_gate_v2`
- `chart_qc_0519_result_policy`

### 3.2 Graph 分支键

Phase 0 必须钉死分支键。

候选：

- `facts_contract_id`
- `primary_skill_id`
- loaded skill package metadata 中的 skill key

要求：

- 能可靠识别 `chart_qc_0603`。
- 不靠展示名称。
- 不靠中文 skill name。
- 不影响其他 skill。

### 3.3 主结果状态键

0603 runner 写入 GraphState：

```python
state["result_schema_version"] = "chart_qc_0603_v1"
state["chart_qc_0603_result"] = chart_qc_0603_result
state["report"] = {
    "final_outcome": "issue" | "review_needed" | "ok",
    "overall_summary": "...",
}
```

finalize 带 guard 后写入：

```text
review_runs.result_schema_version
review_runs.analysis_result_json.chart_qc_0603_result
review_runs.final_outcome
review_runs.overall_summary
```

## 4. 当前病历地图 v5

### 4.1 存储

仍建议新增：

```text
case_medical_record_maps
```

这是当前病例的派生事实地图，不是全文仓库。

字段：

- `case_id`：主键。
- `status`：`ready` / `building` / `failed`。
- `map_json`。
- `warnings_json`。
- `source_run_id`。
- `error_text`。
- `updated_by_user_id`。
- `created_at`。
- `updated_at`。

### 4.2 section_schema

0603 使用自己的最小 section schema。

这会让 `case_document_sections` 对同一病例多缓存一份 0603 schema_hash 的切分结果。这个成本可接受，换来隔离。

### 4.3 Inventory 状态

```json
{
  "出院记录": {
    "state": "present | absent | uncertain",
    "confidence_level": "high | medium | low",
    "confidence_reason": "...",
    "doc_ids": [],
    "signals": [],
    "warnings": []
  }
}
```

状态规则：

`present`：

- 文书标题或 0603 section type 明确命中。

`uncertain`：

- parse/OCR/section 有真实告警。
- 病例特征提示应有该类文书但未命中。
- 疑似相关文本召回命中。
- section 全文取不到。

`absent`：

- 没有 present。
- 没有 uncertain 信号。
- 当前规则和病例条件下该文书确实应当存在。
- 属于小白名单，或后续确定性规则明确支持。

### 4.4 疑似相关文本召回

第一版必须实现轻量召回。

用途：

- 只用于把 `absent` 降级为 `uncertain`。
- 不用于直接判 `present`。
- 不用于直接判 `issue`。

示例：

- 出院记录疑似：`出院医嘱`、`出院情况`、`出院诊断`、`出院带药`
- 麻醉记录疑似：`麻醉方式`、`麻醉医师`、`术前访视`、`术后访视`
- 死亡讨论疑似：`死亡病例讨论`、`死亡讨论`、`讨论意见`、`死亡时间`
- 手术记录疑似：`手术经过`、`手术名称`、`术者`、`切口`

召回命中时：

- inventory state = `uncertain`
- 结果倾向 `review_needed`

## 5. 0603 LLM-first 判断

### 5.1 输入

只输入：

- `CODE`
- `NAME`
- `检查规则`
- 当前病历地图。
- inventory 状态。
- 相关文书全文或片段。
- 疑似相关 signals。

不输入：

- 检查字段。
- inspection_scope。
- 0519 field_hints。
- 0519 evidence selector snippets。

### 5.2 输出状态

- `pass`
- `issue`
- `na`
- `review_needed`

### 5.3 后处理守护

- 空规则强制 PASS。
- `issue` 必须有 problem_items。
- `issue` 必须有可落地 evidence。
- 文书缺失 issue 必须来自高可信 absent。
- 白名单外 not_found 不得直接 issue。
- uncertain inventory 不得 issue。
- quote 校验必须取 section 全文。
- quote 不命中降级 review_needed。
- doc_id 不存在降级 review_needed。
- 坏话术降级或重写。

坏话术：

- “未找到可支持”
- “通过的依据”
- “证据不足”
- “信息不足”
- “无法确认是否符合”

## 6. 前端/API v5

### 6.1 Run 创建

API 入参：

```json
{
  "runtime_options": {
    "options": {
      "rebuild_medical_record_map": false
    }
  }
}
```

后端 `_build_case_runtime_options` 输出：

```json
{
  "rebuild_medical_record_map": false
}
```

### 6.2 Run 详情

返回：

```json
{
  "result_schema_version": "chart_qc_0603_v1",
  "analysis_result_json": {
    "chart_qc_0603_result": {}
  }
}
```

前端按 `result_schema_version` 渲染 0603 专用组件。

### 6.3 Run 列表

补 outcome 标签：

- `issue`：不符合
- `review_needed`：需人工复核
- `ok`：未发现明确问题

### 6.4 导出

第一版禁用 0603 导出，或显示不可用文案：

```text
0603 结果请在详情页查看，导出将在下一版支持。
```

## 7. 实施阶段

### Phase 0：运行时与信号定稿

- [ ] 钉死早分叉点：`_select_loaded_skill_path`。
- [ ] 钉死 0603 分支键：`facts_contract_id` / `primary_skill_id` / package skill key 三选一。
- [ ] 核实 `final_outcome` 可写自由值。
- [ ] 核实 parse/OCR/section bundle 当前能提供哪些真实告警。
- [ ] 实测真实病例中 A 群告警命中情况。
- [ ] 定义第一版 `uncertain` 真实可得触发集。
- [ ] 固定无条件核心必需文书小白名单。
- [ ] 固定 Excel 规则源。
- [ ] 固定一份真实病例作为 E2E 样例。

验收：

- 有运行时路径说明。
- 有 finalize guard 设计。
- 有 runtime options 白名单设计。
- 有 uncertain 信号清单。
- 有小白名单。

### Phase 1：规则包和前缀隔离

- [ ] 新建 0603 package。
- [ ] 0603 package 使用 `clinical_case` adapter。
- [ ] 0603 package 提供自己的最小 section_schema。
- [ ] 新建 0603 build 脚本。
- [ ] 新建 0603 publish 脚本。
- [ ] `CODE` 为空报错。
- [ ] `CODE` 重复报错。
- [ ] `NAME` 只展示。
- [ ] `检查规则` 才执行。
- [ ] 空 `检查规则` 默认 PASS。
- [ ] 所有 ID 前缀使用 `chart_qc_0603`。
- [ ] 测试 0519 result policy 不改写 0603 outcome。

验收：

- 0603 能发布。
- 包里无 `chart_qc_0519_` ID。

### Phase 2：当前病历地图

- [ ] 新建 `case_medical_record_maps`。
- [ ] 0603 使用自己的最小 section_schema。
- [ ] 生成当前地图。
- [ ] 复用当前地图。
- [ ] 重新生成并覆盖当前地图。
- [ ] 地图生成当前地图内稳定 `doc_id`。
- [ ] inventory 支持 `present/absent/uncertain`。
- [ ] inventory 支持 `confidence_level` 和 `confidence_reason`。
- [ ] 实现疑似相关文本召回。
- [ ] evidence 保存页码范围和短 quote 快照。
- [ ] stale 所需时间戳写入 0603 result payload。
- [ ] known_limits 写明代理置信度限制。

验收：

- 白名单外，单纯 not_found 不得直接判高可信 issue。
- 低可信缺失只能 review_needed。
- quote 校验能回到 section 全文。
- 旧 run 可显示过期提示。

### Phase 3：0603 runner、finalize guard、瘦结果链

- [ ] 新建 0603 runner。
- [ ] 新建 0603 result schema。
- [ ] 新建 0603 prompt。
- [ ] 在 `_select_loaded_skill_path` 增加 0603 早分叉。
- [ ] 增加 `run_chart_qc_0603` 节点。
- [ ] `run_chart_qc_0603 -> finalize_run`。
- [ ] runner 只读规则包和当前地图。
- [ ] runner 写 `state["chart_qc_0603_result"]`。
- [ ] runner 写 `state["result_schema_version"] = "chart_qc_0603_v1"`。
- [ ] runner 写 `state["report"]["final_outcome"]`。
- [ ] runner 写 `state["report"]["overall_summary"]`。
- [ ] finalize_run 带 guard 写入 0603 result 和 schema version。
- [ ] 不生成 legacy findings 作为主结果。
- [ ] 实现 `review_needed/na` 全链路保持。
- [ ] 实现 evidence_refs 校验。
- [ ] 实现 quote 命中校验，且校验全文不是 preview。
- [ ] 实现 inventory 置信度守护。
- [ ] 实现坏话术拦截。

验收：

- DB 读回 `result_schema_version = chart_qc_0603_v1`。
- DB 读回 `analysis_result_json.chart_qc_0603_result`。
- `result_schema_version` 不被 finalize 覆盖。
- `review_needed` 完整 run 后仍是 `review_needed`。
- `na` 完整 run 后仍是 `na`。
- 通用列表不显示误导性的“信息不足”。
- `issue` 都有可落地证据。

### Phase 4：前端和 API

- [ ] `_build_case_runtime_options` 白名单加入 `rebuild_medical_record_map`。
- [ ] 测试 API 入参能到 GraphState top-level runtime_options。
- [ ] 新增当前地图读取 API。
- [ ] Run 详情返回 `analysis_result_json.chart_qc_0603_result`。
- [ ] Run 详情返回或可计算 stale 状态。
- [ ] 前端按 `result_schema_version` 分支。
- [ ] 新增 0603 结果组件。
- [ ] 展示重新生成地图控件和解释文案。
- [ ] 展示地图概览。
- [ ] 展示四类汇总。
- [ ] 展示 stale 提示。
- [ ] Run 列表 outcome 标签支持 `issue/review_needed/ok`。
- [ ] 0603 导出禁用或显示暂不支持文案。

验收：

- UI 可以跑 0603。
- UI 可以看地图。
- UI 可以区分 issue 和 review_needed。
- 重建地图开关真实生效。
- 导出不会生成空报告误导用户。

### Phase 5：真实病例验证

- [ ] 使用最近 0519 run 的同一病例跑 0603。
- [ ] 首次运行：生成地图 + 质控。
- [ ] 第二次运行：复用地图 + 质控。
- [ ] 第三次运行：重建地图 + 质控。
- [ ] 检查旧 run stale 提示。
- [ ] 抽查 10 条代表性规则。
- [ ] 核查所有 issue 的证据。
- [ ] 核查 review_needed 没被计入 issue。
- [ ] 导出入口不可用或有明确文案。
- [ ] 导出验证报告。

验收：

- 0603 端到端跑通。
- 结果比 0519 更清楚。
- 不确定项不伪装成明确缺陷。
- 坏话术为 0。

## 8. 测试清单

后端：

- `_select_loaded_skill_path` 能分到 0603 路径。
- 0603 不新增 runtime adapter。
- finalize 保留 0603 `result_schema_version`。
- finalize 写入 `chart_qc_0603_result`。
- `_build_case_runtime_options` 透传 `rebuild_medical_record_map`。
- `CODE` 重复报错。
- 空规则默认 PASS。
- `NAME` 不参与判断。
- 0603 ID 前缀隔离。
- 0519 result policy 不改写 0603。
- `review_needed` 全链路保持。
- `na` 全链路保持。
- 白名单外，单纯 not_found 不得判高可信 absent issue。
- 疑似相关召回命中时降级 uncertain/review_needed。
- `issue` 无证据降级。
- quote 用全文校验。
- quote 不命中降级。
- doc_id 不存在降级。
- stale payload 判断。

前端：

- 0603 skill 可选择。
- result_schema_version 分支正确。
- 地图重建控件可见。
- 地图重建开关能传到后端。
- 解释文案可见。
- 地图概览可见。
- 四类 counts 正确。
- stale badge 可见。
- outcome 标签支持 issue/review_needed/ok。
- 0603 导出禁用或提示暂不支持。

E2E：

- 生成地图运行。
- 复用地图运行。
- 重建地图运行。
- 坏话术扫描。
- issue 证据抽查。
- review_needed/na 状态保持。

## 9. 非目标

不做：

- 通用开源 Agent skill 包。
- Marketplace 安装。
- 新 runtime adapter。
- 新 stale DB 字段。
- 0603 第一版导出。
- 规则编辑器。
- 病历地图手工编辑。
- 多版本地图。
- 用户可见 hash / schema version。
- 跨医院模板平台。
- 全量确定性计算。
- 病例 PDF 入知识库。
- 校准分类器置信度平台。
- 跨表稳定 section_ref 系统。

## 10. 最小完成标准

- [ ] 0603 发布为标准 yxdp2 skill。
- [ ] 使用 `clinical_case` adapter。
- [ ] 在 `_select_loaded_skill_path` 早分叉。
- [ ] finalize_run 带 guard 承载 0603 主结果。
- [ ] 主结果写入 `analysis_result_json.chart_qc_0603_result`。
- [ ] `result_schema_version = chart_qc_0603_v1`。
- [ ] `rebuild_medical_record_map` 可传到 GraphState。
- [ ] Excel `检查规则` 是唯一执行依据。
- [ ] 空规则默认 PASS。
- [ ] 当前病历地图可生成/复用/覆盖。
- [ ] 地图有当前地图内稳定 `doc_id`。
- [ ] 地图 inventory 有 `present/absent/uncertain` 与代理置信度说明。
- [ ] uncertain 只使用真实可得信号或 0603 轻量疑似召回。
- [ ] 白名单外，单纯 not_found 不得判高可信缺失 issue。
- [ ] `review_needed/na` 全链路可见。
- [ ] `issue` 有可落地证据。
- [ ] quote 用全文校验。
- [ ] 地图覆盖后旧结果 stale。
- [ ] 前端四类汇总正确。
- [ ] Run 列表 outcome 不误导。
- [ ] 导出不输出空报告。
- [ ] 真实病例端到端通过。

## 11. 一句话

v5 保留 v4 的最小 B 路，但把两个会静默失效的点钉死：finalize 必须带 guard 搬运 0603 主结果和 schema，runtime options 必须白名单透传重建开关。再加上保守的 uncertain 信号和导出割舍，0603 第一版才是真正可落地的干净链路。

