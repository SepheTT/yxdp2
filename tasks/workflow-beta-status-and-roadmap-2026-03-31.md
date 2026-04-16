# Workflow Beta 现状与后续开发路线图（2026-03-31）

> 状态：Beta 主链路已完成，可进入内部试用
> 日期：2026-03-31
> 关联：
> - [workflow-skill-orchestration-plan.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/workflow-skill-orchestration-plan.md)
> - [skill-studio-plan.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/skill-studio-plan.md)

---

## 1. 这份文档的目的

这不是最初那份“从 0 到 1”的方案文档，而是当前阶段的 **状态总结 + 继续开发建议**。

它回答 3 个问题：

1. 现在这套 workflow 已经做到什么程度，是否可用
2. 如果暂时不继续开发，当前版本能否开始试用
3. 如果后面恢复开发，下一步最值得做什么，最终目标又是什么

---

## 2. 当前结论

### 2.1 一句话结论

当前 workflow 功能已经达到：

- **可用**：是
- **适合内部 Beta / 灰度试用**：是
- **仍有明显产品化增强空间**：是
- **存在必须马上补的主链路缺口**：否

### 2.2 当前最合理的动作

如果没有强烈的新功能需求，**不建议立刻继续堆大功能**。

更合理的顺序是：

1. 让内部用户真实试用
2. 收集 bug / friction / 误解点
3. 再按反馈做一轮小的 polish / bugfix

换句话说，当前状态已经从“继续补主链路”进入“先验证、再定下一阶段”的阶段。

---

## 3. 当前已完成能力

以下能力已经实现，并且构成了当前 workflow beta 的完整主链路。

### 3.1 Workflow Skill 基础能力

- `runtime_mode='workflow'` 的 Skill 创建、保存、发布、运行已打通
- 发布时会冻结子 Skill 版本
- 运行时会做子 Skill 可访问性校验
- workflow run 支持父子 run 结构
- `workflow_trace` 已落库并在主要页面可读
- system workflow / system skill 已具备免安装运行语义

### 3.2 Authoring 能力

- 可创建 `user` 和 `system` 两类 workflow
- 支持：
  - 主流程线性编排
  - 单个终端 condition
  - YES / NO 两个线性分支
- 支持保存版本、发布版本、版本切换
- 有未保存修改时，切版本 / 返回 / 刷新 / 浏览器后退都已有保护
- 已有误删保护、误发布保护、还原到已保存版本能力

### 3.3 Canvas 能力

- 已引入 React Flow 画布
- 支持：
  - 画布结构预览
  - 画布内插入点
  - 画布节点内常见编辑动作
  - 节点检查器
  - 节点巡检
  - 路径聚焦
  - 画布-first 的一部分编排体验
- 已支持从 catalog 拖拽到画布插入点生成步骤

### 3.4 Runtime / Observability

- workflow run 可在编辑器里以 runtime overlay 形式投到画布上
- 已支持最近 run 选择和运行中自动刷新
- 主要入口都能看到 workflow trace：
  - Chat run history
  - general task detail
  - scheduled task detail
  - admin audits
  - legacy run page

### 3.5 Variable Mapping v1

- step 可配置可选 `output_key`
- 模板已支持：
  - `{{prev_output}}`
  - `{{steps.<node_id>.output}}`
  - `{{steps.<node_id>.status}}`
  - `{{steps.<node_id>.error}}`
  - `{{steps.<node_id>.json.<path>}}`
  - `{{vars.<output_key>}}`
  - `{{vars.<output_key>.json.<path>}}`
- 前端校验、后端校验、运行时解析已闭环
- trace 中也已带 `output_key`

### 3.6 Studio / Return Path / Hardening

- Skill Studio 列表、过滤、返回链路已经统一
- Flow / Prompt / AI Create / Eval 的 `returnTo` 语义已硬化
- 未保存保护、危险操作确认、回跳链路净化都已补上
- 已有一轮 regression coverage 和 launch polish

---

## 4. 当前版本的能力边界

虽然当前版本已经可用，但它仍然是 **Beta**，不是完整的“通用工作流平台”。

### 4.1 当前明确支持的能力

- 线性主流程
- 单个终端条件分支
- YES / NO 两个线性分支
- 文本输入输出链路
- 轻量变量映射和 JSON 字段提取
- 画布 + 检查器的 authoring 体验

### 4.2 当前明确不支持的能力

- 通用 DAG
- 多条件节点任意组合
- merge 后继续公共后缀
- 并行分支
- 循环
- workflow 嵌套 workflow
- 复杂 schema mapper
- 完整字段级拖拽映射 UI
- 运行态时间线回放
- 市场化 / 模板中心 / 导出导入

### 4.3 对当前版本的合理预期

应该把当前版本理解为：

- 一个 **可实际使用的内部 workflow beta**
- 一个 **已经有较强 authoring 能力的可视化编排器**
- 一个 **仍然需要真实使用反馈来决定下一阶段投入方向** 的版本

不应该把它理解为：

- 面向所有复杂场景的通用流程引擎
- 已经完成产品化打磨的最终形态

---

## 5. 当前阶段建议的工作方式

### 5.1 如果暂时不继续开发

这是完全合理的。

建议直接进入：

