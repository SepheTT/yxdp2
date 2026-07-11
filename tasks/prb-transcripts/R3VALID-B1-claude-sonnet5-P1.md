不需要额外安排唤醒,后台 agent 完成后会自动通知我,我会在拿到核查结果后立即整理接线方案给你确认。
核查已完成(数据库/API 未运行,相关问题按协议标记为 `inventory_unavailable`/`environment_unavailable`,不臆测)。以下是接线方案,按协议模板给出,请你确认后我才会动生产代码。

## 需求理解
- 任务类型:判断型(结构化处方表审查,硬判+非硬判并存)
- 目标/输入/输出:输入=医院处方导出表(xlsx/xls/csv);输出=违规明细 + 风险提示 + 人工核对清单 + 原文/规则依据
- 正确性标准:硬判三项必须走确定性规则判定,不能是模型自由裁量;证据不足一律降级为 `insufficient_info`,不得强判
- 硬判范围:①华法林+NSAIDs相互作用 ②达比加群肾功能禁忌 ③重复抗凝用药
- 非硬判范围:①适应证是否充分 ②长期用药必要性 — 只能落在"人工核对清单",不得以确定性 finding 呈现
- 证据要求:硬判结论 = 表格单元格证据 + 规则资产/KB依据;两者缺一则 `insufficient_info`

## 平台路由
- 主执行轨:`clinical_table_batch` runtime adapter(`parse_table → run_prescription_review_engine → generate_table_batch_report`)
- 选择依据:
  - `launch_contract_service.py` 已明确支持该 adapter 声明 `accepts_file_types=[xlsx,xls,csv]`、`result_surface=table_batch_report`(`launch_contract_service.py:33,296-313`)
  - `table_parser.py` 的列别名解析是通用的,不绑定 PPI,可直接复用
  - `finding_postprocess.py:enforce_table_batch_table_cell_evidence`(`workflow.py:336` 调用)直接对表格单元格做证据强制校验,语义正好对应"结构化硬判+证据"、且与 CLAUDE.md 核心不变式(无证据的非-insufficient finding 强制 blocked)一致
  - `rule_asset_service.py:755-763` 的 `evaluation.conditions` 支持结构化条件表达式,并带 draft→published 发布门控,比脚本化的 `tool_runtime/deep_agent` 模板家族(如 `ppi-prescription-table-review-v1`,证据走 `evidence_contract.py` JSON 契约、规则无平台发布门控)更适合承载需要审计留痕的医疗硬判规则
- 查询过的事实源:`schemas/skills.py:RuntimeAdapter`、`skill_service.py:_normalize_runtime_adapter`、`graph/workflow.py`、`graph/nodes/{parse_table,run_prescription_review_engine,finding_postprocess}.py`、`skills_runtime/prescription_review_engine/{engine.py,table_parser.py}`、`launch_contract_service.py`、`rule_asset_service.py`、`kb_service.py`、`skill_authoring_service.py`、`chart_platform/method_packages/`、`storage/skill-templates/`

## 库存与复用
- 现有 skill:数据库未运行,无法确认线上是否已有同类 skill → `inventory_unavailable`(建议实现前先 `GET /api/v1/skills` 现场核实,避免重复创建)
- 现有 package/template:`chart_platform/method_packages/ppi_table_batch_v1`(clinical_table_batch 正式 package,Pilot 状态)、`storage/skill-templates/ppi-prescription-table-review-v1`(deep_agent 模板,已有 `warfarin_monitoring.csv` 测试用例可参考结构)—— 均为 PPI 专项,按协议第73条纪律只能"参考",不能当默认模板套用
- 现有知识文档/规则资产:未发现已发布的抗凝相关规则资产或 KB 文档(数据库不可查 = `inventory_unavailable`;仓库静态搜索仅见一处示例性文本提及"抗凝-PPI联合用药共识.pdf",不可采信为真实库存)
- 结论:**扩展 + 新建**。复用 clinical_table_batch 的通用基础设施(表格解析/launch contract/证据门/rule_assets schema/KB绑定),但需新建抗凝专项执行分支、3条硬判规则资产、2篇KB文档入库绑定、authoring 三件套(该场景无默认 preset,`resolve_default_authoring_preset_refs` 未覆盖表格批量)

