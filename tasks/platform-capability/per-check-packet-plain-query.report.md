# 逐项小包：纯原文检索词修复

状态：**READY（本包实现与指定验证完成）**。纯原文查询修复、聚焦回归和零跳过平台验收均已完成；唯一一次真实 s4 已送达第 7–9 页围手术期相关条款，但仍未出现 `issue/no_concern`。父运行 success 只证明技术收尾，不证明临床判断成功。

## 冻结目标与范围

目标：去除检索词里的流程说明、文档名和 JSON 结构键，让本检查项声明原文进入既有检索链。完成条件：纯文本/规范化/上限/hash 回归通过；同一探针记录修改前后页码和命中数；平台零跳过；同一未发布草稿只执行一次 s4，报告实际交付、结论和成本。

已读 AGENTS 的 Decision and Execution Standard、两份优先文档、PR3b 报告及 Skill 创建协议/能力来源索引。用户明确授权本次平台修改及草稿测试。复用现场 `per_check_packet_retrieval.prepare_references` → search tool → retrieval gateway → bounded reader → 原依据门与公共封存；不创建、迁移、发布或接线新的技能资产。沿用草稿 `ce28bd00-d308-4a8b-aad4-0b8bc275a260`，现场 API 确认未发布。

Now：查询数据构造、相关回归、指定探针与一次 s4。Later：检索截止时间波动、模型引用未发送文字、相关条款已送达而仍需人工的后续诊断。Not needed：领域专用词、额外补检、模型/预算/并发/ACL/投影修改、新服务、追加 s4 或扩展评测。

## 修改与因果链

原实现把 label、instruction、references、fields 等序列化为 JSON；流程和结构词成为检索输入。现在固定顺序为：规范化后的本项 `source_quote`（缺失/空白时用 label）→ 声明的 `object_scope.text` → 声明 `focus_fields` 的原值。文本使用 NFKC 与空白折叠；结构值只展开叶值，不输出键或 JSON 包装。病历输入的 `{object_id,value,originals}` 包装只取授权原文 `originals`，不加入对象身份或派生值。未声明字段、其他检查项、instruction、文档名、section_path 不进入查询。

保留字段授权校验、缺失字段 gap、原值去重、16,000 字符上限及既有 `digest(query)`；不截断、不调用模型生成检索词。保留 TOP_K=3、MAX_READS=3、一次准备与一次 search；exact-section 分支、候选策略、读取和引用门未改。`reference_manifest` 参数保留以维持现有调用接口。

生产修改仅 `backend/app/services/per_check_packet_retrieval.py`。更新两个原回归模块，新增 `test_per_check_packet_plain_query.py` 五项合成回归。manifest 的原分组及模块内容完整保留，只在末尾追加 `packet-plain-original-query`。

## 同一探针：前六候选

复用题面探针的同一检查项原文与范围声明；同一指南 `3c5ba92b-8d35-4fab-a53c-bfec1e42d687`、`admin_diagnostic`、`candidate_budget=12`、`context_token_budget=0`、`allow_linearrag=False`、`query_title_context=True`。修改前调用本分支旧构造函数快照，修改后调用实际新函数。生成模型调用 0；embedding/rerank 不计为生成模型。

| 检查项 | 修改前前六页 | 修改后前六页 | 含“围手术期/切口”候选数 |
|---|---|---|---|
| selection | 5、5、21、7、23、22 | 8、8、21、5、9、24 | 2 → 5 |
| duration（补查） | 5、82、21、70、51、5 | 9、7、8、7、21、9 | 1 → 4 |

selection 与题面页码、计数一致。duration 本次旧排序与题面 `[5,81,82,21,70,51]` 有差异，新页码一致但命中计数是 **4，未复现题面 5**；计数按候选正文的字面“围手术期/切口”计算，不能仅按页码算命中。

初次 duration 新查询返回零候选，保留在 `query-probe.json`，该次未采集 trace，不能判定原因。为解释异常只补查该项的旧/新/未规范化原文三个直接检索；新查询和未规范化原文对照均为上述页码、4 条，均 `retrieval_status=complete`、`deadline_exceeded=false`（2,046.6 / 871.6 ms）。旧查询也 complete（3,071.0 ms）。不把零候选隐去，不宣称其根因已经证实，也没有为此修改检索截止时间或加入自动重试。

证据：`query-probe.json`、`duration-probe.json`、`legacy_query.py`、`query_probe.py`、`duration_probe.py`。只保存页码、布尔标记、计数、哈希及受控状态。

## 唯一一次真实 s4

运行 `79f4c88f-6623-4c02-b733-f20563870776`。8017 隔离实例、启动前确认为空的 Redis DB 9、随机 `packplain_eval_*` runtime schema，捕获和临时制品位于本工作区 `.private-run/`。模型配置只由主仓 `scripts/dev/run-with-local-env.sh` 加载；没有重启 8000/3000。

同 PR3b 的完整表单输入哈希一致（`b0db8265ee0b4166dcd4b0836ca95db6e45c48a4243874d01428c59044e8bdb3`），持久审计的模型集合一致、禁用模型使用 false。原公共 seal、保存结果校验和 workbook 生成验证通过。

| 对象 | 检查项 | actually_sent 页码 | 发送字符数 | 围手术期相关条款 | 最终代码 |
|---|---|---|---:|---|---|
| 2 | selection | 8、8、21 | 959 | 两个第 8 页窗口相关；21 页窗口与 PR3b 正文哈希一致，仍是管理统计条款 | manual_required |
| 7 | selection | 8、8、21 | 959 | 同上 | manual_required |
| 2 | duration | 9、7、8 | 1,123 | 三个窗口均在围手术期预防用药相关条款 | manual_required |
| 7 | duration | 9、7、8 | 1,123 | 同上 | manual_required |

