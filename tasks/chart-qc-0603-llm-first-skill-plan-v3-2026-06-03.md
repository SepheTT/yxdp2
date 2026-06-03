# 病历质控0603 LLM-first Skill 实施计划 v3

日期：2026-06-03  
目标 skill：病历质控0603  
基于：v2 计划与第二轮代码级/运行时级严格评审修订  
当前结论：以 v3 为准。

## 0. v3 关键决策

第二轮评审指出：v2 虽然要求 0603 新建极简 runner，但 runner 之后的共享链路仍可能把 `review_needed` / `na` 吞掉、降级、改写或计数丢失。也就是说，0603 的成败不只在 runner，而在 runner 前后的整条运行链。

v3 明确拍板：

> 0603 第一版选择 B 路：独立瘦结果链。

含义：

- 复用标准 skill run 壳：创建 run、排队、进度、状态、错误记录。
- 复用底层输入能力：OCR/PDF 解析、文书切分结果、LLM client。
- 不复用 legacy findings 后段：`aggregate_findings`、`generate_report`、legacy `review_service` counts、0519 result policy、bind_evidence 对 finding 的二次改写。
- 0603 输出自己的 `chart_qc_0603_result` 结构，由 0603 API/前端视图直接消费。

这样做比 A 路更干净：不需要把 `review_needed/na` 强塞进所有旧 enum 和 legacy report bucket，也不会影响 0519。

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

## 2. v3 对第二轮评审的采纳

### 2.1 P0-1：review_needed/na 全链路不走 legacy findings

采纳。

v2 写“review_needed 独立展示”，但现有 legacy 后段只认识旧 finding 类型，可能把新状态改成 `error`、`insufficient`、丢计数或被前端忽略。

v3 决策：

- 0603 不把逐项质控结果投影成 legacy `findings` 作为主结果。
- 0603 直接写入独立结果 payload，例如 `report.chart_qc_0603` 或 `result_json.chart_qc_0603_result`。
- 前端 0603 页面直接读取该结构展示四类汇总。
- legacy findings 可选生成一个兼容摘要，但不能作为 0603 主展示和主 API 合同。

验收：

- `review_needed` 经完整 run 后仍是 `review_needed`。
- `na` 经完整 run 后仍是 `na`。
- 四类 counts 来自 0603 结果 payload，不来自 legacy `review_service` findings counts。
- 0603 结果不经过 0519 的 public result policy。

### 2.2 P0-2：第一版采用代理置信度，不伪造精确置信度

采纳并收窄。

现有文书切分并不产出校准过的分类置信度，也没有 `present/absent/uncertain` 三态。v2 把这些写得像现成能力，这是不准确的。

v3 决策：

第一版不建设完整分类置信度系统，只做可解释的代理置信度：

- `present`：文书类型由明确标题、强匹配标题或高可信分类规则得到。
- `absent`：在当前地图中未找到该文书，且不存在低置信/未分类/疑似相关文书。
- `uncertain`：存在未分类文书、疑似相关文书、切分告警、标题弱匹配、同义文书无法归并，或 OCR/切分失败。

不输出伪精确的 `0.45` 这类置信度，除非实现真的能解释其来源。

建议字段：

```json
{
  "state": "present | absent | uncertain",
  "confidence_level": "high | medium | low",
  "confidence_reason": "标题精确命中出院记录",
  "doc_ids": ["doc_001"],
  "warnings": []
}
```

文书缺失判定：

- `state=absent` 且 `confidence_level=high`：可以报 `issue`。
- `state=uncertain` 或 `confidence_level!=high`：只能报 `review_needed`。

### 2.3 P0-3：运行时隔离必须逐点落地

采纳。

v3 不再只写“runner 不走 formal_qc”，而是列出实际绕开的旧链路：

- 不使用 `run_reasoning_units` 的 0519 unit 执行逻辑。
- 不使用 `checkpoint_evidence_selector` 的 520 字符短窗作为 0603 证据输入。
- 不使用 `formal_qc` / `document_field_hints_v1` 作为 0603 判断器。
- 不使用 `rule_gate_v2` 改写 0603 结果。
- 不使用 legacy `bind_evidence` 覆盖 0603 的 `review_needed`。
- 不使用 0519 `chart_qc_0519_result_policy`。

