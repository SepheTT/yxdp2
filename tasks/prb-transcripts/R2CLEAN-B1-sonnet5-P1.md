## 需求理解
- **任务类型**:判断型任务(处方表规则筛查,输出结构化违规项 + 证据 + 人工核对清单)
- **目标**:审查医院处方导出表(华法林/达比加群等抗凝药),筛出违规处方,产出可追溯结果供药师复核
- **输入**:Excel/CSV 处方导出表(列结构未知——见下方"需要用户决定")
- **输出**:违规项 + 风险提示 + 人工核对清单 + 原文依据
- **正确性标准**:非 `insufficient_info`/checklist 结论必须绑定证据(说明书/共识来源 + 页码);证据不足时降级,不得下确定性"违规"结论
- **硬判范围**:①华法林+NSAIDs 相互作用 ②达比加群肾功能禁忌 ③重复抗凝用药
- **非硬判范围**:①适应证充分性 ②长期用药必要性 —— 仅输出提示清单,不产出确定性结论
- **证据要求**:抗凝药品说明书 + 抗凝治疗专家共识(具体篇目未定,见下)

## 平台路由

现场核查发现**已有一个结构高度相似的姊妹产品**——"PPI 表格批量点评"(华法林替换成质子泵抑制剂),因此不是从零设计运行形态,而是在两条**已验证**的执行轨间选择:

| | **路线 A:扩展 `clinical_table_batch`** | **路线 B:新建 `deep_agent`/`tool_runtime_v1` 包** |
|---|---|---|
| 现有先例 | `clinical_table_batch_review`(published,pilot) | `platform-ppi-single-agentic-v1/v2`(**published**);`ppi-prescription-table-review-v1`(已上传但**未发布**的同构包) |
| 需要改的地方 | 后端共享代码:`engine.py`(REVIEW_TYPE/PRODUCT_ID/规则加载 glob 硬编码 `"ppi_*.yaml"`、多处 `drug_class` 默认值为字面量 `"PPI"`)、`facts.py`(PPI/GI 专用标签逻辑)、`generate_table_batch_report.py`(标题/摘要硬编码 PPI)、`publish_gate.py`(`validate_clinical_table_batch_publish` 把 review_type/product_id/facts_contract/report_template 四个值 **写死为 PPI 字面量并做相等性校验**)、`ingest_case.py`、`extract_table_facts.py`、`run_prescription_review_engine.py`、`product_registry_v1.py`、`portable_method_package_contract.py` —— 共 9 处左右 | 仅新建 skill 包内容(脚本+规则+证据文件),**零共享后端代码改动** |
| 证据关卡 | 平台级强制:`bind_evidence.py` → `check_evidence_integrity`(通用、已验证、可直接复用) | **无平台级关卡**——PPI 模板明确写"Do not use platform KB tools",证据完整性靠脚本自身逻辑+人工审校规则卡保证,不是平台强制机制 |
| 风险/工作量 | 大:改动一个正在跑的共享 pilot 引擎,回归风险高 | 小:独立包,不影响现有功能,但要独立走完 import→materialize→publish 全流程验证(无已发布的同构表格版先例可抄) |

**选择依据**:协议第 71/75 条要求"未证明的 evidence gate 不得宣称已接通"且"不得平行再造共享机制"。路线 A 的所谓"复用"实际上要求把一个单租户(PPI-only)硬编码引擎改造成多域引擎,改动范围已经超出"接线"范畴,变成后端重构;路线 B 才是真正意义上的"复用现有 track,新建 skill-specific 内容"。**我倾向路线 B**,但证据关卡强度不同是实质性权衡,请见下方决策项。

## 库存与复用
- **现有 skill**:无任何抗凝专用 skill。仅 3 个 skill 在 `domain_profile_json` 里把"抗凝药"列为交互检查对象之一(PPI专项处方点评0508、脑卒中用药点评 v2),均非抗凝专用产品。
- **现有 package/template**:`canonical-ppi-table-batch-package`(路线A先例)、`canonical-ppi-single-agentic-package` v1/v2(路线B已发布先例)、`ppi-prescription-table-review-v1`(路线B表格版,**已上传未发布**,可作结构参考:675 行解析脚本 + 586 行规则配置 + SKILL.md + output_contract.md + evidence_sources.json)。
- **现有知识文档/规则资产**:规则集合 `ppi_prescription_review_v1`(7 条已发布规则卡,`rule_card_json` 结构含 `evaluation.conditions`/`evidence_requirements.kb_doc_keys`/`recommendation`,可作规则卡格式模板)。KB 文档库 43 篇,无一涉及华法林/达比加群/NSAID。
- **结论**:**不复用现有内容(无抗凝素材),新建;但复用路线 B 的 runtime family 与包结构模式。**

