# M4 化验口径 B 与检验报告排版修复

日期：2026-10-06。分支：`fix/m4-labs-policy-b`。基线与本机 `origin/main`：`03906f087b26a65d98ba414977d90d92c38c5c11`。

**实现及离线证据已交付；M4 内容整体未达标，新模型双轮尚未执行。** 本次只改变评分附加口径及检验报告原单同行布局读取。正文提取、模型路由、数据库业务数据、UI、发布均不改。

## 1. 冻结目标与证据边界

- 完成条件：保留旧评分，同时输出 B 化验与总召回；同住院原单重复的正文金标有可复算排除理由；修复 s4 原单中有唯一同行列边界的缺口并通过宿主事实门及发布复验；剩余正文缺口只归因；全量后端独立库 0 失败、结束 drop。
- 新口径来源：主 worktree 的 `tasks/acceptance-criteria-2026-10-05.md`（2026-10-06 用户口径 B）；基线提交还没有该文件。背景来自 `yxdp2-wt-m4-tableplan/tasks/patient-record-platform/m4-table-direct-read-plan.md` §2.3；该方案也尚未进入其分支提交。本次只读这些 worktree 的文件。
- 金标：`~/.yxdp2/m4-closeout-20261004/evaluation/`；历史两轮事实、快照、回执：`~/.yxdp2/m4-round4-step1b-20261006/real/run-{1,2}/`。同一 s 样例是一个冻结住院快照，原单只在同一样例内匹配，不跨病历。
- 历史双轮 `/29`；当前基线 `/30`；修改后 `/31`。历史双轮重评分是历史事实的分数；新增宿主读取单独离线执行，不包装成 `/31` 全流程真实双轮。
- 患者内容只在本机内存读取，输出仅计数、类型、页面号；`.codex-out/` 只存脚本、计数及测试日志。离线 guard 阻止 `.env`、网络及 DB 连接；没有真实生成模型调用，没有导出仓库副本。

## 2. 评分规则与重复计数

`score_m4.py` 通过 `--lab-policy-b-snapshot-dir` 显式启用 B，原指标及原对齐不改。原单证据来自已修订冻结金标，不能用系统当前是否抽到来决定分母。正文/原单类型来自同住院 M3 快照；同页都是正文类型可归为“正文（混合文书）”，混有原单与正文时保守不排除。

项目名只去空白、NFKC 与开头的 `★/*` 检测标记；不做包含匹配、缩写扩展或医学同义词推断。纯十进制用 Decimal 判定数学值相等，如 `4.0=4.00`，不舍入；比较符、定性结果保持字面相等。双方单位都有时必须一致，允许既有单位书写等价；相互冲突不排除。

日期只取金标明确的采样/报告时间；无日期不从住院日期补齐。只存在一个同项目原单且没有日期冲突时可排除；正文声明日期、原单日期缺失则保留。若同项目多次检测，正文必须有明确日期，该日期只对应一个原单事件且其他原单日期均明确；同日多个检测、未知日期、不同采样/报告日期、格式不明或 uncertain 金标均保留；不确定原单仍参与重复事件歧义判定，不能因它不够清晰就忽略。没有凭时间或值选择“最像”的原单。

B 先用全部住院原单分类，再分电子版/扫描/转录不全组；不能把组外原单丢掉后重新判正文。B 分子同时扣除被排除金标原本已匹配的条目，不能只减分母。系统事实不被删除；字段准确率仍报旧口径。

以下计数覆盖全部冻结候选页，两轮相同。“仅正文/未匹配”表示有限规则没有找到原单同名同值，包含定性概括和未获准医学别名，不宣称已证明原单缺少一切语义等价信息；不确定的全部保留分母。

| 样例 | 正文化验金标 | 原单已有，排除 | 仅正文/未匹配，保留 | 同名同值但日期等歧义，保留 |
|---|---:|---:|---:|---:|
| s1 | 24 | 7 | 17 | 0 |
| s4 | 240 | 21 | 202 | 17 |
| s5 | 18 | 0 | 18 | 0 |