0603 可以在 worker/adapter 里分叉：

```text
standard run shell
  -> parse_pdf / OCR
  -> build or reuse sections
  -> ensure_current_medical_record_map
  -> run_chart_qc_0603
  -> persist_chart_qc_0603_result
  -> finalize run
```

是否仍经过现有固定 Graph，需要 Phase 0 代码探查后定具体接线；但验收标准不变：0603 主结果不得被 legacy findings 后段改写。

### 2.4 P0-4：0603 前缀隔离

采纳。

0603 规则、unit、outcome、result key 必须使用 `chart_qc_0603` 前缀，不能复制 0519 的 `chart_qc_0519_*`。

验收：

- 0603 result payload 中不出现 `chart_qc_0519_` 前缀。
- 0519 public result policy 对 0603 结果原样返回或完全不执行。

### 2.5 P1：section_ref 不稳定，地图需自带稳定 doc 身份和 quote 快照

采纳并保持简单。

现有 section 只有数组 index，不是稳定 ID。地图如果只引用 section index，重建后证据展示容易断。

v3 决策：

- 地图生成时分配稳定的 `doc_id`，只在当前地图内稳定。
- 证据引用保存 `doc_id`、页码范围、文书类型、短 quote 快照。
- 不重存全文，但允许保存必要短 quote，保证旧结果展示不立刻断裂。
- 地图覆盖后旧结果标记 stale。

这是对“不重存全文”的小幅让步，不是做多版本地图。

### 2.6 P1：stale 需要 run 侧快照时间戳

采纳。

新增或利用 run 结果 payload 记录：

- `medical_record_map_built_at`
- `medical_record_map_updated_at_at_run`

前端比较：

- 如果 run 记录的地图时间早于当前 `case_medical_record_maps.updated_at`，显示“该结果基于旧病历地图，建议重新运行”。

不引入用户可选版本。

### 2.7 P2：文档修正 apply_guardrails 说法

采纳。

现代码里没有对应的 `apply_guardrails.py` 节点。v3 改为实际需要防的点：

- `bind_evidence`
- `rule_gate_v2`
- legacy canonical map
- legacy report counts
- 0519 result policy

## 3. 0603 独立瘦结果链

### 3.1 主结果结构

0603 主结果建议存为：

```json
{
  "skill_key": "chart_qc_0603",
  "medical_record_map": {
    "status": "ready",
    "built_at": "2026-06-03T...",
    "stale": false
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
      "status": "issue",
      "human_message": "缺少出院记录。",
      "problem_items": [
        {
          "label": "缺少出院记录",
          "type": "missing_document",
          "evidence_refs": [
            {
              "kind": "document_inventory",
              "doc_type": "出院记录",
              "inventory_state": "absent",
              "confidence_level": "high",
              "confidence_reason": "文书清单高可信，未发现出院记录"
            }
          ]
        }
      ],
      "evidence_refs": [],
      "review_reason": "",
      "source": "llm_first",
      "candidate_for_deterministic": false
    }
  ]
}
```

### 3.2 与 legacy report 的关系

为了不破坏现有通用 run 列表，0603 可以生成一个简短 legacy summary：

- run 状态：success / failed。
- 总体摘要：0603 已完成，详见 `chart_qc_0603_result`。
- legacy findings：可为空，或只放一个摘要 finding。

但 0603 详情页和 API 主消费方必须读取 `chart_qc_0603_result`，不能依赖 legacy findings。

### 3.3 API 合同

最小新增/扩展：

1. Run 创建时支持：

```json
{
  "runtime_options": {
    "rebuild_medical_record_map": false
  }
}
```

2. Run 详情返回：

```json
{
  "chart_qc_0603_result": {},
  "medical_record_map_status": {
    "status": "ready",
    "updated_at": "...",
    "stale_for_this_run": false
  }
}
```

3. 当前地图读取：

```text
GET /api/v1/cases/{case_id}/medical-record-map
```

返回：

```json
{
  "case_id": "...",
  "status": "ready",
  "updated_at": "...",
  "documents": [],
  "document_inventory": {},
  "warnings": []
}
```

