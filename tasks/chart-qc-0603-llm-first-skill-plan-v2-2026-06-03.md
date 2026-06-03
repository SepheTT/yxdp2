# 病历质控0603 LLM-first Skill 实施计划 v2

日期：2026-06-03  
目标 skill：病历质控0603  
基于：`chart-qc-0603-llm-first-skill-plan-2026-06-03.md` 与外部代码评审意见修订  
核心变化：把“干净”从规则包和输出契约扩展到运行时；补上防伪造缺陷守护；修正病历地图表定位。

## 0. v2 总结

0603 可以做，而且应当新建，不应继续在 0519 上打补丁。

但 v1 计划有一个危险点：它把“新 skill”主要定义在规则包、病历地图存储和结果契约上，运行时仍可能复用 0519 的复杂路径。如果 0603 继续经过 `inspection_scope`、检查字段映射、formal_qc、短窗口证据选择等旧链路，那么 0519 的问题会重新渗回来。

v2 的核心结论：

> 0603 第一版走一条新的极简判断路径：输入只允许来自 CODE / NAME / 检查规则 / 当前病历地图；输出只允许 pass / issue / na / review_needed；明确缺陷必须有可落地证据，否则降级为需人工复核。

## 1. 已确定原则

### 1.1 产品原则

1. 0603 是新的标准 yxdp2 业务 skill，不是 0519 的升级补丁。
2. Excel 是规则源文件，不是运行时每次直接读取的文件。
3. `CODE` 是质控编号。
4. `NAME` 只用于展示，不参与判断。
5. `检查规则` 是唯一执行依据。
6. `检查规则` 为空，默认 `PASS`，不调用 LLM。
7. 第一版 LLM-first，但不是无约束 LLM。
8. 用户只看到一份当前病历地图，不做多版本、hash、版本选择。
9. 结果必须说人话。
10. 不确定就 `review_needed`，不要伪装成 `issue`。

### 1.2 运行时原则

0603 第一版必须绕开 0519 的问题运行时。

允许复用：

- 标准 skill run 创建、排队、状态流转。
- OCR/PDF 解析。
- 文书切分的底层结果，作为生成病历地图的输入。
- LLM client。
- 前端通用 run 页面能力。

不允许复用到 0603 判断路径里：

- 0519 的 `formal_qc` 路由。
- 0519 的 `inspection_scope` 注入。
- 0519 的“检查字段”参与判断。
- 0519 的 520 字符证据窗口。
- 0519 的 `insufficient_info -> issue` 投影策略。
- 0519 的“未找到可支持通过依据”fallback 文案。

0603 判断器输入必须是：

- `CODE`
- `NAME`
- `检查规则`
- 当前病历地图中的文书清单和相关文书
- 必要的病例摘要和低置信告警

## 2. v2 对评审 P0/P1 的采纳

### 2.1 P0-1：0603 新建极简判断路径

采纳。

第一版新增独立 runner，建议命名：

- `chart_qc_0603_runner.py`
- 或在现有 skill reasoning 节点中通过 `skill_key == chart_qc_0603` 分派到独立函数。

这个 runner 不走 0519 的 reasoning unit 机制。

建议链路：

```text
standard skill run
  -> parse_pdf / OCR
  -> ensure_current_medical_record_map
  -> load chart_qc_0603 rule pack
  -> chart_qc_0603_runner
  -> postprocess_0603_results
  -> generate standard report
```

0603 runner 内部：

```text
for each rule:
  if check_rule empty:
    return PASS
  select relevant docs from medical_record_map
  call LLM with CODE + NAME + check_rule + docs
  validate structured output
  convert invalid / unverifiable issue to review_needed
```

验收红线：

- 0603 prompt 中不得出现“检查字段”作为执行依据。
- 0603 prompt 中不得出现 `inspection_scope` 生成内容。
- 0603 判断不得读取 0519 的 `field_hints` 作为结论依据。
- 0603 不得把 `insufficient_info` 投影成 `issue`。

### 2.2 P0-2a：防止 LLM 为满足 problem_items 编造缺陷

采纳。

v1 只要求 `issue` 必须有 `problem_items`，这个约束不够。LLM 可能为了满足 schema 编造一个看起来具体的问题。

v2 改为：

`issue` 必须满足以下条件之一：