其中 s4 电子版完整页排除 12 条、转录不全页排除 9 条；s1 7 条全部在电子版完整页；s5 无检验报告原单，正文仍全部计入。未知文书类型的 lab 金标为 0；检查报告中的 lab 金标照旧保留。

### 2.1 电子版完整页双口径召回

B 化验验收线按用户新标准为 90%；合计用于辅助诊断，不能代替各维度判定。历史旧口径照报。

| 样例/轮次 | 旧化验 | B 化验 | 旧总召回 | B 总召回 |
|---|---:|---:|---:|---:|
| s1/run-1 | 85/96 (88.54%) | 82/89 (92.13%) | 491/529 (92.82%) | 488/522 (93.49%) |
| s4/run-1 | 291/388 (75.00%) | 279/376 (74.20%) | 947/1138 (83.22%) | 935/1126 (83.04%) |
| s5/run-1 | 7/10 (70.00%) | 7/10 (70.00%) | 386/453 (85.21%) | 386/453 (85.21%) |
| s1/run-2 | 90/96 (93.75%) | 83/89 (93.26%) | 485/529 (91.68%) | 478/522 (91.57%) |
| s4/run-2 | 295/388 (76.03%) | 283/376 (75.27%) | 950/1138 (83.48%) | 938/1126 (83.30%) |
| s5/run-2 | 4/10 (40.00%) | 4/10 (40.00%) | 381/453 (84.11%) | 381/453 (84.11%) |

B 较差轮化验：s1 82/89=92.13%；s4 279/376=74.20%；s5 4/10=40%。s1 达到化验 90%，s4/s5 仍未达到。s4 排掉的完整页 12 条正文副本原本均已抽到，因此 B 化验比例略降；这是正确扣分子后的结果。

### 2.2 全部候选页辅助诊断

| 样例/轮次 | B 化验 | B 总召回 |
|---|---:|---:|
| s1/run-1 | 82/89 (92.13%) | 488/522 (93.49%) |
| s4/run-1 | 295/414 (71.26%) | 966/1184 (81.59%) |
| s5/run-1 | 13/18 (72.22%) | 459/553 (83.00%) |
| s1/run-2 | 83/89 (93.26%) | 478/522 (91.57%) |
| s4/run-2 | 300/414 (72.46%) | 971/1184 (82.01%) |
| s5/run-2 | 10/18 (55.56%) | 455/553 (82.28%) |

## 3. s4 原单 17 条为何没有格子/事实

在旧宿主重建规则上逐块定位，17 条均没有成为可用目标表格行。互斥归因如下；这里页号只作本机核对索引。

| 原始阻断 | 缺口数 | 页面 |
|---|---:|---|
| 序/代号与纯英文项目名合并；原拆分只接受中文项目 | 5 | 30:1；40:4 |
| 结果、异常符号、参考范围（有时单位）合并；不支持该列顺序的拆分 | 6 | 33:5；39:1 |
| 参考范围与单位无空白拼接，单行原单又被至少两行限制拒绝 | 1 | 41 |
| 名称与值缺少可靠项目/结果/单位/参考范围表头 | 2 | 38 |
| 代号与项目名或项目名与方法连写，无唯一字面边界 | 3 | 30:1；47:2 |

页 40 还受整页多数对齐门限制：14 行中只有 5 行满足几何对齐，即使这 5 行能逐一验证也会整页拒绝。根因是表块重建的整体准入条件与“明确表头下逐行独立可读”的需求不一致；不是已有解析表格没有被模型遍历。

最小修改：
- 仅文书类型恰为“检验报告”、选定来源是 text_layer、有有效 bbox、同页同文书且四类轴不重复时，启用有限合并块字面拆分。
- 拆分结果必须仍是原块的连续字面片段；块的物理范围必须到达相应列，不能伸入下一列；同一列多个值块、重叠值、无分隔连写均保持文本。
- 有明确表头时，检验报告可接受单行及少数独立可读行；不将不可读邻行吞进表格。报告时间/日期/编号等新报告标记终止区域；正文保持原准入规则。
- 新拆分标记沿 build_work → _table 传递 uncertain，目标恢复项为 needs_review；照旧经过 expand_layout_sources、validate_fact、revalidate_result。没有改校验门，没有按数字所在页任意借列/借单位。
- RULESET /30→/31，隔离既有生成缓存。没有新模型任务、新服务或正文提取规则。

