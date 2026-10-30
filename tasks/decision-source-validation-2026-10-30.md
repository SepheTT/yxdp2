# Decision 出处校验诊断与修复（2026-10-30）

工作区 `yxdp2-wt-decsrc`，分支 `fix/decision-source-validation`，基线 `0d13ed5f0`。目标：修复本次真实交付出处的误拒绝，继续拒绝伪造、跨运行、未知通道、未发送和越界引用，不改变事实值或业务规则。

运行 `55fb95bc-f471-4efb-9ec8-6f4fd48d1057`。生产 PG 连接强制 `default_transaction_read_only=on`。未读取 .env/secrets、未调用真实模型、未写主检出、未重启服务、未改 node_modules 链接、未提交/推送/部署。测试使用隔离测试数据库和临时目录。

## 诊断结论

从 trace、output_object.decision.input_audit.reported 取回原提交。snapshot 中 value 已被清空，不能把它当作原提交。使用文档 IR 和生产章节读取函数离线重建 32 次读取：首次 search 的 10 个回执加上章节读取的 256 个，合计 266，与 trace 相符；逐次核对 800 字符预览中存留的 ref/chunk 定位。只重建本次读取，未把文档剩余尾部算作已读。

用基线 HEAD 的 DecisionSession 生产函数重放，全部 58 个 accepted_facts 与已落库结果完全相同：36 unreadable、16 incomplete、6 value。

直接失败层：35 项 source_valid 失败，1 项 Fact.model_validate 失败。35 项包含 65 条 sources（64 次 KB 引用、1 次 run_input 引用），52 个唯一 ref，其中 51 个为章节回执。引用的 KB ref 均已登记，KB 工具通道也在白名单内。

| 互斥分类 | 项数 | 代表样例 | 修复后的原提交 |
|---|---:|---|---|
| 交付状态漏记，引文已逐字匹配 | 28 | disease_severity / src28，适应症整段 | 恢复原提交状态 |
| 交付状态漏记，同时引文含省略号 | 5 | ven / src28：原发性高胆固醇血症……和混合型血脂异常的成人患者 | 分段匹配后恢复原提交状态 |
| 交付状态漏记，同时改写数学记号 | 2 | elderly / src122；pk / src136、src138 | 继续拒绝，记录引文不匹配 |
| 事实格式不合规 | 1 | adr_severe 提交 status=no_data | 继续拒绝，记录非法 status |

纯空白差异 0 项；全半角或普通标点替换 0 项；编号未登记 0 项；通道不被接受 0 项；run_input 未登记 0 项；引文超出本次已交付范围 0 项。16 个 status=value 的原报值均符合对应类型/选项；格式错误发生在 status，而非 value。

数学记号差异：elderly 将 IR 的 `\geqslant` 改成 `≥`；pk 将 `V_{ss}` 改成 `Vss`、`t_{1/2}` 改成 `t1/2`。本次只允许空白和省略号，不新增数学、全半角、标点或语义等价转换。

工具链核对：

- read_skill_kb_section 已由 `_build_generic_kb_receipt_minter(...preserve_delivery_window=True)` 登记 registry 和 delivery_windows。普通文本 decision 路径没有记录 returned/input_sent，窗口停在 prepared；source_valid 却优先 resolve_window，因 actually_sent=false / sent_ranges=[] 拒绝章节出处。
- search_skill_kb 已登记 knowledge_receipt_registry，通道受 `_basis_ref` 接受。原提交没有引用 search 的 src1..src10。修复后 decision 使用同一 registry 的 windowed_delivery，搜索也受实际发送边界约束。
- read_drug_label 本次返回 result_count=0，reason_codes 为 label_unconfirmed/no_drug_label，没有可引用回执。已有数据包通道 read_drug_label、本院确认卡通道 confirmed_label 均在白名单；无需改工具登记代码。其生产适配器测试及 decision 正反例已覆盖。
- run_input 已在 DecisionSession.__init__ 登记 self.materials。ven 引用的“替代药：依洛尤单抗”匹配当前输入；原 all(source_valid) 在前面的 src28 失败后短路，整个 fact 失败不能归因于 run_input。

## 36 项逐项结果

以下基线接受状态全部为 unreadable。ref 省略共同后缀 `-b5b16ae0cf16`。恢复原状态不代表模型已查明临床事实。

