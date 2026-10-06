# 材料锁重试与药物类别待确认

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-lockretry`，分支 `fix/material-lock-retry-class`；起点 `a61e39248bb43de92f992179fb0d863b4e23f448`，包含 #690/#693。日期：2026-10-06。没有提交、推送、合并、部署或重启服务。

## 冻结目标与完成条件

只关闭两处真实复验失败：外部版本行锁竞争不能在 1 秒后直接失败；类别未确定不能混入临床“未检查”。验收：保留同运行宿主连接复用和冻结核验；短锁等待与退避受原运行预算/取消/截止约束；真实 PG 多连接回归；指定子 run 冻结输入离线重放；相关回归及空独立库全量后端 0 失败，结束 drop；提供 Claude 真实复验步骤。

约束已执行：没有真实生成模型调用，没有读取 `.env`，没有输出患者原文，没有导出仓库副本。生产库仅只读冻结和元数据核对；所有私有输入、日志、临时测试存储和 pycache 在 `.codex-out/`。未修改 Skill 版本、类别资产、模型路由、批量并发或运行预算。

## 一、外部版本锁等待

真实父 run `56630261-d712-44b5-898d-3472ca649cd3`，失败子 run `4eae4024-eb65-4677-9aa7-a35b8a484094`。本次只读核对其 persisted status=failed、报告草稿数=0。用户复验提供了 `PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT` 与后台事实重整的对应关系；本次独立核对 generation `cb98b3e613a34874a2428d45edc66405` 仍为 running。没有重跑或修改该生产作业，也不把这个状态查询当成当时 blocking PID 的重新复现。

代码因果链：`patient_record_facts_storage.publish()` 每次 checkpoint 锁 parse run、版本行、generation，完成校验/写入后 commit；最终 checkpoint 更新 `current_fact_generation_id`。材料原文工具的 `new_qa_context()`、返回前 `revalidate(lock=True)`、报告 gate 也锁版本行。#690 消除了同运行 A/B 连接互等，但 `bounded_lock_wait()` 将一次 1 秒的 `LockNotAvailable` 直接转为整个子检查异常。后台正常 checkpoint 因此会偶发击中 fail-fast 路径。

### 最小修复

- `retry_locked(conn, operation)` 包住一次同步病历工具操作或报告 gate。每次 `lock_timeout=min(1000ms, 原就诊剩余 wall time)`；锁失败先回滚本次 savepoint，然后按 100/200/400/800/1000ms 退避，上限 1 秒，直到原 wall deadline 或取消。
- 重试前检查已有取消 callback；退避每最多 50ms 再检查取消。SQL 等待中的取消响应仍受本次最多 1 秒锁等待约束。没有重新启动预算、追加固定次数上限，或重新调用模型。
- 保留 `HOST_CONNECTION`，工具授权、冻结 identity/hash/parse/revision/page manifest、原文实际交付核验、receipt 登记和报告证据门均走原链路。宿主独占 commit/rollback；成功回执不会由 wrapper 提前提交。
- 每次失败操作的 receipt/QA 写入全部回滚，外层事务、既有写入和原 `lock_timeout` 保持可用。进度回调在操作之间仍可以提交。上下文退出恢复宿主连接与取消 callback，批次沿用原 started 时间。
- 已到期的终态核验保留原 1ms 尝试，成功不扩充预算；有竞争则立即停止，不获得新的 1 秒宽限。没有 active run budget 时也不无限重试。
- 最终拿不到锁才抛 `PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT`，附安全说明“病历正在被系统整理/占用，请稍后重试”，记录 `time_cap/cancelled/no_run_budget` 与尝试次数。沿用既有异常终态保存路径：本项失败、ended_at/error_text 落库；取消中断时保留 cancel_requested_at，不更改全局失败/取消竞态政策。批量其他项按既有流程继续。
- 批量汇总从子运行已保存错误中的固定原因码生成上述安全提示，页面和 Excel 可见，不透传原异常或患者信息。

### 为什么保留当前锁粒度

读取冻结 generation 本身不需要排斥新事实 generation；绑定后的旧 generation 仍然可读。但工具不只是 SELECT 原文，它还在“版本核验 → 登记可引用回执”之间防止版本被作废或 revision/content 改变。报告 gate 也依赖调用者事务保护冻结核验与结果保存。

| 方案 | 当前代码下的效果与取舍 |
|---|---|
| `FOR SHARE` | 仍与后台显式 `FOR UPDATE` 冲突，不能消除本次失败原因 |
| 不加锁 + 读后版本核对 | 最后一次核对到 receipt/result commit 仍有 TOCTOU；需要同时设计发布/作废 fencing，超出本次两处修复 |
| 仅锁 generation/改后台 checkpoint 锁 | 有机会减少正常读写互斥，但必须审计后台发布、版本作废、parse 绑定与锁顺序，不是本次所需的最短路径 |
| 保留当前版本锁 + 短等、退避重试 | 保留现有冻结语义，后台短事务释放后检查即可继续；无需另改事实重整、发布或作废协议。本次采用 |

不宣称检查与事实重整已经完全无锁互斥，也不宣称 `lock_timeout` 是所有 SQL/网络/模型的硬中断。解除二者互斥留作有独立必要性时的后续工作。

## 二、类别未确定与范围判断

指定子 run `97f5601b-075d-4076-bdb9-f044e7d56423`：生产保存结果为 success、17 条不适用、4 条未检查，1 份已录制模型草稿。冻结输入重放起点代码完全复现上述计数，analysis_completion=not_completed；没有报告格式或传输失败证据。

根因：`scope_screen=undetermined` 只是部分宿主类别资产没有取得明确类别。#693 的范围排除允许模型理由，但其类别词表没有“益生菌/微生态制剂”，把原草稿的具体类别声明漏掉；另外三条草稿没有明确类别判断，却继续走临床 not_checked 口径。范围判断被混同为缺围手术期临床依据。

### 最小修复与口径

- 保留宿主范围预筛；增补“益生菌/微生态制剂”的类别词汇，和已有“中成药”一致用于识别模型理由，未把任何药名硬编码为类别，也未改药品资产。明确当前药类别或范围排除理由可以判不适用，无需 KB 临床条款。
- 有具体其他类别且不在用户需求范围：`not_applicable`；保留完整模型理由、需求摘录/hash、`source=model_reason` 与 `pharmacist_review_required=true`。不是将模型分类宣称为宿主资产事实。
- 真正无法确定类别：`class_confirmation_required`，显示“需人工确认药物类别”。只在宿主 undetermined、有明确需求、模型未决理由或明确待确认状态下接受；已知范围内药不能用它逃避检查。已查/问题维度不能被整药类别待确认覆盖。模型已声明属于目标类别但缺临床依据，仍是 not_checked。
- 整药类别待确认不补临床 dimensions，不生成 `basis_not_found`。确认之前 ledger/analysis 保持 partial，不写“全部未检查”或“无相关用药/检查已完成”。漏行或材料未交付仍按原缺口处理。
- L7 格式处理、严格报告门和分批合并使用相同 scope decision；否定、条件、疑问、合用药声明不当成本药肯定分类。冻结 identity、ACL、引用及临床问题证据门保持执行。
- 宿主报告和判断提示词明确区分类别范围判断与临床依据检查。文本报告、逐药页面单列新状态；批量逐项/总体 `class_confirmation_count` 与 not_checked_count 分开；Excel 新增 W 列“需人工确认药物类别条目数”，总体计数单列同名项，既有列位置不变。

### 指定子 run 冻结离线重放

冻结的 generation 用药快照、上下文、原模型草稿、原文 returned receipts、trace 实际交付 entry IDs/fact bindings/record ranges/KB IDs 均来自同一只读 repeatable-read 事务。重放重算清单并断言 entry IDs 和保存报告一致，再执行原 L7/报告 gate/交付核验。冻结 IO 用适配器恢复；重放拒绝数据库、socket 和模型网络，不证明当前 ACL 或真实模型临床准确性。

输入 SHA-256：`9efa65ee1fb91bd523a890b91c76247df30c3f2a9341a8923fa413b43a460b95`。

| 同一冻结输入 | 不适用 | 未检查 | 需人工确认类别 | 问题数 | 完成度 |
|---|---:|---:|---:|---:|---|
| 起点代码/原保存结果 | 17 | 4 | 0 | 0 | not_completed |
| 修后 | 18 | 0 | 3 | 0 | partial |

新增 1 条不适用使用**原模型已录制的益生菌理由**；其余 3 条原草稿未能给出类别，分别保留原未决理由。没有重新生成类别，也没有为了恢复历史“全部不适用”结果替模型猜类别。修后来源：host_assets 4、model_reason 14、model_unresolved 3；ledger_errors=0；临床问题和范围内问题台账比较未改变（本样本问题数为 0）。中成药喷剂的明确类别/理由路径由合成回归覆盖，不冒充原草稿已有该结论。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-lockretry
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
export PYTHONPYCACHEPREFIX="$PWD/.codex-out/lockretry/pycache"
# 已执行；采集不可覆盖已有冻结输入。重新采集须换一个新的 .codex-out 子目录。
"$PY" scripts/dev/replay-material-scope.py --freeze \
  --folder .codex-out/lockretry/frozen \
  --dsn postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review \
  --run 97f5601b-075d-4076-bdb9-f044e7d56423
"$PY" scripts/dev/replay-material-scope.py --folder .codex-out/lockretry/frozen \
  --baseline a61e39248bb43de92f992179fb0d863b4e23f448 > .codex-out/lockretry/before.json
"$PY" scripts/dev/replay-material-scope.py --folder .codex-out/lockretry/frozen \
  > .codex-out/lockretry/after.json
```