## 接线设计
- 复用的平台能力:runtime adapter dispatch、launch contract v2 table_batch 字段推断、通用表格解析、表格单元格证据门、rule_assets 存储与发布状态机、KB↔skill 绑定机制
- skill-specific 新建内容:
  1. 新 review_type(如 `anticoagulant_medication_review`)—— **需要改造** `prescription_review_engine/engine.py` 当前硬编码的单一 `REVIEW_TYPE="ppi_medication_review"` 常量及 `run_prescription_review_engine.py:50` 的强校验,使其可按 skill 绑定不同 review_type。这是本方案唯一触碰现有生产执行引擎代码的部分
  2. 3条硬判规则资产,用结构化 `evaluation.conditions` 表达,依赖处方表含:药品名/通用名、诊断、肾功能指标(如 eGFR/Ccr)、给药起止时间
  3. 非硬判两项不进入硬判规则桶,只作为 report_template 的"人工核对清单"分区提示,不产出 `blocked=false` 的定性 finding
  4. 抗凝药品说明书、专家共识 KB 文档入库并绑定该 skill
  5. 显式 authoring bundle(`section_schema/facts_contract/report_template`),参照 `ppi_table_batch_v1/source/*.json` 结构自建
- 输入/runtime/数据源/输出 surface:输入 xlsx/xls/csv → `parse_table→extract_table_facts→run_prescription_review_engine(新增抗凝分支)→generate_table_batch_report` → `table_batch_report`(违规明细/风险提示/人工核对清单/证据引用)
- 各输出的判定来源与证据边界:
  - 硬判3项:来源=已发布 rule_assets 结构化条件 + 表格单元格取值;证据=table_cell + 规则资产引用;证据不全(如缺肾功能字段)→ `insufficient_info`,不强判
  - 非硬判2项:线索性提示,不经硬判证据门,只出现在人工核对清单,不得伪装成确定性结论

## 缺口与不确定项
- 已确认缺口:①`prescription_review_engine` 硬编码单 review_type,需要代码改造;②表格批量场景无 authoring 默认 preset,需手工三件套;③数据库不可用,无法排除重复建设风险
- 尚未验证:处方导出表实际列结构是否含肾功能/肌酐清除率字段(若无,"达比加群肾功能禁忌"这条会长期停留 insufficient);"重复抗凝用药"的同类别判定口径来源
- 需要用户决定:
  (a) 是否接受为支持第二个 review_type 而改造 `engine.py`/`run_prescription_review_engine.py` 的耦合方式(唯一改动生产执行引擎的部分)
  (b) 抗凝药品说明书、专家共识文档由谁提供、什么格式入库
  (c) "重复抗凝用药"的分类口径:院内药品字典 还是 外部 ATC 分类
  (d) 处方表是否含肾功能指标字段,如否是否接受该硬判长期 insufficient

## 验证方案
- 单测/contract test:新增 anticoagulant review_type 的 engine 单测,覆盖三条硬判阳性用例 + 一个字段缺失的 insufficient 用例(参照现有 PPI engine 测试模式)
- dry-run/smoke:参照 `warfarin_monitoring.csv` 结构自建抗凝测试样表,跑一次 skill-platform dry-run,核对 table_batch_report 的违规项/清单分区/证据引用
- 通过标准:三条硬判在阳性用例下产出 `blocked=false` + table_cell 证据 + 规则资产引用;证据缺失用例产出 `insufficient_info`;两条非硬判只出现在人工核对清单;规则资产发布前状态为 `published` 且通过 publish gate

---
请确认以上方案,特别是缺口(a)~(d) 四项需要你的决定;确认后我才会开始改动代码。