### 3.1 离线宿主重放结果

在原快照上先用 HEAD 的旧 layout 在内存构造旧工作项，再用修改后代码构造新工作项；仅运行有新增检验报告行的 _table，并执行生产 revalidate_result。任何模型路径被本地 callback 阻断；实际触发次数两轮均 0。没有用旧模型答案冒充新增表工作项的生成结果。

| 样例/轮次 | 宿主差异候选 | 恢复历史原单缺口 | 发布复验失败 | 模型调用 |
|---|---:|---:|---:|---:|
| s1/run-1 | 0 | 0/0 | 0 | 0 |
| s4/run-1 | 15 | 12/17 | 0 | 0 |
| s5/run-1 | 0 | 0/0 | 0 | 0 |
| s1/run-2 | 0 | 0/0 | 0 | 0 |
| s4/run-2 | 15 | 11/16 | 0 | 0 |
| s5/run-2 | 0 | 0/0 | 0 | 0 |

s4 每轮得到 15 条与历史结果全字段字典不完全相同的候选，不把字段补充或表示差异都称为全新的化验事件。其中 12 条 needs_review、3 条未使用新拆分的独立完整行保持 confirmed。run-1 的 17 条目标恢复 12 条（30:1、33:5、39:1、40:4、41:1）；run-2 原本已经召回页 41 该条，剩余 16 条恢复 11 条。剩余 5 条保留，不能把几何“同行可定位”当作字段边界已可靠。

新增目标的 shared result/unit/time 关键字段差异为 0（非人工终审结论）；已配对中有 4 条名称表示差异、5 条参考范围差异，12 条 report_id 单侧缺失、1 条异常标记单侧缺失。参考范围差异中 1 条是原始全角加号仍附在参考文字中，4 条是金标比原行含更多说明。因此新增拆分目标一律需核对，不宣称字段终审通过。

以下仅是保留历史事实并附加可验证宿主事实的增量示意，不是 `/31` 整体新分数；历史原事实没有被该计算删除。

| s4/轮次 | B 化验增量示意 | B 总召回增量示意 |
|---|---:|---:|
| run-1 | 291/376 (77.39%) | 947/1126 (84.10%) |
| run-2 | 294/376 (78.19%) | 949/1126 (84.28%) |

原单新增收益不改变正文结论，s4 化验仍未达到 90%。全流程文本工作项重分组对已有模型抽取的影响须后续真实双轮确认。

## 4. 保留分母的正文缺口，只归因不改提取

电子版完整页正文缺口包含“仅正文/未匹配”及日期等歧义保留项；检查报告的 lab 维度另保留，不混入正文表。按目标名称和值在旧 atom 中唯一字面定位，再关联已录制回执；这是来源关联，不等于把整 atom 的回执证明为该目标成功。

| 样例/轮次 | 剩余正文缺口 | 来源回执需核对 | 来源已抽其他事实但没目标 | no_fact | failed | 未唯一定位 |
|---|---:|---:|---:|---:|---:|---:|
| s1/run-1 | 7 | 6 | 1 | 0 | 0 | 0 |
| s4/run-1 | 61 | 28 | 14 | 2 | 1 | 16 |
| s5/run-1 | 3 | 0 | 2 | 0 | 0 | 1 |
| s1/run-2 | 6 | 5 | 1 | 0 | 0 | 0 |
| s4/run-2 | 61 | 30 | 12 | 2 | 1 | 16 |
| s5/run-2 | 6 | 5 | 0 | 0 | 0 | 1 |