1. `problem_items` 引用了真实存在的 `doc_id`，并且 `quote` 能在对应文书文本中找到。
2. `problem_items` 是文书缺失类问题，且来自高置信 `document_inventory` 缺失判断。
3. `problem_items` 是结构化字段缺失类问题，且字段抽取器明确返回该字段缺失，并能说明检查来源。

如果不满足：

- 将 `issue` 降级为 `review_needed`。
- `review_reason` 写明：自动质控未能把具体问题落到可验证证据。

第一版不建设复杂证据系统，但必须做最小校验：

- `doc_id` 必须存在。
- `quote` 非空时必须能在该文书文本中命中，允许去空白后的宽松匹配。
- 文书缺失类必须读取地图中的 inventory 置信状态。

### 2.3 P0-2b：防止文书分类错误导致假缺失

采纳。

“缺少出院记录”这类结论 100% 依赖病历地图的文书清单。若地图本身低置信或切分不稳，不能直接报 `issue`。

文书缺失判断规则：

| 地图状态 | 0603 结果 |
| --- | --- |
| 文书清单高置信，明确不存在必需文书 | `issue` |
| 文书清单低置信，或存在疑似未分类文书 | `review_needed` |
| 文书存在但内容无法验证规则 | `review_needed` |
| 文书存在且内容支持规则 | `pass` |

地图需要暴露：

- `inventory_confidence`
- 每类文书的 `present / absent / uncertain`
- `unclassified_or_low_confidence_docs`
- 低置信告警

输出示例：

- `不符合：缺少出院记录。`
- `需人工复核：病历地图未能稳定识别出院记录，不能自动判定该文书缺失。`

### 2.4 P1：病历地图表定位修正

采纳。

`case_medical_record_maps` 的正当理由不是“避开 hash”，因为现有 `case_document_sections` 已经能作为内部缓存。新表的正当理由是：

> 保存面向质控的派生事实地图，而不是替代 section 缓存。

因此 v2 修改：

- `case_medical_record_maps` 不重存完整文书全文。
- `map_json.documents` 保存文书引用、类型、标题、页码、置信度、告警、摘要。
- runner 需要全文时，通过 `section_ref` 从 section bundle 读取。

建议 `map_json.documents`：

```json
{
  "doc_id": "doc_001",
  "section_ref": {
    "source": "case_document_sections",
    "section_id": "section_001"
  },
  "doc_type": "admission_record",
  "display_name": "入院记录",
  "page_start": 2,
  "page_end": 4,
  "confidence": 0.88,
  "text_preview": "患者因...",
  "warnings": []
}
```

MVP 如果为了开发速度临时把全文快照放进 `map_json`，必须写入 `known_limits.md`，并标记为后续去重技术债。默认实现仍建议不重存全文。

### 2.5 P1：地图覆盖后旧结果过期

采纳，但不引入多版本。

规则：

- 重新生成当前病历地图后，该病例旧的 0603 结果不再视为当前有效结果。
- UI 上旧 run 可以保留历史记录，但应显示“该结果基于旧病历地图，已过期，请重新运行”。
- 当前结果页默认展示最新地图之后产生的 0603 run。

实现不需要用户可见版本号。

最小实现：

- `case_medical_record_maps.updated_at` 已存在。
- 0603 run 结果记录 `medical_record_map_updated_at_at_run` 或 `medical_record_map_built_at`。
- 展示旧 run 时，如果该时间早于当前地图 `updated_at`，标记 stale。

这不是版本管理，只是避免旧证据引用指向已覆盖地图。

## 3. 0603 结果状态

0603 新 skill 使用四类状态：

- `pass`：符合。
- `issue`：明确不符合。
- `na`：不适用。
- `review_needed`：需人工复核。

与 0519 历史兼容口径不同，0603 不再把“不确定”计入明确不符合。

汇总展示：

```json
{
  "pass": 10,
  "issue": 4,
  "na": 3,
  "review_needed": 5
}
```

守护规则：

- `review_needed` 不应被 `apply_guardrails` / `bind_evidence` 强制改成 `blocked`。
- `review_needed` 与现有的 `needs_plan` 不是一回事，不能混用。
- `review_needed` 表示“需要人工核对事实或文书”，不是“需要治疗计划”。

## 4. 规则源和规则包

