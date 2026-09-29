# 执行记录

## 分支与范围

- 读取 AGENTS.md、00_READ_FIRST_FOR_CODER_CLAUDE.md、此前只读诊断。
- 检查原主仓库和已有工作树，保留全部用户改动及旧 rollout 目录。
- 在已有空闲工作树执行：`git switch -c codex/source-qa-lexical-perf-20260929 32d8db6a`。
- 所有生产代码修改局限于本 PR；线上代码只通过 stdin 装入 `docker exec ... python -B -` 的新诊断进程内存，不部署、不写文件。

## 离线

工作目录：本工作树根目录。解释器为主仓库现有 `backend/.venv/bin/python`。

```bash
PYTHONPATH=.:backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_source_qa_lexical_deadline -q
PYTHONPATH=.:backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/source-qa-lexical-perf-fix-20260929/run_regressions.py
git diff --check
```

`backend.tests` 先安装隔离测试环境，不读 .env，不访问外网/线上数据库。main 基线通过 `git archive 32d8db6a backend scripts` 导出到独立临时目录，补入测试所读的同一 main 已提交 tasks 夹具，运行相同模块集。结果为 `baseline-regressions.json/log`。完整当前模块集和结果为 `regressions.json` / `regressions-final.log`。

## 线上只读

沿用已有 SSH 连接：`root@123.182.124.194:22322`，现有密钥路径 `/Users/ryan/Downloads/id_rsa`。未保存密钥内容或任何 API key。

执行形状：

```bash
ssh -o BatchMode=yes -o ConnectTimeout=8 -i /Users/ryan/Downloads/id_rsa -p 22322 root@123.182.124.194 \
  'docker exec -i medai-os-prod-backend-1 python -B -' \
  < <本地诊断脚本> > <本地结果文件> 2> <本地错误日志>
```

每个脚本的 PostgreSQL 连接执行 `SET TRANSACTION READ ONLY`；最终等价性为 `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY`。查询正文和参数全部保存于结果 JSON。没有 schema ensure、DDL、数据修复、更新或激活。

|顺序|脚本/结果|作用|
|---|---|---|
|01–07|同编号 probe.py/json（本地保留）|materialization、规范化、表达式成本、保守评分筛选实验；无任何模型/向量调用|
|09|compare_live.py → 09-equivalence.jsonl|第一版逐题旧/新 SQL 与计划；包含空白变体，未作为最终去重20题验收|
|11–17|同编号 probe（本地保留）|命中 OR 项、seed cutoff、标题竞争行实验；seed 未采用；仍无模型调用|
|18|compare_live_final.py → 18-equivalence-final.jsonl|去重20题第一版验收；发现超8秒长尾|
|20|20-narrow-probe.py → 20-narrow-probe.jsonl|窄字段版本的超预算样本，保留失败证据|
|21|compare_live_final_payload.py → 21-equivalence-final.jsonl|最终代码20题等价性与 EXPLAIN ANALYZE；部分相同旧 SQL 计划复用已保存实测，新旧 SELECT 均重新执行|
|22|semantic_gateway_live_payload.py → 22-semantic-gateway.jsonl|20 embedding / 20 Qdrant；首题完整 gateway，其余只测正常 top-300语义检索；无重试、无生成、无reranker|

`compare_live_final_payload.py` 保存实际执行的候选代码及已测旧 SQL 计划；`semantic_gateway_live_payload.py` 保存实际执行的4个候选模块和20个 turn_id。对应精简可读程序为 `compare_live_final.py`、`semantic_gateway_live.py`。所有 payload 均未包含凭据值。

原始22结果中 target_ranks.hydration 误从顶层读取；真实状态位于 candidate.structural_ref.structure_hydration_status，完整原始来源已保存。`write_report.py` 从正确嵌套字段生成报告，未改写原始结果；可读采集脚本已纠正此字段，不追加任何外呼。

最后读取线上三个模块 SHA-256，结果 `live-baseline-hashes.txt`，与 `32d8db6a` 的相同文件完全一致。并检查最终 SQL payload 的源码字面量与当前 pg_fts.py 完全一致。没有修改在线服务。

## 交付

仅使用 manifest.files 中的文件进行暂存、提交、推送；创建同分支草稿 PR，不合并、不部署。PR 为 NOT READY，保留失败门槛和后续工作说明。

## 第二轮（PR #579 原分支追加）

- 起始HEAD 703e902c95477b3d1dc23bd54c75b7187ddab15f；只读确认PR仍为OPEN/draft。
- 先读现有Qdrant集合配置/计数/代码。`round2/qdrant_diagnosis_payload.py` 执行时复杂filter count运输超时，已有集合与状态计数保留在 `qdrant-diagnosis-count.json`。此前一次scroll超时，查询为 source_scope=kb、limit=1000、with_payload=[projection_id,run_id,retrieval_tier]、with_vector=false，无search调用；错误留在 `qdrant-diagnosis.stderr`。
- `qdrant_search_payload.py` 在诊断进程局部允许60秒统计运输等待，执行exact count及1次原题search；`qdrant_factorized_payload.py` PG只读证明唯一投影归属，执行1次过滤对照search。复用已有embedding向量，0次新embedding。每个HTTP实际只尝试一次。
- `rg` 检查backend/scripts字段索引创建和jieba加载路径；旧代码无payload索引创建；jieba模块词典常驻。
- 修改后先跑20项旧新增测试、15项新基础测试、1项真实表格结构校验闭环。结构测试最初mock作用域缺_version_scope，修正fixture后通过，生产逻辑未据此改变。
- `python3 round2/build_gateway_probe.py` 固定20题、打包当前4个生产模块。用同一既有SSH形状执行 `round2/gateway_live_payload.py`，20 embedding+20 Qdrant search，无重试，无生成/重排序；断言拒绝collection ensure与隐式embedding。
- `round2/fixed_lexical_metadata.py` 在READ ONLY事务中补齐第一轮既有180条ID的原文/标题；无新增检索/模型。
- 离线固定数据预期由703e902c串行代码生成：`PYTHONPATH=.:backend <已有venv>/bin/python round2/build_fixed_fixture.py`。测试当前并行/串行以及703e预期ID/顺序。
- 完整回归：`PYTHONPATH=.:backend <已有venv>/bin/python tasks/source-qa-lexical-perf-fix-20260929/round2/run_regressions.py`；最终结果在regressions-final.log及regressions.json。64模块864项，858通过，原有2失败/3错误/1跳过不变。
- 官方版本固定API仅本地读取：`https://raw.githubusercontent.com/qdrant/qdrant/v1.11.0/docs/redoc/master/openapi.json`，抽取search契约到qdrant-v111-api.json。
- 逐模块核对实际线上内存探针源码与当前生产源码完全相同，SHA-256保存于measured-code-hashes.json。
- 大型结果无损gzip提交，原始本地文件保留；只按round2/manifest.files暂存，追加原PR，不合并不部署。
