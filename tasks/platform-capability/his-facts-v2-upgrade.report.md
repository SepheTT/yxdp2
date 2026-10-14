# 已导入院内快照事实映射自动升级

**Verdict：READY（本工作区实现及本机单例验证；未提交、未部署）。**

工作区：`yxdp2-wt-hisv2up`；分支：`fix/his-facts-v2-upgrade`；基线：`4c2d3dc904efcb43f0a5a140689c7e6b095140ca`（含 #937）。

## 目标、根因与完成条件

目标仅为：已导入、active、结构已完成的 `mda_medcase` 版本在代次映射落后时，复用 #934 后台路径按当前 `MAPPING_VERSION` 重建并原子发布。PDF 调度规则、全局 RULESET、模型策略和 #937 映射规则均不变。

原扫描和锁后复查以 `structure_id + patient_record_facts/34` 排除已有代次；H2000 的 v1 代次满足该条件，因而永远不会因 HIS 映射升级被后台找出。直接修改全局 RULESET 会触发 PDF 模型整理，不能用于解决该问题。

完成条件：v1 被选中并发布当前映射；当前映射去重；PDF 不因 HIS 升级重跑；轮转/子进程/失败上限保留；旧代次及冻结消费者读取不变；H2000 单次实测、来源核验和本机候选统计完成。以上已验证。

## 改动文件

| 文件 | 改动与必要性 |
|---|---|
| `backend/app/services/patient_record_facts_storage.py` | 扫描与锁后复查共享条件：HIS 比较代次 `state_json.mapping_version` / `coverage_json.mapping_version` 与当前映射；历史 v1 没有这些小型标记，按落后处理。PDF 继续比较 RULESET。不解析大 `snapshot_json` 找活。HIS preparation 写现有代次表的待处理记录，重活由现有 `run_facts → run_child → process_step` 处理；复用 claim、lease、attempts 和失败恢复。发布时填入完整冻结输入及真实 input_hash，并用既有 HIS 发布函数原子写事实/来源、切当前指针。`manifest(pinned=...)` 使用旧代次冻结映射，避免用当前映射重解释旧输入。 |
| `backend/tests/unit/test_his_facts_mapping_upgrade.py` | 6 项针对升级、映射去重、PDF 排除、失败上限、回滚及冻结读取的测试。 |
| `scripts/acceptance/his_facts_v2_upgrade.py` | H2000 一次串行验收入口；本地 Unix peer 连接、禁止环境文件加载、禁止模型调用；dispatch 使用内存队列捕获，不投递主栈 Redis；调用真实两个子进程入口，只处理指定版本。成功证据存在时重复执行不会再次重建。支持只读 `--inspect`。 |
| `tasks/platform-capability/his-facts-v2-upgrade.evidence.json` | 聚合计数、代次/指针、来源核验、冻结指纹、耗时/RSS、候选、来源类型统计及测试统计。没有病历原文或患者姓名。 |
| `tasks/platform-capability/his-facts-v2-upgrade.report.md` | 本报告。 |

未增加数据库表/列、队列、服务或第二套调度机制。初始无 tracked dirty；已有 `.codex-out/` 未触碰。没有 git 写操作。

## 防风暴与冻结语义

- 每轮版本扫描仍为 10，代次扫描仍为 100；复用 `jobs.scan` 的 keyset 轮转与共享 cursor。
- 队列继续使用 `patient-facts-schedule:<version_id>` / `patient-facts:<generation_id>` 去重键；锁后重新判断。相同结构与当前映射只创建一个 preparation 代次。
- 重活前提交小型 pending 代次，因此子进程失败/超时不会让每轮扫描再建一份任务。复用现有代次 claim 三次尝试及过期 lease 恢复；failed 代次阻止自动新建同映射任务。忙锁退让不消耗尝试。
- 重建及发布持有版本和代次锁；lease 到期时完整事务回滚，旧指针保持。旧 published 代次在新发布之前继续有效，发布后改为 superseded，冻结输入、事实、来源均保留。
- 检查通过 `encounter_run_bindings.context_json` 冻结 `generation_id`；已有检查问答沿用该绑定。会话问答通过 `patient_record_qa_runs.context_json` 冻结代次。`start_run_context` / `chat.start_context(..., qa_run_id)` 校验原内容与 revision，但不追随当前事实指针。新建问答可绑定新版；会话绑定自身不等于把未来所有问答永久绑定旧代次。
- `list_facts(..., generation_id=...)` 接受 published/superseded；固定代次用药读取按 scope.generation_id 查库，不追随当前指针。

## 已执行测试

最终 **7 个模块，64 项通过，0 failures / errors / skips**：

- `test_his_facts_mapping_upgrade`：6 项新增。v1 → 当前映射、零模型工作项及旧冻结读取一致；v2 不因全局 RULESET 改动重跑；PDF 排除；三次失败后不重建任务；发布异常/过期 lease 回滚；两个重活入口仅向子进程传递 ID。
- `test_patient_record_dispatch_light`：轻量扫描不读快照/内容单元，不写库/不拿重锁；超过上限的轮转；并发忙锁；真实 spawn 超时/取消、terminate/kill 和连接/线程回收。
- `test_patient_record_facts_storage`、`test_his_snapshot_facts_pg`、`test_his_structured_facts_pg`、`test_his_narrative_extraction_pg`、`test_patient_record_run_context`：现有发布、旧映射兼容、来源与权限、冻结上下文回归。

新增冻结测试在隔离 PostgreSQL 中创建真实检查绑定、检查 QA、会话绑定和会话 QA，升级后重新走读取函数，上下文逐项相等，固定代次事实列表及用药结果逐项相等。

