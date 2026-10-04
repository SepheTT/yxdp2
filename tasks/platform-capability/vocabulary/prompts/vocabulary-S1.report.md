# vocabulary S1 实施报告

日期：2026-10-05。目标：只实现已批准方案 §7 的 S1；通过 §8.1 与 §8.4 的 S1 用例，供药计算与历史冻结材料不退步。最终全量差异结论见下文。

## 范围与根因

已观察链路：独立频次/途径表及子串匹配 → q24h/qd、ivgtt/iv 等含义被合并，未知可能误计成功 → 下游供药使用错误语义；冻结材料若重建时切换词表会造成恢复漂移。S1 用一个不可变公共种子、纯整格匹配、时间结构与计算投影关闭这条链，只有 `table_supply_days.compute_supply_days` 消费新语义。

Now：版本化 seed、来源/审核、matcher/timing/projection、supply-days、材料/marker 固定 hash、legacy adapter及相应测试。

Later：S2—S7 的医院 scope、草稿/发布、待审队列、M4/用药清单/material blocks、旧处方审核引擎接线、UI及真实样例验收。S1 不代表跨医院词库已经上线。

Not needed：新增业务数据库表、外部术语服务、模型调用、单位/包装算法迁移、Skill资产改造或临床规则放宽。

## Git 与输入基线