## 验证证据

真实 PostgreSQL 多连接回归采用合成记录和本地 fake model，覆盖：

- 原 A/B 自锁的实际 transactionid 等待与 blocker PID；修后三批 24/24/12 同一宿主连接完成。
- 后台两个独立 checkpoint 事务间歇持版本锁，首段持锁 1.15 秒；真实 catalog 读取和真实报告 gate 均在短等失败后重试成功。
- 外部锁持续不释放时，按原剩余预算终止；worker 落 failed/ended_at/安全错误，取消字段保留。
- 锁等待中取消、退避中取消；失败尝试先写 receipt 后等待锁，回滚后无半成品/重复 receipt，原 timeout 恢复、外层事务可查询。
- IDLE 宿主不会被 savepoint wrapper 隐式提前 commit；进度回调提交仍可用；实时 actor 与 frozen revision 负例继续通过。

最终相关后端回归 **209 项，0 failures、0 errors、0 skipped，39.336 秒**，包括完整材料运行回归、L7/逐维度、范围台账、真实 PG 锁及批量汇总/导出。批量汇总 DOM 与逐药类别待确认 DOM 两份前端脚本均通过；没有做浏览器真实流程或完整前端 build。`git diff --check` 通过。

修复前先运行新增失败回归：41 项，3 failures、3 errors，复现益生菌误判、类别待确认状态/导出字段缺失、1 秒后真实读取/报告 gate 失败。实现期间曾选错不存在的测试模块，后已修正为实际 `test_l7_per_dimension`；中途全量因补齐批量安全原因展示主动中断，不能算通过，相关日志单独保存在 `interrupted-full/`。

