# material_blocks 需求范围台账修复

## 目标与边界

关闭已证实的范围错误：需求范围外药物不应因缺少该专业的维度或依据而成为“未检查”；完整冻结清单中没有相关用药时，结论为“无相关用药/不适用”。验收：两轮目标大病历均 60 条不适用、0 条未检查、0 个无意义问题；两个对照的专业结论不变；独立库全量后端 0 失败并 drop。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-scope`，分支 `fix/material-scope-ledger`，起点 `8ac208518`，已含 #686/#687/#688/#690。未修改 Skill、类别资产、模型策略、部署或 UI；未调用真实生成模型，未读取仓库/用户 `.env`，未输出患者原文，未导出仓库副本。私有输入和测试证据仅在 `.codex-out/material-scope/`。未提交、推送或部署。

## 已核实根因

两轮正式父 run：`db4f4f55-0b59-4a1c-bcdb-3deecb80448c`、`49943d22-2fdf-40f0-87e8-e64b68a8219a`。沿用原批量顺序：第一项是范围内对照，第二项是范围外对照，第三项是目标大病历；不在报告打印患者身份或药物原文。

目标子 run：`fbf18220-b0c6-4224-ac4c-eac4c5ef6157`、`14423b89-de77-4898-adc8-1fb3bf61db71`。每轮三个模型草稿均已持久化并通过报告级格式处理；没有证据支持将这次错误解释为传输或整份 JSON 格式失败。

| 原因码/规则 | 第一轮计数 | 第二轮计数 | 具体触发 |
|---|---:|---:|---|
| `not_applicable_scope_unconfirmed` | 27 | 27 | 第二、三材料批各 15、12 条；模型给出不适用，但宿主 `scope_screen.status=undetermined`，`_validate_ledger()` 要求必须等于 `outside_scope` |
| 模型类别 `outside_requirement` 被上述规则拒绝 | 20 | 20 | 表外其他药类 |
| 模型类别 `basic_infusion` 被上述规则拒绝 | 6 | 6 | 基础输液类别 |
| 模型类别 `solvent_or_carrier` 被上述规则拒绝 | 1 | 1 | 溶媒/载体类别 |
| 最终 `ledger_invalid`（“台账校验未通过”） | 15 | 27 | `_validate_ledger()` 将不适用行改为未检查；第一轮第三批的 12 条随后又被下行覆盖 |
| 最终 `batch_no_valid_judgement` | 23 | 11 | 第一批 11 条原始未检查；第一轮第三批另有 12 条被覆盖。不是模型完全没有返回台账 |

第一批的 11 条，模型描述的药品类别为：中成药 3、祛痰药 1、补钙药 1、维生素补充药 1、免疫抑制剂 2、降压药 1、糖皮质激素 1、止血药 1。模型因没有这些药物的专项审核依据而把维度写为未检查；这是把需求范围外的专业工作当成了材料缺口。

因果链：原 `screen()` 只识别抗菌药物字面表 → 38 条表外药为 undetermined → 合理不适用判断被拒绝或模型误填专项缺依据 → `annotate_report()` 的 `judged` 又排除 `not_applicable` → 无有效问题/已查维度的批次得到 `analysis_completion=not_completed` → 分批宿主把其中未检查行覆盖为 `batch_no_valid_judgement`。第一轮第三批恰好没有留下有效问题，因此其 12 条被覆盖；第二轮该批有问题，保留原拒绝原因。这解释两轮原因码分布不同而总状态相同。

范围内对照也有同一误拒绝：造影剂 1、基础输液 2，两轮各 3 条；其抗菌药问题没有因此消失。范围外对照台账原本完整，但持久化 `analysis_completion` 两轮均为 `not_completed`、`ledger_status=complete`；这也是“不适用不算有效判断”的同一缺陷。

## 最小修复

- 新增 `material_blocks/scope.py`：从用户确认的需求原文确定检查对象，优先确认文本，不把联用/相互作用背景药物扩成检查范围；支持多个类别、否定/全部用药边界及未映射的明确药类。抽取不调用模型。
- 读取实际现有 `clinical_dictionaries/drug_classes.json`、`drug_master.json`、`drug_names.txt` 的明确类别段落和 `drug_aliases.txt`。PPI/品牌/盐型识别复用这些资产。`drug_master` 实际标为 `kb_distilled_partial`；大批自动合并的药名、`Other`、相互作用关注清单都不是足以排除需求的药类。未知/复方未完整识别/宽泛父类保持 undetermined；不再用“头孢”等药名片段猜类别。
- 宿主确定 out 的条目直接生成 `not_applicable`，即使模型漏行或乱填维度也无需补专业检查。保存需求摘录/hash、资产类别和来源。模型输入只保留简短范围说明，完整来源留在宿主台账，避免扩大提示词导致小病历额外分批。
- undetermined 的明确范围排除理由或当前药物的具体其他类别声明可成为不适用。保留完整模型理由、需求绑定及 `pharmacist_review_required=true`，不宣称它是字典已证实分类。仅缺另一个药的资料、疑问/条件句、类别不明、矛盾声明、已查/问题维度冲突不产生整药豁免；范围内药不能被模型覆盖为范围外。
- L7 格式修复先处理范围，再处理维度。缺 `category_code`、不相干维度或坏维度格式不会使合理不适用失效；真实适用维度缺材料仍未检查。保留冻结身份、ACL、引用、问题证据门及批次隔离。
- 全台账不适用计为有效完成判断；混合台账中相关用药全部未查，仍为未完成。只有完整冻结台账全部不适用，才写“无相关用药/不适用”摘要；单批不能替整份病历宣称没有相关药。没有目标药及其专项前提材料的提示从问题转入摘要计数；有指征却漏用的治疗问题继续保留。

目标大病历两轮均为宿主资产判定 16 条、录制模型理由判定 44 条。保留模型复核标记，未将局部药类资产说成完整医院药品主库。

这里 completed 表示本需求范围台账的适用性判断完成；源用药投影的 partial、原材料缺口和模型分类复核标记仍保留，不等同于原病历材料完整或临床准确性已经验收。

## 两轮真实录制离线重放

冻结输入包含原 generation 的用药快照、原模型草稿、原文回执、冻结上下文、版本快照，以及 trace 中实际交付的 entry IDs、fact bindings、record ranges、KB IDs。先重算导航并断言台账 IDs 与保存报告完全一致，再经过原报告门、逐批注释及合并。原文身份、hash、范围、实际交付核验继续执行；仅冻结 IO 与原已接受 KB 回执使用适配器。重放不能证明当前 ACL、真实模型输出或临床准确性。

修前重放在内存读取起点的原函数，不切工作树、不复制仓库；六个子 run 的状态数和问题数全部复现原保存结果。修前/修后使用同一冻结输入，六份 SHA-256 保存在 `before.json`、`after.json`。

| 样本 | 轮次 | 修前：不适用 / 未检查 / 问题药 | 修后：不适用 / 未检查 / 问题药 | 报告问题数：前 → 后 | 修后完成度 |
|---|---:|---|---|---|---|
| 目标大病历（第三项） | 1 | 22 / 38 / 0 | 60 / 0 / 0 | 2 → 0 | completed |
| 目标大病历（第三项） | 2 | 22 / 38 / 0 | 60 / 0 / 0 | 5 → 0 | completed |
| 范围内对照（第一项） | 1 | 3 / 3 / 2 | 6 / 0 / 2 | 4 → 4 | partial |
| 范围内对照（第一项） | 2 | 3 / 3 / 2 | 6 / 0 / 2 | 5 → 5 | partial |
| 范围外对照（第二项） | 1 | 21 / 0 / 0 | 21 / 0 / 0 | 0 → 0 | completed |
| 范围外对照（第二项） | 2 | 21 / 0 / 0 | 21 / 0 / 0 | 0 → 0 | completed |

“问题药”按 `issue:Ix` 台账行计数，不等于报告问题数量。范围内对照的专业问题四个正文及 `fact_ids`、问题药 verdict/所有维度逐项比较相同；三条范围外辅助用药的未检查恢复为不适用，因此不能声称其所有台账状态原封不动。其真实适用维度仍有缺口，保持 partial。范围外对照的 21 条不适用及零问题不变，修正完成度字段。

执行命令：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-scope
PYTHONPYCACHEPREFIX="$PWD/.codex-out/material-scope/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/dev/replay-material-scope.py \
  --folder .codex-out/material-scope --baseline 8ac208518 \
  > .codex-out/material-scope/before.json
PYTHONPYCACHEPREFIX="$PWD/.codex-out/material-scope/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/dev/replay-material-scope.py --folder .codex-out/material-scope \
  > .codex-out/material-scope/after.json
```

