# P1：逐项检查 v2 来源读取性能

结论：主因是每次读取把整份快照重新校验约 13 次，并非模型耗时。已改为运行内一次完整校验、按目标单元读取与核对；权限、取消、来源身份、原文区间和引用登记仍实时检查。最终重放及测试数字见下表。

范围：`fix/b2-source-read-perf`，起点 `b3dc43e78`。只改读取性能，不改作答分母、背景选择、容量规则、叙述整理、模型或发布策略。未提交、推送、重启服务。

## 实测根因

只读复核业务库原记录：MC00761 的 `aa73440c`、MC03997 的 `e439f0a2` 均为 `time_cap`，`document_delivery_returned` 分别为 291、157 次；`llm_call_audit` 按 `run_id/source_id` 查询均为 0 条。

MC03997 有 4,175 个原文单元，MC00761 有 2,231 个。前 12 次读取的 cProfile：

| 病案号 | 修前准备耗时 | 修前完整快照校验 | 其中 load_snapshot 累计 | 修后准备耗时 | 修后完整校验 |
|---|---:|---:|---:|---:|---:|
| MC03997 | 91.090 s | 159 次 | 75.956 s | 0.679 s | 1 次 |
| MC00761 | 65.832 s | 159 次 | 52.163 s | 0.455 s | 1 次 |

剖析文件：`before-profile-*.json`、`after-profile-*.json`。上述是相同前缀的 12 次读取，主动停止，不代表完整准备耗时。cProfile 的嵌套累计时间不能相加。

调用链：

```text
packet_v2_input.prepare
  → read_source_rows / RecordContext.document
    → authority
      → patient_record_run_context.revalidate / start_run_context
    → BoundDocumentInput.dispatch
      → BoundRecordReader.read
        → authorize × 2
        → selection
        → patient_record_access.unit_content
        → new_qa_context
        → patient_record_qa_evidence.register
          → receipt_provenance
        → revalidate / mark_returned / registry.prepare_window
```

`start_run_context` 每次分别经 `require_readable`、`source_context` 各重载一次整份材料；一次读取会到这个入口 5 次。另有 selection、unit_content、receipt_provenance 各 1 次，所以前 12 次读取为 **3 次初始化 + 13 × 12 = 159 次**。每次 `load_snapshot` 都读原件、normalized/manifest、全量 DB 单元，重建并核对 manifest；`snapshot_directory` 还重新核对目录及 artifact。大病历因此被按读取次数反复扫描。

#1325 的 `qa_validation_session` 原来仅覆盖问答，没有覆盖此运行入口；直接套用它还会在每次取单元时深拷贝全量快照、扫描全量单元及重建归属映射。

另一个实测开销是 `authority` 的 `SELECT * FROM general_runs`：两份原失败记录的 trace 分别为 1,268,964 / 2,434,174 字节，每次检查都会取回这些无关字段。查询已缩到实际校验所需的 7 个字段；全部调用点均不消费其他返回字段。

## 修复与证据边界

- 在 v2 运行宿主内创建并关闭独立读取会话，不跨运行或病历共享。复用 #1325 的完整校验器；一次建立 unit、目录归属及原始明细索引。
- 来源选择按索引定位；原文及回执只复制本次单元。完整快照 API 仍返回副本，避免污染已验证材料。
- 每次仍查询有效用户、角色/访问配置、归属、版本状态和绑定。绑定用行版本围栏，避免反复解析整份目录 JSON；结构、解析身份、文件路径及 stat 同样核对。目标单元在读取和登记时核对 PostgreSQL `xmin`，漂移拒绝。
- 原文、normalized、manifest、目录文件任一 stat 变化或结构行变化均拒绝。目录、generation、来源身份及 literal excerpt/range 校验保留；已有 pinned generation 合法转为 superseded 的语义保留。
- 回执仍走原 `register → mark_returned → prepare_window`，返回不等于实际发送。没有绕过区间、引用资格或实际交付检查。
- 新模块加入现有能力目录依赖指纹，没有修改或伪造验收批准记录。

完整校验次数指本次 v2 宿主读取会话（含来源枚举和准备）；运行创建时的绑定门禁、其他运行及独立发布门禁不共享此能力。这里关闭的是逐条读取重复的全量工作，实时权限检查仍保留。

## 完整准备重放

最终无 cProfile 的同输入重放：

| 病案号 | 目标 / 背景行 | 修前 prepare | 修前读取 / 完整校验次数 | 修后 prepare | 修后读取 / 完整校验次数 | 修后来源行覆盖 |
|---|---:|---:|---:|---:|---:|---:|
| MC03997 | 25 / 4,107 | 902.325 s，未完成 | 117 / 1,524 | **119.174 s，完成** | 4,165 / 1 | 4,132 / 4,132 |
| MC00761 | 10 / 2,163 | 899.691 s，未完成 | 220 / 2,863 | **44.334 s，完成** | 2,221 / 1 | 2,173 / 2,173 |

修前含枚举的总时间分别为 904.115 / 900.529 s；900 秒时钟在下一读取边界中止，故可能超出一个旧读取的耗时。修后冷启动分别为 1.404 / 0.843 s，含冷启动总计 120.578 / 45.177 s。来源行之外的文书单元也已读取，故回执分别有 4,175 / 2,231 条。

修后 dispatch 的单次平均 / 中位耗时：MC03997 **7.401 / 6.892 ms**，MC00761 **6.916 / 6.561 ms**。单元规模从 2,231 增至 4,175（1.87 倍），平均单次读取成本仅约 1.07 倍；完整校验均为 1 次。全准备阶段另含不同目标数量下的宿主计算、权限检查、覆盖及去重，不能将两个案例总时间比例当成单次读取复杂度。

