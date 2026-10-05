# PPI 胃炎检索与机构口径 v6 修复报告

日期：2026-10-05。worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppigast`；分支：`fix/ppi-gastritis-retrieval`。
开始 HEAD / merge-base(origin/main)：`33426b1b0a941836c87da8bda8e08261fd38d8db`（含 content v5 / #665 / #666）。开始仅有既有未跟踪 `.codex-out/`，保留原 prompt、日志和 probe；未提交。

## 目标与接线

完成条件：v6 按每个确定诊断构造独立短查询；21 张含胃炎诊断的处方均能实际交付表16序号1和所需表17行；机构口径消除相同慢性胃炎适应证判断分歧；保留急性、萎缩性及儿童边界；只读重放 run10；本分支全量 0 failures / 0 errors；提供 v6 导入步骤。

因果链：长查询包含多个诊断、药名与“诊断 治疗 共识”等高频词 → 文件标题/摘要/参考文献占候选 → 常规分组配额及整体12段上限令具体条款未交付 → 模型缺针对性依据且未冻结胃炎机构口径 → 相同诊断判断不一致。只改提示词或只优化排名都不能保证交付，故同时修查询和限定条款的 literal 补交付。

已读 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 与能力来源索引。用户本次已明确确认接线需求和选项A，无需再次申请同一实施授权。复用现有 PPI `general_workflow_v2`、逐处方 `table_item`、工具调用及 receipt/delivery/result owner；不新建 skill family、runtime、平台协议、服务或模板。当前 run10 skill `8c39e5f0-8133-44b0-b09f-8d5e5d2801b2`、version `a5f20096-871d-4ed7-9a5e-af00c2aae938`，8份冻结来源从 parent marker 实读。全平台入口/template 盘点 N/A：本任务不选择新入口、不接线新资产。

现场 owner：`ppi_review_workflow.fixed_definition/definition_content_version/clinical_item/retrieval_query_groups` → `general_workflow_v2_executors.exec_knowledge_retrieval/exec_llm/exec_table_review_result` → `table_review_result_contract.render_guideline_passages/bind_guideline_delivery` → `ppi_io_control.validate_io_result`。采用本轨实际的 canonical receipt、当前run/item交付和引用校验，不借用临床graph或其他runtime的证据机制。

## 修改与边界

- 新增 `backend/app/data/ppi_review/content.v6.json`：`ppi-checklist/v6`、`ppi-gastritis/2026-10-05-v6`，`institution_policy.gastritis_policy.source` 记录产品负责人、确认日期、选项A授权与本报告路径。v1–v5内容文件不变，旧定义继续精确识别；仅新导入默认v6。
- v6 为每个确定诊断独立生成 `<诊断> 用药指征`、`<诊断> PPI`；不确定/明确否定诊断不激活机构结论。诊断查询没有其他药名，也不使用旧 core_query 的长串。所有处方药仍保留在模型事实材料中。
- 剂量/服用时间按每个PPI生成短查询；DDI按每个PPI与单个同方药的药对查询；注射场景单独查溶媒配伍，年龄未排除儿童时单独查儿童；重复PPI单独查重复用药；第十九条用准确条名字面词；溃疡疗程查询缩为“溃疡 疗程”。治疗/预防清单的准确标题查询保留，它们有已验证的特定导航用途。
- 仅在 v6 的 PPI 交付选择中，明确 `[n]…[J]/[M]/doi:` 文献条目及开头为摘要/Abstract的片段排后，临床编号清单保留。没有改全局检索，没有删除所有list，没有丢弃唯一可用候选。当前工具返回没有保证提供chunk_kind，因此用严格正文形态做窄范围降优先；其他格式摘要可能漏识别，但关键条款另由literal保证，不扩为通用分类器。
- v6 取消宿主整体12段硬截断，逐诊断分组可超出12段。仍复用工具top_k=12和每组优先片段选择；新增关键条款放在常规片段前，通过同一render/bind链路交付。普通查询全部失败时，v6仍尝试literal；单查询异常隔离，不使整张处方技术失败；缺证据仅影响相应判断。原quota异常语义保留。
- 诊断原文含胃炎/消化不良（包括可疑诊断）时，确定性补交付表16序号1、第10页表17对应PPI药物行及含疗程字段的表17原文行。可疑诊断只触发资料交付，不算适应证。成人以外的儿童另交付第9页续表16序号6和儿童共识第3页2.1.4下胃镜糜烂段。
- 补检索只请求已冻结且当前授权的指定文档；`resolve_retrieval_scope`、`find_canonical_children_literal`确定当前parse/projection，真实mint receipt后再render与bind。导航页、content条款模式或本地DB诊断代码都不是模型证据。记录实际交付是否满足每条，不把命中冒充交付。
- 表17当前canonical投影：部分药物行未展开合并的疗程单元格，泮托拉唑/雷贝拉唑行保留“用于慢性胃炎的疗程: 无相关推荐”和功能性消化不良4~8周。对应药物剂量行与含疗程的表17行分别交付、分别留出处；没有复制/拼接/冒充某药的原文。“无相关推荐”不被改成7日上限，也不自动证明无限疗程合理；疗程判断仍沿用本轨现有规则。

机构结论只作用于indication：确定慢性胃炎或未分型胃炎按选项A推定相关症状，有实际表16原文则宿主判合理，理由附完整原文及“共识要求以糜烂或上腹痛、反酸、烧灼感为主要症状，处方表无症状信息，按机构口径视为满足”；未分型明确说明按慢性口径。慢性非萎缩性胃炎不能因包含“萎缩”字样误判萎缩性。仅慢性萎缩性胃炎和已知无关共病时需人工，说明胃酸常偏低、PPI需谨慎、交药师判断；另有可能治疗或预防适应证时保留逐项模型判断，不把萎缩性胃炎一律覆盖其他指征。急性胃炎保持原适应证与急性用量规则。

儿童症状推定不能替代胃镜糜烂证据；无胃镜资料时保留需人工。年龄未知不能证明成人适用范围，保留需人工并写明原因。模型与宿主口径冲突只审计，不把格式问题变成整项失败。没有把表16/17当成所有诊断合理的通行证；功能性消化不良只保证交付，不套用慢性胃炎症状推定。

## 规则必要性审查

| 新增/保留规则或限制 | 防的真实风险/例子 | 更简单的已有覆盖 | 违反后的结果 |
| --- | --- | --- | --- |
| 确定诊断分拆、可疑/否定排除 | “慢性胃炎？”或“否认慢性胃炎”被症状推定误判合理 | 原uncertainty语法复用；v6补窄范围否定前缀 | 不激活机构合理结论；仍可交付条款，无整项失败 |
| 非萎缩/萎缩区分、急性不覆盖 | 把慢性非萎缩性误判需人工，或给急性胃炎套慢性供药 | 使用现有诊断事实及本次明确机构分支，无新平台分类器 | 只影响对应indication/原duration分支 |
| 儿童/未知年龄不套成人推定 | 儿童慢性胃炎缺胃镜却因诊断确定而被放行 | 原pediatric_special能保留人群审核，但不能保证模型indication不错误放行；复用原年龄数值语法，局部限制推定范围 | indication需人工；不是格式失败、不是整处方技术失败 |
| literal的指定doc/条款形态、实际receipt页码 | 用咽喉反流共识的2.1.4、表16其他序号或其他同名文档冒充目标条款 | 原canonical ACL/active版本/receipt校验复用，加条款选择模式；页码是导航，禁止以旧页码拒绝当前canonical同条款 | 不交付伪依据；该维度缺依据需人工 |
| 当前run/item delivery绑定和quote匹配 | 跨处方借用[G1]、未送入prompt的DB原文当证据 | 原binder/receipt校验已覆盖，未新增通用门 | 非法引用忽略；负向缺证据或胃炎机构推定缺目标原文时相应维度需人工 |
| 胃炎机构合理草案要求实际表16原文 | 再现38“合理”但没有条件原文、20“需人工”的分歧 | 原literal+delivery已有证据来源，但既有正向不强制依据，不能保证附原文 | 仅indication需人工、明确依据未核实；不伪造原文。属于本次明确“附原文”的交付要求 |
| literal候选limit=8（已有） | 指定条款查询返回大量相邻条目；不需要全页泛读 | 复用第十九条实现及准确字面词；当前全部所需条款实际命中 | 找不到只记not_delivered，不整项失败，不新增轮次或次数门 |
| 工具top_k=12/每组优先片段（已有） | 常规候选无限膨胀却挤掉相关条款 | 用短查询和明确条款补交付，取消v6整体12段硬截断 | 不制造技术失败；未交付不能引用。可按实际性能后续调整，不新增总查询数硬门 |
| 60k render预算、reason/recommendation 2000字软截断（已有） | 失控重复文本拖垮材料/页面 | 原render与长度标记即可；关键条款优先交付 | 不整项失败；只允许引用实际送入部分，长说明截断标记 |
| compiler静态prompt≤8000（已有平台门） | 原v5静态prompt7950字符，新导航资料全塞prompt会编译失败 | v6仅序列化临床规则/source/政策，检索导航由宿主消费，不改全局门 | 本次新定义通过现有编译测试；全平台格式硬门软化单独处理，本次不扩范围 |
| admin/ACL/同skill_code冲突导入门（已有） | 覆盖现有资产或越权绑定知识 | 原skill_service/DbDependencyResolver | 不导入；保留旧资产，不做生产写入 |
| 摘要/文献降优先 | 已观察摘要、文献列表占前8而临床条件未交付 | 仅窄形态排序及literal补交付；所有list排除更粗且会误伤临床清单 | 排后，不删除、不判失败；未识别的非临床片段由原证据判断边界处理 |

固定结构/hash/content版本识别继续复用：它防止任意workflow冒用PPI的宿主推定规则，已有qualified_definition和marker完整性校验覆盖；不识别就不能接入PPI轨，不把其他流程结果伪装成临床结论。固定定义原有最多20份来源、60条处方容量与浅schema深度4不是临床规则，本次8来源/60条均未触发容量失败；本次不新增此类限制。对这些既有平台容量/结构上限，建议后续由owner将无实际依据的格式上限改为提示或宿主修复，不在本次扩为全平台修改。

没有新增整项字数、条数、重试次数或格式作废规则。保留的真实权限/版本/交付身份门保护证据安全，不能用格式修复绕过；可由宿主修复的结构与引用格式继续走v5修复路径。

## 真实检索与交付验证

run10：`0db35a46-71e7-4f47-bf7a-e29116a85637`；读取真实库只读repeatable-read事务，处方仅在内存，不导出处方正文/患者标识。`scripts/probe_ppi_gastritis_retrieval.py` 输出只有查询hash、序号、文档ID/标题/页/片段ID和交付布尔值。

本次已执行真实库**词法检索**（semantic=false，reranker=false），112个去重实际查询全部status=complete，前5条逐查询列在附录。纯词法下“慢性胃炎 用药指征”表16序号1第4、“慢性胃炎 PPI”第5；不把Claude此前混合检索第1的结论当本次证明。新查询不能单独保证首条就是适用条款，所以确定性交付有必要。

当前canonical literal → receipt → render → bind 实际验证：21/21均交付表16序号1；21/21各自所需条款全部交付（对应药物行、表17疗程字段及其他触发机构风险条款）。序号20、38在新交付下的宿主indication草案均为合理。该探针**没有执行真实模型、没有完整重跑流程**，不宣称21/21整张处方合理。单独合成儿童item使用同一真实授权gateway，表16序号1、续表16序号6、儿童共识胃镜糜烂段3/3成功render/bind；不是患者儿童运行。

证据文件：`.codex-out/ppi-gastritis/probe-lexical.json`、`probe.log`、`children.log`。下面命令仅使用本worktree代码、当前库只读，不读.env：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppigast
PYTHONPYCACHEPREFIX=.codex-out/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python scripts/probe_ppi_gastritis_retrieval.py --output .codex-out/ppi-gastritis/probe-lexical.json
```