### 4.1 Excel 读取

读取字段：

- `CODE`
- `NAME`
- `检查规则`

处理规则：

- `CODE` 为空：报错。
- `CODE` 重复：报错。
- `NAME` 为空：允许，展示 fallback 到 `CODE`。
- `检查规则` 为空：默认 `PASS`。
- `检查规则` 非空：进入 LLM-first 判断。

### 4.2 不直接复制 0519 构建脚本

0519 构建脚本存在大量 0519 专属硬编码，例如冻结规则编号集、期望计数、0519 专用映射。0603 可以参考结构，但不能直接复制后小改。

0603 构建脚本必须：

- 不依赖 `EXPECTED_RULE_CODES_0519`。
- 不依赖 0519 期望规则数量。
- 新增 `CODE` 重复校验。
- 明确写入 `execution_rule = 检查规则`。
- 明确写入 `display_name = NAME`。

建议脚本：

- `scripts/build_chart_qc_0603_package.py`
- `scripts/publish_chart_qc_0603_skill.py`

## 5. 当前病历地图

### 5.1 表定位

`case_medical_record_maps` 是质控用派生事实表，不是 OCR 文本仓库，也不是 section 缓存替代品。

建议字段：

- `case_id`：主键。
- `status`：`ready` / `building` / `failed`。
- `map_json`：派生事实地图。
- `warnings_json`：整体告警。
- `source_run_id`：最后一次生成地图的 run。
- `error_text`：失败原因。
- `updated_by_user_id`。
- `created_at`。
- `updated_at`。

不做：

- 多版本表。
- 用户可见版本号。
- hash 选择。
- 历史地图回滚。

### 5.2 地图内容

第一版地图内容：

- 文书 inventory。
- 文书引用。
- 文书类型。
- 文书页码范围。
- 文书置信度。
- 文书摘要或 preview。
- 低置信告警。
- 基本病例特征。

示例：

```json
{
  "documents": [
    {
      "doc_id": "doc_001",
      "section_ref": {
        "source": "case_document_sections",
        "section_id": "section_001"
      },
      "doc_type": "admission_record",
      "display_name": "入院记录",
      "page_start": 2,
      "page_end": 4,
      "confidence": 0.88,
      "text_preview": "患者...",
      "warnings": []
    }
  ],
  "document_inventory": {
    "出院记录": {
      "state": "absent",
      "confidence": 0.92,
      "doc_ids": []
    },
    "入院记录": {
      "state": "present",
      "confidence": 0.88,
      "doc_ids": ["doc_001"]
    },
    "麻醉记录": {
      "state": "uncertain",
      "confidence": 0.45,
      "doc_ids": []
    }
  },
  "possible_case_features": {
    "has_surgery": true,
    "has_anesthesia": false,
    "has_death": false,
    "has_transfusion": false
  },
  "warnings": [
    "部分文书类型识别置信度较低"
  ]
}
```

### 5.3 生成和复用

运行参数：

```json
{
  "rebuild_medical_record_map": false
}
```

行为：

- `true`：重新生成并覆盖当前地图，再跑 0603。
- `false` 且地图存在：复用当前地图。
- `false` 且地图不存在：自动生成当前地图。

前端文案必须直接解释：

- “重新生成病历地图：重新 OCR/识别文书并覆盖当前地图。”
- “使用当前病历地图：直接基于当前已保存的病历地图质控。”

## 6. LLM-first 判断器

### 6.1 输入选择

每条规则输入：

- `CODE`
- `NAME`
- `检查规则`
- 当前病历地图 document inventory
- 地图 warnings
- 相关文书全文
- 病例摘要

相关文书选择应简单透明：

- 第一版可按规则文本中的文书名匹配 inventory。
- 匹配不到时，给 LLM 病例摘要 + 全部文书清单 + 少量最可能相关文书。
- 不使用 0519 的 evidence selector 短窗口。
- 对段落存在性类规则，优先给完整文书，不截短窗口。

### 6.2 输出 schema

