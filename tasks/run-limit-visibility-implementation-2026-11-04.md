# 阶段 2 实施记录：第 14 批（当前）

用户按safe_merge同一选择逻辑回传：相关单测530文件、8428项，除main同样失败的explicit_reference_scope外，只余本分支新增的CompletionQueryPG.test_question_count_gap_matches_current_and_saved_views_without_hiding_real_gaps失败。本批只修这一完成投影问题，保留前批全部未提交改动，不操作git历史。

## 根因及修复

1. **原失败fixture先暴露Python漏读，断言正确。** `runtime_limit_visibility.py:289` 原本只接收visibility_version=1的保存摘要；fixture没有版本字段，但其time_cap确为宿主规范命中（enforced=true、effect=incomplete）。`test_run_completion_sql.py`先断言for_saved_run再执行SQL，因此原例会先在Python得到coverage_unknown；并非应把期望改成unknown。现在缺省版本按v1兼容读取，仍逐条检查字典、已知规范码及布尔enforced，不以缓存complete抹掉命中。新写摘要继续写visibility_version=1。
2. **SQL另有真实优先级缺陷。** `run_completion_sql.py:113–118` 原来先返回保存的result_completion，再检查incomplete命中。在question仅计数缺口的原fixture里，既有count-gap分支会跳过缓存；但question已交齐或非question已交齐时，缓存complete能盖过真实命中。现在实际enforced/incomplete命中先于缓存摘要，统一保证两种模式都不能显示complete。organize阶段仍单列整理未完成，shadow及continued不冒充执行未完成，进行中运行仍显示processing。

原expected=incomplete断言及0459历史fixture**不改**。PG同fixture矩阵扩至31个场景，逐项断言Python状态、SQL状态、两者相等、原报告/trace未改写；覆盖缺省/v1版本、question少交付/question已交齐/非question已交齐、真实命中及shadow/continued/organize对照。另加Python16个子场景，固定真实命中时can_claim_clear=false，防止仅靠SQL修复掩盖详情问题。question只有计数缺口仍为coverage_unknown，不修改analysis_completion；模型明确自报缺口及0459仍为incomplete。

## 验证及边界

本地4个修改的Python文件py_compile及git diff --check通过；没有在本会话运行后端unittest、PG或真实服务。两个受影响模块已在offline_manifest.json中，无需新增登记。**NOT READY（待两个受影响模块、随后用户同一相关全集与离线全集回传）**。受保护文件本批新增改动0，累计仍为source_qa_service +3、source_qa_contract +1，其余5文件0；没有前端、模型、预算B或既定Later范围变化。

用户可从本工作区backend目录代跑（继续用现有test_env独立测试库隔离，不需回传连接串）：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis/backend
env TEST_PG_DSN='<本机独立_*_test连接串>' PYTHONPATH="$PWD" \
  PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  tests.unit.test_run_completion_sql \
  tests.unit.test_runtime_limit_visibility -v
```

---

# 阶段 2 实施记录：第 13 批（历史）

用户回传：平台离线验收4223全过；safe_merge相关单测全集的日志为 `/Users/ryan/.yxdp2/ops/safe-merge-yxdp2-wt-limitvis-related.log`。本会话读取该日志确认：上一轮相关全集执行8421项，失败11、跳过35；其中10项为本分支新增回归，另1项chat_reference_retrieval的explicit_reference_scope在main也失败，按用户边界不修改、不从全集中排除。开始时实际HEAD已为协调方的 `d9938d1b5`（含前两批修复），工作树干净；本会话没有操作git历史、暂存、提交、合并或远程。

## 十项根因与修复

|失败项（省略test_前缀）|根因（当前文件:行）|修复及原断言|
|---|---|---|
|deep_agent_runtime / constrained_html_blocks_skill_reads_after_bootstrap|sandbox_backend_adapter.py:149，文件窗口为取EOF把底层max_chars改成limit+1，12000变12001|底层严格按请求大小读；原HTML读取/禁止后续skill读取/写入断言全部不改|
|deep_agent_runtime / protocol_errors_reset_after_valid_tool_round|同上；三个有效读取回合都被额外加1|同一生产修复；原调用大小、错误次数及复位断言不改|
|deep_agent_runtime / read_file_supports_offset_and_max_chars|同上；请求4字、offset3实际传5字|恢复精确4字/offset3；原read_calls断言不改|
|deep_agent_runtime / truncates_tool_call_batch_to_remaining_budget|同上；仅允许的一次读取从12000变12001|恢复大小合同；原批内只执行1个调用及历史协议断言不改|
|record_findings_self_stop / question_mode_does_not_depend_on_findings_tool|material_blocks/skill_input.py:1683–1687调用completion_blockers；后者把question的少交付也当完成阻断|check_result_completion.py:181区分计数说明与明确缺口；findings关闭也不因未读默认项改analysis_completion。原completed断言不改|
|record_findings_self_stop / question_without_findings_normal_report_completes|同上，错误门禁独立于有无findings|原completed及无coverage_incomplete断言不改|
|record_findings_self_stop / recorded_findings_count_unread_objects_instead_of_owing_them|同上，把预先整理但按问题未读取的对象变成欠交项|原completed、未读计数和中文按问题读取说明断言不改|
|record_findings_self_stop / unread_default_field_scope_does_not_make_scoped_run_partial|同上，未读默认字段与真实未查完要求未区分|原findings开启/关闭两条completed断言不改|
|record_findings_self_stop / argument_errors_name_field_length_and_limit_without_trace_values|本分支新增record_loop_budget.limit_sources包含合法source/origin=unknown，旧测试以同一个unknown非法status在整trace作禁止词，误报合法来源元数据|仅把非法status测试值换成独有哨兵unknown_record_finding_status_synthetic；保留整trace不含该值、原错误返回含该值的保证，并新增status/enum错误字段断言。不删除合法unknown来源，不弱化参数隐私|
|table_review_summary_view / list_carries_headers_only|table_review_service.py:102原先把runtime_limits_error放进固定HEADER_FIELDS，item.get无条件产生None键|只在实际有诊断时附加，成功/None时不加键；原精确字典断言不改，并补真实诊断透传反例|

文件窗口的EOF事实仍保留：Docker/Nsjail在原本已经读取全文的同一次操作中记录字符总数，窗口层依据匹配path/offset/max_chars的回执计算has_more/EOF，不额外读1字或另发命令。旧适配器没有回执时，正好满窗返回has_more/eof=null和候选next_offset，不猜全文；短窗才可确认EOF。新增真实Nsjail文件读取、Docker脚本回执、旧适配器精确大小的边界测试；原4个TestToolRuntimeRunner方法和其FakeSession都未修改。

## question口径与0459能同时成立

**可以同时成立，没有业务规则冲突；之前把两种负证据合并是实现错误。**

- question_scoped（包括无逐项清单的question模式）：只少交付、未读默认字段、没有调用findings工具，不使analysis_completion变partial/not_completed。已保存的全部/必需计数仍保留，读投影可为coverage_unknown，明确未证明其余预先整理条目属于当前问题；不虚构限额命中或欠交任务。
- 模型明确自报结构化coverage_incomplete、真实预算/执行中断等仍可使question未完成。0459保存的model-origin缺口仍独立阻断，0/12也继续展示；三条历史fixture的状态、60次实际值/unknown来源、中文一句话断言未改。
- 非question模式的交付缺口维持incomplete。schema/checker/decision不能靠question字段绕过自身合同。
- 同步SQL分页前筛选与只读详情：question仅计数缺口为unknown；旧保存摘要不能把它钉死为complete/incomplete，实际规范化incomplete hit及模型缺口仍优先。新增SQL/Python同fixture校验正常、旧摘要三种状态、真实time hit、模型自述缺口及非question对照。
- 同步病历批量行：coverage_unknown只说明覆盖范围，不把question的原success/completed改成not_completed；真正incomplete仍触发原未完成/重试语义。新增真实RecordSkillInput.finish与批量投影正反例，验证原报告不被读投影改写。

## 本批调整的测试预期及理由

1. 原10项里只有隐私用例换非法参数哨兵（见表），其余原断言保留。
2. 此前本分支错误地将test_record_skill_input中3条main的completed断言改成partial，不符合question口径；本批恢复main保证，同时保留未读/缺失字段/禁止凭空计算的审计断言，新增读投影预期改为coverage_unknown。
3. 本分支新增的BoundInput详情请求用例，仅有question必需计数缺口也不应partial；改为analysis完成+只读coverage_unknown。全部expected/pending、required_*、对象身份与去重断言不变。
4. 自加required-subset、QA全文试放未知回退的“仅question少交付”预期改为coverage_unknown；同时保留模型明确缺口、非question少交付、实际终止上限和全文回退目标0交付的incomplete正例。这落实本批用户明确口径，不放松实际缺口证明。

## 验证范围、证据及边界

**本批验收范围必须是协调方现有safe_merge选择器重算的相关单测全集（工作区相对origin/main的改动模块grep）＋完整run_platform_acceptance.sh，不以十项、9模块或手写小选集替代。** 相关全集里的main已知失败单列归因，保留执行；35个历史跳过也不能算通过。当前没有该选择器的可调用脚本路径，本会话不另造一个近似选择器冒称相同范围；协调方按现有原逻辑代跑。

离线manifest补入完整record_findings_self_stop、table_review_summary_view模块及4个deep_agent_runtime精确方法；已有分组和新增反例继续保留，runner按测试ID去重。前一轮4223通过仅证明本批修改前离线范围，不作为本批已通过的证据。

本地只做静态检查：13个受影响Python文件py_compile、offline_manifest JSON/目标存在校验和git diff --check通过。没有在本会话运行后端unittest、连接PG、读业务库、调用模型或跑真实服务。**NOT READY（待上述两个全集回传）**。受保护文件本批新增改动0，累计仍为source_qa_service +3、source_qa_contract +1，其余5文件0。没有前端代码、预算B、模型政策、服务启动或既定Later能力变化。

完整离线验收仍按用户safe_merge的独立测试库及主仓依赖执行（占位符替换为已有本机独立测试库值，不需回传连接串）：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis
env TEST_PG_DSN='<本机独立_*_test连接串>' \
  PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
  bash scripts/acceptance/run_platform_acceptance.sh
```

---

# 阶段 2 实施记录：第 12 批（历史）

用户回传第11批外跑：受影响9模块179 OK；完整平台离线验收4223项，原4项已通过，剩余1项失败为本分支新增的BoundInputTests.test_real_constructor_records_detailed_requests_but_keeps_catalogue_navigation_separate。HEAD仍b697cfa05，保留此前全部未提交改动；本批不提交、不合并、不重启、不访问远程或读取环境文件/凭据。

**根因仅为测试旧口径未同步，没有新的生产不一致。** BoundDocumentInput.__init__真实冻结1个用药导航对象；随后returned的detail=False目录又枚举1个操作对象，因此共2个枚举对象。returned已复用共享目录观察器，finish复用父类已修复的全部枚举计数及独立required_*计数。原断言expected_count=0及detail=True后expected/pending=(1,1)，都仍把旧字段误当必需子集。

只修test_bound_document_delivery.py中的该条测试，保留真实构造及原“明确请求详细对象才进入必需范围、详细重请求不重复枚举”的性质，并加强三个阶段断言：