第一轮完整全量 12,675 项出现 1 个失败：新增提示词挤占 40 条用药清单的 16,000 token 测试预算，报告轮未能执行。已压缩重复范围/状态提示，保持原预算、原材料选择逻辑及“两个轮次均保留 40 条”的原断言，未通过加预算或改断言规避。最终 209 项相关回归包含该原测试且通过。首轮全量库已 drop，证据在 `failed-full/`；最终全量使用新的空库，结果不拼接。

**最终全量后端：12,675 项，0 failures、0 errors、114 skipped（实际执行 12,561 项），523.324 秒，退出码 0。** 空独立库 `lockretry_verified_20261006_test` 从初始化开始执行，结束已 drop。17 个实现/测试/重放文件的 SHA-256 在全量前后一致；隔离连接日志仅出现该测试库，非本地网络尝试为 0。本任务相关回归库、首轮完整全量库、最终全量库均已删除。

证据目录 `.codex-out/lockretry/`：`failing-regressions.log`、`related-regressions.log`、`frontend-batch.log`、`frontend-report.log`、`before.json`、`after.json`、`full-backend.log`、`verification.json`、`verification-manifest.json`、`full-isolation/`、`final-isolation.json`。中途记录不作为最终通过证据。

最终执行由私有 `.codex-out/lockretry/run-suite.py` 负责创建全新空库、执行以下命令、记录计数/hash，并在 finally 中 drop；不是向已有本机业务库运行 unittest：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/lockretry_verified_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/lockretry/full-isolation" \
TMPDIR="$PWD/.codex-out/tmp" \
PYTHONPATH="$PWD/backend" \
PYTHONPYCACHEPREFIX="$PWD/.codex-out/lockretry/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py'
```

## Claude 真实复验步骤（本次未执行）

1. 先取得部署/真实模型复验授权；核对 API 和执行 worker 实际工作目录、加载的补丁 hash，记录与本报告最终 manifest 的关系。保持原发布包装版本、用户需求、冻结 encounter/version、并发和 wall budget。不得为了复验另改 Skill、发布流程、模型路由或事实 generation。
2. 使用已授权会话 TOKEN，不读取 `.env`。原父批次的 3 份 encounter/version 和 focus 已保存为私有 `.codex-out/lockretry/real-request.json`，trial=false。readiness 不通过则停止，不能擅自发布。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-lockretry
API=http://127.0.0.1:8000
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
: "${TOKEN:?提供已有授权会话 TOKEN，不读取 .env}"
read -r SKILL_ID SKILL_VERSION_ID < <(
  "$PY" -c 'import json; r=json.load(open(".codex-out/lockretry/real-request.json")); print(r["skill_id"],r["skill_version_id"])'
)
curl -fsS --get "$API/api/v1/skill-runs/batch-check/readiness" \
  -H "Authorization: Bearer $TOKEN" \
  --data-urlencode "skill_id=$SKILL_ID" --data-urlencode "skill_version_id=$SKILL_VERSION_ID" \
  --data-urlencode 'trial=false' > .codex-out/lockretry/real-readiness.json
"$PY" -c 'import json; r=json.load(open(".codex-out/lockretry/real-readiness.json")).get("data",{}); expected=json.load(open(".codex-out/lockretry/original-parent-input.json"))["_batch_check"]["wrapper_version_id"]; assert r.get("ready") is True and r.get("wrapper_version_id")==expected, "就绪状态或原包装版本不一致，停止"' || exit 1
curl -fsS -X POST "$API/api/v1/skill-runs/batch-check" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  --data-binary @.codex-out/lockretry/real-request.json > .codex-out/lockretry/real-parent.json
PARENT_RUN_ID=$("$PY" -c 'import json; print(json.load(open(".codex-out/lockretry/real-parent.json"))["data"]["run_id"])')
curl -fsS "$API/api/v1/skill-runs/$PARENT_RUN_ID/batch-check" \
  -H "Authorization: Bearer $TOKEN" > .codex-out/lockretry/real-summary.json
curl -fsS "$API/api/v1/skill-runs/$PARENT_RUN_ID/batch-check/export" \
  -H "Authorization: Bearer $TOKEN" > .codex-out/lockretry/real-export.xlsx
```