需要重新采集时使用一个**新的** `.codex-out` 子目录；已有冻结输入拒绝覆盖。采集只读 PostgreSQL，不调用模型：

```bash
PYTHONPYCACHEPREFIX="$PWD/.codex-out/material-scope/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/dev/replay-material-scope.py --freeze \
  --folder .codex-out/material-scope-refreeze \
  --dsn postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review \
  --parent db4f4f55-0b59-4a1c-bcdb-3deecb80448c \
  --parent 49943d22-2fdf-40f0-87e8-e64b68a8219a
```

## 后端验证

最终相关回归 125 项，0 failures、0 errors、1 skipped（实际执行 124 项），21.882 秒。包括真实缺口、条件/联用药类别不是本药分类、范围内负例、未知药类、复方括号成分、漏用有指征治疗保留、坏格式单项修复、跨批/冻结身份及提示词预算。原用药时长/来源计算测试改用资产明确收录的抗菌药名；未弱化数值或证据断言。

首轮全量 12,638 项出现 1 个既有回归断言失败：混合台账中不适用不能把相关药仍全部未查的状态从 not_completed 改为 partial。已收窄完成判断并保留原测试断言；最终全量从新的空库重跑，不拼接首轮通过结果。首轮库及相关回归库均已删除。

**最终全量后端：12,638 项，0 failures、0 errors、114 skipped（实际执行 12,524 项），523.498 秒，退出码 0。** 从空库 `material_scope_final_verified_20261006_test` 初始化；11 个运行/测试/重放文件的 SHA-256 在全量前后完全一致。测试库结束已 drop。证据：`.codex-out/material-scope/full-backend.log`、`verification.json`、`verification-manifest.json`、`full-isolation/`、`final-isolation.json`。

