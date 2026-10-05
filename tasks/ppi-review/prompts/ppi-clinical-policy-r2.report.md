# PPI 机构点评口径 R2 交付报告

日期：2026-10-05。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppipolicy`；分支：`fix/ppi-clinical-policy`。续接上一轮未提交改动，以计划 §9 与本次授权为准。

## 目标、根因与完成条件

目标：三条机构口径在现有固定 PPI 工作流中生效，并且所有“不合理”仍由本次、本处方交付的原文支撑。完成条件是指定边界用例通过、实际清单检索与交付可核实、run 5 只读统计完成、最新 main 全量逐 test id 对照新增失败为 0。

上一轮将“指征清单＋本处方事实排除全部条件”误判为逆命题推理，要求另找一句直接写“PCI 无抗血小板药不合理”的原文。这一判断错误，会阻断正常的无指征点评。正确链路是：交付治疗/预防指征清单 → 排除不确定诊断 → 对照确定诊断和本处方药物 → 逐项说明为何没有条件成立 → 引用清单判无指征。不是拿机构决定替代指南证据。

另一个实际根因：旧 PCI 约束会在另有明确 PPI 指征时仍强制负向；旧查询没有为清单预留召回，且长查询的高频词使出血治疗片段挤占清单。第十九条也会被麻醉/精神药物的用量条款排在后面。只改提示词不能闭环，因此一起修正口径事实、固定检索及交付选择。

## Git 与授权边界

起始 HEAD 为 `dafd34344ec53abc00dda8b474a1de2b40c57aba`。本工作树先执行 `git fetch origin main`，快进到含 #649/#650/#651 的 `c97663e4e8296fde0aff245f6ee5bef3cade18b7`。验证期间 origin/main 又推进至含 #652 的 `88ee2248c340b6e79c88148650f2b2830e6d474d`，与两份任务文件重叠。先保存本地完整内容与哈希，对原基线、本地、传入内容做无冲突三方整合，再快进 main 并恢复整合结果。最终 HEAD、origin/main 均为 `88ee2248c340b6e79c88148650f2b2830e6d474d`；#652 的额度终止逻辑保留。

两次均为用户要求的 main 快进，没有创建 commit 或 merge commit。上一轮改动、用户 §9、未跟踪文件和 `.codex-out*` 保留，index 为空。两份重叠文件备份、整合产物和哈希在 `/private/tmp/ppi-clinical-policy-r2-integrate-652/`。

已读本仓库 AGENTS、最高优先级两份规范、Skill 创建协议及能力来源索引，现场复查固定定义、executor、result contract、冻结版本与现有 KB 绑定。接线仍是既有 `general_workflow_v2` 的 `table_prepare → knowledge_retrieval → llm → table_review_result`；本次用户已明确授权该接线修正与第三条口径，未重复请求确认。没有新 runtime、Skill family、package、服务、全局模型或发布政策。

未提交、推送、生产导入或发布；未在主目录 pull/修改；未直接读取或打印 `.env`、密钥，未改禁用模型相关配置，未调用聊天、embedding、reranker 真实模型。测试解释器仅复用主目录已有虚拟环境。生产 DB 连接显式 `default_transaction_read_only=on`；所有患者冻结输入/历史结果只在进程内处理，不导出患者数据。

## 改动及原因

R2 修改文件：`content.v2.json`、`ppi_review_content.py`、`ppi_review_workflow.py`、`general_workflow_v2_executors.py`、`table_review_result_contract.py`、`test_ppi_clinical_policy.py`，新增本报告。上一轮 `table_review_service.py` 的版本冻结/恢复接线、导入脚本与 S5 测试改动保留；§9 为用户已确认内容，没有另改计划。

### 1. 版本化口径与清单推理

`content.v2.json` 的机构口径版本更新为 `ppi-clinical-policy/2026-10-05-r2`；来源保留产品负责人、2026-10-05、机构点评口径。v1 内容和定义保持兼容。

- 删除阻断清单排除推理的旧表述。允许以本次交付的适应证/预防指征清单、宿主事实判无指征；reason 必须写出清单条件和每项排除理由。
- PCI 无抗血小板只否定 PCI 本身的 PPI 指征；另有确定指征时按该指征判断。抗凝单独计算，不冒充抗血小板。
- 不确定诊断逐条排除，保留另一条确定诊断。`eligible_diagnoses` 不等于已成立 PPI 指征；未识别的可能指征交模型对照清单，不能从术语表未命中直接判无指征。
- 宿主对 required negative 保持负向判断约束。模型判不合理后，仍校验其事实绑定、引用身份、原文匹配和本次本处方交付。不会拿“合理”的无关引用自动拼成不合理。
- required negative 未交付清单时，记录 `indication_list_not_delivered`、依据未核实，并在该处方 reason 写缺治疗适应证/预防危险因素段落及页导航；有交付却未引用清单记录 `indication_list_not_cited`。无效引用、缺事实、漏检查仍保留原来的独立降级门。
- 一般正向推荐不能建立口径冲突。此场景的 conflict 须引用明确允许的段落（疑似/试验性治疗等）；不被原文支持的 conflict 标注不作为冲突，留下 `unsupported_policy_conflict_ignored` 审计标记。确有明确允许且原文已交付/引用时仍需人工。

### 2. 确定性疗程事实

`institution_policy.duration_classification` 放置版本化急慢性术语及 §9.3 来源；分类只用 eligible diagnoses 中的 PPI 场景。急性包括急性胃炎/胃肠炎、腹痛、消化不良、上感等；慢性包括 GERD/反流性食管炎、慢性胃炎、溃疡、Barrett 和本处方抗栓的长期预防场景。其他慢性病不参与分类。

宿主计算并保存 `duration_policy`：分类、混合时的慢性有效分类、急诊标志、每个 PPI 的原宿主 supply_days、计算输入 ref、适用指南疗程导航、上限比较及 required verdict。急诊按本表 department 明示识别，其他按该门诊表范围；模型只接收派生急诊事实，不交付科室标识。原始来源 ref 留在宿主结果。

- 急性 >7 日，急诊 >3 日：duration required negative，必须引用第十九条原文；一般慢性延长条款不能给急性放行。
- 慢性/混合可 >7 日；已知疾病疗程上限按宿主比较。普通十二指肠溃疡 4–6 周、胃/消化性溃疡最大 8 周；普通溃疡 12 周触发超疗程。若确定诊断明确巨大/高危溃疡，保留原文允许延长到 12 周的例外。
- 2020 原文对 GERD 是“初始至少 8 周”，并允许部分场景长期维持；本实现没有把“至少”误写成“最多”。未给统一上限、长期预防或未覆盖术语交模型按交付原文解释。
- 表没有“医师注明理由”栏，此结构事实写入机构内容，不生成“未见理由”的宿主数据缺口；慢性 28 日用例正常通过。
- duration checked 绑定诊断及全部 supply input refs；超限的负向引用须覆盖条款/疾病疗程内容。供药天数不能冒充既往累计治疗或实际服药时长。

`clinical_item`、真实 executor 的宿主提示及最终合同均重算当前冻结内容版本的事实；模型材料使用本项 [F] 编号，最终结果保留宿主来源，忽略外部伪造 policy 注解。

### 3. 固定检索与实际交付

v2 固定增加治疗清单与预防清单查询；保留诊断、具体处方、同方安全及第十九条查询。有疾病疗程导航时另加疗程查询。旧 v1 查询分组不改变。

每个 v2 查询使用现有工具的 12 候选预算；在工具实际返回的、有宿主 receipt 的候选中，按内容内的 doc/page/清单段落特征优先选择清单、第十九条和溃疡疗程。页面导航只用于排序，不能从磁盘、内容文件或 DB 直接塞原文，不能拓宽冻结文档/ACL。最终保留既有 12 段交付预算并继续经过 `render_guideline_passages` 和 `GuidelineDelivery`。检索次数由 4 增至 6/7；真实模型性能未测。

## 当前 8 份绑定文档与原文定位

本轮重新读取当前绑定及 active projection，共 2,100 段；全部 citable 且 evidence_text 非空。不是继承上一轮缓存结论。

| 文档 | doc_id | 段数 |
|---|---|---:|
| 2020 指导原则 | d11fb7ad-f11f-446b-a295-f939817dfc5d | 170 |
| PPI 审方规则共识 | b3b9e47d-d713-479c-8ad5-545ccd80c28a | 436 |
| PPI 优化应用共识 | 62311f88-6ac6-42b1-b94a-987ac533a2af | 560 |
| 儿童 PPI 共识（2019） | 4925d0cf-b06c-4091-a35a-c1273ee2f9b1 | 122 |
| 咽喉反流共识 | 344036e0-e763-440b-bd7f-abd652bb2b11 | 479 |
| 抗血小板消化道损伤共识（2012） | 87045b86-2ba0-4017-bb1a-c193ccc14532 | 51 |
| 口服抗栓消化道损伤共识 | f5a8ecf4-5ff6-4f28-907c-d8800794e185 | 150 |
| 处方管理办法 | 2a8fed7b-3954-46a1-8d75-e16c9021a746 | 132 |

实际核实的关键原文：

| 用途 | 文档/页 | chunk_id | 实际交付验证 |
|---|---|---|---|
| 口服剂适应证表 1-1 清单 | 2020，2 页 | kbc_949307b722e7b6f3009c6d1f25b4a8b772b5637c | 已通过 |
| 注射剂适应证表 1-2 清单 | 2020，2 页 | kbc_f2787e7c77932754037ce33d838d523c9f482916 | 已通过 |
| 预防 SRMD 严重危险因素清单 | 2020，9 页 | kbc_799e35c10be275b27c2e33dbd62f2daf19af0040 | 已通过 |
| 预防 SRMD 潜在危险因素清单 | 2020，9 页 | kbc_b1f4e2792f6f6d369f4006d3eef120ca695f6019 | 已通过 |
| 溃疡疗程及 12 周例外 | 2020，6 页 | kbc_73fea32d35bb262968fccf4957002fdf59352e31 | 已通过 |
| NSAID/双联抗血小板的预防条件与疗程 | 2020，6 页 | kbc_a6103dfe85080d68f311c667562d3dc1c4f6bcad | 源段存在；本轮未声称每张均交付 |
| GERD 初始/维持方案 | 2020，7 页 | kbc_9f9c83ec3786bf9f0c4834aff3fefeccd61e912e | 原文核实；导航入内容 |
| 第十九条 | 处方管理办法，8 页 | kbc_839c8235c00db27848c25efe3af81c2a137e681a | 已通过 |

“实际交付验证”采用两张合成处方，真实当前 DB/权限 gateway，显式仅词法检索，禁用 semantic/reranker；调用真实 `exec_knowledge_retrieval` 和最终 delivery binder。替换的只是运行工具包装和内存 receipt minting，没有创建生产 run、写 trace 或调用模型。PCI 合成探针 6 次查询交付 12 段；溃疡探针 7 次查询也交付 12 段，最后一段为第 6 页疗程原文。两次均含前四张清单和第十九条。由此证明本修正可将这些段落实际送入本处方材料，不宣称混合检索或每一张真实处方已临床验收。

证据包：`/private/tmp/ppi-clinical-policy-r2-runtime-{probe,ulcer-probe}.{py,json,log}`、`ppi-clinical-policy-r2-gateway-probe.{py,json,log}`。初始长查询失召回日志另留存，未将失召回轮当通过。

## run 5 冻结事实统计（只读、仅计数）

parent_run_id：`c3f8f333-ccd4-47ae-97d9-545f126bffb6`。读取 `workflow_v2_iteration_items.frozen_input_json/result_json`；60 项冻结输入、59 项历史结果，1 项历史结果为空。没有输出或保存患者处方内容。

| 指标 | 张数/项数 |
|---|---:|
| PCI 术后且本处方无抗血小板（第一条条件触发） | 12 |
| 存在需要排除的不确定诊断（第二条触发） | 6 |
| 急性供药超用量（第三条触发） | 7 |
| 其中超已知慢性指南上限 | 0 |
| 急性分类 | 9 |
| 慢性分类 | 23 |
| 混合分类（有效按慢性） | 1 |
| unknown | 27 |
| 急诊明示 | 0 |
| PPI 供药天数可算 | 59 |
| PPI 供药天数计算缺口 | 1 |
| 宿主无其他可能确定指征、indication required negative | 2 |
| duration required negative | 7 |
| 历史结果需人工/合理/空结果 | 58 / 1 / 1 |

三条触发数按各条独立计算，可能重叠，不能相加当处方总数；第一/二条“触发”分别是 PCI 条件/逐条排除动作，不等于整张处方最终不合理。另有确定或未分类的可能指征须由模型逐项对照原文；本轮没有真实模型，因此不把 12/6/7 写成最终新 verdict 分布。unknown 不靠补疾病猜测缩小，继续交模型说明。

统计脚本与无患者内容摘要：`/private/tmp/ppi-clinical-policy-r2-counts.py`、`ppi-clinical-policy-r2-run5-counts.json`。

## 测试

合入最终 main（#652）后，定向 154 项、5.788 秒、OK；包含原 139 项及新增 main 的 15 项额度终止兼容检查。新增政策文件共 23 个测试方法，使用合成处方和 Mock 模型。覆盖：PCI/抗血小板别名、抗凝分离、PCI 另有明确指征、所有不确定修饰、混合诊断、普通正向建议不冒充冲突、明确试验许可冲突、否定推荐不能当许可、儿童“仅限明确或可疑”及 LPRD 试验首选/初筛的实际原文措辞、清单排除负向、缺清单/未引用清单、无依据/假 ref/未交付尾段/旧 run/其他处方，以及供药输入/诊断绑定、版本兼容、executor 接通。

疗程用例包括急性 28 日、急性 7 日、急诊 4 日、慢性 28 日、普通溃疡 12 周、巨大溃疡 12 周例外、混合、unknown、非 PPI 的慢性病、不确定溃疡排除、Barrett 长期场景。没有“注明理由”栏不会凭空产生宿主缺口。

最终日志：`/private/tmp/ppi-clinical-policy-r2-652-focused.log`。前期发现漏 import、合成 receipt 身份重用、测试仍断言旧查询等问题，已修正；失败轮日志保留，不充当通过证据。

### 全量与 main 逐 test id 对照

最终基线为 `git archive origin/main` 的干净导出 `/private/tmp/ppi-clinical-policy-r2-main-652`（88ee2248）。两侧均从各自 backend 目录执行，分别使用独立任务库 `ppi_clinical_policy_r2_main_test` / `ppi_clinical_policy_r2_test` 和指定解释器。最后两套全量顺序运行，避免并行连接压力。实际参数如下（先 cd 对应 backend）：

```bash
# main 侧
cd /private/tmp/ppi-clinical-policy-r2-main-652/backend
JWT_SECRET=offline-r2-synthetic-jwt YXDP2_TEST_MODE=1 \
PYTHONPATH=/private/tmp/ppi-clinical-policy-r2-test-guard:/private/tmp/ppi-clinical-policy-r2-main-652/backend \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_clinical_policy_r2_main_test \
PYTHONPYCACHEPREFIX=/tmp/pycache-ppi-clinical-policy-r2 \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-clinical-policy-r2-652-main-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v

