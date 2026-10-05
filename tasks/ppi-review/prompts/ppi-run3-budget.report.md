# PPI run-3 输出与调用预算

2026-10-05；工作树 `yxdp2-wt-ppir3`，分支 `fix/ppi-run3-regression`。未提交，保留上一轮 fix1。开始时 HEAD、本地 origin/main、现场远端 main 均为 `32f9c4f35a47287cf1e993d4a7ebce48335343e2`。

## 目标、根因与依据

完成条件：固定 PPI judge 能使用 16384 completion token；同链请求、节点、单项和批量预算不提前截断；定向回归通过，从两侧仓库根完整 discover 后无新增 failure/error。不调用真实模型。

用户提供的本机 qwen3.8-27b 探针：9133 token 完整正确输出耗时 111 秒，4096/8192 token 约 52/103 秒，约 80 token/秒；28344 prompt token 查找约 8 秒。本次不重新调用模型核验这些探针。现场读取 fix1 报告：run 2 中位 4713、P95 8017，3/60 项用满 8192 且 JSON 不完整。这条因果链要求扩大生成容量和调用空间，不能通过缩减必要解释或放宽 JSON／证据校验解决。

16384 / 80 ≈ 205 秒；加约 8 秒 prefill，预计约 213 秒。360 秒请求／节点保护留约 147 秒波动余量，480 秒单项再给检索与结果处理留 120 秒空间。数字是基于实测的防失控兜底，不是正常响应速度验收线；没有新设字数限制。

已读仓库优先指南、架构、skill 创建协议及能力来源索引。接线采用用户本次明确授权的具体方案，复用已有 `general_workflow_v2`：`table_prepare → iteration(query → knowledge_retrieval → llm → table_review_result) → output`。owner 为 `ppi_review_workflow.fixed_definition`、V2 compiler/runtime 和 `table_review_service`。不创建 skill/package/runtime，不更改知识绑定或临床判定权限；库存查询 N/A，因为仅修改既有预算代码，未查询或导入生产资产。现有导入、完整 mock 预览和发布证明由隔离合成 PG 测试验证。

## 每层核实与修改

| 限制／owner | 原值或行为 | 本次结果 |
| --- | --- | --- |
| `ppi_review_workflow.py:fixed_definition` judge generation | 8192 | 16384，temperature=0、stop/max_attempts=1 保持 |
| `general_workflow_v2_registry.py` llm generation schema | integer，200..8192 | 200..16384；其他工作流已有配置／默认生成量不变 |
| `general_workflow_v2_service.py:_v_llm` | 200..8192，拒绝 bool／float | 200..16384，保留类型及边界拒绝 |
| `general_workflow_v2_runtime.py:NODE_TIMEOUT_SECONDS` | llm=180 | llm=360；其他节点值不变 |
| 同文件 `_make_llm_invoke` table 请求 | timeout=180，max_attempts=1 | timeout 复用 llm=360，max_attempts=1 不变 |
| `table_review_service.py:execute_items` | min(parent deadline, start+300) | min(parent deadline, start+480)，超时仍技术失败；提示同步 |
| 同文件 `budget(count)` | count×300+600 | count×480+600；1 项 1080 秒，60 项 29400 秒 |
| registry `MAX_RUN_SECONDS` | 普通工作流 600 | 保持 600，固定 PPI 不受此值截断 |

批量链路不是简单把 MAX_RUN_SECONDS 改大：runtime 识别精确固定定义并设置 `batch_check_active=True`；table_prepare 的 `freeze` 将 `budget_seconds`、`started_at`、`item_count` 落入 `_table_review` marker，覆盖 ctx.deadline 为本批剩余预算；`_node_timeout(iteration)` 对该批返回父运行剩余时间，不再 min(600)。`_make_budget_check` 读取当前 ctx.deadline。恢复运行扣除 marker 起始时间以来的已耗时，不重置整批预算。

一个需要区分的代码事实：PPI iteration 的 body 用 `allow_parallel=False` 同步执行 `_run_node_slot`，并没有给内部 judge 再包一个独立的 180 秒节点 future。因此这条实际 PPI 链直接生效的是 HTTP timeout 和 item deadline；修改 llm 节点表同时覆盖使用调度 future 的 V2 LLM 节点，按用户目标放宽到 360。该调度值不是全局 provider timeout。

