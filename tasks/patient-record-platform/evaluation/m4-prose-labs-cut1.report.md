# M4 正文化验第一刀实施报告

日期：2026-10-06。分支：`fix/m4-prose-labs-cut1`；基线 HEAD / 本机 origin/main：`668b06268415a8fc51230920f79b2ef347f72a20`，已含 #698。批准方案全文逐字节归档于 `tasks/patient-record-platform/m4-prose-labs-plan.md`；归档保留原方案的历史状态，实施授权以用户本次指令为准。

**第一刀的录制双轮验收通过：预注册 11 条每轮全部恢复，全部 needs_review；s1/s4/s5 的旧事实、原值、出处与质量状态全量保留。真实新生成双轮未执行，整个 M4 仍未达标。**

## 1. 唯一目标与根因

本刀只保留已经交付、能在单 atom 唯一证明名称—原数值—可选单位绑定的正文候选。冻结目标为方案预注册的 s4 11 条状态冲突缺口，两轮分别验收，禁止合并两轮凑数。

原链路：同一 ref 被模型同时写入 facts 和 needs_review → 一致性处理产生 COVERAGE_INVALID → 在 validate_fact 前过滤候选 → 已有局部重试仍未交付目标。没有输出截断、请求缺失或提示契约漂移；增加模型轮次、全文解析器或逐项模型协议不能直接关闭这个阻断。

## 2. 实现与边界

- `patient_record_fact_prose_labs.py` 对既有候选做宿主确认，不枚举遗漏项目。只接受 text_layer 正文、局部检验上下文、唯一连续字面项目；不接表格/检验原单、不可用质量、结构缺陷、跨 atom 候选、显式 failed/no_fact 或组合归属不明候选。
- 只容许空白、冒号、原数值、有限单位及紧邻原文箭头。数值精度、比较符、单位及箭头均由原始字符切片保留，不计算异常，不改写名称，不补单位。新增 `个/[μµu][lL]` 是可审核的计数单位语法，没有新增患者项目词表。
- 在 repair/filter 前冻结候选。候选仍经过 validate_fact、计数规则、revalidate_result；确认失败继续旧流程。所有宿主事实固定为 needs_review，atom 的 COVERAGE_INVALID 和 observations dimension_gaps 留存，未获宿主资格的兄弟项目仍走原失败/核对语义。
- `prose_lab_binding` 仅为宿主事实的原始 atom 字符位置元数据；没有修改 Extraction/CompactFact/FactCandidate 的模型 schema、prompt、请求 source_items、atom 或窗口预算。正文已有 joined atom 继续使用原物理来源展开，但宿主项按精确位置绑定重复的单位/箭头，避免全 atom 的首个同值字符借给后一个项目。发布复验重算绑定，并核对原 source/sources；篡改原值、位置、物理 unit 或 confirmed 状态均拒绝。
- 同一名称/结果出现位置只有一个所有者；部分/完整可选字段提议不制造第二条事实。局部重读不能覆盖宿主原值或解除冲突；同名但能证明为另一位置的结果保留原流程。
- 日期仅保留候选已交付且原文明确引导本数值列表的时间；新日期、句子及事件终止共享。不借入院/签名日期。历史、外院、参考范围、目标、计划等宿主资格拒绝；不明日期留空并需核对。

RULESET **/32 → /33**：产出和持久化出处发生改变，旧代事实缓存不能沿用。请求/提示契约不变，因此录制可严格重放。两处旧版本断言同步更新；评分及金标未修改。未更改 literal_recovery.recover 的 forbidden 集合。

## 3. 严格录制重放

输入：`~/.yxdp2/m4-labs-20261006/real/run-{1,2}/`；金标/转录完整性：`~/.yxdp2/m4-closeout-20261004/evaluation/`。baseline 关闭新宿主路径并使用 /32，最终事实的 ID、全字段、来源与 quality 多重集合逐条等于录制真实产物，再启用 /33 比较。目标在新代码运行前按旧缺口、正文完整页、有单位数值、原始 facts+needs_review 已交目标候选冻结为每轮 11 条；本机只保存目标哈希，不保存患者内容。

| 样例 / 轮次 | 严格匹配调用（前后相同） | 原事实 → 新事实 | 原事实/字段/出处/质量丢失或改变 | 目标恢复 | 新增 confirmed |
|---|---:|---:|---:|---:|---:|
| s1 / 1 | 193 | 681 → 681 | 0 | — | 0 |
| s4 / 1 | 417 | 1576 → 1587 | 0 | 11/11 | 0 |
| s5 / 1 | 259 | 608 → 608 | 0 | — | 0 |
| s1 / 2 | 188 | 669 → 669 | 0 | — | 0 |
| s4 / 2 | 402 | 1590 → 1601 | 0 | 11/11 | 0 |
| s5 / 2 | 249 | 603 → 603 | 0 | — | 0 |

