# Vocabulary S4 实施报告

日期：2026-10-05。工作树：`yxdp2-wt-vocab`；分支：`feat/terminology-s4`。

**结论：S4 READY。定向 77 项全过；全套 11,811 项相对 origin/main 新增失败/错误 0，但保留 210 条既有问题。L7 只读收集 146 条、matched 91 条、数据库写入 0。**

## 冻结目标与边界

仅实施已批准的方案 v1 §7 S4：从既有结构化结果和转录中盘点 frequency / route，提供默认 dry-run 的部署工具、两张队列表和可重跑的增量采集。完成条件是：失败/无事实/余文有明确账目；物理出现位置幂等；unknown 不计 matched；出处和聚合受原 ACL 限制；合成 PG 测试通过；全量与 origin/main 比较；3 个 L7 样本只读计数。

开工 HEAD 与 origin/main 均为 `6ea1d5358d75ee6e0d4529fc8dfc3eeb109125bc`。原有未跟踪的 S1/S2/S4/v1 日志和 S4 prompt 保留。未修改 `.env`、模型配置、Skill 资产、前端、运行服务或 M4 `patient_record_facts*.py`；没有提交代码、发起模型或 OCR 请求、重新生成事实、审批/发布词项。S3 的实时事实处理接线留在后续切片。

## 变更

| 文件 | 改动及必要性 |
|---|---|
| `backend/app/core/database_pg.py` | 只新增 `terminology_candidates`、`terminology_occurrences` 的 SQLAlchemy 元数据及约束/索引，沿既有 `metadata.create_all` 入口 expand-only 创建；无旧列/旧表改写 |
| `backend/app/services/terminology_collection.py` | 独立的只读盘点、物理位置去重、来源/队列写入前重验、增量 upsert、按当前 ACL 筛选后聚合 |
| `backend/app/services/document_rag_reset_service.py` | 扩展既有封闭依赖清单的 owner/field 列表，将 occurrence 的 parse FK 与 JSON 出处登记为 preserve；这是新增表使既有安全盘点拒绝运行的直接回归修复，不改变重置执行策略 |
| `scripts/collect_hospital_vocabulary.py` | 显式 DSN / 用户 / 输入 manifest / 仓库外报告；默认只读，显式 `--record-candidates` 才写队列；终端只打印计数 |
| `backend/tests/unit/test_terminology_collection_s4.py` | 22 项合成纯函数/隔离 PG/CLI 用例 |
| 本报告 | 结果、边界与未覆盖结构；完整日志及盘点输出留在仓库外 |

## 读取和覆盖语义

- 必须显式指定 version + generation，可选 parse_run；另支持既有表审核 `table_run_id`。不追随 current generation 指针自动切换，不扫描全院全部患者。
- 用户从现有 users 表读取，要求 active，并沿 patient_record_access 的 role / chat_first / 上传者检查。voided 版本拒绝。临床审核能力不授予其他上传者的病历权限。
- 核对源文件 SHA、parse 的 document/file/hash 绑定、页 artifact / 原始响应 SHA、structure artifact / 绑定和 generation snapshot 绑定。坏 artifact、缺 generation、缺结构不会伪造词项。
- 读取工作检查点的 atoms、已保存映射与结果；成功、失败、pending、no_fact 均留下覆盖账目。原映射 cell 优先，不依赖匹配成功才入清单。已有 literal header 映射可作确定性补充。
- 读取已保存 medication_order facts / sources；详细原始字段沿物理 cell 或短词唯一 span 定位。用原始 fields / field_spans，不用 normalized 替换原文。
- 在固定 generation 转录上调用既有纯 medication projection，读取 items / unresolved_items / excluded_items 的 raw 字段和 field_sources。这里是确定性投影和词法盘点，不触发 OCR、结构/事实识别任务或模型。投影无法定位或无法构建时明确列缺口。
- 整个已映射字段为 unknown/复合条件时，不允许旧投影从中截出一个已知子串再把它计为 matched。只有本次固定词库的 `status=matched` 才进入 recognized 计数；broader_only / ambiguous / unknown / unclassified 均不进入。
- 映射 name cell 中由既有剂量后缀语法定位的短用法尾部保留；无法确定维度的复合余文标 unclassified，不编造 route/frequency。未能定位为短词的自由叙述只记缺口。
- 表审核仅读取已冻结处方材料，包括失败 item 的原 cell_refs；核对现有 run ACL、文件可见性/active 生命周期、平台私有来源排除和文件 SHA，不重读 Excel 做重新识别。Excel 没有病历医院确认链，落 unknown-source / 公共匹配；不接受任意医院覆盖参数。

不能将本工具称为“全文所有写法穷尽”。未映射行、结构不可靠行、无 generation/work 的单元、普通叙述、短词超长/缺唯一 span、未映射表列均明确输出 `coverage_gaps`。表格源缺少既有 frozen material 时显示缺口，不新建识别任务。