超大版本边界由大小无关的 ID-only 子进程入口和禁止 preparation/dispatch 加载快照的测试验证，并结合真实进程回收测试。**本次没有再次处理 #937 的 128,754 明细大版本**；不把 #937 历史实测当本轮重测。

测试使用临时文件入口清空继承环境后加载现有 test bootstrap，使用隔离测试库，不读取环境文件；日志仅回传统计。初次 bootstrap 因 PATH 不含 redis-server 未运行测试；新增夹具最初缺字段/ID 超长，修正后通过；最终完整 64 项结果如上。`git diff --check` 和三个 Python 文件编译检查通过。未运行全仓测试、浏览器或模型能力。

## H2000 单次真实重建

版本：`7e68b798-26d6-4bb7-a74d-20d61f598da9`，173 条明细。

- 旧代次：`219c9ae39fb540b399cb9c3af9016bb9`，`mda-medication-treatment/v1`。
- 新代次：`8801702554dc4058b421b2db9c042a8e`，`mda-structured-facts/v2`，published，attempts=1。
- 当前指针已指向新代次；RULESET 仍为 `patient_record_facts/34`；旧代次为 superseded。

| 维度/子项 | 重建前 | 重建后 |
|---|---:|---:|
| 基本信息 | 92 | 19 |
| 诊断 | 20 | 9 |
| 手术/操作 | 0 | 0 |
| 药物过敏记录（基本信息子项） | 1 | 1 |
| 生命体征 | 11 | 0 |
| 体重记录（生命体征子项） | 0 | 0 |
| 身高记录（生命体征子项） | 0 | 0 |
| 检验 | 1 | 0 |
| 检查报告 | 4 | 0 |
| 医嘱/用药 | 77 | 49 |
| 护理 | 0 | 0 |

**计数变化遵循 #937 的确定性映射口径，不意味着每个病例的所有维度都会增加。** 来源类型聚合证实：该快照没有 SUMMARY 或 LABORATORY_REPORT 明细。旧检验 1 条来自 COURSE_INFO；旧检查报告 4 条来自入院/病程叙述；旧生命体征 11 条来自体格/病史/病程叙述。v2 保留叙述原文片段，并按 #937 明确标签规则提取，未再次模型提取这些断言。

旧诊断来源为首页9、既往史2、现病史1、病程8；新版为首页8、病程1。旧用药77为结构化医嘱70和叙述用药7；新版49为长期4和临时45，临时精确重复合并21条并保留所有来源。当前映射明确报告 procedure、weight、lab_result 缺栏目。本任务没有扩大或修正 #937 的字段映射语义。

来源与保留核验：

- 新代次98个来源、510个字段范围核验通过；版本/parse、detail/unit/document 归属及字段摘录范围匹配；固定来源读取重新验证原件、内容单元、manifest 和目录。
- 新代次覆盖173/173，uncovered=0，model_calls=0。该覆盖指源明细已计入，不代表医院记录完整。
- 旧代次221个来源、350个字段范围在发布后再次核验通过；冻结 snapshot、事实/来源指纹与重建前一致；旧固定代次用药读取仍为77条。
- 版本 revision=2 和 source_metadata 指纹不变。4个检查绑定、146个 QA 上下文、12个会话绑定的聚合指纹不变。真实库验证未重新执行这些检查或调用模型；消费者函数的完整前后读取由隔离库测试证明。

| 测量范围 | 时间 / RSS |
|---|---:|
| 本工作区真实 dispatch 捕获 | 0.061 秒 |
| 两个真实子进程入口：prepare 到发布 | 1.023 秒 |
| 执行子进程内重建/发布 | 0.169 秒 |
| 主验收脚本至重建完成时峰值 RSS | 132.078 MiB |
| 执行子进程自身峰值 RSS | 114.125 MiB |
| 已回收子进程峰值（RUSAGE_CHILDREN） | 114.469 MiB |

RSS 使用 `resource.getrusage`，为进程测量，不代表整机内存。1.023秒包含两次 spawn；不包含脚本导入、重建前预检及发布后只读验证。主脚本 RSS 在重建后、后置核验前采样；执行子进程 RSS 在重建函数返回后采样。没有测量其他机器或全量批处理。

真实验收前只读预检曾遇到存储根保护和 v1/v2 字段定位形状差异；修正脚本配置/核验后预检通过。上述失败未创建升级代次。随后只执行了一次处理，没有重试重建。

## 本机候选与全量估时

使用与 dispatcher 同一筛选条件进行只读统计，覆盖本机所有院内版本，无病例编号前缀过滤：共16个；处理前 active v2 11个、active旧映射1个、voided v2 4个。

**处理前待调度1个（173个内容单元，H2000）；处理后待调度0个。** 其余院内版本未处理，作废版本不调度。

本机全量待升级集仅包含本例，按实测串行处理约 **1.023秒**，现已完成；剩余预计0秒。等版本数/按内容单元线性折算在这个分母下相同。后台 cron 等待及排队时间不计入处理估时。中间机未连接，无法从本机数量推定中间机的数量或全量耗时。

## Now / Later / Not needed

Now：本工作区实现、64项测试、H2000单次发布、来源与冻结核验、候选及耗时统计、报告完成。

Later：Claude 提交与按既有发布流程上线后，正在运行的 worker 才会使用本次新调度逻辑；本轮未切换主栈代码、未验证中间机部署。若另需保留 v1 模型叙述断言在新版当前视图中的展示，应单独讨论 #937 的产品/映射口径。

Not needed：全局 RULESET 升级、PDF重跑、全量处理其他病例、新导入病历、新机制/基础设施、模型调用、检查执行链改造、大规模评测或整机资源采集。