六组缺请求、提示/请求契约漂移、发布复验失败均 **0**。s4 每轮 11 个宿主项位于同一个冲突 atom；该 atom 的 needs_review / COVERAGE_INVALID 及 observations 缺口仍在，不能把这段描述为无错误成功。

### 电子完整页：旧/B 口径同时报告

| 样例 / 轮次 | 旧化验：基线 → 当前 | B 化验：基线 → 当前 | B 总召回：基线 → 当前 |
|---|---|---|---|
| s1 / 1 | 91/96 → 91/96 | 84/89 → 84/89 | 492/522 → 492/522 |
| s4 / 1 | 282/388 → 293/388 | 272/376 → 283/376（75.27%） | 945/1126 → 956/1126 |
| s5 / 1 | 7/10 → 7/10 | 7/10 → 7/10 | 388/453 → 388/453 |
| s1 / 2 | 91/96 → 91/96 | 84/89 → 84/89 | 496/522 → 496/522 |
| s4 / 2 | 284/388 → 295/388 | 274/376 → 285/376（75.80%） | 937/1126 → 948/1126 |
| s5 / 2 | 7/10 → 7/10 | 7/10 → 7/10 | 385/453 → 385/453 |

旧总召回分别为 s1 499/529、503/529 不变；s4 955/1138→966/1138、947/1138→958/1138；s5 388/453、385/453 不变。七个非化验维度的逐维召回、可比字段分子/分母全部不变。

新增都是完整页正文数值项；原单、检查报告、定性及不全页没有新增，没有表示变更或金标口径变更。s1 原化验字段 408/408 两轮不变；s4 原字段 1129/1151、1129/1149 原样保留，新增可比字段各 **28/28**，合计 1157/1179、1157/1177；s5 18/18 两轮不变。全事实原字段和来源保留比指标更强，也覆盖非配对事实。新增字段评分吻合不等于临床人工终审；宿主项仍需核对。

## 4. 测试、隔离与复现

最终聚焦回归 **64 项，0 失败/0 错误/0 跳过**，含 14 项新回归。覆盖：原精度/比较符、缩写连写、物理跨行、原箭头、计数单位、缺单位、参考范围/计划/历史/外院/目标、不可用来源、重复出现歧义、可选字段重复提议、重试覆盖、兄弟项目、日期作用域、grouped dimension_gaps、发布篡改拒绝及原有 Round2/Round3 回归。

全量后端最终冻结运行：**12,788 项，0 失败、0 错误、114 跳过，OK**；测试执行 538.175s，含初始化的 runner 总耗时 548.50s。跳过项不计作验证通过。独立库 `m4_prose_cut1_74203_test` 已 DROP；维护库复查本任务全部测试库剩余 **0**。该轮底层 Unix socket 连接 7,291 次；TCP/socket 的 PostgreSQL 系统标识已核对相同。六个代码/测试文件相对开跑哈希漂移 **0**，方案归档逐字节一致，`git diff --check` 通过。最终计数与复查在 `.codex-out/final-verification-counts.json`。

此前中断的三次全量不计通过证据：配置测试的合成 .env 路径处理、单一出现位置所有权修复、空结果候选资格拒绝分别完成后重新冻结代码运行。

TCP 完整运行执行 12,721 项，10 失败/27 错误/100 跳过，独立库已 DROP；堆栈反复报本机 127.0.0.1:5432 无法分配客户端地址，导致接口 500、JSONDecodeError 和 setUpClass 失败。临时 runner 只把该任务独立测试库的底层连接切到已存在的 `/tmp/.s.PGSQL.5432` Unix socket，原逻辑 DSN/测试库名称/网络与 DB 隔离校验保留。失败相关四模块复跑 43 项，0 失败/0 错误；735 次 socket 连接，库已 DROP。此处没有修改应用、测试断言或数据库基础设施。

全量使用独立空的 `*_test` 库，私有 Redis、mock 模型、临时测试存储；finally DROP 并复查不存在。`test_nanobot_config*` 仅在临时 runner 内把合成文件名与备份 glob 改为 `.env.fixture`，保留测试及全部断言；21 项配置测试独立通过。任何真实 `.env` open 仍被 audit hook 阻断。`ALLOW_UNSAFE_REPO_STORAGE=true` 仅供本次 .codex-out 内一次性测试存储，不改生产配置。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-proselab1
PYTHONDONTWRITEBYTECODE=1 \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  .codex-out/verify_prose.py
PYTHONDONTWRITEBYTECODE=1 \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  .codex-out/run_tests.py
```

离线脚本在应用导入前启用 `offline_guard()`，禁止网络、DB 及 .env 读取；患者材料仅在 RAM，不写 facts/回执/患者文本。临时脚本、计数和日志均在 `.codex-out/`：`prose-preregister.json`、`prose-replay-counts.json`、`prose-replay.log`、`prose-focused-final.log`、`backend-full-final-socket.log`（最终）、`backend-full-frozen.log`（TCP 失败诊断）、`socket-focused.log`、`code-hashes.json`、`test-isolation/`。没有导出仓库副本、真实生成调用、业务库写入、commit/push/merge/发布。

## 5. Claude 真实独立双轮命令（本次未执行）

另行获准真实运行后，从本分支执行；需由安全途径注入既有 PG_DSN、SETTINGS_ENCRYPTION_KEY 与真实模型环境，不读/source .env。固定快照取本次基线 run-1，生成两轮独立调用，不合并结果。新根目录要求不存在。

现有 resolver 会补齐/更改缺失的专用路由，故先只读确认路由已完整且一致；缺失即停止。运行期间冻结路由、代码、输入、金标及覆盖清单，模型采用当前代码规定的 `qwen3.8-27b`，不得静默替换。

```bash
set -euo pipefail
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-proselab1
M4_PROSE_ROOT="$HOME/.yxdp2/m4-prose1-$(date +%Y%m%d)"
M4_PROSE_PYTHON=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
: "${PG_DSN:?须先注入既有进程环境}"
: "${SETTINGS_ENCRYPTION_KEY:?须先注入既有进程环境}"
test ! -e "$M4_PROSE_ROOT"

