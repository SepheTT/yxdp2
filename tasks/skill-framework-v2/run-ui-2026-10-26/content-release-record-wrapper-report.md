# 内容发布病历批量入口修复报告

日期：2026-10-27。工作区：`yxdp2-wt-crwrap`；分支：`feat/content-release-record-wrapper`；基线和 HEAD：`e92671605bf96d87efb541e1faed202954c56839`。未 commit / push / 切分支；未连接两台测试机。

## 目标与根因

完成条件：内容发布导入并正式发布病历单份版本后，目标机自动拥有绑定该精确版本的已发布固定病历批量壳；重复处理复用原壳；壳失败不撤销单份导入，并留下可读警告与重试路径。表格壳运输与批量执行内核不变。

原始因果链：本机 API 单份发布提交后调用生成钩子 → 内容激活直接调用 `publish_version`，不经过 API 钩子 → 共享生成器还主动跳过 `content_release` → codec 拒绝 `record_batch_entry` → 目标机没有可选的已发布壳，`available_wrapper` 报 `BATCH_PUBLISHED_WRAPPER_REQUIRED`。

已按用户批准方案直接实施。已读创建协议及能力索引；本任务不创建业务 skill、不新增规则或 runtime。硬判/非硬判/医学证据要求 N/A：这里只接线确定性平台壳，单份临床发布门禁保持原有职责。退场项：去掉病历生成器对内容发布的一刀切跳过；旧表格运输路径保留。

## a. 能否在目标机确定性重建

可以，指**结构与语义确定性**，不要求跨环境生成相同 UUID。

- `encounter_batch_workflow.py:11` 的 `fixed_batch_definition` 只按单份输入字段构造固定图：encounters → 串行 iteration → check_record → reports；子节点绑定目标机单份 skill/version ID，focus 映射从单份 schema 推导。
- `skill_brief.py:609` 的 `batch_candidate_for` 加入技能名称和固定说明。名称来自被运输的 skill 配置；所有者、可见范围、生成的 ID 都使用目标机值，不依赖源机路径或私有 ID。
- 发布仍依赖目标机现存执行人、权限、功能开关、单份运行状态及无外部写入条件；这些是本机发布资格，不是可运输的作者内容。冻结依赖由现有 V2 compiler 重建，`fixed_batch_child` 验证完整固定图，正式发布服务重新验证窄例外。
- 现有草稿生成器先创建个人流程。对导入病历壳，生成后、发布前匹配目标单份的可见范围；否则导入的系统技能虽然有壳，普通成员仍无法运行。已用普通成员选择壳验证。

## b. 哈希、导入与旧包兼容

- `general_skill_release_codec.py:64-78,232` 明确将 `record_batch_entry` 列为平台派生元数据，不进入 v1 内容投影；未增加新的业务依赖或版本号。增删/更换源机或目标机登记都不改变内容哈希；修改业务内容仍改变哈希。
- `content_release_service.py:586-595,644` 在运输前移除主 metadata 和 authoring_bundle 镜像中的病历登记，在 `source-provenance.json.derived_assets.record_batch_entry` 声明 `platform_derived / excluded / target_after_single_publish / fixed_batch_definition`。病历壳本身不作为资产闭包输出；直接把 check_record 图当表格壳运输仍被拒绝。
- 新登记出现在发布快照之后也不会触发 snapshot drift；部署在派生前后都复验单份内容哈希。
- v1 旧包原先没有该登记，其原投影和 hash 保持不变，也不要求旧包补 derived 声明。新增 provenance 改变新导出包的文件校验和是正常现象，不影响内容 identity。
- 真实 PPI 导出还暴露了原 codec 拒绝 `authoring_meta.encounter_trial_approval` 的必要兼容问题。该字段由 `patient_record_publish_service` 写入，绑定本机试跑、审批人与审计事件，属于宿主审批，不是业务内容。已显式归入 host inventory，并从新导出运输内容的两处镜像移除；目标机自己的试跑/审批门禁未放宽。
- 表格的 `table_batch_intent/entry`、judge hash、闭包、目标 materializer 均沿用原路径。定向和全量结果见下。

