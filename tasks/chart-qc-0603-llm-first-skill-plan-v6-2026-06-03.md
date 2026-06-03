# 病历质控0603 LLM-first Skill 实施计划 v6

日期：2026-06-03  
目标 skill：病历质控0603  
基于：v5 计划与第五轮代码级/运行时级严格评审修订  
当前结论：以 v6 为准。

## 0. v6 关键结论

v5 已经补上写入侧：`finalize_run` 需要带 guard 写入 `chart_qc_0603_result` 和 `result_schema_version`。

第五轮评审继续指出两个必须修正的点：

1. 写入侧补了，读出侧没补。`get_review_detail` 当前不会把 `analysis_result_json.chart_qc_0603_result` surface 到 detail，前端仍拿不到主结果。
2. 早分叉点写错。要复用 `build_document_sections` 的结果，0603 应在 `derive_skill_views` 后的 `_select_skill_path` 分叉，而不是在 `_select_loaded_skill_path` 分叉。

v6 把这两点钉死：

- 0603 分叉点：`_select_skill_path`，即 `derive_skill_views` 之后。
- 0603 详情读出：`get_review_detail` 在 `result_schema_version == "chart_qc_0603_v1"` 时返回 `chart_qc_0603_result`。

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

## 2. v6 对第五轮评审的采纳

### 2.1 P0：get_review_detail 需要读出侧 guard

采纳。

v5 只补了写入侧：

- `finalize_run` 写入 `analysis_result_json.chart_qc_0603_result`
- `finalize_run` 保留 `result_schema_version = "chart_qc_0603_v1"`

但详情 API 当前会把 `analysis_result_json` 解析成本地 `analysis_result_payload`，然后只取固定键，例如 findings、table_batch_report、report。0603 的主结果没有被放进 detail。

v6 要求加对称读出 guard：

```python
chart_qc_0603_result = None
if str(run.get("result_schema_version") or "") == "chart_qc_0603_v1":
    candidate = analysis_result_payload.get("chart_qc_0603_result")
    if isinstance(candidate, dict):
        chart_qc_0603_result = candidate
```

并在 detail 中加入：

```python
"chart_qc_0603_result": chart_qc_0603_result
```

红线：

- 只在 `result_schema_version == "chart_qc_0603_v1"` 时生效。
- 不影响 0519。
- 不影响普通 case review。
- 不影响 table batch。

验收：

- DB 中有 `analysis_result_json.chart_qc_0603_result`。
- `GET review detail` 返回 `chart_qc_0603_result`。
- 前端 0603 组件能读到主结果。

### 2.2 P1：分叉点改为 _select_skill_path

采纳。

v5 写在 `_select_loaded_skill_path` 早分叉，这是错的。当前 Graph 中：

```text
route_loaded_skill_path
  -> _select_loaded_skill_path
  -> build_document_sections
  -> populate_chart_assets
  -> build_extension_facts
  -> derive_skill_views
  -> _select_skill_path
```

如果在 `_select_loaded_skill_path` 分叉，sections 还没有建好，0603 地图无法复用 section bundle。

v6 正确分叉点：

```text
_select_skill_path
```

也就是 `derive_skill_views` 之后。

需要改：

1. `_select_skill_path` 增加返回值：

```python
"chart_qc_0603"
```

2. `derive_skill_views` 的 `add_conditional_edges` map 增加：

```python
"chart_qc_0603": "ensure_current_medical_record_map"
```

3. 新增节点：

```python
ensure_current_medical_record_map
run_chart_qc_0603
```

4. 新增边：

```text
ensure_current_medical_record_map -> run_chart_qc_0603
run_chart_qc_0603 -> finalize
```

这样：

- sections 已生成，可用于地图。
- 0603 绕开 run_reasoning_units / run_skill_reasoning / retrieve_evidence / bind_evidence / aggregate_findings / generate_report。
- `populate_chart_assets` / `build_extension_facts` / `derive_skill_views` 已经跑过，但 0603 不读取它们作为判断依据即可。

### 2.3 P1：runtime option 需要端到端断言

采纳。

v5 已要求 `_build_case_runtime_options` 白名单加入 `rebuild_medical_record_map`。

v6 补充：

- 不能只测白名单函数。
- 必须有端到端测试，确认创建 run 后 GraphState 中可见：

```python
state["runtime_options"]["rebuild_medical_record_map"] is True
```

原因：

- 可能存在第二道 runtime options 装载或转换。
- 一条端到端断言最省事，也最能防静默丢失。

