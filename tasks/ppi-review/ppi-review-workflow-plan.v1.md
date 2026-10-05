# PPI 处方点评 workflow：核实与接线方案 v1

日期：2026-10-04。分支：`docs/ppi-review-workflow-plan`；核查 HEAD：`00613f9ed948bfb4590dc863ca0abc7c4bf84484`。

**结论：沿用 Workflow V2；表格材料、逐处方证据合同和可靠迭代需要补接线。现有功能不能直接满足骨架。** 本稿为规划交付，不是实施授权。数据库被沙箱拒绝连接，实时 KB/skill/规则库存及五题命中未验证；指南清单和页码仅为仓库旧资产线索，不能当本次检索结果。

本次只新增本文件。原骨架、提示词、日志和生产文件均保留；未读取 `.env`、未调用模型、未上传真实表、未提交。真实表仅检查结构，未输出/复制患者 ID、姓名、诊断、日期等值。执行了一次**合成结构函数探针**，未运行测试套件或真实临床点评。

下面完整保留 Claude 骨架，含已定事项、建议、待拍板事项；补全和冲突在其后七项中说明。骨架的“123 行”保留，但结构检查得到 122 行，不能沿用它作验收分母。

---

# PPI 处方点评 workflow：方案骨架（Claude，2026-10-04）

> 分工：本骨架由 Claude 写；Codex 对照代码核实并补全接线细节，写成 `ppi-review-workflow-plan.v1.md`；用户确认后由 Codex 实现，Claude 审查与真实验证。

## 一句话

上传一张处方点评表 → 以**一张处方**为单位，判断其中的 PPI 用药是否合理（合理 / 不合理 / 需人工），每条附理由和指南出处 → 出一张汇总表（按科室、医生、问题类型），可导出 Excel。

## 真实数据的结构（2026-10-04 读表头核实，未读患者内容）

- 文件：`/Users/ryan/Downloads/2026第一季度PPI处方点评表-上传.xlsx`（仓库外，患者数据不进仓库）；工作表"处方点评工作表"。
- **门诊处方**，不是住院医嘱：有处方号、规格、数量、包装、金额；没有体重、检验。
- 两层表头：第 2 行处方级（序号、处方日期、处方号、患者ID、性别、年龄、科室、医生工号、诊断），第 3 行药品级（通用名称、抗菌药等级、规格、数量、包装、剂量、给药频次、给药途径、金额）。
- **一张处方占多行**：60 张处方、123 行药品；首行带处方级字段，后续行只有药品级字段，处方级列为合并单元格。
- 没有点评结果列，因此没有现成标准答案。

## 用户已定（2026-10-04）

- 数据：处方/医嘱导出表（Excel/CSV），一行一条处方或医嘱；病历 PDF 以后再接。
- 指南：已在平台知识库（现有质子泵抑制剂相关指南/共识，具体由 Codex 列出）。
- 产出：逐条判定 + 汇总表 + Excel。
- 形态：workflow（决策 N：skill 与 workflow 共用积木）；与病历整理、用药检查修复并行开发。

## 已有的约束（不再讨论）

- 决策 N：一份能力清单；系统备材料，27B 只做判断；`clinical_table_batch` 已定淘汰，不复用它的运行方式。
- 证据底线：每条"不合理"必须引用本次实际查到的指南段落；查不到就写"依据未核实"，归为"需人工"。
- 批量检查（第二刀）已有的做法可复用：逐项立即保存、失败不影响其他行、可继续运行、汇总列明细、Excel 导出。
- 患者数据不进仓库；真实数据验收用用户提供的表。

## 范围

**Now**
- 输入：一张导出表；列名不统一时，先做"列对应"（药名、剂量、频次、途径、诊断、科室、医生、开具日期等），对应关系可保存复用。
- 解析：按两层表头和合并单元格把多行还原成"一张处方 + 多条药品"；还原结果可在界面上核对。
- 逐张处方：先由规则找出含 PPI 的药品行（按药名词表）；不含 PPI 的处方不判定、单独计数；同一处方里的其他药品一起交给模型（相互作用、重复用药要看整张处方）。
- 判定要点（初版，Codex 对照知识库里的指南核实并补全）：适应证（有无指征）、剂量、频次、给药途径（静脉是否必要）、疗程、溶媒、与其他药物的相互作用/重复用药。
- 每张处方一次模型判断：系统先把这张处方的字段和相关指南段落备好（按药名和诊断检索），模型只判断，不调用工具。
- 汇总：总数、PPI 行数、合理/不合理/需人工各多少、按问题类型、科室、医生统计；逐条明细和 Excel。

**Later**
- 接病历中心（按就诊取诊断和检验）。
- 管理指标（使用率、无指征使用率等）。
- 一行多药、跨行合并疗程（同一患者多条医嘱）。

**Not needed**
- 新的运行时或新的批处理框架。
- 自动修改原表。

## 需要用户拍板（Claude 先给建议）

1. **一张表最多多少张处方**：建议先定 300 张，逐张串行；单张约 10–20 秒。本季度这张表 60 张。要不要并行 2–4 行，看 Codex 核实的并发能力。
2. **诊断从哪里来**：表里有诊断列就用；没有的话，适应证一律判"需人工"。建议如此，不去猜。
3. **判定标准用哪份**：知识库里有多份 PPI 文件，冲突时以《质子泵抑制剂临床应用指导原则（2020 年版）》为准（建议），其余作为补充。
4. **入口**：建议放在"新建任务/能力"里，作为一个可以直接运行的 workflow（上传表格 → 选列对应 → 运行），不要求用户自己画流程。

## 验收

- **暂定标准（用户 2026-10-04 决定）**：当前没有药师可提前标注。由 Claude 在看到 workflow 结果之前，独立对 60 张处方逐张给出暂定判定（合理/不合理/需人工、问题类别、理由、依据的指南），存于仓库外 `~/.yxdp2/ppi-gold/`；workflow 结果与之逐条比对，不一致项由 Claude 回指南原文复核并记录谁对。该暂定标准不是临床金标准，药师有空时复核，优先看不一致项。（产品侧只标"解析层"：列对应、PPI 识别；临床判定由药师标，见两层验收规则）。
- 解析层：处方还原（多行合并）与 PPI 识别全部正确，列对应正确。
- 判定层：与药师标注一致率，以及"不合理"的召回率；目标值等首轮结果出来后与用户一起定，不预设。
- 每条"不合理"都有本次实际检索到的指南出处；失败行只影响自己；可继续运行；汇总数字与逐条明细对得上。
- 成本：每行模型调用次数、token、耗时可见。

## 交给 Codex 核实与补全（写进 v1）

1. 现状：workflow V2 有没有"按表格逐行迭代"的能力（第二刀做的是按就诊迭代）；表格上传、列对应（`table_parser.py` 的 `column_mapping`）、逐项台账、继续运行、Excel 导出各自在哪里、能否复用；缺什么。
2. "逐行审核一张表格"这张业务卡片和 `catalog` 里的相关能力现在是什么状态（试用/已验收），能否作为这个 workflow 的样板。
3. 知识库里现有 PPI 相关文档清单，以及它们的检索质量（抽 5 个典型问题试查，只写命中情况）。
4. `clinical_table_batch` 和旧 PPI 包里有没有可以搬过来的判定要点或词表（只搬内容，不搬运行方式）。
5. 判定要点草案：逐条对照指南写出，并注明出处页码。
6. 改动清单（文件:行）、测试计划、风险。
7. 骨架里与代码实际不符的地方，明确指出。

---

# Codex 核实与补全

## 目标与判定权限

一个目标：把这张门诊表还原为完整处方，以处方为单位完成 PPI 初评和可追溯汇总，输出 Excel。完成条件沿用骨架：处方/药品还原与 PPI 识别全对；不合理逐问题有本次交付的指南证据；缺依据降为需人工；失败隔离、继续和总数对账通过。首轮严格先与 Claude 盲评的暂定标准比较，再回指南核不一致项；临床金标准仍须药师后续复核，阈值待首轮结果后确认，不能把 Claude 比对成绩写成药师验收。