- 目录导航：全部expected/pending=(2,2)、objects长度2；required expected/delivered/pending=(0,0,0)，两对象required_delivery均为false。
- 显式请求操作详情：全部expected/pending仍为(2,2)；required计数=(1,0,1)，且唯一必需对象就是该操作对象；原analysis_completion不得completed的断言不变。
- 再显式请求原用药详情：全部expected仍2、required expected/pending=(2,2)、objects仍只有2个，原用药对象去重断言不变。

新断言检查的是原先同一条隔离性质，额外证明业务分母没有缩窄、原枚举对象没有丢失或重复。没有修改生产代码、受保护文件、离线清单或0459反例。该模块原本已在平台离线清单，无需重复登记。105路径清单未变。

本批单个测试文件py_compile及git diff --check通过；没有在本会话执行后端/PG测试。**NOT READY（待该受影响模块回归）**；此前明确Later边界不变。用户可只代跑：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis/backend
env TEST_PG_DSN='<本机独立_*_test连接串>' PYTHONPATH="$PWD" \
  PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  tests.unit.test_bound_document_delivery -v
```

---

# 阶段 2 实施记录：第 11 批（历史）

本批只闭环平台离线验收的4项失败。开始时工作树干净，HEAD为协调方已形成的 `b697cfa05`，基线main为 `a22b634a7`；本会话没有提交、暂存、合并或访问远程。用户回传：平台离线验收执行4125项，4项失败；相同4项在main全部通过，协调方已复核。本批实现完成，**NOT READY（待受影响回归及完整平台离线验收）**，不把语法检查算成PG运行证据。

## 逐项根因、修复及断言纪律

1. **S3的48/194：生产回归，恢复业务事实。** `material_blocks/skill_input.py:1595–1601` 原先把coverage过滤成冻结声明及显式detail请求的子集，再用它填充原有expected/delivered/pending/objects；因此六块已枚举194对象只留下48个必需对象，改变了被其他报告复用的字段含义。现在原字段、objects和块计数仍覆盖全部已枚举对象，expected_complete恢复原完整枚举含义。另记 `required_expected_count / required_delivered_count / required_pending_count / required_expected_complete` 及每对象required_delivery标记，不修改任何旧字段的含义。

   `check_result_completion.py:118` 的只读required_material_coverage只在四个新字段完整、类型/计数关系有效时选择必需范围；Python完成投影、A的未读范围/文案与SQL分页前筛选共用该口径。没有新字段或字段损坏的历史记录仍按旧计数保守判断，三条历史fixture和模型自述coverage_incomplete不会被子集覆盖。新文案明确“本次必需”，避免把必需2条误说成全部枚举只有2条。模型缺口始终独立降级，不能被新计数清掉。

   原S3 `expected_count==194` 断言**不改**，加objects长度194及delivered+pending=194的校验。本分支先前写错的导航测试从“原expected/pending为0”改为“保留1或3个已枚举但未交付的导航对象、required计数为0”，原navigation-only completed保证保留；这恢复了旧业务事实，并增加必需范围独立校验，未放宽0459反例。补SQL/Python一致反例：纯导航、真实必需缺口、损坏的新字段、必需范围已交齐但模型仍自述未完成。

2. **分段3/4：已批准的行为变化，拆开两类停止证明。** `deep_agent_tool_runtime_service.py:4921` 已按方案第6节在两轮无已接受提交进度后停止；原场景首轮保存1行、后续只写“继续思考”，现在正确为1次进度+2次无进度=3次。旧len(calls)==4源于退场的固定四轮，不再是预算触顶证据。

   保留原场景并命名test_no_progress_preserves_submitted_rows_and_records_partial：严格断言3次、reason=submission_no_progress、已保存1行、partial、可继续的pending状态及持久化错误码。原test_call_cap_preserves_submitted_rows_and_records_partial名称改用于真实有限调用门禁场景：控制attempt cap为5（其中1次为原有收尾预留），每轮接受1个新行，严格断言调用4次、4行全部保留且引用已核对、reason=model_attempt_cap、partial、pending及数据库持久化行数/错误码。新保证同时覆盖无进度停止与真正触顶保存，不能靠无限思考或伪进度撑满轮数。既有第5/6次新行可继续的测试不改。

3. **输入触顶仍应提交：生产调用合同回归。** `deep_agent_tool_runtime_service.py:5840` 原来批内探测新增record_hit=False关键字，而现行test_items_gate_submit_finalize的准入拦截器保留原stop_reason(self,messages,tools,kwargs)四参数合同。静态调用链可确定会抛TypeError，进入运行时的interrupted_table异常兜底，保留了空报告却没有进入submit-only收尾，遂出现model_submitted_pairs=0。

4. **轮数触顶仍应提交：与第3项同根。** 同一批内新关键字让max_rounds反例也提前进入异常兜底，问题不是最后一轮额度真的不足。恢复四参数stop_reason调用；在ToolLoopBudget.probe_limits上下文里只抑制“探测即命中”的可选记录，不改变准入返回值、预留或硬预算，退出/异常/嵌套探测后恢复记录。实际停止仍走原仅提交收尾及原引用/封印门禁。

   第3/4项的test_items_gate_submit_finalize文件**零改动**；原“model_submitted_pairs=1、总3次调用、收尾trace、原文依据及verify_submission”断言全部保留。自己的探测单测新增旧签名拦截兼容、嵌套异常恢复及probe期间admit仍拒绝触顶请求，不能借探测放宽硬预算。

## 离线清单与本地检查

`scripts/acceptance/offline_manifest.json` 增加本分支5个新增测试模块：runtime_limit_visibility、runtime_limit_delivery_edges、runtime_limit_projection_safety、run_completion_sql、run_limit_visibility_local_smoke。后三个原失败模块原本已在清单中，没有移除或跳过任何旧验收。纯静态核对JSON合法、5个新模块均已登记且先导入test_env；完整105路径清单已更新。没有新增文件路径。

本批11个受影响Python文件用主仓venv解释器py_compile通过，git diff --check通过。当前工作树没有backend/.venv，不能把此前路径写成现可运行；后端与验收命令按用户safe_merge方式使用主仓解释器，并显式保证PYTHONPATH指向本工作区。未执行后端unittest、连接PG、读取环境文件/凭据、调用模型、重启服务或操作远程。受保护7文件本批新增差异为0；累计仍只有source_qa_service +3、source_qa_contract +1。

## 需要用户外跑

下面的TEST_PG_DSN占位符请替换为safe_merge所用的本机独立测试库值，不需回传连接串。所有测试继续使用test_env隔离；不读业务库、不绕过隔离。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis/backend
env TEST_PG_DSN='<本机独立_*_test连接串>' PYTHONPATH="$PWD" \
  PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  tests.unit.test_s3_record_budget_report \
  tests.unit.test_organize_section_cost_columns \
  tests.unit.test_items_gate_submit_finalize \
  tests.unit.test_record_skill_input \
  tests.unit.test_runtime_limit_visibility \
  tests.unit.test_run_completion_sql \
  tests.unit.test_check_result_completion \
  tests.unit.test_skill_tool_loop_budget \
  tests.unit.test_document_section_attempt_cap -v

cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis
env TEST_PG_DSN='<本机独立_*_test连接串>' \
  PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
  bash scripts/acceptance/run_platform_acceptance.sh
```

残余风险仅就本批：PG真实提交/存储、生成的SQL执行及离线全清单尚待外跑，不能宣称4项或完整验收已通过。本批未触及前端、模型、预算B公式、受保护接入或此前明确Later的能力，不要求再造真实业务试跑。

---

# 阶段 2 实施记录：第 10 批（历史）

基线HEAD `a22b634a7`，用户已rebase且无冲突。本批修改前的用户外跑证据：受影响7模块107 OK；group1共484项、1个ERROR（本批处理）；group2 276 OK；new 11模块168 OK；补充11模块163 OK；tsc 0错误。单独重跑该错误仍复现，因此不是并发问题。

## 根因及修复

**生产读路径丢失已保存元数据，测试字段位置正确。** 前端 `RunResultRenderer.tsx:68–70、108` 读取详情顶层 `detail.result_completion`。`trace_view_service.py:62` 的 `parse_general_run_trace_view` 按现有合同仅返回内层agent/workflow trace；`get_general_task` 原先没有把根级 `trace_json.runtime_limits.result_completion` 带入详情。随后router安全投影失败时，传入的detail已没有旧completion可兜底，导致顶层字段缺失。列表保留了SQL提取的根级摘要，所以列表正常、详情失败。

另有同根遮蔽问题：安全兜底原先用 `trace or trace_json`，非空内层trace会遮住仍在输入中的根级摘要。本批在自己的 `runtime_limit_visibility.py:88–120` 分别检查这两个容器，并提供仅提取旧值、不推导新完成状态的 `safe_saved_completion`。提取本身也在异常保护内，只记短码和异常类型。

`general_task_service.py:2860–2865` 在原始行变成详情时单独保留有效的已保存completion；`skill_run_router_service.py:751` 将该字段及runtime_limits_error透传到详情顶层。正常的新投影仍覆盖旧值，不能靠旧completed盖过0/12或模型自报缺口。保持原agent_trace形状，不额外查询/返回完整trace_json，不修改正文、封印或权限检查。

新增3条安全模块用例：根级摘要不被非空内层trace遮蔽（含JSON字符串/字典）；真实get_general_task构造链保留complete/incomplete/coverage_unknown三种状态（各覆盖空/非空agent trace）；保存元数据提取抛异常时仍返回原正文/status并保留安全错误标记。原PG失败用例不改变前端字段断言，扩展为空/非空agent trace两种布局，同时验证列表total、顶层completion、错误标记、详情正文与原trace保持。

## 检查、代跑与边界

本批5个受影响Python文件 `py_compile` 通过，`git diff --check` 通过。未运行后端unittest、连接PG或调用模型；以下后端结果仍待用户从仓库根外跑，沿用现有test_env隔离：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis
PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_run_completion_sql \
  backend.tests.unit.test_runtime_limit_projection_safety \
  backend.tests.unit.test_phase1_trace_view \
  backend.tests.unit.test_runtime_limit_visibility -v