## c. 事务、锁、SAVEPOINT 与主体

- `content_deployment_service.py:3022-3045` 在正式发布/核验单份之后统一接线，覆盖本次发布、预先发布完成、unchanged 三种引用；已 activated 的相同部署照原逻辑直接返回旧回执，不重复派生。历史已激活缺壳由 ops 显式补齐。
- `authoring_record_batch_service.py:51-63` 先锁单份 skills，再锁单份 version，顺序与 `publish_version` 一致。目标机版本是幂等锁粒度；生成草稿 ID 仍为 `record-batch:{target_version_id}`。调用既有 `_find_existing_apply`，不另造发布存储或事务体系。
- `reconcile_record_batch_after_publish` 在已有激活事务内使用 psycopg nested transaction（SAVEPOINT）；不 commit。生成中的 SQL 错误回滚整个派生 SAVEPOINT，激活事务可继续。既有 `_follow_publish` 的内层 SAVEPOINT 对发布 ValueError 回滚发布、保留草稿。单份与成功派生随最终激活 commit；后续激活失败则沿原部署恢复边界处理。
- `published_record_batch` 先用目标单份精确冻结 ID 筛候选，再用 `fixed_batch_child` 验完整模板，并匹配可见范围/个人所有者。已有匹配的手工已发布壳也复用，缺登记时只补当前单份 backlink，不新建第二个壳。
- 单份发布主体沿用原部署 `created_by`；壳由目标单份 `owner_user_id` 执行，初次导入该 owner 即 created_by。壳发布的 admin 标志来自 users 表实际角色，不继承部署调用的强制 admin 参数；ops 同样使用该 owner。窄例外仍要求已发布精确单份、完整固定图、无外部写入及精确反向登记；这些登记在发布调用前由宿主写入。
- `activation_snapshot_json.record_batch_derivations` 和已激活 receipt 同名字段记录目标单份、实际 owner、壳 entry、published/warning、稳定失败类别及中文说明。生成失败为 `generation_failed`，发布被拒为 `publish_failed`；详细异常不输出给客户端。警告提示能力详情「生成批量草稿」重试，导入来源也已允许重试。
- 原部署本身会分阶段 commit；本改动只加入**最终激活事务**，不声称整个上传/安装/试跑过程是单一事务。文件快照仍沿用现有文件系统语义，不新增文件回滚体系。

## 实际验证

所有应用/测试进程均预设 `YXDP2_TEST_MODE=1` 跳过 dotenv，并设显式合成 `JWT_SECRET` 阻断本机 JWT 文件读取。测试基础设施将 DB 限定到 loopback `pharmacy_review_test`，使用私有 Redis、临时 storage 和 mock 模型。没有读取 dotenv、密钥、令牌或 JWT 文件；没有调用被禁模型/端点。

定向命令（工作区根）：

```bash
YXDP2_TEST_MODE=1 JWT_SECRET=crwrap-synthetic-test-secret \
LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false \
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest backend.tests.unit.test_content_release_record_wrapper -v
```

结果：**32 项通过，3.376 秒**，日志 `/tmp/crwrap-pg.log`。含继承的表格运输/导出回归；新增验证覆盖派生声明与稳定哈希、无声明的旧 v1 包导入、干净目标正式激活生成已发布壳、普通成员可选择、双病历请求绑定精确壳版本、重复激活与重复生成幂等、缺登记的已发布壳复用、生成 SQL 错误隔离、发布拒绝保留单份和草稿、随后复用草稿重试、ops 缺壳扫描前后对照。

测试边界：临床单份试跑审批由合成 fixture 替代；壳的 compiler、冻结、窄例外、正式发布、SQL、内容核验和部署 receipt 都是真实代码。双病历请求在创建异步任务处截获，不启动批量执行/模型调用；证明入口选择与参数接线，不冒充临床运行验收。