PYTHONDONTWRITEBYTECODE=1 "$M4_PROSE_PYTHON" - <<'PY_ROUTE'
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
    rows = conn.execute('''SELECT r.task_name,r.capability,r.model_id,m.model_name,
        m.status AS model_status,p.status AS provider_status
        FROM llm_task_routing r JOIN llm_model_registry m ON m.model_id=r.model_id
        JOIN llm_provider p ON p.provider_id=m.provider_id
        WHERE r.task_name=ANY(%s)''', (list(TASKS),)).fetchall()
    if not (len(rows)==len(TASKS) and {r['task_name'] for r in rows}==set(TASKS)
        and len({r['model_id'] for r in rows})==1
        and all(r['model_name']==MODEL and r['capability']=='chat'
            and r['model_status']==r['provider_status']=='enabled' for r in rows)):
        raise RuntimeError('PATIENT_RECORD_ROUTES_NOT_FROZEN_STOP')
print('existing patient-record routes verified')
PY_ROUTE

mkdir "$M4_PROSE_ROOT"
PYTHONDONTWRITEBYTECODE=1 "$M4_PROSE_PYTHON" - "$M4_PROSE_ROOT" <<'PY_MANIFEST'
import json, sys
from pathlib import Path
root=Path(sys.argv[1]); source=Path.home()/'.yxdp2/m4-labs-20261006/real/run-1'
manifest={s:{'snapshot':str(source/f'{s}.snapshot.json')} for s in ('s1','s4','s5')}
assert all(Path(v['snapshot']).is_file() for v in manifest.values())
(root/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
PY_MANIFEST

LLM_ENABLED=true LLM_MOCK_MODE=false PYTHONDONTWRITEBYTECODE=1 \
"$M4_PROSE_PYTHON" tasks/patient-record-platform/evaluation/run_m4_real.py \
  --manifest "$M4_PROSE_ROOT/manifest.json" \
  --run-dir "$M4_PROSE_ROOT/real" --runs 2 --execute-real

for M4_PROSE_RUN in 1 2; do
  PYTHONDONTWRITEBYTECODE=1 "$M4_PROSE_PYTHON" \
    tasks/patient-record-platform/evaluation/score_m4.py \
    --evaluation-dir "$HOME/.yxdp2/m4-closeout-20261004/evaluation" \
    --system-dir "$M4_PROSE_ROOT/real/run-$M4_PROSE_RUN" \
    --samples s1 s4 s5 --electronic-v2 \
    --lab-policy-b-snapshot-dir "$M4_PROSE_ROOT/real/run-$M4_PROSE_RUN" \
    --output-dir "$M4_PROSE_ROOT/score-B/run-$M4_PROSE_RUN"
done
```

需核验新 meta 的 /33、输入/提示/模型/policy 哈希，最终事实与字段/出处回执，不以模型输出列表算恢复。按本机冻结目标哈希关联原始金标，每轮必须独立恢复 11/11；报告 s1/s4/s5 全部旧正确事实和关键字段、单位/比较符/日期/限定语、错误关键事实不得 confirmed。评分会同时保留旧指标和 B 指标；输出含患者核对材料，留在仓库外。真实模型可能改变候选交付，离线通过不能替代新真实双轮或人工核对。

## 6. 停止范围

Now：批准的第一刀宿主确认、局部冲突协调、比例适当回归与独立库全量验证。Later：真实新双轮、无单位 3 条/跨块 1 条、定性/括号/物理次数口径及 s5 独立问题。Not needed：全文解析器、扩大模型协议、改金标、新 OCR/IR/服务/UI/Skill、全局模型或部署策略、大型 benchmark。

本次 READY 只表示第一刀实现与录制重放交付完成；s4 较差轮 75.27%、s5 70%，整个 M4 未达到化验 90%。

READY
