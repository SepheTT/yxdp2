/**
 * 10 real-world Markdown artifact samples for round-trip testing.
 * Covers: headings, GFM tables, ordered/unordered lists, nested lists,
 * code blocks with language, Chinese text, blockquotes.
 */

export const samples: { name: string; markdown: string }[] = [
  {
    name: "1-headings",
    markdown: `# 一级标题

## 二级标题

### 三级标题

#### 四级标题

正文段落，包含**加粗**和*斜体*以及\`行内代码\`。
`,
  },
  {
    name: "2-gfm-table",
    markdown: `## 检查结果汇总

| 检查项 | 状态 | 说明 |
|--------|------|------|
| 患者姓名 | pass | 已填写完整 |
| 入院日期 | fail | 缺少时间部分 |
| 出院诊断 | pass | 诊断规范 |
| 医师签名 | na | 不适用 |
`,
  },
  {
    name: "3-ordered-list",
    markdown: `## 诊疗计划

1. 完善入院检查
2. 实验室检验
3. 影像学检查
4. 制定治疗方案
5. 术前准备
`,
  },
  {
    name: "4-unordered-list",
    markdown: `## 注意事项

- 按时服药
- 定期复查
- 保持良好作息
- 避免剧烈运动
`,
  },
  {
    name: "5-nested-list",
    markdown: `## 病历质控要点

1. 入院记录
   - 一般项目完整性
   - 主诉规范性
   - 现病史与主诉一致性
2. 病程记录
   - 首次病程及时性
   - 上级查房频次
   - 抢救记录完整性
3. 出院记录
   - 诊疗经过
   - 出院医嘱
`,
  },
  {
    name: "6-code-block",
    markdown: `## 配置示例

\`\`\`json
{
  "max_steps": 50,
  "timeout_seconds": 600,
  "allow_code_execution": true
}
\`\`\`

\`\`\`python
def check_rule(patient, rule):
    if rule.check(patient):
        return "pass"
    return "fail"
\`\`\`
`,
  },
  {
    name: "7-chinese-report",
    markdown: `# 住院病历质控审核报告

**患者姓名**：张三
**住院号**：13599801
**审核日期**：2026年3月27日

## 审核结论

本次审核共检查 203 项，其中通过 180 项，不通过 15 项，不适用 8 项。

### 主要问题

1. **入院记录**：主诉使用诊断名称代替症状描述
2. **首次病程记录**：鉴别诊断不够充分，仅列疾病名称未分析
3. **知情同意书**：手术同意书缺少患者签名日期
`,
  },
  {
    name: "8-blockquote",
    markdown: `## 规则引用

> 根据《病历书写基本规范》第十二条：
> 入院记录应在患者入院后24小时内完成。

> **注意**：24小时内入出院或24小时内入院死亡患者除外。

正常段落继续。
`,
  },
  {
    name: "9-mixed-complex",
    markdown: `# PPT 大纲：济南城市介绍

## 封面

**标题**：泉城济南 — 历史与现代的交融

## 目录

1. 历史底蕴
2. 自然风光
3. 美食文化

## 第一部分：历史底蕴

### 千年古城

济南有着 2600 多年的建城史，是国家历史文化名城。

| 时期 | 重要事件 |
|------|----------|
| 春秋 | 齐国属地 |
| 唐代 | 设济南府 |
| 明清 | 省会确立 |

### 名人辈出

- 辛弃疾：豪放派词人
- 李清照：婉约派词人
- 扁鹊：中医始祖

> "四面荷花三面柳，一城山色半城湖。" — 刘凤诰
`,
  },
  {
    name: "10-skill-output",
    markdown: `## 技能执行结果

**技能名称**：病历质控审核
**执行状态**：成功
**耗时**：125 秒

### 问题清单

| ID | 文书 | 字段 | 问题 | 证据 |
|----|------|------|------|------|
| CF-11 | 病案首页 | 出院时间 | 仅填写日期缺少时间 | "出院时间：2026-03-15" |
| AR-12 | 入院记录 | 主诉用词 | 使用诊断名称 | "主诉：确诊胆管细胞癌4天" |
| PR-15 | 首次病程 | 鉴别诊断 | 仅列疾病名称未分析 | "鉴别诊断：1.肝内胆管结石 2.肝脓肿" |

### 统计

- 总检查项：203
- 通过：180
- 不通过：15
- 不适用：8

\`\`\`json
{
  "total": 203,
  "pass": 180,
  "fail": 15,
  "na": 8
}
\`\`\`
`,
  },
];