| input_id | ref | 原提交 status / value | 核对情况 | 修后状态 |
|---|---|---|---|---|
| disease_severity | src28, src62 | incomplete | 逐字匹配；交付状态漏记 | incomplete |
| ven | src28, run_input | incomplete | 省略号各段逐字匹配；交付状态漏记 | incomplete |
| guideline | src155 | incomplete | 逐字匹配；交付状态漏记 | incomplete |
| efficacy_primary | src154, src151 | value / true | 逐字匹配；交付状态漏记 | value |
| efficacy_secondary | src156, src162 | value / true | 逐字匹配；交付状态漏记 | value |
| efficacy_data | src151, src185 | value / true | 逐字匹配；交付状态漏记 | value |
| adr_moderate | src67, src68, src69, src94 | incomplete | 省略号各段逐字匹配；交付状态漏记 | incomplete |
| adr_severe | src94, src98 | no_data | 引文逐字匹配；status=no_data 非法 | unreadable |
| children | src54, src120, src141 | absent | 逐字匹配；交付状态漏记 | absent |
| elderly | src56, src122 | value / "allowed" | src122: ≥ / \geqslant 不同 | unreadable |
| pregnancy | src112, src114 | incomplete | 逐字匹配；交付状态漏记 | incomplete |
| lactation | src116, src118 | incomplete | 省略号各段逐字匹配；交付状态漏记 | incomplete |
| liver | src58 | incomplete | 逐字匹配；交付状态漏记 | incomplete |
| kidney | src60 | incomplete | 逐字匹配；交付状态漏记 | incomplete |
| interaction | src124, src125 | value / "none" | 逐字匹配；交付状态漏记 | value |
| no_three_toxicities | src199, src200, src198, src202 | incomplete | 逐字匹配；交付状态漏记 | incomplete |
| no_special_warning | src109, src106 | value / false | 逐字匹配；交付状态漏记 | value |
| black_box | src109 | incomplete | 省略号各段逐字匹配；交付状态漏记 | incomplete |
| mechanism | src195 | value / "clear" | 省略号各段逐字匹配；交付状态漏记 | value |
| pk | src134, src136, src138 | value / "complete" | src136/138: Vss、t1/2 改写 IR 记号 | unreadable |
| tcm_trial | src21 | absent | 逐字匹配；交付状态漏记 | absent |
| tcm_experience | src21 | absent | 逐字匹配；交付状态漏记 | absent |
| tcm_theory | src21 | absent | 逐字匹配；交付状态漏记 | absent |
| composition | src20, src24 | value / "both" | 逐字匹配；交付状态漏记 | value |
| packaging | src30, src207, src45 | incomplete | 逐字匹配；交付状态漏记 | incomplete |
| noniv_form | src33, src30 | value / "injection" | 逐字匹配；交付状态漏记 | value |
| dose | src45, src56 | value / "fixed" | 逐字匹配；交付状态漏记 | value |
| frequency | src45 | conflict | 逐字匹配；交付状态漏记 | conflict |
| noniv_time | src45, src46 | value / "any" | 逐字匹配；交付状态漏记 | value |
| noniv_convenience | src38, src233 | value / "trained" | 逐字匹配；交付状态漏记 | value |
| storage_temperature | src204 | value / "cold" | 逐字匹配；交付状态漏记 | value |
| storage_no_light | src204, src205 | value / false | 逐字匹配；交付状态漏记 | value |
| shelf_life | src209 | value / "m12" | 逐字匹配；交付状态漏记 | value |
| origin | src214, src212 | incomplete | 逐字匹配；交付状态漏记 | incomplete |
| company_rank | src221 | incomplete | 逐字匹配；交付状态漏记 | incomplete |
| global_markets | src214, src212 | incomplete | 逐字匹配；交付状态漏记 | incomplete |

33 项恢复：14 value、14 incomplete、4 absent、1 conflict；3 项仍 unreadable。全部 58 项变为：20 value、30 incomplete、4 absent、1 conflict、3 unreadable。增加的 14 个 value 保留原报值；没有把 incomplete/absent/conflict 猜成有值。测试中显式把 elderly、pk 的 quote 换回已交付原文后，两项可通过；原 no_data 仍拒绝。

## 根因代码与改动

以下为基线 `0d13ed5f0` 行号：