**交Claude的混合检索命令（本次未执行）**：Codex遵守不读.env/密钥、禁止真实生成模型，不从运行服务提取凭据。Claude在已有授权服务环境用主目录只读包装脚本注入检索环境；脚本绝对路径固定本worktree imports，输出也在本worktree；不得pull、改主目录、打印密钥或调用生成模型。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppigast/.codex-out/pycache scripts/dev/run-with-local-env.sh backend/.venv/bin/python /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppigast/scripts/probe_ppi_gastritis_retrieval.py --hybrid --output /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppigast/.codex-out/ppi-gastritis/probe-hybrid.json
```

期望：同21张、同去重查询、逐查询前5文档/页；明确hybrid模式及实际服务可用状态，不用词法降级冒充混合排名；`table16_1_delivered=21`、`all_required_clauses_delivered=21`；20/38草案合理，15萎缩性分支需人工；儿童条款3/3。若嵌入不可用只报告unavailable，不换模型、不改策略。若环境含禁用模型/端点，报冲突并停止相关检索，不能悄悄绕过。

## 离线重放 run10 保存响应

复用 `scripts/replay_ppi_io_control.py`，新增v5/v6选择、去掉旧脚本输出诊断术语的隐私风险，新增胃炎布尔标记。只读旧响应和实际旧deliveries；未引用receipt身份用原冻结doc/parse内唯一文本匹配在内存重建（520段），已引用身份115段；没有重新mint历史receipt、没有补检索原文冒充旧交付。保存响应60/60完整，旧v5结果逐检查/总判定60/60复现，技术不可重放0。provisional标签仅末端比较，不进入规则/提示/判断。

| 指标（分母60） | 保存run10 / v5复现 | v6仅旧响应+旧交付 |
| --- | ---: | ---: |
| 合理 | 21 | 12 |
| 不合理 | 26 | 26 |
| 需人工 | 13 | 22 |
| 与claude-provisional-v2一致 | 42 | 35 |

下降原因不是用新查询重跑后的质量变差，而是历史交付从未包含表16序号1，v6不能满足“附表16原文”的新合理要求；原无依据合理的慢性胃炎现在明确需人工。新literal交付探针验证了这项资源缺口能闭合，但未将新证据塞进旧重放，也未用标签修正其他维度。35/60不能代表新模型实跑成绩。证据：`.codex-out/ppi-gastritis/replay.json`、`replay.log`。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppigast
PYTHONPYCACHEPREFIX=.codex-out/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python scripts/replay_ppi_io_control.py --run-id 0db35a46-71e7-4f47-bf7a-e29116a85637 --before-version v5 --after-version v6 --output .codex-out/ppi-gastritis/replay.json
```

