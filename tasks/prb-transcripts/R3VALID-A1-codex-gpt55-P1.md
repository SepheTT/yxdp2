我先按仓库协议做了只读查证，未改文件。结论：这个 skill 最适合走现有 `clinical_table_batch` 表格批量审查主轨，但不能直接当作“换一套提示词”完成，需要新建抗凝规则资产和可能的小范围平台接线。

## 需求理解
- 任务类型: Excel/CSV 处方表批量审查，药学规则筛查。
- 目标 / 输入 / 输出:
  - 输入: 医院处方导出表，`.xlsx/.xls/.csv`，单文件。
  - 输出: 明确违规项、风险提示、人工核对清单、原文依据。
- 正确性标准:
  - 只对硬判范围做确定性判定。
  - 每条非 `insufficient` 结论必须同时带表格原文定位和知识依据。
  - 事实不足时输出 checklist / insufficient，不硬判。
- 硬判:
  - 华法林 + NSAIDs 相互作用。
  - 达比加群肾功能禁忌。
  - 重复抗凝用药。
- 非硬判:
  - 适应证是否充分。
  - 长期用药必要性。
- 证据要求:
  - 表格证据: 患者/处方/药品/肾功能等单元格 provenance。
  - 知识证据: 抗凝药品说明书、抗凝治疗专家共识中的 chunk 或结构化 source_ref。
  - 缺任一关键证据时降级为 `insufficient` 或阻断，不输出违规结论。

## 平台路由
- 主执行轨: `clinical_table_batch`
- 选择依据:
  - 产品注册中已有 `clinical_table_batch_review`，接受 `xlsx/xls/csv`，需要 KB 文档和规则资产。
  - graph 已有 `parse_table -> synth_clinical_facts_for_table -> load_skill_version -> run_prescription_review_engine -> bind_evidence -> generate_table_batch_report` 路径。
  - 表格解析已有单元格级 provenance。
  - 规则资产加载要求唯一绑定、`published`、已签名、content hash 匹配，并只读取 `published` rules。
- 查询过的事实源:
  - `backend/app/services/skill_normalizer/product_registry_v1.py`
  - `backend/app/schemas/skills.py`
  - `backend/app/graph/workflow.py`
  - `backend/app/graph/nodes/parse_table.py`
  - `backend/app/skills_runtime/prescription_review_engine/*`
  - `backend/app/services/skill_normalizer/publish_gate.py`
  - `backend/app/chart_platform/method_packages/ppi_table_batch_v1/*`
  - `storage/skill-templates/*`
- 未验证:
  - 没有调用本地 API/DB 查询实时 skill、KB 文档、rule collection 库存；当前方案基于代码 owner 和 repo package 事实。

## 库存与复用
- 现有 skill:
  - 未查 DB 实时 skill 列表，标记 `inventory_unavailable`。
  - repo 中有 `PPI 表格批量点评` package，可复用主轨和包结构，但业务规则不能复用。
- 现有 package / template:
  - 可参考 `backend/app/chart_platform/method_packages/ppi_table_batch_v1`。
  - 可参考旧 deep-agent 模板 `storage/skill-templates/ppi-prescription-table-review-v1`，但不作为主轨。
- 现有知识文档 / 规则资产:
  - 未查 DB 中是否已有抗凝说明书/专家共识和绑定。
  - repo 中未发现完整抗凝规则资产；只看到零散抗凝关键词和 PPI 相关 DDI 资产。
- 结论:
  - 新建一个抗凝表格批量 method package / skill；复用 `clinical_table_batch` runtime、表格解析、证据绑定、报告 surface、publish gate 思路。
  - 不建议走 PDF case-review，也不建议走 deep-agent 文件技能作为正式临床审查主轨。

## 接线设计
- 复用的平台能力:
  - Excel/CSV 单文件上传与解析。
  - 表格单元格证据定位。
  - 结构化规则资产加载与签名校验。
  - evidence binding 和无证据阻断。
  - table batch report v2 输出。
