# M4 speed — patient_record_facts/12

## 范围与结构

目标：消除事实整理的跨病历串行和批内等待，去掉模型重复抄写摘录；保留覆盖清单、逐字字段门禁、来源归属、发布重新校验及原子指针切换。没有调整模型路由、核查标准或前端。

| 队列 | worker 设置类（app.patient_record_worker） | 任务 | max_jobs |
|---|---|---|---|
| arq:patient_record_parse | PatientRecordWorkerSettings | run_batch、run_structure，以及各自调度器 | 1，保持原值 |
| arq:patient_record_facts | PatientRecordFactsWorkerSettings | run_facts、cron:dispatch_facts | 配置，默认 3 |

配置均位于 `backend/app/core/config.py`，非法显式值拒绝启动：

| 环境变量 | 默认值 | 范围与含义 |
|---|---|---|
| PATIENT_RECORD_FACT_MAX_JOBS | 3 | 1–64，每个事实 worker 的并行任务上限；调度器也占 arq 槽位 |
| PATIENT_RECORD_FACT_CONCURRENCY | 8 | 1–128，每份病历同时执行的工作项上限，每项最多一个同步模型请求 |
| PATIENT_RECORD_FACT_RUN_SECONDS | 840 | 1–840，一次运行的软时限（秒）；既有 arq 硬超时 900 秒、租约 960 秒不变 |

默认单个事实 worker 最多约 3 × 8 = 24 个模型请求；不包括独立的 OCR/文书任务以及其他系统用户的请求。多个 worker 进程会进一步叠加容量，必须按院内服务实测配置。

## 租约与收尾

每个 generation 独立 claim。某项完成后，主协调线程在事务内检查 generation、running 状态、lease_token、lease_until，校验输入清单，再写入该项及映射缓存；**checkpoint 不释放租约、不切换发布指针**。该项保存后立即补下一项，不等其他慢项。模型线程不写工作项或发布表，缓存也采用每项副本、主线程合并。

实际软截止取配置、硬超时前 60 秒、租约到期前 60 秒的最早值。截止后停止补发及后续依赖调用，不等阻塞的网络线程；未提交项保留 pending，未完成项不增加尝试次数，交给下一次运行。已提交项不会重做。进程退出销毁未完成的守护线程；arq 取消或硬超时由父进程 terminate/join/kill 清理子进程。CLI 也使用相同子进程边界。

最后一次 publish 才释放租约：尚有 pending 则回到 pending；全部完成则重新校验所有持久化事实、覆盖清单，并在同一事务中写事实/来源、切换 current 指针。每次事务提交前再次检查租约时间，校验期间过期则回滚整个事务。租约失效或输入已被替换的结果不能写回。发生硬中断时仍由既有过期租约回收机制续跑。不同病历锁各自的 parse_run、version 和 generation。

## 新模型契约与摘录

```json
{
  "facts": [{
    "ref": "u1",
    "dimension": "diagnosis",
    "fields": {"name": "肺炎", "code": "J18"},
    "additional_sources": [{"ref": "u2"}]
  }],
  "no_fact": [],
  "needs_review": [],
  "failed": []
}
```

对应原文为 u1=`诊断：肺炎`、u2=`编码：J18`。模型输出 schema 删除 excerpt；内部来源结构仍保存 excerpt，以供展示和发布重验。uncertain、combination_unclear 仍可返回。

程序按既有 `ws` 规则去除空白匹配，将字段分配到模型声明的来源，再枚举字段的全部出现位置（含重复、重叠），取覆盖该来源所承担字段的**原文字符长度最短**连续片段；等长取最早一段，保留原文空白和标点。本例两个摘录分别是 `肺炎`、`J18`。没有任何匹配字段的来源沿用原文作为验证输入，不能借此绕过字段门禁。表格原有行、表头、报告上下文及物理单元门禁保持不变。

核心字段未被原文支持则拒绝整条；次要字段未被支持则删除并标待核对。既有分类字段和标签字段的专门规则保留。跨文书、跨报告归属检查以及 `revalidate_stored_fact` 均继续执行。没有用新的短摘录替换或放宽这些检查。

提示词还要求省略不存在的可选字段、false 默认标志：schema 原本就提供这些默认值，无需重复输出 null/false；该部分收益未计入下面估算。

## 调用与输出估算

`estimate_calls.py` 复用三份既有 M2 离线回放、M3 语义替身及冻结的电子检验页，按当前 v12 代码重新计算，结果见 `call-estimates.json`。未访问开发库、未调用远端模型。

| 样例页数 | 工作项 | 基础调用（缓存映射+文本） | 含已知不规则行补充 | 每个表格窗口均需语义补充 |
|---|---:|---:|---:|---:|
| 49 | 64 | 49 | 51 | 60 |
| 17 | 14 | 10 | 11 | 11 |
| 119 | 104 | 66 | 88 | 97 |

这些是离线情景估算，不是调用次数硬上限。漏答补问、截断拆分、供应商重试、并发冷缓存重复映射会增加调用。窗口与核查没有缩减，不能宣称本次必然减少调用次数；若沿用用户实测相同路径，仍按约 **274 次**预算。

按用户给定约 21 万输出 token、摘录约占两成，预计降至 **16.8 万 token**，减少约 **4.2 万（20%）**，185 页平均约 **908 token/页**。这是 v10 基线到 v12 的粗估，未进行真实模型测速，不能据此承诺院内完成分钟数。

## 部署

已修改两个开发启动脚本的新进程、日志/PID 与状态/停止清单；未执行这些脚本，未修改 compose。正式部署需为新增设置类建立独立 worker 服务，使用相同数据库、Redis、存储和模型授权配置。

上线需协调替换旧 worker，处理旧队列中遗留的 run_facts 任务，避免旧代码和新代码混跑；仅启动旧 worker 不会消费事实队列。配置修改需重新启动相应 worker 才生效。本次未执行部署或服务操作。v12 会形成新 generation，旧已发布结果保留至新结果完整发布。

Now：独立队列、配置、流水线、程序摘录、离线验证。Later：院内吞吐/容量实测。Not needed：本次新增服务基础设施以外的架构扩展、全局模型策略、前端改造、后端全量测试。

## 验证结果

- 测试先行：最初新增 8 项测试在旧实现下失败（1 failure、7 errors），见 `tests-before.log`。另补“校验期间租约过期”回归，修改前失败，见 `tests-lease-before.log`。
- 相关回归组：99 项通过，34.630 秒，见 `tests-focused.log`。
- 最终修改后专项组（提速、存储、模型契约）：31 项通过，9.647 秒，包含最终 11 项新增提速测试，见 `tests-final-focused.log`。
- 第一次全病历模块运行：236 项、1 error（旧传输测试的 JSON 字符串仍含 excerpt）；仅迁移该模型响应替身后重跑。失败日志保留在 `tests-patient-record-first.log`。
- **最终全病历模块：237 项通过，95.867 秒，0 failures、0 errors**，见 `tests-patient-record-all.log`。既有 PDF 回放仍打印 MuPDF xref 诊断，未导致测试失败。
- `git diff --check` 与两份脚本的 `bash -n` 通过。未运行后端全量测试。

最终命令：

```bash
export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'
```

测试使用既有隔离测试环境与模型替身；未连接开发库、未读取 `.env`、未发送真实模型请求。没有 commit、push、切换分支、前端改动或开发服务启停。基线仍为 `feat/patient-record-center-phase1` / `bb52e07b7`。README 中同时出现的院内硬件说明是并行外部修改，已保留，不作为本次估算依据。