原因链：文件的物理药品行 ≠ 业务处方 → 旧 facts 按患者跨处方聚合 → 普通 V2 列表执行缺表格材料节点和处方结果合同 → 可靠账本只支持就诊固定组合 → 50 项/600 秒限制无法覆盖本表。因此应补这些接线，不能只换提示词、复活旧运行轨或套批量病历入口。

硬判范围：结构、PPI 词表命中、字段/单位可解析性、结果 schema、来源身份/交付子范围、计数、台账/保存/继续。临床“合理/不合理”为**模型初评**，不能冒充确定性规则或药师终审。非硬判范围：未给出的症状、体重、检验、完整病史、口服耐受、实际用药时长、输液配制关系等。缺必要事实或证据时需人工；没有诊断/关键词未命中不能证明“无指征”。

证据要求适用，非 N/A：每个问题绑定表格行/单元格事实与指南 source_ref/实际交付原文。模型不能生成 doc_id、标题、页码作为宿主真值。无需新 runtime、服务或第二套批处理框架；共享 Python 能力由现有运行轨绑定调用，PPI 专业内容独立。

依据：`AGENTS.md:19-38`；`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md:7-27,69-76`；旧 facts 和 V2 边界见第 1 项。

## 1. 现状、结构与复用缺口

### 1.1 真实表结构（仅结构检查）

来源：用户授权文件“处方点评工作表”的 XLSX XML 表头/mergeCells/行结构。不是代码断言，也不是患者内容分析。

| 项目 | 本次核实 |
|---|---|
| 工作表/尺寸 | 1 个工作表：处方点评工作表；A1:R125 |
| 表头 | A2:I2 为序号、处方日期、处方号、患者ID、性别、年龄、科室、医生工号、诊断；A2:A3 至 I2:I3 分别纵向合并；J3:R3 为通用名称、抗菌药等级、规格、数量、包装、剂量、给药频次、给药途径、金额（元） |
| 其他表头合并 | A1:R1、J2:R2；第 1 行标题值不输出 |
| 药品区 | 第 4–125 行，共 122 个结构药品行；没有点评结果列 |
| 处方组 | 60 个可视结构组：26 个单行、14 个两行、15 个三行、2 个四行、3 个五行；合计 122 行。该数量由 A 列合并区间和剩余单行推导，未比较处方号值 |
| 合并范围 | 共 317 个；处方区 A:I 每列都有相同的 34 个多行区间，例如 4:5、6:8、24:27、64:68、70:74、98:102、124:125 |
| 字段边界 | 表头没有体重、检验、疗程、溶媒、输注时间、妊娠/哺乳字段；不能从结构检查声称患者一定没有这些临床情况 |
| 隐藏内容边界 | XML 对合并覆盖位置仍有单元格载荷。仅“有单元格/有载荷”不能当新处方边界；须以合并范围与明确业务键核对，不能读取/披露覆盖单元格中的患者值来做本轮诊断 |

与骨架冲突：**123 行 vs 122 行**。60 张结构数量一致，但“处方号值唯一/全部有效、PPI 数量、患者数量”未检查，留真实解析验收。

### 1.2 表格解析实际能力

| owner（现行 file:line） | 已有能力 | 本任务复用/缺口 |
|---|---|---|
| `backend/app/skills_runtime/prescription_review_engine/table_parser.py:219-255` | XLSX 按所有合并范围回填 top-left 值，保留 merged_from；含表头合并 | **本表有条件可解析**：A:I 纵向表头回填到第 3 行，可与 J:R 药品表头形成完整一行。不是“完全不支持两层表头” |
| 同文件 `:57-112,159-163` | column_mapping 是“canonical 字段 → 标题别名”扩展；扫描选一行表头，按标题模糊/包含匹配 | 没有任意两层表头拼接、明确 header_rows/data_start_row、重复标题消歧、列坐标强绑定。保存别名不等于用户确认列对应，也不等于已实现个人复用配置 |
| 同文件 `:14-36,166-215,338-368` | 输出物理行和 cell_evidence；默认识别处方号/药名/规格/数量等；required 为患者ID+药名 | 本表可识别 14 个 canonical 字段，缺序号/抗菌药等级/包装/金额默认保留；要保留原药品行和未映射列。处方号应成为本 workflow 的分组必要字段，不能沿旧 required 即宣称处方还原合格 |
| 同文件 `:261-285` | CSV 单层矩阵、XLS 简单矩阵；XLS 不回填合并 | 本期 Excel/CSV 按骨架保留，建议首批 XLSX/CSV；未要求扩展 XLS。CSV 丢失合并结构时须显式分组约定，不能无边界全表向下填 |
| 同文件 `:351-361` | 输出若干“通过率”值，其中 merged restoration 固定 100 | **不是测得的准确率**，不能作为本表全部正确的验收证据 |
| `backend/app/skills_runtime/prescription_review_engine/facts.py:799-808,817-855,941-956` | 按 patient_id 分组，每个药品行 append 为 prescriptions；同患者的诊断/药品可合并为患者事实 | **不复用其患者聚合语义**。缺“处方组 + medications[]”；同患者不同处方不得互相制造重复用药/DDI/适应证 |
| `storage/skill-templates/ppi-prescription-table-review-v1/scripts/parse_ppi_prescriptions.py:15-42,176-248,270-284,331-339` | 固定校验第 2/3 行、从第 4 行读药品、延续处方级字段、按处方号分组；也有 flat XLSX/CSV 别名 | 已有与本表吻合的结构样板，优先迁出**纯读取/分组内容**。但 first sheet/fixed columns、无用户 column_mapping、无合并锚点 provenance、单独处方号键会合并重号；不能直接接它的筛查运行方式 |
| `backend/app/services/data_table_service.py:186-233` | 首行作为 header，写动态 PG 表 | 不适合作本表材料路径；会把标题行当字段，且没有处方还原。无需为点评复制一份动态 SQL 表 |

本次合成探针直接调用 `table_parser._build_rows_for_sheet`，只给真实**表头布局**与虚构两行数据；将 A:I 纵向合并恢复后的标题放到第 3 行。结果：header_row_idx=3、14 个字段、2 个物理行。证明已有单行检测能消费合并恢复后的本表标题；**未调用真实表的解析函数、未证明 60 张处方/剂量/PPI 还原正确**。

### 1.3 上传、迭代、台账、继续、导出

