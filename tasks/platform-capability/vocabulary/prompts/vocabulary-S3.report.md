# Vocabulary S3 实施报告

日期：2026-10-05。范围：已批准的 `vocabulary-plan.v1.md` §7 **S3：M4＋用药清单＋material blocks 成组接线**。

工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab`；分支：`feat/terminology-s3`。
冻结基线：HEAD 与 origin/main 均为 `32f9c4f35a47287cf1e993d4a7ebce48335343e2`，从当前包含 M4 两轮修改的函数边界接线，没有使用计划中的旧行号直接替换。

## 1. 完成条件与因果链

目标：同一 facts generation 从创建、工作恢复、发布重验到病历运行/对话、分页清单、material compact、每日量计算始终消费同一术语快照；保留原文与出处，宿主生成语义，不降低现有 M4 召回或放松证据门。

原问题链：M4、两条用药 projection、material compute 各自使用固定正则/频次表 → 上游拆词与下游解释不一致；混合 route 单元格在 `pop` 后可能丢失未知余文；若每次恢复读取 current release，发布 V2 会改变 V1 任务的 hash、清单和计算；若只保留成功子串，下游会把条件/冲突频次当固定每日次数。

本次只解决这条链。没有改单位、体重选择、时长、药名字典、来源断言、临床规则、模型 schema、模型策略、UI 或词库发布机制；没有启动或重启本地应用栈、真实模型运行、提交、推送或合并。没有读取或修改 `.env`。仓库原有未跟踪 prompts/logs 保留；测试自身使用独立临时 Redis 和临时 storage。

## 2. 实现与当前代码锚点

| 环节 | 本次接线 | 保留的边界 |
|---|---|---|
| facts 创建/恢复/发布 | `patient_record_facts_storage.py:manifest` 创建时调用既有 `terminology_store.select_for_version`，冻结 ref、有效 payload 和上传来源 identity；`process_step`、`publish` 传原 job snapshot，解析原 release，不重新取 current | 实际源内容、结构结果、ruleset/model 的 hash 漂移仍拒绝发布；历史无 context 的 generation 仍使用旧 hash |
| 固定快照宿主 | 新增 `patient_record_terminology.py`：freeze/restore、版本/hash 校验、数据驱动词法、宿主 annotate、compact 和物理单元格校验 | 新语义字段不开放给模型；release/seed 不可恢复或 payload/ref 不一致时拒绝 |
| M4 拆词/续行 | 当前 `build_work`、`validate_fact`、`_extract`、`split_order_dose`、`enrich_cells`、`_table`；`patient_record_fact_table_rules.mark_continuations` | 完整后缀、反向 route/frequency、参数频次、组合 glyph、时间/姓名/非药门保留；没有改变组合分组算法 |
| 原文保存 | `build_work` 在任何字段拆分前给 atom 保存 `raw_cells`：raw_text、column、atom/unit/page/row locator，已有 native cell_sources 也保留；验证后的 medication fact 保存原 fragments 的 raw_cells | raw 元数据不自动变成可引用证据；原 field_columns、field_spans、normalized、source membership/坐标校验继续执行 |
| 两条 projection | `patient_record_medication_projection.py:project_medications/project_complete_medications`，以及 parse_cell/classify/_usage/出院 route 列表/药名前 route/收费与麻醉路径 | 保留药名清理与非药分类；等长宽度映射、原始 token 切片与 source offsets；新 route 识别不授权合并分组或断言 |
| list/hash | `patient_record_medication_service.py` 从固定 generation 继承 context；新 list hash 包含 context；已发布 V1 被新 generation supersede 后仍可读原 facts | 不读取新 current；没有 publication coverage 的 superseded 未完成任务不能冒充已发布；历史 hash 不因增加空 context 改变 |
| run/普通对话 | `patient_record_run_context.bind_run`、`patient_record_chat.start_context` 从选中 generation 继承 ref；恢复保留原 ref | 不凭登录机构/encounter 汇总 hospital 选择词库；旧无 ref 消费上下文显式走 legacy |
| 分页/compact | medication tool 的 load/slim/bounded，以及 material assembly 保存 raw/status/concept/timing/ref；压缩前先移除术语导航细节，避免 source refs 改变原去重 | 原文导航仍单独交付；语义元数据不铸造 Evidence Token；ref 不一致返回冲突 |
| 每日量 | material compute 新模式只调用已有 `project_per_day` 消费 matched timing；legacy 保留原 FREQ_PER_DAY | unknown/ambiguous/missing 无旧正则兜底；st/prn/event/weekly/跨日平均不计算实际每日量；本消费者原 qn 支持保留，不新增 qm/Hs 算术支持 |

`normalized` 保持模型候选原来的 `dict[str,str]` 约束，详细语义独立放入宿主 `terminology`。没有修改既有药名字典的 vocabulary_version。既有 medication contract 允许附加字段，本片没有扩大临床值枚举或改动历史 schema/projection 版本；新输入的 ref/payload 已进入 list identity，历史结果/hash 已单独回放验证。

## 3. §8.3 逐项验证

| 要求 | 已执行的验证 |
|---|---|
| 创建固定 V1；pending/running 期间发布 V2 | PG 合成医院 release 测试：pending 后发布 V2、过期 lease 重领/工作恢复；running checkpoint 后发布 V2，再发布重验，均保留 V1 |
| 新显式 generation 用 V2 | 同一上传新 schedule 得到不同 generation/ref/list_id，`院频` 从 V1 bid 到 V2 tid；已发布 V1 清单逐项完全相等 |
| 同任务重试/恢复/发布 | 过期持有者不能 publish；宿主 revalidate 从原 ref 重算，伪造 timing 会被重算覆盖；真实源内容漂移仍不能发布 |
| 上传来源隔离 | 两个上传 version 使用不同人工医院确认：同一 `院频` 分别为 bid/qid，A 发布 V2 不污染 B；未知医院只公共；既有任务仍使用原身份/ref |
| run/qa 恢复与分页 | run 和普通对话继承 generation ref，新 current generation 不改旧 context；旧 ref/hash 与分页后续调用稳定；无 ref 消费上下文使用 legacy |
| parse_cell、_usage、完整拆词 | 正/反顺序、中文每日次数、qNh、全角 `ｑ１０ｈ`、`每\n日２次`、`每１０小\n时`；原 token 不改写；条件 suffix 保留整体 raw，不能拿成功频次子串计算 |
| 未知/冲突与物理 cell | 未知混合 route 余文保留；`iv` 和 `drip` 来自两列不能合成 matched；同格 `bid qd` 的旧 scalar 字段仍保留，但宿主标 ambiguous、timing=null |
| 药名、非药、组合和时间 | 新 route 不形成新组合；孤立 continuation 不变药、时间不从邻行借用；`iv ┘ drip` glyph 不被拼成 route；完整真实重放检查原组合/非药分类 |
| field_columns/field_spans 门 | 候选不能供给 terminology 或规范 concept；伪造 unit/excerpt、跨源字段仍被原门拒绝；原始 spans、source locator/hash/coordinates 逐事实比较 |
| compact 与计算 | raw/status/timing/ref 在 slim、分页、bounded、material compact 保留；中文次数/q12h/q24h 可计算；prn/st/术前/weekly/qod/q48h/未知/冲突拒绝；单次量、体重、时长、体积单位原行为不变 |

实现中发现并已修复的两处兼容性问题：原始 offset 保留使药名也保留换行，曾影响非药收费分类，现已恢复原药名清理且保留原 raw；同格多频次的旧末尾 token 拆分会误授 matched，现由宿主频次校验拒绝 scalar timing。没有把药名中出现的 route 字词泛化为 route 冲突规则。

## 4. 最新真实录制离线回放

录制输入：`~/.yxdp2/m4-closeout-20261004/real-round2/run-1` 的 s1/s4/s5 snapshot 和 calls.jsonl。
金标准与覆盖分组：`~/.yxdp2/m4-closeout-20261004/evaluation`，使用现有 scorer 的 electronic v2 口径。

基线在未修改 main 代码上严格请求重放；新路径使用相同 snapshot，仅附加冻结公共 seed context；历史路径保留原无 ref snapshot。新 context 的实际医院 release 创建/选择/切换由 PG 合成测试证明，真实记录重放不冒充新增医院人工确认或真实 generation/model 运行。

执行 `regress_m4.py` 默认严格请求匹配，没有使用 `--recorded-responses` 放宽请求；它的 offline_guard 禁止 `.env`、socket 和 DB。s1/s4/s5 的 missing_request_count 均为 **0**，excluded_page_dimensions 均为空；所有计分分母保留。`closeout_m4.py --diagnostic-single` 也已执行基线和交付回放，生成页面对照/分歧统计。该诊断模式不能替代 M4 双轮真实运行、独立复核与用户抽查，因此 closeout 总体验收仍显示 NOT READY；本片只判定 S3 的离线回归。

### 4.1 每样例召回与字段准确率

| 样例 / 分组 | 召回：前 → 后 | 字段准确率：前 → 后 |
|---|---|---|
| s1 / 电子完整页合计 | 502/529（94.90%） → 502/529（94.90%） | 1603/1630（98.34%） → 1606/1633（98.35%） |
| s1 / 电子完整页 medication_order | 62/62（100.00%） → 62/62（100.00%） | 232/244（95.08%） → 235/247（95.14%） |
| s1 / 不完整页合计 | N/A（0/0） → N/A（0/0） | N/A（0/0） → N/A（0/0） |
| s4 / 电子完整页合计 | 927/1138（81.46%） → 927/1138（81.46%） | 2799/2861（97.83%） → 2806/2868（97.84%） |
| s4 / 电子完整页 medication_order | 73/75（97.33%） → 73/75（97.33%） | 223/230（96.96%） → 230/237（97.05%） |
| s4 / 不完整页合计 | 40/67（59.70%） → 40/67（59.70%） | 97/100（97.00%） → 97/100（97.00%） |
| s5 / 电子完整页合计 | 381/453（84.11%） → 381/453（84.11%） | 855/913（93.65%） → 856/914（93.65%） |
| s5 / 电子完整页 medication_order | 32/35（91.43%） → 32/35（91.43%） | 87/96（90.62%） → 88/97（90.72%） |
| s5 / 不完整页合计 | 77/100（77.00%） → 77/100（77.00%） | 157/172（91.28%） → 159/174（91.38%） |

字段分母上升来自此前被丢弃的原始 route 字段被保留，不是新增模型召回。其余维度的 recall_n/recall_d、field_n/field_d 均不变；完整逐维度计数保存在回放 comparison.json。scan_complete 在这三个录制的当前金标准组内均为 0/0，报告 N/A，不当作 100%。

### 4.2 原 spans、覆盖、分组、来源策略与 legacy

| 样例 | facts 数前→后 | items / unresolved / excluded 前→后 | 物理行决策前→后 | 原 outcome atoms 前→后 |
|---|---|---|---|---|
| s1 | 671→671 | 76→76 / 2574→2574 / 48→48 | 46→46 | 2350→2350 |
| s4 | 1570→1570 | 85→85 / 4130→4130 / 127→127 | 59→59 | 3309→3309 |
| s5 | 579→579 | 38→38 / 2183→2183 / 5→5 | 42→42 | 2651→2651 |

原 outcome 的 atom id、status、reason_code 全部相同。对全部九个 partition 逐页调用 slim，再 compact 到 material，逐 occurrence 校验 raw/status/timing/ref：

| 样例 | 覆盖原 occurrence | 分区 entry | 分页调用 | raw/status/timing/ref 改写 |
|---|---:|---:|---:|---:|
| s1 | 2698 | 321 | 10 | 0 |
| s4 | 4342 | 388 | 11 | 0 |
| s5 | 2226 | 212 | 9 | 0 |

逐 occurrence 检查：原 fields 的删除/改写、原 field_spans 的改写、source locator/content hash/coordinates 的改写、M4 combination/report grouping 的改写，三个样例均为 **0**；occurrence 集合相同。新增 route 数 s1=3（unknown=3）、s4=7（matched=3、unknown=3、broader_only=1）、s5=3（matched=3）。

用药清单所有原 row keys 保留；order 的 group id/member index/raw、assertion、source_role、encounter_scope、name 逐项相同。source_policy 完全相同：医嘱记录不等于实际执行；administration/narrative 继续 reference_only；billing 不转成给药剂量。silent_dropping 三个样例均为 0→0。

历史适配：无 ref facts 输出与 main **结构完全相等**；无 ref 清单只新增顶层显式 legacy 标记，去掉该标记后全部内容相等，三个样例 list_id/hash 也完全相同。

### 4.3 术语状态观察

| 样例 | route matched / unknown / ambiguous / broader_only | frequency matched / unknown / ambiguous / broader_only |
|---|---|---|
| s1 | 11 / 13 / 2 / 9 | 15 / 1 / 0 / 0 |
| s4 | 20 / 5 / 2 / 7 | 4 / 0 / 0 / 0 |
| s5 | 17 / 14 / 0 / 0 | 15 / 12 / 0 / 0 |

以上是已有清单中非空 raw 词项的宿主状态计数，包含不同来源和未决项，**不是独立人工术语金标准的准确率**。本片不以“非空”当正确命中，不把缺失字段计入 unknown，不把上位/歧义/未知升为 matched。计算边界由合成可判断输入逐项验证；没有开展 S7 人工术语标注或真实模型输出验收。

## 5. 测试与 origin/main 对比

| 执行 | tests | failures | errors | skipped | 用时 |
|---|---:|---:|---:|---:|---:|
| origin/main 冻结副本 | 11884 | 90 | 272 | 66 | 353.087s |
| 最终冻结 S3 完整 suite | 11915 | 90 | 272 | 66 | 378.013s |
| 最终 S3 专项 | 31 | 0 | 0 | 0 | 3.523s |

完整 suite 的失败 test id/type 集合完全相等：新增 **0**，消失 **0**。新增 31 个测试全部通过。终端异常消息核对仅观察到一个 coroutine 对象的内存地址变化；没有与 S3 相关的新增异常。用时仅记录本次执行，不作性能验收。

main 既有失败主要包括 fixtures 命名碰撞的 AttributeError、未随 Git 交付的本地录制/证据目录缺失、从 backend 发现测试时的既有包导入问题，以及其他旧 assertion/发布门/运行节点依赖问题。异常类型统计：AttributeError 176、FileNotFoundError 58、ModuleNotFoundError/ImportError 22、AssertionError 90，其他 16；逐条详情见 failure inventory。它们在基线已经存在，本次未扩大修复范围。

`git diff --check` 通过；最终完整 suite 开始后 22 个实施/测试文件的 SHA-256 未变化。

完整 suite 从 `backend/` 执行，使用指定 `pharmacy_review_vocab_test` DSN、相同 Python 环境和测试隔离 bootstrap（模型 mock、独立 Redis、临时 storage）；main 基线来自 `git archive origin/main` 的独立只读源代码副本，补有指向原对象的本地 Git 元数据以使既有 Git 依赖测试可比，没有创建 commit 或修改用户的 refs/index。

S3 相关既有选择：facts、fix2/fix4/fix7/fix9、facts_speed/storage、medication projection/service/tool、run_context、material compute/blocks/blocks_pg。新断言覆盖 §8.3 上表。只修改了原速度测试的 `slow_manifest` mock，让它转发新增 pinned keyword；原 lease-expiry 断言仍执行。

完整 suite 的既有失败不在本片扩大修复。失败 inventory 与完整 traceback 留在外部证据目录，可逐 test id 对比；不能称完整 suite 全绿，也不能将 M4 旧准确率门未达标说成 S3 修复完成了整个 M4。

## 6. 可复现命令与证据位置

外部证据根：`/Users/ryan/.yxdp2/vocabulary-s3-20261005`（下称 `$S3_EVIDENCE_ROOT`；该名称仅用于下列命令展示）。原始 patient material 没有写入此报告或仓库。

```bash
S3_EVIDENCE_ROOT=/Users/ryan/.yxdp2/vocabulary-s3-20261005

