# vocabulary S6 实施报告

日期：2026-10-05。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab`。分支：`feat/terminology-s6`。

用户已批准 `vocabulary-plan.v1.md` §7，本轮仅实现 **S6：旧 prescription_review_engine 接线**。全套对照结果在报告末尾；没有提交、推送、发布或真实模型调用。

## 冻结目标与基线

唯一目标：旧 Excel / PPI-Single JSON 审核的新运行使用固定术语快照，纠正 ivgtt、q24h 与未知值假规范化；只对匹配状态和语义足以支撑的输入判断依赖规则，原词、未判断/不足信息能到达报告。完成条件：确定性旧回归没有新增失败；新增安全/固定引用用例通过；同一指定PG库、同一解释器、同一 backend cwd 的全套相对 origin/main 无新增失败/错误；临床资产、编译包和环境文件不改。

开工 HEAD 与本地 `origin/main` 同为 `0e6d680bc3fc1679f16e30939816709a7345f730`（#640，已含S1/S2/S4/S5）。正式main基线在 `/tmp/vocabulary-s6-main-git` 的独立Git checkout、相同SHA执行。未fetch，不声称远端没有后续提交。已有未跟踪S1/S2/S4/S5/S6/v1日志和S6 prompt保留。

观察到的因果链：facts子串匹配 → `ivgtt`误落`iv`、`q24h`合并`qd`、未知词返回前40字符 → normalize metric按非空计成功 → 引擎直接not-in或以不确定途径选regimen → 误违规/错误计算 → 报告只保留规范串、缺口与原词无法完整表达。仅把normalized改null不能闭合，null仍可被not-in判违规。

按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 与来源索引复核了旧主轨：`graph/workflow.py` 的临床表/JSON分支、`preload_skill_config.py` 的selected snapshot、旧facts/engine/asset_loader、仓库现存ppi_table_batch_v1源规则/临床字典及compiled包、`bind_evidence.py` 的实际 `check_evidence_integrity` 调用。复用这些已有轨道；本轮不创建skill、不重编译包、不改变临床判定/证据权。实时生产DB skill/KB库存 N/A：本片只修已确定执行轨的宿主代码，未访问生产库存，也不宣称任何实际Skill已发布或真实运行验收完成。接线确认已由用户本轮明确授权，无需再次确认。

## 交付与为何需要

| owner | 最小变化与原因 |
|---|---|
| `prescription_review_engine/facts.py` | 两维度使用已有whole-cell matcher；normalized只承载确定concept的临床投影；新增独立terminology状态/timing/ref/source_span_ref及完整raw字段。unknown/ambiguous/broader_only/missing不计normalize%，同时进入PPI不足字段。保留private legacy函数仅用于无术语标记历史运行。 |
| `prescription_review_engine/engine.py` | 病人倍数只读事实中的匹配结果并调用project_per_day；推荐倍数从不可变公共seed解释临床资产正规频次，不读院内别名。legacy事实的推荐/实际倍数保持旧实现。每个依赖条件过滤不支持输入，同时记录rule_id/op/处方行/字段/原词/匹配状态/reason/ref；不伪造finding或pass。 |
| `prescription_review_engine/json_parser.py` | N/day保留count/day语法。证据中的input_value、raw_value、quote和json_path指回真实freq_per_day；支持records/record单对象或数组/根数组，并保留跳过非object记录后的原索引。路由原词与频次原词不先压缩空白。 |
| `review_service.py` | 新运行解析所选Skill时为旧两个adapter只选择一次公共release；将ref/identity放selected_skills_json，普通提交和外部指定Skill版本提交都接通。retry继承snapshot，不再取最新术语版本。 |
| `graph/state.py`、`graph/workflow.py`、`graph/nodes/extract_table_facts.py` | 宿主ref进入GraphState，连接注入facts node，只按固定ref解析。缺失release/hash不符block，绝不回落最新。纯引擎不查DB。历史无ref明确legacy，而不是重读当前seed改写历史含义。 |
| `graph/nodes/generate_table_batch_report.py` | 机器报告保留raw、terminology、ref和not_judged；人工表用原途径/频次，不只输出规范串。存在缺口时显示“未判断（信息不足）”，命中其他规则时显示“规则命中…；部分规则未判断（信息不足）”。 |
| `external/record_findings_projection.py` | 同一旧引擎JSON报告投影原来会丢patient不足字段；仅在patient已有not_judged标记时透传insufficient_facts/not_judged。completed仍是任务完成状态，不能被解释为临床通过。未增加新runtime或外部任务机制。 |

旧表/JSON资料没有encounter医院人工确认链，宿主调用 `select_for_version(conn)`，身份为source_unknown/public；不从上传者单位、Skill版本ID或未确认字段推断医院。facts纯接口可接调用者已经固定的医院快照，本轮测试验证其别名只影响病人投影，不能改临床资产推荐频次。未为旧表新增医院身份功能。

iv兼容仅作用于 **matched iv_injection → clinical iv**；其concept_id仍iv_injection。iv_drip保持iv_drip；裸iv为ambiguous，没有静注投影。所有clinical allowed清单、剂量阈值和源/compiled规则保持原文件。

## 规则门控与不足信息

| 条件 | 本轮依赖门控 |
|---|---|
| route_not_allowed | 途径必须matched；确定但不在allowed中的概念仍按原规则命中。 |
| dose_outside_range | 用途径选regimen时要求matched route；规则直接提供固定min/max时保留独立数值检查。 |
| duration_outside_range | 途径相关的regimen选择不足时不判断；原疗程数值保留。 |
| administration_constraint_violation | 给药途径不足时保留该条件未判断，不用unknown途径宣称符合/违反给药约束。 |
| daily_dose_outside_range | matched route + matched frequency且project_per_day可得非跨日平均值；prn/st/qod/q48h等不冒充实际某天日量。 |
| frequency_not_allowed | matched频次；参数interval/count需要临床资产/规则存在其原代码。q24h不得因为倍数1获得qd允许。 |

缺口不关停重复用药等独立规则；any-rule可同时有已确定命中与not_judged。summary_status在存在不足字段时为insufficient_info。报告最终仍是需药师复核的insufficient_info，没有新增“正常/通过/合理”结论。

识别、可计算、临床规则支持三者分别记录。q24h能计算1/day，但本资产没有其频次临床准入码；qod0.5/day是跨日平均，本片不与临床某天日剂量阈值比较。没有顺带迁移供药天数或扩大allowed。

## 确定性回归及逐项差异

旧回归集合：`test_prescription_review_engine_v0.py`、`test_ppi_table_batch_package_v2.py`、`test_ppi_table_batch_finding_policy.py`、`test_ppi_indication_and_sup_scenarios.py`、`test_external_prescription_review_adapter.py`。原样main为 **103项，1 failure / 4 errors**；均为既有问题，不是全绿。最终额外包含snapshot既有11项与S6新增22项的定向集合为 **136项，1 failure / 5 errors**；最终完全相同旧103项集合为1.010秒、1 failure / 4 errors，5个完整问题ID与main（0.892秒）完全一致。含snapshot的main114项（0.924秒）与S6 136项（1.845秒）的6个问题ID也完全一致。不能以不同集合总数掩盖回归。

既有错误：四个retrieval测试从backend cwd导入`backend.*`失败；一个旧断言期望finding_type=issue而当前main实际needs_plan。snapshot backfill定向运行也有backend模块路径问题，全套因导入顺序不同可能通过；因此用相同定向命令另跑main对照。

S6新增 **22项全部通过**：精确match与iv adapter；q24h/q12h/bid timing分离；unknown/composite/substrings与metric；missing/ambiguous不足；确定不允许途径仍命中；q24h已知高日量仍命中而频次不获准；qod/prn/st/q48h拒绝实际日量；JSON正/零/负/布尔/乱码与真实路径；参数次数无虚构临床码；院内别名不改推荐倍数；独立重复用药；raw长文/空白和人工报告；无标记历史重放；外部JSON缺口透传；宿主只pin一次/重试/非旧引擎不查询；真实PG固定版本重放和坏ref fail closed。

两项PG用例使用指定测试库的独立随机schema，复用已有fixture初始化、结束DROP自己的schema。在隔离schema插入真实review_cases/review_runs及selected_skills_json；改变公共active pointer后经真实_build_workflow_state与extract_table_facts重放V1，新运行取V2。另检查坏hash和缺release均blocked。没有修改生产患者库、实际公共词库或真实医院发布。

报告相关定向最后另跑S6新增22项 + `test_table_batch_report_schema.py` 14项，**36项全过**（0.724秒），包含有独立命中但同时不足、无命中但仍不足两种展示。

两条既有regression断言有批准的语义改变：`test_ppi_duration_violation_survives_route_mismatch` 的“注射”并非具体途径。新分支断言为途径依赖规则未判断、840天原值/不足保留；同一fixture加legacy重放，仍验证原840天违规叙述。不是删除测试或让缺口当通过。`test_generate_table_batch_report_emits_v2_patient_schema` 的fixture已有insufficient_facts，展示从仅“规则命中”改为同时表明“部分规则未判断（信息不足）”；保留原不足字段，另验无命中也不变成正常。三处宿主mock补足新selector边界，真实持久化由PG测试独立证明。

另用相同脚本、相同解释器分别在main与S6回放 **27个合成处方**，逐项输出normalized、metric、timing、倍数/每日量、每个condition命中、rule_id、不足/未判断、来源与report原词。这里没有药师临床验收或模型生成；report展示探针使用空findings以单独验证原词/缺口展示，engine实际命中在另列rule_ids/conditions记录。

| 样例 | 频次旧→新 | 途径旧→新 | 每日量mg旧→新（仅投影） | 原因与判定差异 |
|---|---|---|---|---|
| qd | qd → qd | oral → oral | 20.0 → 20.0 | 规范值、日量和条件命中均不变。 |
| bid | bid → bid | oral → oral | 40.0 → 40.0 | 仍为 count_per_day=2，40mg/day；没有因等倍数改成 q12h。 |
| q12h | q12h → q12h | oral → oral | 40.0 → 40.0 | 仍为 interval_hours=12，40mg/day；没有改成 bid。 |
| q24h | qd → q24h | oral → oral | 20.0 → 20.0 | 旧 qd 改为 q24h/interval_hours=24；日量仍20mg。frequency_not_allowed 留 clinical_code_unsupported，不借 qd 放行；其他已知条件仍可命中。 |
| qod | qod → qod | oral → oral | 10.0 → ∅ | 旧10mg/day 是20mg×隔日平均0.5；新拒绝作为实际某天日量。daily_dose_outside_range 从命中改为未判断 cross_day_average，其他条件不变。 |
| chinese | bid → bid | oral → oral | 40.0 → 40.0 | 每日两次精确匹配 bid；数值及规则条件不变。 |
| json1 | 1/day → qd | oral → oral | ∅ → 20.0 | 原1/day由未知非空字符串改为 count_per_day=1/qd概念，20mg/day；移除旧 frequency_not_allowed 误报。原数字1和 .freq_per_day 路径保留。 |
| json2 | 2/day → bid | oral → oral | ∅ → 40.0 | 原2/day改为 count_per_day=2/bid概念，40mg/day；移除旧 frequency_not_allowed 误报。原数字2与路径保留。 |
| json5 | 5/day → count_per_day | oral → oral | ∅ → 100.0 | 原5/day改为 count_per_day=5，100mg/day；没有冒造已有临床频次码。frequency_not_allowed 从旧违规改为 clinical_code_unsupported/未判断。 |
| prn | prn → prn | oral → oral | ∅ → ∅ | 按需事件仍不计算固定日量；新增 daily_dose_outside_range 的 no_fixed_daily_dose 未判断记录。 |
| st | st → st | oral → oral | ∅ → ∅ | 立即事件明确匹配；仍无固定日量，新增 no_fixed_daily_dose。识别不代表可计算。 |
| q48h | q48h → q48h | oral → oral | ∅ → ∅ | 保留48小时间隔；不使用跨日平均作实际日量。原频次违规改为 clinical_code_unsupported；日量另记录 cross_day_average。 |
| unknown | 未知频次 → ∅ | 未知途径 → ∅ | ∅ → ∅ | 两字段由原词假规范化改为 unknown/null；两项metric由100%改0%。途径/频次直接 not-in、疗程的误判断消失；逐项保留未判断及 insufficient_facts。 |
| pivot | qd → qd | iv → ∅ | 20.0 → 20.0 | 旧 iv 子串误认改为 unknown/null；route metric归零。移除误途径/疗程判断，保存原文 pivot。频次1/day可投影，但途径依赖的日量规则仍未判断。 |
| bare_iv | qd → qd | iv → ∅ | 20.0 → 20.0 | 旧默认iv改为 ambiguous/null；不投影静注码、不判断途径依赖条件。频次计算保持20mg/day，但不构成途径/日量规则已通过。 |
| broad_iv | qd → qd | 静脉给药 → ∅ | 20.0 → 20.0 | 当前批准seed中“静脉给药”为 unknown，旧原词非空假成功改为null/metric=0；不猜静注或静滴。与真正 broader_only 的额外三例分开报告。 |
| broad_injection | qd → qd | 注射 → ∅ | 20.0 → 20.0 | 当前seed中“注射”为unknown；原20mg、840天保留，删除因上位/未知途径作出的违规判断，记录途径依赖的疗程未判断。没有将840天判为合理。 |
| ivgtt | qd → qd | iv → iv_drip | 40.0 → 40.0 | 修正旧iv为iv_drip；移除旧 route_not_allowed 和 administration_constraint_violation 中静注/静滴误判。40mg日量不变，其他独立条件不变。 |
| iv_injection | qd → qd | 静注 → iv | 40.0 → 40.0 | 静注从旧原词“静注”改为matched iv_injection，边界投影clinical iv；实际概念/raw/状态保留。既有不允许静注的规则仍命中，不扩大 allowed 值。 |
| im | qd → qd | 肌内注射 → intramuscular | 20.0 → 20.0 | 肌内注射精确匹配 intramuscular；原词保留。确定给药概念仍不在允许途径内，route_not_allowed仍命中。 |
| composite | qd → ∅ | oral → ∅ | 20.0 → ∅ | 旧首个qd/oral子串匹配改为双字段ambiguous/null；停止首匹配造成的日量20mg及途径依赖判断，保留两个完整复合单元格。 |
| long_unknown | 未知原词前40字符 → ∅ | 未知途径 → ∅ | ∅ → ∅ | 旧频次截断到40字符并假计成功；新unknown/null、metric=0，完整64字符原文仍在事实和报告。移除旧直接not-in/疗程判断。 |
| json0 | 0/day → ∅ | oral → oral | ∅ → ∅ | 零次数非法：旧0/day假成功改unknown/null、频次metric=0；频次与日量规则未判断，数字0与真实路径保留。 |
| json_negative | -1/day → ∅ | oral → oral | ∅ → ∅ | 负次数非法：旧-1/day假成功改unknown/null、metric=0；不报告为不允许的正规频次，保留-1原数值和未判断。 |
| json_bool | true/day → ∅ | oral → oral | ∅ → ∅ | 布尔值不是次数：旧true/day假成功改unknown/null、metric=0；原JSON布尔类型保留在input_value，固定日量与频次规则未判断。 |
| q24h_high | qd → q24h | oral → oral | 200.0 → 200.0 | 24小时间隔仍算200mg/day，daily_dose_outside_range仍命中；仅频次准入未判断，证明没有因q24h缺口停掉已知数值的日量违规。 |
| missing | ∅ → ∅ | ∅ → ∅ | ∅ → ∅ | 仍为missing/null、metric=0；旧空值not-in/疗程误判停止。保持字段不足与逐条件未判断，不变成“通过”。 |

表中“每日量投影”不代表该处方能进入临床日量规则，例如pivot/裸iv有已知qd倍数，但途径未确定时该规则仍未判断。∅表示没有数值/规范值，不表示剂量0或规则通过。多数例子的总rule_id不变，是同一any-rule仍被其他独立条件命中；不能只比较finding数量。本轮rule_id从有变无的7例（unknown/pivot/bare_iv/broad_iv/broad_injection/composite/long_unknown）及missing均有明确不足/未判断信息，没有改成通过。

### 覆盖与数值账

27例中frequency和route均为26个非空输入、1个missing。旧两个metric均26/27=96.30%，但未知也算成功；新frequency matched=20/27=74.07%（unknown5、ambiguous1、missing1），route matched=19/27=70.37%（unknown5、ambiguous2、missing1）。这是拒绝旧假成功的预期下降。另独立核对seed真实broader_only三例：注射用药/静脉注射或静脉滴注/局部用药；三例route metric均0，route/dose/daily/administration四个依赖条件都保留gap而不判断。27例中的“注射”和“静脉给药”当前seed实际是unknown，未冒称已经收录为broader_only。

可做频次日率投影从15例变16例：新增JSON1/2/5三例；删除qod跨日平均、复合qd+bid两例。结合route状态后的日量规则输入可用12例；这仍不是已判临床结果或已通过数量。存在不足字段的患者从1例变18例，体现原来被隐匿的语义/计算缺口。

可判断样例的误识别为0：27例按上述预先指定含义逐项核对，确定匹配及参数投影正确；歧义/unknown/不支持只保留gap；额外broader_only三例不猜细分。旧已正确匹配的qd/bid/q12h/每日两次不退步。静注与肌内注射补上正确概念；裸iv、pivot、复合单元格、q24h、qod变化都单列。此结论仅限合成确定性样例，不代表真实全院数据准确率。

所有27例单次dose_value/dose_unit/duration_days **完全一致**。原频次证据source_id全数一致。纯字符串来源正文/位置保持原出处；JSON频次quote/raw_value改回原数字（或原非法布尔/负数）、json_path改指真实输入键，这是出处修复而非改变源值。原report两个raw字段均缺失；新26个非空频次和26个非空途径全部保存，长未知64字符不截断，空白/换行由单测核对。词表ref/timing/未判断作为附加事实，不替换源证据。

## 执行命令与证据

所有unittest从`backend/`运行；同一可用解释器、同一指定测试库。main使用工作树解释器绝对路径，源码来自main checkout。全套命令：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test \
PYTHONPYCACHEPREFIX=/tmp/vocabulary-s6-pycache \
TEST_ISOLATION_REPORT_DIR=/tmp/vocabulary-s6-final-isolation \
.venv/bin/python -m unittest discover -s tests -t . -p 'test_*.py' -v
```

