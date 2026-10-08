# 病历医嘱 COVERAGE_MISSING：根因与修复

**READY**：医嘱来源覆盖冲突的纠正闭环已修复；两个指定离线脚本均 exit 0，测试库已删除。远端原始候选未取得的证据边界及全量既有跳过项另列。

## 目标与边界

工作区 `yxdp2-wt-recfacts`，分支 `fix/record-facts-coverage`，起始 HEAD 与本地 `origin/main` 均为 `24b26b20651ae25e9eecaf9ed6f141b472fc0a11`。起始未跟踪 `.codex-out/` 未改动。

完成条件：解释第 2 页医嘱丢失的实际路径；正确合成候选可通过；可纠正偏离获得一次有具体原因的修正，仍失败时保留单元与维度缺口并明确“该单元未提取”；新测试加入 offline_manifest；两个指定脚本 exit 0；独立测试库删除。

没有真实模型调用、业务库写入、中间机写入、服务重启、commit/push 或模型策略切换。中间机数据库仅 SELECT；另只读查看容器名称/挂载与该 generation 的录制文件是否存在，没有读取 .env 或容器环境。

## 真实根因与证据边界

**结论：不是医嘱被分进了没有 medication_order 的组，也不是表格医嘱维度映射错误。是 observation 候选中的跨单元来源覆盖冲突；原有恢复再次发送相同请求，没有提供拒绝原因，冲突重复，宿主按合同拒绝医嘱。**

1. 已亲读原测试 `record-pages.json`、`record-documents.json`、`record-search.json`、`record-facts-summary.json`、`middle-full-test.md` 第 5 节，以及主仓 `middle-test-defects.report.md` 末节。两页均为 text_layer/success；目录 16 单元、无未覆盖/重叠；`2:blocks:3` 的医嘱原文可精确搜索。识别、目录与事实提取是不同层。
2. 中间机 SELECT 指定 `encounter_fact_generations` 与 `encounter_fact_work_items`：generation `ca61c2c3eb5b4b879b9cf12a9af7bd7c`，version `1437ed6a-d539-46fa-bf85-2fd682b70c86`，structure `0e251eb332394b3d85f9d01000783491`，ruleset `/33`，model `qwen3.8-27b`，status `published`。`work_index=1` 是 **kind=text**，不是表头映射工作；其中日期与医嘱分别是输入 u3/u4：

   - 日期：`2:blocks:2`，`2026-10-08`，atom `2fadde91ae6a641c11bcbed3d94c74a2a068e4e15983b421755755d7a65dfb23`。
   - 医嘱：`2:blocks:3`，`奥美拉唑肠溶胶囊20mg，口服，每日一次，早餐前，疗程14天。`，atom `a0a7ceb98799e3bee1e22ee95f3788caaefb05c4d61b27b17ee9ec27549932bf`。

3. 持久化 `recovery_attempts` 明确属于 `medication_order/lab_result/vital_sign` 组。`original_reasons` 为日期 COVERAGE_INVALID、医嘱 COVERAGE_MISSING；恢复后日期仍 COVERAGE_INVALID、医嘱仍 COVERAGE_MISSING，**两者均带 `recovery_atom_ids=[日期 atom, 医嘱 atom]`**。这是关键区分：医嘱的 MISSING 不是简单的“原始候选没有返回医嘱”；当前代码只有在一个候选的引用集合触及覆盖冲突时才建立这一关联集合。
4. `patient_record_facts._extract` 先把候选主来源和 additional_sources 全部标 extracted，再处理 no_fact/needs_review/failed。一个 ref 同时出现于事实来源和状态列表会冲突；所有引用冲突 ref 的候选被丢弃。日期留下 INVALID；医嘱仍有 extracted 回执却没有剩余候选，于 `_advance_once` 产生 MISSING。与上述恢复回执逐项相符。涉及的医疗候选不由 literal_items/repair_splits 自动生成，覆盖底线正确地阻止了矛盾候选发布。
5. 原 observation 提示已经明说 `facts.ref（包括 additional_sources）表示 extracted`、不得同时写事实与状态列表；字段可来自另一单元，且允许 medication_order。合成回归以日期作为 start_time 的真实来源，医嘱 ref 返回名称、20/mg、口服、每日一次，日期 ref 不写 no_fact，能通过实际分组与发布重校验。正确输出存在，不是宿主合同不可满足。
6. SELECT `llm_call_audit`（只取 task/hash/status/token/时间，不取 provider 密钥或配置）：observation 在 `01:03:11.838834+00:00` 与 `01:03:14.449255+00:00` 两次请求 hash **完全相同**：`583629aaeb71ebc5401a6fd8287be95ec401e3b102833fda72700d024b679705`；audit IDs 为 `llma_f3fc30586f3f48b884201e98d7493525` 与 `llma_94bad2b1471f49d5835dc164067b054b`。两次 HTTP 200、error_kind=null，completion_tokens 为 168/171。结合相同输入 atom 集与 `_advance_with_recovery` 代码，证明重试没有带上校验反馈；不是“根本没重试”。HTTP 200 不证明合同通过。