## 存储、增量、隐私和 ACL

候选聚合键为 scope × dimension × 精确 raw SHA-256。保留大小写/空白等原词变体，match_key 只作展示归组。候选状态与观察匹配状态分开；suggestion_json 固定为空并受 DB CHECK 约束。本片不提供审核/发布 API。新增 occurrence 不重置 reject / approve / revision / reason。

occurrence 键使用 version + parse + 物理 unit/page/row/cell/span（表格使用 file/hash/sheet/anchor）+ dimension + raw hash。逻辑 M3 document、generation、matcher 不进入物理去重键。新 generation 同源同位置不增加计数，观察履历追加保存 generation / parser / 固定 release ref / 匹配状态 / 身份确认引用；旧观察保留。不同 parse 版本保留独立出处，可在详细报告按 parse_run 分开查看，不将总词项数称为患者真实出现次数。

记录前重新核对版本、文件、generation、work 快照、structure、页 artifact、医院确认和权限；来源/检查点漂移失败。写入事务只 INSERT/UPDATE 两张队列表；候选及 occurrence 全批原子回滚。并发/失败产生的数据库错误不会吞掉；修正原因后以同一 manifest 重跑可恢复，已写位置不会再增次数。

队列/报告仅保存短原词（上限 80 字符）、hash、owner 和白名单位置引用/版本元数据。不会传播 excerpt、全文、患者字段、服务端 artifact 路径。超过短词边界显示 gap，不截断后伪装成术语。CLI 错误不输出 DSN、SQL 参数、患者内容或本机源路径。报告临时文件与最终文件权限为 0600，失败清理临时文件，可重试。

`visible_occurrences` / `visible_report` 每次沿当前用户与来源 ACL 过滤，再计算次数及 top unknown；无权限的出处、短词和次数均不返回。viewer 可按原规则读取自己可读来源，但不能 record；非临床 member 不能 record；admin / 有临床审核能力的非 viewer 可 record，仍受来源 ACL 限制。inactive / chat_first 拒绝，voided/删除/私有来源的历史 occurrence 保留但从当前可见聚合隐藏。

## 工具使用

从仓库根执行；输入/输出路径、用户和 DSN 均显式提供，不读取 `.env`，不调用 init_db。

```bash
backend/.venv/bin/python scripts/collect_hospital_vocabulary.py \
  --dsn postgresql://postgres:postgres@127.0.0.1:5432/<数据库> \
  --user-id <现有active用户> \
  --manifest /仓库外/inputs.json \
  --output /仓库外/inventory.json
```

```json
[
  {"version_id":"上传版本", "generation_id":"既有generation"},
  {"table_run_id":"既有表审核run"}
]
```

默认详细报告含医院 scope × dimension × status 计数、最多 50 条 top unknown（按计数排列，保留状态）、短词和位置引用，以及覆盖缺口。`--counts-only` 不导出任何短词或来源标识。本轮真实 L7 使用此模式。显式 `--record-candidates` 才进入写队列阶段，仍不批准/发布 alias；目标 DB 必须已通过标准 DDL 入口部署两张新表，工具不会暗中做迁移。

## 定向验证

在 `backend/` 执行，指定 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test`：

```bash
.venv/bin/python -m unittest \
  tests.unit.test_terminology_collection_s4 \
  tests.unit.test_terminology_vocabulary_s1 \
  tests.unit.test_terminology_vocabulary_s2 -v
```

**最终定向 77 项全过，0 failure/error，7.307 秒。**其中 S4 22 项、S1/S2 39 项，另有既有文档 RAG 重置 service/CLI、单项 M5a artifact 保护与能力目录封闭检查。最终组命令是在上述命令后追加：

```bash
tests.unit.test_document_rag_reset_service \
tests.unit.test_document_rag_reset_cli \
tests.unit.test_patient_record_m5a.M5ATests.test_voided_fact_artifacts_protected_from_kb_operations \
tests.unit.test_runtime_capability_catalog.PolicyTests.test_all_registered_keys_are_covered_and_new_keys_fail
```

最终组显式加 `PYTHONPATH=..`，供既有 CLI 测试的 `backend.tests` 导入；日志为 `targeted-final.log`。PG 用随机隔离 schema 和合成文件，退出删除测试 schema；未对主患者库运行 DDL/record。

覆盖：匹配/未知/歧义/上位/missing 的计数门；失败/no_fact/pending/无结构/坏 artifact/缺 generation；短用法余文；三个 projection bucket；未知整字段不能被子串升级；新 generation 同物理位置履历；重跑不重复及拒绝状态不变；医院 scope 隔离和公共 fallback；源/检查点漂移；队列故障回滚重试；viewer/member/临床 reviewer/admin、inactive/chat_first/voided；表材料私有来源/删除/非 owner；默认 CLI 零写入、输出在仓库外且失败可重试；短词以外的患者文本和 server path 不进入输出。

## 全套比较

正式基线来自 origin/main 同 SHA 的隔离 Git checkout；与当前工作树均从 `backend/` 执行相同命令，使用同一指定测试库和既有测试隔离规则。没有把缺 Git 元数据的 archive 诊断轮用作最终基线。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test \
  <同一backend虚拟环境>/bin/python -m unittest discover -s tests -t . -p 'test_*.py' -v
```

