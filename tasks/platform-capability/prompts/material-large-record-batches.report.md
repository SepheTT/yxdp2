# 大病历按药分批交付修复

日期：2026-10-06。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7-large-record`；分支：`fix/material-large-record-batches`；基线：`03906f087b26a65d98ba414977d90d92c38c5c11`。没有提交、推送、发布或重启服务。

## 目标与完成条件

修复 material_blocks 病历检查的材料交付，L7 及创建助手“用药检查”共用同一入口。完整枚举冻结用药台账，按药组织大材料的报告批次；每条治疗用药都有结论或具体未查原因；宿主合并经过原证据门核验的报告。小病历沿用原单报告循环。

实现验收：合成 250 条独立用药台账全部保留；批次失败、取消及预算不足明确留痕；病历/指南 receipt 不串批、不重铸；共享事实/重复问题/缺口去重且问题编号正确；小病历及 L7 回归通过；全量后端独立库 0 失败并 drop。真实模型验收由 Claude 后续执行，本次没有真实生成模型调用。

## 只读根因证据

同一冻结就诊：`d5405d51-51fe-438d-9244-5d15346bea4b`，版本 `ece93700-48dc-49af-8465-513ee7f3af36`，parse run `24be8fe1-fc23-497f-bfbb-89896cf05183`。

| 观测 | 试跑 | 正式批量 |
|---|---|---|
| 父 run | `71f417c5-58da-4ebb-bc25-728bba05dde3` | `073086d7-d0f8-4f8f-a29f-e9f9a67f4fdd` |
| 目标子 run | `cff00fb0-58e0-49a3-a267-ee66ea6690e9` | `9d45a38f-f5d6-466d-a2d6-baba73249bfe` |
| 子运行耗时 | 56.265 秒 | 55.179 秒 |
| 首份材料输入估计 | 8,394 tokens | 8,394 tokens |
| 报告输入预算计数 | 7,285 tokens | 7,282 tokens |
| 预取响应 | 11 / 128 | 11 / 128 |
| 明确触发原因 | `prefetch_time_cap` | `prefetch_time_cap` |
| 用药块 expected / delivered / pending | 16 / 0 / 16 | 16 / 0 / 16 |
| expected_complete / 问题数 | false / 0 | false / 0 |

以上 token 是运行预算的估算/记账值，不能称为本次独立厂商 tokenizer 实测。持久化 trace 明确显示先触发 **45 秒预取时间上限**，不是 128 响应上限或单次 48,000 输入上限；没有证据显示本次先触发 1,000,000 prepared chars 上限。

因果链：

1. 原声明先准备手术材料，再枚举用药。手术块枚举 12 项，受块大小等限制最终交付 4 项。
2. 每次 `patient_record_medication_list` 翻页都调用 `load_list(context)`，重新读取冻结快照并复算整个用药投影；8,000 字响应包还会把逻辑台账分成多页。
3. 用药枚举期间累计预取时间达到 45 秒。`assemble()` 在完整枚举结束前捕获 `BudgetExceeded`，此时只把前 16 条登记入 expected。原先要等完整枚举后才预留 compact 台账，因此用药块 items 为 0，expected_complete=false。
4. 基本信息、诊断、知识和指定原文等后续块继续面对同一个已耗尽的预取窗口，全部空缺。
5. 模型实际仅收到 4 项手术事实、0 条用药。格式/引用门通过并不等于检查完成；宿主补全前 16 条为“未检查：材料未交付”。因此 0 问题不能解释为没有用药问题。

只读复算补充计数口径：冻结 generation 中有 **250 条 medication_order 分类事实**；当前用药服务产出 157 个源 items，投影状态为 `partial`；导航归并后为 **60 条 drug 治疗用药 entry、29 个不同药名写法**，共 16 个响应包，无 JSON/metadata fragment 行。单次完整投影复算约 7.4–7.7 秒；准备阶段缓存后，翻页取得同一个投影对象。不同层的 250 / 157 / 60 / 16 不能混为“药物总数”；60 条完整枚举也不能把源投影的 partial 改成 complete。

原文只在只读进程内处理，未打印或导出。脱敏计数证据保存在 `.codex-out/material-large-record/diagnosis.json`、`projection-probe.json`；这些临时证据不属于提交文件。

## 修复边界与执行方式

- `patient_record_medication_tool.material_list()`：在 host Preparation 的 ContextVar 内缓存一次冻结投影，键含 run、用户、就诊、版本、parse、generation、structure、文件 hash 及 terminology 绑定。普通 Chat/非 host 工具调用不缓存。每页仍经过原 dispatcher 的授权、冻结绑定重验和返回记录。
- `enumerate_medications()`：在背景材料/原文读取之前枚举治疗用药，保留每个已知 entry。若枚举自身被现有预算中断，保留已知条目并明确 expected_complete=false，不谎称完整。
- 小材料继续原调用循环、原 JSON 格式修复和原证据门，包括已有 40 条台账单次材料回归。大材料预留 compact 清单，背景共享一次准备；本批再通过原 block executor 取得用药原文。
- 同药名、同途径优先在一起；每批 24 条 entry 是输出长度的**软目标**。这份冻结 60 entry 的只读规划为 24 / 24 / 12，共三批。同药超长组可以拆成连续子批，全部 entry 都保留；按现有 prompt/token 预算拟合时如果会丢用药原文，则继续二分。单条也无法拟合时只留下该条明确输入缺口。
- 基本信息、诊断、手术、关键检验、附件和知识块共享；每次调用仍按原 required/optional 优先级裁剪。全就诊的同药时间跨度等计算在分批前完成，分批不能把全程跨度算成各批跨度。
- 本批之外的药名/途径仅保留导航摘要。不能用摘要冒充证据；相互作用等维度需要未交付的其他药原文时必须明确 not_checked 和所缺材料。
- 每批重新进入原 `run_record_agent` 报告循环，沿用原 RunBudget、transport retry、schema fallback、取消、补充/QA 限额、事实绑定和所选 runtime 的实际证据门。旧 L7 未配置 `medication_kb_lookup` 的 material_plan 同样可以分批，不强行更改配置或升级专业检查政策。
- 各批 DeliverySet 独立，只有实际收到模型响应的材料/KB 包能激活；另一批已经检索或交付的内容不能给本批模型引用。汇总只能合并各批已经核验的输出，保持 source_ref、页码、范围、出处及原始 receipt。
- 宿主合并 facts/issues/ledger/gaps，重复事实须内容相同才去重；冲突事实保留独立 ID 并重写引用。问题统一 I1… 编号并重写台账及维度引用；相同问题/缺口去重。汇总实际材料覆盖、说明书覆盖和 KB 交付；批次审计保留。旧草稿表使用连续 run 内轮次，避免各批从 round=1 开始冲突。
- 单批格式/传输失败仅使该批未查，保留其他批已查结果。scope、冻结身份、ACL 等权威错误不转成一般材料缺口。

### 默认值与预算语义

大材料触发：治疗用药超过 24 条，且“两处原文位置 × entry 数 + 已用枚举响应”会超过现有 `max_prefetch_responses`；或者带按药检索的材料在原单次拟合时会丢掉用药引用。24 × 六个检查维度已经是较长报告，因此用 24 做软调度目标；最终可承载大小仍由冻结计划的 `max_prompt_tokens`、response_format 和实际材料决定。

批数由完整台账和逐批输入准入产生，**没有新增最大药数或最大批数**。默认并发 **1**：沿用同一宿主数据库事务和 receipt registry，串行可直接复用现有取消、预算和证据门，避免另建线程连接/运行轨。原 `max_calls_per_round` 是补充工具配额，没有把它偷换成“每批只能查两个药”。

现有预取窗口和报告尝试/累计输入配额适用于各材料批；不是把整病历压进原五次外层尝试。每批保留现有 45 秒预取、128 响应、1M prepared chars、48K 单次输入、360K 累计输入、5 外层尝试、12 总尝试等冻结值。**整个就诊的原始 900 秒 wall deadline 不重置**，停止补充仍参考同一就诊起点。每批预算保留原 limits/reason；最后 `material_run_budget` 是实际全就诊求和，带 `accounting_scope=encounter_sum; admission_per_batch`，不可用求和 attempts 与单批 max_outer_model_attempts 直接比较。

保留外部调用方原取消/超时机制。正式批量包装层当前还存在 `CHILD_SECONDS=300`；本次未改批量流程的全局政策。真实复验必须记录这一层是否先请求停止，不能把取消或超时说成专业检查成功。如果实测这一层成为新的阻塞，先用新 run 证明，再单独批准调整。

## 验证

新增 `backend/tests/unit/test_material_large_record_batches.py`，使用合成文本与假模型，通过真实材料组装/预算/证据门验证：

- 250 条用药分批、全部台账覆盖、每条结论、跨批问题编号/病历 receipt 保持原值。
- 单批传输失败隔离；其他批继续且保留结论。
- 不能引用其他批已交付的事实。
- 小病历单份报告；取消后全台账保留、停止后续 transport。
- 同一种药超过软目标时仍全覆盖。
- 共享背景去重、指南页码/receipt 跨批保留、说明书覆盖统计汇总。
- 重复问题去重及台账问题编号映射；旧草稿轮次唯一。
- 单次输入过大自动拆分；不可承载输入明确缺口。
- 旧 L7 无按药检索标志路径；全程同药跨度不被分批改小。
- 冻结投影缓存隔离，普通调用不复用。
- 跨批事实重命名不得碰撞既有 ID；冻结身份错误连缺口报告也必须保留失败。

已执行相关回归 145 项通过；随后包含全程跨度、事实 ID 碰撞和冻结身份负例的新增分批测试完整 16 项通过。首轮全量 12,553 项出现两个既有小病历预算行为回归，已通过收窄分批触发条件修复；最终在全新独立库重跑，不沿用首轮结果。

**最终冻结稿全量后端：12,562 项，0 failures、0 errors、114 skipped（实际执行 12,448 项），511.155 秒，进程退出码 0。**

生产补丁与测试文件的 SHA-256 在全量执行前后完全一致。独立库 `material_large_record_verified_test` 从空库初始化；隔离连接日志仅出现该库，非本地网络尝试为 0。全量终态确认后已 drop；前三个本任务创建的阶段性测试库也已 drop。`pg_database` 复核上述四库剩余数为 0。证据：`.codex-out/material-large-record/full-backend-verified.log`、`verification.json`、`database-drop.log` 和 `verified-isolation/`。

冻结补丁 SHA-256：

| 文件 | SHA-256 |
|---|---|
| `material_blocks/assembly.py` | `0d30b6bf49f4dff4cd8d7a4bf50294d03e494e973b06a81ce7746485096435f8` |
| `material_blocks/runtime.py` | `718876b9a389574549695a0797610d34907afb56f97510f9c199576c97288c85` |
| `material_blocks/medication_batches.py` | `d8f899e975634b5615da37bd5edfdfa5bc59c5e6141f4d2211a63c21d973ed6d` |
| `patient_record_medication_tool.py` | `255b80b5708009a2651a59b25b2314f06cd66c593a28c4fafb1934b651f3db63` |
| `tool_runtime/patient_record_tool_catalog.py` | `cbded888887a8f2ddef124f2d02807b0361d304770ea5d6c7aea47942b456817` |
| `test_material_large_record_batches.py` | `2770448a2a3571a35b4dc5a5ba892c2998a8c37b7fd98a59527a8c37929a98bf` |

最终执行命令（从本工作树根目录）：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/material_large_record_verified_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/material-large-record/verified-isolation" \
TMPDIR="$PWD/.codex-out/tmp" \
PYTHONPATH="$PWD/backend" \
PYTHONPYCACHEPREFIX="$PWD/.codex-out/material-large-record/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py'
```

