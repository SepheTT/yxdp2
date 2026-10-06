# M4 护理记录体温列第一刀实施报告

日期：2026-10-06。分支 `fix/m4-nursing-temperature`；基线 HEAD / 本机 origin/main：`03906f087b26a65d98ba414977d90d92c38c5c11`。批准方案原文已逐字归档到 `tasks/patient-record-platform/m4-table-direct-read-plan.md`，其中“尚未实施”是方案形成时的历史状态。

实施目标是让宿主读取护理记录中有明确语义、唯一时间轴和唯一体温轴的原格；目标失败金标为 s5 的 9 条护理体温。离线证明候选、来源和安全边界；真实双轮及真实异院验收由 Claude 后续执行，本报告不宣称 M4 内容验收通过。

**实现及必要性。** 生产只改两个文件：

- `patient_record_fact_table_rules.py`：有限字面标签归一化、护理体温列唯一性检查和单个数值格读取。接受中文“体温”、可选明确父标签“生命体征”、可选 `T` / 括号 `T`，以及本列表头的 `℃/°C/℉/°F`（支持括号和空白）。孤立 `T` 不授权；重复体温轴、另一测量部位或多个时间轴不授权。单位只取本格或该列标签；不转换温标、不改小数精度、不读取相邻单位列。
- `patient_record_facts.py`：表头准入复用同一标签检查；保留原行的跨行格信息；在 `_table` 构造既有 `FactCandidate`，并在语义补充和原有来源失败重试中维持同 atom 的体温系列所有权。仅映射不能解决缺单位复查、非数值/合并格拒绝和双路径重复，因此第二个文件确有必要。

字段及 spans 均来自冻结原格/本列标签；`field_columns` 记录值、时间和标签所属列，原始 atom、unit/table、页、行及文书归属保留。没有猜 cell bbox，也没有新增逐格高亮。时间只抄唯一时间列；空时间留空，部分日期保留原文且时间归一化继续为 unknown，均需核对，不补入院日期或年份。

缺单位输出中不带 `unit` 字段，候选 `uncertain=true`、事实 `quality=needs_review`。非空但多值、无法识别、单位冲突或测量格跨行/跨列时，保留语义降级和需核对回执；空格/占位符才允许 no_fact。明确直读的体温不会被模型补充、同义标签返回或来源失败重试重复/覆盖；语义失败也保留已核验的体温。模型建议映射不能把歧义体温轴授权为宿主直读。

`validate_fact`、`revalidate_stored_fact`、`revalidate_result`、`coverage` 和存储发布实现均未放宽。`FIELD_NOT_IN_EXCERPT` 原门仍在；无本行/表头出处的单位在原路径及发布复验继续被拒绝。

**RULESET 升到 `patient_record_facts/31`。** 本刀改变表映射、候选与复查语义，必须让 generation input hash 和待处理扫描与 `/30` 隔离。已有发布事实保留到新 generation 原子替换的行为由数据库回归验证，不靠版本号假定成立。两个固定版本断言同步升级；旧护理单位恢复测试显式关闭字面映射以继续验证原语义降级的拒绝→重试链，原两次调用/缺单位/发布复验断言保留。

**虚构安全用例。** 新增 `test_patient_record_facts_nursing_temperature.py` 共 17 tests，覆盖方案 7.1：普通/复合表头、换序、重复/未知轴、不同单位、本格单位、缺单位、相邻列/上一行单位诱饵、缺/部分时间、占位符、多级标签、跨行/跨列测量格、同值多时间和多页、未对齐 OCR 参考格、模型重复/覆盖、语义失败保留直读、重试所有权和伪造出处/单位的发布拒绝。相关测试与配置测试合计 67 tests，0 failures / 0 errors / 0 skips；配置测试合成文件重定向 15 次。

**原始失败复现。** 本机 `~/.yxdp2/m4-round4-step1b-20261006/real/run-{1,2}/` 的 s1/s4/s5 冻结快照、录制和原事实只读；金标读取 `~/.yxdp2/m4-closeout-20261004/evaluation/`。所有患者事实、原文、spans、来源 ID 和差异在 RAM 中；磁盘/终端只写计数与布尔。

