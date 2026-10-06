# 文档身份卡第 3 段实施报告

目标：明确原文完整替代，staged / superseded 不进入默认召回或交付，显式历史读取保持原来源；只提供 49 篇迁移审核能力及只读候选，不确认或改变真实文档。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-doccard3`；分支 `feat/document-identity-cards-3`；实施 HEAD `54f909915a2d0f5649e62cf572d3f4efb12c3c1a`（含 #689 / #691）；本地 origin/main 为后续 #693 的 `a61e39248bb43de92f992179fb0d863b4e23f448`，本段未引入该增量。本段没有提交、推送、合并、部署、fetch 或改分支。初始只有用户提供的 `.codex-out/` 未跟踪；保留原发现、prompt、日志。没有读取真实 `.env`、调用真实生成模型、写真实业务库或导出仓库副本。

## 实施与因果链

旧问题：原文版次只是字段，重索引会设置 `is_searchable=true`，直接用它排除旧版既会复活旧版又会阻断历史访问。因此资格由新增 `document_source_version_service` 管理，独立于 ACL、原文解析与派生生命周期。

- `stage` 明确指定旧文档、双方 revision，登记 staged / target / family，旧 current 继续可用。`publish` 锁双方和文件快照，要求确认卡、无待核对草稿、索引 ready、canonical 指针与确认快照一致；同权限范围（system / department / personal owner）、类别、发行者、科室 / 疾病范围一致。说明书另核通用名、成分限定、剂型、规格、厂家 / 持有人及三项核心章节 ready。缺字段与冲突公开拒绝，不按年份或相似标题自动替代。
- `publish` 单事务先旧 superseded / replaced_by，再新 current，写两份事件。family 非空且未排除的 current 有 PG 部分唯一索引；管理员操作使用事务 advisory lock＋稳定行锁顺序、双方 CAS、绑定请求哈希的 operation_id。失败 / 中止保留旧 current；并发只有一个成功。自替代、已变更链、已归入其他 lineage 的新文档被拒绝；不同厂家不能发布替代。
- `undo` 仅在新 current / 旧 superseded / replaced_by / target / family 仍匹配时反向执行，要求理由和双方 revision；新回 staged，旧回 current。不是任意设置 current。
- `family` 是管理员逐项声明：独立副本加入目标 family，并标记默认不检索，不删除文件。`exclude` 可单独排除 / 恢复 current 文档；同 family 已有默认 current 时拒绝恢复另一个副本。被排除副本仍可有权限地访问。平台内部两份本段只提议 other 并标 issue，不开启真实生产排除设置。
- 默认 Default Agent 正式可读范围记录源状态排除原因；version scope resolver 在召回前过滤。PG / Qdrant hybrid 与图 wrapper 统一将资格收窄到 doc scope / exact triples / lifecycle tuples，返回前再读 PG 复核。图 fallback 继承同一有界历史集合，没有模型参数历史开关。
- gateway 在 ACL / persisted run 之后交 source 资格；canonical find / open / browse 在读取前后复核。冻结旧 scope 后发生替代，返回 `original_source_changed`，不静默换到新版。显式历史仅来自经 session owner 核对的持久 Library 单文档 Source QA context；范围强制限定原文，继续与 ACL / binding / run / parse / projection 相交，staged 不能当历史版。裸模型 doc_id 请求不能开启历史。
- Library 详情提供目标身份核对、作为新版替代、发布、撤销、同 family 副本、默认排除操作；staged 核对目标后预览旧版退出 / 新版进入默认版次范围的篇数（不冒充用户 ACL / 绑定 / 索引相交后的实际检索量）；展示已替代、默认排除、原 family、双方权限范围与事件；有目标文件 ACL 时提供“查看新版”。身份修订、预核对、最终确认仍分开。
- 新 `replacement_target_doc_id` FK 同步登记到现有 reset 清单，避免清单 fail closed / 删除顺序漏引用；没有运行 reset。

### 默认调用点白名单与历史边界

| Owner | 资格进入位置 / 交付保护 |
| --- | --- |
| `default_agent_kb_scope_service._filter_formal_sources` | 原正式来源 / ACL 过滤后，按 source_state 统计 staged / superseded / excluded |
| `document_version_scope_service.resolve_document_version_scope` | skill / 兼容调用者解析 exact scope 前，默认只允许 current 未排除 |
| `document_retrieval_gateway.resolve_retrieval_scope` | 已认证 actor、session、run、binding 后；收窄 readable / effective；历史仅取持久单文档 context |
| `pg_qdrant_stack.search_kb_hybrid` | PG lexical 与 Qdrant semantic 共用预过滤的 exact scope；召回后 PG 再核资格 |
| `pg_qdrant_stack.search_kb_linearrag_with_meta` | 图 activation / passage / hybrid fallback 共用预过滤 scope；交付再核 |
| gateway `search / fetch_evidence / find / open / browse` | 防索引镜像旧状态、scope 冻结后替代、字面读绕过 |

全库检索的 PG / Qdrant 低层调用仍只由 stack 调用；病历 sourceqa 和 case / document_source index 的低层调用属于独立 source_scope，不扩大成全库 KB。历史文件、chunk、parse/projection、旧 run / receipt / 报告没有重写或删改；版次操作不改 `is_searchable`，因此普通原文资源 ACL 与报告出处保留。显式旧原文问答沿现有 Library `POST /files/{file_id}/chat-session`（原有管理员权限）建立持久 context，再走 gateway；旧报告回看沿已有报告资源 ACL / 原文预览。临床输出未做真实模型复验。

### 与第 2 段的交叉点

本段不依赖第 2 段未合并代码，没有改其 label_catalog、label_sections、medication_lookup、runtime 或重放脚本。唯一不可避免的交叉生产文件是 `document_retrieval_gateway.py`：历史资格和交付复核必须经过该 owner。本段在那里只增加资格服务接线，不包含 L7 专用目录 purpose / 精确选卡逻辑。合并两段时必须保留第 2 段新增的宿主授权条件，资格收窄在其 ACL / run / host 范围之后，两个限制取交集，不互相替代。曾异步询问此交叉点，随后按 A 项已授权必要接线继续；没有把第 2 段分支引入本工作树。

## 49 篇只读重跑

同一本机 `pharmacy_review`，两次 REPEATABLE READ READ ONLY；49 / 49 的 source_snapshot 完全相同，原存储类别不变。正文只在抽取内存中使用，候选保存身份 / 位置 / provenance，没有全文副本。抽取器 v2 → v3：分类先识别内部资料、policy、共识 / 指南，再识别说明书；年份取标题 / 文件名，provenance 明示来源，和正文出版 / masthead / copyright 日期冲突则留空并标 issue；无 canonical 正文仍可提议确定性标题元数据，保留 `canonical_source_unavailable`。参考文献日期不作出版年份。

| 候选类别 / 年份 | 修前 | 修后 |
| --- | ---: | ---: |
| drug_label | 12 | 11 |
| consensus | 0 | 23 |
| guideline | 17 | 10 |
| policy | 0 | 2 |
| paper | 20 | 1 |
| other | 0 | 2 |
| publication_year 非空 | 10 | 23 |
| 标题 / 正文出版年份冲突 | — | 0（代码阴性测试覆盖冲突留空） |

31 篇候选分类变化，不代表已纠正真实库分类。类别复用既有合法值集合；未新增 doc_type，因此上传校验不需要扩值。平台内部能力复用 other＋显式默认排除标记；**Case / PPI 两份是否排除生产默认问答仍待用户确认**。

| 标题 | 修前候选 | 修后候选 |
| --- | --- | --- |
| 临床常用四环素类药物合理应用多学科专家共识.pdf | paper | consensus |
| 13_硬化注射治疗血管瘤专家共识_2021.pdf | guideline | consensus |
| 14_儿童神经放射学欧洲多学会共识_2022.pdf | guideline | consensus |
| 多黏菌素临床应用中国专家共识.pdf | paper | consensus |
| 中国成人社区获得性肺炎诊断和治疗指南(2016年版).pdf | paper | guideline |
| 09_新生儿儿童腹部手术抗菌预防共识_2022.pdf | guideline | consensus |
| 部门规章-处方管理办法.pdf | guideline | policy |
| 16_儿童癫痫持续状态诊疗共识_2022.pdf | guideline | consensus |
| 咽喉反流性疾病诊断与治疗专家共识.pdf | guideline | consensus |
| 咽喉反流性疾病诊断与治疗专家共识.pdf | paper | consensus |
| 抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版).pdf | guideline | consensus |
| 慢性阻塞性肺疾病伴肺曲霉病诊治和管理专家共识.pdf | paper | consensus |
| 中国成人社区获得性肺炎诊断和治疗指南(2016年版).pdf | paper | guideline |
| 国家基本药物目录（2026年版） - 副本_加水印(1).pdf | paper | policy |
| 儿童质子泵抑制剂合理使用专家共识(2019年版)_王刚.pdf | paper | consensus |
| 质子泵抑制剂优化应用专家共识.pdf | paper | consensus |
| 抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版).pdf | paper | consensus |
| 胆道外科抗菌药物规范化应用专家共识(2019版).pdf | paper | consensus |
| 临床重症与药学超说明书用药专家共识·2025版.pdf | drug_label | consensus |
| 抗流行性感冒病毒药物合理使用专家共识.pdf | paper | consensus |
| 10_新生儿儿童高风险手术抗菌预防共识_2022.pdf | guideline | consensus |
| 质子泵抑制剂审方规则专家共识.pdf | paper | consensus |
| 中国成人社区获得性肺炎诊断和治疗指南(2016年版).pdf | paper | guideline |
| 口服抗栓药物相关消化道损伤防治专家共识.pdf | guideline | consensus |
| 肺真菌病诊断和治疗专家共识1 (1).pdf | paper | consensus |
| 连续性肾替代治疗抗菌药物剂量调整专家共识（2024年版）.pdf | paper | consensus |
| 儿童流感诊疗及预防指南(1).pdf | paper | guideline |
| 抗菌药物药代动力学_药效学理论临床应用专家共识.pdf | paper | consensus |
| 口服抗栓药物相关消化道损伤防治专家共识.pdf | paper | consensus |
| Case 平台样板参考依据 | guideline | other |
| PPI 表格批量规则筛查参考依据 | guideline | other |

重复识别新增待核对提示：4 个 sha256 组＋4 个规范化标题组，重叠为 4 个文档组 / 9 篇。修前工具未输出重复分组，不能描述为“此前无重复”。标题规范化只去扩展名、编号前缀、Unicode 形式 / 空白标点，保留年份；没有自动合并、排序选择主副本或跨 ACL 修改。

| 疑似重复 | 篇数 | 哈希证据 | doc_ids |
| --- | ---: | --- | --- |
| 中国成人社区获得性肺炎诊断和治疗指南(2016年版).pdf | 3 | 其中 2 份 hash 相同 | 24c888ee-4406-4298-9b1a-6dae9ae2f73c, 37be1617-9815-4dfd-8b19-fe73d75b3e90, c40b46c6-500c-4d8f-b5ad-c087056bae24 |
| 口服抗栓药物相关消化道损伤防治专家共识.pdf | 2 | 其中 2 份 hash 相同 | cb03f393-6d45-4927-b3f7-c7a7d2338149, f5a8ecf4-5ff6-4f28-907c-d8800794e185 |
| 咽喉反流性疾病诊断与治疗专家共识.pdf | 2 | 其中 2 份 hash 相同 | 33c8c07c-0064-4b55-9a4b-c542d7c44c1c, 344036e0-e763-440b-bd7f-abd652bb2b11 |
| 抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版).pdf | 2 | 其中 2 份 hash 相同 | 353b285b-d8b6-4f10-87b5-ef88755065ba, 87045b86-2ba0-4017-bb1a-c193ccc14532 |

临时证据：`.codex-out/candidates-before.json`、`candidates-after.json`、`candidate-comparison.json`。候选 SHA-256：

- before: `0de81fb218ca3df3e673bcd08b6c87bc2098a2ccdca1f0d33355aface86c79c8`
- after: `3c512aef793652d23eba87512865cd8e3b9da3ad668d7707e13da69cc03a77ed`

## 迁移支持与 Claude 执行用法

本次只实现能力和给命令，没有对真实 49 篇 extract / precheck / confirm / family / exclude / stage / publish。

只读候选（显式 DSN；TEST_MODE 仅防应用配置加载 .env，不使用 unittest guard）：

```sh
YXDP2_TEST_MODE=1 PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/document_identity_candidates.py \
  --dsn postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review \
  --expected-count 49 --output .codex-out/candidates-claude.json
