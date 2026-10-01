# 清单原型：冻结输入与计分协议

范围：Now-1，仅确定性离线医嘱视图。无 API、schema、运行接线、模型或临床结论。

## 输入与来源

- 主库 `pharmacy_review`，Unix socket、postgres 本地角色；连接强制 `default_transaction_read_only=on`，先 SHOW，再使用 REPEATABLE READ READ ONLY；不加载应用配置或 .env。
- 使用当前 published generation 的 `snapshot_json`，不重建输入、不调用抽取。冻结 version / generation / parse_run / structure / file_sha256 / input_hash，并记录快照文件 SHA256。
- 医嘱行选用 published facts 当时使用的电子表格 `table_ref.raw_structure.rows`；保留 OCR 备选表格。OCR 可能漏组合括号，不能覆盖电子原文。
- row_no 是冻结转录原索引；physical_row 是去掉表头后的物理数据行号。金标先按原图 physical_row 标注，评分时只映射定位索引，不按药名对齐，不修改标准值。
- 全文书物理行序扫描后输出；不可按工作包独立建组。缺开闭、错配、嵌套、跨文书、无续组证据跨页、时间冲突、未解析尾缀均不继承共享用法。剂量不在不同药品间继承。
- 目录未匹配药名仅在下述三条件医嘱语法成立时识别为药品；其余保持原行为。不增加患者特定别名，不以子串命中填写复方标准名。原事实质量与各来源完整保留；专项页外来源显示为未验证，整体 coverage=partial。

## 2026-10-01 已批准的确定性规则（projection/2）

目标：修复已核实的目录缺口和手术安排漏分类；冻结金标不变，召回≥95%、精确率≥98%，保留所有行与字段出处。只改离线投影，不扩展API、数据库、模型或skill。

药品语法必须同时满足：解析后的名称具有下表剂型；本行可解析数字剂量和单位；本行可解析给药途径。使用既有 DOSE / UNIT / ROUTE 定义；本行独立字段格也须逐值全匹配，事实记录、相邻行、括号共享用法不能用于满足这三个条件。

剂型为有限静态表，按名称结尾匹配，且结尾前必须有名称字符。沿用已有的浓度前缀及有限采购/厂家注记规范化；不增加未知商品名括号剥离。`注射用…` 单列为前缀剂型：后接非空中英文、数字、间点或连字符名称，可带一个同字符范围的末尾商品名括号；括号内容只保留，不解析为别名。除此之外不按“包含剂型字样”接受。

| 剂型结尾 | 现有名称/别名词表命中数 |
|---|---:|
| 注射液 | 683 |
| 注射剂 | 0（用户明确批准的剂型） |
| 片 | 1511 |
| 胶囊 | 1068 |
| 颗粒 | 450 |
| 口服液 | 109 |
| 口服溶液 | 48 |
| 混悬液 | 17 |
| 乳膏 | 51 |
| 软膏 | 47 |
| 气雾剂 | 24 |
| 栓 | 42 |
| 滴眼液 | 64 |
| 溶液 | 91 |
| 滴剂 | 9 |

另有438个现有词表键以`注射用`开头。计数基于 catalog_from_text 合并后的名称与别名键；不同剂型计数可能重叠，不代表药品总数。冻结真实医嘱中存在注射液和注射用前缀写法，逐行例证放仓库外。

目录精确命中保持原依据；目录未匹配而三条件成立时 `classification_reason=order_grammar`，完整原名称保留，`canonical_name=null`、`drug_code=null`，条目及汇总 issues 均保留 `catalog_unmatched`，质量仍为 needs_review。部分目录命中永不成为标准名。

手术安排规则为整行规范化文本上的 `(?:拟定于.+?下行|拟行).+?术`，支持原记录换行与方括号；返回 `non_drug / surgery_arrangement`。若与目录精确命中、完整药品语法或同一手术行的已知药名提及冲突，返回 `undetermined / drug_non_drug_conflict`，不强制择一。

规则代码及剂型表在重评分前冻结于仓库外 `r2-order-grammar/rule.freeze.json`；不得根据金标误判调表。原有括号共享用法规则不变；新成员变为药品后若整组满足原规则，可能使原先缺失的共享途径可继承，必须单独列出字段变化。

## 独立金标

原件核 SHA256 后渲染 PDF 物理 p59–61，直接看 PNG 标每条非空医嘱、药品成员、括号、剂量、单位、用法、起止及长期/临时。先冻结 gold.json 和页面图 SHA256，再读取事实及 OCR。

所有金标、逐行原文→决定→原因日志、图片、快照、详细分歧和回归结果只放在 `~/.yxdp2/prp-phase3-gold/`。原图不可辨认项目单列。签名不是用药字段。Claude 与用户复核状态必须单独报告；本轮为 pending，不能声明最终验收。

## §8.4 计分

以样例和 source_role 分别报告原始分子/分母；无分母为 N/A，不能通过；只按未四舍五入的比例判断门槛。

- 药品召回：items 内正确来源、正确名称的药品成员 / 金标可辨认药品成员；待判定药品不计召回。
- 分类精确率：items 内确为该分区药品的成员 / items 全部成员。另报告三分类正确行数与待判定行数。
- 字段准确率：逐来源行比较金标与工具**各分区实际返回**的 name / dose / unit / route / frequency / start / stop / order_type / source_role / administration_note。字段与分类独立；待判定记录实际返回的字段仍要核对，不能虚报为空。金标有而工具空、工具多填、错药名均错。双方都空为 N/A。额外药品的声明字段也计错。
- 应有字段覆盖：金标有值且工具返回非空 / 金标有值。覆盖不证明正确。
- 只允许空白与大小写规范化；不改数字、精度、单位意义，不扩别名来匹配金标。
- 每个非空字段必须有正确版本、parse run、页/行出处；继承字段同时核对本药行、实际共享字段行和继承关系。当前定位精度为页/行/格，不能宣称精确高亮。
- 串组、静默丢行、错误关键字段无相关提示为硬门；查所有原始行及所有 fact sources 是否保留，row_decisions 不能指向不存在的条目。
- 门槛 95% / 98% / 98%，字段覆盖 95%，字段出处 100%；任何硬门不为 0、或人工复核未完成，均 NOT READY。不会用待核对提示代替正确率。

## 重跑

在仓库根目录运行 export_snapshot.py；指定新输出目录可以生成新冻结快照，不覆盖旧快照。--source-file 可校验原件 hash。所有脚本拒绝将患者输出写入仓库。

```bash
backend/.venv/bin/python tasks/patient-record-platform/evaluation/medication/export_snapshot.py \
  --version <version> --source-file <original-pdf> --output-dir <external-new-directory>

backend/.venv/bin/python tasks/patient-record-platform/evaluation/medication/score_medication.py \
  --snapshot <external-snapshot.json> --gold <external-gold.json> \
  --output <external-score.json> --projection-output <external-projection.json>

backend/.venv/bin/python tasks/patient-record-platform/evaluation/medication/regress_medication.py \
  --snapshot <external-old-snapshot.json> --output-dir <external-report-directory>

cd backend
PRP_REAL_FIXTURES_DIR="$HOME/.yxdp2/prp-phase3-gold/snapshots/v4" \
  PYTHONPYCACHEPREFIX=/private/tmp/prp-medication-pycache \
  .venv/bin/python -m unittest tests.unit.test_patient_record_medication_projection -v
```

真实夹具通过已有 resolve_real_fixture 查找；缺失时跳过，不复制患者文件进 repo。旧版仅诊断，无金标，不给 pass/fail。原件读取、临床审核、整份病历完整性是不同证据。