较差轮文书分布：s1 麻醉记录 7；s4 入院记录 28、日常病程 12、出院记录 18、麻醉记录 3（共 61）；s5 首次病程 6。s4 其中 60 条是定性/其他字面描述、1 条纯数值；s1 为 5 条定性/其他、2 条纯数值；s5 为 5 条定性/其他、1 条纯数值。

建议 Later：先把原单有限别名和正文定性概括的金标口径单独人工核定，再针对保留的纯数值来源追踪候选→出处门→发布。来源 needs_review/failed 的已记录原因关联：s4 run-1 为 COVERAGE_INVALID 4、FACT_SCHEMA_INVALID 3、ITEM_UNRESOLVED 2；run-2 为 10、3、2。s5 run-2 为 COVERAGE_INVALID 3。其余唯一定位来源回执没有具体 reason_code，不能补猜为某种门禁。来源 extracted 但目标未交付只能证明该 atom 产出其他事实，不能当作“正文已覆盖”。未唯一定位项先补逐项证据，不能仅凭页面归因模型漏抄。本任务不修改正文提取，不补模型轮次。

## 5. 验证与复现

- HEAD 原 layout/scorer 在内存回放新增回归：30 项运行，2 个布局断言失败、3 个 B API 缺失错误，证明原始缺口；修改后同组 30 项 0 失败/0 错误。合成配置夹具与新增边界合并检查 28 项亦 0 失败/0 错误。最初独立库自动创建遇到驱动错误类型，之后显式 CREATE，并在 finally DROP；未改测试基础设施。
- 回归覆盖：单行报告、少数可读行不吞不可读邻行、原始块覆盖单一所有权、fused 值/无表头/错文书/未选中 text_layer/重叠值拒绝、错误来源发布拒绝、单位冲突、日期歧义、同日多测、unknown/uncertain 来源保守保留；保留旧 layout 与评分回归。
- 最终冻结快照全量后端：**12,553 项，0 失败、0 错误，114 项跳过**；耗时 606.18s；独立库 `m4_labs_policy_b_closeout_test` 已 DROP，并查询确认不存在。跳过项不计作已验证。代码/测试六文件哈希与开跑时一致。最初全量的 2 个版本断言失败与 8 个夹具错误均已闭合；中途更换快照的运行不计验收证据。

本轮实际命令（虚拟环境仅复用主 worktree Python，模块来自本 worktree；临时目录由 TMPDIR 限定 .codex-out）：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
PYTHONPATH="$PWD/backend" TMPDIR="$PWD/.codex-out" \
PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  .codex-out/run_backend_suite.py

for round in 1 2; do
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
    tasks/patient-record-platform/evaluation/score_m4.py \
    --evaluation-dir "$HOME/.yxdp2/m4-closeout-20261004/evaluation" \
    --system-dir "$HOME/.yxdp2/m4-round4-step1b-20261006/real/run-$round" \
    --samples s1 s4 s5 --electronic-v2 \
    --lab-policy-b-snapshot-dir "$HOME/.yxdp2/m4-round4-step1b-20261006/real/run-$round" \
    --counts-only --output-dir ".codex-out/score-b/run-$round"
done