```

受保护文件本批零改动，累计仍严格为source_qa_service +3、source_qa_contract +1，其余5文件零改动。没有新增路径、前端或试跑脚本改动，不需重跑真实验收。本批修复实现完成，**NOT READY（待上述受影响回归）**；此前明确Later和阶段2整体未闭环边界仍保持第8批记录。

累计tracked差异为84文件、+1877/−178（本批较回放后新增7行）；未跟踪18文件，完整102路径manifest未变。实施记录已更新，本会话未提交、合并、rebase、重启、访问远程、读取环境文件/凭据或访问ledgerbudget。

---

# 阶段 2 实施记录：第 9 批（历史）

基线HEAD `d93371b0d`。用户已回传该基线、本批修改前：group1 481 OK、group2 276 OK、new 147 OK、补充12模块170 OK、tsc 0错误、DOM全过；第8批的最后回归已闭环。本批目标只有一个：可选的限额/完成投影失败，不能阻断原执行、回答提交、结果保存或读取；错误只保留短码和异常类型，不带正文、异常消息或traceback。不提交、合并、重启、访问远程或读取配置文件/凭据；没有真实模型调用。

## 本批改动及边界

`runtime_limit_visibility.py` 集中提供 `safe_projection / safe_build_visibility / safe_source_qa_visibility`、完成投影安全入口及元数据观察器包装。捕获Exception后只记录 `runtime_limits_error={code,exception_type}` 并写WARNING，日志不带exc_info；日志handler失败也不能阻断主流程。包装器没有故障时复用原计算，不改变预算、模型、交付、检索、证据或正文。

读路径优先保留原有已保存完成状态；没有可用旧完成投影时不补造“已完成/范围未知”，保留该条原状态/原展示，只附错误。列表兜底仍清空pending/manual细节，避免错误分支把报告长文带进列表。统计失败的派生部分省略无法计算的指标并附错误，不能把失败伪装成“0次命中”；原有用量/状态统计仍可返回。受影响条目出错不会阻断其他条目或SQL分页/total。

下表中的后端测试描述均指已编写的用例及断言，**尚待外跑，不是本批已通过的后端证据**；实际检查结果见“检查与代跑”。

|接入类别|异常隔离及测试|
|---|---|
|技能运行、病历、表格、流程终态|共同trace builder使用safe_trace_visibility；output持久化边界也有独立保护。参数化覆盖4类终态，验证正文/原trace保留；真实RecordSkillInput.finish注入完成注解异常仍交出报告|
|QA回答提交|finish现有3行改安全调用，input_limit计算延迟到保护区内。新增隔离PG测试分别注入source_qa_visibility和derive异常，覆盖现行/v1无whole_document冻结请求；断言两条assistant消息、正文、terminal和success真实提交|
|普通对话终态卡、工具回执|发布及拥有当前attempt的工具回执都用安全包装；测试投影抛异常仍写正文/提交事务、写入工具receipt；不修改owner/过期attempt/证据门禁|
|批量行、病历批量、表格/汇总计数|完成注解回调与主行分开，失败保留原display/status/view；表格投影用独立item浅拷贝，后续行失败不把已改一半的注解泄漏到原行。计数失败附错误而不阻断返回|
|独立汇总报告|投影失败仍写限额错误事件；PG用例执行真实run_report及导出持久化，验证docx/xlsx和done均提交，不落generation_failed|
|作者结果整理|材料窗口、纠错历史、重试上限及补齐注解均隔离；注解失败不重跑模型、不丢已经接受的submit_result。测试组织结果为done、原报告未变|
|详情/列表/病历运行列表/预览/导出|全部完成接入使用safe入口；PG用例验证投影异常后列表total、success、旧completion和详情正文保持。导出继续输出原报告，失效的可选完成注解不阻断文件|
|统计读路径|单条build失败保留旧completion；整体新派生统计也有保护，未知历史形状导致统计异常时只返回该部分错误，原统计不被拖垮|
|7.x元数据生产点、模型发送观察器|hit、窗口/候选/引用采样等生成失败记错误标记，不合成unknown限额命中；归一化可识别该标记。文件观察器失败不影响真正的输入消费观察器；预算命中记录失败也仍按原input_cap截停|
|前端所有共用限额卡|缺失hits或技术字段损坏时只隐藏限额卡，保留原回答与完成状态；DOM故障反例通过，console只记固定码和异常类型|

**保护只覆盖可选投影。** 原有权限、封印、证据和预算执行检查继续拥有原来的失败语义；例如批量decision的verify_submission在可选完成注解保护区之外，专门反例固定封印异常仍阻断无效结果。没有借“安全包装”绕过业务/证据门禁，也不吞掉主执行/主持久化事务的异常。

## 受保护文件改动

|文件/行|累计分支差异|本批变化及不可避免原因|
|---|---|---|
|source_qa_service.py:1119–1121|仍+3/−0|只在原3行内替换safe包装，并把input_ceiling参数改为受保护计算；确保finish提交前的调用与参数计算均不外抛。没有增行、改读取/锁定/事务逻辑|
|source_qa_contract.py:469|仍+1/−0|本批无改动；原runtime_limits透传保持|
|其余5个受保护文件|0|本批无改动|

## 确认1/2

1. `not_attempted:scope_too_wide / already_read / no_admitted_candidate / explicit_pages` 既不生成命中，也不会经过“unknown命中”兜底。新增用例同时检查whole_document_hits与source_qa_visibility的最终hits/message为空。只有 `not_attempted:reading_budget_exhausted` 作为明确预算事实生成read_total_cap；没有保存值时来源/数量未知，不填今天的默认值。
2. `history_trimmed=True` 是试放过程事实。fallback≠whole_document且 `actual_history_bytes==history_bytes` 时不满足before>after，不生成历史截断命中。新增完整QA投影用例确认只保留真实input_cap，没有source_qa.history。既有真实before>after的正例仍保留。

## 检查与代跑

本批本地：75个变更/新增Python文件语法通过；109处own visibility导入（含测试）的名称解析静态核对通过；前端 `node_modules/.bin/tsc --noEmit --incremental false` 0错误；三个相关DOM文件共22测试通过、0失败；git diff --check和回归脚本shell语法通过。未在本会话执行后端unittest、连接PG或运行真实验收脚本。

新增 `test_runtime_limit_projection_safety.py`（含真实PG回答提交），并在record_skill_input、batch_report_service、run_completion_sql、runtime_limit_delivery_edges及共用限额卡DOM补故障/反例。`new`组已由10模块更新为11模块并纳入安全模块；两个完整group的模块清单不变。用户将跑两组完整回归，覆盖其中的QA/记录/汇总/SQL/作者等改动；额外只需：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis
PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_runtime_limit_projection_safety \
  backend.tests.unit.test_runtime_limit_delivery_edges \
  backend.tests.unit.test_skill_result_view_pg \
  backend.tests.unit.test_batch_check_summary_pg \
  backend.tests.unit.test_batch_check_export \
  backend.tests.unit.test_user_table_review \
  backend.tests.unit.test_patient_record_api -v
```

PG继续走现有test_env及临时schema；新QA用例使用pg_temp_schema既有隔离，不读业务库、不绕过隔离。无需重复真实沙箱验收或新建草稿；本批没有改真实验收脚本。

## 当前交付状态及差异

本批投影异常隔离与两项确认实现完成；后端新增/受影响回归尚待上述外跑，**NOT READY（待回归证据）**。此前明确Later（Node实际消费精确归并、自由正文缺口通用入口、预算B等）保持第8批记录，未在本批宣称交付。

累计tracked为84文件、+1870/−178（上批77文件、+1710/−137）；未跟踪从17增为18，仅新增安全测试模块。完整102路径manifest已更新，包含tracked与untracked。受保护累计仍严格4行。HEAD仍d93371b0d；收尾只读检查发现本地origin/main已到a22b634a7、又领先3提交，本会话没有fetch/rebase，后续基线同步须由协调方处理，不能把本批语法/前端检查算成新基线后端回归。

---

# 阶段 2 实施记录：第 8 批（历史）

本批只处理用户回传的1项失败、4个真实服务验收的解释及对应反例；不更改沙箱/试跑脚本或受保护文件。目标是区分“全文试放失败”“回退后确实没有目标材料”“已交付但问题范围尚无宿主证明”，并保持0459类0/12、模型自报缺口和真实终止上限的降级规则。基线仍为HEAD `3ddebbd4b`；未提交、暂存、合并、重启或执行远程操作。

## 失败处理与依据

**原失败用例正确状态为 `incomplete`，修正原断言。** `source_qa_service.py:531–544` 表明全文试放被拒后仍调用章节读取；`:610–612` 在读取结束后更新每个目标的 `delivered_unit_count`。所以原fixture的 `unit_count=12 / delivered_unit_count=0` 表示目标材料实际交付0单元，不能把它解释成只有试放未交付。`actual_model_input_bytes=14000` 是整次输入大小，包含问题/历史/其他来源，不能证明该目标交付了任何正文；试放300001与实际输入14000仍分别保留。

自己的 `runtime_limit_visibility.py` 做最小语义修正：全文试放命中不再一概按运行截停处理；当已有目标单元且回退结束交付0时，显式记 `effect=incomplete`，技术范围保留实际交付计数。已有正数章节交付、但没有必需问题范围的宿主证明时，保留 `effect=unknown / state=coverage_unknown`，不靠模型 `answered` 或完整库存计数宣称问题已完成。确实的终态输入上限、partial/insufficient、自报缺口及材料0/12依旧为incomplete。原fixture只有“0单元”这一事实足以判缺口，不能伪造“剩余12项问题”或把源单元数当问题分母。

补反例：原0单元及保存后二次投影、回退交付3/12及12/12仍不能证明问题完整、显式partial/insufficient、真实终态input cap、必需材料0/12。零交付的一句话明确“已退回相关章节读取，但目标资料正文仍未交付；本次未完成”，避免让“回退读取”暗示已读到正文。使用现行QA合同值 `answered`，只兼容历史 `complete`；两者均不能让宿主证明语义完整。受保护文件仅只读核对，保持已同意的source_qa_service +3、source_qa_contract +1，没有新增。

## 真实验收（用户在本机执行并回传）

以下4项均为真实服务调用、真实沙箱/文件服务及本机业务库持久化，用户报告 `status=success / evidence=observed`；本会话未重跑或查询业务库。来源均为真实边界的 `platform_default`，不由当前常量回填历史记录。

|真实run id / 用例|持久化事实|验收结论|
|---|---|---|
|`a94abd7c-f324-4632-a2d4-8eed6d94f10b` stdout_4001|stdout4000、stderr2000各命中tool_result_cap，各有1字未交付；coverage_unknown|**符合预期**：全文已offload且宿主读回验证通过；没有模型调用/模型消费回执，文件可读不等于已送入模型。不得据此清零缺口或宣称任务完成|
|`ede1d034-41c9-40a6-ac70-321858252de2` stdout_16001|stdout4000、stderr2000两命中，另有read_file12000窗口；coverage_unknown|**符合预期**：额外窗口来自宿主验证offload时的真实分页；宿主验证没有触发模型交付观察器。命中保留且不冒称结果已完整分析|
|`f8a47ae6-8382-4727-9d8c-a80f0de10bcd` read_file|read_window_cap12000；coverage_unknown|**符合预期**：脚本仅读offset=0首窗，has_more=true/eof=false，没有执行尾窗补读；不能写成已补齐|
|`a0558b0a-ce88-42be-8750-d70986bc4283` document_extract|read_window_cap16000；incomplete|**符合预期**：16001字文件只向下游交付16000字，已知尾部1字未交付；当前节点没有自动全篇续读，明确未完成|

**补读结论**：Python原生工具循环中，同一路径、同次文件内容、从0连续覆盖到真实EOF，且这些窗口已通过实际模型发送观察点，才把该文件/stream的命中改为 `effect=continued`、`remaining=0`。单独读尾部、异文件、只落盘或宿主诊断读回不清缺口。即使文件补齐，没有任务检查/提交分母时整项运行仍可为coverage_unknown；“已补齐读取缺口”不等于“所有要求已检查完”。本批新增通过真实 `ToolLoopBudget.input_sent` 观察点的内存会话反例，分别覆盖stdout4001/16001及stderr2001；既有read_file尾窗先到/连续归并反例保留。Node模型实际发送回执尚未接齐，不能用Python测试冒充Node验证。

这些验收证明实际裁剪、offload可读及持久化投影，不替代模型自主调用/全文检查的验收，也没有结果页浏览器核验的新证据。沿用脚本输出的草稿URL `/skill-studio/create?draft_id=<form_draft_id>&authoring_step=3`，以及对应 `/api/v1/skill-editor/previews/<run_id>`；本批无需再跑创建脚本或额外制造草稿。