另一次包含 `test_run_ui_batch1` 与 `test_content_general_lifecycle` 的首轮 104 项中，既有回归通过；3 个新增夹具失败已修复（先缺 evidence_required，再补齐创建服务规范化及 agent_policy）。以上 32 项为修复后的实测结果，不把失败轮次记为通过。

全量命令：

```bash
YXDP2_TEST_MODE=1 JWT_SECRET=crwrap-synthetic-test-secret \
LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false \
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py'
```

第一轮全量：14,461 项，1084.810 秒，failures=3、errors=4、skipped=106。3 个失败断言属于允许的两类基线（label_catalog 的两个 product 子用例，以及 chat_reference_retrieval 的显式引用范围）。4 个错误来自 `test_record_skill_path.RecordBatchMaterializationTests` 的两个旧测试：用 `conn=None` 模拟服务时未 mock 新增的已发布壳查询。已在这两个测试补 `fetch_all=[]`，未放宽业务断言。

补齐 mock 后定向重跑 `backend.tests.unit.test_record_skill_path backend.tests.unit.test_content_release_record_wrapper`：**52 项通过，3.869 秒**，日志 `/tmp/crwrap-final-targeted.log`。第二轮完整 discover：**14,461 项，1149.142 秒，errors=0，failures=3，skipped=106**，日志 `/tmp/crwrap-full-final.log`。失败仅为用户允许的两类基线：

- `integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool`：两个 product 子用例各一个断言失败。
- `unit.test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`：一个断言失败。

无新增失败或错误。进程 exit 1 来自上述已允许基线，不能描述为全量零失败。`git diff --check` 通过。前端未变更，tsc/前端套件 N/A。

真实内容往返：已在本机业务库执行 `SET TRANSACTION READ ONLY`，读取 PPI 单份 `ae9587b5-6b83-4637-a610-aadbd3a3220a`（技能 `e6464651-3081-4614-b897-7a834fab11c6`）的正式版本与发布快照，导出后 `rollback`。真实包 `/tmp/crwrap-live-release.zip` 通过 archive 校验，包含单份与 1 个知识依赖。目标测试库往返已通过：

- 真实导出包原始业务内容和 bundle/知识文件用于安装，只改测试目标环境与 build 要求以匹配隔离实例；没有修改业务库或源版本。
- 目标部署 ID：`4ef7729a-335f-430e-a763-5e825de0d9b6`；目标单份：`460aa32c-9f1d-4f42-b64c-3fc2b7e0a75a / cc1621a0-5527-4b64-bf69-2bf435a5d9b3`。
- 实际调用 ops CLI 的 `--execute --storage-root <隔离测试目录>`；生成并发布壳：`f9fc59e1-3f6e-4f4a-a041-3bb422328d2f / 8be9243b-da60-4102-b2d0-ac26c149a990`。
- 导入单份内容哈希复验通过；`available_wrapper` 选择到该精确壳；随后只读 CLI 对该目标 skill 扫描返回 `missing=[]`、exit 0。日志 `/tmp/crwrap-live-roundtrip.log`。
- **边界**：真实包安装阶段停在 indexing（知识索引/检索未评估）。为了只验证实际内容的导入与派生，测试夹具替代了单份临床审批，然后调用现有正式单份发布与 ops 跟随路径；不把这次往返称为完整内容部署/临床验收。完整激活、receipt 和普通成员入口由前述合成 PG 定向测试证明。测试库中的文件使用临时 storage，不供真实业务运行。

## 存量脚本与两机步骤

脚本：`scripts/ops/repair_content_record_batch_wrappers.py`。不执行 DDL、不调用 init_db、不在运行请求时补建；只处理当前已发布 deep_agent 病历单份，不回填旧运行数据。默认 scan 事务为 READ ONLY 并显式 rollback；`--execute` 后每个单份一个事务，共享同一生成/发布逻辑并再次持锁核实。输出只含技能名称、ID、状态与入口，不含患者正文或连接串。有未补齐项返回 exit 1，成功返回 0。