/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python .codex-out/replay_labs.py
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python .codex-out/body_attribution.py
```

`ALLOW_UNSAFE_REPO_STORAGE=true` 只用于明确一次性的测试存储，以满足本任务临时文件在 `.codex-out` 的约束；不改生产存储。所有本轮测试库均以 `_test` 结尾，连接私有 Redis；runner 用 postgres maintenance 创建空库，结束 finally drop 并查询确认不存在。测试自建 .env 的 writes 只允许在临时目录；内容从已记录的合成字符串在内存重放，所有磁盘 .env reads 仍被阻断。配置备份测试也从该合成内存内容生成备份，未读取现有配置。计数文件：`.codex-out/score-b/run-{1,2}/metrics.json`、`labs-counts.json`、`body-attribution-counts.json`、`full-suite-counts.json`。不提交临时目录。

## 6. 给 Claude 的真实独立双轮命令（本轮未执行）

未来单独获准真实运行后，Claude 从当前分支执行以下命令。要求已由安全途径注入现有 PG_DSN、SETTINGS_ENCRYPTION_KEY、真实模型相关进程环境；不读取 `.env`，不复制凭据。现有 resolver 在缺专用路由时会自动补齐，因此下面先只读检查：缺失或漂移即停止，不能用实跑修路由；真实运行窗口内须冻结这些路由。生产固定病历模型为 `qwen3.8-27b`，不得切换模型。独立双轮每个样例每回合重新调用，不拼两轮最优值；现有脚本保持患者输出在仓库外。

```bash
set -euo pipefail
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4labs
: "${PG_DSN:?须先注入现有环境}"
: "${SETTINGS_ENCRYPTION_KEY:?须先注入现有环境}"
test ! -e "$HOME/.yxdp2/m4-labs-policy-b-20261006-real"
# 只读确认现有专用路由；失败时 set -e 停止，不触发自动补路由。
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python - <<'PY_ROUTE'
import builtins, os, sys
from pathlib import Path
builtins._yxdp2_test_mode = True
sys.path.insert(0, str(Path('backend').resolve()))
def no_env(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes)) and Path(os.fsdecode(args[0])).name == '.env':
        raise RuntimeError('ENV_READ_BLOCKED')
sys.addaudithook(no_env)
from app.core.database import get_conn
from app.services.patient_record_models import TASKS, MODEL
with get_conn() as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    rows = conn.execute("""SELECT r.task_name, r.capability, r.model_id, m.model_name,
        m.status AS model_status, p.status AS provider_status
        FROM llm_task_routing r JOIN llm_model_registry m ON m.model_id=r.model_id
        JOIN llm_provider p ON p.provider_id=m.provider_id
        WHERE r.task_name=ANY(%s)""", (list(TASKS),)).fetchall()
    valid = (len(rows) == len(TASKS) and {r['task_name'] for r in rows} == set(TASKS)
        and len({r['model_id'] for r in rows}) == 1
        and all(r['model_name'] == MODEL and r['capability'] == 'chat'
            and r['model_status'] == r['provider_status'] == 'enabled' for r in rows))
    if not valid:
        raise RuntimeError('PATIENT_RECORD_ROUTES_NOT_FROZEN_STOP')
print('existing patient-record routes verified:', len(rows))
PY_ROUTE
LLM_ENABLED=true LLM_MOCK_MODE=false \
PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/patient-record-platform/evaluation/run_m4_real.py \
  --manifest "$HOME/.yxdp2/m4-round4-step1b-20261006/manifest.json" \
  --run-dir "$HOME/.yxdp2/m4-labs-policy-b-20261006-real" \
  --runs 2 --execute-real

for round in 1 2; do
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
    tasks/patient-record-platform/evaluation/score_m4.py \
    --evaluation-dir "$HOME/.yxdp2/m4-closeout-20261004/evaluation" \
    --system-dir "$HOME/.yxdp2/m4-labs-policy-b-20261006-real/run-$round" \
    --samples s1 s4 s5 --electronic-v2 \
    --lab-policy-b-snapshot-dir "$HOME/.yxdp2/m4-labs-policy-b-20261006-real/run-$round" \
    --counts-only --output-dir ".codex-out/labs-real-score/run-$round"
done
```

复核两轮的 ruleset `/31`、模型名、快照哈希一致、录制调用确实分轮生成；各维度独立取较差轮。原单恢复条目逐字段核对及已有正确字段守恒要单独报告。不能以本轮离线计数代替以上真实运行与人工终审。

## 7. Now / Later / Not needed

Now：双口径评分、检验报告明确同行布局、原出处门与需核对、离线恢复与独立库全量测试。Later：真实新双轮、正文保留缺口的独立修复、医学别名/定性描述金标核定、剩余 5 条原单边界核对。Not needed：新增服务/Skill、通用表格平台、模型政策变更、正文搭车修复、跨院大型评估。

未提交、推送、合并或发布。本次代码交付的 READY 不代表整个 M4 达标。

READY
