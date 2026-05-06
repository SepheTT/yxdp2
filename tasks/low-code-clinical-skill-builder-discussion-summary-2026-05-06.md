# Low-Code Clinical Skill Builder 讨论脉络总结

## 0. 文档目的

本文档用于帮助 Claude / 其他 reviewer 理解：为什么在 Artifact-First V0 之后，我们没有继续简单地扩展更多 hardcoded artifact blueprint，而是转向设计一个**医疗受控的低代码 Skill Builder**。

这不是新的执行计划。执行计划见：

- `tasks/low-code-clinical-skill-builder-v1-plan-2026-05-06.md`

本文档记录的是讨论过程、问题暴露、判断变化和最终方向。

## 1. 起点：Artifact-First V0 做了什么

V0 的目标是快速跑通：

```text
创建 skill
→ 用户上传病例 PDF
→ 后端生成 artifact
→ review_artifact 落库
→ 医生在 /skill-runs 页面看到结果
→ 可下载 Markdown / raw JSON 编辑 / confirm
```

V0 已经围绕以下能力展开：

- hardcoded artifact blueprints
- `from-blueprint` 创建可运行的 published dev skill
- `output_object_types_json=["review_artifact"]`
- `generate_artifact_from_blueprint`
- `review_artifact` 展示 / PATCH / export / confirm
- `/skill-runs/{runId}` 展示 artifact

V0 的意义不是最终产品形态，而是证明 artifact-first runtime 可以跑通。

## 2. 第一个重要问题：药历生成不像“审查项目”

在创建“主要药历生成”skill 时，用户发现当前 skill 框架很不适合药历生成。

典型问题：

- 药历不是一组“检查点”。
- 药历是一个完整产物，包含时间轴、治疗评价、用药建议、出院指导等结构化内容。
- 如果把每一条药历要求都塞进“审查项目 / 检查点”，会变得非常别扭。
- 类似“是否根据疗效、实验室指标、肝肾功能和不良反应提出建议”这种内容放在检查点里，不像最终产品结构。

由此形成的判断：

```text
不是所有 clinical skill 都是审查型。
很多 skill 的核心目标是生成 artifact，而不是输出 findings。
```

因此 artifact-first 是正确方向。

## 3. 第二个重要问题：每多一类产物是否都要写模板？

用户问：V0 有 4 个 hardcoded artifact blueprint，那以后每多一类产物是不是都要创建一个模板？

结论是：

```text
每多一种“产物形态”，需要一个 artifact template / blueprint。
但每多一个 skill，不应该从零写一套模板。
```

举例：

- `住院药历` 是一种产物形态，需要模板。
- `用药点评审查报告` 是一种产物形态，需要模板。
- `治疗方案综合评估` 是一种产物形态，需要模板。
- `脑卒中用药点评 skill` 不一定需要新产物模板，它可以复用 `medication_review_report`，只是换专科资产、关注药物、提示要求。
- `山东住院药历 skill` 也不需要新产物模板，可以复用 `inpatient_medication_record`。

由此形成的模型：

```text
artifact template = 产物骨架
skill = 某个场景下如何生成这个产物
input assets = 生成时参考什么材料
```

这说明 V0 的 hardcoded blueprint 只是临时方案，长期需要模板库 / 模板参数化。

## 4. 第三个重要问题：为什么不像 Coze / Dify 那样简单？

用户提出关键质疑：

> Coze / Dify 可以拖节点、写 prompt、连工作流，很快做一个智能体应用。为什么我们这套这么麻烦？

讨论后确认：

Coze / Dify 的优点：

- 用户容易理解。
- 拖拽节点、配置 prompt、连接工作流。
- 很灵活，用户能创作很多类型应用。

但 Coze / Dify 的问题：

- 每个 LLM 节点都依赖用户 prompt。
- 每个节点都可能漂移。
- 输入输出 schema 往往不够强。
- 很难天然继承医疗场景中的病例解析、结构化 facts、证据链、artifact、skill version、case_skill_run、audit。
- 用户要自己为稳定性负责。

