# 院内病案叙述内容模型抽取

**READY：新读入默认 full、同版升级与失败重试已完成，指定脚本均退出 0；默认平台验收零跳过，测试库与临时软链已清理。未部署、未调用真实模型。**

## 目标、基线与因果链

工作区 `yxdp2-wt-hisfull`，分支 `feat/his-narrative-extraction`，基线 HEAD `46c58533769bf029638fd64d74a9ebde654bdcf2`（与本地 origin/main 一致）。初始仅未跟踪 `.codex-out/`，保留未动。先读 AGENTS.md 的 Decision and Execution Standard 及两份优先架构文档。

唯一目标：新读入院内病案自动整理叙述；旧 readable_only 版本可原地升级并重试。完成条件是默认 full、叙述工作项与已校验事实能生成、结构化分支零模型调用、升级不新建版本且保留冻结资料和历史结果、指定离线验收通过。

实际因果链：`import_snapshot` 固定 readable_only → `load_input` 冻结该模式 → `build_work` 将叙述变为 his_deferred → 不调用八维抽取 → 基本信息/诊断等为零。既有 full 分支、摘录/断言/规范化校验与发布事务已具备，本次启用它们；不新建抽取框架或修改技能。

## 实现与升级选择

- 新读入默认 full。未变动源行复用版本的既有读入规则不变；历史版本通过病历中心“分类信息”中的“整理叙述内容”按钮升级。
- 选择按钮而非自动重新读入：直接处理用户正在查看的冻结版本，无需再读取医院源表、转录单元或重建目录，也不会因医院新内容而意外生成新版本。按钮仅对可写用户、有效且转录成功的院内版本显示。
- `POST /api/v1/patient-records/versions/{version_id}/facts/organize-narrative` 沿用版本 ACL，持版本锁，核验原件/单元/目录，在同一事务中更新 processing_mode、schedule 事实 generation 与既有 Source QA 索引任务。不直接调用模型、embedding 或 Redis；既有扫描器负责派发持久化 pending 任务。
- 首次升级按 full 输入 hash 新建 generation；重复提交复用 pending generation。旧 current 在新结果发布前继续可读；新结果按既有事务发布并切换 current。
- generation 级失败重置同一未发布任务的失败状态/尝试数，保留已经完成的工作项。已发布的部分失败结果不改写；在版本元数据中记一次 narrative_retry（前一 generation ID），纳入新冻结输入 hash，创建新 generation 重试。运行时/发布前仍核验实时版本输入，旧 worker 不能发布过期输入。
- 原件、parse_run、单元、manifest、目录、旧 generation 的 snapshot/input_hash/coverage/failures、工作项、事实及来源均不改写。既有发布逻辑仍将前一 current 的生命周期状态置为 superseded，这是原子切换的一部分；历史冻结内容保持原样。
- 页面显示“尚未整理 / 整理中 / 已整理 / 部分未能整理”，失败时有“重试整理叙述内容”。已有发布结果的升级期间保持轮询，避免旧 has_published 阻止界面更新。去除处理模式的内部说法。

## 模型、索引与外部调用

叙述继续走 `patient_record_models` 的三个八维组任务（clinical / observations / admin），固定 `qwen3.8-27b`，沿用既有注册路由、精确模型检查、禁止模型/端点检查与审计。没有改全局默认、模型注册、provider 或部署政策。每个叙述工作项通常会增加这三个组任务的模型调用，纠正/重试可能增加次数；结构化 MEDICATION/TREATMENT 及每日展开仍走确定性映射，模型调用 0。

full 会按既有规则触发 Source QA 索引；新版本由既有后台扫描发现，升级入口显式持久化索引 pending。索引与事实整理独立，索引失败不等于叙述失败：

| 行为 | 相比 readable_only 的调用 |
| --- | --- |
| 叙述事实抽取 | 对既有病历 qwen 模型端点调用，传入冻结叙述片段 |
| Source QA 索引 | 应用配置的 embedding 端点对冻结文本重新向量化；写应用 Qdrant；词法索引写应用 PostgreSQL |
| 后续 Source QA 检索 | 沿用既有查询 embedding / Qdrant 检索；启用 remote reranker 时可调用其端点，本次不主动执行问答 |

