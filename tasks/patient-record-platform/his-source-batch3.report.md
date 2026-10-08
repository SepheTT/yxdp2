# 院内病案表接入：第 3 批交付报告

**READY：本批确定性映射、基础对象／每日关联、事实入口及覆盖合同已完成，指定验收全部退出 0，测试资源已清理。** 默认平台验收零跳过；全量脚本保留前两批已说明的 81 项既有可选／退休场景跳过。未部署，不代表批 4 或临床验收完成。

## 冻结目标、基线与因果链

目标：同版院内快照的药物／治疗字段按确认模板确定性整理，基础药物对象逐条保留，每日展开只关联；叙述复用八维工作项抽取；病历中心展示事实、来源和缺口。结构化映射模型调用为 0，`readable_only` 不触发叙述模型或向量任务。问答、技能、逐项检查保持关闭，不实现批 4。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-hisb3`，分支 `feat/his-source-batch3`。开始时 HEAD 与本地 `origin/main` 均为 `deced164555b45d22726f9dab4d3c234a4c10255`，含前两批；没有 fetch、变更分支、commit/push。初始未跟踪 `.codex-out/` 保留。依据为计划第 3.4、4、7（批 3）、9、11 节及前两批报告的私有回放／默认验收调整。

观察到的阻断：事实 scheduler 直接拒绝快照；事实 schema／用药 scope／覆盖／导航按正页工作；事实 API 固定拒绝非 PDF；快照阅读区未挂载分类信息。只补来源分支、确定性工作项和明细覆盖，不改变 PDF 的 ruleset、索引、receipt、旧报告或模型策略。

## 实现合同与证据

| 改动 | 最终行为 |
| --- | --- |
| `patient_record_his_mapping.py` | 确认的字段标签行与整个 JSON 原值严格等值核对，保存 JSON Pointer、原值及 Unicode 码点区间；同值多处按标签定位，重复标签不任取一处。缺失、错误 JSON、正文冲突、JSON-only 留待核对。日期原值保留，不补 `00:00`。 |
| 基础药物与治疗 | 每条 MEDICATION 一个独立源对象，重复内容不去重；长期起止、临时源事件时间独立保存，源事件时间不填实际给药／执行／停嘱。明确操作类型才生成 `procedure`，断言为计划；未知治疗类型留待核对。治疗字段及字段出处保存在来源元数据，不冒充用药或已完成操作。 |
| 每日展开 | V_MEDICATION／V_TREATMENT 不生成新对象。当前样例无源医嘱键，使用同快照、同医嘱来源组的完整原值签名；唯一／多义／孤儿／不支持逐条有决定。关联资料保留来源、原天数与明确日期，不证明当天实际给药。基础字段无法核验时不提升关联资格。 |
| 事实工作项／来源校验 | 快照绕过 PDF 版面恢复、表头猜测、OCR 风险和跨页组装；每个叙述工作项只含同一明细的一段，仍走既有八维抽取、断言、摘录与规范化校验。无页必须绑定合法 locator；跨明细、跨版本／hash／文书或伪造持久化定位拒绝。长字段可跨同明细的多个单元，保留全部相交来源。 |
| generation／worker／存储 | 复用既有租约、工作项、事务发布和 current 指针；input_hash 纳入映射版本、完整快照及处理模式。人工 schedule、后台扫描、执行前与发布前核对实际版本模式和冻结输入；执行前还比较实际工作项与冻结工作项，避免篡改 `his_deferred` 后先调用模型。原发布代次在新代次发布前可读，旧冻结代次保持原输入。显式 INSERT 列名；无新 DDL。事实排序使用冻结单元的 `order_index`。 |
| 用药服务／合同 | PDF 继续 schema 4 和正页分母；快照 schema 5，页数为 null，以 manifest 与明细计数绑定。全部明细有 detail_decision，基础对象一对一，V_ 另有关联决定；叙述非空区间有处理决定。enumeration complete 只表示快照内枚举，不表示医院资料齐全；总体仍 partial。空对象保留 raw-only 待核对导航。 |
| 冻结只读读取 | 既有服务仍要求调用方 `REPEATABLE READ READ ONLY` 和 `default_transaction_read_only=on`，读取固定 generation，不跟随 current。快照服务另核对原件、单元、目录、明细和 scope；独立 PG 测试证明新代次发布后旧清单与旧 snapshot_json 相等。 |
| 清单导航与分页 | 清单、字段、每日资料携带 unit／locator，均 `citation_eligible=false`。同药显示可聚合，occurrences 与基础对象数不减少。精简分页保留明细分母、基础／展开数、缺口计数，来源提示按明细／单元，不造页。没有签发引用回执。 |
| 病历中心 | 八维事实、完整用药三分区、字段来源、每日资料与缺口可看。来源显示文书／源日期／明细段，按精确版本跳转并以码点高亮；空对象可看冻结 raw JSON。展示 `readable_only` 的叙述未抽取状态、医院完整性未建立及出院带药资料未提供。问答、技能与逐项检查仍明确尚未开放。 |

当前读入入口仍固定 `readable_only`；本轮没有把任何版本升级为 full，也没有在真实病案上抽取叙述事实。full 的叙述分支由离线工作项与模型替身验证，产品启用仍需后续明确授权与接线。

前端与后端用合成夹具证明已确认操作类型、同值不同标签、emoji、长字段、重复 MEDICATION、多义／孤儿／坏字段、来源身份拒绝、旧代次冻结及零模型分支。叙述模型仅预设输出替身；不把替身或只读复算称为真实临床验收。

## 计划外改动

1. `backend/app/api/v1/patient_records.py` 的事实 summary/list 来源分支：原路由 `_require_pdf` 会让已发布快照事实仍不可查看，因此必须解除该处 PDF 专属拒绝，并保留 version ACL、精确 parse_run、私有缓存与坏材料 409。PDF 扫描提示仍仅在 PDF 分支执行。未开放模型或新增运行路由。
2. `patient_record_snapshots.py:progress` 增加既有事实进度：快照进度原来在目录完成后就结束，没有事实状态；否则分类整理仍在运行时界面会停止轮询。复用原 facts progress，无新任务系统。
3. `RecordSnapshotReader` 挂载既有 RecordFacts、处理事实／raw-only 明细跳转；`RecordWorkspace` 为原 PDF 来源回调加 null 页防线。批 3 表只列 RecordFacts／Progress，但不挂载入口就无法在快照阅读区使用交付功能。没有增加问答／技能消费或浏览器端页回退。
4. 新增合成夹具 `backend/tests/support/his_facts.py`，供本批三个测试模块复用；不依赖仓库外患者资料。现有 RecordFacts DOM 回调用显式正页分支适配来源类型，并增加快照来源／八维／关闭入口断言。

以上是当前交付的阻断修复，不新增服务、表、连接器、模型／全局部署政策、Skill 包或批 4 引用链。

## 本机业务库只读复算（逐病案）

只查询 `mda_medcase_info`／`mda_medcase_data`；每次事务均 `REPEATABLE READ READ ONLY`，结束 rollback。输出只有匿名槽位、类型、数量、决定和闭集缺口码；没有输出／落盘患者姓名、病案号、住院号、源键或正文，没有把源行复制进测试库。

| 匿名槽位 | 明细 | MEDICATION 长期／临时 | V_MEDICATION | TREATMENT 长期／临时 | V_TREATMENT | 展开关联结果 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 173 | 4／66 | 37 | 2／24 | 21 | 用药 37 唯一；治疗 14 唯一、7 孤儿 |
| 2 | 0 | 0／0 | 0 | 0／0 | 0 | 空源 |
| 3 | 0 | 0／0 | 0 | 0／0 | 0 | 空源 |
| 4 | 4 | 0／0 | 0 | 0／1 | 3 | 治疗 3 孤儿 |
| 5 | 0 | 0／0 | 0 | 0／0 | 0 | 空源 |
| 6 | 0 | 0／0 | 0 | 0／0 | 0 | 空源 |
| 7 | 23 | 0／0 | 0 | 3／0 | 20 | 治疗 15 唯一、5 孤儿 |
| 8 | 0 | 0／0 | 0 | 0／0 | 0 | 空源 |
| 合计 | 200 | 4／66 | 37 | 5／25 | 44 | 用药 37 唯一；治疗 29 唯一、15 孤儿 |

逐病案重新构建规范载荷、单元、manifest、目录与确定性清单；200／200 原文逐字回拼相等，200／200 明细有决定，silent_dropping=0。每个存在字段 span 均回到本行原文，并与 raw_value 严格相等。

70 个基础用药对象全部保留：40 个进入已整理区，30 个留待核对；没有按药名或签名合并基础对象。样例 30 个治疗源对象都留待核对，因为当前未确认其治疗类型对应明确操作／非药物类别；没有用模型猜编码，也没有生成 30 个已实施操作。5 条基础行缺少 execution_date，保持缺口；临时事件不当实际执行时间。真实样例没有多义 V_，多义／不支持由合成负例验证。缺失医院语义不阻断本批来源整理，但阻止对应肯定临床结论。

源表本机无 `embedding` 列；本批未安装 pgvector、改源表或使用医院 embedding。证据 `/tmp/hisb3-source-check.log`。此处仅只读内存复算，没有在业务库创建平台版本／事实 generation，没有调用模型或真实页面。

## 测试环境与复跑命令

主测试库 `hisb3_20261009_test`，冻结 PDF 基线库 `hisb3_pdf_base_20261009_test`，分页合同最终定位复核库 `hisb3_toolfinal_20261009_test`。每个测试进程由 test bootstrap 强制 mock、独立临时 storage 和私有 Redis，禁止非 loopback、运行中 6379／6333 及非 *_test DB。没有写 `pharmacy_review`、重启服务、真实模型、SSH、commit/push 或禁用模型路由。

```bash
export TEST_PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/hisb3_20261009_test'
export PYTHON_BIN='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
export FRONTEND_TEST_NODE_MODULES='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules'
export PYTHONPATH="$PWD/backend:$PWD"
export YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false
export PYTHONPYCACHEPREFIX=/tmp/hisb3-pycache