| 代码 | tests | failures | errors | skipped | 秒 |
|---|---:|---:|---:|---:|---:|
| origin/main `6ea1d5358` | 11,789 | 88 | 123 | 66 | 344.924 |
| 最终 S4 | 11,811 | 87 | 123 | 66 | 344.089 |

按 unittest 正式错误段（前一行为 70 个 `=`）提取完整 `(ERROR/FAIL, test id)`，排除测试内部故意输出的 CLI ERROR。**新增 0；只在 main 出现 1；当前保留 210 个基线问题。**增加的 22 项恰为 S4 用例，全部通过。main-only 项为 `test_manual_weight_pilot_input_can_close_renal_gate_without_leaking_value`；本轮通过，未改相关代码，不将它计为 S4 修复或效果提升。

最初全套定位到新 occurrence 的 parse FK 使封闭依赖清单报 unclassified，连带阻塞重置盘点与 M5a artifact 保护。最终只扩展已有 preserve 声明的 owner/field 列表，闭合新增表的来源归属；没有新增能力目录条目或改变重置执行策略。以上相关现有回归及全套均已验证该回归关闭。

既有问题包含缺失 local-only 测试资料/源 manifest、从 backend 执行时部分旧测试使用错误的根路径、过时 mock 等。本片没有修复这些无关问题，不宣称全量全绿，也不把约 344 秒作性能改善证据。

证据均在仓库外 `/private/tmp/vocabulary-s4-evidence/`：`main-git.full.log`、`final.full.log`、`targeted-final.log`、`full-comparison.json`、`final-files.json`；中间诊断轮有单独日志，不混入最终数字。最终代码 hash 与冻结文件一致，HEAD/origin/main 未变；3 个 `patient_record_facts*.py` 与 origin/main 字节一致；`git diff --check` 通过。原有未跟踪日志/prompt 保留，未 stage/commit。

## 3 个 L7 样本：只读计数

既有样本 1/4/5，显式固定其现有 generation。源清单与最终报告在仓库外 `~/.yxdp2/vocabulary-s4/`，报告为 `l7-counts.json`，只含计数；未导出患者短词/全文/出处 ID。

| 医院 namespace | 维度 | 状态 | 出现数 |
|---|---|---|---:|
| unknown-source | frequency | matched | 40 |
| unknown-source | route | matched | 51 |
| unknown-source | route | broader_only | 9 |
| unknown-source | route | unknown | 11 |
| unknown-source | unclassified | unclassified | 35 |

总记录 **146**，matched **91**；record / DB 写入 **0**。172/172 页通过读取/hash 校验，读取 3 个既有 generation 和 3 个确定性 medication projection。检查 3,959 个非 header 表行；有独立 frequency/route cell 映射的扫描行计数为 0，表示本批现有结构没有给出本工具可采用的独立字段映射，不应掩盖为已扫全字段。已有短词主要来自保存 facts / projections 和 name cell 的短用法尾部。

覆盖缺口计数（粒度不同，有重叠，不能求和当患者/词项分母）：失败 work 37；failed outcome 159；needs_review outcome 495；no_fact outcome 5,692；未穷尽叙述 atom 4,302；无频次/途径映射行 3,121；不可靠表结构行 838；无同 unit_id 持久 work 的单元 1,387；projection limitation 87；无法定位唯一原词 span 21；待分类用法余文 35；自由文本未穷尽的版本 3。另有 extracted outcome 1,964，计入覆盖账目，不列为失败缺口。

unknown-source 不代表医院为空或不存在，只表示未满足 S2 的已批准且已发布医院 scope 选择条件。本轮不替样本批准医院、不修改 identity、不发布别名。**91/146 不是识别准确率**：缺少人工真实字段分母，且覆盖边界/余文粒度不同。S7 的人工分母、新 generation/L7 对照和真实临床验收均未执行。

## 当前切片之外

- Now：本片部署盘点与独立增量采集。
- Later：S3 的 live fact pipeline 接线、S5 审核/发布 UI/API、S6 旧引擎、S7 人工分母与真实验收。
- Not needed：新服务、全院 benchmark、模型建议、模型路由、单位/体重/药名词库迁移。

**READY：S4 已完成；停止在本片范围。**