1. 内部试用
2. checklist 验收
3. 收集真实 bug / friction / 使用困惑

当前版本已经足够支持这一步。

### 5.2 如果后续恢复开发

建议不要随机挑功能做，而是按优先级往下推进。

后续开发目标应分成两个层次：

- **第一层：Beta 后续增强**
- **第二层：更完整的 workflow 产品化**

---

## 6. 后续开发优先级

以下优先级是基于当前实际代码状态、现有能力边界、以及投入产出比给出的建议。

### P0：试用反馈驱动的小修小补

这是最优先的，不一定要单独立项，但应该作为下一步的默认动作。

目标：

- 修真实试用暴露的问题
- 收口误解文案
- 修边角交互和状态异常
- 视情况补 1 到 2 个 smoke / e2e

建议形式：

- 一个小的 `workflow beta bugfix bundle`

这是“最值得做”的下一步，但它不是新能力开发，而是产品稳态建设。

### P1：变量映射 v2

这是当前最值得继续增强的功能方向之一。

原因：

- 现在已经有 v1 的 `output_key + template token + json path`
- 但真实使用里，用户会很快碰到“会写，但不好配”“能引用，但不够直观”的问题
- 这是离当前代码基础最近、收益也最直接的增强点

建议范围：

- 更强的 token picker
- 更清楚的“当前可引用上游”可视化
- JSON path 辅助与路径预览
- 更直观的 alias 冲突提示
- 更好的引用关系展示

明确暂不建议：

- 一上来做完整 schema mapper
- 一上来做复杂表达式语言

### P2：运行态画布回放 / 时间线

当前已经有 runtime overlay，但还不算完整的“运行工作台”。

下一步如果继续做，最值得补的是：

- 画布上完整执行路径回放
- 明确的 step timeline
- 当前执行节点与已完成节点的更清晰视觉层次
- 从 trace 直接跳转到对应 runtime 细节

这条线的价值在于：

- 把 workflow 从“能运行”升级成“更容易调试和解释”

### P3：更强的 canvas-first 编排

当前已经有：

- 拖拽到插入点
- 节点动作
- 检查器

但还不是彻底的 canvas-first。

如果继续推进，这条线建议做：

- 更自然的拖拽排布
- 画布中直接创建 condition
- 更直接的 lane 级操作
- 更好的图内批量编辑体验

这条优先级低于变量映射 v2 和运行态回放，因为当前 authoring 已经足够可用。

### P4：产品化增强

这些都值得做，但不属于当前最优先：

- workflow 模板
- 导入导出
- 分享 / 市场 / 模板中心
- 更细的权限或协作模型

### P5：更通用的流程表达力

这是更远期的方向：

- 多条件节点
- merge 后继续公共后缀
- 并行分支
- 循环
- 更通用的 DAG

这类能力不适合在当前 beta 还没经过一轮真实试用前就继续推进。

---

## 7. 建议的最终目标

建议把最终目标拆成两个版本去理解，而不是直接追求“一次做完”。

### 7.1 近期目标：Workflow 内部可用正式版

目标定义：

- 内部团队可以稳定创建、编辑、发布、运行 workflow
- 能看 trace、能解释执行结果、能定位大部分问题
- 变量引用够用，误操作保护足够
- Studio 和主要入口体验一致

达到这个目标时，不要求：

- 通用 DAG
- 模板市场
- 复杂 mapper

### 7.2 中长期目标：可产品化的 Workflow Studio

更完整的终局应当是：

- 画布-first 编排成为主入口
- 变量/字段映射不再依赖手写 token
- 运行态回放与调试体验成熟
- 可沉淀 workflow 模板
- 可分享、可导出、可推广
- 再决定是否进入更通用 DAG / 并行 / 循环能力

---

## 8. 推荐的后续实施顺序

如果未来恢复开发，建议按下面顺序排。

### 路线 A：保守稳态路线

1. 内部试用
2. bugfix / polish bundle
3. 变量映射 v2
4. 运行态回放

这条路线最稳。

### 路线 B：偏产品增强路线

1. 内部试用
2. 变量映射 v2
3. canvas-first 继续增强
4. 运行态回放

这条路线更偏 authoring 体验。

### 不建议的路线

不建议下一步直接做：

- 通用 DAG
- 并行执行
- 复杂字段级 UI 映射器
- 市场化 / 模板中心

因为这些会明显提高复杂度，但当前 beta 还没有经过一轮真实试用反馈。

---

## 9. 何时应该重新启动开发

满足以下任一条件，就值得重新开下一轮开发：

1. 内部试用中出现了反复影响主链路的问题
2. 多个用户都反馈变量映射 v1 不够易用
3. 多个用户都反馈 runtime overlay 不够解释性
4. 多个用户都把主要痛点集中在画布 authoring 而不是运行结果

如果没有这些明确信号，暂时不继续加功能也是合理的。

---

## 10. 当前建议

**当前建议只有一句话：**

先把现有版本当成 **可用的 workflow beta** 去试用，而不是继续默认追加新功能。

如果后面恢复开发，优先级建议是：

1. bugfix / polish
2. 变量映射 v2
3. 运行态回放
4. 更强的 canvas-first

这比直接跳到更通用 DAG 或复杂 mapper 更符合当前项目阶段。
