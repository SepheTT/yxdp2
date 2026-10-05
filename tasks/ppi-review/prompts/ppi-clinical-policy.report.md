# PPI 固定工作流临床口径交付报告

日期：2026-10-05。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppipolicy`；分支：`fix/ppi-clinical-policy`。起始 HEAD 与本地 `origin/main` 均为 `dafd34344ec53abc00dda8b474a1de2b40c57aba`。未 fetch/pull，没有修改主工作树或正在运行的服务。

## 目标与完成条件

将产品负责人 2026-10-05 决定的两条机构口径写入现有 PPI 固定工作流：PCI 术后处方没有抗血小板药时不能接受适应证合理；不确定诊断不能用来成立 PPI 适应证。模型负责临床表达、指南适用性与引用，宿主负责可计算的处方事实和判定约束。最终“不合理”仍需本次本处方实际交付的指南原文，未核实或冲突转人工。

完成条件：新版本载明来源；宿主事实与约束接通真实固定工作流；旧定义、旧内容和旧运行口径保持兼容；指定正反例及适用性、DDI、证据门交互通过；全量 suite 相对 origin/main 干净 archive 逐 test id 对照新增失败为 0；给出新导入、预览、发布步骤。导入生产数据、发布和真实模型临床验证不在本次执行范围。

## 现场判定链与方案选择

已读取 `ppi_review_content.py`、CONTENT_ROOT 全部既有内容、`ppi_review_workflow.py`、`table_review_result_contract.py`，并回查 `table_review_service.py`、`general_workflow_v2_executors.py` 和 `general_workflow_v2_runtime.py` 的消费点。

既有主轨为 `general_workflow_v2`：`table_prepare → iteration(knowledge_retrieval → llm → table_review_result) → output`。`freeze` 冻结处方与运行内容哈希，`clinical_item` 构造模型材料，`exec_llm` 追加宿主合同，`exec_table_review_result → validate_table_review_result` 验证事实、交付证据及最终检查结果。实际证据机制是当前运行的 `HostReceiptRegistry` 与 `GuidelineDelivery`，不是旧审方 runtime 的规则，也不是内容中的页码线索。

已遵循 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 和能力来源索引做复用查询。本次用户已明确授权这两条既有工作流口径的实现和验证，方案在该范围内，因此未重复要求确认。复用当前 runtime、固定定义、宿主合同、药品分类资产、已绑定 8 份文档、版本编译和预览/发布证明路径。现有 skill 库存和绑定通过只读 SQL 核对；不创建平台 runtime/package/template，不变更全局模型或发布政策。产品创建入口和新 authoring preset 为 N/A：本次沿用用户指定的导入脚本，不创建新 skill family。

观察到的因果链：原内容只将含糊诊断交给模型转人工；宿主仅计算胃保护等维度的伙伴药适用性，没有诊断确定性材料或机构口径约束，因此 PCI/可疑诊断的适应证判断可在模型之间漂移。固定定义使用全结构执行哈希作资格判断，运行内容又单独冻结哈希：若直接替换旧内容或全局提示词，不仅会影响已发布资产，还可能破坏旧运行恢复。故采用新内容版本与精确双版本识别。

### 1. 事实确定性由宿主计算

`ppi_review_content.prescription_drug_classes` 提取原 `partner_presence` 的同处方药名分类逻辑，继续读取既有 `drug_classes.json` 和 `drug_master.json`，不调用旧临床 runtime。原 host_not_applicable 逻辑保持原有语义。

`clinical_policy_facts` 读取新内容的诊断语法与口径来源，计算：

- 按分号、顿号、逗号、斜线、竖线、换行分开的逐条诊断；每条独立识别可疑、疑似、问号、待排等修饰。
- `eligible_diagnoses` 为没有不确定修饰的诊断文本，**不等于已证明是 PPI 适应证**；仍由模型核查。`excluded_diagnoses` 保留原文、确定性和命中修饰词，不可用于适应证成立。
- 在确定诊断中识别 PCI 术后、冠脉/冠状动脉支架术后或植入/置入后、冠脉介入术后等表达。英文 PCI 使用词边界，避免 SPCI 等误命中；裸“支架术后”以及食管/胆道/外周支架不作为冠脉术后事实。
- 分别给出本处方 `antiplatelet_present`、`anticoagulant_present`，不能推测院外/其他处方用药。
- 确定 PCI 术后且没有抗血小板药，触发第一条；全部诊断均为不确定表达，触发第二条。可疑诊断与另一个确定诊断并存时，排除前者并保留后者让模型判断，不自动判整张处方不合理。

第一条严格按用户给出的“无抗血小板药”条件实现；抗凝存在单独标注，不能冒充抗血小板药满足该条件。若抗凝、其他治疗场景的交付指南与机构口径产生冲突，仍转人工。这保留了拍板条件，没有静默把它改成“无任意胃保护伙伴药”。

### 2. 版本化内容与宿主判定约束共同实施

新增 `backend/app/data/ppi_review/content.v2.json`，保留 v1 文件原样。v2 的 `institution_policy` 载明：来源为“产品负责人”、日期“2026-10-05”、性质“机构点评口径”、两条规则、逐诊断语法、证据门和冲突处理要求；`checklist_version=ppi-checklist/v2`。

`fixed_definition` 默认生成 v2，将口径 JSON 冻结进新版本 judge 提示词，因此来源及规则内容进入编译版本/哈希，而非只存在于宿主临时代码中。`definition_content_version` 以完整执行定义哈希精确识别 v1/v2；任意修改提示词、节点或依赖结构仍不合格。旧 v1 定义保留原始模板。

`freeze` 与 `revalidate` 按实际定义选择 v1/v2 内容哈希，模型材料也按该版本生成。`exec_llm` 从宿主冻结处方重新计算口径事实并追加到模型合同；对 PCI 无抗血小板场景要求 indication 绑定全部处方药名，以支持“本处方缺少”的结论。`exec_table_review_result` 从宿主定义确定版本，结果合同重新计算事实，忽略调用方在处方上伪造的政策注解。含 PPI 的结果 JSON 保存口径来源、触发规则、确定/不确定诊断及伙伴药事实，便于后续审计。

两条触发场景中，模型返回“合理”时宿主降为“需人工”，记录 `institution_policy_requires_unreasonable_assessment`。**宿主不会把合理答案自动改成不合理，也不会拿合理答案可能无关的引用来拼出不合理结论。** 模型按机构口径重新评估、判不合理且现行事实/证据校验均有效时，才输出不合理；无有效指南原文时为需人工、依据未核实。模型本来因缺数据或冲突返回需人工，也保持需人工。

未新增疾病白名单。混合诊断中确定项是否构成适应证属于模型的临床责任，宿主只标注不确定项并明确禁止将其用于成立，不靠疾病关键词缺失直接判无指征。

### 3. 证据门与其他检查

本次不改 receipt 身份、文档 ACL、实际交付范围、原文子串匹配、事实来源或冲突门。口径文件、policy facts、文档目录和页码线索不能作为 basis。

- 不合理仍须 source_ref 属于本次运行、本处方、冻结允许文档，且 quote 在实际交付文本中匹配。
- 未交付尾段、伪造引用、旧运行及另一处方的 delivery 均降级。
- `conflict=true` 继续转人工，机构口径不能越过该门。
- indication 始终须检查，不能因胃保护维度不适用而跳过。
- 无伙伴时 `gastroprotection`/`ddi_clopidogrel` 等仍由 host_not_applicable 补齐；有伙伴时保留模型检查，DDI 逐药名事实覆盖继续有效。
- 没有触发机构负向约束的合理答案，继续允许基于处方事实且没有指南引用的现行行为。

## 当前 8 份知识文档的原文核对与缺口

只读连接显式使用 `default_transaction_read_only=on`。仅查询 skills、绑定、知识文档及 retrieval_chunks，没有读取患者表、处方表或真实模型响应。核对的是当前 `ppi_review_workflow_v1g` 绑定的精确 8 个 doc_id 与各文档 active retrieval projection；没有混入同名重复文档。

| 文档 | doc_id | 当前可引用片段数 |
| --- | --- | ---: |
| 2020 指导原则 | d11fb7ad-f11f-446b-a295-f939817dfc5d | 170 |
| PPI 审方规则共识 | b3b9e47d-d713-479c-8ad5-545ccd80c28a | 436 |
| PPI 优化应用共识 | 62311f88-6ac6-42b1-b94a-987ac533a2af | 560 |
| 儿童 PPI 共识 | 4925d0cf-b06c-4091-a35a-c1273ee2f9b1 | 122 |
| 咽喉反流共识 | 344036e0-e763-440b-bd7f-abd652bb2b11 | 479 |
| 抗血小板消化道损伤共识（2012 更新版） | 87045b86-2ba0-4017-bb1a-c193ccc14532 | 51 |
| 口服抗栓消化道损伤共识 | f5a8ecf4-5ff6-4f28-907c-d8800794e185 | 150 |
| 处方管理办法 | 2a8fed7b-3954-46a1-8d75-e16c9021a746 | 132 |

共 2,100 个当前投影片段，全部 is_citable=true 且 evidence_text 非空。导出索引文本后检索并核读 PCI/支架、抗血小板、适应证/明确诊断、不确定诊断及试验性治疗相关原文；这是知识库当前可引用投影审查，不是一次真实处方检索交付，也不证明每次运行能召回这些段落。

### 第一条：PCI 无本处方抗血小板药

已找到抗血小板/抗栓联用 PPI 的正向风险管理建议，例如口服抗栓共识第 3 页 `kbc_439c47d30b23bb4f00bab8b70aac4a1a791aa11f`，以及审方共识第 3 页 `kbc_d1e519a97b2a935919e7285926a9874edc254820` 的双联抗血小板高危联用建议。

**未找到直接覆盖“PCI 术后、本张处方无抗血小板药 ⇒ PPI 不合理”全部条件的明确负向原文。** 正向联用建议不能反推其逆命题，更不能据此假定不存在其他适应证或外部处方。此完整条件目前属于机构口径；Claude 需补查能支撑该处方范围判定的真实指南原文。找不到时按现行门保留“需人工/依据未核实”，禁止把产品决定登记成指南来源。

### 第二条：不确定诊断不计适应证

2020 指导原则第 1 页 `kbc_913817193a6825fd8eb46772d64b5294692b1009` 的“严格遵循适应证用药”段落明确要求在明确诊断基础上开具处方，可作为一般原则的支撑。该片段的 source boundary receipt 已 verified，定位页码和当前文档/投影均核对。

但**未找到把所有“可疑/疑似/？”诊断一律排除、且覆盖全部 PPI 临床场景的直接原文**；现有共识还含具体反向场景：

- 儿童共识第 2 页 `kbc_fd9e011979b95135f1d8f56806e5562956fafefa`，含明确或可疑 GERD 酸相关食管损伤的用药说明；第 3 页 `kbc_62546586de35e95d3e570a1902203aa8488769d8`，推荐高度疑似 EOE 患儿的 PPI 试验性诊断治疗。
- 咽喉反流共识第 7 页 `kbc_0554fdefc22ecf141b26708cebf2cff115626868`、第 11 页 `kbc_679ff4ddde77bcf6fb5ea3f319d6d99afb4bd353`，讨论疑似 LPRD 的 PPI 试验性治疗及再评估。已核对当前 doc_id、页码、is_citable 和 verified source boundary receipt。
- 审方共识第 10 页 `kbc_3c35900a2d2c59270637eb5e41078f0b5600c5b3` 亦含可疑 GERD 的婴儿用药说明。

因此该“全部不确定诊断不计入”规则必须标为机构点评口径，不能宣称是全部指南的一致结论。Claude 补库需保留这些反向证据，并核对一般原则对具体场景是否适用；本次交付若出现冲突，模型必须标 conflict，宿主转人工。2020 原则优先仍沿用原流程，但不能拿优先级删除具体反向原文。无可适用支撑原文时继续“需人工/依据未核实”。

知识库导出和核对脚本/匹配结果位于 `/private/tmp/ppi-clinical-policy-guidelines.json`、`ppi-clinical-policy-guidelines.py`、`ppi-clinical-policy-guideline-matches.txt`。报告只列知识来源与汇总，没有患者内容。

## 验证

新增 `test_ppi_clinical_policy.py` 的 13 个测试方法，包含多组 subTest：

- PCI/支架/介入术后，无抗血小板药：合理不能通过；模型负向且有有效交付依据时可输出不合理。
- 阿司匹林、氯吡格雷、替格瑞洛及英文/剂型别名存在：不触发第一条，但不自动放行模型缺口；抗凝与抗血小板分开计算。
- 可疑胃溃疡、疑似、前后问号、括号可疑、考虑、待排；明确胃溃疡；可疑项加确定胃食管反流/十二指肠溃疡；不确定 PCI 不当作确定术后，以及裸支架/食管/胆道/外周支架不触发 PCI 口径。
- host_not_applicable 交互、存在氯吡格雷的 DDI 覆盖、indication 诊断与全部药名绑定。
- 两条规则各自的空依据、假引用、未交付尾段、旧运行、其他处方、指南冲突。
- 原诊断不修改；伪造政策注解不被采用；结果保存来源；旧版本材料和判定不启用新规则；修改定义不合格。
- 通过真实 `exec_llm`/`exec_table_review_result` owner 验证版本选择和政策传递，模型函数是 Mock，不调用模型。

已有导入 PG 测试新增断言：导入定义为 v2，version_label 为 `ppi-clinical-policy-20261005`。定向 suite 覆盖既有预览 proof、发布 gate、正式启动等路径；仅发生在专用测试库的合成隔离 schema，不是生产发布。

最终定向 **184 项，6.203 秒，OK**，包含最后补齐的非冠脉支架边界。日志：`/private/tmp/ppi-clinical-policy-focused-final.log`。新政策 13 项另行运行，0.765 秒，OK，日志 `/private/tmp/ppi-clinical-policy-pure-final.log`。第一轮发现测试假定词表支持未登记商品名，以及给无交付的 executor 回放传入旧依据的测试设置错误；核对现有资产后限定为真实已登记别名，并将无交付回放的 basis 置空。没有把未登记别名伪装成词表已有，也没有扩大药品资产修改范围。

### 全量基线与逐 test id 对照

基线使用 `git archive origin/main | tar -x -C /private/tmp/ppi-clinical-policy-main`，无工作树修改、无 git pull。全量两侧顺序运行，均从各自 backend 目录启动、使用用户指定主目录的虚拟环境解释器和本任务专用库 `ppi_clinical_policy_test`。该库原来不存在，已用 createdb 创建，不与其他任务共用。

首轮干净基线出现本地数据库 `Cannot assign requested address` 导致的额外失败；相对该轮，本分支的 3 个聊天取消 error 看似新增。重跑同一 archive 全量后，这 3 个错误在 main 中均复现，最终用完整重跑基线对照，不将它们排除或改成通过。首轮日志保留为 `/private/tmp/ppi-clinical-policy-main-suite-first.log`、`ppi-clinical-policy-fixed-suite-first.log`，首轮对照为 `ppi-clinical-policy-comparison-first.json`。最终交付又收窄了支架表达式并补反例，因此在最终生产/测试文件哈希冻结后重新执行本分支全量，未用修改前的结果充当最终验收。该轮又出现一个未修改的药物安全 smoke 隐私断言失败：全 JSON 子串检验把生成时间戳中的两位数字误当作测试禁止的数值。对应脚本与测试和 main 逐字节一致；在干净 archive 中仅冻结其 generated_at 时钟，复现 1 项/1 failure/0 errors，确认是既有时钟不稳定测试。复现脚本和无患者内容的摘要分别为 `/private/tmp/ppi-clinical-policy-reproduce-flake.py`、`ppi-clinical-policy-flake-main.json`。原始全量及原始差异保留为 `ppi-clinical-policy-fixed-suite-timestamp-flake.log`、`ppi-clinical-policy-comparison-timestamp-flake.json`；未修改该测试或生产脚本，未删去该失败，随后原命令重跑交付分支全量。

命令（分别从对应 backend 目录执行）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_clinical_policy_test \
PYTHONPYCACHEPREFIX=/tmp/pycache-ppi-clinical-policy \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-clinical-policy-main-final-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_clinical_policy_test \
PYTHONPYCACHEPREFIX=/tmp/pycache-ppi-clinical-policy \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-clinical-policy-fixed-final-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

| 完整 suite | 测试数 | failures | errors | skipped | 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 起始冻结 origin/main archive，最终重跑 | 11,960 | 91 | 295 | 66 | 513.038 秒 |
| 本分支，最终冻结代码 | 11,973 | 90 | 294 | 66 | 468.187 秒 |

**全量不是全绿；最终逐 test id 对照新增失败为 0。** 全部 11,960/11,973 个用例身份和结果均已解析（未解析 0）；新增测试 13，删除 0。共同失败/error 身份 384 个；差异仅为两个 main 失败在本分支通过，没有将其宣称为本次修复：`test_local_only_real_run_directories_are_not_tracked_by_git` 的 archive/Git 元数据环境差异，以及 `test_scope_accepted_subset_import_uses_scope_artifacts_without_single_raw_receipt` 的未改模块差异。机器结果保存全部 test id 及状态，不只比较汇总失败数量。原始首轮和时钟不稳定轮结果如上保留。

最终生产/测试 9 文件哈希漂移为 0；v1 内容与干净 main 逐字节一致，旧定义基线哈希回归通过。main-final/focused-final/fixed-final 隔离日志中数据库名称均唯一为 `ppi_clinical_policy_test`，非本地网络尝试均为 0。

证据位置：基线 `/private/tmp/ppi-clinical-policy-main-suite.log`；本分支 `/private/tmp/ppi-clinical-policy-fixed-suite.log`；逐 id 对照脚本 `/private/tmp/ppi-clinical-policy-compare.py`；结果 `/private/tmp/ppi-clinical-policy-comparison.json`。最终代码运行前的文件哈希保存于 `/private/tmp/ppi-clinical-policy-frozen-hashes.json`。

未改前端，TypeScript 检查 N/A。定向和全量均使用仓库 test bootstrap 屏蔽项目 .env 和真实模型；隔离审计已核对仅连接本任务测试库。没有读取/打印 .env 或密钥，没有调用真实模型，没有改 MiniMax 配置。

## Claude 导入、预览、发布步骤

本次只交付代码，**未修改任何已发布版本，也未在生产库导入或发布**。将当前代码按独立授权的发布流程交给实际运行环境后：

1. 先补查上面两条规则的原文缺口和冲突。保持原 8 文档绑定身份；如补入新指南，验证其 doc_id、活跃 parse/projection、可引用原文和 ACL。不要用机构决定文本冒充指南。未解决缺口的运行应预期转人工。
2. 沿用脚本，新建一个唯一 skill code 的私有草稿。脚本现有行为是创建新 skill 与版本，遇到旧 code 会拒绝；它不是向原 skill 覆盖写旧版本的脚本。版本标签由脚本写为 `ppi-clinical-policy-20261005`。

   ```bash
   PYTHONPATH=backend backend/.venv/bin/python scripts/import_ppi_review_workflow.py \
     --admin-user-id '<管理员ID>' \
     --skill-code ppi_review_workflow_clinical_policy_20261005 \
     --doc-id d11fb7ad-f11f-446b-a295-f939817dfc5d \
     --doc-id b3b9e47d-d713-479c-8ad5-545ccd80c28a \
     --doc-id 62311f88-6ac6-42b1-b94a-987ac533a2af \
     --doc-id 4925d0cf-b06c-4091-a35a-c1273ee2f9b1 \
     --doc-id 344036e0-e763-440b-bd7f-abd652bb2b11 \
     --doc-id 87045b86-2ba0-4017-bb1a-c193ccc14532 \
     --doc-id f5a8ecf4-5ff6-4f28-907c-d8800794e185 \
     --doc-id 2a8fed7b-3954-46a1-8d75-e16c9021a746
   ```

   这些是本次只读核对的绑定 ID；执行时需重新确认环境身份。新增补充文档用额外 `--doc-id` 指定（沿用现有最多 20 文档约束），不能借旧版本的引用代替新定义绑定。导入返回 skill_id、skill_version_id、editor_url，`published=false`。
3. 打开返回的 `editor_url`，确认 judge 的机构口径/来源为 2026-10-05、所有 scope_refs 正确。用合成处方表完成列映射和结构预览；患者文件若用于后续独立授权验证，只能放 `~/.yxdp2/`，不能进入仓库/报告。
4. 对保存的新 version 执行完整 Studio 预览：现有 owner 为 `POST /api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream`，参数包括 `inputs` 和 `input_files`。检查逐处方结果/口径元数据、实际交付指南、缺口/冲突和全部维度覆盖；获取匹配该版本、依赖、模型及 full_workflow scope 的成功预览 proof。若调用真实模型，须另行获得授权，本次没有执行。
5. 由管理员/药师审阅后走现有发布入口或 `POST /api/v1/skills/{skill_id}/publish`，body 为 `{"version_id":"<新版本ID>"}`。缺 proof 或发生漂移的发布应继续被拒绝。改变指南绑定/定义后需新版本或重新预览符合现行 gate，不能挪用旧 proof。
6. 正式运行选择新 skill/new version，使用脚本返回的 `run_url_after_publish`。旧 skill/version 仍是旧口径；仅更新服务器代码不会自动开启这两条规则。新口径中的“需人工”不能当成规则未接通，它可能表示指南不足或冲突门按预期工作。

## 风险与范围

- 诊断按显式分隔符逐条处理；复杂自由文本中修饰词的语义范围仍可能无法精确拆分。宿主不会删掉原文，模型必须核查确定项与适应证的关系；不创建通用诊断解析平台。
- 药品分类能力来自现有有限词表/主数据；未登记商品名（例如当前没有登记的“波立维”）不能宣称已被确定识别。这是现有资产覆盖限制，最终负向结论仍受模型判断和指南门约束。扩充词表需单独提供真实药品来源并评估对原适用性机制的影响。
- 证据门核实引用身份和原文匹配，不自动证明引文逻辑上支持规则；适用性、否定命题和混合诊断仍需模型/药师核对。本次没有宣称合成引用是现实指南支撑。
- 两条完整口径的原文缺口/具体反向场景如上，可能使新版本更多结果为需人工。不能通过放宽证据门降低转人工数。
- 本次没有真实模型运行，未验证模型在实际资料上是否充分遵守排除列表或主动发现指南冲突。定向测试证明接线、事实与约束，不能替代新版本的真实临床验收。

Now：两条口径的 v2 内容、可追溯来源、宿主事实/判定约束、旧版本兼容、指定回归与全量 id 对照、导入发布操作说明。

Later：Claude 补查指南缺口，保留反向证据；经独立授权导入新版本、执行真实预览和药师验收后发布；药品别名/复杂诊断格式的资产扩充按真实失败另行处理。

Not needed：新 runtime/基础设施、疾病白名单、改已发布资产、全局模型政策变化、放宽证据门、前端改动、大规模临床 benchmark、修复 main 的无关失败、提交/推送/合并。

最终 `git diff --check` 通过，index 为空，HEAD 保持 `dafd34344ec53abc00dda8b474a1de2b40c57aba`。初始 `.codex-out/` 用户未跟踪内容保留；没有 stage、commit、push、merge、导入生产版本或发布。

最终只读 Git 核对时，本地 `origin/main` 已由并行工作前移到 `028d7f2f6492d53d5c9f47e6e52cb6c327341e91`（#649、#650）。增量只涉及 material_blocks assembly/runtime、L7 测试与 limits 审计/探测文档，不涉及本次 9 个生产/测试文件。本文全量基线始终是开始时冻结的 `dafd34344ec53abc00dda8b474a1de2b40c57aba` 的干净 archive；没有暗中换基线或 rebase，也未声称已验证最新 main 的合并集成。后续提交/集成前，由 Claude 按独立授权同步这两项 main 增量并执行相应集成检查。

实现与本次离线验证可交付；临床原文缺口与真实模型/药师验收仍按上述 Later 处理。

READY