`ALLOW_UNSAFE_REPO_STORAGE` 仅给 `.codex-out` 下、会自动销毁的独立测试 fixture 使用，未更改应用配置。测试 bootstrap 跳过仓库 `.env`、mock 模型、使用私有 Redis，并限制非 loopback 网络/生产数据库访问。未导出仓库副本。

## Claude 真实复验步骤（本次未执行）

1. 先确认 backend/执行 worker **实际加载本修复工作树的代码**，记录 SHA/补丁 hash、运行进程工作目录和冻结 skill version；目前没有部署。启动/切换服务须依据已有用户授权，不可把当前运行的 main 服务当作修复版。保持现有已批准的非禁用模型、相同关注范围、KB、就诊版本和既有预算；不改技能或模型策略。
2. 复用旧试跑的三份就诊。旧子运行 skill version 均为 `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`，skill 为 `2b37e769-dfcf-42e3-8e2c-32dddb510e1c`。再次通过当前授权入口核对冻结版本仍可运行，不把旧 ID 当作当前发布状态证明：

| 样本 | encounter_id | version_id |
|---|---|---|
| 1223249 | `d5405d51-51fe-438d-9244-5d15346bea4b` | `ece93700-48dc-49af-8465-513ee7f3af36` |
| 旧试跑样本 B | `92c20642-c4de-40d4-ad2b-a904c1d168d3` | `6ea3cfa0-8ce0-48b3-a92b-de17d1631d59` |
| 旧试跑样本 C | `6fb013d6-efbc-4eda-9354-86038cd01f2a` | `ddacf3e9-064b-402c-b8f9-b76336d43816` |