```json
{
  "code": "3.1.1",
  "status": "pass | issue | na | review_needed",
  "summary": "一句话结论",
  "problem_items": [
    {
      "label": "缺少出院记录",
      "type": "missing_document",
      "evidence_refs": [
        {
          "kind": "document_inventory",
          "doc_type": "出院记录",
          "inventory_state": "absent",
          "confidence": 0.92
        }
      ]
    }
  ],
  "evidence_refs": [
    {
      "kind": "document_quote",
      "doc_id": "doc_001",
      "quote": "..."
    }
  ],
  "review_reason": "",
  "human_message": "缺少出院记录。"
}
```

### 6.3 后处理守护

后处理顺序：

1. 空 `检查规则` 强制 `pass`。
2. 非空规则解析 LLM 输出。
3. 校验 status 是否在允许枚举中。
4. 校验 `issue` 是否有可落地证据。
5. 校验引用 `doc_id` 是否存在。
6. 校验 `quote` 是否能在文书文本中命中。
7. 校验文书缺失类是否来自高置信 inventory。
8. 不满足则降级为 `review_needed`。
9. 拦截坏话术并重写为人话。

坏话术包括：

- “未找到可支持”
- “通过的依据”
- “证据不足”
- “信息不足”
- “无法确认是否符合”

重写原则：

- 能落到明确缺陷：说具体缺陷。
- 不能落到明确缺陷：说需人工复核原因。

## 7. 前端范围

### 7.1 Skill 入口

展示：

- 病历质控0603
- 类型：病历质控
- 简介：基于当前病历地图和质控规则进行病历质量评价

### 7.2 Case 运行页

需要展示：

- “重新生成病历地图”复选框。
- 当前病历地图状态：无 / 已生成 / 生成失败。
- 当前病历地图更新时间。
- 文书数量概览。
- 解释文案。

文案必须直接写在控件旁，不放到隐藏帮助里。

### 7.3 病历地图概览

展示：

- 文书类型。
- 文书标题。
- 页码范围。
- 置信度。
- 告警。

不做：

- 手工改文书类型。
- 多版本对比。
- 地图回滚。

### 7.4 结果页

汇总：

- 符合。
- 不符合。
- 不适用。
- 需人工复核。

明细：

- `CODE`
- `NAME`
- `检查规则`
- 结论
- 具体问题或复核原因
- 引用文书
- 引用原文
- 如果 run 已过期，显示“该结果基于旧病历地图，建议重新运行”

## 8. 实施阶段

### Phase 0：代码路径确认和样例冻结

- [ ] 固定 0603 Excel 规则源。
- [ ] 统计 `CODE`、`NAME`、`检查规则`。
- [ ] 统计空 `检查规则`。
- [ ] 选择最近真实病例作为 E2E 样例。
- [ ] 明确 0603 runner 不走 0519 formal_qc / inspection_scope。
- [ ] 记录可复用的底层节点：OCR、section 生成、LLM client。

验收：

- 有规则源审计 JSON。
- 有运行时隔离说明。

### Phase 1：0603 规则包和发布

- [ ] 新建 0603 package 目录。
- [ ] 新建 0603 build 脚本。
- [ ] 新建 0603 publish 脚本。
- [ ] 实现 `CODE` 重复报错。
- [ ] 实现空 `检查规则` 默认 PASS。
- [ ] 确保 `NAME` 不参与判断。
- [ ] 不复制 0519 的冻结编号校验。

验收：

- 0603 能作为标准 skill 发布。
- 前端能看到 0603。

### Phase 2：当前病历地图

- [ ] 新建 `case_medical_record_maps`。
- [ ] 实现生成/读取/覆盖。
- [ ] map_json 不默认重存全文。
- [ ] map_json 引用 section 文本。
- [ ] inventory 带 `present / absent / uncertain` 和 confidence。
- [ ] 地图覆盖后旧 0603 run 标记 stale。

验收：

- 同一病例只有一份当前地图。
- 重新生成覆盖地图。
- 旧结果可识别为过期。

### Phase 3：独立 LLM-first runner

- [ ] 新建 0603 runner。
- [ ] 0603 runner 只读规则包和当前病历地图。
- [ ] 实现 LLM prompt。
- [ ] 实现结构化输出 schema。
- [ ] 实现 evidence_refs 校验。
- [ ] 实现 document_inventory 置信度守护。
- [ ] 实现坏话术拦截。
- [ ] 实现 `review_needed` 不被 guardrails 阻断。

验收：

