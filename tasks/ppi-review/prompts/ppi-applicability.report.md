# PPI 宿主适用性、覆盖与输出修复报告

日期：2026-10-05。工作树：`yxdp2-wt-ppiapp`；分支：`fix/ppi-check-applicability`。基线为 `origin/main` 的 `84eedc07570022d153724377a130a04ac5722613`，包含 #642；远端 main 已现场核对为同一 SHA。

## 目标与完成条件

本次只修复四类系统问题：本处方不存在伙伴药时误报缺失；模型重复传送药品身份导致覆盖错误；诊断共识被混合查询挤出；输出重复事实与长定位串导致 8192 截断。完成条件是合成回归通过、真实存储响应离线回放、真实处方词法检索回放只报告计数、存储响应预算估算留有余量，并从 `backend/` 执行完整 suite 与精确 main 对照。

PCI 随访、可疑诊断等临床边界不作自动放行；适应证与条件性指征继续保留模型的需人工。没有增加临床硬判权限。

真实数据库连接均设置 `default_transaction_read_only=on`。分析脚本、临时结果、测试日志及基线检出放在仓库外 `/private/tmp/`，真实分析目录为 `/private/tmp/ppi-applicability-private/`。报告不含患者内容、处方标识、真实药名组合、诊断行、引用原文或逐处方结果。仓库测试数据全部为合成数据。

## 现场因果链与复用

现有执行轨为 `general_workflow_v2` 的 `table_prepare → iteration(knowledge_retrieval → llm → table_review_result) → output`。现场 owner 是 `ppi_review_workflow.fixed_definition`、`general_workflow_v2_executors.exec_knowledge_retrieval/exec_llm`、`table_review_result_contract.validate_table_review_result`。

已读取 `SKILL_CREATION_PROTOCOL.md` 和能力来源索引。本次复用已有固定 workflow、原先绑定的 8 份文档、类词表与 drug master 资产以及 HostReceiptRegistry；不创建 skill/package/template，不修改绑定、发布状态或运行资产。用户已明确授权这四项生产系统修复及验证，不再重复请求确认。接线只发生在现有宿主边界：处方列表决定不适用，事实短编号由宿主还原，指南仍验证真实交付 receipt 与原文。当前固定 workflow 定义未修改，其精确资格与发布证明路径由现有回归验证。

观察到的调用链问题：

- 宿主原本要求 duplicate、DDI、diluent 四类检查逐药覆盖，但没有先按处方列表计算伙伴药是否存在；模型把未开具的伙伴药当成必要信息缺失。
- 原 `ALL_DRUG_CHECKS` 已只包含这四类，没有发现单 PPI 检查在宿主被统一要求绑定全部其他药品。需要修复的是生成合同与宿主身份补全，避免模型重传不完整身份集合；不能为此关闭共同用药检查的药名事实校验。
- 原核心查询混合诊断、PPI 名与一般维度，另外只有安全、供药限制两个查询组，诊断共识没有独立名额。
- 模型输出重复了 item_key、issue_type、medication_ids、长事实 ref_id 和每个事实的 quote。这些身份、来源与单元格值都已由本项冻结处方掌握。

## 生产修改

### 1. 处方范围内的确定性不适用

`ppi_review_content.prescription_partner_presence` 只匹配处方药名，复用现有 `drug_classes.json` 与 `drug_master.json` 的类与别名资产，不调用旧审方 runtime 或其中临床规则。中文按药名别名匹配，英文有词边界；药物身份与 PPI 行集合来自冻结处方。

- duplicate：只有一个 PPI，且无 H2RA/P-CAB 伙伴时不适用；多个 PPI、H2RA 或 P-CAB 存在时保留模型判断，并禁止模型用 not_applicable 跳过重复检查。
- ddi_clopidogrel：本处方无氯吡格雷时不适用；存在时仍由模型判断具体 PPI 及临床问题。
- ddi_other：没有非 PPI 伙伴药时不适用。存在其他药品时保留模型检查；现有词表是有限覆盖，不能把未命中相互作用目录等同于无相互作用。
- gastroprotection：无 NSAID、抗血小板、抗凝或糖皮质激素时，本处方联用胃保护检查不适用。保留更广的已识别风险药类别，避免有其他风险伙伴却被跳过；不改治疗指征与条件性指征。

模型调用前追加本项宿主不适用维度列表，让模型省略这些检查；结果阶段由宿主补齐，即使模型误报 missing/需人工或遗漏该检查，也不会投票为需人工。固定 reason 为 `本处方未开具相关药物（院外/其他处方用药未知）`，无建议。绑定冻结处方的全部药名单元格，并记录 `determination_source=host_prescription_drug_list`。它只陈述本处方范围，不能推断院外用药。

### 2. 各维度的药品覆盖

新模型输出不再传 medication_ids。宿主为单 PPI 维度补 PPI 行集合，为 duplicate、ddi_clopidogrel、ddi_other、diluent_admin 补同处方全部药品集合。对这些共同用药检查，逐药 raw_name 的事实绑定要求仍有效；缺少伙伴药名仍降需人工。剂量、频次、途径、药物选择仍检查对应 PPI 单元格；疗程仍检查 PPI 的供药天数输入；适应证仍要求诊断绑定。