分别在录制时代 `/29` 的实际依赖树下重放 s5 表工作项，避免把 `/30` 的不同模型请求冒充原始链路。两轮各匹配 32 个录制调用，缺请求 0、契约漂移 0。9 条遗漏金标中有重复值/重复时间，可对应 13 个匹配原格；相关原候选的单位出处拒绝计数为 13，删去无出处单位后反事实可验证事实为 13。**13 是相关来源候选数，9 是目标遗漏金标数，不能混用。** 在看新输出前，按原值、原时间和原来源固定一对一匹配，验证 9 个不同 atom；没有按新输出挑选来源或改金标。

| 两轮分别检查 | run-1 | run-2 |
|---|---:|---:|
| 宿主目标体温（不使用模型答案） | 9/9 | 9/9 |
| 原值、原时间、unit/table、文书、页、原行和字段列准确 | 9/9 | 9/9 |
| 原 spans 与摘录准确 | 9/9 | 9/9 |
| 发布前复验通过 | 9/9 | 9/9 |
| 无单位证据：unit 缺失且 needs_review | 9/9 | 9/9 |
| 该护理表规则生成的所有体温候选 | 19 | 19 |
| 生成宿主体温的模型调用 | 0 | 0 |

19 是实际符合规则的原格数量，不是本刀的真实召回增益。目标值/时间/出处完整性为 9/9，单位完整性为 0/9；不能将缺单位的评分宽容解释成事实字段完整。

**旧事实保留的离线边界。** 原录制是 `/29`，当前 main 是 `/30`，直接调用当前 Replay（含明确 diagnostic 模式）不能复用大量旧请求。六组原子归属一致，工作项数仍为 s1=102、s4=159、s5=114，coverage uncovered 均为 0。严格当前契约中能产出的 main 原事实，s1 251、s4 409、s5 147，在新规则中均逐条保留原字段及来源，丢失 0；s1/s4 工作结果不变，s5 只有 1 个护理工作项改变。这里只证明可重放部分，不能把这些残缺输出当成当前真实分数。

为扩大旧事实检查，在临时 adapter 中仅复用 `/29` 的已录制提取函数和契约，宿主映射及事实/发布门分别执行 main `/30` 与新 `/31`。这属于旧答案兼容诊断，不验证新提取契约，也不调用模型。未匹配请求仍拒绝重放，未按工作项强行套答案。其最终计数见下方补充。

| 样例 / 轮次 | main 原事实 | 新结果 | 原字段/来源保留 | 同质量保留 | 新请求不可比较原事实 | 可比较旧配对丢失 / 正确字段变错 |
|---|---:|---:|---:|---:|---:|---:|
| s1 / 1 | 730 | 730 | 730 | 730 | 0 | 0 / 0 |
| s1 / 2 | 718 | 718 | 718 | 718 | 0 | 0 / 0 |
| s4 / 1 | 1533 | 1533 | 1533 | 1533 | 0 | 0 / 0 |
| s4 / 2 | 1563 | 1563 | 1563 | 1563 | 0 | 0 / 0 |
| s5 / 1 | 613 | 620 | 601 | 601 | 12 | 0 / 0 |
| s5 / 2 | 586 | 593 | 574 | 574 | 12 | 0 / 0 |

兼容诊断中的 s5 旧配对分别为 453/451；新补充请求改变的 1 个护理工作项分别涉及 12 个旧配对，保守排除后可比较旧配对为 441/439，丢失和原正确字段变错均为 0。12 条原事实在该诊断输出中没有保留，全部属于这一个改后请求无法匹配的工作项，不能宣称已证明它们在新模型行为下不退步。新配对各 9 是兼容旧答案诊断结果，不能充当真实双轮收益。

该 adapter 严格匹配到的调用数（main→new）两轮分别为 s1 286→286 / 257→257、s4 532→532 / 532→532、s5 386→379 / 332→325；未匹配请求分别为 s1 6→6 / 7→7、s4 39→39 / 39→39、s5 16→17 / 13→14，契约漂移均为 0。既有 main 与录制其余差异不被冒充可重放；本刀独有的请求变化限定 1 个护理工作项。计数文件 `.codex-out/replay-retention.counts.json`。

冻结快照与录制结束时逐字节一致。运行入口都在 `.codex-out/`：`reproduce29.py`（由父进程通过私有 RAM 管道调用）、`replay_temperature.py`、`replay_retention.py`；应用导入前启用 `offline_guard()`，拒绝 `.env`、网络与数据库。未写出患者 facts、核对 HTML 或仓库副本。