- `issue` 必须有可落地证据。
- 低置信 inventory 缺失不得报明确缺陷。
- 不确定项进入 `review_needed`。
- 0603 结果中不出现 0519 坏话术。

### Phase 4：前端页面

- [ ] 运行页显示重新生成地图控件。
- [ ] 控件旁显示解释文案。
- [ ] 显示地图状态和更新时间。
- [ ] 显示地图概览。
- [ ] 结果页显示四类汇总。
- [ ] 结果明细显示证据和复核原因。
- [ ] 过期结果显示提示。

验收：

- 用户能从 UI 选择 0603 并运行。
- 用户能理解是否重新生成地图。
- 用户能区分不符合和需人工复核。

### Phase 5：端到端验证

- [ ] 使用最近 0519 run 的同一份病例跑 0603。
- [ ] 跑一次生成地图 + 质控。
- [ ] 跑一次复用地图 + 质控。
- [ ] 跑一次重新生成地图 + 质控。
- [ ] 核查 10 条代表性规则。
- [ ] 核查所有 `issue` 是否有可落地证据。
- [ ] 核查所有 `review_needed` 是否没有被计为明确缺陷。
- [ ] 导出验证报告。

验收：

- 0603 能端到端跑通。
- 结果比 0519 更清楚、更诚实。
- 明确缺陷能说清楚缺什么。
- 不确定项不伪装成明确缺陷。

## 9. 后续确定性计算迭代

第一版 LLM-first，但不排斥直接复用低风险确定性逻辑。

可直接考虑移植：

- 空规则默认 PASS。
- 高置信文书 inventory 的必需文书齐全判断。
- 已有稳定字段抽取可支撑的首页字段检查。

后续优先程序化：

1. 急会诊 10 分钟时限。
2. 死亡病例讨论 1 周内完成。
3. 病程记录间隔。
4. 首页入院时间、出院时间、住院天数一致性。
5. 病程记录相似度。
6. 必需文书清单。

替换原则：

- 有稳定输入再计算。
- 算法输出输入值、阈值、差值、结论。
- 算不出来就是 `review_needed`。

## 10. 测试计划

后端单测：

- Excel 编译。
- `CODE` 重复报错。
- 空规则默认 PASS。
- `NAME` 不参与判断。
- 0603 runner 不读取 `inspection_scope`。
- `issue` 无证据降级 `review_needed`。
- 引用不存在 doc_id 降级 `review_needed`。
- quote 不命中降级 `review_needed`。
- 低置信文书缺失降级 `review_needed`。
- 高置信文书缺失可判 `issue`。
- `review_needed` 不被 guardrails blocked。
- 地图覆盖后旧 run stale。

前端测试：

- 0603 可选择。
- 地图重建控件可见。
- 控件解释文案可见。
- 四类汇总正确。
- 明确缺陷和需人工复核标签不同。
- 旧结果过期提示可见。

端到端测试：

- 真实病例首次运行。
- 真实病例复用地图运行。
- 真实病例重建地图运行。
- 导出结果检查坏话术为 0。
- 抽查 issue 证据可落地。

## 11. 非目标

本轮不做：

- 通用开源 Agent skill 包。
- Marketplace 安装。
- 规则编辑器。
- 病历地图手工编辑。
- 多版本地图。
- hash / schema version 用户概念。
- 跨医院模板平台。
- 全量确定性计算。
- 把病例 PDF 放入知识库。

## 12. 最小完成标准

- [ ] 0603 作为标准 yxdp2 skill 发布。
- [ ] 规则来自 Excel。
- [ ] `检查规则` 是唯一执行依据。
- [ ] 空规则默认 PASS。
- [ ] 0603 runner 与 0519 判断运行时隔离。
- [ ] 当前病历地图单一当前态。
- [ ] 地图 inventory 有置信度。
- [ ] 低置信缺失不报明确 `issue`。
- [ ] `issue` 有可落地证据。
- [ ] `review_needed` 独立展示。
- [ ] 前端可选择是否重新生成地图。
- [ ] 地图覆盖后旧结果标记过期。
- [ ] 真实病例端到端跑通。
- [ ] 坏话术不再出现。

## 13. 一句话

0603 可以先 LLM-first，但必须是“干净运行时 + 当前病历地图 + 可验证缺陷 + 诚实复核”的 LLM-first；不能只是把 0519 换个名字、换个输出壳。