在每台机器分别执行（本次未连接这些机器）：

1. 先暂停变更窗口，备份数据库及 canonical storage（至少发布快照、skill package/bundle、内容发布目录），核实备份可恢复并保存当前部署 receipt。内容发布升级仍按既有备份回执/preflight/维护窗口流程操作。
2. 部署本次后端与脚本到源导出机和两台目标机，使用各机既有启动方式重启后端。新导出包会明确排除病历壳；目标激活自动派生。原包可使用，目标单份仍须通过原有验证/审批。
3. 为脚本通过进程环境提供该机明确的 `PG_DSN`、`FEATURE_GENERAL_ENGINE=true` 及实际启用的其他功能开关；不要让脚本自行加载 dotenv。执行模式必须显式给该机实际 storage 路径，避免将快照写到默认目录。脚本自身会阻断 dotenv/JWT 文件读取，使用合成 JWT 且不调用模型。
4. **先只读扫描**，保存清单；需要时用 `--skill-id` 收窄（这是 skill ID，不是 version ID）：

   ```bash
   backend/.venv/bin/python scripts/ops/repair_content_record_batch_wrappers.py \
     --skill-id '<目标机单份 skill ID>'
   # 省略 --skill-id 扫描全机当前已发布病历单份
   ```

5. 核对备份和清单后，由操作者显式补齐：

   ```bash
   backend/.venv/bin/python scripts/ops/repair_content_record_batch_wrappers.py \
     --skill-id '<目标机单份 skill ID>' \
     --storage-root '<该机 canonical STORAGE_ROOT>' --execute
   ```

6. 再跑相同只读扫描，目标技能应不再列出。用普通成员在运行页选两份有权限且就绪的病历，确认不再出现 `BATCH_PUBLISHED_WRAPPER_REQUIRED`；实际临床执行结果另按原验收要求判定。新部署另核对 receipt 的 `record_batch_derivations`；若 warning，按原因及服务日志处理后从能力详情或脚本重试。ops 不重写历史部署回执。

本机 ops CLI 已对 `pharmacy_review_test` 实测只读无匹配扫描、真实 PPI 包的缺壳 `--execute` 补齐及补齐后只读扫描，均 exit 0；未在本机业务库执行补齐。

## Now / Later / Not needed

- **Now**：本次修复、测试与报告；两机备份、只读扫描、显式补齐及普通成员验收由用户执行。源与目标均需本版后端代码。
- **Later**：更细的派生失败 UI 展示和历史部署回执对后续 ops 重试的关联；本次回执已有状态与可读警告，无需为此扩展 UI。
- **Not needed**：运输病历壳、新发布体系、新基础设施、批量执行内核改造、前端/结果页改动、表格运输改造、模型策略变更、自动回填历史数据、大规模模型评测。

STATUS: DONE

## Claude 审查补改（10-27）

- 审查发现：病历壳只在内容发布导入时对齐单份的可见范围；本机发布或用存量脚本补齐时，系统/科室共享的单份会得到“仅所有者可见”的壳，普通成员仍报 BATCH_PUBLISHED_WRAPPER_REQUIRED。改为 `_match_distribution`：新生成和重试两条路径都把壳的 visibility_scope、department_id 对齐到单份（`authoring_record_batch_service.py`）。两机现有病历技能均为个人范围，当前数据不受影响。
- 测试：`test_content_release_record_wrapper` 增加壳与单份可见范围一致、旧个人草稿重试后对齐的断言；`test_record_skill_path` 的模拟写入区分元数据与范围写入。相关 5 模块 136 项通过；Codex 版本全量 14461 项仅 2 个基线失败（我独立复跑一致）。
- 只读核对两机（10-27）：中间机病历单份 4 个，缺壳 1 个（病案用药点评）；验证机 2 个，均有壳。