底层 `registry_runtime._post_chat_completion_to_target` 将显式 max_tokens 放入 HTTP payload，显式 timeout 优先于 settings.llm_timeout_seconds；HTTP read=360，connect=min(10,360)。这里没有 8192 容量 clamp，也不自动调用 visible-output recovery。本次未更改 `.env`、全局 LLM_TIMEOUT_SECONDS、registry 路由或模型。LLM 与 HTTP 自动尝试均仍为 1；原人工 continue 的最多 3 次累计尝试门保持原值。

## 额外入口与兼容性

- compiler、studio_eval、固定模型 mock 预览共用上述定义／校验／runtime；`exec_llm` 原样传 generation.max_tokens。未发现它们另有 8192 或 180 限制。实际隔离预览与正式 mock 运行断言收到 16384。
- 发布证明比较 execution_definition_hash、dependency_manifest_hash、input_schema_hash 及精确模型快照。hash 输入是规范化定义／依赖，不包含 registry 配置上限或 timeout 常量。单纯扩大 registry 上限不会改动其他已有工作流的 hash；judge generation 改变会改变 PPI draft_etag_hash 和 execution_definition_hash，input_schema_hash／相同依赖的 manifest hash 不变。
- `qualified_definition` 仍比较精确固定定义，没有旧预算白名单或 hash 豁免。旧 8192 PPI 定义将不再合格，验证器拒绝其 table binding，旧发布证明不能支持新 16384 定义。
- table freeze/revalidate 除 hash／版本 fingerprint 外还要求 marker.budget_seconds == budget(item_count)。旧 count×300+600 marker 无法直接续跑；active_long_table 同样按精确预算验证，旧运行不能作为新预算运行继续。未重写历史 version、run、hash 或 proof。
- 最小生效办法：导入采用新 fixed_definition 的新草稿版本（现有 `scripts/import_ppi_review_workflow.py` 会创建新 private/unpublished skill，已有 skill_code 会拒绝，需使用新 code），完成该版本的完整预览／发布证明，再发布并新建运行。原已发布版本保留为历史；本次没有生产导入、发布、模型健康探针或新真实运行。
- `llm_health_service._health_case` 独立 timeout=60，探针 max_tokens=32/64；`registry_runtime` visible-output recovery cap=8192 是另一个按响应恢复的 helper。PPI 只读取当前精确模型配置的最近 24 小时健康通过记录，不在 judge 中执行健康探针／恢复 helper。这些不是 PPI 生成上限，保持不变；健康记录过期仍须按原政策处理，不能把短健康探针等同于验证 16384 真实输出。
- 前端 V2 Inspector 手工数值输入 max=4096，catalog 测试 fixture maximum=4096；这是既有 UI 属性／测试快照，与后端导入的固定 PPI 运行无裁剪链路。前端 2048 默认及 test-workbench 的 512 配置也不是 PPI judge。按本次后端运行预算范围保留；手工编辑体验可另行处理。
- 常规 worker 的 1800 秒不是当前 PPI 直接入口的计时器：general task 使用 `_EXECUTOR`，skill workflow stream 使用 `asyncio.to_thread`，continue 也提交到同一 `_EXECUTOR`。PPI runtime 外层有独立 15 秒心跳，active_long_table 用冻结批量预算豁免 stale 回收；不需要改 worker/global timeout。

## 验证

所有命令从各自仓库根执行，以 `PYTHONPATH=backend` 支持项目 app 导入；不切换到 backend 目录。同一解释器、同一隔离 TEST_PG_DSN，三组顺序执行。

最终定向命令（393 项，8.590 秒，OK）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=backend \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-run3-budget-focused-final-isolation \
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  tests.unit.test_ppi_run3_regression tests.unit.test_ppi_applicability \
  tests.unit.test_ppi_review_s1s2 tests.unit.test_ppi_review_s3s4 \
  tests.unit.test_ppi_review_s5 tests.unit.test_ppi_studio_preview_pg \
  tests.unit.test_ppi_verdict_rules tests.unit.test_ppi_citation_linkage \
  tests.unit.test_ppi_result_contract_diagnostics tests.unit.test_table_review_pg \
  tests.unit.test_workflow_v2_publish_proof tests.unit.test_general_workflow_v2_registry \
  tests.unit.test_general_workflow_v2_service tests.unit.test_general_workflow_v2_runtime \
  tests.unit.test_general_workflow_v2_node_contract_snapshots -v
