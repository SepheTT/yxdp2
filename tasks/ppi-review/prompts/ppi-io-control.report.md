# PPI 输入/输出控制改造报告（2026-10-05，方向调整 r2）

## 目标、因果链与验收边界
目标：保留13个检查维度，取消模型事实编号作为任何判定门槛；只用本处方已交付指南原文和宿主确定性事实/规则约束结论。宿主直接附诊断、完整药品行、年龄、供药天数；单维度问题不扩散。
起始分支 `fix/ppi-io-control`，HEAD `e58d2e28be4ecc477d560d237799246de14e3831`。先检查 status/diff 与 `.codex-out-r1/`，接续原来的 v3 内容、IO 模块及 replay 脚本。上一轮以“补齐绑定”为主，新要求使其不再必要，本轮改为 v3 独立宿主出口；v1/v2 原校验路径不变，便于冻结历史对照。
已验证因果链：保存模型判断 → 老宿主绑定/逐字引用校验 → 单维度需人工 → 汇总需人工。run 6 的 duration 55张有 `duration_diagnosis_fact_binding_missing`，其中51张仅此一个gap；它不是供药计算错误，也不是指南缺失。
完成条件：新提示/Schema不要求事实编号；全部绑定gap退出v3；不合理只能使用本次本处方宿主绑定交付原文；宿主确定性结论不能被模型放行；两组保存响应可重放并给出全部计数/序号；本分支全量0 failures/0 errors；专用测试库及pycache清理。没有真实模型调用、生产导入/预览/发布、提交、推送或合并。