3. 新批次与系统正常后台事实重整重叠时，只读观察相关 PG wait_event/pg_blocking_pids 与 generation checkpoint；不得终止生产 PID 或人为锁住患者版本。没有捕捉到争用的真实运行，只能证明普通运行成功，不能宣称真实外部锁重试已验收。检查原 1 秒上限之后仍继续运行、锁释放后完成，或到原截止/取消才终止；持锁未释放的最终失败应在子报告、汇总和导出出现上述安全原因。另做取消复验，记录 cancel_requested_at/ended_at 与响应时间；不把父批次 success 当成每个子检查成功。
4. 等到终态后记录全部新子 run，核对目标类别样本 21 个冻结 IDs 无遗漏/重复。益生菌或中成药喷剂若模型给出明确排除理由，必须不适用并保留模型理由/需求绑定/药师复核标记；模型仍不能确定的条目必须进入类别待确认计数，不能进入未检查计数。人工待确认未解决时不能宣称“无相关用药/检查已完成”。核对 Excel W 列与汇总/逐药台账一致。
5. 核对第三个对照的适用维度、临床问题、真实材料缺口未被范围判断消除。逐子 run 留存材料交付/receipt、模型调用及输入用量、预算原因、停止层与耗时；由药师审核模型分类和临床结论。本次只提供这些步骤，没有真实模型/药师复验结果。

Now：两处修复、冻结重放、PG 回归、报告与计数口径、独立库全量验证。Later：获准后的 Claude 真实复验与药师审核。Not needed：新基础设施、无锁发布协议、通用平台改造、类别资产扩编、全局模型/预算/并发调整。

实现及离线验收完成；真实模型/药师复验未执行，不代表已经部署或临床验收通过。

READY