## 本批测试证据与最后代跑

用户回传、本批修改前：group1 22模块480 OK；group2 18模块275 OK（1 skipped）；补充12模块170 OK；new 10模块145项中1失败（本批修复的断言）。前端tsc/DOM沿用第7批通过证据，本批未改前端，不重复扩大测试。

本批本地：3个受影响Python文件 `py_compile` 通过，`git diff --check` 通过。后端unittest依旧由用户从仓库根执行，沿用 `tests.support.test_env` 隔离，不绕过隔离：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis
PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_runtime_limit_delivery_edges \
  backend.tests.unit.test_runtime_limit_visibility -v
```

以上两模块覆盖本次失败及新反例，并重验0459/两条60次历史fixture。未执行前不标后端已通过；不要求重跑未受影响的全组、PG只读SQL或真实验收脚本。

## 最终各项状态与风险

|项|状态|边界/理由|
|---|---|---|
|A已有全入口接入、SQL分页前筛选/total、规范统计、结果页一句话及技术折叠|**完成**|按第7批实现范围；用户完整回归已回传，本批语义修复后的两模块待最后代跑|
|B的input/cumulative命中可见|**完成**|不改变正文公式、108万顶或父池份额|
|C长表格增量提交、C3每波50/并发3/总准入300、分段退4轮/无进度停止|**完成**|用户回归通过，历史边界反例与分母保留|
|stdout/stderr/read_file/document_extract真实裁剪与持久化验收|**完成**|4个真实run及能力边界见上；不是模型任务全覆盖证明|
|7.x Now裁剪/抽样可见、退场清单、受保护边界|**完成**|第7批逐项记录保留，本批受保护文件新增0行|
|全文试放与真实零交付的完成语义|**完成**|原用例改incomplete；正数回退交付但无问题分母仍coverage_unknown；两模块最后回归待用户执行|
|B公式替换、流程文件自动全文化、数据包长章节续读、跨运行段内精确续接|**明确Later**|已批准能力边界，需独立预算或数据流/恢复合同；无假继续按钮|
|Node跨工具文件按实际模型消费精确清缺口|**明确Later**|还缺Node发送端回执；现有命中/终态可见，不能把未证明的补读当完成|
|自由正文中任意自述未完成的通用降级入口|**明确Later**|阶段2原要求尚未全量闭环；现有结构化coverage_incomplete及0/12门禁保持，此项不能算已交付|
|QA历史初始窗口等未保存的原始计量、material文本合同授权代码工具|**明确Later**|前者需受保护文件所有者补事实；后者为独立创建/权限能力，不能靠本分支放大授权|

**整体NOT READY（阶段2原范围仍有上述明确Later未闭环，且本次两模块待代跑）**。当前4个真实服务验收已足够，不因缺少全任务覆盖证据重复调用模型。累计tracked差异仍为77文件、+1710/−137；另17个未跟踪文件，清单见第7批及94路径manifest，本批没有新增路径。仅核对本地Git引用可见origin/main已到 `d93371b0d`、比HEAD领先3提交；未fetch/rebase。合并前仍需协调方同步基线并按新差异判断回归范围，不能把3dde上的通过结果当作新基线回归。

---

# 阶段 2 实施记录：第 7 批（历史）

基线：用户已rebase至`origin/main 3ddebbd4b`，无冲突。本批前用户回归：22模块407项OK、18模块306项OK、前端tsc 0错误；这些是**本批修改前**的证据。本批保持可运行交付，**整体NOT READY**：新增后端隔离回归及真实服务验收仍需用户外跑。没有提交、合并、重启、远程操作、访问ledgerbudget或读取环境文件/凭据。

## 本批范围与状态

“完成”表示该项实现及本地可做的检查完成，不替代尚未执行的PG/真实运行验收；明确Later保留既定能力边界。前6批的细节在本文后半部，仅作历史记录。

|项|状态与事实|
|---|---|
|1. 沙箱工具装配排查|**完成**：material表单编译为text结果合同，inline路径按合同移除沙箱工具，不能靠步骤里的工具名授予。上轮脚本选错验收路径；本分支不扩大工具权限。两条具体运行的当前版本合同/工具计数提供只读SQL待外跑，不假称已查业务库|
|2. 稳定真实截断验收|**完成**：脚本改为真实服务调用、0模型调用，4个独立studio_eval运行覆盖stdout4001/16001+stderr2001、read_file窗口、document_extract文件16001；真实执行/持久化尚待外跑|
|3. QA全文拒绝|**完成**：仅在自己的投影读`state.traces[].whole_document`；按真实rejection_reason映射read_total_cap/input_cap，试放输入与实际回退输入分开。`not_attempted:reading_budget_exhausted`同样接实际trace预算，标未启动，不谎称已回退读过章节。未保存有效份额/单元上限时值保持null，来源unknown，不从今天常量或文档数再算|
|3. 附件8000/16000|**完成**：保存预览的真实尾部/文件ID进入A；明确phase=persist、attachment_snapshot_only。当前Node入口传完整runtime_file_ids，未把存储预览谎报为模型输入截断。总预算已无空间时未再读文件，剩余量保持未知|
|3. decision正文/列表|**完成**：按实际投影前后比较记录数量、路径/字符区间及observation_id；原continuation撤销策略不变，元数据不进入模型采集输入、不放宽原文授权。既有大列表/长正文反例增加trace断言|
|3. Answerability|**完成**：记录候选窗口及正文/parent_context前缀，模型快照、重试、Rescue及准入算法不变。当前正式/兼容判断meta及终态投影承接，候选数不是全库分母|
|3. 上下文候选|**完成**：历史可见引用100、产物候选10的lookahead、当前证据结果>8不提供，各记独立范围。lookahead只证明至少遗漏1项，不伪造总数。实际工具结果及拥有当前attempt的receipt事务持久化到聊天终态摘要；过期attempt不发布|
|3. 一致性复核|**完成**：病历6引用/每条1200字、表格6引用均记录真实采样；复核所见正文及分批大小保持原状。报告、依据和业务结论不变，抽样范围未知与主检查执行完整性分开|
|3. 结构采样|**完成**：分类的12+4单元、长单元900+300头尾分别记省略单元/中部区间，随结构state/result及冻结目录进入Bound输入trace。局部边界判断只记录该局部内的正文省略，不把所有远处单元当遗漏|
|3. 其余7.x尾部|**完成**：说明书问答已有3目标/章节数/6000字份额裁剪补元数据，经原package_source trace投影；通用文件窗口/命令offload仅在实际送入模型后按同路径/连续区间/EOF归并，尾读或异文件不能清缺口。已有文档引用窗口仍走registry身份，不扩大证据权限|
|4. 退场清单|**完成**：逐项见下表；已批准保留的B、历史只读标签/旧指标明确标记，不恢复旧执行器。新摘要存在时逐项页面不再叠加旧停止原因|
|5. 测试与回归命令|**完成**：本批Python语法67文件、前端tsc、DOM四文件21测试及批量3测试、文档问答36场景通过；22/18模块完整清单及新增10模块清单已写脚本，50个模块路径核对存在。后端unittest与真实脚本未执行，交用户外跑|
|预算B|**明确Later**：本批不改正文公式、108万顶、父池份额；按用户已定决策保留，待命中数据和新成本决策|
|自动全文化/长章节续读/跨运行段内续接|**明确Later**：需改变数据流或恢复身份；本批仅报缺口，无假继续按钮|
|未留事实的历史计量|**明确Later**：QA初始4条/2000字窗口没有保存原始总量，受保护边界不允许补写；本批不猜实际命中，仅投影已有history_delivery、whole_document历史裁剪、model-visible省略回执。需要原所有者日后补计量，而非增加SQL读历史正文|
|Node跨工具文件窗口精确归并|**明确Later（本批分段，仍需后续处理）**：本批持久工具命中与终态可见已接；Node模型消费点不在Python工具执行器，精确补齐需接模型发送回执。Python原生循环已按实际发送归并；Node缺证据时保持范围未知|
|自由正文缺口语义|**明确Later，阶段2尚未全量闭环**：结构化coverage_incomplete和必需材料0/12已强制降级，0459反例保持；没有可靠宿主证据的任意自由句子不使用业务关键词猜完整。后续须补通用的保守自报缺口入口和独立验收，不把该未完项算成完成|

## 沙箱工具结论及影响面

- `authoring_form_assembler.py:128`：material固定编译`result_contract.kind=text`；`author_shape`只决定排版，不决定工具权限。`general_authoring_service._normalized_draft_tools / _apply_deep_agent_skill`保留该合同。
- `deep_agent_tool_runtime_service.py:2401` `_uses_inline_result`只看版本声明，text/json为inline；未声明的旧文件bundle及Default Agent原生文件任务保留其文件路径。`:4110`还要求有效沙箱后端；`:2850`最终明确剔除Realm.SANDBOX。有病历/分段等专门读取范围时，还继续受其既有工具范围限制。
- 因而由旧脚本创建的这类material文本技能按当前设计不会拥有execute_command/read_file。模型只调用read_skill_kb_section不能单独证明装配事实；结论依据是创建→版本→运行时的代码链。新增测试用真实表单编译/版本判断覆盖它；两次运行`f510c233-c00b-4fbf-986f-905bebb85559`、`c3c5eb47-2747-48f1-b80a-2dea017dc834`的当前合同码/调用计数待`tasks/run-limit-visibility-readonly-2026-11-04.sql`末尾两条只读查询核对。
- **未发现需要在本分支修复的沙箱装配回归。** 若产品要让material文本合同也显式选择代码执行能力，影响所有该类text/json版本，是独立的创建/权限设计工作，明确Later；不从提示词推授权，不为本次验收强开生产工具。

## 受保护文件边界（本批无新增）

|文件|当前行|累计改动|保留原因|
|---|---|---|---|
|`backend/app/services/source_qa_service.py`|1119—1121|+3/−0|现有finish在终态写入前调用自有投影，持有frozen/state和真实input_limit|
|`backend/app/services/source_qa_contract.py`|469|+1/−0|公开白名单透传runtime_limits|

另5个受保护文件均无分支改动。全文拒绝、历史裁剪、package_source等本批只读既有trace；未修改对方的读取/准入/模型视图/说明书锁定代码。

## 第8节退场逐项核对

|方案退场项|本批结果、保留理由和清除时点|
|---|---|
|正文4倍/108万顶/C_source|**明确Later**：用户明确本批不退；只有重新批准B及成本政策后才替换|
|section“最多4次”提示/range4/max_attempts5|**已清除**：现为冻结预算与真实提交进度；检索/阅读节奏里独立的“本轮最多读取4次”是另一门禁，未被错误删除|
|原50对象整份容量|**已清除**：每波50、并发3、总准入300；完整分母与全部未启动对象保留|
|已知限额落入泛化“未能形成完整结果”及output_truncated无专用解释|**已清除新限额依赖**：所有规范码/别名均有专用文案；stop_label对已知码不落泛化fallback。非限额业务停止及历史未知码仍需fallback，属于读取解释，不是保留旧执行器，不应删除|
|UI按warning中文推额度、各自拼次数/截断|**已清除新摘要路径**：共享RuntimeLimitNotice消费宿主摘要；逐项页有新摘要不再重复旧停止原因。没有摘要的旧结果保留只读fallback，非限额证据warnings继续保留；待这些读入口完全不再需要历史投影时再删fallback|
|统计仅failed+error_text|max_steps旧口径**已退出唯一指标**：主统计为规范hit+completion及根任务去重；保留`legacy_max_steps_failures.metric=legacy_failed_error_text_only`供对账，字段明确为旧失败口径，不把它当统一命中数；下游不再使用后可移除对账字段|
|当前页前端完成筛选|**已清除**：后端SQL在分页/count前同谓词；第2页与total/ACL反例保留；前端只传筛选参数|
|新生产者重复限额别名|**已清除重复推导**：统一hit的code+raw_codes；业务stop_reason/material_coverage/completion仍是事实来源，按计划明确保留，不当废字段删除|

## 本批验证

- `PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python -m py_compile <累计67个受改Python文件>`：67通过、0失败，仅编译，无应用导入/PG/配置读取。
- `cd frontend && node_modules/.bin/tsc --noEmit --incremental false`：exit 0，0错误。
- `cd frontend && node --import tsx --test src/components/skill-run/CheckCompletion.dom.test.tsx src/components/skill-run/CheckItemsReport.dom.test.tsx src/components/chat/SourceQaSources.dom.test.tsx src/components/result-view/AuthorResult.dom.test.tsx`：21通过、0失败。
- `bash -n scripts/run_limit_visibility_regression.sh`、50个模块路径存在性、smoke `--plan/--help`、`git diff --check`：均通过。没有绕过test_env运行后端测试。
- `cd frontend && node --import tsx --test src/components/chat/DocumentGroundedAnswer.test.tsx`：内部36场景通过、0失败（Node按1个文件测试计）。
- `cd frontend && node --import tsx --test src/components/result-view/BatchResultTable.dom.test.tsx src/components/skill-run/BatchCheckSummary.dom.test.tsx`：3测试通过、0失败。
- 新增`test_runtime_limit_delivery_edges`17条，smoke模块本批新增4条（现13条，含前批9条）；decision既有大正文/列表反例增加真实trace断言。它们**尚未外跑**。用户之前亲自把错误embedding fixture改成vision的行保留，归属仍为用户。

## 请外跑（本工作区根）

以下是按本批改动重新明确列出的22/18模块回归清单，另10模块覆盖新入口；不将模块清单变化与此前407/306的计数混为同一次验证。`--list`可先查看，不运行测试。脚本使用`backend/.venv/bin/python -m unittest`，test_env自行隔离PG；不导出或覆盖PG_DSN。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis
bash scripts/run_limit_visibility_regression.sh group1
bash scripts/run_limit_visibility_regression.sh group2
bash scripts/run_limit_visibility_regression.sh new
```