## 现有能力、接线与授权
已读 `00_READ_FIRST_FOR_CODER_CLAUDE.md`、架构规范及 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`/能力来源索引。用户本轮已经明确授权在现有固定PPI工作流内实现上述输入/输出调整，未新建平台主轨，不重复询问相同授权。
现场复用：`ppi_review_workflow.fixed_definition/definition_content_version` 的固定 `general_workflow_v2`，`general_workflow_v2_executors.exec_knowledge_retrieval/exec_llm/exec_table_review_result`，`table_review_result_contract.bind_guideline_delivery` 的当前run/item/registry/允许文档/规范源身份门，既有 `clinical_policy_facts`/`duration_policy_facts` 和药品/诊断词典。资产来自 run 6/run 5 的冻结输入、结果、attempt/model_response及交付记录，并只读核对冻结文档/parse对应的KB chunks。扩展的是原v3 IO出口和内容，不创建另一套平台、runtime、证据协议、服务或模型路由。

## 实现与为什么
1. `content.v3.json`、固定模板、宿主动态提示及v3 model Schema取消fact_refs要求。v3模型输入不再含[F编号]、cell_refs、supply input_refs。结果每个维度均附宿主 `host_facts`；兼容现有结果结构的 `fact_refs` 也全由宿主事实生成，完全不看模型选择。模型原始响应仍在既有attempt审计中。
2. `validate_table_review_result` 在新内容版本直接进入 `ppi_io_control.validate_io_result`，不经过旧的绑定/覆盖校验。逐一退出v3的gap：`fact_claim_invalid`、`fact_not_in_prescription`（旧编号/quote检查）、`fact_binding_missing`、`dimension_fact_binding_missing`、`age_fact_binding_missing`、`same_prescription_drug_facts_not_bound`、`diagnosis_fact_binding_missing`、`policy_partner_drug_facts_not_bound`、`supply_days_inputs_not_bound`、`duration_diagnosis_fact_binding_missing`、`medication_membership_or_coverage_invalid`、`same_prescription_drugs_not_covered`。它们保留在冻结v1/v2实现中；不会被新v3执行。
3. 防编造由 `explicit_fact_conflicts` 核对明确肯定句：本处方/本方/患者的“开具、使用、合用、联用、确诊、诊断为、患有、合并”等断言，对照宿主药品类别、药品master/别名、确定的诊断词表及本方诊断列表。药名用最长词匹配和英文词边界；诊断仅使用既有词典明确别名，具体溃疡类型优先于上位概念，不能因同属溃疡而混同。只对reason/recommendation的明确存在断言作比对，指南quote和fact_refs不是处方存在断言。条件句、建议、否定、可疑/疑似、指南介绍及单纯提及不触发。只有不存在的已知药物/诊断触发 `asserted_drug_absent_from_prescription` / `asserted_diagnosis_absent_from_prescription`，仅影响本维度。未知名字或未覆盖句式不会语义猜测；这是检测边界，不声称通用自然语言事实验证。
4. 硬规则一：不合理必须有宿主核实的本次本处方交付原文与出处。NFKC全半角统一，去空白/换行/Unicode标点；允许规范化子串。非完整子串必须有连续公共片段至少24个规范化字符且覆盖quote至少80%。24字避免只凭药名/病名/短标题匹配，80%限制把主体未交付内容拼入引用；两项是匹配近似度，不是输出长度限制。成功后附真正交付的原文片段、文档名、文档ID及页码，不保留未交付尾部。引用字段多余、source_ref空白/缺失/写错可用唯一的本方交付quote匹配修复；多个候选无法唯一确定则忽略。额外错误引用不破坏已有有效引用；合理也不会因附了无效引用而降级。仅不合理最终无有效basis时降 `需人工/依据未核实`。
5. 硬规则二：宿主供药计算、急慢性/是否超限、PCI与抗血小板、不确定诊断排除以宿主为准。宿主已确定“不合理”的indication/duration草案直接替换模型结论并从本方交付段落附清单/限量原文，`model_host_conflict/model_verdict/model_fact_conflicts/model_policy_conflicts`记录冲突；不采纳冲突的模型理由。对明确供药天数、急慢性、不确定诊断被称“确诊”的文字冲突，也用宿主事实说明替换并留审计。宿主不适用维度由实际年龄、途径、完整药品表补齐；若模型明确编造存在事实，该维度记录冲突并转人工。
6. 正常检索未交付第十九条且宿主急性超限时，通过既有授权/文档范围网关对指定《处方管理办法》执行一次“第十九条”确定性literal find，附到同一次prompt并绑定delivery。原文不存在/ACL不可用则不伪造，duration需人工。此路径有合成接线/授权测试；本次离线重放未追加新检索段落，不能把当前查到原文当旧运行已交付证据。
7. 可修复枚举、冗余字段、缺失可选字段、reason/recommendation非字符串、无效conflict/assessability及错误medication_ids只修复/忽略，不作为降级gap。reason为空不降级，超过2000字符只截断并标注。合法JSON但checks缺失/容器错误或checks_json不可解析时，按空模型检查集继续宿主草案与不适用补齐；未获得判断的维度保留未检查/需人工。真正无法解析外层JSON仍无可用响应，不能伪造结论。同判定重复项合并引用；互相矛盾的临床判定不按顺序选一个，隔离为该维度尚无确定判断。模型自己明确判需人工会保留，记 `model_manual_assessment`，这不是格式降级。
8. 汇总已核实，无需另改：任一可靠不合理（带有效basis）⇒整张不合理；否则任一需人工/未检查⇒整张需人工；其余全部合理⇒合理。v3先把可选assessment/conflict标记规整，使旧汇总器不会把这些格式/注解额外当否决票。
9. 急慢性词表已覆盖授权的GERD/胃食管反流病/反流性食管炎、消化性/胃/十二指肠溃疡、慢性胃炎、Barrett、Hp根除及抗栓预防；急性包括急性胃炎/胃肠炎、腹痛、消化不良和上感护胃。仅按eligible诊断及真实抗栓药上下文，不因高血压/糖尿病把PPI疗程变慢性。run 6 保存classification unknown27、acute9、chronic23、mixed1；新版unknown26、acute9、chronic24、mixed1。不为了降低unknown计数把无关共病硬归入PPI慢性指征。

## run 6 改造前所有维度降级分布
以下是处方-维度计数；同维度多个原因可同时计数。模型原来自主需人工且宿主没有gap单独列出，不与宿主降级混为一谈。所有输出仅计数、序号、宿主代码，不包含诊断、药品或患者原文。

|维度|原需人工|原因计数|
|---|---:|---|
|indication|41|model_manual_without_host_gap×18；basis_not_delivered_this_item×23；依据未核实×1|
|gastroprotection|4|basis_not_delivered_this_item×4|
|drug_choice|8|basis_not_delivered_this_item×7；model_manual_without_host_gap×1|
|dose|5|basis_not_delivered_this_item×3；model_manual_without_host_gap×2|
|frequency|3|basis_not_delivered_this_item×3|
|route|0|—|
|duration|57|duration_diagnosis_fact_binding_missing×55；duration_limit_basis_not_verified×2；依据未核实×2；basis_not_delivered_this_item×3；model_reported_substantive_gap×1|
|diluent_admin|0|—|
|duplicate|0|—|
|ddi_clopidogrel|1|basis_not_delivered_this_item×1|
|ddi_other|4|basis_not_delivered_this_item×4|
|pediatric_special|1|model_manual_without_host_gap×1|
|conditional_indication|27|model_manual_without_host_gap×18；basis_not_delivered_this_item×6；fact_binding_missing×2；依据未核实×1|

归类：绑定/覆盖属于格式控制（run 6：duration绑定55、conditional_indication事实绑定2；duration单一绑定原因51）。`basis_not_delivered_this_item` 不能全部算实质问题：它混合了标点/全半角/空白/原文略写与真实未交付；逐引用重放分解为 insufficient_delivered_overlap×59；common_fragment×2；normalized×10。这些是引用条目计数，不是处方计数。不合理缺有效交付原文才是本轮硬性证据问题；供药不能计算是数据缺口；模型自己判断需人工是判断缺口，不能凭删校验改为合理。

## 两次冻结响应重放
生产库连接设 `default_transaction_read_only=on`，只读取，不调用模型、不写患者文件、不重取指南。历史未引用delivery缺少receipt元信息时，只在原冻结doc/parse内寻找唯一完全相同文本，并在内存恢复规范源身份；没有唯一身份的不参与。run 6旧规则重放与保存结果60/60一致；run 5为59/59一致。run 5第32张技术失败，attempt没有model_response，不能重放，也不猜补标签。

|运行|完整响应|改造前：合理/不合理/需人工|改造后：合理/不合理/需人工|其他|与暂定标签一致（前→后）|
|---|---:|---|---|---|---|
|run 6|60|1/3/56|17/10/33|无|15→26（60张总表；run5可比59张）|
|run 5|59|1/0/58|3/9/47|序号32无响应，前技术失败，后无法重放|12→19（60张总表；run5可比59张）|

run 6 改造前一致数 15，序号：1、2、3、14、15、18、19、21、35、36、42、44、47、49、53。
run 6 改造后一致数 26，序号：1、6、8、9、12、14、15、16、18、19、25、28、30、33、36、37、42、45、47、51、53、54、55、56、57、58。

run 5 改造前一致数 12，序号：1、2、3、7、15、18、19、21、35、44、47、49。
run 5 改造后一致数 19，序号：1、6、7、14、15、18、19、21、28、35、36、37、44、45、47、49、51、55、58。

标签仅为 `~/.yxdp2/ppi-gold/claude-provisional-v2.json` 的暂定参照。没有据此反向修改规则或猜补诊断。两组宿主整张结论及全部维度代码的机器报告见 `.codex-out/ppi-io/replay-run6-r2.json` / `replay-run5-r2.json`。

### run 6 改造后每个维度原因分布

|维度|需人工：前→后|改造后原因计数|
|---|---:|---|
|indication|41→34|model_manual_assessment×33；asserted_drug_absent_from_prescription×4；asserted_diagnosis_absent_from_prescription×1；依据未核实×1|
|gastroprotection|4→1|model_manual_assessment×1|
|drug_choice|8→2|asserted_diagnosis_absent_from_prescription×1；model_manual_assessment×1|
|dose|5→3|model_manual_assessment×3|
|frequency|3→1|model_manual_assessment×1|
|route|0→1|asserted_diagnosis_absent_from_prescription×1|
|duration|57→28|model_manual_assessment×28|
|diluent_admin|0→0|—|
|duplicate|0→0|—|
|ddi_clopidogrel|1→0|—|
|ddi_other|4→0|—|
|pediatric_special|1→1|model_manual_assessment×1|
|conditional_indication|27→25|model_manual_assessment×23；依据未核实×1；asserted_drug_absent_from_prescription×1|

### run 5 改造后每个维度原因分布

|维度|需人工：前→后|改造后原因计数|
|---|---:|---|
|indication|37→29|model_manual_assessment×29；asserted_drug_absent_from_prescription×6；asserted_diagnosis_absent_from_prescription×1|
|gastroprotection|4→0|—|
|drug_choice|9→5|model_manual_assessment×5；asserted_drug_absent_from_prescription×1|
|dose|5→5|model_manual_assessment×4；依据未核实×1|
|frequency|3→3|model_manual_assessment×3|
|route|1→1|model_manual_assessment×1|
|duration|47→39|model_manual_assessment×39；asserted_drug_absent_from_prescription×1；asserted_diagnosis_absent_from_prescription×1|
|diluent_admin|0→0|—|
|duplicate|0→0|—|
|ddi_clopidogrel|3→2|model_manual_assessment×2|
|ddi_other|5→0|—|
|pediatric_special|1→1|model_manual_assessment×1|
|conditional_indication|34→37|model_manual_assessment×31；asserted_diagnosis_absent_from_prescription×4；asserted_drug_absent_from_prescription×9|

原因数可以超过需人工张数：同维度的模型主动人工判断与不存在事实断言可同时存在。宿主确定性草案取代模型后，被丢弃模型的冲突只留审计，不额外否决可靠宿主结论。

### 每张处方结论（仅序号）

|序号|run6 前→后|run5 前→后|
|---:|---|---|
|1|需人工→需人工|需人工→需人工|
|2|需人工→不合理|需人工→不合理|
|3|需人工→不合理|需人工→不合理|
|4|需人工→需人工|需人工→需人工|
|5|需人工→需人工|需人工→需人工|
|6|需人工→不合理|需人工→不合理|
|7|需人工→需人工|合理→合理|
|8|需人工→合理|需人工→需人工|
|9|需人工→合理|需人工→需人工|
|10|需人工→需人工|需人工→需人工|
|11|需人工→需人工|需人工→需人工|
|12|需人工→合理|需人工→需人工|
|13|需人工→需人工|需人工→需人工|
|14|不合理→不合理|需人工→不合理|
|15|需人工→需人工|需人工→需人工|
|16|需人工→合理|需人工→需人工|
|17|需人工→需人工|需人工→需人工|
|18|需人工→需人工|需人工→需人工|
|19|需人工→需人工|需人工→需人工|
|20|需人工→需人工|需人工→需人工|
|21|需人工→合理|需人工→需人工|
|22|需人工→需人工|需人工→需人工|
|23|需人工→需人工|需人工→需人工|
|24|需人工→需人工|需人工→需人工|
|25|需人工→合理|需人工→需人工|
|26|需人工→需人工|需人工→需人工|
|27|需人工→需人工|需人工→需人工|
|28|需人工→不合理|需人工→不合理|
|29|需人工→需人工|需人工→需人工|
|30|需人工→合理|需人工→需人工|
|31|需人工→需人工|需人工→需人工|
|32|需人工→需人工|技术失败→无响应无法重放|
|33|需人工→合理|需人工→需人工|
|34|需人工→需人工|需人工→需人工|
|35|需人工→合理|需人工→需人工|
|36|不合理→不合理|需人工→不合理|
|37|需人工→不合理|需人工→不合理|
|38|需人工→需人工|需人工→需人工|
|39|需人工→需人工|需人工→需人工|
|40|需人工→需人工|需人工→需人工|
|41|需人工→需人工|需人工→需人工|
|42|不合理→不合理|需人工→需人工|
|43|需人工→需人工|需人工→需人工|
|44|需人工→合理|需人工→需人工|
|45|需人工→不合理|需人工→不合理|
|46|需人工→需人工|需人工→需人工|
|47|需人工→需人工|需人工→需人工|
|48|需人工→需人工|需人工→需人工|
|49|需人工→合理|需人工→需人工|
|50|需人工→需人工|需人工→需人工|
|51|需人工→合理|需人工→合理|
|52|需人工→需人工|需人工→需人工|
|53|合理→合理|需人工→需人工|
|54|需人工→合理|需人工→需人工|
|55|需人工→合理|需人工→合理|
|56|需人工→合理|需人工→需人工|
|57|需人工→合理|需人工→需人工|
|58|需人工→不合理|需人工→不合理|
|59|需人工→需人工|需人工→需人工|
|60|需人工→需人工|需人工→需人工|

## 验证与清理
最终集中回归169项通过（0失败/0错误），包含13维度完整性、错误/缺失/多余事实编号不降级、宿主全量事实展示、明确存在断言与否定/建议边界、药物和诊断别名、多个诊断不互相掩盖、引用规范化/公共片段/错格式修复、跨run/item交付拒绝、宿主规则冲突、missing/无效checks容器的逐维度隔离、历史v1/v2不变、导入v3和第十九条fallback接线/权限。日志：`.codex-out/ppi-io/focused-r2.log`。
全量已实际运行12202项，耗时374.637秒，结果 **4 failures / 13 errors / 114 skips**，尚未达到0失败验收。日志 `.codex-out/ppi-io/full-r2-complete.log`。失败分组：assistant_eval输出必须在所有Git仓库外（10 errors）、storage外部路径/独立image仓库根的假设被worktree内TMPDIR破坏（2 errors + 1 failure）、医保模板上传输入/旧链被仓库内路径识别影响（3 failures）、医院词表CLI输出必须在仓库外（1 error）。这些测试不在本轮PPI修改范围内；不修改其生产安全保护，不跳过失败项。
已核对上一轮`.codex-out-r1/ppi-io/full.log`的0失败日志：实际临时文件在`/tmp/tmp...`，并非本worktree`.codex-out/`。本轮严格把TMPDIR放worktree内后，触发上述路径假设冲突。用户需要决定是否允许本轮测试专用系统临时目录例外（仅合成数据，完成后删除），才可重新进行可信的全量0失败验证。114 skips是已有退役合同、缺失本地真实fixture或显式集成opt-in条件；本轮没有为变绿新加skip。
全量从本worktree的 `backend/` 运行，虚拟环境仅复用主目录Python可执行文件，测试导入本分支代码。专用库 `ppi_io_r2_20261005_test`，独立Redis/网络隔离由已有test_env管理；临时文件与PYTHONPYCACHEPREFIX均在本worktree `.codex-out/`。`ALLOW_UNSAFE_REPO_STORAGE=true` 仅供可删除的合成测试storage，避免违反本任务临时文件位置约束，不用于生产。没有前端改动，tsc不适用。
```bash
cd backend
ALLOW_UNSAFE_REPO_STORAGE=true \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_io_r2_20261005_test \
TMPDIR="$PWD/../.codex-out/tmp" \
JWT_SECRET=offline-ppi-io-synthetic \
TEST_ISOLATION_REPORT_DIR="$PWD/../.codex-out/ppi-io/full-isolation-r2-complete" \
PYTHONPYCACHEPREFIX="$PWD/../.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```
清理已完成：本轮专用库 `ppi_io_r2_20261005_test` 及上一轮本任务遗留库 `ppi_io_control_20261005_test` 均在确认0活动连接后删除；`.codex-out/pycache` 已删除。代码hash复核无漂移，`git diff --check` 通过；日志与无患者内容的重放计数保留。