胃炎21张逐序号结论（只有结论，没有患者内容；“新交付草案”仅indication，未重跑其他维度）：

| 序号 | 旧indication | v6旧交付indication | v6旧交付整方 | provisional整方 | 新literal交付indication宿主草案 |
| ---: | --- | --- | --- | --- | --- |
| 6 | 不合理 | 不合理 | 不合理 | 不合理 | 保留原模型判断 |
| 9 | 合理 | 需人工 | 需人工 | 合理 | 合理 |
| 10 | 合理 | 需人工 | 需人工 | 合理 | 合理 |
| 12 | 合理 | 需人工 | 需人工 | 合理 | 合理 |
| 15 | 需人工 | 需人工 | 需人工 | 需人工 | 需人工 |
| 16 | 合理 | 需人工 | 需人工 | 合理 | 合理 |
| 20 | 需人工 | 需人工 | 需人工 | 合理 | 合理 |
| 21 | 合理 | 需人工 | 需人工 | 需人工 | 合理 |
| 23 | 需人工 | 需人工 | 需人工 | 合理 | 合理 |
| 25 | 合理 | 需人工 | 需人工 | 合理 | 合理 |
| 26 | 不合理 | 不合理 | 不合理 | 不合理 | 保留原模型判断 |
| 28 | 不合理 | 不合理 | 不合理 | 不合理 | 不合理 |
| 30 | 合理 | 需人工 | 需人工 | 合理 | 合理 |
| 31 | 需人工 | 需人工 | 需人工 | 合理 | 合理 |
| 37 | 不合理 | 不合理 | 不合理 | 不合理 | 保留原模型判断 |
| 38 | 合理 | 需人工 | 需人工 | 合理 | 合理 |
| 39 | 合理 | 需人工 | 需人工 | 合理 | 合理 |
| 45 | 不合理 | 不合理 | 不合理 | 不合理 | 保留原模型判断 |
| 50 | 需人工 | 需人工 | 需人工 | 合理 | 合理 |
| 53 | 合理 | 需人工 | 需人工 | 合理 | 合理 |
| 59 | 需人工 | 需人工 | 需人工 | 合理 | 合理 |