```

管理员 API 只读预览：`GET /api/v1/library/identity/migration-preview`，使用独立 read-only repeatable-read 连接；返回 file_id / doc_id / revision / formal doc_type / candidate / suspected_duplicates。只读预览不创建草稿。

Claude 先逐篇对照原文和候选；正式写入时应由用户授权迁移后使用管理员 token：

49 篇中 47 篇有 backing file；Case / PPI 两份 seed 没有文件，不能构造 file_id。已提供管理员专用 `GET /POST /api/v1/library/identity/documents/{doc_id}`：复用 extract / edit / precheck / confirm 与 If-Match；有 backing file 的 doc_id 会返回 `USE_LIBRARY_FILE_ID`，必须走原文件 ACL 入口。无文件文档的 `/identity/documents/{doc_id}/version` 只接受 `exclude`，不支持替代。两份 seed 的 doc_id 分别为 `seed-case-platform-reference-kb`、`seed-ppi-prescription-review-reference-kb`。内部资料生产排除仍需用户决定，本次未操作。

1. 对每个 file_id `GET /api/v1/library/files/{file_id}/identity` 读取当时 revision / snapshot。需要新草稿时 `POST` 同路径，`If-Match: revision`，body `{"action":"extract","operation_id":"唯一操作号","reason":"迁移候选"}`。保存返回 revision；若源改变则重新核对。
无 backing file 时，步骤 1 改用上述 document 路径；仍须读取最新 revision 并先生成候选草稿。

2. 汇总只含已经逐篇核对项目的 `.codex-out/precheck-batch.json`。patch 只能是既有身份 / proposed_changes 字段，不能改源快照、章节或来源 anchors。示例中的实际 file_id / revision / operation_id 必须替换：

```json
{
  "reviewer_kind": "claude_delegate",
  "items": [{
    "file_id": "实际文件编号",
    "expected_revision": 1,
    "operation_id": "doccard3-precheck-实际文件编号-源快照哈希",
    "reason": "逐篇对照原文与标题，Claude 代核",
    "patch": {"proposed_changes": {"doc_type": "consensus"}, "publication_year": 2025},
    "uncertainties": ["发行者未核实", "本院在用厂家待药剂科确认"]
  }]
}
```

两份 seed 的 batch item 将 `file_id` 换为 `doc_id`，例如 `"doc_id":"seed-case-platform-reference-kb"`；其余字段相同。每项恰有一个资源标识，接口禁止有文件文档用 doc_id 绕过文件入口。

3. 先 dry run；只有授权后才 execute。token 由登录管理员提供给环境变量 `DOCCARD_ADMIN_TOKEN`，不放进输入 JSON / 仓库 / 命令参数，不读取 .env：

```sh
python3 scripts/document_identity_precheck_batch.py --input .codex-out/precheck-batch.json
# 下条交 Claude 在已获真实迁移授权后执行；本次没有执行：
python3 scripts/document_identity_precheck_batch.py --input .codex-out/precheck-batch.json \
  --base-url http://127.0.0.1:8000/api/v1 --execute