旧响应仍支持显式 medication_ids，并核对其归属与覆盖；没有为了回放而忽略旧响应中的错误定位。未交付指南、伪造事实、跨处方事实、缺必要维度和无证据不合理结论继续降级或失败。

### 3. 诊断独立检索

`diagnosis_query` 使用诊断原文及“诊断 治疗 共识”，在查询层扩展喉咽反流／咽喉反流同义写法。原诊断中的可疑信息不删除，也不修改供模型判断的临床事实。

存在诊断时，四组名额为：诊断 2、核心 PPI 3、共同用药安全 4、供药限制 3，总计仍为 12。诊断组排在前面，以免文本预算先被一般段落占满；无诊断时继续使用原先 5/4/3。各组仍调用原 `search_skill_kb`，使用原冻结文档范围、live binding/ACL 和 receipt minter；没有按标题绕过检索或拼入未交付原文。每项多一次检索，不增加每项段落数、模型次数或 token 上限。

### 4. 紧凑输出

新生成合同只返回 checks，不返回宿主已知的 item_key、issue_type、medication_ids 或事实 quote。

- 合理及 not_applicable：reason ≤30 字，recommendation 省略或空；新格式违反长度/空建议合同仍是协议失败。
- 需人工或不合理：保留 reason ≤60、recommendation ≤40，不裁剪临床判断或建议。
- `fact_refs` 只输出本项短编号 `[F1]` 等。`compact_judgement_material` 给输入单元格和供药输入一致编号；宿主按本项相同顺序还原完整单元格来源。未知编号、无值单元格仍不能绑定。
- 指南 basis 继续使用 `[G编号]` 与原文 quote，仍要求实际交付、receipt 身份及原文子串匹配。未缩短或自动修复指南原文。
- 兼容旧 native/`checks_json` 存储响应，旧显式身份和 quote 仍校验；最终合理结果的旧建议置空，reason 收到 30 字以内。兼容不是恢复截断 JSON。

## 真实离线验证（只报告计数）

### 存储响应回放

直接读取原响应，不修改模型 verdict、assessability、事实或指南引用。只从宿主已有 basis 身份、冻结文档和唯一对应的 retrieval chunk 还原 receipt；先用 main 合同复现，再用新合同回放。main 与存储结果的最终 verdict 不一致为 0，检查 gap 不一致为 0；未还原交付为 0，新协议失败为 0。

| 结果 | 存储／main 回放 | 新合同回放 |
| --- | ---: | ---: |
| 合理 | 2 | 2 |
| 不合理 | 10 | 10 |
| 需人工 | 45 | 45 |
| 技术失败 | 3 | 3 |

系统适用性修复没有改变这批处方的最终分布。三个截断响应未补造缺失结论，继续计技术失败。没有调用模型产生新判断，也没有使用 Claude 临时标签作为放行规则。

### 词法检索回放

对 60 项、8 份原绑定文档，调用真实 `exec_knowledge_retrieval → search_skill_kb → gateway`，强制 `semantic_enabled=False`、禁用 reranker，使用只读 PG。分别执行原 5/4/3 查询组与新诊断分组。统计经过宿主选择与全文条目预算后的实际指南交付，不把目录命中当成交付。

| 计数 | 原分组 | 新分组 |
| --- | ---: | ---: |
| 处方项 | 60 | 60 |
| 查询 | 180 | 240 |
| 选中段落 | 708 | 672 |
| 实际交付段落 | 708 | 672 |
| 单项最大段落 | 12 | 12 |
| 匹配咽喉反流的项 | 1 | 1 |
| 匹配项选中绑定诊断共识 | 0 | 1 |
| 匹配项实际交付该共识 | 0 | 1 |

词法回放证明该已观察到的召回缺口关闭；不是新真实模型运行的临床正确性证明，也不证明混合检索的最终排序必然与词法回放相同。

### 8192 预算估算

使用存储完成 token 与原响应字符数作估算，没有下载 tokenizer 或调用模型。57 个完整响应仅作新输出格式的语法投影：去宿主字段、事实 quote/长定位串，移除宿主不适用检查，合理 reason 限长且无建议；其 clinical verdict 不变。投影全部通过新 JSON schema。

- 完整响应最大原长度：13,721 字符；最大紧凑长度：2,957 字符。按各自存储 token 比例缩放，最大估算 1,668 tokens。
- 三个失败响应是 provider 8192 截断，存储 capture 自身未再次裁剪。共有 25 个完整检查前缀，仅这些完整对象用于长度估算；未完成尾部不用作临床结论。
- 全部响应中最大观察 token/字符比为 0.6148，最大紧凑单检查 692 字符。对三个失败项保留其完整检查，用 692 字符补每个缺失检查的预算，最大完整估算 3,031 tokens，距 8192 为 5,161。
- 更保守地将真实处方最多 12 个保留检查全部按最大观察单检查长度估算，约 5,122 tokens，余量约 3,070（37.5%）。保留观察到的指南 quote 长度，没有把它自动裁短来做出好看的估算。