**候选证据限制**：数据库 result_json 只存校验后事实、回执、恢复记录与模型元数据，没有原始模型 JSON；对应共享存储 `/data/storage/patient_record_facts/<generation_id>/calls.jsonl` 不存在。因此不能断言候选究竟把日期写入了 no_fact、needs_review 还是 failed，也不能逐字断言原候选的 start_time/order_type 等字段。本报告对来源覆盖冲突的判断来自具有唯一生成条件的持久化关联回执和本次代码复核；测试中的 start_time/no_fact 是可复现该路径的**模拟候选**，不冒称远端原始输出。

相邻 `WRONG_DIMENSION` 属于第 1 页体温/血压在 admin 组的缺口，不是医嘱所在组缺 medication。原通用文案把它说成“费用文书项目维度不符”过窄，本次纠正为组/文书维度不符；原始 admin 候选同样未取得录制，不能推断其具体字段。

临时只读证据：`/tmp/recfacts-remote.json`（DB snapshot/work 原始 SELECT 结果）、`/tmp/recfacts-audits.json`（指定 version 事实调用审计）、`/tmp/recfacts-diagnosis.json`（合成病例的精简回执）。关键证据已抄入本文，不依赖这些临时文件永久存在。

## 改动：文件:函数

- `backend/app/services/patient_record_facts.py:correction_feedback,_extract,_extract_bounded,_extract_adaptive,_advance_with_recovery,_advance_once`：现有恢复请求携带本次短 ref、reason_code、关联 refs、允许维度与针对原因的纠正指令。缺少回执的现有定向补答同样有具体反馈；恢复调用内不再嵌套一次缺失补答；已经补答过的 ref 记录 correction_attempted，不因新出现的覆盖错误再次纠正。仍只校验并接纳有效目标候选，保留成功邻居及完整原始来源 universe。
- 同文件 `_extract`：保留出组候选的 WRONG_DIMENSION 原因，避免误记为原文不可辨认；纳入既有一次恢复。仅宿主已证明候选属于其他组时，允许纠正为本组 no_fact；来源/原文/覆盖冲突仍不能用 no_fact 撤销。
- 同文件 `RULESET`：`/33 → /34`，更新输入 hash / 待处理代际，避免再次整理命中旧失败结果缓存。没有改模型或全局路由。
- `backend/app/llm/prompts/tasks/patient_record_fact_{extract,clinical,observations,admin}_v1.md`：每个提取任务增加一段宿主纠正反馈说明；明确反馈不是病历证据，原文、来源、维度与覆盖要求继续适用。
- `backend/app/services/patient_record_fact_items.py:review_failures`：failed 或没有有效事实的需核对单元，其已有结果清单消息前加“该单元未提取”；保留 unit_id/page_no/reason_code/dimension_gaps。
- `backend/tests/unit/test_patient_record_facts_coverage.py:OrderCoverageTests`：合成医嘱回归进入真实 build_work/advance 分组链路，以模拟模型返回验证成功/拒绝/恢复。
- `backend/tests/unit/test_patient_record_facts_fix3.py,test_patient_record_facts_revalidate.py`：同步 ruleset 断言；后者内部提取替身接收新增 corrections 参数，仍检查完整来源 universe 与十单元窗口，不减断言。
- `scripts/acceptance/offline_manifest.json`：增加新合成回归模块。
- `backend/tests/unit/test_patient_record_api.py:PatientRecordApiTests.tearDownClass`：全量验证暴露既有夹具一次 DROP SCHEMA CASCADE 的 PG 锁表耗尽（PG OutOfMemory，提示 max_locks_per_transaction）；改为每张测试表独立事务删除，再删空 schema。该 schema 每个测试类独占；清理无需原子性。仅改测试夹具，无数据库配置/服务改变，不删任何业务 schema。

没有改变 validate_fact 的原文子串、字段原值、来源身份、跨页/跨文书、连续性、发布重校验与覆盖核算底线。no_fact 不能撤销已有来源冲突/证据失败而把医嘱缺口隐藏。没有把合格邻居与失败目标一起清空。

## 测试

先执行新回归，记录旧实现确实缺少 correction_feedback、出组不恢复和失败消息不明确；之后修改实现。测试设计中发现原有宿主会按原文修正剂量、会删除无依据次要时间并标 needs_review，因此最终负例用**原文不存在的核心药名**检验证据拒绝，不把既有允许的确定性修复误判为失败。

新回归覆盖：正确跨单元医嘱可通过实际 observation 分组；冲突后一次具体纠正恢复；重复冲突仍显式缺口且保留合格邻居；遗漏 ref 的补答有反馈且无第三次调用；no_fact 不能掩盖冲突；虚构核心值继续拒绝；错误组维度纠正；字段拒绝反馈保留原因；缺失补答后出现冲突仍无第三次纠正；明确出组候选能合法纠正为本组 no_fact。成功候选仍经过发布重校验。