3. 管理员通过 `POST /api/v1/skill-runs/batch-check` 创建一次含上述三份就诊的试跑（`trial=true`），再重复一次相同输入（每份各跑两次，共六个新子 run）。若复核正式路径，第二轮使用已发布且匹配的包装流程并置 `trial=false`；不得为复验擅自发布。请求体沿用 `skill_id/skill_version_id/encounters:[{encounter_id,version_id}]/focus/trial`。也可在创建助手保存版本的 `/api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream` 用相同材料 plan 检查样板复用，不把该入口当作正式批量证据。
4. 记录两个父 run、六个子 run、耗时、终态、真实厂商 input usage、每批条数/预算 reason/重试数。通过 `GET /api/v1/skill-runs/{parent}/batch-check` 及各子 run 的保存报告/trace 核查，不能只看父 run success 或问题数。
5. 每份：冻结导航 expected IDs 与最终 ledger IDs 集合一致、无重复；所有条目有结论或具体未查原因；expected_complete=true 必须来自完整枚举；模型实际交付的 IDs/ranges/KB receipts 分批可核对。1223249 以当前冻结导航完整清单为分母（只读复算 60 entry），不能误要求 raw 分类 250 行对应 250 种药。不得再出现“仅前 16 条全部材料未交付”。源投影 partial 的缺口应继续公开。
6. 抽查每批至少一个问题/事实/KB 引用，核对 run、就诊版本、source_ref、原文范围、页码和 registry receipt；合并问题编号、维度引用和跨批去重正确。药师独立检查专业结论是否可信；无依据的维度不能当已查。需要跨批药物原文的相互作用维度必须明确材料缺口。
7. 对比两轮：小样本未被不必要地拆分、已有结论保留；大样本材料交付和台账覆盖稳定；单次 batch 失败应只影响所属条目；若 300 秒包装层/900 秒 runtime/配额/取消先触发，记录具体层与 IDs 并判真实复验未通过，不能掩盖为“0 问题”。真实模型验收后再按独立发布授权处理上线。

## Now / Later / Not needed

Now：完整台账先枚举、同冻结投影复用、按药材料批、原证据门逐批核验、宿主合并及相关回归。

Later：上述六次真实模型/药师复验；仅在真实新 run 证明必要后调整外部批量截止策略或并发。真实 source projection partial 属于另一个材料完整性层，保留缺口，不在本次改语义。

Not needed：新运行轨、队列/服务、全局模型策略、Skill 编译/发布协议、UI 改版、批次数硬截断、扩大基准测试。

状态：实现及离线验证 READY；六次真实模型/药师复验尚未执行，不能据本报告宣称临床准确性验收或已上线。