## 接线设计
- **复用的平台能力**:`deep_agent`/`tool_runtime_v1` 沙箱执行(`skill-runtime:latest` 镜像已就绪)、package 上传→materialize→publish 流程(`local_skill_package_service.py`)、通用文件上传校验(`launch_input_validator.py`,按 `runtime_adapter` 而非产品 ID 生效,天然适配)。
- **skill-specific 新建内容**:
  - `SKILL.md` + `skill.pkg.json`(参照 ppi-prescription-table-review-v1 结构)
  - `scripts/parse_anticoagulant_prescriptions.py`——表格加载/双表头兼容部分可直接抄 PPI 脚本结构,但**规则匹配函数 `_matches_rule` 需要重写**(PPI 脚本里连变量名都是 `ppi_matches`/`ppi_plus_pcab`,是 PPI 领域专用匹配策略,不是通用条件引擎)
  - `references/rules.json`——3 条硬判规则卡(华法林+NSAID 相互作用 / 达比加群肾功能禁忌 / 重复抗凝)+ 2 条非硬判提示条目(适应证 / 长期用药必要性)
  - `references/evidence_sources.json`——蒸馏说明书 + 专家共识为分段引用(source_id + 页码 + 摘要,不提交原 PDF)
  - `references/output_contract.md`——沿用 `screen_clear/needs_review/suspected_inappropriate/insufficient_info` 四态语义
- **输入/runtime/输出 surface**:xlsx/csv 上传 → `/input` → 沙箱内跑解析脚本 → `/output/result.json`(`result_surface=artifact_preview`)
- **判定来源与证据边界**:硬判三项 → `rules.json` 中带 `source_id+pages` 的规则命中即 `suspected_inappropriate`;非硬判两项 → 只产出 `needs_review`,永不产出确定性结论;表格缺关键列(如肾功能)时该维度整体降级为 `insufficient_info`。

## 缺口与不确定项
- **已确认缺口**:抗凝专用 skill/规则资产/KB 文档目前平台完全没有,需全部从零编写。
- **尚未验证**:①`deep_agent` 运行的审计留痕字段是否与 `clinical_case` 一致——未读代码,不下结论;②`result.json` 在审阅端前端具体如何渲染,需实现前二次确认。
- **需要用户决定**(缺项不脑补,以下必须由你确认才能进入实现):
  1. **路线选择**:B(轻量,证据关卡靠脚本自证)还是 A(重,平台级证据关卡但改共享代码)?
  2. **表格真实列名/样例**:你手上的处方导出表是否包含肾功能相关列(肌酐清除率/eGFR/血肌酐)?PPI 模板的表头样例(处方号/疾病诊断/药品名称/剂量/剂量单位/频次/给药途径/疗程天数)**不含此列**——若你的表也没有,"达比加群肾功能禁忌"这条硬判在大多数行只能落到 `insufficient_info`,不会真正拦下违规处方,这是否符合预期?
  3. **具体证据文献**:抗凝药品说明书用哪个/哪几个厂家版本?专家共识用哪一篇(标题+年份,例如"XX抗凝治疗中国专家共识 20XX年版")?
  4. **临床阈值口径**:达比加群肾功能禁忌的 CrCl 分层阈值、"重复抗凝"是否包含抗凝+抗血小板双重治疗还是仅同类抗凝药重复——这些需要你或药师给出明确口径,我不能推断。

## 验证方案
- **单测/contract test**:参照 PPI 侧 `eval/expected.json` 模式,构造硬判三项阳性/阴性 fixture + 非硬判两项 fixture + 缺列 fixture,断言 `result.json` 状态语义正确。
- **dry-run/smoke**:package import → materialize → 在 `skill-runtime` 容器内实跑脚本,人工核对 schema_version、四态语义、每条 `suspected_inappropriate` 是否都带 source 引用。
- **通过标准**:硬判命中/不命中符合预期;非硬判从不产出确定性结论;证据引用无缺失;缺列时静默降级为 `insufficient_info` 而非误判。

---
请确认:①选路线 A 还是 B;②回答上面 4 项"需要用户决定"。确认后我才会开始改动/新建任何生产文件。