因此我们不能简单复制 Coze / Dify。

最终判断：

```text
我们要做的不是“医疗版 Coze”，
而是“Coze-like UX + 受控医疗节点 + 现有 Skill Runtime”。
```

## 5. 第四个重要问题：模板选择是否仍然不够灵活？

用户进一步指出：

如果系统只让用户先选：

```text
住院药历
用药点评
治疗方案评估
用药重整
```

那本质上仍然只是模板生成器。超出模板的需求怎么办？

讨论后确定：

Skill Builder 不能只有模板模式，必须有两种入口：

```text
入口 A：从模板开始
入口 B：从空白工作流开始
```

模板模式：

- 快速成功。
- 适合常见临床药学产物。
- 用户填少量参数即可创建 skill。

自由工作流模式：

- 用户从节点库组合流程。
- 不局限于已有药历 / 点评模板。
- 但默认节点不是任意 prompt，而是受控医疗节点。

高级自定义 prompt：

- 可以存在。
- 但只能作为 admin / advanced mode 的 escape hatch。
- 不作为默认创作方式。

## 6. 第五个重要问题：原有医疗底座还能不能保留？

用户担心：如果做成节点式 Builder，会不会失去原来的医疗平台能力？

讨论结论：

必须保留，而且这是本系统区别于 Coze / Dify 的根本。

新 Builder 只负责创作层，不替换 runtime。

运行时仍然是：

```text
skill
→ skill_version
→ review_run
→ case_skill_run
→ parse / facts / retrieval / generation
→ review_artifact
→ 展示 / 下载 / confirm
```

也就是说：

```text
Builder UI 是新创作层。
Node Registry 是能力包装层。
Existing Skill Runtime 是执行底座。
```

不能另起一套 agent runtime。

## 7. 第六个重要问题：这些医疗节点现在存在了吗？

讨论中列出的节点包括：

- 病历解析节点
- 结构化事实抽取节点
- 用药时间轴节点
- 指南检索节点
- 药物问题识别节点
- 治疗方案评价节点
- 药历生成节点
- 报告拼装节点
- 证据绑定节点
- artifact 输出节点

用户追问：这些节点现在真的存在吗？

结论：

```text
能力有一部分存在，但不是 Builder 可用节点形态。
```

当前状态：

| 能力 | 当前是否存在 | 当前形态 |
|---|---:|---|
| 病历解析 | 已有 | `parse_pdf` / `chunk_and_index` LangGraph 节点 |
| 结构化事实抽取 | 已有 | `extract_patient_facts` / `extract_clinical_facts_v1` |
| 参考资料 / KB 检索 | 已有 | retrieval / KB / input assets |
| 证据绑定 | 已有 | `retrieve_evidence` / `bind_evidence` |
| artifact 输出 | V0 已有 | `generate_artifact_from_blueprint` + `persist_platform_document_outputs` |
| 报告拼装 | 部分已有 | `generate_report` / artifact renderer |
| 用药时间轴 | 不完整 | 可由 facts / prompt 生成，但没有标准节点 |
| 药物问题识别 | 部分已有 | skill reasoning / reasoning units / prompt |
| 治疗方案评价 | 部分已有 | 主要靠 prompt / skill 内容 |
| 药历生成 | V0 初步已有 | hardcoded blueprint + LLM generator |

因此 V1 的重点不是从零发明所有能力，而是：

```text
把散落的底层能力包装成 Node Registry。
```

## 8. 为什么不是继续做旧 V1 / V1.5 / V2 / V3

旧路线大概是：

```text
V1：NL → blueprint
V1.5：浏览器编辑器
V2：多模板 / artifact_template / 审查型兼容
V3：generation_strategy
```

讨论后认为这条路线有两个问题：

1. **NL → blueprint 容易变成研究问题**

   用户一句话生成一个稳定、合法、可复用的 artifact blueprint 很难。
   同一句“生成住院药历”可能每次生成不同 section schema，这对平台不稳定。