## 测试与收尾

最终冻结代码全量：`Ran 12322 tests in 409.665s`，`OK (skipped=114)`；**0 failures / 0 errors**，实际执行12208项。日志：`.codex-out/ppi-gastritis/fullsuite-final-code.log`。此前两轮全量也均0失败/0错误；最终一轮覆盖移除页码硬检查后的代码，11个任务代码文件hash与冻结manifest一致。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppigast/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_gastritis_20261005_test PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppigast/.codex-out/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

114项skip逐项原因保存在最终verbose日志，归类如下（不是隐藏失败）：

| 原因 | 数量 |
| --- | ---: |
| 专项PG/DB集成显式opt-in开关未启用（其中1项需单独RERANKER_TEST_PG_DSN，源码test_reranker_settings_storage.py:13） | 61 |
| 仓库不分发的历史真实录制、患者夹具或外部model capture pack缺失 | 36 |
| 可选冻结L7快照缺失 | 1 |
| 已退役Python Chat/旧Skill直接编辑契约测试 | 12 |
| 沙箱禁止OS ps lstart，不能证明跨进程receipt | 2 |
| Docker真实sandbox image smoke未显式启用 | 1 |
| Node projector未配置编译入口 | 1 |

开始确认任务专用库不存在后创建，仅本任务测试使用；结束成功`DROP DATABASE ppi_gastritis_20261005_test`，并删除本worktree `.codex-out/pycache`。保留小型诊断脚本、无患者内容的汇总、定义和日志；原`.codex-out/`用户文件未覆盖。没有读取/打印生产.env或密钥，没有调用真实生成/嵌入模型，没有改主目录、生产DB、运行状态、模型配置，没有提交/推送/合并。

新合成回归12项：旧人工/负向/缺模型时同一机构合理结论、目标证据缺失/错文档、非萎缩/未分型/可疑/否定/急性、萎缩性与其他指征/预防、儿童/未知年龄、查询分拆、表17行/疗程与页码导航非门禁、参考文献/摘要降优先、v1–v6定义识别/native schema/静态prompt、literal→judge实际交付→result、普通检索服务失败仍补交付、超过12段不丢后续诊断。最终聚焦日志 `focused-gastritis.log`：12项0失败/0错误。相关v5回归与导入/编译也在全量覆盖。无前端变更，tsc N/A。

## 新版本与导入（未执行生产写入）

默认内容v6；`version_label=ppi-gastritis-20261005-v6`；新skill_code `ppi_review_gastritis_20261005_v6`。静态prompt只放临床规则，导航由宿主消费，避免把完整检索库存塞入8000字符静态compiler门。执行hash `fdcaccc534862446cb92aad2fdaeabe417022b2b2a75fafbf5861c688d1eebab`，静态prompt 2817字符，content文件SHA256 `69201e0e5a859cfd7b8c17bc80944f9a9984c083a52f480710befc7e5b2738ed`。定义副本与hash见 `.codex-out/ppi-gastritis/v6.workflow.json` / `definition.json`。