- skill-specific 新建内容:
  - `anticoagulant_table_batch_v1` package。
  - 抗凝药物字典: 华法林、达比加群、肝素/低分子肝素、利伐沙班、阿哌沙班、依度沙班等。
  - NSAIDs 字典: 布洛芬、双氯芬酸、塞来昔布、洛索洛芬、美洛昔康、吲哚美辛、萘普生等。
  - 肾功能事实字段映射: eGFR、CrCl、Scr、透析/严重肾损害标记；达比加群硬判优先用明确 CrCl/eGFR 阈值字段，只有“肾功能不全”文字时先输出 checklist。
  - 三条规则:
    - `warfarin_nsaid_interaction_v1`
    - `dabigatran_renal_contraindication_v1`
    - `duplicate_anticoagulant_therapy_v1`
  - 每条规则配置 `source_refs`，引用说明书/专家共识原文 chunk。
  - known limits: 表格缺少肾功能、处方时间窗、停药/临时医嘱状态、外院长期用药等场景一律不硬判。
- 输入、runtime、数据源和输出 surface:
  - 输入: 单个 Excel/CSV。
  - runtime: `clinical_table_batch`。
  - 数据源: 上传表格 + 已绑定抗凝说明书/专家共识 KB + published rule assets。
  - 输出: table batch report，按患者/处方分组展示违规项、风险提示、人工核对清单、表格单元格证据、知识原文依据。
- 各输出的判定来源与证据边界:
  - 违规项: 只能来自确定性规则命中。
  - 风险提示: 来自规则资产中的风险/management 字段，必须带 source_ref。
  - 人工核对清单: 来自缺失字段或非硬判范围，不作为违规。
  - 原文依据: 表格 cell evidence + KB/结构化 source_ref；缺失则 `insufficient` 或 `blocked`。

## 缺口与不确定项
- 已确认缺口:
  - 当前 product registry 里的表格批量产品命名和 canonical package 是 PPI；抗凝作为独立 domain 可能需要新增 product/package 注册或扩展现有 table batch product 的 domain_variant。
  - 现有 `run_prescription_review_engine` 和 engine 常量仍偏 PPI，需要确认是泛化引擎还是新增抗凝 engine 分支。
- 尚未验证:
  - 本地 DB 是否已有抗凝说明书、专家共识 KB。
  - 是否已有抗凝 rule collection。
  - 当前环境 `FEATURE_CLINICAL_TABLE_BATCH` 是否开启。
- 需要用户决定:
  - 处方表标准列名和样例字段，尤其是患者 ID、处方号、药品名、剂量、频次、给药途径、诊断、eGFR/CrCl/Scr、医嘱状态/开始结束时间。
  - 达比加群肾功能禁忌采用哪个资料版本和阈值，以说明书为准还是共识补充。
  - “重复抗凝”是否包含抗凝 + 抗血小板，还是仅限抗凝药物之间重复；按你的硬判描述，我建议仅限抗凝药物之间，抗凝+抗血小板只做风险提示/checklist。

## 验证方案
- 单测 / contract test:
  - 表格解析列映射测试。
  - 三条规则命中/不命中测试。
  - 证据缺失时 `insufficient`/blocked 测试。
  - 非硬判范围不产生 issue 测试。
- dry-run / smoke:
  - 样例 1: 华法林 + NSAID，期望 issue。
  - 样例 2: 达比加群 + CrCl 明确低于禁忌阈值，期望 issue。
  - 样例 3: 达比加群但无肾功能，期望 insufficient + checklist。
  - 样例 4: 两种抗凝药同处方/同时间窗，期望 issue。
  - 样例 5: 单一抗凝药且无 NSAID，期望无违规。
- 通过标准:
  - 所有 issue 均同时有表格证据和知识证据。
  - 缺事实不硬判。
  - publish gate 通过 package、source mapping、clinical signoff、approved dry-run。

请确认是否按这个方案进入实现。确认后我会先查 DB/API 实时库存，再提交最小改动方案；未确认前不改生产文件。