## 新版本与 Claude 操作步骤
内容文件 `backend/app/data/ppi_review/content.v3.json`；内容选择器 `v3`；IO审计版本 `ppi-io-control/v3-r2`；机构口径版本 `ppi-io-control/2026-10-05-v3-r2`；内容修订 `v3-r2-no-fact-binding`；导入版本标签 `ppi-io-control-20261005-r2`；默认新skill_code `ppi_review_io_control_20261005_r2`。13维度清单仍为 `ppi-checklist/v2`，这是清单版本而非IO版本。新导入定义的执行hash才选择本出口；旧v1/v2不自动切换。
以下由Claude执行，本次未执行：
1. 将已审阅代码/内容应用到负责运行的环境，并按既有方式让backend/worker加载新代码；不要通过修改旧冻结definition假装升级。准备有访问权的admin user_id及与旧PPI相同的全部指南doc_id（含《处方管理办法》）。
2. 从运行环境对应代码目录显式导入新私有草稿，文档id逐个传入；同skill_code已存在则另选新code，不覆盖旧资产：
```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/import_ppi_review_workflow.py \
  --admin-user-id <admin-user-id> \
  --skill-code ppi_review_io_control_20261005_r2 \
  --doc-id <guideline-doc-id-1> --doc-id <guideline-doc-id-2>
```
3. 保存返回的skill_id、skill_version_id和editor_url，确认标签r2、content_version=v3、13维度、模型输入/Schema无事实编号要求。去返回的Skill Studio flow编辑器，上传原始处方表并确认mapping；执行保存版本的完整预览（现有 `POST /api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream`，inputs=file/mapping与input_files），生成此版本的完整workflow proof。列映射预览不等于完整运行proof，`table-review/preview`也不能替代它。
4. 在预览结果核对宿主供药/分类、PCI与抗血小板、不确定诊断排除、确定性草案冲突审计、每个负向结论的文档/页/实际交付原文。第十九条若走fallback应看到delivery而非仅检索命中。确认后在UI发布或 `POST /api/v1/skills/{skill_id}/publish` 传 `version_id`；发布仍走已有workflow proof gate，不绕过。
5. 通过返回的run_url_after_publish打开新版本，先inspect/确认列映射及material_hash，再以明确skill_version_id走 `/api/v1/skill-runs/table-review/start` 真实运行。summary/export仍用现有处方与结论并列展示。单独统计真实新响应的一致数，不能把本文旧响应重放效果当新模型输出质量或实际时延改善。

## 风险与 Now / Later / Not needed
- Now：13维度、宿主事实直附、仅两条硬性约束、保存响应重放及集中回归已完成；全量0失败仍待解决临时目录约束冲突。
- Later：Claude负责新版本导入、完整预览、发布和真实运行，验证减轻输出负担后模型是否少主动人工；暂定标签的临床复核。检测词典之外的新名词/句式，如出现真实误判再扩展明确别名/肯定句规则。
- Not needed：单元格编号义务、自动补齐“必须绑定”再校验、按理由长度/多余字段/附带坏引用否决结果、重试整张处方、全局模型/部署策略调整、新runtime或通用事实语义评判服务。
- 限制：run5序号32没有保存响应，只能报告无法重放；剩余unknown不是全部应补成慢性。model_manual_assessment保留的是原模型主动需人工，不是新版宿主自动降级。离线重放证明宿主控制效果，不能替代真实新提示调用的临床质量验证。

BLOCKED（全量0失败尚未达成；缺少允许合成测试使用仓库外专用临时目录的决策，或其他可满足两项冲突约束的方案）
