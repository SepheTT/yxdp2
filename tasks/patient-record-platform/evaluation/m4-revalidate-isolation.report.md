# M4 复查隔离单独移植

## 目标与范围

目标：在 main 基线证明 recovery 子集接受、完整来源复查拒绝的缺陷；只移植完整来源接受门禁和单条复查隔离，使坏事实不再阻止正确 sibling 发布。

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4reval`
- 分支：`fix/m4-revalidate-isolation`
- main 基线：`ce52d91dcf173b8d73abb6497bbacf406343f870`（执行开始 HEAD 与本地 `origin/main` 一致）。
- 来源：`fix/m4-round4-step1` / `2c24bea38`，只取复查修复 (b)。未整笔 cherry-pick。
- 来源项目清单、逐项答复 (a) 不合并。用户提供的真实双轮较差结果 s1 485/529、s4 947/1138、s5 381/453，对比第三轮 500/934/384 无整体收益；本次不重跑、不主张质量提升。

完成条件：修前实际 PostgreSQL storage 复现整份发布回滚；修后同类合成来源只剔除坏条，正确 sibling、版本指针和需核对回执发布成功；三入口共用隔离函数；相关单测及全量后端 0 failures / 0 errors；专用测试库 DROP。

## main 修前证据

使用纯合成来源：两行组成一条候选事实，物理位置之间存在另一原文行，另有独立正确事实。测试不读取真实病历。

1. 子集 lookup 不含夹行，`revalidate_stored_fact` 接受组合。
2. 完整 lookup 含夹行，同一候选报 `SOURCE_MEMBERSHIP_INVALID`。
3. 将子集已接受的两条事实注入真实测试库工作项，调用 main 原始 `store.publish`。仅合成输入装配使用 `build_work` stub；manifest/hash、lease、事务、复查、发布 SQL、指针全部走实际 storage 路径。
4. `store.publish` 抛出同一原因码并回滚：发布事实 **0**，正确 sibling 未发布，当前事实指针仍为空，generation 留在 `running`。这是发布边界失败；未将其描述为正常最终完成状态。
5. recovery 定向回归在修前仍接受夹行组合；修后模型输入仍为 21 → 10 原子，组合被完整来源门禁拒绝。

安全证据：`.codex-out/m4-baseline.py`、`m4-baseline.json`、`m4-baseline.log`。main 生产文件尚未修改时运行成功，规则 `/27`。

修前新增回归：**8 tests，2 failures / 5 errors / 1 pass**。包含 recovery 错误接受、实际 storage 整份失败，以及未实现 `revalidate_result` 的错误。日志 `.codex-out/m4-red.log`。这不是修后通过结果。

## 移植内容

- `patient_record_facts.py`：运行时保存完整 `_source_atoms`；recovery 只缩小模型输入，assertion 保护、候选验证、aggregate 展开使用完整 lookup。未改变物理夹行标准或模型提示。
- `revalidate_result(work, result)`：逐条复查，保留正确事实及原 occurrence 序号；剔除失败条，记录事实 ID、来源 atom IDs、原原因码；相应来源 outcome、关联 item receipt 标为 `needs_review`。不把正确 sibling 事实批量降级，也不吞掉数据库事务错误。
- `patient_record_facts_storage.py`：先隔离复查，再计算 coverage/review list；修正工作项结果、状态、原因码与事实发布同事务保存。
- `patient_record_facts_replay.py`、`run_m4_real.py`：使用同一个隔离边界。测试仅调用 `extract` 并提供 stub，不执行真实模型入口。
- 复用 `SOURCE_MEMBERSHIP_INVALID`，说明包含物理夹行原因。
- 旧重复来源回归从“坏条拖垮发布”更新为“坏条隔离、正确来源精确集合和指针成功发布”；保留负向来源校验。

已逐字节比较 main：`patient_record_fact_items.py`、`patient_record_fact_schema.py` 及 5 个事实任务提示文件全部不变。没有来源清单、`work_items/adapt_responses/inventory_regions`、逐项模型回答或 schema 扩展。

## RULESET 与存量事实

**需要升版；本移植使用 `patient_record_facts/30`。** main 是 `/27`；来源实验已使用 `/28`（来源清单）和 `/29`（来源清单 + 隔离）。本移植只有隔离修复，使用新的 `/30` 避免不同实现复用同一版本标识。

原因不是提示词变化，而是完整来源门禁改变可接受候选集合，单条拒绝改变发布/coverage/review 语义。

- `manifest` 的 generation input hash 包含 RULESET，`schedule` 按 version + input hash 复用。因此相同 snapshot 下 `/27` 旧批次不能充当 `/30` 新结果；同规则重复调度仍复用。
- `pending()` 会识别没有当前规则 generation 的有效文书并走既有排队路径。部署后可能触发新规则重算，这是现有调度语义，不是数据迁移。
- 已发布事实读取通过现有 generation 指针；调度新批次时旧发布结果保持可读，新批次成功发布才切换指针。旧 generation 状态届时变为 `superseded`，历史事实行不改写。
- 本次不执行生产调度、不重算生产病历、不更新存量数据；仅修改当前 worktree 和专用测试库。

独立库回归验证旧 `/27` generation 的规则、指针与事实行保持原值；新 `/30` 调度得到不同 generation ID，相同新规则重复调度复用；完成发布后指针切换。另用 **4 条非空合成事实**进行逐行检查：旧事实行、旧来源行在调度前后以及替代批次发布后均不变；日志与摘要 `.codex-out/m4-stored-facts-check.{log,json}`。

## 回归与隔离

新增合成/真实 PostgreSQL回归覆盖：子集与完整来源差异；recovery 输入边界；来源、item receipt 和 coverage/review list 原因码；同事实 ID 不同来源、同源不同 item、历史无 item ID；replay 与 real extractor 一致；损坏来源只拒绝单条；合成夹行发布正确 sibling；版本复用与旧批次保留。

最终相关单测：**59 tests，21.070s，0 failures / 0 errors，1 skip，OK**。该 skip 为现有条件夹具；新增隔离测试无 skip。日志 `.codex-out/m4-focused-final.log`。

首轮全量：**12546 tests，507.066s，0 failures / 8 errors，114 skips**，日志 `.codex-out/m4-full.log`。8 个错误全部来自 runner 过宽的 `.env` 审计 guard，阻止既有 Nanobot 配置测试写入其纯合成临时夹具，并非 M4 生产逻辑错误。首轮不是通过结果。

修正仅在 `.codex-out/m4-test-runner.py`：执行 `test_nanobot_config*` 测试时，将 `.codex-out` 内合成 `.env` 路径和相应备份 glob 映射到 `.env.fixture`；真实 `.env` 的 open 仍一律拒绝。未修改、跳过或削弱配置测试，解析/掩码、追加/覆盖、API、备份与保留最新三份的断言全保留。runner 定向 **21 tests，0.046s，0 failures / 0 errors，OK**，15 次合成路径映射；日志 `.codex-out/m4-runner-focused.log`。原始 runner 留在 `.codex-out/m4-test-runner-initial.py`。

**最终冻结全量：12546 tests，506.100s，0 failures / 0 errors，114 skips，OK。** 日志 `.codex-out/m4-full-final.log`。现有条件跳过如实保留；新增隔离回归没有 skip。

实际全量命令：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_m4_isolation_20261006_test \
TMPDIR="$PWD/.codex-out" PYTHONPATH="$PWD/backend" PYTHONDONTWRITEBYTECODE=1 \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/full-final-isolation" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
.codex-out/m4-test-runner.py > .codex-out/m4-full-final.log 2>&1
```

