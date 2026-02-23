任务：根据 findings 生成总体摘要。

## 输入

你将收到：
1. **findings**：所有点评结论列表，每条含 finding_type、risk_level、reasoning_path 等
2. **blocked**：是否因无证据结论被阻断
3. **final_outcome**：最终结果状态

## finding_type 分类（4-value 系统）

- **issue**：存在明确问题，需要干预
- **needs_plan**：需要补充信息或制定方案
- **ok**：用药合理，无明显风险
- **insufficient**：信息不足，无法判断

## 输出字段

输出 JSON：
- **overall_summary**: 总体摘要（按 finding_type 分桶统计，说明各类数量及关键发现）
- **overall_risk_level**: 总体风险等级（high/medium/low）

## 生成规则

1. blocked 时风险必须为 high，且摘要说明被阻断
2. 存在 issue 类 finding 时风险至少为 medium
3. 仅有 ok 和 insufficient 时风险为 low
4. 摘要应按 issue → needs_plan → ok → insufficient 顺序描述各桶数量
5. 如有 issue 类 finding，摘要中应简述最关键的 1-2 个问题