隔离连接日志仅出现最终独立库，非本地网络尝试 0。`pg_database` 复核本任务相关回归库、首轮库和最终库剩余数均为 0。`git diff --check` 通过。测试 bootstrap 不加载仓库 `.env`，使用 mock 模型、私有 Redis、受保护的测试连接；`ALLOW_UNSAFE_REPO_STORAGE` 只给 `.codex-out` 下临时测试 fixture 使用。

最终执行命令（事先创建上述全新独立库，结束 drop；本次已执行）：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/material_scope_final_verified_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/material-scope/full-isolation" \
TMPDIR="$PWD/.codex-out/tmp" \
PYTHONPATH="$PWD/backend" \
PYTHONPYCACHEPREFIX="$PWD/.codex-out/material-scope/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py'
```

## Claude 真实复验命令（本次未执行）

先核对 backend 与执行 worker 实际加载本工作树补丁，记录进程工作目录及补丁 hash；不把 main 的运行服务当作修复版。保持原发布 Skill/包装流程、原已批准的非禁用模型、冻结版本、关注范围和预算。不要为复验改 Skill、发布流程或模型策略。以下命令仅供后续获准的真实复验执行，本次不运行。

已从两个父 run 原 `general_input` 生成私有请求 `real-request-round1.json`、`real-request-round2.json`，均 `trial=false`，原 focus 为空，原三份 encounter/version 不变；身份不写入本报告。先使用现有授权会话的 `TOKEN`，不从 `.env` 取值。通过 readiness 核对已发布包装流程仍可用，再创建两轮正式批量：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-scope
API=http://127.0.0.1:8000
: "${TOKEN:?提供已有授权会话的 TOKEN，不读取 .env}"
read -r SKILL_ID SKILL_VERSION_ID < <(
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -c \
  'import json; r=json.load(open(".codex-out/material-scope/real-request-round1.json")); print(r["skill_id"],r["skill_version_id"])'
)
curl -fsS --get "$API/api/v1/skill-runs/batch-check/readiness" \
  -H "Authorization: Bearer $TOKEN" \
  --data-urlencode "skill_id=$SKILL_ID" \
  --data-urlencode "skill_version_id=$SKILL_VERSION_ID" \
  --data-urlencode 'trial=false' \
  > .codex-out/material-scope/real-readiness.json
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -c \
  'import json; r=json.load(open(".codex-out/material-scope/real-readiness.json")); assert r.get("data",{}).get("ready") is True, "批量入口未就绪，停止；不得擅自发布"' || exit 1
# 上一步通过后执行；两份请求内容已核对完全相同。
for ROUND in 1 2; do
  curl -fsS -X POST "$API/api/v1/skill-runs/batch-check" \
    -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    --data-binary "@.codex-out/material-scope/real-request-round$ROUND.json" \
    > ".codex-out/material-scope/real-parent-round$ROUND.json"
done
# 等待每轮终态并记录全部六个新子 run；未终态时重复查询。
for ROUND in 1 2; do
  PARENT_RUN_ID=$(/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -c \
    'import json,sys; print(json.load(open(sys.argv[1]))["data"]["run_id"])' \
    ".codex-out/material-scope/real-parent-round$ROUND.json")
  curl -fsS "$API/api/v1/skill-runs/$PARENT_RUN_ID/batch-check" \
    -H "Authorization: Bearer $TOKEN" \
    > ".codex-out/material-scope/real-batch-summary-round$ROUND.json"
done
```

真实验收逐子 run 核对：目标清单 60 IDs 无重复/遗漏、60 不适用/0 未检查/0 无意义问题、scope 摘录/hash/资产来源或模型理由可追溯；两个对照专业问题及适用维度不退化；未检索到目标药只为摘要；真实缺材料和有指征漏用不被豁免。记录每批实际材料/引用/KB receipts、模型调用与 input usage、预算原因、停止层和耗时；父 success 或零问题不能代替这些核验。最后由药师复核 44 条模型来源分类；真实验收尚未执行，不宣称临床准确性或上线。

Now：范围预筛、可复核范围判断、正确完成度/摘要、冻结重放和独立库全量验证。Later：真实复验及药师签核；完整医院药品主库仅在有独立需求时讨论。Not needed：新服务、运行轨、平台协议、全局模型/预算调整、UI 改造或扩大基准。

实现与冻结离线验收完成；真实模型/药师复验未执行，不代表已经上线。

READY