main的isolation目录为`/tmp/vocabulary-s6-main-isolation`。复用`tests.support.test_env`：忽略.env，只允许本地*_test PG、mock LLM、专用Redis和临时storage；拒绝非本地网络及运行中应用Redis/Qdrant端口。没有加载/改写.env、变更模型路由、请求真实模型。测试初始化不复制生产数据，没有reset/truncate全测试库或清理他人fixture。本轮全套、定向和PG重放串行运行，未重叠共享PG测试。

定向命令：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test \
PYTHONPYCACHEPREFIX=/tmp/vocabulary-s6-pycache \
.venv/bin/python -m unittest \
  tests.unit.test_terminology_vocabulary_s6 \
  tests.unit.test_prescription_review_engine_v0 \
  tests.unit.test_ppi_table_batch_package_v2 \
  tests.unit.test_ppi_table_batch_finding_policy \
  tests.unit.test_ppi_indication_and_sup_scenarios \
  tests.unit.test_external_prescription_review_adapter \
  tests.unit.test_selected_skill_snapshot_v1 -v
```

main完全相同旧集合对照不包含新增S6模块。27例回放脚本为`/tmp/vocabulary-s6-replay.py`，各自PYTHONPATH明确指向对应checkout/backend，输出before/after JSON；不存在跨checkout import混淆。

主要证据（均仓库外）：

- `/tmp/vocabulary-s6-main.log`、`vocabulary-s6-after.log`：全套逐test日志。
- `/tmp/vocabulary-s6-regression-before.log`、`vocabulary-s6-regression-after.log`：完全相同旧103项集合。
- `/tmp/vocabulary-s6-targeted-main.log`、`vocabulary-s6-targeted-final.log`、`vocabulary-s6-new-tests.log`、`vocabulary-s6-new-and-report-final.log`：同集合宿主/S6定向验证。
- `/tmp/vocabulary-s6-replay-before.json`、`vocabulary-s6-replay-after.json`、`vocabulary-s6-replay-diff.json`、`vocabulary-s6-replay-summary.json`：27例逐字段变化。
- `/tmp/vocabulary-s6-broader-checks.json`：三例真实broader_only断言。
- `/tmp/vocabulary-s6-comparison.json`：全套完整failure/error ID对照。
- `/tmp/vocabulary-s6-tested-files.json`：全套开始前冻结源码hash；最终复核无漂移。

中间诊断日志保留为targeted-first/second。新PG fixture最初使用了不在review_runs allowlist的pending/accepted，读当前DDL后改为queued；q24h高日量fixture120恰为当前资产max120，改成200验证真正违规；新宿主依赖的mock明确补齐。这些中间诊断不是最终通过证据。首次全套为11845项/88 failures/145 errors/66 skipped（341.900秒），相对main唯一新增问题是上述含不足字段报告的旧展示断言；已保留为`vocabulary-s6-after-initial.log`与`vocabulary-s6-comparison-initial.json`。核对fixture、更新断言后完整重跑，没有删掉不足字段来满足旧期望。

## 全套与main对照

| 代码 | tests | failures | errors | skipped | 秒 |
|---|---:|---:|---:|---:|---:|
| origin/main `0e6d680bc` | 11,823 | 87 | 145 | 66 | 347.053 |
| 最终 S6 | **11,845** | 87 | 145 | 66 | 340.546 |

按unittest正式错误段（70个`=`后的ERROR/FAIL与完整test ID）比较：**新增0、main-only 0、共有232项既有问题**。不是仅比较87/145汇总数；完整ID保存在comparison.json。新增22项恰为S6用例，在完整suite中全部ok。旧确定性103项的5个问题ID一致；含snapshot的main114项与S6 136项的6个定向问题ID也一致。报告36项定向全过。

全套没有全绿：87 failures与145 errors为基线既有问题，本片未修复、未忽略或将其计为通过。main的66项skipped保持不变。耗时差异不作为性能证据。

最终两份isolation的database-connections.log均只出现`pharmacy_review_vocab_test`。最终代码/测试14个文件的SHA-256与第二轮全套前冻结值一致；HEAD和origin/main仍为上述同SHA。全套期间唯一写入本工作树的交付内容是本报告，不修改冻结代码。首次全套与最终全套、定向和PG用例独立串行，未共享并行测试任务。

最后`git diff --check`通过；diff未涉及任何.env、旧引擎data、术语seed、method package源资产或compiled包，真实Git index仍为空。

## 边界与停止

只交付S6，不实施S3/S7，不新增医院身份、模型/OCR、临床规则、包编译、单位/体重/供药投影、UI或新基础设施。没有真实患者处方或药师签核验收；用户要求的确定性与全套结果证明其各自范围。全套main既有问题不在本轮修复范围。

本轮未改`.env`、`backend/app/skills_runtime/prescription_review_engine/data/`、任何method package源临床资产/compiled包或术语seed；真实Git index未stage，没有commit/push/merge/release。原有未跟踪工作保留。

Now：S6实现、确定性前后回放、固定引用PG验证与用户指定全套main对照完成。

Later：S3/S7及真实医院处方人工验收按各自切片另行执行。本片不将其视为S6自动验收已通过。

Not needed：新增模型、基础设施、临床资产/编译包修改、全院大规模评测和部署。

**结论：READY（S6实现与本轮授权的确定性／全套对照完成）。全套保留main既有232项问题，不宣称全绿；没有提交。**