### 2.4 P2：quote 校验与复用地图取全文

采纳。

v5 已写 quote 校验必须取 section 全文，不用 preview。

v6 补充：

- 如果是当前 run 新生成地图，可以从当前 state 的 section bundle 取全文。
- 如果是复用已有地图，应从持久化的 `case_document_sections` 缓存按 `case_id + 0603 section_schema_hash` 取全文。
- 如果全文取不到，降级 `review_needed`。
- 展示时使用 quote 快照，不做二次全文校验。
- 地图覆盖后旧 run 用 stale 提示保护，不需要二次校验。

### 2.5 P2：外部 facade 第一版不支持 0603

采纳。

0603 第一版内部 UI/API 优先，不经外部 facade 返回。

原因：

- 外部 facade 可能绕过 `get_review_detail`，或走不同适配器。
- 第一版若外部暴露，可能再次出现“DB 有主结果但 facade 不返回”的问题。

v6 非目标加入：

- 0603 第一版不通过 external skill facade 暴露。

后续如要暴露，再单独适配外部输出契约。

### 2.6 P2：白名单内也要疑似锚词降级

采纳。

小白名单仍保留：

- 病案首页
- 入院记录
- 出院记录

但更保守：

白名单内如果命中任一疑似锚词，或有任何 parse/OCR/section 相关告警，也降级为 `review_needed`。

例子：

- 未命中“出院记录”标题，但全文出现“出院医嘱 / 出院诊断 / 出院情况”，不能报缺少出院记录，应 `review_needed`。
- 未命中“入院记录”标题，但全文出现“主诉 / 现病史 / 既往史”，不能报缺少入院记录，应 `review_needed`。
- 未命中“病案首页”标题，但首页字段样式或住院号/入出院时间明显存在，应 `review_needed`。

## 3. 0603 运行路径 v6

### 3.1 Graph 路径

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
  -> _select_skill_path
      -> if chart_qc_0603:
           ensure_current_medical_record_map
           run_chart_qc_0603
           finalize_run
      -> else:
           existing path