- 工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab`，`feat/terminology-s1`。
- 开始/实现 HEAD：`9b63a25259dc2739593be001e7417bb63e284010`，已经合并当时的 main。
- 对比冻结的 `origin/main`：`7b7f0c6b9b0024fa1b180f12f1aa279d142911ce`。先固定 SHA，避免长测试期间的外部推进混进因果比较。
- 测试期间外部把 origin/main 先推进到 `85b69edb8366f09d9ab5be495ee6bd3cac55864e`（PR #633，M4 recall/basic_info，22个增量文件），又推进到 `11b296697368364fe5f63b8d009f5207eeae154f`（PR #634，药师审核材料生成工具，8个增量文件）。已逐次读取增量文件清单并检查S1路径，均未改本次S1的生产或测试文件；没有擅自合并。下述 main 基线明确指开工时冻结 SHA，不能称为最新 main 的全量成绩。
- 初始未跟踪的 `vocabulary-S1.codex.log`、`vocabulary-S1.prompt.md`、`vocabulary-v1.codex.log` 均作为用户已有文件保留。本轮没有暂存、提交、推送、发布、编辑 `.env` 或调用真实模型。

## 改动

| 文件 | 必要行为 |
|---|---|
| `backend/app/data/terminology/frequency-route.v1.json`、`manifest.v1.json` | 51个概念、107条审核别名、5种固定参数语法；包含26条国标途径与14条国标频次；字符串标准码、来源版本/条款、源表SHA及许可说明；不依赖home路径 |
| `backend/app/services/terminology_vocabulary.py` | 不可变快照、严格ref/hash核验、整格匹配、状态、原文span、时间语义及纯每日次数投影；不查询DB、不读发布指针 |
| `backend/app/services/table_supply_days.py` | 唯一新语义消费者；新结果 `supply-days/v2`；附 raw_inputs、frequency/route匹配结果、固定ref与平均标签。数量/规格/单位/包装与ceil算术延续；支/瓶的确定口服路线也加入input_refs，要求绑定原文 |
| `backend/app/services/_table_supply_days_legacy.py` | 原v1模块原样保留，仅供明确legacy adapter。与冻结main原文件逐字节相同，SHA `d7bd5015d4a19714254d509fe33b75d897bf6481103ba362bf2f3e1be2942165` |
| `backend/app/services/table_prescription_material.py` | 一次加载seed并传入每行；新材料/每张处方附独立terminology_ref（保留药名字典vocabulary_version）；cell_refs附原始raw_text，原字段/value仍沿用既有表解析；legacy返回原JSON形状 |
| `backend/app/services/table_review_service.py` | marker固定ref；read/revalidate传原marker。旧marker缺ref走确定的supply-days/v1；未知legacy版本/seed hash及显式空ref可见失败，不回落最新版；原ACL、内容、模型安全、文件/坐标和账本漂移检查保留 |
| `backend/app/services/general_workflow_v2_executors.py` | prepare节点先读既有marker，再按固定ref重建，防止恢复第一步误用新默认种子。这是S1持久化接线，不增加第二业务消费者 |
| `backend/pyproject.toml` | 将两份JSON列入Python包资源，生产不读取研究目录 |
| `backend/tests/unit/test_terminology_vocabulary_s1.py`、`test_table_review_pg.py` | 19项纯语义/供药/材料测试＋4项真实PG冻结/恢复测试；使用合成表与假模型/既有测试接缝 |
| `tasks/platform-capability/vocabulary/seed-review.md` | 来源/许可、全部安全冲突与纳入/排除决定 |

seed schema：`terminology/v1`；seed：`frequency-route/v1`；matcher：`whole-cell/v1`；scope：`public`。固定seed SHA-256：

`3ab5e613354972fa9517a7ea56f50459b22e88aad5fc7b89702deb6849f713b0`

hash覆盖生产JSON字节，包括概念、别名、语法和来源元数据；manifest校验文件，marker/ref再校验所选固定hash。ref包含mode、schema_version、seed_version、matcher_version、scope_id、content_hash。S1不存在active_release查询或release写入接口。原JSON无法提供的旧字段不在历史读取时补写，以免改变冻结hash。

## 红线与确定性结果

| 用例 | 结果/证据 |
|---|---|
| 每日一次/每日1次/1次/日/qd；每日两次/bid | 确定matched，保留完整raw；20mg×28粒、20mg单次分别28/14天 |
| bid vs q12h；qd vs q24h | concept与timing不同，适用供药倍数相同；q24h不伪造国标09、不接管临床频次准入 |
| 静滴/静点/ivgtt/静脉滴注 | iv_drip；静注/静脉注射为iv_injection；各自与国标404仅broader关联 |
| 裸iv；国标“静脉注射或静脉滴注” | ambiguous / broader_only，recognized=false；不足以选注射容器公式 |
| pivot、药名内po/bid、多个频次/途径、按需复合值 | 无整格matched；多个确定项可返回ambiguous；不取第一个子串 |
| st/prn/必要时/术前30min/术中 | event，无固定每日次数，供药gap；术前偏移仅事件属性 |
| qod | cross_day=1次/2天；默认日剂量投影拒绝；明确平均供药投影0.5/day，56天且中文标明跨日平均 |
| qm/qn/Hs | morning/night/bedtime独立事件，供药均28天，不合并概念 |
| qNh/每N小时/每日N次/N次/日/N/day | 固定登记的参数语法，保留数字/raw；零、负数、乱码、未登记语法及混合值不matched；无标准码时留空 |
| unknown / missing / 实际“其他” | 状态分开；unknown绝不recognized，不填国标其他；原词为“其他”才matched但无固定次数 |
| 全半角、中文同cell换行、混合空白 | 完整raw_text与原始cell span保留；不拼 `q1 2h`、`b id`、`iv+drip`；matcher只接收单cell，不串接不同cell/行 |
| 40mg/支或瓶、30mg单次、qd | 确定注射路线时1天，保留ceil；未知/歧义/上位路线gap；明确注射剂药名/剂型可独立证明原容器分支；明确口服保留原含量算法1.333…天 |
| 数量/规格/包装/跨量纲 | 原pack_factor、mg/g转换、明确总质量/总容积、包装冲突与跨量纲拒算延续；未借词库迁移这些算法 |
| PG freeze → marker → frozen_input → revalidate | 新marker与每张冻结处方ref一致；真实重建必须拿marker的ref，禁止选新默认；坏hash/未知legacy版本/显式空ref失败 |
| 历史marker恢复 | 合成历史v1 ledger可重建并完成3项callback；没有新增术语字段，没有hash漂移；不是历史真实模型回放声明 |

## 执行过的验证

测试统一由既有 `tests.support.test_env` 初始化：忽略root/backend `.env`，mock模型，禁用真实registry路由，去除API凭据，使用临时storage及私有Redis，限制loopback网络。全量与最终PPI回归实际使用指定 `pharmacy_review_ppi_test`；测试中存在合成DB写入，不是read-only DB验收。

1. 首组 `test_terminology_vocabulary_s1`、`test_ppi_review_s1s2`、`test_ppi_review_s3s4`：74项全部通过（1.444s）。这组在全量main基线运行期间使用独立 `pharmacy_review_test`，避免共享fixture并发；之后同组在指定ppi_test再次执行。
2. 新增S1共23项：19纯函数/材料＋4真实PG，均通过。PG用例同时验证固定ref、冻结处方、重建实参、错误版本拒绝与旧marker恢复。
3. 扩展PPI回归：最终代码再次执行182项、177通过、1失败、4错误、无skip（10.017s；首轮同样结果11.207s）。包含上述三模块，`test_table_review_pg`、`test_ppi_review_s5`、`test_ppi_studio_preview_pg`、`test_ppi_prescription_table_review_regression`、`test_prescription_review_engine_v0`、`test_ppi_table_batch_package_v2`、`test_ppi_table_batch_finding_policy`、`test_ppi_indication_and_sup_scenarios`。5个失败/错误测试全部出现在冻结main全量基线，没有新增失败。
4. 最终代码的独立legacy对比：同一个合成xlsx（两级表头、合并单元格、6行药品、带空白raw），分别在main代码与当前legacy adapter生成材料；整份JSON相等。50组频次×途径供药结果也逐项相等。比较不是“对实现自己的函数再算一次”。
5. 原legacy模块字节等于 `git show <main SHA>:backend/app/services/table_supply_days.py`；seed hash与manifest一致；`git diff --check`通过。

PPI既有失败：

- `test_ppi_rule_engine_emits_duplicate_and_ddi_with_table_cell_candidates`：期望issue，现有main返回needs_plan。
- 四个旧引擎取证测试 `test_bound_reference_docs_take_precedence_over_seed_ppi_rule_source`、`test_chart_qc_v2_retrieve_prefetches_rule_refs_before_long_retrieval`、`test_retrieve_evidence_prefers_rule_asset_source_docs_for_rule_refs`、`test_rule_asset_doc_ids_respect_readable_scope`：main已删除/缺少被mock的 `retrieve_evidence.choose_retrieval_path`。S1未修改这些模块，不扩大成旧引擎修复。

### 全量执行与比较

从两边各自的 `backend/` 执行，相同工作树venv解释器、相同指定DSN、相同discover参数。main使用本地独立临时clone checkout固定SHA，保留Git元数据；不是切换用户工作树。PYTHONPATH同时包含各自backend与repo root，兼容项目中两种测试import形式。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
TEST_ISOLATION_REPORT_DIR=<该轮隔离证据目录> \
PYTHONPATH=<该checkout>/backend:<该checkout> \
PYTHONPYCACHEPREFIX=/private/tmp/vocabulary-s1-pycache \
<工作树>/backend/.venv/bin/python -m unittest discover -s tests -t . -p 'test_*.py' -v
```