真实服务验收（复用本机配置；应用loader读配置，shell不source文件；无需HTTP服务或模型调用）：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis
(
  set -e
  export PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache
  export PATIENT_RECORD_FACTS_ENABLED=false
  for limitvis_mode in --preflight --execute; do
    env -u YXDP2_TEST_MODE backend/.venv/bin/python scripts/run_limit_visibility_local_smoke.py "$limitvis_mode" \
      --config-root /Users/ryan/Documents/dev/vscodeprjs/yxdp2 \
      --user-id 0e4039da-86f6-4705-8017-c33d7a84a8d7 \
      --model-id llmm_50f0f6860d0547d08b39fb91f74a435b \
      --ui-base http://127.0.0.1:13030 --receipt /tmp/limitvis-local-service-smoke.json
  done
)
```

新脚本撤掉“让inline文本技能调用沙箱工具”的旧模型试跑，不保留另一套CLI旧模式。4份回执各走现行create/prepare/generate、真实工具/文件服务、共同submit_result/trace归一化及studio_eval持久化，并用现行forms.update_form关联原稿。文档用例以现行registry所需的request_id/skill_kb作用域构造真实上下文，并在读取前将合成file_id写入自己的运行输入；只有真实阈值与落库读取一致才打印`evidence=observed`。异常在仍running时改failed，回执保留phase/草稿/已创建run id。未通过prepare仍阻断并打印安全问题；不自动删草稿，不发布。

预期4个真实run id：stdout4001/stderr2001、stdout16001/stderr2001、文件首窗12000/has_more=true、document_extract交付16000/尾部1字未交付。前两项实际读回offload全文验证长度；不把服务读回冒充“已送入模型”。最后一项应投影incomplete，其他范围未知如实保留。创建、注册合成文件、短时沙箱及业务库写入均发生在调用者本机；不启动/重启共享服务，不调用任何模型或远程机器。

每项打印独立URL：`http://127.0.0.1:13030/skill-studio/create?draft_id=<form_draft_id>&authoring_step=3`；真实运行API为`/api/v1/skill-editor/previews/<run_id>`。页面须使用本工作区前后端。脚本本身不依赖该HTTP端口，不能用共享旧前端是否显示替代本分支验收。

配置优先级沿用第5批说明：进程环境优先，显式config-root两文件由应用loader读取，再以本工作区配置补缺。相对存储目录仍按本工作区解析；本会话未读取文件，不能替用户确认其是否为绝对路径。未改全局模型/registry策略，仍拒绝MiniMax系、远程PG/Redis/沙箱和测试库。

preflight新增`sandbox_ready`布尔：Docker只读核验现成本机镜像ID，不输出镜像配置、不隐式拉取；nsjail须在本机真实可运行，否则停止，不能借回退连远程Docker。镜像缺失/后端不可用时需用户处理，本脚本不建镜像、不启停共享服务。

只读核对用现有本机psql认证执行`tasks/run-limit-visibility-readonly-2026-11-04.sql`；其中均为BEGIN READ ONLY，仅输出码/数值/计数/编号，不导出正文或整块trace。

## 残余风险与下一批

1. 本批67文件语法与前端检查不能替代PG、真实沙箱和持久化验收，尚无本批新真实run id；必须等外跑结果，不能宣布阶段2READY。
2. 受保护路径未留原始计量的历史字段保持未知；没有实际whole/模型交付证明时，章节回退只保留范围未知，不靠模型complete证明全文完整。
3. 任意自由正文“没有查完”的可靠通用入口仍未闭环；已验证的结构化缺口、0/12及60次历史反例不弱化。此项必须在后续批次核实，不能因本批代码量较大宣称全部完成。
4. 新结构采样计量随新结构任务产生；不自动重建历史结构。Node普通对话的跨工具文件窗口精确实际交付归并未扩展，已有工具命中/终态仍可见且范围未知，不给假补齐。
5. material文本合同支持显式代码执行属于独立创建/权限能力；本批没有修这项产品能力边界。服务验收证明真实工具裁剪和持久化，不证明模型自主选择/完成整项任务。

## 第7批末累计Git差异（当前）

相对HEAD `3ddebbd4b`；包含此前阶段2累计改动。tracked的`git diff --stat`如下；未跟踪文件另列，均未暂存。

```text
 backend/app/api/internal/agent_runtime.py          |  14 ++-
 backend/app/api/v1/chat.py                         |  13 ++
 backend/app/api/v1/skill_runs.py                   |   4 +
 backend/app/api/v1/skill_test.py                   |  10 +-
 .../agent_default_tool_executor_service.py         |  18 ++-
 backend/app/services/agent_runtime_chat_adapter.py |  19 ++-
 .../services/agent_runtime_phase6_host_service.py  |  31 +++--
 backend/app/services/author_result_service.py      |  37 +++++-
 backend/app/services/batch_report_service.py       |  89 +++++++++++---
 .../services/chat_content_work_context_service.py  |  20 ++-
 backend/app/services/check_result_completion.py    |  42 ++++++-
 backend/app/services/consistency_review_service.py |  10 +-
 backend/app/services/decision_fact_collection.py   |   6 +
 .../services/deep_agent_tool_runtime_service.py    | 136 ++++++++++++++++++---
 .../services/document_dual_layer_rag_service.py    |  12 ++
 .../app/services/document_grounded_chat_service.py |   9 +-
 backend/app/services/document_section_organize.py  |  26 +++-
 .../services/document_table_page_safety_service.py |   4 +-
 .../app/services/execution_budget_audit_service.py | 100 ++++++++++++++-
 backend/app/services/general_task_service.py       |  38 ++++--
 .../app/services/general_workflow_v2_executors.py  |  84 +++++++++++--
 .../app/services/general_workflow_v2_runtime.py    |  14 ++-
 backend/app/services/ingest_service.py             |   4 +
 backend/app/services/label_qa_source_service.py    |  27 +++-
 .../app/services/material_blocks/skill_input.py    |  49 +++++++-
 .../app/services/patient_record_result_contract.py |   3 +-
 backend/app/services/patient_record_structure.py   |  25 ++++
 .../services/patient_record_structure_storage.py   |   2 +
 backend/app/services/record_per_object_fanout.py   |  64 ++++++++--
 backend/app/services/runtime_limits.py             |  33 ++++-
 backend/app/services/sandbox_backend_adapter.py    |  57 +++++++++
 backend/app/services/skill_result_view_service.py  |  20 ++-
 backend/app/services/skill_run_router_service.py   |  30 ++++-
 backend/app/services/source_qa_contract.py         |   1 +
 backend/app/services/source_qa_service.py          |   3 +
 .../services/structured_table_result_service.py    |  60 ++++++++-
 backend/app/services/tool_loop_budget.py           |  56 ++++++++-
 .../tool_runtime/assets/tool_runtime_helper.py     |  12 +-
 .../services/tool_runtime/bound_document_input.py  |  18 +++
 .../app/services/tool_runtime/document_delivery.py |  49 ++++++++
 backend/app/services/tool_runtime/file_tools.py    |   5 +
 .../services/tool_runtime/orchestration_tools.py   |   6 +
 .../services/tool_runtime/reference_data_tools.py  |  24 +++-
 backend/app/services/trace_view_service.py         |  15 +++
 backend/tests/unit/test_author_result_service.py   |  27 ++++
 backend/tests/unit/test_authoring_form_trial_pg.py |  14 +++
 backend/tests/unit/test_batch_report_service.py    |  26 ++++
 backend/tests/unit/test_bound_document_delivery.py |  69 ++++++++++-
 .../tests/unit/test_decision_fact_collection.py    |   4 +
 .../unit/test_document_section_attempt_cap.py      |  30 ++++-
 backend/tests/unit/test_document_sections.py       |   9 ++
 .../tests/unit/test_general_workflow_v2_runtime.py |  16 +++
 .../tests/unit/test_record_per_object_fanout.py    |  25 +++-
 backend/tests/unit/test_record_skill_input.py      |  49 +++++++-
 backend/tests/unit/test_reference_data_tools.py    |  11 ++
 backend/tests/unit/test_table_check_items.py       |  19 ++-
 backend/tests/unit/test_table_output_truncation.py |  10 ++
 .../unit/test_tool_runtime_dispatch_helper.py      |   6 +
 backend/tests/unit/test_tool_runtime_file_tools.py |  31 +++++
 frontend/src/components/chat/ChatView.tsx          |   2 +
 .../chat/DocumentGroundedAnswer.test.tsx           |  11 ++
 .../src/components/chat/DocumentGroundedAnswer.tsx |   2 +
 .../components/chat/SourceQaSources.dom.test.tsx   |  13 ++
 frontend/src/components/chat/SourceQaSources.tsx   |   2 +
 .../src/components/result-view/AuthorResult.tsx    |   2 +
 .../components/result-view/BatchResultTable.tsx    |   3 +-
 .../src/components/skill-run/BatchReportCard.tsx   |   2 +
 .../skill-run/CheckCompletion.dom.test.tsx         |  98 +++++++++++++++
 .../src/components/skill-run/CheckCompletion.tsx   |   2 +
 .../src/components/skill-run/CheckItemsReport.tsx  |   2 +-
 .../src/components/skill-run/RunResultRenderer.tsx |   6 +-
 .../SkillRunsBoardPage.permissions.dom.test.tsx    |   4 +
 .../components/skill-run/SkillRunsBoardPage.tsx    |  26 ++++
 frontend/src/lib/api.ts                            |   6 +
 frontend/src/lib/check-result-completion.ts        |   2 +
 frontend/src/lib/document-grounded-chat.ts         |   1 +
 scripts/runtime_execution_budget_baseline.py       |  18 ++-
 77 files changed, 1710 insertions(+), 137 deletions(-)
```