执行偏差：最初读取 AGENTS 时超出用户指定章节，工具回显了文档中的示例连接串，违反禁止读取/打印 DSN 的要求。未读取环境文件或实际凭据；本报告不重复该值。后续连接采用本地 Unix peer 认证，验收进程清空继承环境并关闭环境文件加载。

临时 ignored `backend/.venv` 符号链接在结束时删除。未启停3000/8000或主栈worker；未启动浏览器、使用ssh/scp或执行git写操作。所有真实库写入只限本任务授权的H2000新事实代次、事实/来源及当前指针；查询结果/报告无病历原文或患者姓名。


## 第二轮（2026-10-14）：先规则，后台再补

**本轮 verdict：BLOCKED。实现与离线回归完成；三个真实版本均因现有模型运行凭据不可用而未完成叙述补充，不能声称覆盖已恢复。第一轮升级改动和验收证据保留。**

### 目标与完成条件

v2 确定性事实立即可用、读入不调用模型；后台复用 v1 叙述提取，只补结构化来源缺失或不足的维度，来源必须经实际原文校验，成功自动更新，失败不影响当前事实。完成条件包含 H2000 和两个已有 C 版本的真实模型补充，以及可比维度覆盖不低于已存 v1。

此次只读模型路由核实：三个事实任务均为已启用的 `qwen3.8-27b`，提供方未命中 MiniMax 禁令。没有更换模型，任务路由在首次补充收据创建后变更数为 0。当前隔离执行进程未继承运行模型所需解密配置；真实调用在 `EncryptionKeyMissing` 停止，尚未发出 HTTP 模型请求。未尝试读取配置文件、恢复或查看凭据，未替换模型，也未借用主栈 worker。

### 改动文件与必要性

| 文件 | 第二轮改动 |
|---|---|
| `backend/app/services/patient_record_his_supplement.py` | 判断结构化来源缺口，构造仅含叙述单元的 v1 工作项；记录每版本预算、检查点和失败；原子发布新补充代次。缺口已齐或没有叙述时只存去重收据，不调用模型、不切指针。 |
| `backend/app/services/patient_record_facts.py` | 补充工作仍调用现有 `advance`、分组提取、恢复、事实及出处校验；按缺口跳过不需要的组，传递 `allowed_dimensions` 并在宿主排除其他维度。没有第二套叙述提取器。 |
| `backend/app/services/patient_record_facts_storage.py` | 在现有 dispatch 增加小型元数据扫描，复用 `run_schedule_facts → prepare_facts` 和 `run_facts → process_step`；冻结补充描述；保留早期 v2 缺少来源修订标记的输入形状；显示后台补充状态。第一轮映射升级路径保留。 |
| `backend/tests/unit/test_his_narrative_supplement_pg.py` | 11 项新增：成功/定位复核、按缺口选组、完整来源不触发、无依据候选拒绝、调用预算及审计回收预算、配置失败隔离、PDF/超时隔离、早期 v2 冻结读取、发布前原文复核、冲突并列。 |
| `backend/tests/unit/test_his_narrative_extraction_pg.py` | v2 发布后仍为待后台补充，不能把确定性发布误报成叙述已完成；保留并重跑原 v1 叙述提取回归。 |
| `backend/tests/unit/test_patient_record_dispatch_light.py` | 新扫描也必须不读快照/内容单元、不写库、不拿重锁；维持 ID-only 子进程边界和轮转。 |
| `frontend/src/components/patient-records/RecordFacts.tsx` | 显示“结构化字段 / 文书提取 / 原文片段”；等待/执行后台补充时继续轮询，发布后自动更新面板。 |
| `frontend/src/components/patient-records/RecordFacts.dom.test.tsx` | 12 项 DOM 回归，包含三类来源展示及后台补完自动刷新。 |
| `frontend/src/lib/api.ts` | 来源类型增加 `extraction_method`。 |
| `scripts/acceptance/his_facts_v2_supplement.py` | 只处理指定的三个已导入版本，真实 dispatch 捕获到内存队列，串行调用真实 spawn 入口；拦截禁止配置路径读取；仅输出聚合指标。已有完整证据时不重跑。 |
| `tasks/platform-capability/his-facts-v2-supplement.evidence.json` | 本轮三例、来源核验、模型路由、调用/时间、冻结指纹、最终测试和文件哈希。 |
| `tasks/platform-capability/his-facts-v2-upgrade.report.md` | 追加本节。 |

### 发布、预算和下游

选择**新代次**。现有检查/提问按 `generation_id` 冻结，同代次追加会改变已冻结输入，不能采用。补充代次复制原确定性事实并保持其值及来源；同维度同字段的完全相同事实由确定性记录优先，存在不同原值时并列保留。补充事实及其每个来源写 `extraction_method=narrative_model`，保留 `source_role=narrative_mention`、真实文书/明细/单元定位和摘录。发布前重新验证原件、目录、单元、冻结输入哈希以及模型事实出处；无出处事实不能进入发布结果。

成功在同一事务写入新事实/来源、旧代次改 superseded、切当前指针。没有任何有效补充且存在失败时不切指针；有有效事实但仍有缺口时可发布 partial，已验证事实保留。失败不会改 v2 的 published 状态。

每个结构及映射修订只有一份自动补充收据；pending/running/failed/跳过/已发布收据均去重。复用每轮 10 个版本、100 个代次的扫描和原队列去重键，重活只在子进程执行。每版本最多 **128 个传输请求预算**，调用前持久化包含客户端重试的最大次数；仅既有同步调用审计证明未用完重试次数时归还余量。无审计证明、失败或被杀的调用保留完整预算，不因重新 claim 归零。累计软预算 840 秒，子进程原硬超时 900 秒；已启动请求可能占用软期限之后的收尾窗口，硬超时负责终止并回收，既有 lease/attempts 负责中断恢复。没有无限自动新建或失败重试。