```

覆盖：200／16384 边界、16385／bool／float 拒绝，8192 仍允许普通工作流；16384 的 compiler／导入／exec_llm／完整 mock 预览传递；table HTTP timeout=360、max_attempts=1，普通请求未增加 override；调度 timeout 按 item／parent 剩余时间封顶；60 项线性预算及 iteration >600 秒；隔离 PG 虚拟时钟下 3 项各 470 秒、累计 1410 秒成功，481 秒单项继续失败，父预算较短时不超越父截止时间；旧定义／旧预算／旧证明拒绝漂移。没有 sleep 模拟长调用或真实模型调用。

本次新增 6 个预算回归（3 个调用／hash 单测、3 个 PG 账本测试）。开始先更新上限／总预算期待值，20 项执行中出现 3 个预期失败；新增调用／hash 3 项也全部按旧实现失败。改生产代码后纯定向 133 项通过。首次扩展定向 393 项有两个 diagnostics 旧断言仍期待 8192，更新为 16384 后最终 393 项全通过；首次不计入最终通过结果。diagnostics 文件的 fix1 改动全部保留，仅更改这两个 token 断言和对应方法名。

完整 suite 的共同命令：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=backend \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-run3-budget-<side>-isolation \
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py'
```

`<side>` 是报告记号，执行时实际分别为 main／fixed；日志用 shell 重定向到对应 suite.log。

| 根目录／冻结版本 | 测试数 | failures | errors | skipped | 秒 | 退出码 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `/private/tmp/ppi-run3-main`，开工 origin/main `32f9c4f35`，测试前后干净 | 11988 | 89 | 268 | 66 | 395.933 | 1 |
| 本分支同一 HEAD＋fix1＋本次预算改动 | 12006 | 89 | 268 | 66 | 413.626 | 1 |

全量没有全绿。两侧 357 个失败／错误块的用例身份与类型完全相同：新增 0、消失 0。归一化检出／解释器路径、行号、随机 UUID、对象地址、临时目录与无序集合后，共同失败原因差异 0。初次比较剩余 22 处均为 `test_pharmacist_review_packet` 同一 PermissionError 中 `~/.yxdp2/pharmacist-review/synthetic-tests-*` 的随机后缀；逐例检查后仅归一化该后缀，权限错误及其路径前缀完整保留。未改这些既有失败。测试数净增 18＝上一轮未提交 fix1 回归 12＋本次新增预算回归 6。数字来自本次根目录执行，不引用上一轮 backend 目录的不同数字。

测试期间 origin/main 被外部操作推进至 `332ce54d54ca8692243122774419b1beb7ce1f4b`（PR #645 terminology S3）。现场读取增量为 patient-record／material／terminology 相关 24 文件，未改变本次五个预算 owner。本次保持开工冻结的 `32f9c4f35` 基线以与本分支相同 HEAD 做可比验证；没有测试新 main、重放该合并或混入上游改动。

main／focused-final／fixed 隔离审计数据库唯一为 `pharmacy_review_ppi_test`，非本机网络尝试均为 0。仓库测试 bootstrap 开启 YXDP2_TEST_MODE、跳过项目 .env、强制模型 mock、禁用 registry、清除 provider credentials、使用临时 storage 和私有测试 Redis。PG 测试仅使用合成隔离 schema；没有生产 DB／资产写入。

最终 frozen production/test SHA-256 漂移 0。fix1 文件初始哈希核对通过；diagnostics 除本次两个预算断言／方法名外还原后与初始哈希相同。HEAD 保持 `32f9c4f35`，index 为空，`git diff --check` 通过。没有 stage／commit／push／merge／部署。

原始证据：`/private/tmp/ppi-run3-budget-{main,fixed}-suite.log`、`ppi-run3-budget-focused-final.log`；比较脚本 `ppi-run3-budget-compare.py`、摘要 `ppi-run3-budget-fullsuite-comparison.json`、归一化差异 `ppi-run3-budget-traceback-diffs.txt`（空）；初始／最终哈希 `ppi-run3-budget-{initial,final}-hashes.json`；隔离审计 `ppi-run3-budget-{main,focused-final,fixed}-isolation/`。不提交日志或患者内容。

## 风险与边界

增大保护值会延长失控调用的等待和可能费用上限，但不会强制模型输出更多 token。真实生成完整性、模型接口是否支持 16384、临床逐行质量尚未由本次离线测试证明，真实运行由 Claude 完成。证据 receipt／交付、原文匹配、指南范围、判定／缺口、JSON 完整性门均未修改。单项 480 秒和总预算仍可在异常慢检索／模型时触发；取消、inflight 防重复派发和持久化规则保留。

Now：本次预算与比例测试；Later：Claude 的新版本真实运行；Not needed：加重试、换模型、改全局政策、追修无关 suite 失败、扩展平台或 UI。

READY