未跟踪文件（17个；完整任务清单94路径）：

```text
backend/app/services/run_completion_sql.py
backend/app/services/runtime_limit_visibility.py
backend/tests/fixtures/runtime_limit_history.json
backend/tests/unit/test_run_completion_sql.py
backend/tests/unit/test_run_limit_visibility_local_smoke.py
backend/tests/unit/test_runtime_limit_delivery_edges.py
backend/tests/unit/test_runtime_limit_visibility.py
frontend/src/components/skill-run/RuntimeLimitNotice.tsx
frontend/src/lib/runtime-limit-visibility.ts
scripts/run_limit_visibility_local_smoke.py
scripts/run_limit_visibility_regression.sh
tasks/execution-limits-audit-2026-11-04.md
tasks/medication-review-recreation-2026-11-04/ordinary-root-cause-evidence.json
tasks/run-limit-visibility-implementation-2026-11-04.md
tasks/run-limit-visibility-plan-2026-11-04.md
tasks/run-limit-visibility-readonly-2026-11-04.sql
tasks/run-limit-visibility-rebase-paths-2026-11-04.txt
```

---

## 第1—6批历史记录（下列基线、状态和命令仅对应当时）

整体状态：**NOT READY**。第5批受影响4模块外跑97项仅1个fixture失败；用户修正该fixture后，smoke和Bound模块复跑26项全过。真实preflight已通过，execute止于prepare。本批修正脚本样式确认哈希失配并增加安全阻断诊断；新增单测与真实execute待外跑，剩余Now未自行改成Later。

工作区 `yxdp2-wt-limitvis`，分支 `feat/run-limit-visibility`，当前HEAD/origin/main为`7bf18360a`（含#1290）；用户完成rebase及无冲突stash回放，备份保留。本会话未暂存、提交、合并、重启、访问远程或ledgerbudget工作区，未读取/打印环境文件或凭据；只编写供调用者通过应用加载器读取配置的脚本。

## 本次外跑反馈与根因

- 第1批外跑：329项，328通过、1 error（fanout恢复替身的steps）。第2批已改父调度自行保存trace；本次185项中该用例未再报告失败。
- 第2批第1组：185项，3 failures、1 error；第2组：210项全部通过。该批当时未运行修正后的测试；后续回归结果见第5批。
- `test_question_model_gap... / test_second_page...`：新fixture缺真实报告的facts/issues，导致is_check_result不识别；SQL仍识别其负面证据，Python投影漏了result_completion。补齐分页fixture，同时通用负面证据现在不依赖完整报告形状，不能因为少字段就逃过保守降级。0459的模型缺口和0/12不弱化。
- navigation-only：新门禁把声明外导航用药对象算入必需材料，确为生产误伤。finish将冻结声明块及显式detail=true请求的具体对象计入expected/delivered；其余导航保留navigation_objects审计；原completed断言保留，并补分母为0的反例。
- `test_missing_weight_labs_and_partial_materials_remain_gaps`：明确声明的22条手术材料只交付首段，旧completed断言固化假完成，改为partial，并断言保存投影incomplete；没有降低交付门槛。
- fanout的PATIENT_RECORD_CONTENT_CHANGED_RETRY：`test_identity_failure_fails_parent`在model回调中故意把父绑定version_revision改成-1；`patient_record_run_context.start_run_context`比较冻结/实时revision后抛该409，父运行应失败且不出报告。这条身份失败分支的日志属预期；其他测试若出现同码仍应按完整栈排查。

## 第4批历史处理（后续回归见第5批）

第1组193项：192通过、1 failure；第2组242项：239通过、3 errors。以下是第4批当时的修复记录，最新状态以第5批回归及本批待验项为准。

1. `test_supplementary_enumeration_keeps_every_object_before_delivery`：上批过度收紧了必需范围。声明外仅导航不应扩大分母，但真实调用方显式传`detail=True`请求的对象需要交付。现在由`RecordSkillInput.returned`保存实际请求的对象键，finish合并声明块与请求对象，并保留相应目录是否枚举完。已有补读测试应先pending=3、实际input_sent后为0；另补detail=False仍仅导航的反例。生产位置：`material_blocks/skill_input.py:348/:1354/:1581`。0459的12条必需材料不会因此逃过门禁。
2. `test_retrieval_text_60001...`：新测试错误地从返回结果取`trace`。真实调用方从harness记录的`last_checkpoint.nodes`读取持久节点trace；仅修测试，生产返回协议不变。
3. 两条`SourceQaScopeProjectionTests`：本批新增历史count SQL使原本只需要mock fetch_all的调用多依赖一个真连接，`None.execute`发生在我们新增的查询。撤回该查询、freeze新参数和patient_record_sourceqa_reading的配套改动；不改测试替身、不改原rank策略。QA归一化整体移至自己的`runtime_limit_visibility.source_qa_visibility`，仅留下终态3行、公开透传1行。
4. QA模型自述`complete`本身只能显示“已生成回答，覆盖范围待核对”，不会被归一化为宿主已查全；`partial/insufficient`仍降为incomplete。已有冻结限制和明确终止回执继续投影。

新增两个实际缺口入口：SQLite helper分别记录查询窗口的更多行、被截字段数、响应体省略行数；宿主按查询结果作用域接A，不执行额外COUNT，不从SQL的LIMIT推整表分母。未封存结果的32000字保存裁剪共用同一保存/trace函数，记录persist阶段实际丢失字符；已封存新结果和病历完整保留，负例不能误报。

当前创建页试跑此前漏透传完成摘要：`skill_test._project_saved_version_preview`现复用for_saved_run，并给作者样式附同一completion。新增三条历史fixture在Studio投影的PG反例及前端试跑适配DOM断言。

预期异常日志已逐一核对：`test_an_internal_error_becomes_a_stable_code_with_a_partial_trace`主动抛`KeyError('doc_id')`；`test_enqueue_failure_is_isolated_and_retryable`主动注入`RuntimeError('offline queue')`；`test_report_limit_is_visible_only_for_the_same_snapshot_and_request`主动抛`TimeoutError('report_deadline')`。这些具名分支的日志是预期，不能据此忽略其他来源的同名异常。

## 第5批：rebase回归后的生产缺陷与真实配置修正

### 外跑事实与根因

- 用户已在沙箱外rebase到origin/main `7bf18360a`；stash回放无冲突，备份保留。开始本批时仍为60个tracked文件+1443/−116。
- rebase后第1组21模块：398项全部通过；第2组18模块：302项，301通过、1 error；前端tsc 0错误。上述是修改前的回归事实，不替代本批新增测试。
- 唯一错误真实经过`BoundDocumentInput.__init__ → finish → RecordSkillInput.finish`。`bound_document_input.py:78`有意绕过父构造，以DocumentDelivery代替旧材料计划/DeliverySet/attempt envelope；`:496`原returned也只调用delivery.returned。上批仅在父构造加入requested_object_ids且在父returned记录，致使新目录入口既缺初始化、也不会观察后续详细请求；这是生产缺陷，不能靠测试替身或getattr空集合遮住。

### 本批实现

1. 两个真实构造入口都初始化requested_object_ids；不调用旧父构造，不重新激活旧attempt上限或预取策略。
2. 原对象目录观察抽成父类`_observe_object_catalogue`（`skill_input.py:1344`），两条路径复用。Bound原用药导航仍由其构造冻结完整物理位置；补充目录、详细请求接共享观察，普通导航不扩必需分母。去重依据block_id+object_id而非内部字典key，防止Bound的entry-id key与父类object-id key造成重复计数。
3. 新增2条真实构造测试（`test_bound_document_delivery.py:248/:257`）：构造后实际finish；目录导航与detail=True请求分开；未送达显式对象维持未完成；重读已有用药对象不重复枚举；预算max_attempts仍None。保留原真实native loop/late continuation/持久恢复PG用例做回归，0459负面门禁不弱化。
4. 真实试跑不再设置或清除YXDP2_TEST_MODE，而是拒绝继承测试模式/测试隔离及*_test数据库；通过`app.core.config`正常加载设置，facts仅在本进程关闭。
5. 新增脚本专用`--config-root`，仅允许当前工作区或主仓根；调用应用原有`_load_env_file`，不自己解析、复制或打印环境文件。不改全平台配置入口。
6. 未传用户/模型ID时，在BEGIN READ ONLY内选最早创建的活跃管理员；按registry既有default-chat/sort顺序选启用且支持chat的非MiniMax系模型。显式ID不可用/禁用时阻断，不回退；现有创建模型资格与有效registry模式照常校验。只输出用户ID、模型ID和布尔健康字段，既有catalog hash/资产数/代码路径等不再出现在preflight输出。
7. Docker不再要求人为先导出DOCKER_HOST；按CLI真实优先级检查本机Unix socket/context，context inspect只读且捕获输出，禁止远程端点。
8. 新增`test_run_limit_visibility_local_smoke`，覆盖配置根转交应用loader（mock loader，不读真实文件）、测试模式/测试库/远程拒绝、默认与显式模型选择、全家族禁用、preflight敏感字段不导出、现有本地Docker context。

### 配置机制核对（只读源码，不读环境文件）

- `config.py:466`从该模块的`__file__`找项目根，**不按cwd找根**。
- `config.py:626—629`依次加载该根的`.env`、`backend/.env`；`_load_env_file :405`不覆盖已存在的进程环境变量。因此优先级为进程环境 > 根.env > backend/.env >默认值。
- `YXDP2_TEST_MODE=1`仅跳过这两次文件加载；不会自行把PG改为测试库。真正设置TEST_PG_DSN/测试PG_DSN的是`tests.support.test_env.bootstrap :178/:212`。本脚本不会导入或调用它。
- 本工作区两处文件缺失时不会自动跨到主仓，仍取进程环境和正常默认值；默认PG是业务库名，registry默认关闭，缺配置会被preflight阻断。改变启动cwd或PYTHONPATH也不会改变配置文件归属；PYTHONPATH只用于确保代码来自本工作区。
- 应用当前没有通用ENV_FILE/CONFIG_ROOT覆盖项；`--config-root`是此次脚本独有。指定主仓时，先通过同一个应用loader读取主仓两处文件，随后get_settings按原机制完成解析；有效优先级为进程环境 > 主仓两文件 > 本工作区两文件补缺 > 默认值，过程不输出内容。
- `--config-root`只指定文件来源，不修改应用路径解析根。配置里的相对存储路径仍按本工作区解释；若本机依赖相对路径，须用进程环境提供与实际本机服务一致的绝对路径，再试跑。未读取文件，不能替用户确认其配置是否使用了相对路径。