- decision_runtime_service.py:154–163：ref 在 delivery_windows 时优先核对 sent_ranges/resolve_window；文本路径未更新这些状态。136–142、178–185：只允许连续原样引文。223–226：Fact 格式错误也转 unreadable。232–234：所有出处拒绝被合并成一句原因。
- deep_agent_tool_runtime_service.py:2689–2695：章节回执开启 preserve_delivery_window。5977–5981：只有 table_rows / record_input 记录 returned，文本 decision 缺交付观察者。4951 的 loop_budget.input_sent 现有边界可复用。
- knowledge_source_projection_service.py 的 prepare_window / return_window / send_window / resolve_window：准备、返回、实际发送是不同状态，只允许实际发送区间被引用。
- patient_record_result_contract.py:287–314：search_skill_kb / read_skill_kb_section / confirmed_label 已在白名单，read_drug_label 属于 REFERENCE_DATA_TOOLS；此文件未改。

改动文件：

1. backend/app/services/decision_runtime_service.py：按原文顺序逐段匹配，限空白和……/...，保留原始字符坐标及已交付范围；复用已有 DocumentDelivery；窗口补验所属运行、用途和白名单通道；原因保存在 input_audit.degradation_reason，并附逐出处 source_errors；schema 明确五种状态及各类值格式。
2. backend/app/services/deep_agent_tool_runtime_service.py：为没有 record/table 消费者的 decision 文本运行绑定交付观察者、记录工具返回；提示明确 no_data 非法。其他运行仍使用原交付消费者。
3. backend/tests/unit/test_decision_runtime.py：现有窗口测试补齐真实 reference 回执的通道、用途和宿主元数据。
4. backend/tests/unit/test_decision_sources.py：新增 10 个测试，覆盖原 40 项回放、仅提交补救轮、历史压缩、真实工具循环，以及伪造/跨运行/未知通道/未发送/越界/截断标记/值格式/病历原始坐标。模型均为 fake。
5. backend/tests/fixtures/decision_source_replay.json：原提交及公开原文摘录，去除账号、技能版本、物理文档标识、表单和评分标准，token 替换为 replay。
6. 本报告。

原因已记录在结果对象 input_audit，供结果页消费。本次未改前端；现有页面仍显示概括状态，未新增原因详情 UI。

## 验证

完整 test_decision*.py：

```text
----------------------------------------------------------------------
Ran 177 tests in 27.594s

OK
```

完整日志：[decision-source-verified.log](/private/tmp/decision-source-verified.log)。

受影响的交付、回执、引用和指纹测试：

```text
----------------------------------------------------------------------
Ran 173 tests in 3.831s

OK
```

完整日志：[decision-source-affected.log](/private/tmp/decision-source-affected.log)。

章节/搜索/说明书适配器测试：

```text
----------------------------------------------------------------------
Ran 42 tests in 0.703s

OK
```

完整日志：[decision-source-adapters.log](/private/tmp/decision-source-adapters.log)。

全部 392 个测试通过（177 + 173 + 42），无 skipped。完整 decision 基线修改前另有 167 项通过。

测试命令使用干净环境 `env -i PATH=/opt/homebrew/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 TEST_ISOLATION_REPORT_DIR=/private/tmp/<suite>`，解释器为只读复用的 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`。

```sh
python -m unittest discover -s backend/tests -t backend -p 'test_decision*.py' -v
python -m unittest backend.tests.unit.test_bound_document_delivery backend.tests.unit.test_grounded_document_delivery_contract backend.tests.unit.test_knowledge_source_projection_service backend.tests.unit.test_reference_data_tools backend.tests.unit.test_skill_tool_loop_budget backend.tests.unit.test_generic_kb_marker_grounding backend.tests.unit.test_patient_record_result_contract backend.tests.unit.test_runtime_capability_catalog_acceptance -v
python -m unittest backend.tests.unit.test_general_skill_kb_section_and_repeat backend.tests.unit.test_search_skill_kb_tool_builder backend.tests.unit.test_l7_label_sections -v
```

`git diff --check` 退出码 0、无输出。真实试跑只做离线回放，不表示真实模型重新试跑或浏览器验收已经通过。

从 runtime_capability_catalog_service.py 用 AST 读取 dependency_paths 的 29 个文件，逐文件与 HEAD 做 SHA-256 比对，改动数为 0。包括 patient_record_result_contract.py 在内均未改。未刷新能力指纹、修改 capability 数据或重跑 8 项病历能力。

Now：本次出处校验修复、原提交离线回放及受影响测试。Later：真实模型重新提交剩余不合规事实、结果页消费原因详情，本次均未执行。Not needed：改评分标准、数学记号等价化、全局证据协议改造或修改 29 个指纹依赖。


READY：本次出处校验修复及离线验收完成。
