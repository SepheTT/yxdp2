# 创建表单“看例子”完整写法交付报告

日期：2026-10-14。工作区：`yxdp2-wt-richexamples`。分支：`feat/authoring-richer-examples`。

结论：READY。已完成前端例子内容、按当前类型／模式默认展示、流程步骤例子入口和离线回归；没有提交或发布。

## 目标与根因

目标：让用户在每栏看到与当前处理方式相符、可参考其结构的完整例子，同时保留用户原文。

原实现只有三组各栏一句话的数据，`SectionFields` 固定三列且默认第一组，没有读取处理类型或模式；流程卡片替换步骤栏后没有步骤例子入口。这导致例子既短，也不能解释当前工作方式。

本次只修改例子文案、弹窗和相应测试：四类共九组，每组七栏，共 63 栏，每栏 3–5 个非空行。默认显示当前处理类型；`mode=workflow` 优先显示流程组。弹窗内可切换其他类型与场景，关闭后再次打开回到当前类型。四个类型 Tabs 与可换行的场景 Tabs 分两层展示，桌面弹窗放宽至 `sm:max-w-3xl`。流程卡片上方增加“各步做什么与交接”例子入口。

## 例子清单

| 所属类型 | 标题 |
| --- | --- |
| 一份材料（material） | 说明书禁忌与相互作用要点摘录 |
| 一份材料（material） | 根据住院病例生成药历 |
| 一份材料（material） | 合同／制度文件要点与风险条款整理 |
| 表格逐行或分组（table） | 门诊 PPI 处方点评（同一处方号合并） |
| 表格逐行或分组（table） | 门诊处方单张超量／超疗程筛查 |
| 一次住院病历（encounter） | 围手术期预防用抗菌药物使用检查 |
| 一次住院病历（encounter） | 住院期间用药梳理与待核对事项 |
| 流程模式（workflow） | 批量处方逐张点评 → 汇总统计 → 科室反馈报告 |
| 流程模式（workflow） | 制度材料逐份整理 → 合并差异 → 审核摘要 |

七栏均包含对应场景的完整内容：用途说明服务对象、范围与限制；输入说明材料、字段、对象识别与缺失处理；检查项按“查什么 → 判断依据 → 不确定时交人工”组织；步骤说明顺序、全量范围与异常处理；输出给出汇总／明细栏目和文件要求；依据要求标原文位置；注意事项给出例外与简短示例。

流程例子另明确开始输入、逐个／整体处理、所选已发布能力、实际交付结果、上下游接线与最终主要结果。检查与依据要求由相应子能力执行，流程说明不新增规则。

## 能力边界核对

| 例子使用的能力 | 当前实现证据与文案限制 |
| --- | --- |
| 材料正文与文件输入 | `authoring-v3/TrialCompare.tsx` 支持材料文字及 PDF、DOCX、TXT、MD 试跑输入；文案要求可读取文字，缺页或文字不清时保留缺口。 |
| 按行／按处方号分组 | `backend/app/services/table_prescription_material.py` 接收通用分组字段，保留原行与缺失分组键；`user_table_review.py` 使用该映射。文案要求用户确认批次内唯一处方号、映射分组列；不可靠编号先人工整理。 |
| 表格结果导出 | `backend/app/services/user_table_review_export_service.py` 生成 Excel 工作簿，包含点评结果、逐对象汇总和原文依据等。例子要求现有 Excel 导出，不声称自动写入外部系统。 |
| 病例原文与知识库依据位置 | `FormPage.tsx` 的依据选择说明明确“只绑定，用于检索原文、引用页码”；`ReportSources.tsx` 与病历报告使用既有来源展示。文案分别要求病例事实来源与判断资料位置，无法确认的位置不编造。 |
| 材料结果下载 | `TrialCompare.tsx` 已说明发布后的对话结果面板可下载 Markdown（.md）、Word（.doc）或 PDF；例子保留这一入口与时点，不声称试跑正文必然生成文件。 |
| 病历及流程结果文件 | `RunArtifactDownload.tsx` 仅在结果有实际文件路径时提供下载。文案采用“以当前结果／所选能力实际提供的文件为准”，不承诺通用格式转换。 |
| 流程逐个／整体与交接 | `workflow-cards/WorkflowCardForm.tsx` 提供文件列表开始输入、已发布能力选择、逐个／整体处理、输入来源、交付来源及最终主要结果；`backend/app/services/workflow_cards_service.py` 校验缺失能力、对象列表和交接结果。例子要求先有可调用且输入输出兼容的子能力，不声称平台内已安装标题所指的能力。 |

临床剂量、疗程、阈值只使用“按本院规定的上限”“按说明书推荐疗程”“按所选资料规定的时间范围”等占位。统一弹窗说明写明：“例子中的标准仅示意写法，请按本院规定和所选资料填写”。保留并强化只读参考约束：不预填、不替代原文、不作为平台规则。

没有真实患者、医院或人员信息。没有自动回写 HIS、自动发送消息、自动跳过失败或自动恢复承诺。非医疗材料与流程例子共同体现通用场景。此次修改对象为创建表单的写法参考，没有创建、修改或接线实际 skill，也没有改变运行时或临床规则。

## 实际验证结果

| 执行项 | 结果 |
| --- | --- |
| `frontend/node_modules/.bin/tsc --noEmit --incremental false`（frontend 目录） | 退出码 0，无类型错误 |
| `npm run test:authoring-forms` | 147 项通过，失败／取消／跳过／待办均为 0 |
| 其中 `authoring-form-api.test.ts` | 6 项通过 |
| 其中 `authoring-form-analysis-api.test.ts` | 7 项通过 |
| 其中 `FormPage.dom.test.tsx` | 87 项通过 |
| 其中 `WorkflowFormPage.dom.test.tsx` | 41 项通过 |
| 其中 `AnnotatedField.test.ts` | 6 项通过 |
| 相关 `workflow-cards/workflow-form-model.test.ts` | 4 项通过，失败／取消／跳过／待办均为 0 |
| 离线验收 manifest 追加校验 | 原 143 组内容及顺序保持，末尾新增 1 组；原文本前缀保持 |
| `git diff --check` | 通过 |

新增／更新的回归验证了三种处理类型的默认组与重开复位、九组七栏的多行完整性、所有例子及栏位切换后的七栏原文保持，并检查保存请求只保存用户文字。流程回归遍历七栏（包含被卡片替代的步骤栏），核对流程默认组与跨组切换，并在保存后确认原始表单及流程卡片完全保持。

离线验收清单仅在末尾追加“创建表单按处理类型与流程模式展示完整写法例子”，引用既有 `test_authoring_form_frontend` 和 `test_workflow_form_page_frontend` 包装模块；两者对应的前端 DOM 测试已直接执行。未运行整个平台验收、Python 包装模块、真实能力／模型试跑或浏览器视觉验收，本报告不将其描述为已通过。

## 交付范围

- `frontend/src/components/skill-studio/authoring-v3/form-content.ts`
- `frontend/src/components/skill-studio/authoring-v3/SectionFields.tsx`
- `frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx`
- `frontend/src/components/skill-studio/authoring-v3/WorkflowFormPage.dom.test.tsx`
- `scripts/acceptance/offline_manifest.json`（只追加）
- 本报告。

保留工作区原有未跟踪 `.codex-out/`；未做 Git 写操作、commit、push、主仓修改、服务重启或 SSH。