## 第6批：真实prepare阻断的脚本输入与安全诊断

### 用户回传事实及归属

- 第5批4模块97项中96通过、1 failure。失败fixture错误使用registry不支持的`embedding`能力值，实际未知值会默认chat。**用户本人**修改`backend/tests/unit/test_run_limit_visibility_local_smoke.py`的模型行，改为`model_id='vision' / model_name='synthetic-vision' / capabilities=['vision']`（本批插入测试后位于109行）；本会话保留该行，不归为自己的修复。
- 用户随后复跑该smoke模块和`test_bound_document_delivery`：26项全部通过。Bound真实构造/续读修复已有外跑通过证据；不声称重新跑过全部97项。
- 用户真实preflight：ready=true，user_id=`0e4039da-86f6-4705-8017-c33d7a84a8d7`，execution_model_id=`llmm_50f0f6860d0547d08b39fb91f74a435b`（用户已核对qwen3.8-27b非禁用）。execute在prepare返回issues后停止，未到generate或runtime；业务库已有一份合成草稿，旧脚本没有导出其ID。

### 静态根因与最小修正

1. 旧脚本的SHAPE为sections但缺少show。`schemas/author_shape.py:66`给sections的新默认值为all，`:101`的shape_hash先按此规范化；`schemas/authoring_form.py:164`却为兼容旧确认，在携带confirmation且字典缺show时补problems_only。于是同一次构造里的确认哈希与实际表单样式不同，`author_shape.py:120`返回未确认，`authoring_form_compile_service.py:359`的shape_gate_errors会产生`form_shape_unconfirmed`。这足以解释此次阻断；旧运行未导出实际issue码，尚不能排除其他环境门禁同时存在。
2. 脚本SHAPE显式填`show='all'`（`:30`），抽出`smoke_form :65`供真实execute和测试使用。保留用途、输入、输出、现有步骤和工具执行路径，不改生产校验、不忽略issues。未声明评分规则或附加问题，不需要伪造decision确认；工具继续由现行material表单/runtime owner装配，不新增平台能力或专用业务逻辑。
3. `prepare_diagnostic :74`只输出form_draft_id及issues的code/field/简短中文message。码只接受当前prepare的已知码，字段只接受现有表单字段；中文取生产RULES静态文案，最多80字符，未知问题用固定占位。绝不输出issue原始message_template、asset_id、owner、材料、连接信息或异常原文。
4. `execute :295`在create后提交草稿（与现行创建API的请求提交边界一致），立即写安全回执锚点；prepare阻断时终端及`receipt.prepare_blocked`保存同一诊断，继续停止，不调用generate或运行模型。无自动删除、归档或重试绕门禁。
5. 新增3条测试：两种stdout输入经真实AuthoringFormInput序列化/回读仍通过shape gate，并重现旧缺show输入的阻断及输出改动后仍失效；诊断不导出原始动态内容；execute遇issues保留草稿和诊断、generate/run均不被调用。

### 本批验证与外跑命令

- `PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python -m py_compile scripts/run_limit_visibility_local_smoke.py backend/tests/unit/test_run_limit_visibility_local_smoke.py`：2文件通过，0失败。
- `PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python scripts/run_limit_visibility_local_smoke.py --plan`：exit 0，不加载真实配置或连接数据库。
- `git diff --check`：通过；未修改生产文件、受保护文件、用户fixture行或其他运行策略。
- 新增单测未在沙箱执行，遵守test_env隔离。仅需从本工作区根外跑本次受影响模块（原6条+新增3条）：

```bash
PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_run_limit_visibility_local_smoke -v
```

随后按下方preflight → execute命令复跑；可同时固定用户已验证的用户/模型ID。若仍阻断，只需回传新诊断中的草稿ID、code/field/message，不回传材料、配置或凭据。旧合成草稿无需清理，不影响新建试跑；保留用于定位。每次execute顺序新建至多两份草稿，遇阻断只保留此前已创建的草稿；本会话没有执行删除。

## 受保护文件改动（协调方合并前须对齐）

|文件|当前行|本分支累计改动|不可避免的原因|
|---|---|---|---|
|`backend/app/services/source_qa_service.py`|1002—1004|+3/−0；原+72/−4已收缩|finish持有真实frozen/state与实际input_limit，必须在原子终态写入前调用自有投影；不在别处猜实际阈值|
|`backend/app/services/source_qa_contract.py`|467|+1/−0；原+5/−1已收缩|display_result构造白名单对象，需透传安全runtime_limits，否则终态/恢复读取会丢掉它|

本批未修改任何受保护文件；上表仍是前批遗留的最小接点。其余5个受保护文件**无本分支改动**。QA历史4条/2000字的新增计量、补检popitem的新增来源列表计量均已撤回；自有投影仍兼容既有回执，缺少生产事实的不能假报已覆盖。阅读/说明书相关Now仍需与对方接线，未暗中移Later。

## 三条历史数值 fixture 与预计文案

`backend/tests/fixtures/runtime_limit_history.json`只含用户回传的编号、脱敏数值、码和合成缺口，不含原文。模型gap的detail_origin仅0459已被证实；另两条不擅自补造origin。

|运行|投影|预计首屏一句话|
|---|---|---|
|0459e82c-3396-432f-8b00-9efe20f1fb9a|incomplete，无伪造hit|本次未完成：模型说明仍有要求未检查；已列出12条材料、实际交付0条，尚有12条未交付；请补查未读或未查范围，或缩小范围重新运行。|
|492b9217-c399-4b76-903d-8905fd9cfdfa|incomplete，model_attempt_cap=60，source=unknown|本次模型调用上限为60次（具体来源未记录），剩余次数不足以继续；尚有8条材料未完成；请按列出的未读或未查范围补查，或缩小范围重新运行。|
|49b18b16-b25f-4b43-8fbb-fc1ebdf771cd|incomplete，model_attempt_cap=60，source=unknown|本次模型调用上限为60次（具体来源未记录），剩余次数不足以继续；材料清单为空，检查范围未知；请按列出的未读或未查范围补查，或缩小范围重新运行。|

同一fixture验证for_saved_run、list_summary、真实PG完成筛选表达式和结果DOM一句话。仅修改只读投影，不回填旧报告或seal。新的attempt门禁记录真实生效值、平台默认/技能声明的绑定约束，历史source未知仍未知；不猜已用次数。

## 累计范围状态

|项|状态|
|---|---|
|B决策|完成：只做S/C命中可见；正文公式、108万顶、父池和份额不改；B替代设计留Later|
|完成状态如实|部分：结构化模型coverage_incomplete、必需材料交付缺口已实现；声明外导航不误计。自由正文语义识别未做|
|A技能/记录/表格/流程门禁|部分：已有预算、工具批次尾部、500执行次数、50文件/逐项、50文档段、10000保存行门禁已接，待PG|
|A普通对话/QA/整理/独立报告|部分：上批明确门禁和终态已接；整理600/1500前缀及2000纠错历史已接。QA本批缩到明确门禁/既有回执；历史新增计量撤回，待协调方对齐|
|A列表|部分：SQL分页前完成/限额码筛选与正确total已实现，外跑发现的投影fixture问题已修；新历史三例PG一致性待跑|
|A统计|部分：代码现汇合general_runs、普通对话终态、QA终态、独立报告；仅查询安全摘要，报告按started_at+snapshot匹配，以独立report身份计数，不改变父检查完成。真实PG读取/去重待跑|
|A结果页|部分：作者/运行详情/批量行/对话/QA/独立报告组件已接；无hit的明确缺口也显示一句话。新增创建页试跑同一投影；所有入口最终验收未做|
|C长表格|代码已实现，部分：length完整批次/残缺JSON、身份与证据门禁、仅提交续交；上轮对应测试未报错，加入新行数门禁后需回归|
|文档分段|代码已实现，部分：三处4轮约束同批退掉，第6次进度与无进度停止反例上轮未报错；上批新增50段阻断范围，需回归|
|C3|代码已实现，部分：每波50、并发3、总准入300、完整分母；300/301与恢复边界上轮未报错，真实模型未试|
|沙箱/文件16000|代码已实现，部分：stdout4000/16000、stderr2000标志/offload/read_file EOF，以及流程四文件来源；上轮反例未报错，未做真实试跑|
|7.1实际发送|部分：DocumentDelivery在真实input_sent后记录原文窗口缺口；同文档/parse/projection/chunk的实际范围才可补齐；仅返回不算，异文档不能补齐。SQLite三种窗口本批已接（范围未知，不伪造完整）；无引用文件的尾部归并/附件窗口仍未齐|
|7.2其他|部分：新增50文件、50逐项、50文档段、10000行、说明书章节及正文尾部。说明书正文不可续读时明确未完成，无假继续|
|7.3其他|部分：新增检索60000文字输出与保留hits分开记，后续消费未知；整理前缀、既有QA省略回执已接，新增计量已按协调边界撤回；异常未封存保存裁剪本批已接。Answerability、上下文候选、复核/结构采样等仍未齐|
|退场|部分：50整份阻断、section固定4轮、唯一failed/error_text统计已替换；未覆盖入口旧提示仍保留，待替代覆盖后清理|
|Later|不实施：流程长文件自动全文化、长说明书章节续读、跨运行段内精确续接、B预算重新设计|

实际发送观察仅解释已授权窗口，不扩大引用权限或修改registry/seal。可选检索/历史省略保持范围未知，不将候选窗口变成全任务分母。整理省略独立标organize，不降主检查；整理成功也不会把未读材料前缀标成已核对。

## 第5批当时执行的验证（最新外跑及本批验证见第6批）

- 本批5个改动/新增Python文件py_compile：5通过、0失败；未导入应用、读取环境文件或连接PG。
- `PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python scripts/run_limit_visibility_local_smoke.py --plan`、`--help`：均exit 0；不算真实配置/模型试跑通过。
- `git diff --check`：通过。
- 本批没有前端修改；用户rebase后tsc 0错误。上批19项DOM与两个断言脚本通过，未无意义重复。
- 本批后端unittest、真实配置preflight、真实模型、浏览器未执行；沿用test_env隔离，交调用者沙箱外执行。

## 第5批代跑命令（已回传；第6批仅需smoke模块）

```bash
PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_bound_document_delivery \
  backend.tests.unit.test_record_skill_input \
  backend.tests.unit.test_runtime_limit_visibility \
  backend.tests.unit.test_run_limit_visibility_local_smoke -v
```

第一项含原生目录续读/实际构造/持久恢复PG复现；第二项覆盖共享观察重构；第三项保留0459等历史保守投影；第四项验证脚本配置与选择策略（不会加载真实配置）。不需要重复完整21/18模块。仅回传汇总和失败栈，不回传凭据/DSN/配置原文。

## 修正后的本机真实试跑（preflight已通过；prepare修正待复跑）

脚本：`scripts/run_limit_visibility_local_smoke.py`。新建两份合成material技能，各一次studio_eval；当前create/prepare/generate及同步runtime owner不变。仅合成文件16001字、stdout4001/16001、stderr2001；facts关闭，registry非禁用模型，不发布、不改全局路由、不启动共享服务。