**后端全量。** 首次运行实际 12562 tests，3 failures / 8 errors / 114 skips：两项旧 `/30` 断言、一项旧护理测试假定仍必须走模型，以及八项配置测试的合成 `.env` 写入被 guard 阻断。已修正相关测试假设；临时 runner 只在 `test_nanobot_config*` 中把 `.codex-out` 的合成文件改名 `.env.fixture` 并同步备份 glob，保留全部原测试和断言，任何真实 `.env` open 仍拒绝。首轮独立库已经 DROP。

最终冻结全量 **12563 tests，550.426s，0 failures / 0 errors，114 skips，OK**。17 项新增测试均执行；原有条件跳过如实保留。专用库 `yxdp2_m4temp_20261006_test` 已 DROP，维护库复查剩余 0。本次累计测试连接审计（含前轮）14151 条、数据库种类 1，全部是专用测试库；非本地网络尝试 0。六个代码/测试文件 hash 漂移 0，方案归档与批准原文逐字节一致，`git diff --check` 通过。最终审计 `.codex-out/final-verification.counts.json`。

正式冻结后的全量命令（runner 内设置独立 TEST_PG_DSN、TMPDIR=.codex-out、测试 bootstrap/mock/private Redis，并在 finally DROP 专用库）：

```bash
PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
.codex-out/run_tests.py
```

runner 使用 `unittest.discover('backend/tests', pattern='test_*.py')`；测试主进程输出留在 RAM，输出执行计数、失败测试 ID/代码栈位置，不输出患者内容。最终汇总 `.codex-out/full-tests.counts.json`；隔离审计 `.codex-out/test-isolation/`；源文件冻结 `.codex-out/frozen-files.json`。

**Claude 真实双轮命令（本次未执行）。** 在该 worktree 使用既有进程环境中的 PG_DSN、SETTINGS_ENCRYPTION_KEY 和已批准的真实模型配置；不 source/read `.env`，不改模型路由。脚本预期生成模型为代码中的 `qwen3.8-27b`；若实际配置/政策不同，先记录并核对，不静默换模型。真实输出保留仓库外；日期目录已存在时停止，不覆盖旧结果。

```bash
set -e
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4temp
M4_TEMP_ROOT="$HOME/.yxdp2/m4-temp-$(date +%Y%m%d)"
M4_TEMP_PYTHON=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
M4_TEMP_EVAL="$HOME/.yxdp2/m4-closeout-20261004/evaluation"

# 先确认目录不存在；run_m4_real 会拒绝复用已有 real 目录。
test ! -e "$M4_TEMP_ROOT"

PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
"$M4_TEMP_PYTHON" tasks/patient-record-platform/evaluation/run_m4_real.py \
  --manifest "$HOME/.yxdp2/m4-round4-step1b-20261006/manifest.json" \
  --run-dir "$M4_TEMP_ROOT/real" --runs 2 --execute-real

for M4_TEMP_RUN in 1 2
do
  PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
  "$M4_TEMP_PYTHON" tasks/patient-record-platform/evaluation/score_m4.py \
    --evaluation-dir "$M4_TEMP_EVAL" \
    --system-dir "$M4_TEMP_ROOT/real/run-$M4_TEMP_RUN" \
    --samples s1 s4 s5 --electronic-v2 \
    --output-dir "$M4_TEMP_ROOT/score/run-$M4_TEMP_RUN"
done
```

Claude 需在运行前记录交付代码 SHA/补丁 hash、ruleset、冻结快照/金标/覆盖清单 hash、模型与 policy hash。上述既有 manifest 指向第四轮所用冻结输入；不要以模型输出来改分母。两轮分别核对目标 9/9 原格、原时间和缺单位需核对，旧正确配对与原正确字段无损，八维度、字段完整性、关键错误和出处复验均单报；新模型补充范围内的旧事实保留必须在这里实测。`run_m4_real.py` 仅生成/复验冻结快照事实，不发布生产事实。

Now 已限于护理体温、既有事实安全链和本次离线/后端验收。Later：真实双轮与真实异院病例验收；42 列体温单、麻醉/评估表、化验布局、扫描曲线及新医院别名单独立项。Not needed：新 OCR/服务/模型、跨院配置中心、Document IR 迁移、UI、Skill 接线、全病历去重及大规模基准。本次没有 commit/push/merge/部署或业务库写入。

READY