```

等价接口：`POST /api/v1/library/identity/precheck-batch`，Authorization Bearer，以上 JSON；仅管理员，1–49 项、不同文档、稳定锁顺序，整批事务。任一 ACL / revision / source / patch 冲突全批回滚；相同 operation_id 与相同输入可重试。actor 来自认证用户，label 是“Claude 代核”，每项 uncertainties 持久化，返回 `confirmed:0`。无批量 confirm 入口。

4. 用户 / 药剂科逐项看来源、缺口及代核存疑项，再单独 `action=confirm`（最新 If-Match＋理由）。预核对不会改 formal doc_type / confirmed_by。确定重复后逐项用详情操作或 `POST /files/{file_id}/identity-version`：`family` 指定 target_file_id / target_revision；`exclude` 指定 enabled=true。原文不删。替代依次 `stage`、核对确认、刷新双方 revision、`publish`；撤销用新文档 `undo` 指回旧文档。每一步需最新 If-Match / 目标 revision / 独立 operation_id / 理由。

## 验证与 Claude 复验

已完成：真实 PG 13 项版本 / 资格 / 历史 / precheck / 无文件 seed 测试；身份卡与新增管理员接口合计 20 项聚焦测试通过（其中真实 PG 13 项，API 7 项，包含新版链接 ACL）；兼容回归 187 项通过；原文导航 / 锚点 / 版本聚焦 55 项通过（该次版本为 11 项，随后增加跨权限测试）。两份前端 DOM 均退出 0，tsc --noEmit 退出 0，git diff --check 无错误。完整后端最终结果以下补记。

首轮全量 12,653 项出现 48 failures / 25 errors：新增资格边界使旧测试的无 doc_id / 无当前源状态模拟输入失败，新增 FK 导致 reset 清单覆盖失败。已补夹具和字段登记，未放宽生产 fail-closed 检查。中间一轮为补跨权限约束主动中断（KeyboardInterrupt），不作为通过证据。随后完整跑 12,664 项：0 failures / 14 errors（均来自同一旧临时 chat_sessions 夹具缺 document_context_json）。给该真实 PG 夹具补实际列后，相关 35 项全部通过；后续一轮因发现两份无 backing file seed 缺迁移入口主动中断，不作为通过证据。补齐并通过 20 项聚焦测试后，再重建空的独立库进行完整重跑，结果以下补记。已执行的聚焦证据包括真实 PG 的并发、替代、撤销、重索引资格、系列 / 产品 / 索引 / 章节门、batch 原子性、持久历史 scope / ACL / 模型越权阴性、scope 后替代读取拒绝；PG authority 为真；重索引资格测试翻动实际 PG 的 is_searchable 成功位再核默认 resolver，未启动真实 ingest job。PG / Qdrant / 图提供器用受控替身验证接收的 exact scope，不声称调用过真实 Qdrant / 图语义生成服务。

Claude 复验顺序：

1. 只读检查 `git status` / 本段 diff / 方案第 6、7 节及此报告；对照第 2 段 gateway 的宿主 purpose 和 binding，不把 source 资格当 ACL。
2. 新建独立 loopback `*_test` 数据库，设置绝对 PYTHONPATH 与 TEST_PG_DSN，跑下列 suite；不能将 dsn 指到 pharmacy_review。测试 bootstrap 会禁真实配置 / 生成模型，使用 private Redis，阻止真实 Redis / Qdrant 端口和外网。
3. 跑 frontend 两个 DOM 与 tsc；对照 49 篇只读结果和标题 / 年份 provenance，核实相同 sha 与相同标题只是候选证据。真实数据写入授权和批量 precheck 执行是后续动作。
4. 复核所有已通过计数与退出码；结束关闭 test pool 并 drop 自建测试库。可以在 report 外的 `.codex-out` 保存原文核对过程，禁止导出原文件 / 全仓库。

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/claude_doccard3_test \
PYTHONPATH="$PWD/backend" /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.integration.test_document_source_version_pg \
  backend.tests.integration.test_document_identity_pg \
  backend.tests.unit.test_document_identity_stage3 \
  backend.tests.unit.test_document_identity_api -v
# 同样使用独立 TEST_PG_DSN，完整 discover：
# python -m unittest discover -s backend/tests -p 'test_*.py'
cd frontend
./node_modules/.bin/tsx src/components/library/DocumentIdentitySection.dom.test.tsx
./node_modules/.bin/tsx src/components/library/DocumentSourceVersionSection.dom.test.tsx
./node_modules/.bin/tsc --noEmit
```