早期一次git archive探索运行：11684项、88失败、124错误、66skip；因为archive无Git元数据且PYTHONPATH缺repo root，测试环境与工作树不等价，**没有作为有效对比基线**。纠正后重跑完整main。

最终代码的全量结果：**S1 READY；全量套件不是全绿，但相对冻结main无新增失败/错误**。

| 测试代码 | 执行项数 | failures | errors | skipped | 时间 |
|---|---:|---:|---:|---:|---:|
| main `7b7f0c6b9…` | 11788 | 97 | 109 | 66 | 373.034s |
| S1最终代码 | 11811 | 96 | 108 | 66 | 341.093s |

多出的23项恰为本次S1新增测试，全部通过。解析unittest正式错误段落，按 `(ERROR/FAIL, 完整测试标识)` 比较：main有206条、最终有204条，204条均为共有，新增0条。另有2条只在main那轮出现：

- `test_existing_pg_projection_backfills_vectors_without_rewriting_pg`：基线PostgreSQL `DeadlockDetected`。
- `test_pilot_candidate_smoke_cli_writes_sanitized_artifact`：基线测试禁止字符串 `68`，生成时间戳的微秒部分恰含 `68` 而失败。

这两项相关源码未被S1修改，不将它们的本轮通过计为S1修复或质量提升。341/373秒也不是产品延迟优化结论。

首次当前全量（最后两个边界收紧前）也执行了11811项，96失败、108错误、66skip、346.244s；不是最终代码的替代证据。随后发现“marker显式空ref不能当新默认”与“容器非注射分支也须绑定确定路线”的边界，补规则及用例，再执行上述最终全量和182项PPI回归。最后这轮之后未改生产或测试文件。

有效main全量日志SHA-256：`262b001a22ef5051c3c65e00fe87ba4cf02f07c95c315e90a795d781778aa614`。

最终全量日志SHA-256：`ba2c38c5e63fd3da754f0ed5b69831738de2607b2de69ab703c0681b931d27a9`。

隔离记录：main全量5405、最终全量5436、最终PPI回归215次记录连接，数据库名称均只有`pharmacy_review_ppi_test`；三轮非loopback/被禁服务端口的拦截记录均0条。测试默认mock、凭据清理与网络guard保持启用，没有真实模型运行。

最终复核11个实现/测试文件SHA，全部与最终全量开始后记录一致；HEAD保持`9b63a2525…`，index无暂存，`git diff --check`通过。


证据目录：`/private/tmp/vocabulary-s1-evidence/`。有效main日志 `origin-main.full.valid.log`，最终日志 `final.full.log`（前一轮 `current.full.log`），最终定向 `final.ppi-regression.log`（前一轮 `ppi-regression.log`），legacy `legacy-origin.json` / `legacy-comparison.log`，完整失败集合差异在 `final-full-comparison.json`，最终11文件哈希在 `final-files.json`；隔离连接及拦截记录分别在 `main-isolation/`、`final-isolation/`、`final-targeted-isolation/`。未把完整运行日志、原PDF或医保目录搬入仓库。

## 完成边界

S1验收针对确定性语义、供药算法、固定种子和历史JSON兼容。没有测试医院隔离/发布指针（S2）、M4 generation/用药清单（S3）、收集审核/UI（S4/S5）、旧引擎新语义（S6）或真实3份患者样例（S7）。既有旧引擎的iv/q24h错误仍是后续切片的明确任务，不冒称已经全平台修复。

全量main原有失败保留为独立问题；不为让全量变绿改临床规则、模型策略或其他runtime。没有新增业务DB表，没有改数据库schema文件；测试fixture的既有schema初始化与临时schema写入不等于S1新增存储设计。