2. **它没有直接解决用户最关心的“像 Coze / Dify 一样简单创建 skill”**

   旧 V1 更像是自动生成 blueprint 的工程问题，不是创作体验问题。

因此新路线重排为：

```text
V1.0：Node Registry + 模板模式 Builder
V1.1：最小自由工作流模式
V1.2：资产绑定与 section 级配置
V1.3：保存为 skill + 运行预览闭环
V1.5：更好的编辑 / 下载体验
V2.0：artifact_template 表整合 + 模板管理后台
V2.5：审查型 skill artifact 化
V3.0：复杂 generation_strategy / diff / score / forward_plan
```
新 V1 不依赖旧 V1-V3 完成，只依赖 V0 runtime。

## 9. 最终形成的新方向

最终方向：

```text
医疗受控低代码 Skill Builder
```

它包含三层：

```text
Builder UI
  → 用户像搭应用一样创建 skill

Node Registry + Workflow Blueprint Compiler
  → 平台提供受控节点
  → 用户配置节点参数
  → 后端校验 workflow_blueprint

Existing Skill Runtime
  → skill_versions / review_run / case_skill_run / review_artifact
```

核心原则：

1. 用户不直接理解 `GraphState`。
2. 用户不直接手写大段系统 prompt。
3. 用户选择医疗节点，平台生成底层 prompt / schema / runtime 配置。
4. 每个节点有固定输入输出 schema。
5. 所有输出最终落 `review_artifact`。
6. skill 仍是发布和复用单位。
7. 自定义 prompt 只是高级 escape hatch。

## 10. 为什么这个方向比“继续加模板”更正确

继续加模板会导致：

```text
药历模板
点评模板
治疗评估模板
重整模板
监护模板
教育单模板
...
```

但用户如果提出一个新任务，仍然要等开发写模板。

低代码 Skill Builder 的目标是：

```text
常见任务：模板快速创建
非常见任务：自由工作流创建
高级任务：自定义 LLM 节点兜底
```

这样既能保持速度，又不会被模板限制死。

## 11. 当前关键取舍

### 11.1 不做完整拖拽画布

V1 初版不必做完整 Coze canvas。

可以先做：

```text
左侧节点列表
中间节点配置表单
右侧 artifact 预览
```

原因：

- 节点 schema 尚未稳定。
- 医疗用户未必需要复杂画布。
- 表单式 Builder 更快。

### 11.2 不让自由 prompt 成为默认

默认展示：

- 平台基础节点
- 医疗能力节点
- 组合模板节点

自定义 LLM 节点放高级模式。

### 11.3 不先做 `artifact_template` 表

V1 可先用代码 / JSON registry。

等模板稳定后，V2 再迁移到 `artifact_template` / 管理后台。

### 11.4 不先做审查型 artifact 化

审查型 skill 仍可走老路径。

V1 先解决“新 skill 怎么简单创作”。

## 12. 给 Claude 的理解重点

Claude review 时不要只从传统工程拆 PR 角度看。

需要理解：

1. 用户不是只要 artifact runtime，而是要低代码创作体验。
2. 用户明确对 Coze / Dify 的易用性有期待。
3. 用户也担心 Coze / Dify 的自由 prompt 不稳定。
4. 因此方案必须同时满足：
   - 容易创建
   - 不被模板限制死
   - 不变成自由 prompt 泥潭
   - 保留医疗 runtime 和 skill 能力
5. Node Registry 是把现有散落能力产品化的关键，不是从零造一堆节点。
6. 旧 V1-V3 不是废弃，而是被重新排序。

## 13. 一句话总结

我们从 Artifact-First V0 走到 Low-Code Clinical Skill Builder，不是因为 V0 错了，而是因为 V0 只解决了 runtime 闭环，还没有解决用户真正关心的“如何简单、灵活、稳定地创建 skill”。

最终方向是：

```text
像 Coze / Dify 一样好用，
但不是医疗版 Coze；
而是基于现有医疗底座的受控低代码 Skill Builder。
```