runner 使用 unittest 的 `discover('backend/tests', pattern='test_*.py')`，且安装拒绝读取 `.env` 的审计 guard。测试 bootstrap 禁用 dotenv、强制 mock、使用独立 Redis、限制网络和数据库连接；`ALLOW_UNSAFE_REPO_STORAGE=true` 仅让废弃测试 scratch 位于 `.codex-out`。未调用真实生成模型、未打印患者原文、未导出仓库副本。已有 `.codex-out/codex.log` 与 `prompt.md` 保留。

7 个生产/回归文件冻结后哈希漂移 **0**；`git diff --check` 与新增测试文件 whitespace 检查通过。测试连接审计仅含 `yxdp2_m4_isolation_20261006_test`，非本地网络尝试 **0**。维护库连接仅用于本任务建库/删库与目录查询；测试未连接业务库。专用库已 **DROP**，维护库查询剩余 **0**。冻结清单 `.codex-out/m4-frozen-files.json`，最终元数据 `.codex-out/m4-final-verification.json`。

## 交付边界

Now：单独移植 (b)、main 修前复现、相关与全量后端回归、测试库清理。

Later：如需验证真实病历质量，另行授权真实双轮；本次没有实跑质量结论。

Not needed：来源项目清单/逐项回答、模型/提示词、数据库迁移、UI、基础设施、生产重算、部署。本次未 commit/push/merge；改动留在指定分支供审查，不改 main checkout。

READY