不改检查和提问链路：新请求按现有当前指针绑定新代次，已绑定请求继续按原代次读取。叙述药物继续属于参考性 narrative_mention，不升级成结构化医嘱或实际执行证据。已有用药投影本来就读取验证过的叙述事实，不需修改其语义或证据门。

### 最终已执行检查

- 后台 **8 个模块、75 项通过，0 failures / errors / skips**：`test_his_narrative_supplement_pg`（11 项）、`test_his_facts_mapping_upgrade`、`test_his_narrative_extraction_pg`、`test_patient_record_dispatch_light`、`test_patient_record_facts_storage`、`test_his_snapshot_facts_pg`、`test_his_structured_facts_pg`、`test_patient_record_run_context`。
- 前端事实面板 **12 项 DOM 测试通过**，未启动浏览器；包括补充完成后轮询自动刷新。
- 前端 TypeScript `--noEmit --incremental false` 通过；5 个相关 Python 文件编译通过；`git diff --check` 通过。
- 测试使用原隔离数据库/私有 Redis 夹具和模型替身，没有调用真实模型或启停主栈。子进程失败测试主动输出的 `TEST_CHILD_FAILURE` 是已通过的负向测试。

初次回归发现工作项维度顺序不稳定、租约字段/非空约束不一致，已修正；随后补充了来源篡改、冲突并列和早期 v2 冻结输入回归。合成夹具曾因 ID 超长报错，修正为短 ID；审计预算回收测试曾使用不能容纳下一次最坏重试的预算，修正验收阈值。上面的 75/12 是最终完整重跑结果，不是计划数。

### 三个真实已有版本（各一次，没有重试模型）

H2000 沿用第一轮版本；C00061 和 C00011 使用已有导入的 active v2 版本（129 和 152 个单元），没有新导入，也没有确认/新建就诊。两个 C 版本没有就诊绑定，因此不能伪造一个用药冻结 scope：直接用事实 manifest 核验原件、单元、目录和字段定位。H2000 另外核验现有用药冻结读取。

| 病例 | 维度 | v1 已存基线 | 补充前 v2 | 执行后当前 |
|---|---|---:|---:|---:|
| H2000 | 基本信息 | 92 | 19 | 19 |
| H2000 | 诊断 | 20 | 9 | 9 |
| H2000 | 手术/操作 | 0 | 0 | 0 |
| H2000 | 生命体征 | 11 | 0 | 0 |
| H2000 | 检验 | 1 | 0 | 0 |
| H2000 | 检查报告 | 4 | 0 | 0 |
| H2000 | 医嘱/用药 | 77 | 49 | 49 |
| H2000 | 费用 | 0 | 0 | 0 |
| C00061 | 基本信息 | 无已存 v1 | 21 | 21 |
| C00061 | 诊断 | 无已存 v1 | 9 | 9 |
| C00061 | 手术/操作 | 无已存 v1 | 2 | 2 |
| C00061 | 生命体征 | 无已存 v1 | 2 | 2 |
| C00061 | 检验 | 无已存 v1 | 50 | 50 |
| C00061 | 检查报告 | 无已存 v1 | 0 | 0 |
| C00061 | 医嘱/用药 | 无已存 v1 | 21 | 21 |
| C00061 | 费用 | 无已存 v1 | 0 | 0 |
| C00011 | 基本信息 | 无已存 v1 | 20 | 20 |
| C00011 | 诊断 | 无已存 v1 | 5 | 5 |
| C00011 | 手术/操作 | 无已存 v1 | 1 | 1 |
| C00011 | 生命体征 | 无已存 v1 | 2 | 2 |
| C00011 | 检验 | 无已存 v1 | 73 | 73 |
| C00011 | 检查报告 | 无已存 v1 | 0 | 0 |
| C00011 | 医嘱/用药 | 无已存 v1 | 11 | 11 |
| C00011 | 费用 | 无已存 v1 | 0 | 0 |

H2000 与 v1 的差异逐项：诊断尚少 11（20→9）、生命体征少 11（11→0）、检验少 1（1→0）、检查报告少 4（4→0），均因本次没有实际模型补充而未恢复。基本信息 92→19 包含旧模型提取与 v2 原文片段/结构字段口径差异，不能把片段覆盖当成事实补齐。医嘱/用药 77→49 的第一轮差异包括结构化临时精确重复合并 21 条及叙述药物 7 条未补回，不能靠复制旧事实或增加重复数达标。手术/操作及费用均为 0，无变化；药物过敏 1→1、体重/身高均 0，亦无变化。护理不是独立事实维度，本次未改其分类口径。

两个 C 版本均没有已存 v1 事实代次；不临时重跑 v1 或新增模型基准，故 v1 对比标为不可用。两例本轮均保持已有结构化事实计数，不能据此证明叙述覆盖已恢复。

| 病例 | 调度（三轮）秒 | 两个子进程总耗时秒 | 执行子进程秒 | 调用入口尝试 | 实际模型请求 |
|---|---:|---:|---:|---:|---:|
| H2000 | 0.480635 | 1.037295 | 0.095385 | 1 | 0 |
| C00061 | 0.317283 | 0.940587 | 0.086242 | 1 | 0 |
| C00011 | 0.368047 | 0.925581 | 0.060265 | 1 | 0 |

