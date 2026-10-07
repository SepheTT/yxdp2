# 病历并入通用文档读取：第 2 步交付报告

**READY：第 2 步工程交付完成。** 本轮只做离线验收，不能据此宣称真实模型临床检查已通过。

## 冻结目标与范围

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recordm2`；分支 `feat/record-merge-step2`。
- 基线 HEAD：`040a24ff9174b6be43ecf29fda25b3072b77ed93`，包含第 1 步 #751。没有 commit/push。
- 本步只迁移 `bound_document_v1` 的交付登记、预取、历史压缩与预算观察；旧报告 schema、共同结果出口和药师审核责任不变。第 3 步的 `bound_document_items_v1 / check_items/v1` 没有实施或提前启用。
- 完成条件：准备/工具返回/实际发送三状态可分；实际发送精确区间与回执一致；同单元续读窗口独立；压缩不激活未送内容；21/8 用药导航逐页交付 100%；旧版本回归不变；平台必跑无跳过且零失败/错误，仓库根全量零失败/错误，最后 DROP 两个测试库。
- 原因链：第 1 步已统一读取，但仍由 `RecordSkillInput` 安装病历窗口观察器/压缩器和固定次数封套；通用回执按文档/单元去重并把 excerpt 截到 4000 字，不能区分续读后段。故本步把原文资格放入同一宿主 registry，以实际传输请求激活，不以返回、trace 或短回执激活。

已读优先开发与架构文档、skill 创建协议及能力来源索引。用户已确认前 3 步接线方案并要求直接实施，该确认覆盖协议的方案批准步骤，不重复询问。给定合并方案、验收对照、第 3 步设计不在此分支，已从主 checkout 对应 `tasks/platform-capability/` 只读取得；第 1 步报告在本 worktree 读取。没有复制或修改输入文档。

硬判范围是运行/版本/来源角色、实际发送、字面原文范围与导航集合。医学合理性、临床问题检出、药师认可为 N/A：本轮没有真实模型运行。

## 实现与兼容边界

1. `tool_runtime/document_delivery.py:DocumentDelivery` 是共享 observer/compactor；`ToolLoopBudget.bind_delivery` 将它与已有消费者组合。`HostReceiptRegistry.delivery_windows` 是唯一原文窗口与实际发送区间 owner；新输入适配不实例化 `assembly.DeliverySet`，不调用 `RecordSkillInput.input_sent/compact_history`，不运行旧材料块执行器。
2. registry 窗口保存完整原文、SHA-256、source_ref、绝对 start/end、来源身份/角色/定位及 `prepared / returned / actually_sent / sent_ranges`。工具成功返回只改变 returned；observer 读取实际 user/tool 消息，逐字比对冻结原文后登记真实区间。默认预取、目录、检索、读节和续读均经过同一生命周期。目录与药物导航不铸造原文窗口。
3. 病历薄读取适配继续使用病历域 QA 回执作为身份/ACL/生命周期证明，保留 UUID、原页与坐标，不伪造 KB projection。共享 registry 负责实际发送资格；域 `returned` 只证明工具已返回，不能独自证明模型已收到。旧报告仍通过域 owner 复核当前授权，再使用 registry 的 sent_ranges 限定引用。
4. 新合同的 KB 窗口回执把 `(start,end,text_hash)` 加入身份，保存实际窗口原文，不做 4000 字截短，也不 strip 原始空白。同单元后续窗口不复用首段。通用读节与说明书读取都把窗口位置交给同一 minter。无 window 字段的旧回执仍按原身份/4000 字和持久化 shape 处理；新窗口字段加入原 server HMAC 封印。
5. 新报告兼容桥只接受实际发送的参考窗口，即使调用者没有额外提供 DeliverySet。未送回执不能作指南依据；对象不能冒充参考。通用收尾器可能附加截短提示，observer 只登记逐字一致的原文前缀，不把生成提示或改写尾部计入原文。
6. 压缩只处理 observer 已见的请求以及已送的精确窗口，删去长原文、留下 `source_ref / start / end / text_hash` 短回执。宿主原文和 sent_ranges 不变；压缩回执不产生发送事件。`document_delivery_snapshot` 把完整窗口与三状态用 server HMAC 封存进既有 run trace，不新增表或服务；`restore_delivery_windows` 验证封印和 run 后恢复，未送窗口仍不可引。
7. `BoundDocumentInput` 复用同一工具循环和旧报告投影。默认预取先遍历用药清单的全部分页，再调用通用病历目录，按剩余输入额度用通用 reader 预读用药原文。导航不按旧 block 数/预取次数截断，不静默缩小分母；导航本身超平台单次输入时明确拒绝，不假装已完整交付。补充材料身份/角色由原 owner 核实，原文交付资格同样进入 registry。
8. 预算只由 `ToolLoopBudget` 收口：保留既有单次输入/累计输入/时间额度及收尾预留，不安装病历 8 次或旧 planning/QA attempt 封套。默认仍为 48,000 单次输入、360,000 累计输入，时间不超过原平台/精确版本限额；平台工具 `max_steps` 保持原值。不是承诺所有原文无上限读完。
9. `skill_loop_v1` 及更早仍选择原输入适配、原 observer/compactor/次数封套。旧工具 schema、报告出口和既有历史回执继续使用原兼容路径。用药目录 `read_ref` 在新路径转发通用读取；专业检查项、范围、阈值没有新增到平台代码。

## 第 3 步接口交接

| 设计假设 | 当前 owner / 接口 |
|---|---|
| A1 冻结绑定与复核 | 第 1 步 `patient_record_run_context`、`BoundRecordReader.authorize`；仍保留 encounter/version/parse/file 与 live ACL 复核 |
| A2 完整对象集合 | `BoundDocumentInput.delivery.expected`、`preparation.enumerated_objects`；逐页冻结 entry_id，`expected_complete` 只描述导航遍历闭合；投影质量状态另存 `medication_projection_status` |
| A3 精确交付回执 | `HostReceiptRegistry.delivery_windows`、`resolve_window / window_allows`；source 身份/角色来自宿主，`sent_ranges` 是接受范围，不能把 prepared/returned 当发送 |
| A4 资格与身份复核 | `resolve_window` 只查已交付原文/角色/区间，不从全文补材料；权限/作废/身份复核继续调用域 owner。旧报告 `_record_ref / _basis_ref` 为本步兼容消费者，不是第 3 步新合同 |
| A5 预算/压缩/持久化 | `ToolLoopBudget.bind_delivery / input_sent / finalize`；`DocumentDelivery.compact_history`；trace 的 `document_delivery_snapshot` 与 registry `export/restore_delivery_windows` |

短回执恢复不是授权恢复，读取/发布仍需实时复核。进程崩溃恢复及新结果累计器/封存出口按第 3 步设计另行实施；本步已证明完整交付记录通过既有 run trace 保存、读取并恢复，不声称已交付通用进程恢复系统。

## 业务库只读核对与导航回放

每次业务连接第一条 SQL 为 `SET default_transaction_read_only=on`，随后 `REPEATABLE READ READ ONLY`；只 SELECT 和运行纯只读用药投影函数。禁止 `.env` loader 的 guard 在两个只读 Python 核对中均未触发。没有调用登记 QA/版本/发布状态的业务写工具。

第 1 步真实测试版本 `bf5d7eac-a532-4f0f-8fd6-24c0ad575862` 现场确认为指定 skill 下 `is_published=0 / bound_document_v1`，没有改写。Claude 的真实 s1/s4 复跑结果未在本轮收到，不并入离线通过结论。

| 指标 | s1 | s4 |
|---|---:|---:|
| 精确病历版本 | `6ea3cfa0-8ce0-48b3-a92b-de17d1631d59` | `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2` |
| 冻结及当前 generation | `1cdcf1fc0a884809bb52a8bf079a8df5` | `295918b1dd7c4d90b5cb625d914ef711` |
| 冻结及当前 structure | `b6029df582214767a2a8f60aef67fa10` | `ca32a3eca46845eab672704755321fde` |
| 导航对象数 / 原基线台账数 | 21 / 21 | 8 / 8 |
| 导航页数 | 6 | 2 |
| 集合新增 / 移除 / 重复 | 0 / 0 / 0 | 0 / 0 / 0 |
| 同一 observer 内存发送回放 | 21 / 21，100% | 8 / 8，100% |
| 导航产生原文窗口 | 0 | 0 |
| 导航消息单独估计输入 token | 21,728 | 8,296 |
| 原投影质量状态 | partial | partial |

投影仍为 `medication_projection/6`，术语 release `34ca596d-d599-5c80-8bbc-6f67cab8866b`，与冻结代次一致。导航回放用真实只读投影分页和实际共享 observer，但发送是内存模拟，不是模型/provider 输入审计；token 只估算导航消息，不包括 system prompt/工具 schema/原文。没有把导航交付当临床判断或原文交付。

只保存数量、身份与代次摘要：`/tmp/recordm2-business-readonly.json`、`/tmp/recordm2-navigation-replay.json`，不保存患者正文。

## 验证记录

新增 `backend/tests/unit/test_bound_document_delivery.py` 已登记在 `scripts/acceptance/offline_manifest.json`。最终新增定向套件 14 项通过，失败/错误/跳过均为 0（1.511 秒）。包括：三状态、同单元不同窗口、未送尾段/间隙、收尾截短提示、压缩不洗白、完整原文与封印恢复、旧回执 shape、角色边界、21/8 分页导航、预算封套、observer 组合、目录转发，以及隔离 PG 的真实工具/旧报告出口/run trace。

PG 集成测试使用合成病历，真实通用工具连续返回 9 个 200 字窗口，mock 模型调用 10 次；第 9 段可通过报告事实核验，保持 pending_pharmacist_review，保存后从 trace 恢复完整窗口并逐字核对。它证明超过病历旧 8 次封套可继续，不证明真实模型临床表现。

此前旧病历读取/输入/指南引用定向回归共 69 项通过（4.322 秒）。首轮平台 514 项通过；补直接取回执负例后第二轮 515 项通过。仓库根首轮因继续补收尾边界而主动中止，不能计作全量通过。以下登记最终冻结代码的完整结果。

最终平台验收：**517 项，失败 0、错误 0、跳过 0，通过**（70.119 秒），日志 `/tmp/recordm2-platform-final2.log`。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordm2_acc_test \
TEST_ISOLATION_REPORT_DIR=/tmp/recordm2-platform-isolation \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

最终仓库根全量：**13,271 项，失败 0、错误 0，跳过 114，通过**（604.879 秒），日志 `/tmp/recordm2-full-final.log`。114 项沿用已有 opt-in 集成开关、未提供的历史/外部真实夹具、退役路径及本环境缺少的 OS/Docker/Node 依赖；本任务新增 14 项全部执行通过，平台必跑没有跳过。不把跳过路径算作已验证。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordm2_full_test \
TEST_ISOLATION_REPORT_DIR=/tmp/recordm2-full-isolation \
PYTHONPATH=backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

测试在导入 app 前由 `tests.support.test_env` 隔离，不读 `.env`，mock 模型并阻断非本机网络/业务 Redis/Qdrant，使用私有 Redis。最终平台/全量进程均以 exit code 0 退出；各自 `database-connections.log` 的数据库名称集合只有 `recordm2_acc_test` / `recordm2_full_test`，审计分别保留在 `/tmp/recordm2-platform-isolation/`、`/tmp/recordm2-full-isolation/`。

11 个代码/测试/manifest 文件的 SHA-256 与最终全量开始时冻结值全部相同，清单在 `/tmp/recordm2-code-hashes-final.json`；没有并发代码漂移。`git diff --check` 通过。业务库只读核对曾有两条字段名查询错误，查当前 DDL 后使用纯只读快照完成核对，没有改业务状态。

已执行 `DROP DATABASE recordm2_acc_test`、`DROP DATABASE recordm2_full_test`，维护库 `pg_database` 查询确认两者均不存在。沿用同一个 `recordm2_full_test` 完成最终全量，没有遗留新增测试库。

## 保留项

- Now：本步共享登记/预取/压缩/预算与离线验证；保留用户已有 `.codex-out/`。
- Later：授权环境的真实 s1/s4 复跑与成本/临床核对，第 3 步逐项结果合同；发布、默认入口迁移、旧实现退役按后续步骤执行。
- Not needed：新服务/新表/公共病历 KB/伪 projection、新模型路由、全局预算增长、重解析、已发布版本改写。
- 真实模型调用 0；业务库写入 0；没有重启服务、commit/push、读取或打印 `.env`、使用或配置禁用模型。
