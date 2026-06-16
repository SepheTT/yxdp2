# PPI-Single Agentic 输出契约

最终结果写入 `/output/result.json`，顶层结构如下：

```json
{
  "schema_version": "ppi_single_agentic_findings_v1",
  "records": [
    {
      "record_id": "RX20260526013",
      "patient": {
        "patient_id": "P20260526013",
        "name": "杨五",
        "sex": "男",
        "age": 30,
        "department": "消化内科",
        "diagnosis": "慢性胃炎伴烧心"
      },
      "drugs": [
        {
          "drug_name": "注射用泮托拉唑钠",
          "dose": 40,
          "dose_unit": "mg",
          "frequency": "qd",
          "route": "iv_drip",
          "duration_days": 3
        }
      ],
      "findings": [
        {
          "finding_id": "RX20260526013-ppi-indication-1",
          "dimension": "indication",
          "status": "needs_review",
          "risk_level": "medium",
          "conclusion": "当前诊断仅见慢性胃炎，未见已蒸馏知识库支持的 PPI 充分适应证，建议复核是否存在胃食管反流、溃疡、出血或化疗相关胃酸症状等依据。",
          "reasoning": "慢性胃炎本身未命中适应证概念；条件适应证要求化疗信号和胃黏膜损伤/出血/胃酸相关症状同时存在，本处方缺少化疗信号。",
          "evidence": [
            {
              "source_type": "guideline_negative_boundary_distillation",
              "doc_title": "PPI相关指南-知识库上传/质子泵抑制剂临床应用指导原则(2020年版).pdf",
              "page_no": 8,
              "paragraph_id": "sem_p8_9",
              "section": "4.6.1 肿瘤化疗 PPI 治疗原则",
              "quote_text": "4.6.1 治疗原则 ① 不建议常规化疗前的预防性使用质子泵抑制剂。"
            }
          ],
          "recommendation": "请补充或核对是否存在上消化道出血、溃疡、反流性食管炎、胃灼热/烧心、化疗相关胃黏膜损伤等诊断或病程依据。"
        }
      ]
    }
  ]
}
```

## 顶层字段

- `schema_version`: 固定为 `ppi_single_agentic_findings_v1`。
- `records`: 数组，每个元素对应一张处方或一条标准化记录。

## record 字段

- `record_id`: 必填，处方号或标准化生成的记录号。
- `patient`: 建议保留输入中的患者信息；缺失字段可省略或置空。
- `drugs`: 建议保留点评涉及的药品信息。
- `findings`: 必填数组。没有问题时可为空数组，并可在 record 上补充 `summary`。

## finding 字段

- `finding_id`: 必填，record 内唯一。
- `dimension`: 必填，允许值见 `review_dimensions.md`。
- `status`: 必填，允许值：
  - `reasonable`
  - `needs_review`
  - `unreasonable`
  - `insufficient_info`
  - `blocked`
- `risk_level`: 建议使用 `low`、`medium`、`high`。
- `conclusion`: 必填，一句话点评结论。
- `reasoning`: 非 `insufficient_info` / `blocked` 时必填，说明输入事实、工具命中和判断链路。
- `evidence`: 必填数组。`needs_review` / `unreasonable` 必须至少包含一条说明书、指南或文献原文证据。
- `recommendation`: 建议动作。

## evidence 字段

- `source_type`: 来源类型，如 `drug_label_kb_distillation`、`guideline_negative_boundary_distillation`、`table_cell`。
- `doc_title`: 说明书、指南或文献文件名。
- `page_no`: 页码；没有页码时可省略。
- `paragraph_id`: 段落 ID；没有段落 ID 时可省略。
- `section`: 章节；没有章节时可省略。
- `quote_text`: 原文依据。必须来自查询工具返回，不得改写。
- `ref_id`: **作为支撑证据（说明书/指南/文献原文，即同时带 `doc_title` + `quote_text`）时必填**——填查询工具/`resolve-lead` 返回的真实 evidence ref（可放在顶层 `ref_id` 或 `provenance.ref_id`）。**开启证据收敛（ECL）时，缺 `ref_id` 的支撑证据无法核对原文，会被收敛闸门 G3 判 `blocked`。** `table_cell`/`raw_value` 这类辅助证据不要求 `ref_id`（但它们不计入"有原文支撑"）。
- `source_chunk_id`: 可选，知识库 chunk ID。
- `retrieval_score`: 可选。

不要输出空证据壳，例如 `{"source_type": "kb"}`。

> **证据收敛（ECL）硬约束**：开启后，平台会对每条支撑证据按 `ref_id` 回知识库逐字核对——`quote_text` 必须是该 ref 原文的子串（G2）、`ref_id` 必须真实存在且 `doc_title` 一致（G3）、引用的知识门类要与点评维度相符（G4）。**核不过的是被剥除的那条证据（不再整条拦掉、保留同一 finding 的其它有效引用）**；剥完后按 G1 定性：① 指出问题的硬结论（`needs_review`/`unreasonable`）若没有任何有效原文支撑 → `blocked`；② 任意结论若**提供过**支撑证据但全部核不过 → `blocked`（`gate_reason=invalid_citation`，坏/伪造引用不软化）；③ `reasonable` 且**从未提供**任何可核验原文 → 降级为 `insufficient_info`（`gate_reason=G1_downgraded_unverified`，诚实标"未核实"而非假装通过）。所以**只引用 `resolve-lead`/查询工具真实返回的原文，逐字照抄、带上 `ref_id`**。
>
> **平台回写/保留字段（agent 一律不要自己写）**：开启 ECL 后平台会写①结果对象顶层 `evidence_convergence_summary`（`{status, finding_count, blocked_count, downgraded_to_insufficient_count, invalid_citation_count, evidence_stripped_count, gate_modified_count, degraded_count, verifier_model_purpose}`，`status` 三态 `passed` / `modified_present`（被降级或剥过证据但无 block）/ `blocked_present`；仅计数、无原文/处方）；②**每个 finding 上的 `evidence_convergence`**（剥证据审计 `stripped_evidence=[{reason, evidence_index, ref_id_hash}]`，平台保留字段——**agent 预置会被平台直接丢弃**）；③证据的 `support_strength`（复读员判定 direct/indirect_partial/related_only/unrelated）。这些都是平台收敛产物，调用方据此理解结果为何变化；agent 不要填写。

## provenance（翻书证据来源链，A3）

evidence 对象可带 `provenance` 字段，记录该证据的来源通道：

- `provenance.channel`：来源通道。
  - `search_kb_lead`：`search-kb` 返回的**线索**，不可直接作为证据；直接引用会被收敛闸门（A4 的 G6）拒绝。
  - `search_kb_resolved`：经 `resolve-lead` 把线索解析成的真实原文证据，可以引用。
- `provenance.resolved_from_lead_id`：该证据由哪个 `lead_id` 解析而来。
- `provenance.ref_id`：解析出的真实 evidence ref。

要把 `search-kb` 的线索变成可引用证据，必须 `resolve-lead --lead-id <lead_id>`，并使用其返回的、带 `provenance.channel=search_kb_resolved` 的证据。