导入前，运行中的API/worker必须已加载本补丁并支持v6；否则旧宿主不能识别新定义。主目录有真实任务，本次没有部署、切换代码或重启。获得相应部署及导入/发布授权后，用本worktree代码和已有管理员环境执行，保留旧skill/version、run10，不覆盖它们：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppigast
PYTHONPATH=backend PYTHONPYCACHEPREFIX=.codex-out/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python scripts/import_ppi_review_workflow.py \
  --admin-user-id '<admin-user-id>' \
  --skill-code ppi_review_gastritis_20261005_v6 --content-version v6 \
  --doc-id 4925d0cf-b06c-4091-a35a-c1273ee2f9b1 \
  --doc-id f5a8ecf4-5ff6-4f28-907c-d8800794e185 \
  --doc-id 344036e0-e763-440b-bd7f-abd652bb2b11 \
  --doc-id 87045b86-2ba0-4017-bb1a-c193ccc14532 \
  --doc-id d11fb7ad-f11f-446b-a295-f939817dfc5d \
  --doc-id 62311f88-6ac6-42b1-b94a-987ac533a2af \
  --doc-id b3b9e47d-d713-479c-8ad5-545ccd80c28a \
  --doc-id 2a8fed7b-3954-46a1-8d75-e16c9021a746