调用入口尝试指每例进入一次现有 `call_model`；三例都在解密配置阶段失败，`model_calls=0`，现有提供方调用审计增量为 0。每例预留了包含最多 3 次客户端传输尝试的预算，失败收据保留它，避免再次 claim 时丢失预算；**预留不是已发生调用**。调度时间是三轮扫描总时间，不是病例读取延迟；子进程总耗时包含 preparation 和执行的两次 spawn，不包含所有前后只读验收的时间。本轮没有真实模型处理耗时可报告。

三例新代次均 failed、新事实行数均 0；现有当前指针和 v2 可用状态均不变。原事实/来源指纹、冻结快照指纹、版本 revision、source_metadata 和消费者指纹逐项相等，且去重扫描不再选中这三个版本。H2000 原有 4 个检查绑定、148 个 QA 上下文、14 个会话绑定未变化；两例 C 没有此类绑定。没有重新执行检查/问答。

来源核验：H2000 98 个来源、510 个字段范围；C00061 106 个来源、464 个字段范围；C00011 118 个来源、589 个字段范围，均匹配实际原件/单元/目录。由于真实补充失败，**这些是已有确定性事实的核验，不是新模型事实的真实验收**；新模型事实的出处正/负向验证来自上述合成 PG 测试。

真实验收入口曾先被第一轮工具的 mock 标志阻止，未创建任务，已恢复继承的运行标志；C 例的只读前置验收曾发现无就诊绑定及早期 v2 修订标记形状差异，修正验收与冻结兼容后执行。H2000 的已完成单次尝试通过证据断点保留，没有重试。

### Now / Later / Not needed

Now：第二轮实现、75 项后台/12 项前端回归、编译/类型检查、三个真实版本各一次调度及失败隔离、来源/冻结/去重核验和报告完成。未提交、未推送、未合并、未部署。

Later（当前阻碍）：需要在**已经安全继承现有运行凭据**的执行进程中，按既有失败任务恢复方式完成这三份收据的真实模型补充，保留原预算；再检验 H2000 的缺口与 v1 覆盖。当前禁令下没有可用凭据，未尝试解除禁令或重跑；因此目标尚未达成，不能标 READY。两例 C 的已存 v1 基线缺口独立记录，不虚构旧版统计。

Not needed：新数据库表/列、队列或服务，全局模型策略、PDF 重跑、新导入、主栈切换、检查/QA 证据机制改造、大规模评测、浏览器或整机资源采集。

所有文档显示均先过滤敏感行；本轮未读取环境配置文件或 secrets 目录，未查看/打印凭据、连接配置、病历原文或患者姓名。没有 git 写操作、ssh/scp、主栈启停或禁用模型调用。临时前端依赖链接在完成验证后移除；`.codex-out/` 保持不动。

## 第三轮（2026-10-14）：环境失败有限重试与外部 live 验收

**verdict：READY_FOR_LIVE。实现、第二轮全部回归和默认模式自检已完成；本轮实际模型请求为 0，真实补充覆盖仍须由 Claude 在受限环境外验证。前两轮改动与证据保留。**

### 目标、根因与完成条件

目标是消除临时运行故障造成的永久自动阻断，同时保持内容校验失败停止、原事实可用、冻结读取不变和有限执行成本。根因链：第二轮三个版本在 `EncryptionKeyMissing` 停止 → 收据变为 failed → `NOT EXISTS` 扫描将该收据当成永久去重标记 → 恢复配置也无法再次调度。本轮只改变补充收据的重试资格、恢复检查点和验收入口，不增加队列、服务或补充维度，不改模型路由和界面。

完成条件：环境失败经过退避后复用原收据；内容失败不自动重试；第三次失败停止且原因可见；成功工作/维度组不重复；原代次、PDF、轻量 dispatch 保持原行为；默认脚本自检通过；外部执行入口准备好。

### 失败分类与参数

| 分类 | 判定证据/例子 | 自动行为 |
|---|---|---|
| 环境/传输 | 缺少或不可用的解密配置、提供方/指定模型尚未配置；连接异常、超时、限流/提供方额度错误、服务端故障 | 总共最多 3 次执行（首次 + 2 次恢复）；第 1、2 次失败后分别等待 300、600 秒 |
| 子进程中断 | running 租约到期，由既有 claim 在代次锁内记 `FACT_WORKER_INTERRUPTED` | 同一环境类退避/上限；没有新代次；沿用原租约失效恢复，不新增监控器 |
| 内容 | 已知模型格式/截断/Schema 错误、覆盖校验失败、字段不在摘录、摘录或来源成员绑定失败等 | 不自动重试；保留既有原文校验和本次调用内部的原有纠错机制 |
| 未知旧失败 | 未保存失败类别，且异常类型/安全错误码不能证明内容失败 | 按环境类有限重试；缺少分类不能证明内容无效，故给有限恢复机会；仍经过相同验证与预算门 |
| 策略/预算停止 | 禁用模型、模型身份/授权冲突、路由不明确、累计传输或时间预算耗尽 | 不自动重试，不修改路由绕过失败 |

选择总共 3 次，是在一次故障之后提供两次恢复机会，同时限制无凭据/持续故障时的自动成本。5、10 分钟让配置恢复与限流有实际等待窗口，避免每轮 dispatch 立即重打。与客户端传输重试是两个层次；累计最多 128 个传输请求预留和 840 秒软处理预算保留，恢复不清空计数。退避等待不计为处理时间；原子进程硬超时保持 900 秒。