```

### 3.2 绕开的旧链路

0603 分支绕开：

- `run_reasoning_units`
- `run_skill_reasoning`
- `retrieve_evidence`
- `bind_evidence`
- `aggregate_findings`
- `generate_report`
- `rule_gate_v2`
- `chart_qc_0519_result_policy`

### 3.3 分支键

Phase 0 必须钉死分支键。

候选：

- `facts_contract_id`
- `primary_skill_id`
- loaded skill package metadata 中的 skill key

要求：

- 在 `_select_skill_path` 执行时已经可用。
- 能可靠识别 `chart_qc_0603`。
- 不靠展示名称。
- 不靠中文 skill name。

## 4. 写入与读出链路

### 4.1 写入

0603 runner 写：

```python
state["result_schema_version"] = "chart_qc_0603_v1"
state["chart_qc_0603_result"] = chart_qc_0603_result
state["report"] = {
    "final_outcome": "issue" | "review_needed" | "ok",
    "overall_summary": "...",
}
```

`finalize_run` guard 写：

```text
review_runs.result_schema_version
review_runs.analysis_result_json.chart_qc_0603_result
review_runs.final_outcome
review_runs.overall_summary
```

### 4.2 读出

`get_review_detail` guard 返回：

```json
{
  "result_schema_version": "chart_qc_0603_v1",
  "chart_qc_0603_result": {}
}
```

前端按 `result_schema_version` 分支并读取 `chart_qc_0603_result`。

### 4.3 外部 facade

第一版不支持。

如未来支持，需要：

- facade adapter 读取 `analysis_result_json.chart_qc_0603_result`
- 独立输出契约
- 独立验收

## 5. 当前病历地图 v6

### 5.1 存储

仍建议新增：

```text
case_medical_record_maps
```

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

### 5.2 section_schema

0603 使用自己的最小 section schema。

这会让 `case_document_sections` 对同一病例多缓存一份 0603 schema_hash 的切分结果。这个成本可接受，换来隔离。

### 5.3 quote 全文获取

地图存：

- `doc_id`
- `source_section.section_index`
- `source_section.section_schema = "chart_qc_0603"`
- 页码范围
- quote 快照

校验时：

- 新建地图：优先从当前 state section bundle 取全文。
- 复用地图：从持久化 `case_document_sections` 取 0603 schema_hash 对应 section 全文。
- 取不到全文：降级 `review_needed`。

展示时：

- 使用 quote 快照。
- 如果旧 run stale，显示 stale 提示。
- 不对旧 run 做二次全文校验。

## 6. uncertain 与小白名单 v6

### 6.1 小白名单

第一版核心必需文书白名单：

- 病案首页
- 入院记录
- 出院记录

### 6.2 白名单判 issue 条件

必须同时满足：

- 文书在白名单内。
- 当前地图整体 ready。
- parse/OCR/section 没有相关告警。
- 未命中疑似锚词。
- 该文书确实是当前住院病例无条件必需。

否则：

- `review_needed`

### 6.3 疑似锚词只降级不升级

疑似召回只用于：

- 把 `absent` 降级为 `uncertain`
- 进而输出 `review_needed`

不用于：

- 判 `present`
- 判 `issue`
- 判 `pass`

## 7. 前端/API v6

### 7.1 Run 创建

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

并通过端到端测试确认 GraphState 可读。

### 7.2 Run 详情

返回：

```json
{
  "result_schema_version": "chart_qc_0603_v1",
  "chart_qc_0603_result": {}
}
```

### 7.3 Run 列表和详情标签

补 outcome 标签：

- `issue`：不符合
- `review_needed`：需人工复核
- `ok`：未发现明确问题

### 7.4 导出

第一版禁用 0603 导出，或显示不可用文案：

```text
0603 结果请在详情页查看，导出将在下一版支持。
```

### 7.5 外部 facade

第一版不支持 0603。

如果用户通过外部 facade 调用 0603：

- 应返回明确错误或不暴露该 skill。
- 不返回空壳结果。

## 8. 实施阶段

### Phase 0：运行时、分支键、信号定稿

- [ ] 钉死分叉点：`_select_skill_path`。
- [ ] 确认 `facts_contract_id` / `primary_skill_id` / package skill key 哪个在 `_select_skill_path` 可用。
- [ ] 确认 0603 分支在 `derive_skill_views` 后、reasoning 前。
- [ ] 核实 `final_outcome` 可写自由值。
- [ ] 核实 parse/OCR/section bundle 当前能提供哪些真实告警。
- [ ] 实测真实病例中告警命中情况。
- [ ] 定义第一版 `uncertain` 真实可得触发集。
- [ ] 固定无条件核心必需文书小白名单。
- [ ] 固定 Excel 规则源。
- [ ] 固定一份真实病例作为 E2E 样例。

验收：

- 有运行时路径说明。
- 有写入 guard 设计。
- 有读出 guard 设计。
- 有 runtime options 端到端透传设计。
- 有 uncertain 信号清单。
- 有小白名单和锚词降级规则。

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
- 白名单内，命中疑似锚词或告警时也不得 issue。
- 低可信缺失只能 review_needed。
- quote 校验能回到 section 全文。
- 复用地图时能从 section 缓存取全文。
- 旧 run 可显示过期提示。

### Phase 3：0603 runner、Graph 分支、写入/读出 guard

- [ ] 新建 0603 runner。
- [ ] 新建 0603 result schema。
- [ ] 新建 0603 prompt。
- [ ] 在 `_select_skill_path` 增加 0603 分支。
- [ ] `derive_skill_views` conditional edge 增加 `chart_qc_0603 -> ensure_current_medical_record_map`。
- [ ] 增加 `ensure_current_medical_record_map` 节点。
- [ ] 增加 `run_chart_qc_0603` 节点。
- [ ] `ensure_current_medical_record_map -> run_chart_qc_0603`。
- [ ] `run_chart_qc_0603 -> finalize`。
- [ ] runner 只读规则包和当前地图。
- [ ] runner 写 `state["chart_qc_0603_result"]`。
- [ ] runner 写 `state["result_schema_version"] = "chart_qc_0603_v1"`。
- [ ] runner 写 `state["report"]["final_outcome"]`。
- [ ] runner 写 `state["report"]["overall_summary"]`。
- [ ] finalize_run 带 guard 写入 0603 result 和 schema version。
- [ ] get_review_detail 带 guard 返回 0603 result。
- [ ] 不生成 legacy findings 作为主结果。
- [ ] 实现 `review_needed/na` 全链路保持。
- [ ] 实现 evidence_refs 校验。
- [ ] 实现 quote 命中校验，且校验全文不是 preview。
- [ ] 实现 inventory 置信度守护。
- [ ] 实现坏话术拦截。

验收：

- DB 读回 `result_schema_version = chart_qc_0603_v1`。
- DB 读回 `analysis_result_json.chart_qc_0603_result`。
- 详情 API 返回 `chart_qc_0603_result`。
- `result_schema_version` 不被 finalize 覆盖。
- `review_needed` 完整 run 后仍是 `review_needed`。
- `na` 完整 run 后仍是 `na`。
- 通用列表不显示误导性的“信息不足”。
- `issue` 都有可落地证据。

### Phase 4：前端、API、runtime options

- [ ] `_build_case_runtime_options` 白名单加入 `rebuild_medical_record_map`。
- [ ] 测试 API 入参能到 GraphState top-level runtime_options。
- [ ] 新增当前地图读取 API。
- [ ] Run 详情返回 `chart_qc_0603_result`。
- [ ] Run 详情返回或可计算 stale 状态。
- [ ] 前端按 `result_schema_version` 分支。
- [ ] 新增 0603 结果组件。
- [ ] 展示重新生成地图控件和解释文案。
- [ ] 展示地图概览。
- [ ] 展示四类汇总。
- [ ] 展示 stale 提示。
- [ ] Run 列表 outcome 标签支持 `issue/review_needed/ok`。
- [ ] 详情页 outcome 标签支持 `issue/review_needed/ok`。
- [ ] 0603 导出禁用或显示暂不支持文案。
- [ ] 0603 不通过 external facade 暴露。

验收：

- UI 可以跑 0603。
- UI 可以看地图。
- UI 可以区分 issue 和 review_needed。
- 重建地图开关真实生效。
- 导出不会生成空报告误导用户。
- 外部 facade 不返回空壳 0603 结果。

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

## 9. 测试清单

后端：

- `_select_skill_path` 能分到 0603 路径。
- 0603 分支发生在 `derive_skill_views` 后。
- 0603 不新增 runtime adapter。
- finalize 保留 0603 `result_schema_version`。
- finalize 写入 `chart_qc_0603_result`。
- get_review_detail 返回 `chart_qc_0603_result`。
- `_build_case_runtime_options` 透传 `rebuild_medical_record_map`。
- `CODE` 重复报错。
- 空规则默认 PASS。
- `NAME` 不参与判断。
- 0603 ID 前缀隔离。
- 0519 result policy 不改写 0603。
- `review_needed` 全链路保持。
- `na` 全链路保持。
- 白名单外，单纯 not_found 不得判高可信 absent issue。
- 白名单内，疑似锚词命中也降级。
- 疑似相关召回命中时降级 uncertain/review_needed。
- `issue` 无证据降级。
- quote 用全文校验。
- 复用地图时从 section 缓存取全文。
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
- 详情 API 可读回 0603 主结果。

## 10. 非目标

不做：

- 通用开源 Agent skill 包。
- Marketplace 安装。
- 新 runtime adapter。
- 新 stale DB 字段。
- 0603 第一版导出。
- 0603 第一版 external facade 暴露。
- 规则编辑器。
- 病历地图手工编辑。
- 多版本地图。
- 用户可见 hash / schema version。
- 跨医院模板平台。
- 全量确定性计算。
- 病例 PDF 入知识库。
- 校准分类器置信度平台。
- 跨表稳定 section_ref 系统。

## 11. 最小完成标准

- [ ] 0603 发布为标准 yxdp2 skill。
- [ ] 使用 `clinical_case` adapter。
- [ ] 在 `_select_skill_path` 分叉。
- [ ] 分叉发生在 `derive_skill_views` 后。
- [ ] finalize_run 带 guard 承载 0603 主结果。
- [ ] get_review_detail 带 guard 返回 0603 主结果。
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
- [ ] 白名单内，疑似锚词命中也降级。
- [ ] `review_needed/na` 全链路可见。
- [ ] `issue` 有可落地证据。
- [ ] quote 用全文校验。
- [ ] 复用地图时可从 section 缓存取全文。
- [ ] 地图覆盖后旧结果 stale。
- [ ] 前端四类汇总正确。
- [ ] Run 列表 outcome 不误导。
- [ ] 导出不输出空报告。
- [ ] 外部 facade 不返回空壳结果。
- [ ] 真实病例端到端通过。

## 12. 一句话

v6 补齐 B 路最后两块：分叉在正确的位置，读出侧能拿到主结果。这样 0603 才真正做到：sections 已生成、旧 reasoning 后段被绕开、主结果写得进也读得回。