**不使用医院 embedding 字段。** `authorize_retrieval_transmission` 仍要求 `PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS` 明确允许应用 embedding、Qdrant 以及启用的 remote reranker 端点，并拒绝禁用模型/端点。没有新增授权名单或绕过 gate；未获授权时索引会按既有规则失败，不能宣称可检索。本任务没有读取业务库配置，因此不宣称当前生产端点已获授权或真实索引已建成。

## 离线证据与验收

新增 `test_his_narrative_extraction_pg.py` 登记于 offline_manifest 默认组“院内病案叙述抽取启用与同版升级”。五项真实隔离 PG 测试：新读入 full 并生成叙述与结构化工作项；同版升级/原子切换/重复提交/ACL/历史冻结；generation 级失败重试；部分失败发布后以新 generation 重试；作废或来源损坏拒绝升级并回滚。模型输出为离线替身，校验和落库使用生产路径，证明合成基本信息/诊断可交付，不代表真实病案临床准确性。

结构化单测以 full 模式同时覆盖重复用药与治疗，调用替身计数为 0。旧 readable_only PG 回归明确设置历史模式，保留零调用及拒绝伪造工作项/索引的测试语义。前端 DOM 增加提交失败重试、旧已发布结果保留和整理中状态检查。

| 检查 | 最终结果 |
| --- | --- |
| 聚焦单测/PG | 14 项，失败 0、错误 0，退出 0 |
| 默认平台验收 | 1456 项，失败 0、错误 0、跳过 0；308.495 秒，退出 0 |
| scripts/test-all.sh | 后端 13792 项，失败/错误 0、既有条件跳过 114（其余 13678 通过），803.324 秒；代理 pytest 3 项通过；脚本退出 0 |
| npm run test:patient-records | 退出 0；17 个 node:test 子套件共 72 项，失败/跳过 0，另含脚本式 DOM 合同检查全通过 |
| tsc --noEmit --incremental false | 退出 0 |
| git diff --check | 通过 |

所有后端脚本使用 `YXDP2_TEST_MODE=1`、mock 模式及 tests.support.test_env 的网络/PG 隔离，不加载本地 .env；DSN 均带 `postgres:postgres` 且数据库名以 `_test` 结束。未连接或写入 pharmacy_review，未重启服务、调用真实模型、SSH、commit/push。仅合成夹具，无真实患者资料读入/输出。

## 清理与交接

已删除 `his_narrative_1009_test`、`his_narrative_final_1009_test`、`his_narrative_all_1009_test`，通过 maintenance 库查询确认三者均不存在。已删除本工作区 `backend/.venv`、`frontend/node_modules`、`agent-runtime/node_modules` 三条临时软链，主仓目标保留，不安装/修改依赖。

三轮隔离审计的 `database-connections.log` 各自只包含对应测试库名，`nonlocal-attempts.log` 均为 0 行。全量脚本的 114 项跳过由既有 opt-in 集成条件、未交付的私有回放/真实资料、退休路径及当前 sandbox 的进程元数据限制等产生；本次新增五项 PG 检查全部实际执行且通过，不将跳过称为通过。默认平台组 1456 项没有跳过。没有追加真实资料/外部调用来消除这些既有条件。

复现命令（在依赖临时软链存在时执行）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/his_narrative_final_1009_test \
  TEST_ISOLATION_REPORT_DIR=/tmp/hisfull-final-isolation \
  bash scripts/acceptance/run_platform_acceptance.sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/his_narrative_all_1009_test \
  TEST_ISOLATION_REPORT_DIR=/tmp/hisfull-all-isolation \
  FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
  bash scripts/test-all.sh
cd frontend
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
  npm run test:patient-records
./node_modules/.bin/tsc --noEmit --incremental false
```

最终 HEAD 与本地 origin/main 仍为基线，变更未 stage/commit/push；初始 `.codex-out/` 保留。

Now：仅本次启用、同版升级/失败重试、状态文案与指定离线验收。
Later：合并后由 Claude 在本机做真实抽取验证，包括真实诊断/年龄/体重/手术事实的准确性与来源、运行能力的实际交付、真实模型路由/索引端点授权与成本。
Not needed：新表/服务、医院 embedding、技能改造、真实模型评测、部署、全局模型/权限政策变更。