复用原 `generation_id`、结构/映射修订和 #934 的 ID-only 队列去重键。dispatch 只扫描状态、失败类别、次数及到期时间，不读 snapshot/原文、不写库、不拿重锁；恢复在原 preparation 子进程及版本/代次锁内将收据重新置为 pending。成功工作项不重跑；同一工作项逐个完成的维度组写入现有 `result_json` 检查点，后组环境异常时保留前组，下次只运行尚未完成的组。没有新表、列或队列。

环境类失败保留异常类名及安全错误码，不保存异常原文；第三次失败使用 `HIS_SUPPLEMENT_RETRY_EXHAUSTED`。现有 summary/failures 通道显示配置/传输问题及达到上限的说明，不需要改界面。内容错误继续保留原具体安全错误码。成功发布仍在原事务复制确定性事实、验证来源、切当前指针；冻结旧代次读取不变。

### 三份旧回执：只读核实，自然恢复

默认自检直接核实本机旧收据元数据；不读配置文件或病历正文，不更新这三份生产回执：

| 病例/版本前缀 | 分类 | 已有执行次数 | 新规则下到期可重试 |
|---|---|---:|---|
| H2000 / `7e68b798…` | environment（原 `EncryptionKeyMissing`） | 1 | 是 |
| C00061 / `0407486c…` | environment（原 `EncryptionKeyMissing`） | 1 | 是 |
| C00011 / `d4ef0dc2…` | environment（原 `EncryptionKeyMissing`） | 1 | 是 |

旧回执没有 `failure_class`/`next_retry_at`，但保留异常类型。扫描用安全类型/错误码推断，旧到期时间从 `updated_at + 300 × max(attempts,1)` 计算。外部 live 模式将通过正常 preparation 自然复用并更新旧收据；本轮没有手工删行、重置次数或伪造成功。

### 外部 live 模式与默认自检

`HIS_SUPPLEMENT_LIVE=1`：不安装文件读取拦截，不设置测试模式或 mock 标记，不注入测试配置、不替换 backend 的数据库连接；由 backend 正常加载自己的配置。脚本只读取非敏感的模式标志，自身没有打开/读取/打印配置文件或凭据。共享的第一轮 inspector 只为该导入方式增加条件分支，第一轮默认执行行为保留。父进程以及 preparation/execution 子进程包装均只记录异常类名，不输出异常正文。

live 独立写 `tasks/platform-capability/his-facts-v2-supplement.live.evidence.json`，不会因为旧默认证据已有三例而跳过。仍只运行三个既有版本，逐例串行、每例一次；保留各维度前后计数、已存 v1 基线（缺失时明确 unavailable）、来源/冻结指纹、实际提供方审计请求增量、调用入口增量和耗时。原累计调用计数与本次实际请求增量分别记录，预留数不冒充调用数。live 文件自身已有已测量病例时仍保护单次验收，避免重复真实调用。

默认命令保留拦截与旧证据去重，本轮运行输出仍为 `BLOCKED / already_measured / no_repeat`，没有重新运行三例。新增 `--self-check`：先只读检查三份旧回执，再在隔离测试库用 `EncryptionKeyMissing` 替身验证 environment、即时退避、到期可恢复、同收据复用；模型请求 0；另外核验子进程错误正文不进入输出。该自检是合成缺配置故障验证，不是一次真实模型验证。

Claude 在本工作区根目录运行的确切命令（现有依赖通过 ignored `backend/.venv` 链接复用，未安装新依赖）：

```bash
HIS_SUPPLEMENT_LIVE=1 backend/.venv/bin/python scripts/acceptance/his_facts_v2_supplement.py
```

默认受限自检命令：

```bash
backend/.venv/bin/python scripts/acceptance/his_facts_v2_supplement.py --self-check
```

### 本轮改动文件

| 文件 | 必要修改 |
|---|---|
| `backend/app/services/patient_record_his_supplement.py` | 安全失败分类、共享重试到期门、原收据恢复、维度组检查点、保留累计预算、失败上限原因 |
| `backend/app/services/patient_record_facts.py` | 原分组提取接受补充运行时检查点；增加现有失败显示通道的安全文案 |
| `backend/app/services/patient_record_facts_storage.py` | supplement 的过期租约转入退避；提取前异常也走补充分类，PDF/general 行为保留 |
| `backend/tests/unit/test_his_narrative_supplement_pg.py` | 新增 6 项重试/分类/旧收据/中断/成功组保留测试；原 11 项全部保留 |
| `scripts/acceptance/his_facts_v2_supplement.py` | live 独立证据、旧回执复用、默认自检、审计增量与基线差值、父/子异常输出过滤 |
| `scripts/acceptance/his_facts_v2_upgrade.py` | 共享 inspector 在 live 导入时不安装测试配置/数据库替身；默认不变 |
| `tasks/platform-capability/his-facts-v2-upgrade.report.md` | 追加第三轮结果 |

另留下 ignored `backend/.venv` 依赖链接，以便上述仓库相对命令可直接执行；仅用于 Python 依赖复用，没有启动任何服务。临时前端依赖链接已移除，`.codex-out/` 未动。

### 最终实际执行检查

- 修改前第二轮补充模块 11 项通过。
- 后台原第二轮 8 个模块完整重跑：**81 项通过，0 failures / errors / skips**（原 75 项 + 新 6 项；补充模块现为 17 项）。包括环境退避/上限、内容不重试、旧收据恢复、成功组不重复、相同代次、被冻结旧代次、PDF 和 #934 轻量扫描。
- 前端事实面板 **12 项 DOM 测试通过**，未启动浏览器；TypeScript `--noEmit --incremental false` 通过。
- 6 个相关 Python 文件语法检查通过；`git diff --check` 通过。
- 默认 `--self-check` **PASS**，三份实际回执均只读判为环境类且到期可重试；合成配置缺失实际模型请求 **0**，退避/同收据恢复与子进程错误过滤通过。默认正常入口确认旧证据不重跑、不改写。
- 默认/live 的启动策略与输出路径分支各一次隔离模拟 **PASS**：live 不设置测试/mock 标记、不注入测试配置、不替换 backend 连接；未运行 live 后端加载或调用模型。此模拟不替代 Claude 外部真实验收。