# 本分支侧：同上解释器/guard/pycache，切换以下路径与库
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppipolicy/backend
# PYTHONPATH=/private/tmp/ppi-clinical-policy-r2-test-guard:/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppipolicy/backend
# TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_clinical_policy_r2_test
# TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-clinical-policy-r2-652-fixed-isolation
```

全量验收结果待完成后填入。

完整首轮 main 11,970 项（91 failure/295 error），本分支 11,992 项（90 failure/294 error），逐 test id 新增失败 0。补齐最后的否定推荐/现有原文许可措辞边界后，另一次全量出现 7 个额外失败头：患者记录 API/DDL 测试波动，以及 `generated_at` 微秒末尾 `105` 被既有隐私子串断言误当患者值。两类测试文件与 main 无差异；保留原始失败和差异，不用首轮结果替代最终文件验收。最终冻结文件后重新完整运行两侧 suite，baseline 另用同任务库 `ppi_clinical_policy_r2_main_test`，两侧库和随机 schema 均隔离。

配置复核发现 TEST_MODE 未完全覆盖默认 JWT 文件读取分支。最终两张只读探针显式设置合成 JWT，并给 `_auto_jwt_secret` / `_load_env_file` 加抛错哨兵后重跑通过；早期未加哨兵的探针可能触发默认 JWT 读取，不能当作密钥隔离证明，没有密钥值输出。两侧最终全量命令额外带相同 `JWT_SECRET=offline-r2-synthetic-jwt YXDP2_TEST_MODE=1 PYTHONPATH=<guard>:<各自backend>`。临时 sitecustomize 只将真实账户下的 JWT 默认读取改为合成值，测试显式临时 HOME 的假密钥生成路径仍照常执行；不修改产品/测试文件、不删测试、不压掉断言。

临时 guard 首轮在 unittest 初始化前导入 app，落入虚拟环境主目录 editable 映射：该轮产生未找到新政策函数的 import error，全部判为无效，保留 `*-suite-delivery.log` 与对应差异。随后在 PYTHONPATH 明确加入各自 backend 目录，guard 再校验 `app.core.config.__file__` 与当前 backend 一致；有效最终日志首行分别证明干净 archive/backend 和本 worktree/backend。修正后的 c976 qualified 对照仍有 1 个额外错误：生产 reconciler 测试连接 PostgreSQL 时报 `Can't assign requested address`，未到业务断言；不是最终验收。最终更新至 88ee 后顺序重跑，验收只用 `*-652-suite.log` 和 `ppi-clinical-policy-r2-comparison-652.json`，不能把名称叫 delivery 的无效轮当交付证明。

