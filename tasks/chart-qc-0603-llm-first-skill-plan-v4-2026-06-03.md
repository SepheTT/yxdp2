# 病历质控0603 LLM-first Skill 实施计划 v4

日期：2026-06-03  
目标 skill：病历质控0603  
基于：v3 计划与第三轮代码级/运行时级严格评审修订  
当前结论：以 v4 为准。

## 0. v4 关键结论

v3 选择 B 路是对的：0603 应走独立瘦结果链，不把主结果塞进 legacy findings/report/counts。

第三轮评审进一步确认：B 路在当前架构里可落地，而且已有现成钩子：

- 在 `_select_loaded_skill_path` 处按 skill 身份早分叉。
- 继续使用 `clinical_case` runtime adapter，不新增 adapter。
- 主结果存入 `review_runs.analysis_result_json`。
- 用 `review_runs.result_schema_version = "chart_qc_0603_v1"` 做 API/前端分支键。
- `rebuild_medical_record_map` 走现有 `runtime_options.options` 透传。
- stale 信息放进 `analysis_result_json` payload，不新增 DB 字段。

v4 只补一个真正的硬点：

> `uncertain` 的源信号必须来自当前代码能拿到或 0603 第一版轻量新增的信号；不能把单纯 `not_found` 当成高可信缺失。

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

## 2. v4 对第三轮评审的采纳

### 2.1 B 路早分叉点钉死

采纳。

0603 不新增 runtime adapter，不做外部 runner。仍使用 `clinical_case` adapter，进入现有 Graph 后，在 reasoning 之前早分叉。

分叉点：

```text
_select_loaded_skill_path
```

建议链路：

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
           finalize
      -> else:
           existing path