完整后台回归第一次的 3 项子进程测试失败来自临时测试运行器缺少 `if __name__ == '__main__'`，spawn 重复执行测试并干扰测试库；只修正临时运行器后完整 81 项通过，未因此改变产品逻辑。自检首次在启用隔离测试网络门之后读取生产回执被正确拒绝；调整为先只读核验，再启用隔离夹具，未解除保护。

Now：第三轮实现和相称回归完成，外部入口可执行。Later：Claude 在受限环境外完成真实三例模型补充、出处与 v1 维度对比；本轮不声称覆盖已恢复。Not needed：新队列/基础设施、全局模型策略、补充维度扩大、UI 改造、新导入、主栈启停、大规模评测。

本轮未读取或打印环境配置文件、secrets、连接凭据、病历原文或患者姓名；未执行 Git 写操作、ssh/scp、浏览器、整机资源命令或主栈启停，没有调用模型或更改模型路由。测试仅使用合成隔离夹具，生产三份回执均未被写入；live 证据文件留待外部真实执行生成。

## 第四轮（2026-10-14）：补充发布状态、扫描隔离与预算一致性

**verdict：READY。五项指定修复、第三轮后台回归与前端检查完成。前三轮及 Claude 已有的成功后 state 清理/断言保留；未执行生产清理 `--apply`。**

### 目标与验收边界

目标：补充重试成功后状态正确，单个扫描异常不阻断其他扫描，版本忙锁不消耗执行机会，组内/组间预算耗尽统一发布 partial，指定配置错误恢复后可有限重试。以隔离 PostgreSQL 合成夹具及现有八模块回归验证，不重新运行真实模型或导入病例。

用户转述的外部 live 结果：三例均 published / partial，partial 来自 `ITEM_OMITTED` needs_review；H2000 叙述来源诊断 20、检查 4、检验 1、生命体征 12、用药叙述 7，各维度不低于 v1。该覆盖结果来自 Claude 外部执行，本轮未重新验证真实模型覆盖。受限自检只读确认三份回执目前均 published、不可重试。

### 修复及因果链

| 项目 | 触发链与本轮处理 |
|---|---|
| P1-1 错误码列残留 | 重试排队及成功发布原先只改状态/state，残留列仍被 progress/summary 读取。两处 UPDATE 现在均置 `error_code=NULL`；分别断言排队、发布及 summary 不再携带旧错误。保留 Claude 原有五个 state 失败字段清理与断言。 |
| P1-2 扫描异常隔离 | 三个扫描原先共享 try，叙述扫描超时使后续代次扫描无法执行。现在逐个隔离；`UndefinedTable` 保持静默跳过语义，其他 psycopg 数据库异常仅记录扫描名、异常类型和 SQLSTATE，继续其他扫描，不记录异常正文。 |
| P2-2 发布忙锁 | 版本锁取不到时原先留下 running。现在在有效租约约束下回 pending、attempts 减一、释放租约。已完成工作保留，恢复时只发布、不重复调用。 |
| P2-3 预算耗尽 | bounded_call 原先把预算设为 fatal，组间路径却可降级。预算现在独立标记，沿现有分组合并器保留已完成组，缺失部分写 needs_review，统一 partial 发布。即使尚无新增事实，也发布原基础事实及明确预算缺口；真正环境/内容失败仍走原失败路径。发布重入从持久化结果识别预算缺口。 |
| P2-4 配置错误分类 | `PATIENT_RECORD_MODEL_MISMATCH`、`PATIENT_RECORD_QWEN_AMBIGUOUS`、`MODEL_MOCK_REJECTED` 排除出内容码，使用原退避和总共三次上限；扫描与 preparation 同时识别旧收据中被误存为 content 的这些明确配置码。`MODEL_NOT_AUTHORIZED`、`FORBIDDEN_MODEL_CONFIGURATION` 保持停止。 |

旧配置收据兼容用例先实际复现三个子断言失败；修正共享重试门后，完整后台回归重新通过。没有放宽来源复核、字段校验、授权或禁用模型策略。

### pending_versions 成本核实与最小降本

只读聚合当前库：12 个 active/published HIS 当前代次，最大 coverage 文本 **4,642,098 字节**，最大 state 文本 **481 字节**，已有 **3** 个 state 含 mapping_version。没有读取或输出原文、患者姓名或 coverage 内容。

小型合成 SQL 探针各执行三次：1000 个约 1 KB coverage 的构造加 JSONB 判定中位 **0.005600 s**；1000 个约 64 KB 的中位 **0.151439 s**；100 个约 4.64 MB 的中位 **1.183318 s**。这些数字包含合成 JSON 构造，不冒充真实生产扫描耗时。改用 `::json` 的同类 100 大对象探针仍为 **1.106229 s**，不足以消除随体积增长的风险。

当前库带 ORDER BY/LIMIT 的 mapping 判定子查询（不含完整重试 JOIN）只读 EXPLAIN ANALYZE 三次中位：coverage-only **69.763 ms**，state-first **68.908 ms**。当前数据量没有重现 2 秒超时；大量历史大 coverage 被逐行解析时存在风险。1000 个合成小 state mapping 判定的服务端执行时间为 **0.422 ms**，仅用于说明小字段判定成本，不能当作端到端加速倍数。

