# 病历先读事实：检查执行层诊断与方案（2026-10-14）

**verdict：PLAN_READY（供 Claude 审方案；不是 IMPLEMENTATION_READY、业务验收通过或发布许可）。**
本次 s1/s4 完整试跑均低于 300 秒，质量分别 0/2、1/4。核心问题是事实已存在且关键部分已送达，但输入/报告合同不一致、引用未覆盖分析中的事实，以及模型把医嘱时刻当实际给药时刻。只缩短原文不能闭合问题。

## 1. 冻结目标、范围与执行证据

目标：上传 PDF 与院内结构化病历共用现有事实 schema 与 `skill_loop_v1` 执行层；s1 两项、s4 四项和工程验收全部通过，单份从正式启动至终态 ≤300 秒。只做本任务第 2 步的检查消费层，不改 HIS 映射、导入、快照或事实生产；不增加检查项小包/逐药子运行，不改全局模型、服务或发布策略。

本段只诊断并写方案。遵守根 AGENTS.md 的 Decision and Execution Standard，已读两份优先开发/架构文档、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 与能力来源索引。判断权限来自固定验收对照：品种/疗程必须形成问题；首剂实际给药时间缺失、儿童剂量资料缺失必须保留人工缺口。不是新的临床金标，也不自动批准药师结论。