| 能力 | 现场代码事实 | 结论 |
|---|---|---|
| 上传 XLSX/CSV | `backend/app/api/v1/files.py:26-53` 调现有 upload_service；`backend/app/services/upload_service.py:44-51,108-138` 接受相应扩展及私有 owner；V2 运行页 `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:1014-1021` 上传并传 file IDs | 复用上传/存储/鉴权。真实表是运行对象，不创建 guideline KB 文档，不进仓库 |
| V2 文件输入 | `backend/app/services/general_workflow_v2_registry.py:58-67` 有 file/list<file>，无 start list<object>；`general_workflow_v2_executors.py:418-460` document_extract 产 text/metadata 或文件列表 | 上传文件 ≠ 得到处方列表。缺确定性 table_prepare binding；不要把表文本交模型提取 |
| 文本抽取 | `backend/app/services/ingest_service.py:155-167` XLSX 展平成 tab 文本；V2 `general_workflow_v2_executors.py:496-534` 最高 16000 字符 | 丢失合并关系/可能截断，不能证明全表覆盖；不使用这条扁平文本路径作处方材料 |
| 结构化抽取节点 | `general_workflow_v2_registry.py:323-366` grounded_structure_extract 支持 list<object> 输出，允许最多 20 次模型调用 | 它不是确定性 Excel 处方读取器；不能据该节点存在宣称表格能力已接好 |
| 通用列表迭代 | `general_workflow_v2_registry.py:660-705`；`general_workflow_v2_executors.py:1823-1846` | 支持列表/object 项；只缺宿主提供符合分组语义的 list<object>，无需新增列表类型 |
| 并发/限制 | `general_workflow_v2_registry.py:103-113`：50 项、并发 1–4、500 次节点、600 秒；`general_workflow_v2_service.py:2059-2078,2116` 不允许嵌套，encounter 强制串行 | 代码有并发配置，不等于 PPI 批量已验收。建议本轮串行，60 张需要受控组合局部上限和有限预算，不全局放大 |
| 普通迭代失败/恢复 | `general_workflow_v2_runtime.py:1085-1130` 串行失败即停，整体无部分成功；`:378-392` 普通 checkpoint 是节点 trace | 普通 V2 尚不能满足处方逐项可靠保存/继续 |
| 第二刀已实现的可靠分支 | `general_workflow_v2_runtime.py:1035-1045` 仅 batch_check_active + check_records；`batch_check_service.py:24-48,68-132,211-282` 校验固定就诊图，逐子保存、成功跳过/补账、失败隔离 | 可复用单执行者、CAS/attempt、提交顺序、继续/取消模式；不能直接把处方伪装成 encounter |
| 账本 | `backend/app/core/database_pg.py:3241-3259` encounter_id/version_id 非空、item_index<50；`workflow_v2_iteration_store.py:8-21,29-39,42-64` 固定 check_records 和 encounter 键 | 表格项身份/结果快照缺口确实存在；需小范围扩展这张已有账本，不另造批处理框架 |
| 正式继续 | `batch_check_service.py:471-514`；`backend/app/api/v1/skill_runs.py:340-348` | 已有 encounter 专用继续，不是任意列表继续。表格组合要走宿主验证过的新 profile；普通图不改变 |
| Excel | `batch_check_export_service.py:26-74` 生成两 sheet；`backend/app/api/v1/skill_runs.py:186-192`；`frontend/src/components/skill-run/BatchCheckSummary.tsx:20-38` | Excel writer 和下载可复用；列定义固定就诊/病历报告，不能直接输出处方/科室/医生/问题类型。只扩表格结果投影/列配置 |

除单独注明者，表中无路径前缀的 Python 服务均位于 `backend/app/services/`。第二刀计划 v1 描述的是较早 `3f40d2d...` 基线，当前 HEAD 已有其 S1–S6 多个实现；**计划内容不是当前能力状态**，以以上现行 owner 为准。

## 2. 业务卡片与统一目录状态

**“逐行审核一张表格”是已决定的业务卡片方向，尚未在本次所读的生产目录中找到已接通样板；不是已验收入口。**

- 决策确有这张卡：`tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md:266`。统一目录计划 v1 将 N-6 卡片/需求卡和 workflow 材料节点留 Later（该文件第 1、5.2、8 节）。本 PPI 计划可以建设具体 workflow 入口，不能顺带宣布全五卡完成。
- 当前生成入口已是 v2、七类、多 binding：`backend/app/services/runtime_capability_catalog_service.py:80-96,151-175,208-219`；响应合同 `backend/app/schemas/runtime_capability_catalog.py:10,130-197`。不再按旧目录计划误写“还没有统一清单”。
- 原子节点由 `runtime_capability_catalog_sources.py:184-201` 从 V2 owner 投影；现有 material_plan **要求一份 encounter + deep_agent/tool_runtime_v1**（`material_blocks/contracts.py:7-19`），不是任意 file workflow 材料轨。
- 样板列表只有 check_one_record 的 medication_review/general_record_check 两变体，均 trial：`material_blocks/templates.py:9,63-80`。查到的是病历样板，不是表格审核样板。
- iteration/knowledge_retrieval/llm 的 real_data 验收记录是 pending：`runtime_capability_acceptance.json:575-587,605-646`。最终状态还由 availability/完整精确验收 hash 派生（`runtime_capability_catalog_service.py:63-76,151-175`），不能把“pending 但代码可运行”标 accepted。未调用 live catalog API，feature flag/actor 实际可选性 unverified。
- `clinical_table_batch` 已从统一目录 excluded（`runtime_capability_catalog_policy.json:5087-5098`），但旧 ProductEntry 仍是 pilot 且保留 flag/旧创建 URL（`skill_normalizer/product_registry_v1.py:73-96`）；声明 allowlist 也还保留（`backend/app/schemas/skills.py:70`）。保留兼容代码不构成恢复运行方式的授权。

库存处置：现有 V2 引擎/上传/知识检索/受限 llm/输出**复用**；表格准备、表格项账本/结果**扩展/新建局部内容**；旧 clinical_table_batch/package/template 只作参考内容，**不创建旧轨 skill**；实时 DB 的 skill/package/绑定和 published 规则**inventory_unavailable**（协议库存来源见 `docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md:11-20`）。不把仓库包的存在当 DB 已安装/已发布。

## 3. PPI KB 清单与五题检索

### 3.1 本次数据库结果：未取得

按用户 DSN 尝试了只读 psql：

```bash
PGOPTIONS='-c default_transaction_read_only=on' psql \
  'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review' \
  -X -v ON_ERROR_STOP=1 \
  -c 'SET default_transaction_read_only=on' \
  -c "SELECT current_database(), current_setting('default_transaction_read_only')"
```

实际首次连接后计划查询 information_schema，但连接阶段就报 `Operation not permitted`，没有进入数据库执行 SET 或 SELECT。附加 PGOPTIONS 是为了连接成功即只读。随后检查到 /tmp socket，正常尝试同名数据库的本地 socket 也被同样拒绝；未取得数据库身份，也未更换为其他库。没有写库、启动服务或绕过沙箱。

因此：**实时文档条数、doc_id、状态、active parse/projection、重复同名、绑定、页数、检索质量均 unverified；不是“KB 为空”或“没命中”。** 本节不能声称完成了数据库清单要求。

可在允许本地数据库连接的同环境继续执行的只读清单 SQL（本轮未成功执行）：

```sql
SET default_transaction_read_only=on;
BEGIN READ ONLY;
SELECT doc_id, doc_title, doc_type, version_label, total_pages,
       parse_status, index_status, is_searchable, kb_tier,
       active_parse_run_id, active_retrieval_projection_id, retrieval_tier
FROM kb_documents
WHERE doc_title ~* '(PPI|质子泵|奥美拉唑|埃索美拉唑|艾司奥美拉唑|兰索拉唑|泮托拉唑|雷贝拉唑|艾普拉唑|伏诺拉生|抗栓|抗血小板|咽喉反流)'
ORDER BY doc_title, doc_id;
ROLLBACK;
```

字段由 `backend/app/core/database_pg.py:657-710` 核实。标题筛选只是候选清单，仍须区分有效 KB 资源、历史/失效行与实际 actor 权限；正式文档列表 owner 为 `backend/app/services/kb_service.py:1532-1554`。同名不能按标题去重或随意选一个版本。

### 3.2 仓库出处线索，**不是本次 DB 清单**

指南标题/历史页码来自 `storage/skill-templates/ppi-prescription-table-review-v1/references/evidence_sources.json:20-74`。其 `:3-9` 明确 draft/转述/原 PDF 不在仓库，要求运行前查看引用页。以下仅列可供现场复核的候选：