以下选择由应用加载器读取主仓配置；可去掉`--config-root`改用本工作区正常来源/调用者已提供的进程环境。环境文件仅由应用自身读取，不由shell source/cat，也不打印其内容。脚本拒绝测试模式，命令用`env -u`只为当前子进程去掉上批遗留标志；不覆盖PG_DSN，不强开registry/模型/功能开关。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis
PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python scripts/run_limit_visibility_local_smoke.py --plan
(
  set -e
  export PATIENT_RECORD_FACTS_ENABLED=false
  export PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache
  env -u YXDP2_TEST_MODE backend/.venv/bin/python scripts/run_limit_visibility_local_smoke.py \
    --config-root /Users/ryan/Documents/dev/vscodeprjs/yxdp2 \
    --user-id 0e4039da-86f6-4705-8017-c33d7a84a8d7 \
    --model-id llmm_50f0f6860d0547d08b39fb91f74a435b --preflight
  env -u YXDP2_TEST_MODE backend/.venv/bin/python scripts/run_limit_visibility_local_smoke.py \
    --config-root /Users/ryan/Documents/dev/vscodeprjs/yxdp2 \
    --user-id 0e4039da-86f6-4705-8017-c33d7a84a8d7 \
    --model-id llmm_50f0f6860d0547d08b39fb91f74a435b --execute \
    --ui-base http://127.0.0.1:13030 --receipt /tmp/limitvis-local-smoke.json
)
```

用户ID/模型ID可省略，preflight打印实际选中的ID；如需固定，与两个命令同时传`--user-id <ID> --model-id <ID>`。没有活跃管理员/启用非禁模型、创建资格不通过、registry被全局强制关闭、连接不是本机业务库、配置缺失等均停止；preflight失败只显示布尔健康字段，不泄露原异常。测试库/测试隔离不会被偷偷改回业务库来放行。

`--preflight`不调用模型，数据库操作包在BEGIN READ ONLY并rollback。`ready=true`表示配置/资格可进入试跑，不证明沙箱/真实模型已跑通。`--execute`才创建技能及运行；保存安全回执与原稿锚点。`observed`仅说明预期阈值被实际工具回执观察，不证明任务全量完成。失败/未按步骤调用工具会保留锚点并exit 1。

结果页（studio_eval不在生产列表）：

`http://127.0.0.1:13030/skill-studio/create?draft_id=<form_draft_id>&authoring_step=3`

两份原稿各有独立URL；API仍为`/api/v1/skill-editor/previews/<run_id>`。三条历史生产运行仍使用`/skill-runs/<完整ID>`。浏览器必须连接加载此工作区代码的前后端；脚本本身不依赖HTTP服务。

### 独立服务（可选，仍由调用者本机执行）

未启动任何服务。若要启18080/13030，先确认端口空闲，绝不停止占用者。前批强制YXDP2_TEST_MODE的启动命令已退场；下列后端显式通过应用loader读取所选配置，再按正常app.main启动。本机启动仍包含原有数据库初始化/修复，不是只读查库，也不改启动策略或额外启动workers。

```bash
# 终端A：本工作区根；PYTHONPATH必须指向这里。
env -u YXDP2_TEST_MODE PATIENT_RECORD_FACTS_ENABLED=false PYTHONPATH="$PWD/backend" \
PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python -c '
from pathlib import Path
from app.core import config
root = Path("/Users/ryan/Documents/dev/vscodeprjs/yxdp2")
config._load_env_file(root / ".env")
config._load_env_file(root / "backend" / ".env")
import uvicorn
uvicorn.run("app.main:app", host="127.0.0.1", port=18080)
'

# 终端B：本工作区根，使用独立且已忽略的dev输出目录。
(cd frontend && NEXT_PUBLIC_API_BASE_URL=/api/v1 API_INTERNAL_URL=http://127.0.0.1:18080/api/v1 \
  API_PROXY_TARGET=http://127.0.0.1:18080 NEXT_DIST_DIR=.next-dev-limitvis \
  node_modules/.bin/next dev --hostname 127.0.0.1 --port 13030)
```

## Rebase状态

用户已完成，无冲突；本会话只读核对HEAD与origin/main同为`7bf18360a`。不重复rebase、不drop备份stash。原显式路径清单追加本批测试文件，仅作为任务资产清单保留，不是再次执行stash/rebase的要求。受保护接点仍须协调方合并前对齐。

## 残余风险与下一步

1. 用户已回传smoke+Bound两模块26项通过，其中fixture行由用户修正。第6批新增3条脚本测试尚未外跑；旧prepare实际issues缺失，静态确认的哈希失配仍需新诊断/真实复跑印证，不能声称已跑通。
2. QA历史计量与popitem来源新增计量已撤回；受保护阅读/说明书的Now接入需由协调方对齐。不能从缺少记录的历史事实猜上限来源或已用次数。
3. 尚未完成的Now：无引用文件尾部归并/聊天附件；decision缩正文/列表；Answerability前缀；上下文候选；复核/结构采样；剩余入口和完整退场。均未自行改Later。
4. 自由正文中的语义“没查完”还没有可靠独立通用机制；结构化模型coverage_incomplete与实际未交付必需材料已经强制降级，但不能声称所有自由表述都已捕获。
5. 真实preflight已通过，execute曾止于prepare；本批修正尚未真实复跑。两项少量试跑不代替51/300对象、文档第5次增量、长表length或分页total测试。旧合成草稿保留，不影响重跑；不会自动清理。
6. rebase已完成；本批不增加受保护文件改动。主仓配置文件来源与本工作区代码来源分开；相对存储路径、配置缺失、真实模型/沙箱可用性仍需本机验证。现阶段NOT READY，不提交不合并。

## 累计 Git 差异快照

相对rebase后的HEAD 7bf18360a，含前批累计改动；不含未跟踪文件。方案/审计/用户证据为原有资产，不全属本批新建。

```text
 backend/app/api/internal/agent_runtime.py          |  14 ++-
 backend/app/api/v1/skill_runs.py                   |   4 +
 backend/app/api/v1/skill_test.py                   |  10 +-
 backend/app/services/agent_runtime_chat_adapter.py |   9 ++
 .../services/agent_runtime_phase6_host_service.py  |  31 +++--
 backend/app/services/author_result_service.py      |  37 +++++-
 backend/app/services/batch_report_service.py       |  89 +++++++++++---
 backend/app/services/check_result_completion.py    |  42 ++++++-
 .../services/deep_agent_tool_runtime_service.py    | 133 +++++++++++++++++----
 backend/app/services/document_section_organize.py  |  26 +++-
 .../services/document_table_page_safety_service.py |   4 +-
 .../app/services/execution_budget_audit_service.py | 100 +++++++++++++++-
 backend/app/services/general_task_service.py       |  38 ++++--
 .../app/services/general_workflow_v2_executors.py  |  84 +++++++++++--
 .../app/services/general_workflow_v2_runtime.py    |  14 ++-
 backend/app/services/ingest_service.py             |   4 +
 .../app/services/material_blocks/skill_input.py    |  49 +++++++-
 backend/app/services/record_per_object_fanout.py   |  64 ++++++++--
 backend/app/services/runtime_limits.py             |  25 ++++
 backend/app/services/sandbox_backend_adapter.py    |  57 +++++++++
 backend/app/services/skill_result_view_service.py  |  20 +++-
 backend/app/services/skill_run_router_service.py   |  30 ++++-
 backend/app/services/source_qa_contract.py         |   1 +
 backend/app/services/source_qa_service.py          |   3 +
 .../services/structured_table_result_service.py    |  56 ++++++++-
 backend/app/services/tool_loop_budget.py           |  53 +++++++-
 .../tool_runtime/assets/tool_runtime_helper.py     |  12 +-
 .../services/tool_runtime/bound_document_input.py  |  15 +++
 .../app/services/tool_runtime/document_delivery.py |  49 ++++++++
 backend/app/services/tool_runtime/file_tools.py    |   5 +
 .../services/tool_runtime/reference_data_tools.py  |  24 +++-
 backend/app/services/trace_view_service.py         |  15 +++
 backend/tests/unit/test_author_result_service.py   |  27 +++++
 backend/tests/unit/test_authoring_form_trial_pg.py |  14 +++
 backend/tests/unit/test_batch_report_service.py    |  26 ++++
 backend/tests/unit/test_bound_document_delivery.py |  69 ++++++++++-
 .../unit/test_document_section_attempt_cap.py      |  30 ++++-
 backend/tests/unit/test_document_sections.py       |   9 ++
 .../tests/unit/test_general_workflow_v2_runtime.py |  16 +++
 .../tests/unit/test_record_per_object_fanout.py    |  25 +++-
 backend/tests/unit/test_record_skill_input.py      |  49 +++++++-
 backend/tests/unit/test_reference_data_tools.py    |  11 ++
 backend/tests/unit/test_table_check_items.py       |  19 ++-
 backend/tests/unit/test_table_output_truncation.py |  10 ++
 .../unit/test_tool_runtime_dispatch_helper.py      |   6 +
 backend/tests/unit/test_tool_runtime_file_tools.py |  31 +++++
 frontend/src/components/chat/ChatView.tsx          |   2 +
 .../components/chat/SourceQaSources.dom.test.tsx   |  13 ++
 frontend/src/components/chat/SourceQaSources.tsx   |   2 +
 .../src/components/result-view/AuthorResult.tsx    |   2 +
 .../components/result-view/BatchResultTable.tsx    |   3 +-
 .../src/components/skill-run/BatchReportCard.tsx   |   2 +
 .../skill-run/CheckCompletion.dom.test.tsx         |  77 ++++++++++++
 .../src/components/skill-run/CheckCompletion.tsx   |   2 +
 .../src/components/skill-run/RunResultRenderer.tsx |   6 +-
 .../SkillRunsBoardPage.permissions.dom.test.tsx    |   4 +
 .../components/skill-run/SkillRunsBoardPage.tsx    |  26 ++++
 frontend/src/lib/api.ts                            |   6 +
 frontend/src/lib/check-result-completion.ts        |   2 +
 scripts/runtime_execution_budget_baseline.py       |  18 ++-
 60 files changed, 1504 insertions(+), 120 deletions(-)
```

未跟踪文件（15个；任务清单共75条路径，保留原stash备份）：

```text
backend/app/services/run_completion_sql.py
backend/app/services/runtime_limit_visibility.py
backend/tests/fixtures/runtime_limit_history.json
backend/tests/unit/test_run_completion_sql.py
backend/tests/unit/test_run_limit_visibility_local_smoke.py
backend/tests/unit/test_runtime_limit_visibility.py
frontend/src/components/skill-run/RuntimeLimitNotice.tsx
frontend/src/lib/runtime-limit-visibility.ts
scripts/run_limit_visibility_local_smoke.py
tasks/execution-limits-audit-2026-11-04.md
tasks/medication-review-recreation-2026-11-04/ordinary-root-cause-evidence.json
tasks/run-limit-visibility-implementation-2026-11-04.md
tasks/run-limit-visibility-plan-2026-11-04.md
tasks/run-limit-visibility-readonly-2026-11-04.sql
tasks/run-limit-visibility-rebase-paths-2026-11-04.txt
```