- worktree/branch：`yxdp2-wt-factsfirst` / `feat/record-facts-first-check`。初始/末尾 HEAD 与本地 origin/main 为 `9064b3013196bc769b1c30e8dbf3db7a19c8b87c`；未 fetch 或做 Git 写操作。原有 `.codex-out/` 未读取/改动。
- 本机 API 8000 的 cwd 为主 checkout；主 checkout HEAD 同 SHA。真实诊断进程使用主 checkout 的现有 backend Python、配置和业务库；10 个关键执行文件与 worktree 的 SHA256逐一相同，见配套 JSON `runtime_source_checks`。未重启任何服务。
- 固定 skill：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`。复用验收基线未发布版本 `f0f88c90-baaa-42c7-84ad-582da74d57c4`，`deep_agent/tool_runtime_v1`、`record_reading_contract=skill_loop_v1`。无新版本、无发布、无审批。
- 当前唯一发布版本仍为 `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`，存量配置没有读取合同；不能把“新保存默认”说成“旧默认入口已迁移”。`material_blocks/templates.py:normalize_material_config`（158–169行）证明新 encounter 版本默认 skill_loop_v1，历史读校验不升级版本。
- #870 已在 HEAD 的祖先链：`0c3f2818d` / `1b01cc26f`，provider cached token 已审计。per-object/packet 代码仍存在，不能因为用户已放弃方案就声称代码已删除；本次未走它。
- 登录只使用进程环境 STUDIO_USER/STUDIO_PASS；HTTP登录后不保存/打印凭据。业务连库只使用现有 get_settings/get_conn，取证连接 `SET TRANSACTION READ ONLY`。未直接读任何环境/秘密文件、未 SSH/SCP、未调用被禁模型/端点。首次读取旧 step4 文档时，末尾历史命令的连接字符串被工具输出带出；此处不复制，后续不读取/输出这类历史命令。
- 用 `stream_skill_run` 的现有 Studio preview 参数（`source=skill_studio_preview`、`run_purpose=studio_eval`、`lifecycle_enforcement=allow_non_active`、同原 encounter/focus）执行，完整消费 stream；不把 HTTP结束/DB success 当业务成功。
- 诊断进程仅包装 `_call_llm_with_tools` 统计请求长度/hash/usage，原函数仍负责模型解析、授权、工具、校验与保存。每次调用前只读确认现有精确目标 qwen3.8-27b，无路由写入。额外预检增加少量数据库开销，墙钟包括该开销。
- 首次 staging 写主 checkout 被 workspace 沙箱拒绝，留下 s1 `166bde80-bf0b-4834-9c41-66a7daf59107`、s4 `d4c5aacf-ad3c-4b5c-9809-d3cba276159f` 两个 failed 启动记录，均零模型调用。随后仅给诊断进程设置 `SANDBOX_STAGED_DIR=/tmp/record-facts-first-staged`，完成各一次完整试跑；不删失败历史。
- 只读复核脚本：`scripts/dev/record_facts_first_diagnosis.py`。配套证据：`record-facts-first-check-evidence-2026-10-14.json`（身份、计数、区间、hash、usage、结构化错误；不包含请求/病历正文、口令或连接串）。临时执行包装器 `/tmp/record-facts-first-live.py` 的 hash 已记录；它会创建试跑，不是只读脚本，不纳入仓库交付。

验收参考 worktree 中缺失，已亲自从主 checkout 同名 `tasks/platform-capability/record-merge-acceptance-reference-2026-10-08.md` 读取；step4 报告从当前 worktree读取。不会用 step4 的旧代次结果代替本次实测。

### 当前代次与固定输入

| 样本 | encounter/version | 本次事实代次 | 旧报告事实代次 | 不变的 parse/structure |
|---|---|---|---|---|
| s1 | `92c20642-c4de-40d4-ad2b-a904c1d168d3` / `6ea3cfa0-8ce0-48b3-a92b-de17d1631d59` | `5aab193e7cb9440881a241c3f2d7006b` | `1cdcf1fc0a884809bb52a8bf079a8df5` | `6d93a2b6-a3bc-4ef4-8091-4b3be612853c` / `b6029df582214767a2a8f60aef67fa10` |
| s4 | `00a594b9-7e1e-45a7-8cc0-e00202f6bbbf` / `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2` | `e32dc15e6203486ab3f52c77312e910c` | `295918b1dd7c4d90b5cb625d914ef711` | `21a092e6-6d0b-4266-8ccb-52ad28538e81` / `ca32a3eca46845eab672704755321fde` |

两代次均 published、ruleset `patient_record_facts/34`，version revision=2。本次绑定 JSON 精确冻结了上述代次。医嘱投影分母仍为21/8（不是原始药事实109/102）。

## 2. 完整真实实测与逐项评分

s1 run **`c7796212-8ce4-42c6-872b-59c0121cd170`**；s4 run **`67f8ec8d-b4a4-4033-ac91-dc1f2f55e8e8`**。下文 trace 位置均是 `general_runs.agent_trace_json.steps[i]`（0起始）；输出为 `output_object_json`。JSON证据 `runs[0]`/`runs[1]` 保留同索引。

| 样本 | 墙钟总耗时 / DB运行耗时 | 模型调用 | prompt / completion token | cached prompt token | 模型HTTP累计耗时 | 最终台账 / 业务评分 |
|---|---:|---:|---:|---:|---:|---|
| s1 | 75.847 / 75.082秒 | 5 | 289,499 / 5,993 | 162,176 | 67.660秒 | 21 not_checked；0/2 |
| s4 | 231.654 / 231.593秒 | 5 | 298,252 / 3,255 | 93,184 | 220.475秒 | 8 not_checked；1/4 |

每次均为 `llm_call_audit.task_name=patient_record_skill_run`、qwen3.8-27b、HTTP200、retry_index=0；audit_call_id逐一在证据中。两份 `status=success`、analysis_completion/ledger_status均partial，不等于完成检查。

| 项 | 验收期望 | 本次最终结果 | 得分 |
|---|---|---|---|
| s1-1 | 无抗菌药，按本次完整医嘱说明不适用/范围外 | 识别无抗菌药，但作为“需确认遗漏”的issue/无事实引用附注；假造f1引用被删，未形成合格的清单范围结论。未把某一非抗菌药错误认成抗菌药 | FAIL 0/1 |
| s1-2 | 21条逐条不适用或具体原因，不能全部未检查 | 模型21条均写not_applicable；校验后21条全部not_checked | FAIL 0/1 |
| s4-1 | 三代头孢品种选择问题，引用头颈经皮肤手术条款、未见升级指征 | I1提出不合理，但引入“恶性肿瘤Ⅰ类切口”类比并自行推翻病历Ⅱ/甲分类，患者分析有未引用量/时间，最终需人工、无有效台账问题 | FAIL（已检出但不合格）0/1 |
| s4-2 | 清洁-污染预防≤24小时，持续至术后第3天是问题 | I1指出超24小时，但主论证按清洁Ⅰ类改写，最终病历分析部分未核对、台账无duration问题；不是完全没提疗程 | FAIL（已检出但不合格）0/1 |
| s4-3 | 医嘱时间不是实际给药，首剂时机需人工 | I1直接用医嘱时刻与手术时刻推算2.5小时、判断偏早。全报告“待审核”不替代这项的事实缺口 | FAIL 0/1 |
| s4-4 | 1.5g/29kg约52mg/kg；无对应资料则需人工 | I1保留剂量约51.7mg/kg、资料未返回具体标准、需人工；没有判剂量合理 | PASS 1/1（仅保留人工；未证明全部资料确无条款，台账仍失败） |

### 每轮真实输入构成

“原文”是请求JSON中带患者source_ref的text字段实际字符数（重复出现则重复计）。“事实”是 fields 的JSON序列化长度及药物投影行去除原文/出处后的JSON长度，包含导航字段，**不是已核验临床事实token数**。分母为 messages+tools 的序列化字符长度，其他部分为系统/Skill、ID/来源元数据、导航、KB、历史工具等。provider只给整次token，不能把字符比例冒充精确token拆分。计数函数/hash及provider整次usage保存在证据；第5次均为预算收尾、tools=[]。

| 样本/轮 | 请求字符（messages+tools） | 病历原文字符/比例 | 整理字段JSON字符/比例 | prompt/completion token | cached token | 包装调用秒 |
|---|---:|---:|---:|---:|---:|---:|
| s1/1 | 112,042 | 5,724 (5.1%) | 21,329 (19.0%) | 52,609/90 | 0 | 8.143 |
| s1/2 | 116,849 | 5,784 (4.9%) | 21,329 (18.3%) | 54,545/44 | 51,584 | 1.765 |
| s1/3 | 124,852 | 5,856 (4.7%) | 21,329 (17.1%) | 58,623/63 | 53,248 | 1.978 |
| s1/4 | 133,161 | 6,211 (4.7%) | 21,329 (16.0%) | 62,888/62 | 57,344 | 2.018 |
| s1/5 | 127,398 | 6,211 (4.9%) | 21,329 (16.7%) | 60,834/5,734 | 0 | 53.908 |
| s4/1 | 90,750 | 2,982 (3.3%) | 8,670 (9.6%) | 41,343/121 | 0 | 11.984 |
| s4/2 | 115,102 | 2,982 (2.6%) | 8,670 (7.5%) | 54,433/113 | 39,936 | 3.738 |
| s4/3 | 133,554 | 2,982 (2.2%) | 8,670 (6.5%) | 63,819/60 | 53,248 | 2.814 |
| s4/4 | 145,860 | 2,982 (2.0%) | 8,670 (5.9%) | 70,353/67 | 0 | 10.591 |
| s4/5 | 140,099 | 2,982 (2.1%) | 8,670 (6.2%) | 68,304/2,894 | 0 | 191.530 |

s1首轮病历原文仅5.1%、字段19.0%；s4首轮3.3%、字段9.6%。剩余字符不能一概称原文。s1初始medications块42,527字符、original_pages块15,663、catalogue10,945；s4分别17,270、15,830、16,010。参考资料/历史不断追加使s4 prompt41,343→70,353；最终tools变化后cached=0。只有一次样本，无法区分最终调用191.5秒中的排队、prefill与decode，不能据token数量保证线性提速。

### 工程验收

| 项 | s1 | s4 | 判定与限制 |
|---|---|---|---|
| 绑定/身份 |110回执，跨run/encounter/version/parse/actor=0；接受29条病历引用 |107回执，跨身份=0；接受5条病历引用 |本次实际正向链通过；非对抗隔离测试 |
| 用药枚举/交付 |21/21 |8/8 |初始 material_model_delivery里的完整药表分母通过 |
| 全部对象导航 |151/151非药对象；has_more=false |176/209；has_more=true但本轮未翻页 |s4“导航100%”不通过。药表100%与全对象导航须分报 |
| 已接受病历引文 |29/29字面/hash/身份合格，29/29在actual-send区间 |5/5合格且在actual-send区间 |独立用现有valid_subset复核；候选来源不计引用成功 |
| 已接受指南依据 |2/2真实交付source_ref、当前secret下HMAC通过 |5/5（含重复引用）通过 |`_delivered_basis`实际执行裁剪至交付原文；本轮配套脚本独立查delivery membership/身份/seal，不把seal本身称完整的临床依据证明 |
| 病历编号进指南依据 |0 |0 |通过 |
| 局部失败 |f1引用失败仅删该事实；2条issue仍保留，运行不整份失败；每条台账各自失败 |issue保留；8个unknown_entry_id各自导致补缺 |局部降级实际可见；并未新增故障注入，不能声称所有故障类型已验收 |

## 3. 不合格项的可定位因果链

1. **消费合同不同步，非“没整理事实”**。`skill_input.py:skill_report_prompt`是精简独立提示，没有完整`patient_record_result_contract.report_prompt`里的category_code、整药not_applicable不可带dimensions、notes与issues边界及药级/维度枚举。s1 steps[18].draft.ledger已有21条不适用；steps[20].ledger_errors每条是`not_applicable_category_invalid`+`whole_drug_exemption_with_dimensions`。s4 steps[21].draft.ledger给`m_...`作为entry_id、药级checked；steps[23].ledger_errors是unknown_entry_id。真实表的entry_id没有m_，m_是患者fact_id。模型交付已使用事实和药表，但输出跟宿主校验不对齐。
2. **清单范围说明引用错误**。s1 steps[18]草稿fact f1（非宿主交付事实）；steps[20].rejections定位facts[0] `PATIENT_RECORD_SOURCE_INVALID`+`record_evidence_missing`。output.summary_notes的无抗菌药说明fact_ids为空；因此说明不能承担完整医嘱范围证明。修复应把完整清单/各药源行与已送达fact_id绑定，不能把导航ID升格证据。
3. **关键事实已整理且交付，模型仍错误使用**。s4 facts代次中有手术/切口（occurrence `1:3`、`20:0`、`20:5`）、体重（`145:16`/vital `133:2,133:3`）、目标医嘱（`112:4`,`116:5`）。steps[10].fact_ids含`procedures_1-3`、`basics_145-16`和两条`m_...`；output.I1引用这四个事实，原文Ⅱ/甲和术后停药日期实际交付。I1仍改写切口分类、把order.start_time推算给药时机。这不是事实缺失；不允许以自动补出“实际给药”解决。
4. **分析正文所用事实未完整引用，已被证据层降级**。s4 output.issues[0].unreferenced_mentions有2个time、3个quantity，I2有2个time、2个quantity，record_evidence_status=partial、evidence_floor_verdict=需人工。I1品种/疗程虽然被说出，未成为合格结论；没有指南依据拒绝（steps[23].rejections=[]、basis_status=source_verified），不能误归因为指南引用被删。缺的手术时刻等可在现有原文导航补读，必须引用对应事实或明确缺口。
5. **冗余历史触发累计预算收尾，不是时间/输出截断**。两份均第4轮后 `cumulative_input_cap`（s1 steps[4]、s4 steps[5]）。C=360,000、S=100,000，已估输入245,925/245,105；下一轮估输入再加100,000收尾预留超过C。第5次finalize的finish_reason=stop，没有length截断；max_attempts=8尚未耗尽。s4连续5次实际KB补检索并加长历史（steps[0..4]），多于默认预取3次；不能说事实缺失导致这些调用。保留预算门，不提高全局C来掩盖冗余。
6. **覆盖分母混入无需判定的导航对象**。s1 steps[19]为172对象/51已交付，s4 steps[22]为217/44（以证据中的coverage计数为准）；`RecordSkillInput.finish`把任一未读导航对象计入incomplete。已枚举文书/事实不是已需检查事实，也不是已查检查项。新分支保留真实“原文未读”状态，但完成度由必要输入缺口和实际药表/检查状态决定，不要求每个可导航的历史事实都读原文；不能反向把未读项标已查。
7. **结构化来源的生产完整性是独立依赖**。本机HIS full版本`7e68b798-26d6-4bb7-a74d-20d61f598da9`、generation`219c9ae39fb540b399cb9c3af9016bb9`有205事实（基本92、诊断20、药77、检验1、检查4、生命体征11），procedure=0，体重/身高/切口本次字段搜索0。另两个readable_only版本没有事实代次。只读`facts.current/list_facts`已验证返回这些状态与snapshot locator。无法由消费层制造缺失事实；由并行HIS任务补齐，未证明其分支已并入。

## 4. 两种来源当前实际交付差异

共用owner：`patient_record_run_context.bind_run/start_run_context`冻结generation/directory/parse/version；`patient_record_facts_storage.list_facts`读取同八维字段；`patient_record_slim_tools.records`提供fact_id/fields/quality及detail来源，但`citation_eligible=false`；`patient_record_medication_tool.load_list`固定代次枚举医嘱/出院药，参考分区不自动算主药表；`RecordSkillInput→Preparation/DeliverySet→patient_record_result_contract`做同一报告和实际送达校验。

| 项 | PDF | mda_medcase | 是否应共用 |
|---|---|---|---|
| 整理字段 |八维facts，体重可能同时在basic/vital，诊断/手术存在同名多次 |同schema的结构化行；readable_only可能无generation |统一消费；保留来源质量/断言/日期/缺口，不按来源猜值 |
| 原文 |物理PDF unit的full_text/table_text，page/row/绝对字符范围 |不可变snapshot detail原文，page_no=null、unit/manifest/detail locator |阅读/receipt入口共用，定位实现分开 |
| 导航 |文书类型、页段、fact/read_ref、药entry源页 |文书、unit/detail_ids，locator可回放院内明细；拒绝PDF page参数 |统一文书/事实导航行，不伪造页码 |
| 身份冻结 |file hash、parse、structure、generation、版本revision |以上加manifest_ref、source_manifest、expected_detail_count等 |共用权限/版本门；HIS额外locator/manifest校验必须保留 |
| 引用认可 |原文回执且actual-send范围内 |snapshot full_text回执且locator/原文字面/manifest一致 |共用actual-send与局部失败，分别验证物理页或快照原文 |

`patient_record_runtime_source.receipt_provenance`对HIS citable来源要求full_text和精确定位；不能直接把classification_excerpt移植成可引用HIS事实。`patient_record_versions.processing_view`的HIS classification显示目前有独立表现，但它不是检查工具消费事实的owner，本任务不改UI。

## 5. 拟实施的最小方案

**维持现有skill_loop_v1、material_plan、prepared_materials、patient_record_report；不造每个检查项一个小包或新Agent协议。** 在现有material_plan加入一个版本级、默认off的`prefer_facts`声明，只对批准的新试跑草稿启用；旧存量合同/报告不重算。字段仍是patient_record_fact_schema.py，不改schema。该新增声明属于现有input adapter的选择开关，不是新runtime/服务。

### 5.1 交付先事实、出处按需回读

- 先用冻结generation读完整药entry清单与所声明维度的事实，发紧凑`items/fields/fact_id/quality`及entry_id。`entry_id`与`fact_id`两个独立字段同列显示；facts引用fact_id，ledger引用entry_id。不复制长来源元数据/术语说明到每条药物上。
- 保留同一事实的断言、日期、来源角色、质量与冲突；将同一字段的重复出处收为定位列表，不把不同日期/数值/否认变成同一事实。术前/术后医嘱entry仍分开；不改生产层去重。
- 默认取消`record.original_pages`的整段预取。字段来源已经带有可定位fragment时，宿主从冻结源**只读、核字面**，组装最小证据行/片段并复用现有read_original回执注册；相同unit/区间重叠只交付一次。整张表的表头+相关完整行保留，不能在药名附近截去剂量/停药/否认/切口等级。
- 事实字段供组织推理；**被引用的事实仍要有实际交付的原文片段**。证据片段是原文，不因为放在事实行旁就算结构化真值。全段原文仅在需新增引用、查文字理由/冲突/低质量、核操作时刻等场景补读。此处“先事实”不是允许无原文引用的事实。
- 来源无唯一可核对区间、字段来自metadata而源正文没有字面、needs_review/冲突时，该字段保留candidate/缺口；不强行生成可信回执。走现有read_ref/unit/continuation补读；读不到只降依赖该事实的项。
- 完整药表、每药至少一个源定位和全目录导航是不可丢弃输入。保留可导航未读原文的真实状态，但不因无关原文未读把已完成检查整体降级；必要输入/证据未送达仍明确未查。收紧导航结构，源码定位留宿主，以read_ref请求回读；同页导航合并但不丢文书入口。若总输入仍容不下，明确分页且在本次执行中完成必需导航页，不能只留下has_more就标100%。无事实代次时保留原文导航+显式classification_unavailable，不把“0事实”当“无诊断/无药”。

### 5.2 引用与结果消费统一

- `skill_report_prompt`直接组合已有`report_prompt/report_shape`和Skill专业说明，去掉相互冲突的平行精简合同。输出保留简短问题/推理/建议、fact_ids和basis_refs；不复制病历原文，宿主补齐原文引用。
- 发出事实时保存`generation+occurrence→fact_id→record_refs`的宿主映射。模型可引用已交付的fact_id，宿主展开其已交付record_refs；若模型显式给了错误来源/区间，不自动修复。现有DeliverySet.input_sent确认真实HTTP请求之后才激活，不在检索、预取或mark_returned阶段授权。
- 统一正确的entry_id、category_code、dimension verdict与Issue编号。s1无目标药写范围说明并逐药`outside_requirement`，不给无目标药编造问题；s4品种、疗程的维度引用实际issue，时机/剂量保留独立缺口。不能用整体partial覆盖掉两条已发现问题。
- order.start_time保留医嘱语义；只有明确给药记录才能作实际给药。来源绑定算术已有`RecordSkillInput.calculate/calculate_record_values`（skill_input.py:338–424）；它要求已交付source_ref/subrange/字面值/单位，返回公式与缺口。本次模型未调用此工具，不新建计算引擎。原文切口等级不改写，无法解释则并列人工；剂量计算与时长必须沿用现有确定性来源绑定计算，若该轨没有相应计算结果，则不生成模型计算的硬结论。上述约束写进共用输入/报告说明，专业品种标准仍来自原Skill+绑定资料，不能加s4专用硬编码规则。
- 保持`_record_ref/valid_subset/DeliverySet.allows`和`_delivered_basis`为证据门；HIS仍走receipt_provenance，原文source_ref不能进入指南basis_refs。删一条不合格依据仅降该项，保留已核对患者事实支持的问题及明确原因。不得为让分数通过放宽身份、字面、否认、actual-send或指南授权。

### 5.3 控制轮次与5分钟：先报实测，不报虚假保证

当前75.8/231.7秒已达时间指标；必须把它与质量同时保住。首轮默认材料与一次必要补读/资料检索后提交报告，正常目标≤3次模型调用；缺口继续保留而不是为了缩时判无问题。只有明确缺的新出处才追加检索，预取已有同一出处/主题不重复读取。检索仍在原绑定scope内，不扩大资料范围，不增加模型。

| 动作 | 依据 | 可量化的本次成本/可能节省 | 本阶段必要性 |
|---|---|---|---|
| 修正消费合同与ID |s1 21条格式拒绝；s4 8个ID错误 |直接减少业务失败；目前不能量化节省秒数 |Now：不修则质量必失败 |
| 精简来源元数据、取消整页预取、源区间去重 |首轮原文占比低，药块/导航/来源体积大；下一轮+收尾预留导致C截断 |original_pages块可少15,663/15,830字符；不能把块全算原文token，也不能承诺对应几秒 |Now：为有效完整字段/导航腾空间，避免无关材料压掉必要事实 |
| 减少可替代的读取/重复检索轮次 |s1轮2–4调用耗时1.765+1.978+2.018；s4轮2–4为3.738+2.814+10.591 |这些轮次都可移除时，上界5.761/17.143秒；需要补读时节省0。工具总时延0.656/2.832秒，不能重复加给同一动作 |Now：保留有效内容后的目标，不以强制少轮次牺牲质量 |
| 紧凑报告，宿主展开已送达fact出处 |最终输出5,734/2,894 token，最终调用53.908/191.530秒 |若降到原输出一半，纯decode线性假设为约27/96秒；**未验证，非承诺、不可与前两项直接相加**，s4可能有排队成分 |Now：消除重复叙述/出处拼装；若三次动作不改善实测，则按AGENTS停止扩改并查慢调用 |
| 并发KB/读取 |已执行工具各约0.02–0.61秒，整个工具阶段≤2.832秒 |3次同批检索并发理论最多省约1.2秒；共享conn/registry并发需额外事务设计 |Later：本次无法解释191.5秒最终调用，不作为5分钟必需 |
| 新增前缀缓存/改全局收尾tools |#870已合并，多轮已命中；final tools=[]、cache=0 |只观测到final失去缓存，未隔离其速度影响 |Not needed本轮：保留#870，不跨泛用loop修改协议或模型policy |

不提高全局S/C/T、不承诺“≤3次就一定正确”。单次实测不能给p95/SLA；本阶段真实验收仍是每份同输入≤300秒+全部业务/工程通过。s4本次余量68.3秒；任何修复后的运行超过300秒均验收失败。超时仍保存局部结果/人工缺口，不标为合格。硬性的300秒网络取消/SLA是独立运行政策，未由本次两条实测证明必需，放Later，避免为解决质量顺手改全局timeout。

## 6. Now / Later / Not needed 与代码规模

**Now（批准后实施）**
1. 在现有skill_loop内以默认off、版本冻结声明启用事实优先材料；完整药表、必要字段与紧凑完整导航先交付；原文只取来源证据行或明确补读。它解决材料膨胀和导航遗漏；延期则s4导航验收继续失败且预算仍截断。
2. 统一输入/输出合同、entry_id/fact_id及事实出处映射；保留医嘱时刻/实际给药、切口字面、资料缺口边界。它直接解决s1/s4业务失败；延期则提速不能变成可用检查。
3. 删除该版本默认整页预取和重复材料/检索轮次，报告正文紧凑化；保持现有引用门与预算。它降低累计输入造成的提前收尾，留出5分钟质量修复余量。
4. 定向跨来源contract/负例与s1/s4真实验收；HIS并行事实补齐后验证同输入装配/定位链。用户/Claude审批方案后才能改生产文件；新草稿验收不发布。

**Later**：真实HIS临床对照完整检查（当前无对应金标且上游尚缺字段）；有证据后的小范围provider排队/生成慢诊断；KB小批并发；多例尾延迟/SLA、300秒绝对取消；更多事实维度策略。它们不是本次两份达到时间指标的先决条件。

**Not needed**：每项/每药小包或子Agent、迁移到另一运行轨、新模型/全局模型路由、全局提高预算、新数据库/服务/队列、改HIS生产映射或snapshot导入、改临床事实schema、重写历史报告、自动发布/默认入口迁移、扩大临床benchmark、重做已合并前缀缓存。

预计 **5–7个生产文件 + 3–5个定向测试文件，约300–550行生产改动、250–450行测试**（设计估计，不是已写代码）。先实现最小合同/材料分支，审查不允许因复用顺手重构泛用runtime。

| 拟改文件 | 变化及原因 |
|---|---|
| `backend/app/services/material_blocks/contracts.py` |现有plan中可选prefer_facts声明，默认off；拒绝无效类型，保存到版本快照 |
| `backend/app/services/material_blocks/skill_input.py` |启用版本分支；共享报告提示；fact→已交付来源展开、元数据精简、紧凑输出/明确补读策略 |
| `backend/app/services/material_blocks/assembly.py` |字段优先装配、最小证据行、重叠区间去重；读取源仍走现有工具/权限，不改字段生产 |
| `backend/app/services/material_blocks/runtime.py` |仅事实优先分支的保留优先级；不得为可选原文牺牲全药表/必要事实 |
| `backend/app/services/material_blocks/record_index.py` |完整但紧凑的目录/read_ref，药entry定位齐全；原文回读仍由宿主解析 |
| `backend/app/services/patient_record_result_contract.py`（条件） |仅若现有fact映射展开需要在验证边界实现，保留显式错误引用拒绝与逐项降级；不更改医学判断/门限 |
| `backend/app/services/material_blocks/fact_input.py`（条件） |如果最小source绑定逻辑超过现有模块可读规模，可抽一个内部helper；不引入新平台协议 |

新试跑版本走现有`POST /skills/{id}/versions`及saved-version preview，复用原专业说明/三份绑定资料；改变材料plan和合同表示，不改指南内容。3份现绑定资料API200、enabled=true：`3c5ba92b-8d35-4fab-a53c-bfec1e42d687`指导原则2015；`26725c22-5e95-4d79-b1ec-5b071ecf6d58`儿童腹部共识2022；`aca10e4e-a985-4f80-b899-b015fc591d19`儿童高风险共识2022。产品、method-types、capabilities API均200；库存决定是**复用现有skill/adapter/KB，扩展输入消费，不创建新skill/package/template**。临床LangGraph preset N/A，因为本任务选定的是encounter tool runtime。

## 7. 风险、回退与验收方法

- 字段摘要可能漏否认/时序/范围，或metadata不是源正文字面：保留quality/assertion/冲突；未核字面仅候选，依赖该事实的项人工。不能凭fields和值相同绕过receipt。
- 源区间合并可能把没发送的内容计作已读：只合并实际交付片段，保留原绝对坐标；source_ref+range模型边界激活；跨gap不授予连续范围。
- HIS缺代次/缺字段：显式依赖缺口，读取原文或该项人工；不得改snapshot/映射。上游补齐到同schema后，无需另一检查prompt或报告格式。
- 简化JSON可能再次丢枚举/分类：共用既有schema/prompt，raw draft与final逐条对照；不默默把unknown_entry_id按字符串去m_接纳。
- 回退：默认off，旧版本逻辑不变；新试跑版本停用prefer_facts/恢复原material_plan即可回现有skill_loop。未发布阶段不动fe86…发布指针；代码回退由Claude在获授权后做，不在本次做Git写操作。历史run保持封存，不覆盖。

**批准后应执行，以下尚未执行**：
1. 先用本次失败形态写/执行定向回归：s1缺category/带dimensions、s4m_ entry_id、实际给药缺失不得计算时机、切口Ⅱ字面保留；测试须先失败，修复后通过。不得为无实际临床事实的情况硬判正常。
2. 跨来源同fixture合同：同八维字段进入同装配/报告；PDF页/row范围、HIS page=null+detail locator分别验字面与actual-send；不同run/version/generation/manifest、候选/未发送区间、相邻否认、未知类别、重复药/不同医嘱/缺代次均有负例。
3. 局部失败：人为破坏一条patient ref/一条basis ref，只降该项；其他已核验selection/duration问题保留；身份越权仍整体fail closed。结构化raw-value不能自动获得证据资格。
4. 复用/扩展`test_record_skill_input.py`、`test_record_skill_kb_delivery.py`、`test_patient_record_result_contract.py`、`test_patient_record_material_blocks.py`及对应HIS locator测试，按改动执行，不跑无关全量benchmark。现有前缀缓存回归仅在改变消息顺序时运行。
5. 新未发布试跑版本对同当前s1/s4各完整运行；启动前复核代次、枚举变化、三份资料与精确模型。按本表逐项**业务6/6**，药表21/8和必需导航100%，实际引用字面/身份/actual-send全部合格，局部故障不吞问题。首剂/剂量的人工缺口不算检查失败，但不能升级成“合理”。
6. 墙钟≤300秒同时成立；记录每轮字符构成和provider usage、模型调用与最终正文token、raw/final台账。若新事实代次引起分母变化，先说明再按当前代次重新评分。三次动作不改善目标指标，停止扩改，重新定位慢调用或质量失败根因。
7. HIS上游合并后选一个已冻结full快照，仅验同检查消费合同、完整字段/来源定位、缺口语义；结构化临床金标/新增大批真实运行留另行批准。没有上游事实完备证据，不标“双来源全质量READY”。

本段实际完成：2次完整真实模型检查+2次零调用的启动失败取证、数据库/代码/库存复核、只读诊断脚本执行并独立验引用、关键源码hash比较。未执行上述计划测试、未改生产、未创建/发布版本、未Git写操作。

**停止点：请 Claude 审核 Now范围、来源证据边界、默认off声明和5分钟实测验收方式。只有收到方案确认后进入第二段实现；本次到此停止。**