# 私有回放软链必须重新核对原归档和原 PDF hash；不制造替代正文。
export PRP_REAL_EVIDENCE_DIR=/tmp/hisb3-private-replay
export PRP_REPO_FIXTURES_DIR=/Users/ryan/.yxdp2/prp-phase3-gold/snapshots/v4
"$PYTHON_BIN" -m unittest tests.unit.test_his_snapshot_facts tests.unit.test_his_snapshot_medications \
 tests.unit.test_his_snapshot_facts_pg tests.unit.test_patient_record_facts_storage \
 tests.unit.test_patient_record_facts_revalidate tests.unit.test_patient_record_medication_projection \
 tests.unit.test_patient_record_medication_service tests.unit.test_patient_record_medication_tool -v

# 前两批约定的六模块私有 PDF 回放，单独运行，不加入默认组。
"$PYTHON_BIN" -m unittest tests.unit.test_patient_record_pages tests.unit.test_patient_record_processing \
 tests.unit.test_patient_record_reading tests.unit.test_patient_record_structure \
 tests.unit.test_patient_record_search_table tests.unit.test_patient_record_medication_projection -v

# 默认验收显式取消私有变量；新组仅三个合成 Python 模块。
env -u PRP_REAL_EVIDENCE_DIR -u PRP_REPO_FIXTURES_DIR bash scripts/acceptance/run_platform_acceptance.sh
bash scripts/test-all.sh
cd frontend
npm run test:patient-records
node node_modules/typescript/bin/tsc --noEmit --incremental false
```

实施前基线：事实／存储／重校验／覆盖／用药 service/tool 六模块 135 项通过，24.080s，证据 `/tmp/hisb3-baseline.log`。另从原 HEAD 导出冻结副本至 `/tmp`（不切换分支），同六模块私有 PDF 基线 133 项通过，95.172s，证据 `/tmp/hisb3-pdf-baseline.log`。私有回放使用原归档 emr-probe、m2a-real、p2-sourceqa-degrade 与 hash 匹配的三份原 PDF；resolve 都落在 `~/.yxdp2`，没有重写原件或捕获。

最终执行结果：

| 命令／范围 | 结果 | 证据 |
| --- | --- | --- |
| 批 3 指定八模块 | 170 项，失败／错误／跳过 0；24.755s，其中新增三模块 19 项 | `/tmp/hisb3-final-modules.log` |
| 六模块旧 PDF 私有回放 | 133 项，失败／错误／跳过 0；92.944s；与冻结 HEAD 基线同范围 | `/tmp/hisb3-final-pdf.log` |
| 默认平台验收 | 1381 项，失败／错误／跳过 0；250.157s；显式取消两个私有资料变量 | `/tmp/hisb3-final-platform.log` |
| `scripts/test-all.sh` | unittest 13791 项，失败／错误 0，skipped=81，实际通过 13710；854.848s；HMAC pytest 3 passed（0.12s）；脚本退出 0 | `/tmp/hisb3-final-all.log` |
| `npm run test:patient-records` | 17 个 Node 测试批次共 71 项，全部通过，失败／取消／跳过／todo 0；另 Chat、Picker、S4 自运行断言和 7 项 authoring DOM 合同通过；退出 0 | `/tmp/hisb3-final-frontend.log` |
| TypeScript `--noEmit --incremental false` | 退出 0，无诊断 | `/tmp/hisb3-final-tsc.log` |
| 最终分页合同专项 | 13 项，失败／错误／跳过 0，随后仍重跑上述完整范围 | `/tmp/hisb3-bounded-final.log` |
| 最终来源重校验专项 | 19 项，失败／错误／跳过 0，随后仍重跑上述完整范围 | `/tmp/hisb3-revalidation-final.log` |

前一轮默认离线也已 1381 项、零失败／错误／跳过；收尾发现 bounded-list 漏带明细分母／缺口且提示仍按页，修正后重新执行全部指定命令。中断的旧全量运行不计通过（当时测试 DB 连接已归零）。

全量 81 项既有跳过与前两批分类一致，本轮未新增 skip、删测试或把失败改成 skip：

| 既有门禁 | 数量 |
| --- | ---: |
| 额外 PG 集成、专用 DSN／DB opt-in 未开启 | 61 |
| 已退休的 Python Default Agent／旧 Skill authoring 路径 | 12 |
| 其它私有历史包、可选 L7 或本地 sanity 材料缺失 | 4 |
| 未编译可选 Node review projector | 1 |
| 沙箱无法取得宿主进程 `ps lstart` 元数据 | 2 |
| 未启用真实 Docker sandbox smoke | 1 |
| 合计 | 81 |

最后四个后端阶段的数据库连接记录均只有 `hisb3_20261009_test`，非本地／业务 Redis 或 Qdrant 端口访问拦截记录均 0 条；证据 `/tmp/hisb3-isolation-{modules,pdf,platform,all}/`。冻结 PDF 基线另用指定独立库。最终测试期间 22 个代码／测试文件 hash 不变，`git diff --check` 无问题；没有浏览器真实联调、部署或真实模型验收。

定位中曾出现：新测试固定明细 ID 在夹具 schema 内碰撞（改为各自合成来源前缀）；快照事实排序误用源表不存在的 parse_run_id 列（改用已存来源 payload 的绑定）；历史重校验工作项无 kind（保留 get 分支兼容）；前端回调需处理可空页。失败运行均不计通过，未增加 skip 或降低来源／模型门槛。

## 清理与边界

三个本轮 `*_test` 库逐个确认连接数为 0 后删除，并核对 pg_database 均不存在；没有强制终止连接。经目标核对，已删除 `backend/.venv`、`frontend/node_modules`、`agent-runtime/node_modules` 三个本轮软链。临时私有回放目录（仅软链）、冻结 HEAD 副本、来源复算／测试辅助脚本与私有路径映射已删除；主仓依赖、私有原档、用户 `.codex-out/` 均保留。证据 `/tmp/hisb3-cleanup.log`，最终测试日志保留在 `/tmp`。

最终隐私核对另在业务库只读事务内取值比对：28 份本轮日志及报告与 8 主表／200 明细的源身份值、完整非空正文逐项比对，命中文件数为 0；只输出计数，事务 rollback。证据 `/tmp/hisb3-privacy-check.log`。

Now：本批确定性字段、基础对象／每日关联、八维事实入口与完整来源／缺口。Later：计划批 4 的实际交付、引用、问答／技能／逐项检查，以及其后运行前刷新。Not needed：新 DDL／服务、模型政策、连接器、Skill 包、真实临床基准、部署或 Git 发布。