这是基于存储响应的预算估算，满足本次离线余量验收；不是所用模型 tokenizer 的精确计数，也不能宣称真实生成已经消除截断。

## 合成测试与全量对照

新增 `test_ppi_applicability.py` 的 13 项回归，覆盖无伙伴药的误报/漏项、相关伙伴出现、其他药未识别时保留 DDI 判断、单 PPI／共同用药覆盖、PCI/可疑指征需人工保留、宿主字段补全、短事实编号及完整 provenance、非法事实编号、新长度/建议合同、异常 envelope、诊断同义查询、12 段名额及多个抑酸药不能跳过。

调整已有合成回归以适配宿主判不适用、四组查询名额与新生成形状；原有证据拒绝测试继续执行。导入、mock 预览、发布证明和正式启动仅在隔离合成测试 schema 中验证。

最初新测试在旧代码上的 red 为缺少 `diagnosis_query` 导致模块 ImportError（1 error）；它不等于所有新场景均已执行。最终定向运行 **168 项，OK**，日志 `/private/tmp/ppi-applicability-focused.log`。

定向命令从本工作树 `backend/` 执行：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-applicability-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-applicability-focused-isolation \
.venv/bin/python -m unittest \
  tests.unit.test_ppi_applicability tests.unit.test_ppi_review_s1s2 \
  tests.unit.test_ppi_review_s3s4 tests.unit.test_ppi_review_s5 \
  tests.unit.test_ppi_studio_preview_pg tests.unit.test_ppi_verdict_rules \
  tests.unit.test_ppi_citation_linkage tests.unit.test_ppi_result_contract_diagnostics \
  tests.unit.test_workflow_v2_publish_proof -v
```

完整 suite 的精确 main 使用 `/private/tmp/ppi-applicability-main` 的真实 detached 检出。两侧从各自 `backend/` 运行 `-m unittest discover -s tests -p 'test_*.py' -v`，同一解释器、同一指定 TEST_PG_DSN，使用现有测试隔离机制，不筛除失败模块。

完整命令如下；每条从相应检出的 `backend/` 执行：

```bash
# 基线：/private/tmp/ppi-applicability-main/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/private/tmp/ppi-applicability-main/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-applicability-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-applicability-main-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppiapp/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v

# 修复：/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppiapp/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppiapp/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-applicability-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-applicability-final-isolation \
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

| 对照 | 测试数 | failures | errors | skipped | 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| origin/main，84eedc075 | 11,853 | 90 | 272 | 66 | 340.940 秒 |
| 修复分支，最终冻结代码 | 11,866 | 90 | 272 | 66 | 339.528 秒 |

**全量不是全绿；本次新增失败为 0。** 两侧 362 个失败／错误块按用例身份与类型完全一致；归一化检出路径、行号、随机 UUID、对象地址及临时路径后，失败原因差异为 0。消失失败为 0，新增测试 13，删除测试 0。

中途一轮 suite 之后补齐“存在重复伙伴不能跳过”与“异常 compact envelope 返回协议错误”两个必要边界，因此重新跑了最终完整 suite。上述表格是最后一次、包含全部 13 项新回归的结果，不引用中间运行充当最终验收。

证据位置：

- 基线完整日志：`/private/tmp/ppi-applicability-main-suite.log`。
- 最终修复完整日志：`/private/tmp/ppi-applicability-fixed-suite.log`。
- 定向日志：`/private/tmp/ppi-applicability-focused.log`，168 项，3.825 秒，OK。
- 对照脚本与机器结果：`/private/tmp/ppi-applicability-private/compare.py`、`fullsuite-comparison.json`。
- 真实响应回放、词法回放与预算摘要：同一仓库外目录的 `replay-summary.json`、`lexical-summary.json`、`budget-summary.json`；报告仅转录汇总。
- main／final／focused 三侧隔离审计的数据库名称唯一为 `pharmacy_review_ppi_test`，非本机网络尝试均为 0。bootstrap 忽略项目 `.env`、禁用真实模型，使用临时 storage 和隔离测试服务。

最终完整 suite 前后，四个生产文件及四个测试文件的冻结哈希漂移为 0；基线检出测试后仍干净。

## 边界与交付状态

- Now：四项系统修复、合成回归、真实存储响应回放、词法计数回放、预算估算与最终完整 suite 对照，均已完成。
- Later：使用当前系统代码进行新真实运行，确认实际模型遵守新合同、混合检索及真实延迟。离线验证不能替代该运行。
- Not needed：改临床指征政策、自动按临时标签放行、扩充模型预算、变更全局模型/部署策略、新基础设施、迁移或发布资产、修改无关 suite 失败。

最终 `git diff --check` 通过，index 为空，HEAD 仍为上述 84eedc075。未修改 `.env`，未调用真实模型，未写真实 DB，未 stage/commit/push/merge/release。初始用户 prompt/log 保留。

**READY（本次授权的系统修复）**：定向 168 项通过，最终完整 suite 相对 main 无新增失败，诊断词法缺口在已观察匹配项关闭，存储响应估算有 8192 余量。既有全量失败与新真实模型运行的临床／延迟确认按上述边界保留。