| 验证 | 实际结果 | 日志 |
|---|---|---|
| 最终合成覆盖回归与完整来源重校验定向检查 | 20 项，0 失败/错误/跳过；1.617s | `/tmp/recfacts-focused-final.log` |
| 原有粒度、补答、来源组与恢复兼容检查 | 47 项，0 失败/错误；1 个既有历史病历录制缺失跳过；0.649s | `/tmp/recfacts-compat.log` |
| 最终 `scripts/acceptance/run_platform_acceptance.sh` | 858 项，0 失败、0 错误、0 跳过；exit 0；177.508s | `/tmp/recfacts-acceptance-delivery.log` |
| 最终 `scripts/test-all.sh` 后端 | 13,588 项；0 失败/错误；114 既有条件跳过，13,474 项通过；673.522s | `/tmp/recfacts-full-delivery.log` |
| 同一全量脚本 HMAC proxy | 3 passed，0.09s；全量脚本 exit 0 | 同上 |
| `git diff --check` | exit 0 | 最终工作区检查 |

首轮全量：13,588 项，0 断言失败、1 清理阶段错误、114 跳过，779.469s，exit 1（`/tmp/recfacts-full.log`）。唯一异常为 PersistedVersionTests.tearDownClass 的 `DROP SCHEMA prp_m12_3dbece4ce0c3443998413a03fdd0bfba CASCADE` 报 `psycopg.errors.OutOfMemory: out of shared memory`，hint 指向 max_locks_per_transaction；本次 SELECT 确认服务配置 64、max_connections=100，遗留测试 schema 有 731 个 relation 对象。单独复跑该既有用例通过（1 项，2.070s）；无法仅凭复跑判定瞬时锁使用的具体来源。无病历事实相关失败。

因为整 schema 清理一次占用所有对象锁，而每个测试类拥有独立 schema、不要求一次事务清理，最小修复是限定测试清理事务的锁规模。拆分清理后该用例 + 原 API 夹具 11 项全过（4.760s，`/tmp/recfacts-cleanup-final.log`）；未修改 PG max_locks_per_transaction 或重启 PG，也未减掉断言或跳过用例。此改动防止已观察到的清理资源错误，直接恢复用户要求的全量验收；不实施则指定脚本 exit 1。

完整重跑没有再出现清理错误，且没有新增失败。全量 114 项跳过为仓库原有条件：显式 PG opt-in、缺历史/私有原始录制或真实资料、退役路径、Docker/编译条件及沙箱 OS 进程元数据条件等；逐项原因见全量日志。它们不计入通过数；新合成回归和平台清单均无跳过。未启用真实模型或连接业务库来消除跳过。

最终命令（工作区根目录，公共环境变量在每次调用中显式传入）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_recfacts_acceptance_20261008_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/recfacts-acceptance-delivery-isolation \
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
bash scripts/acceptance/run_platform_acceptance.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_recfacts_full_delivery_20261008_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/recfacts-full-delivery-isolation \
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
bash scripts/test-all.sh
```

隔离记录：两个最终进程的 database-connections.log 分别只有对应 TEST_PG_DSN 的库名，nonlocal-attempts.log 均为 0 行。首轮全量也仅连接自己的独立测试库、非本地尝试 0。模型候选均为注入的模拟返回，未调用真实模型。

测试库清理：所有测试进程退出后，仅通过维护库 postgres 普通 DROP DATABASE（无 FORCE）删除 `yxdp2_recfacts_20261008_test`、`yxdp2_recfacts_acceptance_20261008_test`、`yxdp2_recfacts_full_20261008_test`、`yxdp2_recfacts_full_delivery_20261008_test`；随后 pg_database 对这四个名字查询返回 **0 rows**。业务库未写入或删除，PG 配置与运行服务未改动。

最终 Git：分支仍为 `fix/record-facts-coverage`，HEAD 仍为 `24b26b20651ae25e9eecaf9ed6f141b472fc0a11`，index 无 staged diff；仅本次生产源码/提示、合成及兼容测试、测试清理夹具、offline_manifest 和本文未提交。既有 `.codex-out/` 未动。没有 commit/push 或部署。

执行期间共享的 `origin/main` 引用由其他工作前进到 `0f2685a4e3ce68471418587a6be4cc54c1b0db1b`（PR #776/#777）。已核对上游文件清单：未改本轮事实提取源码/提示/回归；共同涉及 offline_manifest 的其他验收项。本分支源码和 HEAD 没有被外部改变，本轮未 merge/rebase，验证对象仍是上述冻结基线加本次改动；不冒称已验证最新上游增量。

## 遗留与停止边界

- Now：本次纠正闭环与显式单元失败、合成回归、两个指定离线入口。
- Later：部署后以该合成 PDF 做真实模型原场景复测；本任务禁止部署、真实模型调用和中间机写入，故不能声称远端 medication_order 已由 0 恢复。一次纠正不保证真实模型必然成功，失败会明确保留。
- Not needed：放宽证据/覆盖、按药名硬编码补造事实、扩展药物字段合同（例如当前没有独立疗程字段）、改 OCR/表格映射、索引/检索锁治理、全局模型策略或新服务。