# 新路径：manifest 的 snapshot 仅增加冻结 seed context，recording 指向最新原 calls.jsonl
backend/.venv/bin/python tasks/patient-record-platform/evaluation/regress_m4.py \
  --manifest "$S3_EVIDENCE_ROOT/pinned-manifest.json" \
  --output-dir /absolute/new-external-replay-directory \
  --evaluation-dir /Users/ryan/.yxdp2/m4-closeout-20261004/evaluation \
  --baseline-dir "$S3_EVIDENCE_ROOT/before/system-facts"
# 历史路径：换用 $S3_EVIDENCE_ROOT/manifest.json

backend/.venv/bin/python tasks/patient-record-platform/evaluation/closeout_m4.py \
  --run-dir "$S3_EVIDENCE_ROOT/frozen-replay-pinned/system-facts" \
  --evaluation-dir /Users/ryan/.yxdp2/m4-closeout-20261004/evaluation \
  --output-dir /absolute/new-external-closeout-directory --diagnostic-single

# 从 backend/；main 的不可变导出和当前代码执行相同命令
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test \
  PYTHONPYCACHEPREFIX=/private/tmp/vocab-s3-pycache \
  .venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

| 证据 | 外部根目录下位置 |
|---|---|
| 实施文件 SHA-256 与基线 SHA | `implementation-files.json`（22 个实施/测试文件；最终完整测试期间未变化） |
| main 基线完整测试 | `origin-main-final-suite.log`、`origin-main-failures.json` |
| 最终完整测试/逐 test id 差集 | `frozen-full-suite.log`、`suite-comparison.json`、`frozen-failures.json` |
| 最终 31 个 S3 专项测试 | `frozen-targeted.log` |
| 未修改 main 的严格录制基线 | `before/comparison.json`、`before/system-facts/`、`before-closeout/report-m4.md` |
| 最终新模式严格回放 | `frozen-replay-pinned/comparison.json`、`frozen-replay-pinned/system-facts/` |
| 最终历史模式严格回放 | `frozen-replay-legacy/comparison.json`、`frozen-replay-legacy/system-facts/` |
| 最终 closeout 计分/页面与分歧对照 | `frozen-closeout-pinned/report-m4.md`、`frozen-closeout-pinned/system-facts/` |
| 两个模式的药品清单/原始项核对 | `medications-before-v2/`、`frozen-medications-pinned/`、`frozen-medications-legacy/`、`preservation.json`、`frozen_preservation.py` |
| 所有 outcome 与所有分页 compact 核对 | `delivery-audit.json`、`audit_delivery.py`（同样启用 offline_guard） |

## 7. 范围结论

**READY（仅 S3 已批准的离线实施/回归范围）。** 固定快照、原文/出处保存、全部消费分支、历史适配和每日量语义门已闭环；最新录制全部严格重放，M4 召回无退步，原证据/覆盖/分组/来源策略无变化，完整 suite 相对 main 无新增失败。

完整 suite 本身仍有 main 既有失败；M4 的全项目真实双轮/人工验收仍为 NOT READY。这两项不被本报告改称通过。没有提交、推送、合并或发布。

Later：独立人工术语准确率、更多医院术语/真实调用验收属于 S7；完整 suite 既有失败单独处理。Not needed：扩展单位/体重/时长、改临床准入码、全局模型政策、新服务、UI 或其他消费链迁移。