| 文档 | 旧模板列的页 | 包字典 source_refs 另有的页（历史线索） |
|---|---|---|
| 质子泵抑制剂临床应用指导原则(2020年版) | 1、2、3、4、6、7 | 1、4、5、6、7、8、9 |
| 质子泵抑制剂审方规则专家共识 | 1、3、5、9 | 2、3、4、5、6、7、8、9 |
| 质子泵抑制剂优化应用专家共识 | 3、8 | 7、8、10、11 |
| 口服抗栓药物相关消化道损伤防治专家共识 | 2、3、4、5、6 | 1、2、3、7 |
| 抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版) | 1、2、3、4 | 2、3、4、6 |
| 儿童质子泵抑制剂合理使用专家共识(2019年版) | 2、3、4 | 3、4 |
| 咽喉反流性疾病诊断与治疗专家共识 | 11、12 | 12 |

包字典指 `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries/` 各资产的 source_refs，具体要点引用见第 5 项；两列是不同资产使用的页集合，**不能据此认定同版或页码错误**。使用前对齐实际 doc_id/版本、PDF 页序与印刷页码。

另在该目录的 `dose_regimens.json:1`、`administration_constraints.json:1`、`ddi_catalog.json:1` 等 JSON source_refs 中找到说明书历史标题：
`PPI_说明书包_精简版_20260511/` 下奥美拉唑.md、埃索美拉唑.md、兰索拉唑.md、泮托拉唑.md、雷贝拉唑.md、艾普拉唑.md、氯吡格雷.md，历史 page_no 均为 1。MD 的页 1 是解析页，不能冒充厂家原说明书印刷页。旧包 `source/known_limits.md:3-12` 说过 18 份绑定快照；**不能把历史 18 当今日 DB 实数**。

### 3.3 五题质量探查

`backend/app/retrieval/pg_fts.py:378-399,423-432` 有纯词法 search_retrieval_chunks_fts，不需要模型凭据；传只读 conn 可跳过 ensure_pg_schema 的 DDL。但它会访问 get_settings（`:49-75`），其首次加载会读 .env（`backend/app/core/config.py:603-604`），不能不加控制地导入调用。本次没有调用它，也没有调用带 embedding/rerank 的生产检索。

允许连接后，可用本次显式 DSN、公有 schema 的临时测试 settings 替身、外部只读 conn，禁止任何 .env/模型/网络向量调用；由 `document_version_scope_service.py:169` 解析确切版本，按 `pg_fts.py:402-416` 的 exact scope 过滤，require_searchable=True，top 5；不从所有历史 chunks 不分版本搜索。

| 固定典型查询（不含患者数据） | 命中标题/页码 |
|---|---|
| 门诊 PPI 适应证：无诊断、慢性胃炎、胃食管反流如何判断 | 未执行：只读 DB 连接被拒绝 |
| 奥美拉唑和氯吡格雷合用；泮托拉唑是否同样处理 | 未执行：同上 |
| 成人胃食管反流的 PPI 剂量、频次和疗程 | 未执行：同上 |
| 注射用奥美拉唑的静脉途径、溶媒和输注要求 | 未执行：同上 |
| 同一处方 PPI 与 H2RA、P-CAB 联用/重复用药 | 未执行：同上 |

这里没有伪造命中标题/页码。以后词法命中也只证明召回候选，不能证明 hybrid/rerank、实际交付、临床支持或最终引用质量。本次用户要求的“5 题只写命中”需在环境恢复后补标题/页码；不扩大成 benchmark、不把原资产页码填进命中栏。

## 4. 旧 PPI 内容可搬什么