完整时间从 `packet_v2_input.prepare` 开始，包含来源读取、背景文书、宿主计算、覆盖检查和材料去重；不进入后续叙述模型整理、分页容量或模型请求。冷启动另列为来源枚举及首次校验。

修前在 900 秒总预算仍未完成，故只能给耗时下界，不能冒充完整耗时或推算出精确加速倍数。修后 `coverage.originals.complete=true`，缺失来源行和准备 gap 均为 0。`after-MC*.json` 的 material_hash 不包含回执 UUID/时间；最终复测与首次修复重放的材料哈希一致。

### 重放隔离与复现

`replay_prepare.py` 用 psycopg 连接业务库，启动参数强制 `default_transaction_read_only=on`，并检查 `transaction_read_only=on`；业务读使用同一 repeatable-read 快照。QA context/receipt 的 INSERT、returned UPDATE 仅由内存替身承接，其他写语句直接拒绝。JSON 中的 INSERT/UPDATE 计数是内存操作，不是业务库写入。

原运行已经失败，重放只放开 terminal 状态拦截，使用新的 900 秒测量时钟；仍执行原输入哈希、技能版本、来源绑定和 ACL 校验。只读连接不能执行行锁，重放省略 `FOR SHARE/UPDATE`；真实锁、回执写入及漂移行为由独立 PG 测试验证。

该版本没有外部 references；重放对此做断言，避免进入检索/embedding。业务连接建立后禁止再开 socket/psycopg 连接。模型与业务写入均为 0。患者原文仅留在进程内，结果文件只含病案号对应的 run 前缀、计数、时间、函数名和哈希，无患者文本或密钥。

```bash
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
ENV_FILE=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.env

# 修前：git show 只加载基线代码，不切分支、不改工作树。
PYTHONPYCACHEPREFIX=/tmp/b2-perf-pycache "$PY" tasks/b2-perf/replay_prepare.py \
  --env-file "$ENV_FILE" --run-prefix e439f0a2 --baseline-ref b3dc43e78 \
  --seconds 900 --output /tmp/b2-perf-before-MC03997.json

# 修后：工作树代码；只开启当前运行的读取会话。
PYTHONPYCACHEPREFIX=/tmp/b2-perf-pycache "$PY" tasks/b2-perf/replay_prepare.py \
  --env-file "$ENV_FILE" --run-prefix e439f0a2 --optimized \
  --seconds 900 --output /tmp/b2-perf-after-MC03997.json
```

MC00761 使用 `--run-prefix aa73440c`；剖析同一前缀加 `--profile --max-reads 12`。耗时受同机负载影响，读取次数、完整校验次数和覆盖量是更稳定的检查项。

## 改动文件

| 文件（backend/app/services 下） | 目的 |
|---|---|
| patient_record_bound_snapshot.py | 运行内能力、索引及轻量漂移围栏 |
| deep_agent_tool_runtime_service.py | 在 v2 生命周期内打开并关闭会话 |
| patient_record_run_context.py | 复用已验证绑定，保留实时权限与身份校验 |
| patient_record_runtime_source.py | 共用完整校验器，回执只取目标材料 |
| patient_record_snapshots.py | 初次记录单元行版本，缓存单元读取 |
| tool_runtime/bound_record_reader.py | 按索引选择、读取及查找文书归属 |
| per_check_packet_service.py | authority 仅读所需字段 |
| runtime_capability_catalog_service.py | 跟踪新增依赖文件 |

测试改动：`backend/tests/unit/test_bound_snapshot_session.py`、`test_packet_v2_pg.py`。重放、测试入口及脱敏结果位于本目录。

## 验证

最终执行 **46 个相关模块、473 个测试，失败 0、错误 0**，耗时 208.10 s；结果为 `OK (skipped=1)`，见 [tests-final.json](tests-final.json)。跳过项是 `test_patient_record_reading.PatientRecordReadingTests` 的 setUpClass：缺少既有历史 PDF/OCR/answer 实录文件包；本次没有引入或导出该患者内容。实际业务只读重放和合成 PG 读取测试均完成。

覆盖 packet v2/transport/capacity、v1 packet、桥接、汇合一（common_result_exit）、来源行及 HIS snapshot、BoundDocumentInput/Reader、运行绑定、#1325 snapshot session 和 manifest 线性回归。测试只连接 `pharmacy_review_test` 及其私有 schema，模型使用合成替身；隔离日志中的非本机网络尝试为 0。`git diff --check` 通过。

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/b2-perf-test-pycache \
  TEST_ISOLATION_REPORT_DIR=/tmp/b2-perf-isolation \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/b2-perf/run_tests.py
git diff --check
```

新增合成规模回归将材料由 200 个单元增到 4,000 个，分别读取 100、200 次；预热后逐条读不遍历/拷贝全量单元，完整校验为 1 次，并用宽松 CPU 上界防止隐藏的规模乘数。另有真实 PG 测试验证：unicode 连续区间、原路径/缓存返回一致、actual-send 区别、伪造 excerpt 拒绝、用户停用/权限改变/版本作废/版本 revision/绑定/结构/单元/文件漂移在登记前拒绝、初验失败不发回执、会话关闭及跨上下文失效，以及真正 v2 入口只完整校验一次并正确退出。

Now 已闭合本次准备阶段性能问题。Later 为既有容量/后续模型阶段验证；本次不执行。无需增加服务、持久缓存、schema 或改变背景/分母。

P1_READY