最小修改：补充扫描使用 `COALESCE(state.mapping_version, coverage.mapping_version)`，确定性发布同时把映射版本放入既有 state 小键，保留其余 state 字段；既有 preparation_filter 已优先使用该键。旧代次继续 coverage 回退，不迁移或批量改写历史记录。SQL 短路测试用不可解析的 coverage 陷阱确认有 state 标记时不解析 coverage，另测无标记旧代次仍可扫描。**降本主要作用于新发布；历史大 coverage 回退成本仍存在，由独立扫描超时隔离限制影响。** 没有新增列、索引、服务或平台协议。

### 一次性错误码清理

新增 `scripts/dev/clear_his_supplement_error_codes.py`，固定本地 Unix socket/peer 连接，不导入应用配置。严格限定：`status='published'`、state 中存在非 NULL `supplement_revision`、`error_code IS NOT NULL`。默认事务只读，只打印匹配数量；`--apply` 用同一条件原子清空 error_code，其他列不变，不输出代次 ID。

本轮默认命令实跑得到 **matching_generations=3**；生产这三条未被修改。隔离库测试覆盖 published/pending/failed/superseded、无补充标记、错误已为空；默认逐行不变，apply 分支只改匹配行的错误列。apply 分支仅在合成隔离库运行。

```bash
# 默认：只读计数
backend/.venv/bin/python scripts/dev/clear_his_supplement_error_codes.py

# 留给 Claude 在外部执行；本轮没有执行
backend/.venv/bin/python scripts/dev/clear_his_supplement_error_codes.py --apply
```

### 本轮改动文件

| 文件 | 本轮修改 |
|---|---|
| `backend/app/services/patient_record_his_supplement.py` | 排队/发布清列、扫描小键、配置分类及旧误分类恢复、忙锁退回、预算 partial |
| `backend/app/services/patient_record_facts_storage.py` | 三个扫描独立数据库异常边界与安全日志 |
| `backend/app/services/patient_record_his_facts_publish.py` | 发布时把 mapping_version 写入既有小 state |
| `backend/tests/unit/test_his_narrative_supplement_pg.py` | 清列及 summary 断言；新增忙锁、两类中途预算、配置/旧误分类、扫描短路/旧兼容、清理脚本测试；零预算预期改为 partial 发布 |
| `backend/tests/unit/test_patient_record_dispatch_light.py` | 对三个扫描逐个注入超时、锁异常、连接异常及缺表，验证继续扫描且不泄露异常正文 |
| `scripts/dev/clear_his_supplement_error_codes.py` | 默认计数、显式 apply 的一次性清理 |
| `scripts/acceptance/his_facts_v2_supplement.py` | self-check 原假定三份真实回执仍失败，与外部发布结果冲突；现在只读接受 published complete/partial，保留旧失败退避检查及全部合成缺配置/同收据恢复/错误过滤验证 |
| `tasks/platform-capability/his-facts-v2-upgrade.report.md` | 追加第四轮 |

### 实际验证结果

- 定向测试：补充及轻量派发两模块 **37 项通过，0 failures/errors/skips**。
- 最终完整后台：沿用第三轮八模块，**87 项通过，0 failures/errors/skips**（原 81 项 + 新 6 项）。临时运行器清空继承环境、在应用导入前禁用环境文件并安装文件读取拦截；使用隔离测试库与合成模型替身。spawn 的 `TEST_CHILD_FAILURE` 是既有非零退出测试的预期输出，不是回归失败。
- 八模块为 `test_his_narrative_supplement_pg`、`test_his_facts_mapping_upgrade`、`test_his_narrative_extraction_pg`、`test_patient_record_dispatch_light`、`test_patient_record_facts_storage`、`test_his_snapshot_facts_pg`、`test_his_structured_facts_pg`、`test_patient_record_run_context`。执行入口 `/private/tmp/his4-run-tests.py`，最终日志 `/private/tmp/his4-tests-detail.log`。
- 前端 `node --import tsx src/components/patient-records/RecordFacts.dom.test.tsx`：**12/12 通过**；TypeScript `--noEmit --incremental false` 通过。未启动浏览器。临时依赖链接已移除。
- 第三轮受限 `--self-check`：最初因三份回执已发布的旧前置断言失败；调整上述只读状态接受分支后 **PASS**。真实三份回执未修改；合成配置故障实际模型调用 **0**，退避、到期恢复、同收据与子进程错误过滤通过。
- 默认验收入口仍返回历史证据的 `BLOCKED / already_measured / no_repeat`，不重复执行、不改写旧证据。该 BLOCKED 是旧证据值，不是本轮修复 verdict。默认/live 启动和证据隔离的两个 AST 模拟检查通过，live 只模拟分支，未加载真实后端配置。
- 11 个相关 Python 文件语法检查、`git diff --check` 通过。

Now：指定五项修复、扫描成本核实与小键优化、清理脚本、完整回归、报告完成。

Later：补充代次唯一性键加入 MAPPING_VERSION；前端标记旧叙述事实。生产残留错误码清理由 Claude 按上述 `--apply` 命令执行，本轮按要求不执行。

Not needed：新基础设施/列/索引、全局模型策略调整、扩维度、重新导入、真实模型重跑、大规模评测。

执行偏差：初次读取完整 AGENTS.md 而非仅指定章节，回显了文档中的示例连接串，违反禁止读取/打印该类内容的要求；没有读取环境文件或实际凭据，本报告不重复该值。此后使用定向读取、清空环境、禁用环境文件和安全输出入口。未执行 Git 写操作、ssh/scp、浏览器、整机资源命令、主栈启停、真实模型调用或生产清理。