| 内容/owner | 处理 | 为什么 |
|---|---|---|
| 包 `source/clinical_dictionaries/drug_classes.json:1` PPI canonical_aliases；`facts.py:94-193` 名称/药类匹配；旧模板 `references/rules.json:30-92` | 迁出/引用词表内容，版本化并测试最长别名；六类奥美拉唑、艾司奥美拉唑、泮托拉唑、雷贝拉唑、兰索拉唑、艾普拉唑及已核别名 | 能缩小 PPI 筛选错误，系统完成识别；P-CAB 单列，不能混算 PPI。词表不是临床适应证规则，未知药名/孤立“PPI”需人工核对 |
| 同包 drug_master、dose_regimens、administration_constraints、ddi_catalog、conditional_indications、negative_boundaries 等 JSON（各 `:1`） | 只迁出处方相关**内容与出处线索**，不迁 engine 判定 | 当前快照有 25 个 regimen、6 个 administration、36 个 interacting_drugs 元素；不是全量药品主数据/实时规则发布资格。known_limits.md 的“35”是旧说明，不覆盖当前 JSON 数量 |
| 旧模板 rules.json 的 12 个规则（`:118,161,211,253,293,327,360,391,424,463,505,534`） | 用作要点/负例，不把原 status_on_match 映射为最终合理/不合理 | `:23-28` 明确禁止最终合理性结论；warfarin/缺适应证/IV/组合用药等多为 needs_review |
| `storage/skill-templates/ppi-prescription-table-review-v1/scripts/parse_ppi_prescriptions.py:223-248,331-339` | 迁纯结构逻辑并加强分组键/来源定位 | 已有两层固定表头和处方组，不必重新摸索；不搬规则筛查循环/结果状态 |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/compiled/launch_contract.json:1` | 仅参考 file/result surface，不使用旧合同 | 输出 markdown/pdf、table_batch_report；没有本需求的 XLSX/三态初评 |
| 旧 engine、clinical_table_batch adapter、旧包发布 gate、旧 sqlite | **不搬运行方式，不新启用** | 已定淘汰；静态规则/source_refs、旧 sample 和 prior smoke 都不能当本次检索或药师金标准 |

旧内容中的 source_refs 只能帮系统设计检索主题/人工页码核对，**运行时不能回退到旧 source_refs 来支撑“不合理”**。包里有 doc_id/chunk_id 不等于今天活跃可读，也不等于本次已交付。

## 5. 判定要点草案（文档 + 页；尚待原页/药师复核）

下表是待复核清单，不是已接通医学规则。页码来自上述旧模板/包 source_refs；未连接 DB、未查看当前 KB 原页，故逐条临床适用性均 **unverified**。不给未核实的统一剂量阈值、不把表中没有的信息推为阴性。

简写只用于本节：G2020＝《质子泵抑制剂临床应用指导原则(2020年版)》；审方＝《质子泵抑制剂审方规则专家共识》；优化＝《质子泵抑制剂优化应用专家共识》。完整标题见第 3 项。

| 检查键/问题 | 表格能提供什么、如何判断/降级 | 指南出处线索 | 仓库依据 |
|---|---|---|---|
| indication：治疗指征 | 诊断+全部药品定位反流/溃疡/出血/Hp 等候选场景。诊断缺失或仅名称不足，需人工；不得凭“不含胃字”判无指征 | G2020 页 1、2、6、7；审方页 1、9 | 旧模板 rules.json:161-208 |
| gastroprotection：预防性保护 | 识别抗栓/NSAID 联用；既往出血/溃疡及风险因素不在表中时，不能自动放行或认定无指征 | 《口服抗栓药物相关消化道损伤防治专家共识》页 2、3、5、6；《抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版)》页 1–4；G2020 页 6 | 旧模板 rules.json:211-251；包 gastroprotection_risk_model.json:1 |
| drug_choice：药物/剂型选择 | 按具体通用名、规格、途径与适应证核对。未知剂型、过敏/妊娠/肝肾情况未交付则相应维度需人工 | G2020 页 3、7；《儿童质子泵抑制剂合理使用专家共识(2019年版)》页 2、3；优化页 8 | 旧模板 rules.json:99-102,424-461；包 special_population_guidance.json:1 |
| dose/frequency：剂量、频次 | 单次剂量要有单位；片/粒需要规格换算才能成 mg，包装量不等于单次量。系统做可解释换算，模型对照本次具体药物/适应证段落；无法换算需人工 | G2020 页 3、4（常规剂量/用法的旧资产线索）；优化页 3 | 旧 evidence_sources.json:20-42；包 dose_regimens.json:1；真实具体范围必须重新检索，不能用旧全药类阈值 |
| route：静脉是否有依据 | 给药途径只证明处方写了什么；不能推知不能口服/活动性出血/重症。缺 IV 使用背景需人工，不能把门诊 IV 一律判不合理 | G2020 页 3、4、7；审方页 5 | 旧模板 rules.json:463-503 |
| duration：疗程 | 本表头无疗程。数量×包装在单位/频次/按需/起止未明确时不能推算实际疗程；本期保留检查维度，标缺资料，不删除这项 | G2020 页 6、7；《咽喉反流性疾病诊断与治疗专家共识》页 11、12；具体注射要求另查 G2020 页 4、7 | 旧模板 rules.json:534-570；包 administration_constraints.json:1 |
| diluent/admin：溶媒/输注 | 处方中存在输液药品不证明与 PPI 同瓶；本表无配制/输注关系。仅有明确配制字段才能比对产品条件，否则需人工/该口服药不适用 | G2020 页 4、7（表 7/8 线索）；《儿童质子泵抑制剂合理使用专家共识(2019年版)》页 3 | 包 administration_constraints.json:55-113,191-211；known_limits.md 的 declarative-only 边界不移作硬判 |
| duplicate：多 PPI/酸抑制组合 | 在同一处方内识别不同真实药品实例；不能把“艾司奥美拉唑”子串再匹配成第二个“奥美拉唑”。P-CAB/H2RA/抗酸剂联用先提示，不能一律判不合理 | 审方页 1、9；G2020 页 1、3 | 旧模板 rules.json:118-159,505-532；parse_ppi_prescriptions.py:112-122 |
| ddi_clopidogrel：氯吡格雷 | 具体 PPI 分别查；奥美拉唑/艾司奥美拉唑不能泛化到全 PPI；缺临床风险背景或依据冲突需人工 | 审方页 3；《口服抗栓药物相关消化道损伤防治专家共识》页 4；《咽喉反流性疾病诊断与治疗专家共识》页 12 提供边界线索 | 旧模板 rules.json:253-291；包 ddi_catalog.json:1 |
| ddi_other：其他相互作用 | TKI、华法林、甲氨蝶呤、抗病毒药按具体药品查。仅华法林共现不等于禁忌，未给 INR 不能判监测正常；甲氨蝶呤不能一概当高剂量 | 审方页 3、5；优化页 8；儿童共识页 4 | 旧模板 rules.json:293-422；包 ddi_catalog.json:1 |
| pediatric/special：特殊人群 | 年龄可以触发核对，但无体重不能核儿童 mg/kg；未列特殊状态不可假设不存在 | 儿童共识页 2、3；G2020 页 3、7；优化页 8 | 旧模板 rules.json:424-461 |
| conditional_indication：化疗等条件性指征 | “化疗”本身不作为自动放行依据；原表缺详细 GI 症状/风险背景时需人工。不把住院 SRMD 逻辑自动套门诊 | G2020 页 8，§4.6.1 与 §4.5 的包出处线索 | 包 conditional_indications.json:1；negative_boundaries.json:1 |

`rules.json/evidence_sources.json/parse_ppi_prescriptions.py` 默认位于旧模板 `storage/skill-templates/ppi-prescription-table-review-v1/` 对应 references/scripts；“包”默认位于 `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries/`。这里不是 title-only 运行引用合同，实际运行必须用 doc_id/版本/页/receipt。

结果建议每个维度记录：check_key、assessability（checked/missing/not_applicable/not_checked）、初评结论、所涉 medication IDs/单元格 refs、触发事实、理由/建议、basis refs、缺口。处方总态建议：有已通过证据/事实检查的不合理项 → 不合理；无不合理但存在阻断或必要维度不可判 → 需人工；所有适用必查项均完成且有依据 → 合理。“不适用”要有理由，不能把缺失疗程写成不适用以凑合理。**这是建议的聚合口径，需用户/药师确认；保留用户三态，不替换成旧四态。**

“不合理”可与其他维度需人工并存，汇总主态仍不合理并显示检查缺口。技术失败独立于三态：执行 failed/pending 未产生初评时结论为空，不伪装成需人工；界面单列失败/未运行，以便继续处理。

## 6. 接线、改动清单、切片、测试与风险

### 6.1 平台路由与接线图（拟议，不是现状）

主轨：`runtime_mode=workflow`，`general_workflow_v2`，已有 Python V2 executor。不要选择 clinical_table_batch，也不套需要 encounter 的 check_one_record material_plan。共享的是表格纯材料 owner、知识检索 owner、受限 llm、host receipt、已有 V2 调度/持久化模式；本期落实 PPI workflow binding，**不宣称 file 输入已接进现有 Skill material_plan**。后续 Skill 绑定必须调用同一 owner，不能复制一套 PPI 解析/证据逻辑；若要求本次交付可选 Skill binding，需要另外确认该扩展范围。

```text
上传运行对象 file
  → 结构预览/列对应确认（不调用模型）
  → table_prepare（拟增确定性节点，产完整处方 list<object> 与来源）
  → iteration（固定 PPI 组合，串行）
       不含 PPI：保存 skipped_no_ppi，模型 0 次
       含 PPI：
         template_transform（系统按药名+诊断+检查主题拼检索问题）
         → knowledge_retrieval（现有，宿主调已绑定可读 KB）
         → llm（现有 object 输出，一次逻辑初评，无 tools）
         → table_review_result（拟增确定性合同节点）
         → 该处方结果与账本提交后再下一张
  → output（现有，返回已保存结果索引）
  → 宿主投影科室/医生/问题类型汇总 + Excel（无模型）