第一次基线尝试遇到磁盘空间/连接资源耗尽而中断，没有作为基线。空间恢复后完整重跑，使用完整重跑结果对照。没有清理其他任务、主目录、用户文件或数据库。前端没有改动，tsc 为 N/A。

## 风险与 Now / Later / Not needed

- **Now（本次）**：纠正清单推理、另有确定指征豁免；第三条宿主事实与版本化疗程导航；实际清单/条款交付证明；run 5 汇总；定向及全量 main 差异验收；保留所有证据门。
- **Later**：获授权后新导入、预览/发布并验证真实模型的逐条件 reason、unknown 分类和各维度召回/耗时。这是未执行的临床/运行验证，不冒充本轮通过。固定 v2 内容修改改变编译哈希，不能把旧版本 proof 用于新资产。
- **Not needed**：新平台规则引擎、第二 judge、模型切换、重建 KB、DB 数据修复、全局预算重构、增加“注明理由”字段或修改患者输入。

风险：术语表不是完整疾病分类器，也不是指征清单；host 只约束确定性事实，模型仍负责临床适用性、例外及措辞。原文已存在/一次合成实际交付不等于每次真实检索成功；失召回继续逐处方报告缺段。固定候选排序不能覆盖未来 KB 内容漂移或复杂冲突，仍依赖现行 receipt/交付/事实门和药师终审。

验证中
