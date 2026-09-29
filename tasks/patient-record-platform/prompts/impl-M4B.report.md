M4-B 前端已实现；未修改后端、启动或停止服务，也未提交代码。

**页面结构**

```text
病历详情
├─ 处理进度横幅：逐页识别 → 文书目录 → 整理分类信息
└─ 原件｜转录｜对照｜分类信息
                    ├─ 七维度导航：条数、待核对数
                    ├─ 整理状态或失败清单
                    └─ 原值表格 → 第 N 页 → 同版本对照视图
```

“分类信息”放在阅读方式同一层级，因为它与原件、转录、对照是同一上传版本的不同查看方式。切换时保留当前页和定位块。

**各维度的列**

| 维度 | 展示内容 |
|---|---|
| 基本信息 | 时间、项目、原值 |
| 诊断 | 诊断原文、编码、类别、原文属性 |
| 医嘱／用药 | 起止时间、原文名称、剂量、单位、途径、频次、长期／临时 |
| 检验 | 项目与单位为行、时间为列；时间不明单列 |
| 检查报告 | 时间、检查、所见原文、结论原文 |
| 生命体征 | 时间、项目、原值、单位 |
| 手术／操作 | 时间、名称、记录原文 |

每行或检验结果格均有出处。检验只显示原文异常标记，不自行判断；单位不明的同名项目也不合并。医嘱组合不明时给出核对提示，不推断执行状态。

**状态与出处**：整理中显示已完成数／总数；失败时说明原因并提示原文仍可查阅；已发布的失败清单可展开并跳页；尚未开始时说明会在文书目录整理后自动开始。出处复用阅读区的定位逻辑：能框选时进入对照视图并高亮块，否则标明“只能定位到页”；多来源可展开查看。[实现](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordFacts.tsx:181) · [跳转接线](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordWorkspace.tsx:208)

**测试**：`test:patient-records` 29/29 通过；路由登记 75/75 一致；`test:phase0-capabilities` 通过；TypeScript 检查通过。记录在 [M4-B 证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4b/README.md)。

**仍不理想**：窄屏下医嘱和多日期检验表需要横向滚动；从原文返回分类信息需再次点击切换。1366、1440 和窄屏的浏览器视觉验收尚未执行。