```

为什么加两个确定性节点：已有文件节点只交文本，缺处方列表；已有 llm/output 不校验每条初评的事实/指南绑定。table_prepare/table_review_result 是单一实现 owner，不是新 runtime。专业检查要点/词表/三态规则放固定 PPI workflow 资产；不要让通用节点内写全医学规则。

输入/配置冻结：file_id + 文件 hash、sheet、header_rows、data_start_row、列坐标映射/配置版本、处方分组键、全部处方 item_key/药品行 IDs、PPI 词表版本、workflow 版本/执行 hash、检查清单版本、KB 精确身份。运行快照拟落 `general_runs.inputs_json`（`backend/app/core/database_pg.py:3262-3273`；输入配置另计 hash，不能冒充已发布 workflow 的执行 hash）。用户可复用的列对应只包含表头/坐标/分组规则，**不包含患者实例值**。最小拟议做法是在现有私有运行入口增加“复用我上次的列对应”：按 user_id/run ACL 读取本人历史运行，只投影映射部分到新预览，并重新确认；这是待接线能力，不是现有 UI。固定 workflow 的默认映射可放版本配置 `skill_versions.skill_config_json`（同文件 `:452-464`），个人选择不得修改共享已发布版本。不要为此新建模板服务；如需独立命名、跨用户共享模板，另列范围和成本。

分组：XLSX 用合并范围 + 明确处方键核对；同一患者不同处方分开，跨 sheet/日期/科室/医生的同号冲突不得无声合并；CSV 必须确认重复处方号/连续空字段的边界。孤儿药品行、字段冲突、越界/被截断、无法确定分组阻止该项派发并提示核对。不得丢未知药名或非 PPI 药品；一张处方最多多少药品行也必须做有界材料检查，超限需人工，不能截断后称完整。

检索：按完整处方中 PPI+可能相互作用药品、诊断及固定检查主题生成**确定性 query**。先复用一个 knowledge_retrieval；若五题/初期材料检查发现重要维度缺依据，在同一次判断前补确定性分主题检索，不添加主题规划模型。现有 material template 会先让模型规划主题（`material_blocks/templates.py:11-16`），不适合骨架的一次判断要求。本期不调全局检索/rerank，不用旧 source_refs 补空命中。

现有检索真实边界：`general_workflow_v2_executors.py:937-965` 冻结 scope 并与实时绑定/ACL 相交；`tool_runtime/search_skill_kb_tool.py:573-637` 走 gateway、截可见结果和 content[:500]、mint receipt；V2 `:975-998` 汇总为最多 12000 字符，hits excerpt 最多 600。**裁切后真正交付的子范围**才可引用；不能从 source catalog/未交付 parent_context/旧命中中补引用。长表格指南片段被截断导致条件缺失，应标依据不足，不默默增大预算或修改检索全局策略。

模型：不改全局路由。V2 按 frozen target 调用，无 tools（`general_workflow_v2_runtime.py:1339-1342,1490-1534`）。用户指定 27B 判断保留；当前 DB route 未查，若并非合格 27B，先报告冲突，另请用户决定，不静默换模型。一次“逻辑判断”不保证一次 HTTP attempt：registry `backend/app/llm/registry_runtime.py:719-730` 默认有重试。建议 PPI 判断局部 max_attempts=1、node error_policy stop/max_attempts=1，失败由显式继续触发新 attempt；不改全局 retry。当前 `_make_llm_invoke` 只返回字符串且不传 max_attempts/item context（`:1496-1534`），实施必须在此既有调用点接局部策略和逐项 usage/attempt 归属，不能只改节点配置就宣称调用次数/成本可见。模型对象输出还受现有 schema depth=4、fields=50 限制（`general_workflow_v2_registry.py:452`）；采用有界检查条目、短事实/来源引用 ID，宿主回填原文/页码，合同测试验证不超界。

逐问题证据门：现有 `exec_llm:1062-1083` 只证明 adopted ref 属于候选并满足 JSON schema；允许空 used_source_refs（`:1163-1175`）。拟增 result 合同检查必须核对 item/medication/单元格成员、每个问题的非空 basis_refs、当前项实际交付 receipt、具体 quote 子范围、标题/版本/页由宿主回填。缺依据/引用不合法的临床判断降为需人工并写“依据未核实”，保留安全诊断；解析/模型协议彻底失败则 item failed。**字面存在/出处真实仍不证明指南语义支持结论**，需模型理由与药师验收；不添加第二个 judge 模型，也不声称新 gate 能自动判临床正确。

可靠迭代：在同一 V2 iteration owner 中扩展受控 table_review profile，沿用现有 ledger/锁/CAS/commit/heartbeat 的模式，增加表格 item_key/frozen_input/result/cost/evidence snapshot，不填假的 encounter_id。拟让原 encounter 列仅对 encounter profile 必填，用 profile 约束隔开；旧就诊项上限 50 保持。本期建议 table profile 上限 **60**、串行；300 仍保留原建议但待批准与预算核实。不选择自动拆多父批次作为绕上限办法，因为会新增跨父汇总/恢复身份。校验器必须以受控 profile 上限估算 body 节点执行，仍守 500；拟议 4 节点 × 60 + 外层约 4 = 244，不能只改执行常数（`general_workflow_v2_service.py:1483-1488,2116`）。

每项执行一次完整 body 后保存 canonical 结果、实际交付/引用/成本，再提交 item success；存储失败停派发。保存结果与完成标记尽量同事务，若模型返回后事务前中断只能标 outcome_unknown，由继续策略明确再试可能新增调用，不能承诺 exactly-once 模型。成功/需人工/skipped 均终态不自动重评；pending/技术失败可继续；已运行线程未终止先等待/确认，迟到 attempt 不覆盖新项。KB/file/映射版本漂移拒绝继续，不能换最新源。

预算：仅通过图结构/资产 hash 校验的固定 PPI 组合有按 N 计算的有限父/iteration 时间；建议沿现有 N×300+600 秒公式但实际检索/模型总预算应在首轮测量后确认，不能继续声称 10–20 秒。普通 V2 的 600 秒和 encounter 策略保留。每个 item 统计 logical call、HTTP attempts、token、duration；usage 缺失写未知，不写零；父的判断调用是各处方之和，**这里不是第二刀“父零模型”结构**。系统检索的 embedding/rerank 成本与判断调用单列。

结果/汇总：页面与 Excel 读同一个已保存 canonical 投影，不再让模型总结。总处方数 = 无PPI跳过 + PPI处方数；PPI处方数 = 合理 + 不合理 + 需人工 + 技术失败 + 待处理；PPI药品行数单独计，不与处方数混用。问题类型为固定检查键，按“受影响处方数”去重统计，明细另计问题条数，跨类型不相加当总处方数；科室/医生从冻结处方字段取，缺值列未提供。Excel 建议逐处方、问题明细、总体/科室/医生/类型统计三个 sheet；包含本次出处和未覆盖维度，跳过/失败/待处理也不丢行。

### 6.2 拟改清单（当前锚点，不是已修改行）

| 文件:行 / 新文件 | 必须解决的当前失败 | 后续改动与验收指标 |
|---|---|---|
| `backend/app/skills_runtime/prescription_review_engine/table_parser.py:57-112,151-216,219-255`；旧模板 parse 脚本 `:176-248,331-339` | 缺显式列坐标/处方语义/通用 provenance | 迁出共享读取/分组 owner（拟 `backend/app/services/table_prescription_material.py`，新文件）；保留旧 parser 行为；新层增结构声明/冲突检测/所有列来源，60/122 对账。不修改旧 engine 判定 |
| 拟 `backend/app/services/table_review_result_contract.py`（新）；`general_workflow_v2_executors.py:1062-1087,1965-2021` | 三态无逐问题证据/事实/覆盖门 | 确定性结果合同、聚合与缺依据降级；虚假 ref、漏维度、跨处方实例全部拒绝/降级 |
| `general_workflow_v2_registry.py:105-113,660-705`；`general_workflow_v2_service.py:1529-1540,2059-2140,2290-2305`；`general_workflow_v2_executors.py:2026-2039` | 目前 NodeSpec/validator/executor 闭集缺表格 binding | 注册 table_prepare/table_review_result；固定 table profile 60 项/串行/估算边界；旧节点合同/普通限制不变 |
| `runtime_capability_catalog_sources.py:34-54,184-201,224-248`；policy/acceptance JSON；`scripts/build_runtime_capability_catalog_policy.py:1` | 新能力否则覆盖校验失败或伪称 accepted | 补现有 NODE_TEXT/NODE_CATEGORY 后从原 owner 投影新 binding、登记四段文案/边界/依赖/fingerprint；默认 trial/pending，有真实验收再认证，不手改全目录接受状态 |
| `backend/app/core/database_pg.py:3241-3259,4752-4757,6648-6685`；`backend/app/core/database.py:81-82`；`workflow_v2_iteration_store.py:8-71` | ledger 固定 encounter/50，没有处方结果 | 局部扩展 profile/item_key/input hash/result/evidence/cost；现有 init_pg_tables/create_all/幂等迁移路径必须同时照顾新库与已有库（含旧 CHECK/NOT NULL）；旧 encounter 行保持兼容；跨连接持久化/迁移回归。此为待确认 schema 改动 |
| `general_workflow_v2_runtime.py:378-392,1018-1045,1085-1130,1272-1283,1490-1534`；`batch_check_service.py:24-48,211-282,471-514` | 表格尚无可靠迭代/恢复；item 成本未分配 | 共用 V2 可靠控制原语，table profile body 执行/保存/继续/取消；不复制第二套 job loop，不扩 encounter 资格；本组合 max_attempts=1 与逐项成本归属 |
| `general_task_service.py:857-881,1060-1065,1910-1940`；`skill_run_router_service.py:1786,1836-1838`；`backend/app/api/v1/skill_runs.py:161-192,340-348` | 现有 batch 业务 API/结果 surface 只认识 encounter | 接具体 PPI 表格 preview/start/read/continue/export 的薄入口和保存投影；保留 existing general run lifecycle/权限，正式包装必须有既有发布 proof |
| `batch_check_export_service.py:15-74`；`backend/app/services/object_access_policy.py:82`；`backend/app/core/storage.py:222-244` | 固定就诊 Excel 列；文件重读/权限边界 | 复用 writer/文本保护/下载响应；表格独立列配置，同一投影；preview/run/continue/read/export 每次核 file/run ACL，无新增分享机制；存储 resolver 复用，不预设需要改其实现 |
| `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:535-543,1014-1021`；`RunResultRenderer.tsx:41-43`；`frontend/src/lib/api.ts:13341-13356` | 缺两层列对应、整处方预览、PPI 三态 surface | 增专用表格准备/汇总组件（拟新文件），运行页识别精确 workflow asset，复用上传/进度/继续/下载；不重做全平台 IA |
| 拟 PPI workflow 资产（新，最终位置按现有编译/发布库存确认） | 旧模板/包不是该组合 | 硬编码图拓扑/三态 schema/检查清单/词表版本与可配置列对应；用现有创建/编译/发布 gate，不自动发布或改 DB 安装 |

表内除明确根路径的文件外，Python 服务均在 `backend/app/services/`。新增文件没有现行行号，不虚构 file:line。存储 resolver 和 schema 初始化/升级入口已读；本轮未执行迁移，不能据此估为“只加列声明就完成”，已有库的约束升级须以 S4 隔离 PG 测试验证。

每一项都对应已观察阻断：解析准确、每问题证据、60项可执行、逐项保存/恢复、汇总/导出。延后任一项则相应原验收条件不能成立；全卡片产品化、任意 Skill file binding、全局模型/检索重构不在本清单。

### 6.3 实施切片（必须按次序；每片独立可测）

| 切片 | 交付与独立通过条件 | 测试/延后影响 |
|---|---|---|
| S1 确定性表格材料 | 共享 owner 支持指定 sheet、两层/单层标题、合并锚点、坐标映射、完整处方/药品行、PPI 识别、结构预览；旧解析结果不变 | 合成 1–5 行处方、60/122 同结构布局、同患者多处方、重号/跨sheet/孤儿/映射冲突/单位负例。无 DB/模型；不做则分析单位错误 |
| S2 逐处方合同与专业内容 | 三态+assessability+固定类型+表格实例引用+本项 basis/quote 绑定；一张处方其他药品保持；旧词表/清单只作内容 | Fake receipts/指南与合成处方：有依据、不含PPI、无诊断、漏维度、伪页/伪ref、未交付quote、跨处方ref、别名嵌套。无真实模型；不做会产生无依据“不合理” |
| S3 V2/目录/固定资产接线 | 两个确定性 binding、现有 retrieval+llm；file→list<object>→受控串行组合；固定 profile 60，普通50；27B 路由有资格才可用 | 静态 graph/schema/catalog 正负例、61项拒绝、500节点限制、不能客户端自称 table profile、max_attempts=1、无 tools、旧图回归；不做则“样板”只存在于计划 |
| S4 账本/保存/继续/成本 | 同一账本支持 table profile；每项提交/失败隔离/CAS/冻结/有限预算/取消；成功不重跑 | 独立 *_test PG 合成 fixture，第二项失败第三项完成、提交故障停止、双继续单执行者、成功后补账、迟到结果/活线程/权限与源漂移；模拟时钟测超过600秒，无长等待；不做则真实60批中断不可恢复 |
| S5 入口/同源汇总/Excel | 上传→列对应→整处方预览确认→运行；结果可复看，科室/医生/类型计数与Excel同源 | 前端 DOM/API fake，后端 workbook数值/文本类型/公式字符，导出失权拒绝、失败/跳过/待处理不丢行；不做则用户不能核还原或得到所定产出 |
| S6 真实60张与暂定标准比对 | 只在后续真实运行授权后处理患者内容；严格沿用户已定顺序：Claude 在看 workflow 结果前独立判60张，暂定标准存仓库外 `~/.yxdp2/ppi-gold/`；再运行、逐张比对，不一致回指南原文记录谁对；药师有空再复核，优先不一致项 | 解析层60/122/PPI识别全对；报告与 Claude 暂定标准的一致率/不合理召回、三态混淆/可判覆盖率，不能称药师金标准成绩；逐问题证据100%、失败/继续/Excel对账、逐项成本。药师最终指标/目标阈值仍待其标注及首轮后确认，未通过保持 trial |

实时 KB 只读核查和五题探查应在 S2 临床内容定版之前补完；源未核实不妨碍 S1/合成合同设计，但不能带着未核实页码进入真实临床验收或认证。

### 6.4 测试计划与本次证据

**本次已做**：读 Git/上述 owner；只读 Excel 结构；一次合成表头函数探针。**未做**：下面的单测/PG/UI/模型/药师临床验收。不存在“全部测试通过”的结论。

后续复用现有用例作回归起点：`backend/tests/unit/test_prescription_review_engine_v0.py`、`test_ppi_prescription_table_review_v3_parser.py`、`test_general_workflow_v2_registry.py`、`test_general_workflow_v2_runtime.py`、`test_general_workflow_v2_grounding.py`、`test_batch_check_pg.py`、`test_batch_check_s3s4_pg.py`、`test_batch_check_export.py`、`test_runtime_capability_catalog.py`。本次只确认这些文件存在，不继承其旧通过记录。

拟新增专项测试：table_prescription_material（纯结构/分组）、table_review_result_contract（证据/覆盖/聚合）、workflow_v2_table_review（graph/profile/预算/成本）、table_review_pg（事务/继续/ACL）、前端 TableReviewPrepare/TableReviewSummary DOM。不跑全库/大规模模型评估来代替原复现。

PG 测试仅用显式 TEST_PG_DSN、隔离 *_test 库/随机 schema 的合成数据，禁止 fixture 写本次 pharmacy_review 主库。真实表不拷进仓库、不输出患者数据进日志/截图/报告；保存验收摘要用匿名序号、计数、hash，不用真实处方号/日期/诊断等。Claude 暂定标准严格存用户指定仓库外 `~/.yxdp2/ppi-gold/`；药师后续金标准放受控位置，只提交脱敏验收摘要。本轮不创建这些患者内容文件，也不安排模型调用。

### 6.5 风险与边界

1. **输入不完整使“合理”比例虚高**：疗程、IV/溶媒背景、体重等缺失会产生需人工；必须报告可判覆盖和维度缺口，不能只报总体一致率。缺资料保留用户检查范围，以缺口说明落地。
2. **指南内容与实际交付不是一回事**：旧 source_refs、同名标题、候选、截断片段都不能替当前实际段落；没有临床支持只可需人工。五题检索尚未完成是实际实施前缺口。
3. **旧事实按患者串处方**：不得直接调用 build_table_patient_facts 当每张处方结果。要保留原药品实例，避免药名别名制造重复。
4. **私有患者数据进入通用文本/trace**：表格准备直接读已授权文件，不预生成全表 inline_context；模型仅收判断所需处方字段，去掉患者ID/名字、医生/科室标识等不必要身份值。业务展示在受控授权内回填；不改全局日志/权限体系。
5. **长批/中断重试成本**：60张超过现有限制，10–20秒未测；API逻辑调用与HTTP attempt分开。未知模型结果不能宣称无成本重放，已成功项不重跑。
6. **共享代码回归/并行开发**：第二刀、统一目录和本任务涉及同一 runtime/ledger/catalog 文件；按当前 HEAD 冻结切片，实施前重读外部改动，限定文件与合同，不重做已经完成的第二刀。
7. **临床状态越权**：保留三态初评并另列药师终审状态；旧 pilot/模拟筛查内容未批准，不移作正式临床决策。阈值和标准优先级仍待用户/药师确认。

Now 为上述最小完整链路；Later/Not needed 完全沿骨架。无需新队列、独立批框架、通用规则引擎、第二 judge、全局模型迁移、HIS/病历中心联接或全卡片产品改造。

## 7. 骨架与实际不符、未决选择和实施门槛

| 原表述/隐含前提（原文保留） | 现场冲突/缺口 | 本稿处理 |
|---|---|---|
| “一行一条处方/医嘱”、同时真实表多行处方 | 物理行是药品；table_parser 输出物理行，facts 按患者聚合，见第1项 | 用户任务单位仍是一张处方；把“一行”解释为导入规范化后的业务项，不能按Excel行直接判断 |
| “60张、123行” | XLSX A1:R125、数据4:125，结构60组/122行 | 不改原文，标123待纠正；结构验收暂以实际122核对，不输出患者值 |
| table_parser.column_mapping 可当列对应 | 实为别名扩展，模糊选列；同文件:57-112 | 增显式坐标/表头配置/预览确认及私有复用，不能宣称已有对应UI |
| 两层/合并处方可以全部原样复用 | generic parser能恢复本表标题，但无处方组；模板可固定分组但无共享provenance/灵活映射 | 两者纯逻辑复用；不复用旧patient聚合和筛查运行 |
| 第二刀可靠批量方式能直接用于任意表格 | batch_check fixed encounter资格；store非空encounter/version且<50 | 扩现有表格profile，不冒充已有接通、不造新框架 |
| “最多300、单张10–20秒、考虑并行2–4” | 通用50/600秒，table病例未测；encounter固定串行 | 这些原为建议而非已定。建议初始60张串行，局部受控上限；300/并发保留待拍板，不偷改全局限制 |
| 业务卡片/样板可以直接选 | 所读目录样板只有check_one_record trial；表格卡仅决策/验收题 | 新PPI workflow可成为该卡的试用样板，不能称已验收业务卡或顺带完成N-6 |
| “每张一次模型判断”复用check_one_record | material template先模型规划主题，再判断；registry还有HTTP重试 | 用V2系统确定性检索+一次判断；本profile关闭隐式重试，显式继续另记attempt |
| “不合理有引用”现有V2自动保证 | exec_llm允许空引用，只校候选ref/schema | 增逐问题事实/依据/交付范围合同；结构合法/receipt不证明医学结论正确 |
| 疗程、溶媒等都能判 | 本表头没有这些字段/配制关系，门诊缺住院上下文 | 保留用户维度；缺资料需人工/有理由的不适用，不从数量推真实疗程、输液行推同瓶 |
| 多份指南冲突以2020为准 | 骨架明确是待拍板建议；live版本、文档身份、原页未核 | 保留该建议；未确认/场景特定规则冲突并列并需人工，不静默判优先级 |
| 汇总“总数/PPI行数/三态”相加 | 处方与药品行分母不同，另有技术失败/未处理 | 两个数量分开；主态统计不吞失败，问题类型按处方去重，见6.1 |
| 旧包词表/规则已有金标准 | 实际规则draft/模拟，原表无结果；旧测试不是这张表药师Gold | 保留两层验收：产品核解析、药师核临床；阈值首轮后决定 |

### 用户需要确认的具体选择（不重开已定项）

1. 原“300张”建议是否接受改为**先60张、串行1**，只给固定 PPI workflow 局部上限和有限预算；若必须300，需要明确同意其profile/schema/执行估算/时间成本扩展，不能称已有能力。
2. 原诊断缺失→适应证需人工建议是否确认；是否接受本表缺疗程/IV/配制背景等时保持维度缺口、总体可能需人工较多。
3. 原2020指导原则优先建议是否确认；在实时文档和页码核对后再冻结具体版本；同名/说明书场景冲突仍显式报告。
4. 原入口“新建任务/能力中的直接运行workflow”建议是否确认；建议先在现有精确workflow运行页加上传/列对应/预览，不同时建设全五业务卡。保留最终入口要求，不把全平台卡片工程加入本期。
5. 三态作为模型初评、药师终审另列，以及5节的处方总态聚合口径；技术失败另列不归需人工。不是改用户输出三态，而是补足其含义。
6. 本稿拟新增两个确定性binding与已有ledger局部schema扩展，是否批准；本次只交PPI workflow binding，不承诺任意Skill file材料绑定已经存在。
7. “123→实际122”的结构冲突确认，以真实解析验收再次对账。患者内容仍只在后续获准的真实平台验收中读取。

### 当前交付状态

七项已给出代码核实、建议接线、改动锚点、切片、测试和风险；**第3项实时数据库清单/五题命中、第5项当前KB原页与药师临床核对未完成，原因是数据库连接被沙箱拒绝且旧仓库转述不足以替代原页**。不把这两项写成验证通过。

**NOT READY（实施/真实临床验收）**：须先确认本方案取舍，补允许环境里的只读KB/资产核查，再按S1–S6实施。规划文档已交付，不意味着功能、目录认证、临床质量或上线已READY。

是否确认本稿的接线方案和上述选择？此确认门来自 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md:25-27` 原文：“最后必须明确询问用户是否确认;未确认前不得进入实现”。本轮仅写计划，没有进入实现，也没有提交或发布。