“相关”由既有指南第 7–9 页位置及窗口正文词项联合核对；不是仅根据检索排名，也不代表这些片段足以完成具体对象的判断。窗口身份、actually_sent、字符数、正文 hash 和词项计数见 `delivery-quality.json` 与 `real-summary.json`。四包均逻辑准备 1、search 1、read 3；仍保留 `packet_reference_incomplete_section` / `read_limit`，没有补读或放宽证据门。

| 检查项 | manual_required | out_of_scope | issue | no_concern | not_checked |
|---|---:|---:|---:|---:|---:|
| selection | 4 | 4 | 0 | 0 | 0 |
| duration | 4 | 4 | 0 | 0 | 0 |
| first_dose_timing | 4 | 4 | 0 | 0 | 0 |
| pediatric_dose | 4 | 4 | 0 | 0 | 0 |
| 总计 | 16 | 16 | 0 | 0 | 0 |

对象 1/2/6/7 各 manual_required 4；对象 3/4/5/8 各 out_of_scope 4。**未出现非人工的 `issue/no_concern` 有据结论，因此没有这两类结论的规范依据页可报告。** 16 个 out_of_scope 属于已封存的范围先判，引用对象原文第 61 页；它们不等同于 selection/duration 的临床核查成功。范围阶段的发送验证不属于本次 packet 窗口复核，未把缺少 packet 窗口误报成未发送。

最终 citation_rejected=1，发生在对象 2/duration，拒绝代码 `quote_not_actually_sent`=1；source_page_mismatch=0，格式失败=0。26 个持久包提交响应用实际解析器复验均为 accepted，中间轮也未发现格式解析失败。该项仍为 manual_required，没有把未发送引文变成已接受证据。其他目标项同样 manual_required；仅凭 input_gap 等代码不能归因于具体临床信息缺口或模型能力，本包未越界修复。

| 指标 | PR3b | 本次 |
|---|---:|---:|
| 持久耗时（秒） | 151.357 | 112.941 |
| 生成 HTTP / 逻辑调用 | 35 / 35 | 27 / 27 |
| 输入 token | 129,150 | 110,692 |
| 实际执行包 | 24 | 16 |
| manual_required / out_of_scope | 24 / 8 | 16 / 16 |
| issue / no_concern | 0 / 0 | 0 / 0 |
| 最终 citation_rejected 项 | 0 | 1 |
| 最终 source_page_mismatch | 0 | 0 |
| 格式失败包 | 0 | 0 |

未知输入 usage 次数为 0；墙钟 114.114 秒。范围调用 1 次（输入 1,785 token），包调用 26 次（输入 108,907 token）；调用统计不含 embedding/rerank。表单相同，但范围阶段从 24 包变为 16 包，因此耗时、调用数、输入 token 的下降不能全部归因于纯文本查询；本次真实运行与离线测试没有重叠。范围波动没有通过硬编码排除对象来修复。

## 验收与清理

新增 5 项修复前：4 失败、1 错误。修复后聚焦：**138 项通过，失败 0、错误 0、跳过 0，42.276 秒**（runner 45.233 秒）。覆盖纯文本白名单、顺序、原值包装、缺失原文回退、未声明字段隔离、无变异、Unicode/空白、上限和 hash，并保留一次准备、授权漂移、实际交付及错误引用负例。

平台首轮：2,626 项，失败 1、错误 0、跳过 0，696.272 秒。唯一失败为 `test_middle_retest_defects.RecognitionPolicyContractTests.test_node_consumer_contract_for_table_paragraph_and_heading`；此工作区准备时遗漏 `agent-runtime/node_modules`。补上复用主仓已安装依赖的临时链接后，完整重跑为 **2,626 项通过，失败 0、错误 0、跳过 0，682.272 秒**（runner 686.478 秒）；原失败测试本轮通过。首轮失败日志保留，没有删掉或跳过该测试。

测试与真实运行均取得 `/tmp/yxdp2-test-all.lock`；所有四次测试启动前 pg_stat_activity=25，达到 45 时 runner 每 60 秒复查，不并发启动第二套。独立 `packet_plain_20261010_test` 每次用后删除；manifest 原分组比较通过。`final-state.json` 再核验：测试库 0、随机 runtime schema 0、Redis DB 9 剩余键 0、私有目录不存在、验收冻结源码漂移 0。`git diff --check` 通过。

真实隔离进程已停止，随机 runtime schema 已删除，Redis DB 9 本次生成 2 个键已删除、剩余 0。`.private-run/` 的正文、stream、日志、workbook、artifact 和 capture 已全部删除。保留结构、代码、计数、哈希和公共运行身份，未交付病历原文、姓名或编号。

临时 backend/.venv、frontend/node_modules、agent-runtime/node_modules 链接已全部移除，只复用了主仓已安装依赖，未安装依赖或修改主仓。HEAD 与本地 origin/main 均为 `74cf4dfa65b0dbfce9d5cf085c0910a11c405586`。

未 SSH、Git 写操作、commit/push 或技能发布；提交交由 Claude。既有 `.codex-out/` 保留。证据与复核脚本位于 `per-check-packet-plain-query.evidence/`；`real-identity.json` 和 `submission-started.json` 防止真实脚本自动重放，不能直接再次执行。真实、探针和分析 runner 通过 `safe_exec.py` 抑制未列入白名单的输出；测试 runner 使用独立白名单和其余输出的哈希。

复跑平台脚本需恢复上述三个缺失目录的临时依赖链接；以主仓已安装 Python，经主仓环境加载脚本调用本工作区的 `run_tests.py platform`。真实脚本保留一次提交标记，不重放。