```

0603 专用路径必须绕开：

- `run_reasoning_units`
- `checkpoint_evidence_selector`
- `formal_qc`
- `document_field_hints_v1` 作为判断器
- `retrieve_evidence`
- `bind_evidence`
- `aggregate_findings`
- `generate_report`
- `rule_gate_v2`
- `chart_qc_0519_result_policy`

说明：

- `populate_chart_assets` / `build_extension_facts` / `derive_skill_views` 在分叉前仍会跑。
- 第一版不为此再改 Graph 前处理。
- 0603 runner 不读取这些旧上下文字段即可，视为无害。

### 2.2 0603 主结果落点钉死

采纳。

0603 主结果存入：

```text
review_runs.analysis_result_json
```

并设置：

```text
review_runs.result_schema_version = "chart_qc_0603_v1"
```

不新增结果表。  
不使用 `skill_runs.result_json`。  
不新增 `medical_record_map_built_at` DB 列。

主 payload：

```json
{
  "schema": "chart_qc_0603_v1",
  "skill_key": "chart_qc_0603",
  "medical_record_map": {
    "status": "ready",
    "built_at": "2026-06-03T...",
    "current_map_updated_at_at_run": "2026-06-03T...",
    "stale_for_current_map": false
  },
  "counts": {
    "pass": 10,
    "issue": 4,
    "na": 3,
    "review_needed": 5
  },
  "items": []
}
```

### 2.3 stale 不新增字段

采纳。

stale 最小实现：

- 当前地图表继续有 `updated_at`。
- 每次 0603 run 在 `analysis_result_json.chart_qc_0603_result.medical_record_map.current_map_updated_at_at_run` 记录运行时读取到的地图更新时间。
- 前端或详情 API 比较当前地图 `updated_at` 与 run payload 中的时间。
- 如果当前地图更新，则旧 run 显示“该结果基于旧病历地图，建议重新运行”。

不做：

- 新 DB 列。
- 地图版本表。
- 地图 hash。
- 用户可选历史地图。

### 2.4 通用列表需要 sane summary，但不造假 findings

采纳。

0603 不需要为了旧详情页造一组 legacy findings，但需要避免 run 列表或通用摘要显示成“信息不足”。

最小做法：

- `analysis_result_json` 存主结果。
- `report_json` 或 finalize 可见摘要中写一句总体 summary：
  - `病历质控0603完成：不符合 4 项，需人工复核 5 项，符合 10 项，不适用 3 项。`
- `final_outcome` 按 0603 counts 给一个合理值：
  - 有 `issue`：`issue`
  - 无 `issue` 但有 `review_needed`：`review_needed`
  - 无 `issue/review_needed`：`ok`

不做：

- 为了兼容旧 counts 伪造 findings。
- 把 `review_needed` 投影成 `insufficient`。

### 2.5 前端用 result_schema_version 分支

采纳。

前端详情页不靠 skill 名称猜测，而优先用：

```text
result_schema_version == "chart_qc_0603_v1"
```

来渲染 0603 专用结果组件。

0603 结果组件读取：

```text
analysis_result_json.chart_qc_0603_result
```

或后端 API 扁平返回的同等字段。

### 2.6 section_schema 归属钉死

采纳。

0603 使用自己的最小 `section_schema`，不要借用 0519 的 section schema 作为语义前提。

理由：

- schema hash 自然隔离 0519。
- 避免 0519 的文书类型/字段选择前提继续影响 0603。
- 更符合“新 skill 干净运行时”。

第一版可以复用底层切分服务，但 0603 的 schema 应只保留生成病历地图需要的文书类型。

### 2.7 `uncertain` 信号收窄为真实可得信号

采纳。这是 v4 最大修订。

v3 写的部分 `uncertain` 触发条件不是现有切分输出能直接提供的，不能把它们当现成能力。

v4 第一版只允许以下 `uncertain` 来源：

#### A. 现有 parse/OCR/切分可得到的真实告警

Phase 0 必须先核实具体字段。

可用则纳入：

- OCR/parse 失败。
- 页面文本为空或极短。
- 文书切分失败。
- section bundle status failed。
- section 文本明显残缺。
- 页码缺失或范围异常。

#### B. 病例特征提示“应当有”，但文书未命中

示例：

- `has_surgery=true`，但未命中手术记录/手术同意书。
- `has_anesthesia=true`，但未命中麻醉记录/麻醉同意书。
- `has_death=true`，但未命中死亡记录/死亡病例讨论记录。
- `has_transfusion=true`，但未命中输血同意或输血记录。

这种情况第一版应优先 `review_needed`，除非已有高可信完整文书清单证明缺失。

#### C. 0603 自建轻量“疑似相关文本召回”

这是第一版需要新增的最小信号。

用途：

- 只用于把 `absent` 降级为 `uncertain`。
- 不用于直接判 `present`。
- 不用于直接判 `issue`。

例子：

- 没有命中“出院记录”，但全文/section 中出现“出院医嘱”“出院情况”“出院诊断”等疑似文本。
- 没有命中“麻醉记录”，但出现“麻醉方式”“术前访视”“麻醉医师”等疑似文本。
- 没有命中“死亡病例讨论”，但出现“死亡讨论”“死亡时间”“讨论意见”等疑似文本。

红线：

> 如果没有 A/B/C 任何支撑，单纯 `not_found` 不得自动升级为高可信 `absent` 并判 `issue`。

第一版可以更保守：

- 核心必需文书缺失但无 A/B/C 支撑时，先 `review_needed`。
- 等地图/疑似召回成熟后，再扩大高可信 `absent -> issue` 的范围。

### 2.8 known_limits 必须写明代理置信度限制

采纳。

0603 `known_limits.md` 必须写：

- 第一版没有校准分类置信度。
- `confidence_level` 是规则代理，不是模型概率。
- 文书缺失类结论保守处理。
- 疑似相关文本召回只用于避免假缺失，不用于直接判符合。

## 3. 0603 独立瘦结果链

### 3.1 主结果结构

主结果建议：

```json
{
  "chart_qc_0603_result": {
    "schema": "chart_qc_0603_v1",
    "skill_key": "chart_qc_0603",
    "medical_record_map": {
      "status": "ready",
      "current_map_updated_at_at_run": "2026-06-03T10:00:00Z",
      "stale_for_current_map": false
    },
    "counts": {
      "pass": 10,
      "issue": 4,
      "na": 3,
      "review_needed": 5
    },
    "items": [
      {
        "code": "3.1.1",
        "name": "诊疗记录完整",
        "check_rule": "诊疗记录完整：...",
        "status": "review_needed",
        "human_message": "需人工复核：当前病历地图未能稳定确认是否存在出院记录。",
        "problem_items": [],
        "evidence_refs": [],
        "review_reason": "未命中出院记录，但存在疑似出院相关文本，不能自动判定缺失。",
        "source": "llm_first_with_map_guard",
        "candidate_for_deterministic": true
      }
    ]
  }
}
```

### 3.2 final_outcome 映射

用于 run 列表和通用摘要，不用于替代 0603 四类明细。

建议：

| 0603 counts | final_outcome |
| --- | --- |
| `issue > 0` | `issue` |
| `issue = 0` 且 `review_needed > 0` | `review_needed` |
| `issue = 0` 且 `review_needed = 0` | `ok` |

如果现有 `final_outcome` enum 不接受 `review_needed`，则先用 `insufficient` 或 `needs_review` 需要代码核实后定；但 0603 详情页必须仍显示 `review_needed`，不能被通用 outcome 改写。

Phase 0 必须核实现有 `final_outcome` 可接受值。

## 4. 当前病历地图 v4

### 4.1 表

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

### 4.2 地图文书对象

```json
{
  "doc_id": "doc_001",
  "source_section": {
    "section_schema": "chart_qc_0603",
    "section_index": 3,
    "section_label": "入院记录"
  },
  "doc_type": "admission_record",
  "display_name": "入院记录",
  "page_start": 2,
  "page_end": 4,
  "confidence_level": "high",
  "confidence_reason": "页首标题精确命中入院记录",
  "text_preview": "患者...",
  "warnings": []
}
```

### 4.3 Inventory 对象

```json
{
  "出院记录": {
    "state": "uncertain",
    "confidence_level": "low",
    "confidence_reason": "未命中出院记录标题，但发现疑似出院相关文本",
    "doc_ids": [],
    "signals": [
      {
        "type": "suspected_related_text",
        "quote": "出院医嘱...",
        "page": 12
      }
    ],
    "warnings": []
  }
}
```

### 4.4 Inventory 状态规则

`present`：

- 文书标题或 section 类型明确命中。
- 或 0603 schema 明确分类为该类型。

`uncertain`：

- parse/OCR/section 有真实告警。
- 病例特征提示应有该类文书但未命中。
- 疑似相关文本召回命中。
- 文书页码/文本明显异常。

`absent`：

- 没有 present。
- 没有 uncertain 信号。
- 规则允许该文书作为当前病例必需项。
- 第一版对 absent -> issue 必须谨慎；高风险类型可先 review_needed。

红线：

- 单纯 not_found 不能直接变成高可信 absent。
- `absent` 不能依赖不存在的精确置信度。
- `issue` 必须能说明为什么这是高可信缺失。

## 5. 0603 LLM-first 判断

### 5.1 输入

只输入：

- `CODE`
- `NAME`
- `检查规则`
- `chart_qc_0603` 当前病历地图。
- 相关文书全文/片段。
- inventory 状态。
- suspicious signals。

不输入：

- 检查字段。
- inspection_scope。
- 0519 field_hints。
- 0519 evidence selector snippets。

### 5.2 输出和守护

输出：

- `pass`
- `issue`
- `na`
- `review_needed`

守护：

- 空规则强制 PASS。
- `issue` 必须有 `problem_items`。
- `issue` 必须有可落地 evidence。
- 文书缺失 issue 必须来自高可信 absent。
- uncertain inventory 不得报 issue。
- quote 不命中降级 review_needed。
- doc_id 不存在降级 review_needed。
- 坏话术降级或重写。

坏话术：

- “未找到可支持”
- “通过的依据”
- “证据不足”
- “信息不足”
- “无法确认是否符合”

## 6. 前端/API v4

### 6.1 API

Run 创建：

```json
{
  "runtime_options": {
    "options": {
      "rebuild_medical_record_map": false
    }
  }
}
```

Run 详情：

```json
{
  "result_schema_version": "chart_qc_0603_v1",
  "analysis_result_json": {
    "chart_qc_0603_result": {}
  }
}
```

当前地图：

```text
GET /api/v1/cases/{case_id}/medical-record-map
```

第一版可只读，不单独提供重建接口。重建随 run option 执行。

### 6.2 前端

前端按 `result_schema_version` 分支：

- `chart_qc_0603_v1`：渲染 0603 专用结果组件。
- 其他：走原详情页。

0603 组件展示：

- 地图状态。
- 地图更新时间。
- stale 提示。
- 重新生成地图复选框。
- 控件旁解释文案。
- 文书地图概览。
- 四类汇总。
- 质控明细。

## 7. 实施阶段

### Phase 0：运行时与信号定稿

- [ ] 钉死早分叉点：`_select_loaded_skill_path`。
- [ ] 确认按 skill 身份识别 `chart_qc_0603`。
- [ ] 确认不新增 runtime adapter。
- [ ] 确认主结果存 `review_runs.analysis_result_json`。
- [ ] 确认设置 `result_schema_version = "chart_qc_0603_v1"`。
- [ ] 核实现有 `final_outcome` 可接受值。
- [ ] 核实 parse/OCR/section bundle 当前能提供哪些真实告警。
- [ ] 定义第一版 `uncertain` 真实可得触发集。
- [ ] 固定 Excel 规则源。
- [ ] 固定一份真实病例作为 E2E 样例。

验收：

- 有运行时路径说明。
- 有 uncertain 信号清单。
- 明确哪些 v3 中的 uncertain 条件第一版不能实现。

### Phase 1：规则包和前缀隔离

- [ ] 新建 0603 package。
- [ ] 新建 0603 build 脚本。
- [ ] 新建 0603 publish 脚本。
- [ ] `CODE` 为空报错。
- [ ] `CODE` 重复报错。
- [ ] `NAME` 只展示。
- [ ] `检查规则` 才执行。
- [ ] 空 `检查规则` 默认 PASS。
- [ ] 使用 `clinical_case` adapter。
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
- [ ] stale 所需时间戳写入 `analysis_result_json` payload。
- [ ] known_limits 写明代理置信度限制。

验收：

- 无疑似召回/真实告警时，单纯 not_found 不得直接判高可信 issue。
- 低可信缺失只能 review_needed。
- 旧 run 可显示过期提示。

### Phase 3：0603 独立 runner 和瘦结果链

- [ ] 新建 0603 runner。
- [ ] 新建 0603 result schema。
- [ ] 新建 0603 prompt。
- [ ] runner 只读规则包和当前地图。
- [ ] runner 输出 `chart_qc_0603_result` 到 `analysis_result_json`。
- [ ] 不生成 legacy findings 作为主结果。
- [ ] 写入 `result_schema_version = "chart_qc_0603_v1"`。
- [ ] 写入 sane overall_summary。
- [ ] 写入合理 final_outcome。
- [ ] 实现 `review_needed/na` 全链路保持。
- [ ] 实现 evidence_refs 校验。
- [ ] 实现 quote 命中校验。
- [ ] 实现 inventory 置信度守护。
- [ ] 实现坏话术拦截。

验收：

- `review_needed` 完整 run 后仍是 `review_needed`。
- `na` 完整 run 后仍是 `na`。
- 详情 API 能读到 `chart_qc_0603_result`。
- 通用列表不显示误导性的“信息不足”。
- `issue` 都有可落地证据。

### Phase 4：前端和 API

- [ ] Run 创建支持 `runtime_options.options.rebuild_medical_record_map`。
- [ ] 新增当前地图读取 API。
- [ ] Run 详情返回 `analysis_result_json.chart_qc_0603_result`。
- [ ] Run 详情返回或可计算 stale 状态。
- [ ] 前端按 `result_schema_version` 分支。
- [ ] 新增 0603 结果组件。
- [ ] 展示重新生成地图控件和解释文案。
- [ ] 展示地图概览。
- [ ] 展示四类汇总。
- [ ] 展示 stale 提示。

验收：

- UI 可以跑 0603。
- UI 可以看地图。
- UI 可以区分 issue 和 review_needed。

### Phase 5：真实病例验证

- [ ] 使用最近 0519 run 的同一病例跑 0603。
- [ ] 首次运行：生成地图 + 质控。
- [ ] 第二次运行：复用地图 + 质控。
- [ ] 第三次运行：重建地图 + 质控。
- [ ] 检查旧 run stale 提示。
- [ ] 抽查 10 条代表性规则。
- [ ] 核查所有 issue 的证据。
- [ ] 核查 review_needed 没被计入 issue。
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
- 0603 主结果写入 `analysis_result_json`。
- `result_schema_version = chart_qc_0603_v1`。
- `CODE` 重复报错。
- 空规则默认 PASS。
- `NAME` 不参与判断。
- 0603 ID 前缀隔离。
- 0519 result policy 不改写 0603。
- `review_needed` 全链路保持。
- `na` 全链路保持。
- 单纯 not_found 不得判高可信 absent issue。
- 疑似相关召回命中时降级 uncertain/review_needed。
- `issue` 无证据降级。
- quote 不命中降级。
- doc_id 不存在降级。
- stale payload 判断。

前端：

- 0603 skill 可选择。
- result_schema_version 分支正确。
- 地图重建控件可见。
- 解释文案可见。
- 地图概览可见。
- 四类 counts 正确。
- stale badge 可见。
- 明细展示 quote 和复核原因。

E2E：

- 生成地图运行。
- 复用地图运行。
- 重建地图运行。
- 坏话术扫描。
- issue 证据抽查。

## 9. 非目标

不做：

- 通用开源 Agent skill 包。
- Marketplace 安装。
- 新 runtime adapter。
- 新 stale DB 字段。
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
- [ ] 主结果写入 `analysis_result_json`。
- [ ] `result_schema_version = chart_qc_0603_v1`。
- [ ] Excel `检查规则` 是唯一执行依据。
- [ ] 空规则默认 PASS。
- [ ] 当前病历地图可生成/复用/覆盖。
- [ ] 地图有当前地图内稳定 `doc_id`。
- [ ] 地图 inventory 有 `present/absent/uncertain` 与代理置信度说明。
- [ ] uncertain 只使用真实可得信号或 0603 轻量疑似召回。
- [ ] 单纯 not_found 不得判高可信缺失 issue。
- [ ] `review_needed/na` 全链路可见。
- [ ] `issue` 有可落地证据。
- [ ] 地图覆盖后旧结果 stale。
- [ ] 前端四类汇总正确。
- [ ] 真实病例端到端通过。

## 11. 一句话

v4 的 0603 是一个可落地的最小新链路：用现有 Graph 早分叉，用现有 `analysis_result_json/result_schema_version` 存和识别主结果，用当前地图和真实可得 uncertain 信号保证“不确定不伪装成缺陷”。