## 8. 用户确认（2026-10-04，覆盖上文冲突处）

- 选择 1、3、4、5、6、7：**同意**（先 60 张串行 1；2020 指导原则优先、冲突列出；入口先放该 workflow 运行页的上传→列对应→预览→运行；三态为模型初评、技术失败单列；新增两个确定性 binding 并扩展现有账本；实际 122 行）。
- 选择 2 **改为**：本表 60 张处方**都有诊断**，适应证必须逐张判定；只有诊断本身含糊（如仅"腹痛""腹胀"）或数据缺失/矛盾时才判需人工。**疗程可算**：由宿主按 规格×数量÷(单次剂量×每日次数) 确定性算出"本处方用药天数"（像病历检查的 compute 积木一样由系统算、模型引用），对照《处方管理办法》门诊用量规定和指南疗程判断；算不出（单位不一致等）才记缺口。静脉处方的溶媒/配液按表内同处方药品行判断。§7 中"不从数量推疗程"作废。
- 知识库 PPI 相关可检索文档（Claude 只读核查）：2020 指导原则、审方规则共识、优化应用共识、儿童 PPI 共识（2019）、咽喉反流共识、抗血小板消化道损伤共识（2012）、口服抗栓药消化道损伤共识；另有旧 seed "PPI 表格批量规则筛查参考依据"（不作为依据）。10-04 误传的 3 份重复已删除。