第一版不必做单独“重建地图”按钮 API；重建通过 0603 run option 触发即可。

## 4. 当前病历地图 v3

### 4.1 表定位

`case_medical_record_maps` 是派生事实地图，不是全文仓库。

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
  "quote_snapshots": [],
  "warnings": []
}
```

### 4.3 Inventory 对象

```json
{
  "出院记录": {
    "state": "absent",
    "confidence_level": "high",
    "confidence_reason": "当前文书清单已高可信识别，未发现出院记录",
    "doc_ids": [],
    "warnings": []
  },
  "麻醉记录": {
    "state": "uncertain",
    "confidence_level": "low",
    "confidence_reason": "存在未分类文书，且病例可能涉及手术/操作",
    "doc_ids": [],
    "warnings": ["存在疑似麻醉相关未分类文书"]
  }
}
```

### 4.4 代理置信度规则

第一版只做简单、可解释、保守规则：

高可信 present：

- 标题精确命中。
- 现有 section type 明确。
- 文书开始位置和标题行合理。

uncertain：

- 未分类文书存在。
- 标题弱匹配。
- 文书被截断。
- 同一页有多个冲突标题。
- OCR 文本明显残缺。
- 规则需要的文书类型在地图中没有，但存在疑似相关文本。

高可信 absent：

- 当前病例 PDF 已完整解析。
- 文书清单整体无低置信告警。
- 该文书类型无 present/uncertain。
- 没有未分类文书可能对应该类型。

## 5. 0603 LLM-first 判断器

### 5.1 输入

每条规则输入：

- `CODE`
- `NAME`
- `检查规则`
- 当前地图 summary。
- document inventory。
- 相关文书全文或必要片段。
- 地图 warnings。

不输入：

- 检查字段。
- inspection_scope。
- 0519 field_hints。
- 0519 evidence selector 片段。

### 5.2 输出

状态：

- `pass`
- `issue`
- `na`
- `review_needed`

约束：

- `issue` 必须有可落地证据。
- `na` 必须说明不适用条件。
- `review_needed` 必须说明需要人工核对什么。
- `pass` 尽量给支持证据。

### 5.3 后处理

后处理必须执行：

- 空规则强制 PASS。
- status 枚举校验。
- 0603 前缀校验。
- `issue` evidence_refs 校验。
- doc_id 存在校验。
- quote 命中校验。
- inventory 缺失置信度校验。
- 坏话术拦截。

坏话术：

- “未找到可支持”
- “通过的依据”
- “证据不足”
- “信息不足”
- “无法确认是否符合”

如果 LLM 输出这些话，且无法落到具体缺陷，降级为 `review_needed` 并改写成人话。

## 6. 前端 v3

### 6.1 运行入口

0603 case 运行页展示：

- 重新生成病历地图复选框。
- 当前地图状态。
- 当前地图更新时间。
- 文书数量。
- 解释文案：
  - “重新生成病历地图：重新 OCR/识别文书并覆盖当前地图。”
  - “使用当前病历地图：直接基于当前已保存的病历地图质控。”

### 6.2 地图概览

展示：

- 文书类型。
- 文书标题。
- 页码范围。
- `confidence_level`。
- `confidence_reason`。
- warnings。

### 6.3 0603 结果页

0603 结果页读取 `chart_qc_0603_result`。

展示：

- 符合。
- 不符合。
- 不适用。
- 需人工复核。

明细：

- `CODE`
- `NAME`
- `检查规则`
- 结论。
- 具体缺陷或复核原因。
- 文书证据。
- quote 快照。
- stale 提示。

不使用 legacy findings counts 作为 0603 主汇总。

## 7. 实施阶段

### Phase 0：运行时路径定稿

- [ ] 确认 0603 选择 B 路：独立瘦结果链。
- [ ] 确认 0603 在代码中的实际分叉点：adapter、workflow、worker 或 runner。
- [ ] 列出 0603 要绕过的 legacy 节点：`aggregate_findings`、`generate_report`、`bind_evidence`、`rule_gate_v2`、0519 result policy。
- [ ] 确认标准 run 壳仍可复用：run 创建、排队、状态、错误、日志。
- [ ] 确认 0603 主结果存放位置。
- [ ] 固定 Excel 规则源。
- [ ] 固定一份真实病例作为 E2E 样例。

验收：

- 有一份运行时路径说明。
- 能明确指出 0603 主结果不会被 legacy findings 后段改写。

### Phase 1：规则包和前缀隔离

- [ ] 新建 0603 package。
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
- [ ] 生成当前地图。
- [ ] 复用当前地图。
- [ ] 重新生成并覆盖当前地图。
- [ ] 地图生成稳定 `doc_id`。
- [ ] inventory 支持 `present/absent/uncertain`。
- [ ] inventory 支持 `confidence_level` 和 `confidence_reason`。
- [ ] 证据保存页码范围和短 quote 快照。
- [ ] run 侧记录 `medical_record_map_built_at`。
- [ ] 地图覆盖后旧 run 标记 stale。
- [ ] 如果置信度是代理规则，在 known_limits 写清楚。

验收：

- 高可信缺失可报 issue。
- 低可信缺失只能 review_needed。
- 旧 run 可显示过期提示。

### Phase 3：0603 独立 runner 和瘦结果链

- [ ] 新建 0603 runner。
- [ ] 新建 0603 result schema。
- [ ] 新建 0603 prompt。
- [ ] runner 只读规则包和当前地图。
- [ ] runner 输出 `chart_qc_0603_result`。
- [ ] 不生成 legacy findings 作为主结果。
- [ ] 实现 `review_needed/na` 全链路保持。
- [ ] 实现 evidence_refs 校验。
- [ ] 实现 quote 命中校验。
- [ ] 实现 inventory 置信度守护。
- [ ] 实现坏话术拦截。

验收：

- `review_needed` 完整 run 后仍是 `review_needed`。
- `na` 完整 run 后仍是 `na`。
- `issue` 都有可落地证据。
- 低置信 inventory 缺失不报明确 issue。
- 不出现 0519 坏话术。

### Phase 4：前端和 API

- [ ] Run 创建支持 `rebuild_medical_record_map`。
- [ ] 新增当前地图读取 API。
- [ ] Run 详情返回 `chart_qc_0603_result`。
- [ ] Run 详情返回地图 stale 状态。
- [ ] 前端展示重新生成地图控件和解释文案。
- [ ] 前端展示地图概览。
- [ ] 前端展示四类汇总。
- [ ] 前端展示 stale 提示。
- [ ] 前端不使用 legacy counts 作为 0603 汇总。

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

- `CODE` 重复报错。
- 空规则默认 PASS。
- `NAME` 不参与判断。
- 0603 ID 前缀隔离。
- 0519 result policy 不改写 0603。
- `review_needed` 全链路保持。
- `na` 全链路保持。
- `issue` 无证据降级。
- quote 不命中降级。
- doc_id 不存在降级。
- low confidence inventory 缺失降级。
- stale 判断。

前端：

- 0603 skill 可选择。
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
- 规则编辑器。
- 病历地图手工编辑。
- 多版本地图。
- 用户可见 hash / schema version。
- 跨医院模板平台。
- 全量确定性计算。
- 病例 PDF 入知识库。
- 校准分类器置信度平台。

## 10. 最小完成标准

- [ ] 0603 发布为标准 yxdp2 skill。
- [ ] 0603 选择 B 路独立瘦结果链。
- [ ] 0603 主结果不经过 legacy findings 后段。
- [ ] Excel `检查规则` 是唯一执行依据。
- [ ] 空规则默认 PASS。
- [ ] 当前病历地图可生成/复用/覆盖。
- [ ] 地图有稳定 doc_id。
- [ ] 地图 inventory 有 `present/absent/uncertain` 与代理置信度说明。
- [ ] `review_needed/na` 全链路可见。
- [ ] `issue` 有可落地证据。
- [ ] 低置信缺失不报 issue。
- [ ] 地图覆盖后旧结果 stale。
- [ ] 前端四类汇总正确。
- [ ] 真实病例端到端通过。

## 11. 一句话

0603 不能只是“新 runner + 旧后段”。v3 选择独立瘦结果链，用最小的新链路保住 `review_needed`、`na`、可验证 `issue` 和当前病历地图这四个核心承诺。