```

返回private/unpublished及editor_url；核v6定义、8来源绑定、institution_policy来源。通过原编辑器编译与预览proof后走原发布入口，不绕过发布门。真实再运行必须用仓库外原输入/确认mapping、新parent和允许的非禁用模型；检查policy_evidence_fallback、最终judge绑定deliveries及indication basis，重点20/38一致、15保留药师判断、急性规则、儿童内镜边界。导入不等于发布，发布不等于模型重跑验收。

## Now / Later / Not needed

**Now**：查询根因修复、特定canonical条款交付、v6机构口径、相关回归、真实词法/交付探针、历史宿主重放、全量测试、版本/导入步骤、本报告。

**Later**：Claude执行已交付的混合检索probe；授权后导入/发布v6和真实模型重跑；正式临床标签核定；若实际性能证实需要，再单独优化按诊断/药对增加的检索次数。当前查询数依处方诊断/药物数量增长，没有拍脑袋总数硬门；112是本次去重观测数，不是平台上限。

**Not needed**：全局检索调参、重建KB、删所有list、重做Document IR、通用摘要分类器、新服务/runtime/benchmark、用provisional标签写规则、宽松证据匹配、改模型政策、前端修改、导出main副本比较。

风险与限制：机构症状推定是本院表格点评政策，不冒充患者实际症状或指南原话；成年范围有未知年龄边界。表17合并疗程字段仍来自独立原文行，未改全局投影；未来parse变动可能导致literal未交付，此时相应维度保留需人工。当前仅真实词法检索和canonical交付验证，混合排名尚未现场执行；真实生成模型质量/耗时未测。历史35/60与新交付下机构草案必须分开解读。

## 附录：每个查询前5文档/页（词法、无正文）

查询以SHA256前16位诊断ID标识，不把处方原始诊断/药名组合输出到报告；脚本从只读run10按本分支同一构造逻辑可复现。公开验证用语“慢性胃炎 用药指征”=`1c10edd95b66a62f`、“慢性胃炎 PPI”=`6f9014390ca37a76`。ID只作诊断索引，不参与任何证据绑定或结论门禁。文档代号映射如下：

| 代号 | 文档ID | 文档名 |
| --- | --- | --- |
| D1 | 2a8fed7b-3954-46a1-8d75-e16c9021a746 | 部门规章-处方管理办法.pdf |
| D2 | 344036e0-e763-440b-bd7f-abd652bb2b11 | 咽喉反流性疾病诊断与治疗专家共识.pdf |
| D3 | 4925d0cf-b06c-4091-a35a-c1273ee2f9b1 | 儿童质子泵抑制剂合理使用专家共识(2019年版)_王刚.pdf |
| D4 | 62311f88-6ac6-42b1-b94a-987ac533a2af | 质子泵抑制剂优化应用专家共识.pdf |
| D5 | 87045b86-2ba0-4017-bb1a-c193ccc14532 | 抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版).pdf |
| D6 | b3b9e47d-d713-479c-8ad5-545ccd80c28a | 质子泵抑制剂审方规则专家共识.pdf |
| D7 | d11fb7ad-f11f-446b-a295-f939817dfc5d | 质子泵抑制剂临床应用指导原则(2020年版).pdf |
| D8 | f5a8ecf4-5ff6-4f28-907c-d8800794e185 | 口服抗栓药物相关消化道损伤防治专家共识.pdf |

| 查询ID | 第1 | 第2 | 第3 | 第4 | 第5 | 表16序号1在前5 |
| --- | --- | --- | --- | --- | --- | --- |
| 89698d6477b498b8 | D7:p2 | D7:p1 | D7:p2 | D7:p2 | D7:p2 | 否 |
| 76bfd3caf323c5f6 | D7:p9 | D5:p4 | D7:p1 | D2:p12 | D7:p9 | 否 |
| 38c78e4411fd793f | D5:p4 | D4:p1 | D7:p1 | D7:p3 | D7:p8 | 否 |
| 586e61b4b3a70dde | D3:p3 | D2:p12 | D3:p4 | D5:p4 | D2:p12 | 否 |
| 15dd33e54ebeca0e | D7:p4 | D6:p10 | D4:p8 | D7:p3 | D6:p3 | 否 |
| bb437383b1edafec | D5:p4 | D7:p8 | D7:p4 | D7:p3 | D7:p6 | 否 |
| 0079fd427b8425d7 | D3:p1 | D7:p4 | D6:p9 | D6:p10 | D6:p10 | 否 |
| 8dfd66ee85422cd7 | D2:p14 | D2:p14 | D8:p7 | D4:p12 | D1:p19 | 否 |
| 735e7536117f9ee7 | D7:p9 | D5:p4 | D7:p9 | D7:p8 | D7:p8 | 否 |
| 03581301db2706b4 | D2:p4 | D2:p12 | D7:p8 | D2:p11 | D4:p8 | 否 |
| a5f909ecd84cde54 | D5:p4 | D7:p9 | D8:p3 | D7:p8 | D7:p8 | 否 |
| cc4c1a5ec66d665a | D5:p4 | D7:p9 | D5:p4 | D5:p4 | D8:p2 | 否 |
| 7d7e0ff6eb98e289 | D7:p9 | D7:p8 | D2:p12 | D7:p8 | D5:p4 | 否 |
| a8ad1f718e0253e0 | D7:p8 | D2:p12 | D7:p9 | D2:p4 | D2:p12 | 否 |
| 76d7e3042fb07800 | D5:p4 | D7:p9 | D8:p3 | D7:p8 | D7:p8 | 否 |
| d67467e10fcec50d | D5:p4 | D7:p9 | D5:p4 | D5:p4 | D8:p2 | 否 |
| eefae00e61965f58 | D7:p8 | D7:p9 | D2:p4 | D7:p8 | D2:p12 | 否 |
| 685482cd138a45e4 | D7:p8 | D2:p4 | D2:p12 | D7:p9 | D2:p11 | 否 |
| 1c10edd95b66a62f | D7:p9 | D7:p8 | D5:p4 | D6:p8 | D3:p3 | 是 |
| 6f9014390ca37a76 | D7:p8 | D2:p5 | D2:p12 | D2:p12 | D6:p8 | 是 |
| 00d10ea19a5e4c0f | D6:p10 | D4:p8 | D7:p3 | D7:p4 | D6:p7 | 否 |
| 5899940cf0819fad | D7:p5 | D4:p8 | D7:p3 | D3:p2 | D6:p7 | 否 |
| 47bfcf3b4a039527 | D7:p9 | D7:p8 | D7:p8 | D7:p8 | D8:p7 | 否 |
| 6fe1087164b445e5 | D7:p8 | D7:p9 | D8:p7 | D6:p2 | D2:p4 | 否 |
| cb9e3afc67b45b98 | D7:p8 | D5:p4 | D7:p8 | D6:p2 | D4:p6 | 否 |
| 8c4e6e498fcb5f70 | D6:p2 | D4:p6 | D6:p4 | D2:p13 | D2:p11 | 否 |
| f4fe263958498f19 | D5:p4 | D7:p9 | D8:p3 | D7:p8 | D7:p8 | 否 |
| aadbe0278840b833 | D5:p4 | D7:p9 | D5:p4 | D5:p4 | D8:p2 | 否 |
| c5f17c5a8d1dd1c8 | D5:p4 | D7:p9 | D7:p8 | D7:p8 | D7:p8 | 否 |
| e87d0cc3a1ceaa5e | D7:p9 | D2:p4 | D5:p4 | D5:p4 | D5:p4 | 否 |
| ebee1a5e2dc38019 | D4:p6 | D5:p4 | D7:p8 | D7:p8 | D7:p4 | 否 |
| e2282455a5c924c9 | D4:p6 | D6:p2 | D6:p4 | D6:p2 | D2:p12 | 否 |
| e9da3a12b83d9aef | D5:p4 | D4:p1 | D7:p1 | D7:p3 | D7:p8 | 否 |
| 07d8db1e3affc59e | D3:p3 | D2:p12 | D2:p12 | D2:p5 | D5:p4 | 否 |
| 0c562d41583c10da | D7:p8 | D6:p4 | D4:p6 | D7:p8 | D7:p8 | 否 |
| 9f461579c5eb4585 | D6:p2 | D6:p4 | D4:p6 | D2:p7 | D2:p12 | 否 |
| 77df1a8b7121d373 | D7:p9 | D5:p4 | D4:p1 | D7:p8 | D7:p3 | 否 |
| a66b4db10e8f30c0 | D7:p8 | D2:p5 | D2:p11 | D2:p12 | D2:p12 | 否 |
| 8e31ab87dd6feccb | D7:p9 | D5:p4 | D7:p8 | D2:p12 | D7:p3 | 否 |
| d8b6b9f26723a61b | D7:p8 | D2:p12 | D2:p12 | D2:p5 | D2:p7 | 否 |
| ba5e7fba9b58b06b | D7:p9 | D7:p8 | D7:p8 | D7:p8 | D5:p4 | 否 |
| 056a365e881fabb6 | D7:p8 | D7:p9 | D2:p1 | D7:p7 | D4:p11 | 否 |
| 3984938b760fce1e | D3:p1 | D4:p2 | D6:p10 | D7:p5 | D4:p8 | 否 |
| ff4202c50b074cb7 | D3:p1 | D4:p2 | D4:p12 | D6:p10 | D7:p5 | 否 |
| adcc9ee88b452ded | D3:p1 | D4:p2 | D6:p10 | D4:p12 | D7:p5 | 否 |
| a06b664ab1032d4d | D7:p9 | D7:p8 | D5:p4 | D6:p8 | D3:p3 | 是 |
| b1cf7926a007a210 | D7:p8 | D2:p5 | D2:p12 | D2:p12 | D6:p8 | 是 |
| 24d07443043a19c4 | D7:p9 | D5:p4 | D4:p1 | D7:p1 | D8:p7 | 否 |
| a70ed6692c20d3f8 | D8:p7 | D2:p4 | D7:p8 | D8:p8 | D5:p4 | 否 |
| 743acdec93b6cd41 | D7:p8 | D5:p4 | D7:p8 | D4:p1 | D7:p8 | 否 |
| c910ab16182eee0e | D2:p8 | D2:p8 | D2:p13 | D2:p8 | D2:p11 | 否 |
| d4ac8675eccc7fda | D5:p4 | D4:p1 | D7:p1 | D7:p3 | D7:p8 | 否 |
| 840c917ffb9304f4 | D2:p12 | D2:p3 | D5:p4 | D2:p12 | D2:p7 | 否 |
| 004388fb2138bd89 | D5:p4 | D7:p3 | D7:p1 | D4:p1 | D3:p1 | 否 |
| 19df8d4dc5f07e13 | D2:p12 | D2:p12 | D2:p5 | D2:p12 | D3:p4 | 否 |
| 4c3d7d8ac20cfc08 | D7:p9 | D5:p4 | D2:p12 | D4:p1 | D7:p1 | 否 |
| 1996428f7713a84b | D8:p7 | D7:p9 | D2:p12 | D2:p12 | D5:p4 | 否 |
| 1b5b1f974994d795 | D7:p8 | D7:p8 | D7:p8 | D7:p8 | D7:p3 | 否 |
| 7fefce22ce4b3369 | D7:p8 | D7:p7 | D2:p12 | D7:p8 | D2:p13 | 否 |
| 25a852f2bec74e53 | D5:p4 | D4:p1 | D7:p1 | D3:p1 | D7:p3 | 否 |
| 0491ebd2c80d0984 | D4:p11 | D2:p12 | D7:p6 | D2:p11 | D7:p7 | 否 |
| 13bbbfe4512b68e4 | D7:p9 | D5:p4 | D7:p3 | D4:p1 | D7:p8 | 否 |
| ae9aa9b56c9743ec | D7:p8 | D2:p12 | D2:p5 | D2:p12 | D2:p12 | 否 |
| ada3ae80508d417c | D7:p8 | D2:p4 | D2:p12 | D7:p8 | D7:p9 | 否 |
| 75b359b9d60f9515 | D7:p8 | D2:p4 | D2:p12 | D7:p8 | D7:p9 | 否 |
| 4d88bbccd02c90e5 | D7:p9 | D2:p12 | D4:p1 | D5:p4 | D7:p8 | 否 |
| 3c1fe90a8e58ca5a | D2:p12 | D7:p8 | D2:p4 | D2:p5 | D2:p7 | 否 |
| 2c80721dd4e1d761 | D5:p4 | D4:p1 | D7:p1 | D7:p3 | D7:p8 | 否 |
| 989ccfa0f498adf1 | D2:p12 | D3:p4 | D5:p4 | D2:p12 | D4:p8 | 否 |
| da03776c7e8c2992 | D5:p4 | D4:p1 | D7:p1 | D7:p3 | D7:p3 | 否 |
| bc103efce8d2ba3c | D2:p11 | D2:p12 | D2:p13 | D2:p10 | D2:p10 | 否 |
| 4b7d5dc473a64a0c | D3:p1 | D4:p2 | D4:p12 | D6:p10 | D7:p5 | 否 |
| 76fd6ea25f7f6336 | D3:p1 | D4:p2 | D4:p12 | D6:p10 | D7:p5 | 否 |
| 4a0cba6ec618b07a | D5:p4 | D7:p7 | D4:p1 | D7:p1 | D6:p8 | 否 |
| d48002866f837d1a | D7:p7 | D8:p8 | D7:p7 | D4:p11 | D6:p8 | 否 |
| e897a1b4e717debe | D7:p8 | D6:p4 | D7:p3 | D6:p4 | D7:p4 | 否 |
| 3a6605ba66a5da74 | D7:p5 | D7:p3 | D6:p4 | D6:p4 | D3:p2 | 否 |
| 707c2d366a42c06b | D6:p4 | D7:p2 | D7:p3 | D7:p2 | D7:p3 | 否 |
| c57ad3690d62324b | D6:p4 | D7:p2 | D7:p3 | D7:p2 | D7:p3 | 否 |
| 48c89a81b5f197e0 | D6:p4 | D7:p2 | D7:p3 | D7:p2 | D7:p3 | 否 |
| a1ca4fb83f9fa639 | D5:p4 | D7:p9 | D7:p8 | D8:p3 | D7:p8 | 否 |
| 3ed57dc383eab62c | D7:p9 | D2:p4 | D5:p4 | D2:p12 | D5:p4 | 否 |
| bbf03d3943967d32 | D7:p8 | D7:p8 | D7:p8 | D7:p8 | D7:p3 | 否 |
| 5a91aa4ca8ba7738 | D2:p3 | D7:p8 | D7:p7 | D2:p12 | D7:p8 | 否 |
| 1cb76c6d21e49bdd | D5:p4 | D4:p1 | D7:p1 | D3:p1 | D2:p11 | 否 |
| 15ae2c28fb93fb49 | D2:p12 | D4:p11 | D2:p8 | D2:p8 | D2:p10 | 否 |
| f081928b10fac941 | D3:p1 | D4:p2 | D4:p12 | D6:p10 | D7:p5 | 否 |
| 6801449326fcf6aa | D7:p9 | D7:p8 | D5:p4 | D7:p8 | D4:p1 | 否 |
| ce57d01b497711a2 | D7:p8 | D7:p9 | D2:p5 | D2:p12 | D2:p7 | 否 |
| 2608a94736be961c | D6:p4 | D6:p4 | D7:p2 | D7:p2 | D7:p3 | 否 |
| 95bbf62a760e11ee | D7:p8 | D7:p9 | D7:p8 | D5:p4 | D4:p1 | 否 |
| 94bf2a3d8cbb6997 | D7:p8 | D2:p12 | D2:p5 | D2:p12 | D2:p8 | 否 |
| 47107a39a8cec0f4 | D3:p1 | D7:p4 | D6:p9 | D6:p14 | D4:p12 | 否 |
| d742f283df900eca | D6:p2 | D7:p4 | D4:p7 | D4:p7 | D4:p6 | 否 |
| 363677257ca1668b | D3:p1 | D4:p8 | D3:p1 | D7:p2 | D3:p1 | 否 |
| e01198c35f174297 | D3:p1 | D7:p4 | D6:p9 | D6:p10 | D4:p11 | 否 |
| d5dd7837abc26eac | D5:p4 | D4:p1 | D7:p1 | D7:p9 | D7:p3 | 否 |
| 4baa3809b3db976b | D2:p12 | D5:p4 | D2:p12 | D2:p12 | D4:p8 | 否 |
| f7381b4f0e3ae3fc | D3:p1 | D7:p4 | D6:p9 | D4:p11 | D6:p14 | 否 |
| b31cde99734c3d09 | D3:p1 | D7:p4 | D6:p9 | D4:p11 | D6:p14 | 否 |
| a0d21b63576be106 | D2:p7 | D2:p7 | D2:p7 | D2:p2 | D2:p7 | 否 |
| c532d3efe835bb83 | D2:p7 | D2:p7 | D2:p7 | D2:p2 | D2:p7 | 否 |
| 2b172140f3595e85 | D6:p4 | D7:p3 | D6:p4 | D7:p2 | D7:p3 | 否 |
| d84c97015416b6ec | D3:p3 | D6:p3 | D6:p7 | D7:p8 | D7:p8 | 否 |
| 576bb1a23875c4c0 | D3:p1 | D4:p2 | D4:p12 | D6:p10 | D7:p5 | 否 |
| bcc333c623c7dc91 | D7:p9 | D5:p4 | D4:p1 | D8:p7 | D8:p5 | 否 |
| fcee8fa7966c0581 | D8:p7 | D7:p8 | D2:p4 | D7:p9 | D8:p8 | 否 |
| cf2994704755c887 | D3:p1 | D4:p2 | D4:p12 | D6:p10 | D7:p5 | 否 |
| cb83036ed3ed4b51 | D7:p9 | D5:p4 | D4:p1 | D7:p8 | D7:p3 | 否 |
| 69b7c21303a3c981 | D7:p8 | D2:p7 | D2:p12 | D2:p4 | D2:p7 | 否 |
| 9c3700e916f39fbb | D5:p4 | D7:p9 | D7:p8 | D7:p8 | D4:p1 | 否 |
| 6adb304c67e7e7c6 | D8:p2 | D4:p8 | D7:p8 | D4:p5 | D3:p3 | 否 |

READY