## 9. 机构点评口径（2026-10-05，产品负责人确认；后两条由负责人授权 Claude 按临床判断拟定）

1. **PCI 术后且本处方无抗血小板药**：“PCI 术后”不构成 PPI 适应证。若同一处方另有确定的 PPI 适应证（如反流性食管炎、慢性胃炎、消化性溃疡），按该适应证判定；没有其他确定适应证时，适应证判“不合理”。
2. **可疑诊断**：诊断带“可疑”“疑似”“？”“待排”“待查”等不确定表述的，不作为 PPI 适应证成立的依据；同处方另有确定适应证时按其判定。
3. **超过 7 日用量**（依据《处方管理办法》第十九条；本院处方表无“医师注明理由”栏）：按 **PPI 所针对的适应证** 区分急慢性，而非患者是否另有慢性病。
   - 急性适应证（急性胃炎、腹痛、消化不良、上感等伴随护胃等）：供药天数 > 7 日判“不合理”（急诊 > 3 日）。
   - 慢性适应证（GERD/反流性食管炎维持、慢性胃炎、消化性溃疡疗程、长期抗血小板/抗凝时的预防）：允许超过 7 日，但须在指南推荐疗程内；超过指南疗程上限仍需指出。
   - 宿主确定性计算“适应证急/慢性分类 + 供药天数 + 指南疗程”，模型负责措辞与引用；判“不合理”仍须有本次交付的指南原文依据。
