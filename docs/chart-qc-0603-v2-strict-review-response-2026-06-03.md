# 病历质控0603 v2 严格评审回应

日期：2026-06-03  
对应评审：病历质控0603 v2 严格评审  
对应新版计划：`tasks/chart-qc-0603-llm-first-skill-plan-v3-2026-06-03.md`

## 1. 总体回应

这轮评审成立。v2 的主要问题不是产品原则，而是低估了 runner 之外的共享链路：

- `review_needed` / `na` 在 legacy findings/report/counts/前端链路里没有稳定落点。
- 文书 inventory 的 `confidence` / `uncertain` 不是现有切分能力，需要明确作为交付物或降级为代理置信度。
- 只在 reasoning 步新建 runner，不能自动绕开前后处理里的 0519 假设。

因此 v3 不再维持“低成本复用共享后段 + 干净隔离”的矛盾组合，而是明确选择：

> B 路：0603 独立瘦结果链。

## 2. 已采纳决策

### 2.1 选择 B 路

v3 明确：

- 复用标准 run 壳、OCR/PDF 解析、文书切分底层结果、LLM client。
- 不复用 legacy findings 后段作为 0603 主结果。
- 不依赖 `aggregate_findings` / `generate_report` / legacy counts 展示 0603 结果。
- 0603 主结果使用独立 `chart_qc_0603_result` payload。

这样可以避免把 `review_needed/na` 加进所有旧 enum 和 legacy bucket，从而降低对 0519 的回归风险。

### 2.2 review_needed/na 全链路保持

v3 将其列入 Phase 3 验收：

- `review_needed` 完整 run 后仍是 `review_needed`。
- `na` 完整 run 后仍是 `na`。
- 四类 counts 来自 0603 result payload，不来自 legacy findings counts。

### 2.3 文书置信度收窄为代理置信度

v3 不再要求现有切分立刻产出校准置信度。

第一版采用可解释代理：

- `confidence_level`: `high | medium | low`
- `confidence_reason`: 可读原因
- `state`: `present | absent | uncertain`

规则：

- 高可信 absent 才能报明确 `issue`。
- uncertain 或低可信一律 `review_needed`。

如果后续要做真正校准置信度，再作为第二阶段能力。

### 2.4 稳定 doc 身份和 quote 快照

v3 接受评审对 `section_ref` 不稳定的担忧。

第一版地图：

- 生成当前地图内稳定 `doc_id`。
- 证据保存页码范围和短 quote 快照。
- 不重存全文。
- 地图覆盖后旧 run 标记 stale。

### 2.5 实指实际守护点

v3 删除“apply_guardrails”这类不准确说法，改为实际需要绕开的点：

- `bind_evidence`
- `rule_gate_v2`
- legacy canonical map
- legacy report counts
- 0519 result policy

## 3. v3 后仍保持的范围边界

为了不把 0603 第一版扩大成平台工程，v3 仍然不做：

- 通用开源 Agent skill 包。
- Marketplace 安装。
- 规则编辑器。
- 病历地图手工编辑。
- 多版本地图。
- 用户可见 hash/schema version。
- 跨医院模板平台。
- 全量确定性计算。
- 校准分类器置信度平台。

## 4. 下一轮评审重点

下一轮请重点看 v3 是否真正解决：

1. B 路瘦结果链是否在当前代码结构中可落地。
2. 0603 主结果是否完全避开 legacy findings 主链。
3. 代理置信度是否足以支撑“低可信不报缺失”。
4. 前端/API 是否完整支持 `chart_qc_0603_result`。
5. 真实病例验证是否能证明 `review_needed/na` 没被吞掉。

## 5. 当前文件

以 v3 为准：

```text
tasks/chart-qc-0603-llm-first-skill-plan-v3-2026-06-03.md
```

本回应：

```text
docs/chart-qc-0603-v2-strict-review-response-2026-06-03.md
```