## Now / Later / Not needed

Now：本段源版次事务、当前资格、持久历史、审核预览 / 代核批写 / 人工逐项操作、抽取修正和比例适当回归。新增 source FK 只登记现有重置 owner，未实施新治理服务。

Later：真实 49 篇写入与最终确认、平台内部生产排除选择、本院厂家、非 canonical / 英文顺序缺口修复、真实临床生成输出 / 药师 Gold 验收；第 2 段合并后的 L7 专用目录接线复验；release 可移植 lineage；复杂部分替代。这些不是本次通过事实。

Not needed：新 doc_type / 新技能 / 新服务 / 新模型 / 新索引、删旧向量或原文、批量添 skill 绑定、跨运行替换旧报告来源。没有修改真实运行或部署设置。

## 最终验收结果

最终空库全量：**12,667 项，12,553 passed / 114 skipped，0 failures / 0 errors，525.978 秒，进程退出 0**。跳过项沿现有测试约束，不将 skipped 计为 passed。最终日志 `.codex-out/backend-all-final4.log`；聚焦 20 项（PG 13 / API 7）日志 `.codex-out/seed-focused.log`；前端两份 DOM 与 tsc 最终退出码均为 0，日志 `dom-final.log`、`version-dom-final.log`、`tsc.log`。最后一次前端修订增加发布前范围篇数预览与对应 DOM 检查，没有改动正在全量测试的后端。

隔离审计 `full-final4-isolation/database-connections.log` 中只有 `doccard3_20261006_test`；`nonlocal-attempts.log` 为空（真实 Redis / Qdrant 端口和外网尝试 0）。全量结束已 drop 本任务独立库并从 pg_database 核实不存在，证据 `.codex-out/testdb-cleanup.json`。真实 pharmacy_review 仅做 49 篇只读候选重跑；没有真实迁移写入、模型生成调用或服务重启。

最终 `git diff --check` 通过；实现文件 SHA-256 与 `.codex-out/implementation-hashes.json` 完全一致，未发现并发漂移。汇总证据 `.codex-out/final-validation.json`。分支 / HEAD 保持实施基线，未 stage、commit、push、merge 或 release。第 2 段仍独立，gateway 的唯一必要交叉接线按上文要求合并核对。

READY
