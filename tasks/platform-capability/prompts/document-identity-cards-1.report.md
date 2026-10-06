# 文档身份卡第 1 段实施报告

日期：2026-10-06。worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-doccard1`；分支：`feat/document-identity-cards-1`；开始实施时的分支基线与本地 `origin/main`：`551013f3634c9b34285909732d5ab1723ab4ab05`。

## 冻结目标与范围

目标：普通 KB 文档有可追溯候选、预核对与最终确认；说明书候选保留精确产品限定及同一 active parse/projection 的原文章节锚点；管理员在现有 Library 详情操作。

完成条件：加法迁移不改旧行既有字段；预核对不成为最终确认；最终确认受源快照、revision 和身份权限约束；本院设置有管理员依据与独立 settings revision；候选命令只读；单测、真实 PG、DOM、tsc 与独立库全量后端验证完成。

只实施 Now-1/2/3。L7 消费、同药其他剂型回退删除、原文版本替代发布与默认检索过滤、49 篇实际审核确认仍属第 2/3 段。未修改模型、runtime 证据门、ACL、原文、绑定或已有检索资格。方案全文已复制到 `tasks/platform-capability/document-identity-cards-plan.md`，增加三项已确认决定与本段边界；原始调研数字保持历史证据身份。

## 交付行为

- `kb_documents` 增加确认 JSON、草稿 JSON、revision/state、确认操作者/时间、family/source-version/replaced-by 字段；新增一个 `kb_document_identity_events` 表。迁移只做 DDL，无既有文档 UPDATE；新字段默认 pending / 0 / current。NULL family 在服务视图中取本 doc_id，表示独立系列，不推断新旧关系。
- 既有 `doc_type/version_label/effective_date` 仍为正式值 owner。草稿中的 proposed_changes 只在确认事务落到正式列；确认 JSON 不存第二份正式字段，API 视图从正式列组合展示。编辑不会提前纠正分类或日期。
- `GET/POST /api/v1/library/files/{file_id}/identity`：读复用 Library 文件 ACL，写要求 admin；`If-Match` 必填，缺少 428，revision/source/操作冲突 409。操作者来自认证依赖，客户端不能传 actor；确认事务锁文档及原文件 hash 行，操作事件与状态原子提交。
- 支持 extract、edit、precheck、confirm、preference；已确认卡可以创建修订草稿，旧确认值保留。预核对独立保存操作者、存疑项、时间与类型，Claude 类型可见为 **Claude 代核**；最终确认另存操作者与时间，预核对历史不会冒充药剂科确认。人工改值更新该字段的核对依据并使旧预核对失效。
- 抽取复用 `label_sections.assemble/split_sections`、既有药名目录/别名与确定性 NER（关闭可选 spaCy），不调用生成模型。保留药品原名/盐型/成分、剂型、规格、厂家、持有人、批准文号、修订日期；日期只按明确原文标记，unknown 不从上传日期补。多规格仍为一份原文，歧义留空并提示。
- 每片锚点固定 doc/parse/projection/source-unit/chunk/page/原片段字符区间及 evidence hash，卡片不复制章节正文。跨页逐片保存；缺儿童章不会把英文人群总章改名为儿童章。坏 hash、缺定位、窗口不连续均不能 ready。
- 在已有 canonical activation / rollback worker 路径生成候选；失败在 savepoint 内隔离并可从详情重试，不回滚原文 activation。以 `(doc_id,source_snapshot,extractor_version)` 去重；回滚重访旧快照复用旧候选、另记恢复事件。源变后旧确认卡保留，但显示待复核，旧位置跳转/确认禁用。
- Library 详情新增“文档身份”折叠区：字段、人工依据/原页跳转、章清单、核对记录、预核对/最终确认、本院在用厂家。服务端“待核对”筛选含 pending、needs_review、源漂移；说明书视图含正式 drug_label 与草稿建议 drug_label，不只过滤当前页。上传入口接受说明书，未新增导航。
- 本院设置复用 `system_settings.drug_label_preferences_v1`，记录本院标识、产品限定、首选文档/系列、card hash/revision/source snapshot、管理员依据。完整通用名/剂型/规格/厂家缺失时不允许设置。设置使用独立 revision；卡片只返回自己的首选条目，不泄露其他文档产品。

## 验证

已通过：身份卡聚焦后端 **19 项**（含真实 PG）；现有启动/重置/读取边界/病历保护回归 **46 项**；新增身份卡 DOM（预核对、确认、修订草稿、首选设置、源漂移、viewer、两项服务端筛选）；UploadDialog DOM；`npm run test:library-document-knowledge` 的 12 个既有脚本；`tsc --noEmit`；`git diff --check`。

最终全量（源码固定后的独立空库验收）：**12,581 项，12,467 通过，114 skipped，0 failures，0 errors，559.399 秒，退出码 0**。跳过项按原测试定义/可选环境条件，不当作已执行通过。日志 `.codex-out/accept-full-backend.log`；隔离连接日志仅含 `yxdp2_doccard1_accept_20261006_test`，外网尝试日志为空。

全部四个由本任务自建的测试库已 drop；删除前均无活动连接，删除后查询 `pg_database` 返回零条。证明 `.codex-out/test-database-cleanup.json`。最终检查 `git diff --check` 通过，24 个任务源码/方案文件与报告构成 25 文件白名单；最终全量期间实现源码没有漂移（方案仅补“开始时 origin/main 相同”的历史措辞）。

首轮全量 12,575 项出现 9 failures / 2 errors，根因是新增 schema 未登记两项 reset FK、新抽取 owner 未登记到精确读取边界，以及 migration 没经过已有启动 DDL catalog guard。现已补两项声明、为 exact-pair 抽取登记强制身份词与禁 ranked-query 回归，并把新 DDL 接到 `_StartupMigrationConnection`；相关 46 项已回归通过。两项新增 FK 的 support 目录条目及离线编译输入也同步登记，只增 2 项、不改原条目或执行路由；目录覆盖/精确编译产物 13 项通过。没有放宽未知依赖 fail-closed 或用户检索边界。旧的中间全量结果不作为最终验收。

DOM 不证明真实浏览器核对；候选生成不证明 49 篇已确认。

已执行的聚焦验证覆盖：加法迁移原值不变/重复 DDL、两 PG 连接竞争同一 revision、源漂移、幂等/操作绑定、回滚候选复用、预核对与最终确认不同操作者、缺产品字段、settings CAS 与隔离、正式字段唯一 owner、已确认卡创建修订草稿、只读候选 CLI、权限与 If-Match、服务端筛选/分页，及胶囊/注射用原名、粘连标题、跨页、坏 hash、缺章与英文人群章。

测试使用独立本地 `*_test` 库，无生产库复制、无生产库写入。临时脚本、日志与缓存均在 `.codex-out`。测试框架自建私有 Redis 与临时存储，标准安全模式下临时存储使用 `/private/tmp`，避免把上传存储放在 Git 工作树。测试 bootstrap 忽略 `.env`、禁用真实模型、阻断外网及应用 Redis/Qdrant 端口；连接与网络拒绝日志见 `.codex-out/*-isolation/`。测试库已全部 drop，并检查不存在。

复现命令（先创建独立库；结束关闭测试连接并 drop 自建库）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_doccard1_accept_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/accept-isolation" \
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py'

cd frontend
./node_modules/.bin/tsx src/components/library/DocumentIdentitySection.dom.test.tsx
./node_modules/.bin/tsx src/components/library/UploadDialog.dom.test.tsx
npm run test:library-document-knowledge
./node_modules/.bin/tsc --noEmit
```

## 对 49 篇只读生成候选的命令

```bash
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
scripts/document_identity_candidates.py \
  --dsn 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review' \
  --expected-count 49 \
  --output .codex-out/document-identity-candidates-49.json
```

命令采用 repeatable-read / READ ONLY，显式 DSN，不加载 settings、不读取 `.env`；库存不是 49 时中止，须先核对分母。只输出身份候选/锚点及空值提示，不输出章节正文，不落库、不改分类、不自动确认。本段没有对真实 49 篇执行此命令或任何迁移确认；真实 PG 测试对自建 1 篇夹具执行了 CLI 并验证行及事件数不变。

## Claude 浏览器复验交接

本段未执行 Claude 或真实浏览器复验。后续先核实运行服务确实加载本 worktree 代码及加法 schema；不能把当前主工作树服务当实施版本。浏览器只选专用测试文档，勿把 49 篇预核对/最终确认混入此复验。

1. 用管理员打开 `/library`，选择一份说明书测试文档；“文档身份”应折叠，打开显示待核对、系统候选与空字段。另打开普通文档，核对通用字段。
2. 在“待核对”筛选＋说明书类型下切换分页，核对总数来自服务端；候选说明书原分类为 paper 时仍可出现，正式类别在确认前不变。
3. 从字段依据与跨页章节点击原页，人工核对字面片段、页码、厂家/剂型/规格；缺章/不可定位不得显示为可定位。
4. 输入原文依据与存疑项，选 **Claude 代核**，点“预核对”。页面应显示 Claude 代核、登录操作者与存疑项，最终确认仍为空；记录这一步不等于最终确认。
5. 换另一药剂科管理员最终确认测试卡。检查最终确认者/时间与预核对操作者均保留；未知字段保留缺口，不伪装补齐。点击“修订身份草稿”，核对旧卡保留、编辑不提前改变正式列。
6. 完整产品卡输入本院标识/依据后设“本院在用厂家”，刷新仍显示；缺厂家/剂型/规格卡应拒绝设置。用两个页面旧 settings revision 做冲突复验，旧写请求应 409。
7. 双窗口同一 card revision：一窗口保存后，另一窗口保存/确认应 409，不能覆盖。重解析切换快照后旧卡应待复核、旧锚点不可跳转、旧草稿不可确认；生成新候选后重新核对。
8. member/viewer 登录：可读文档显示卡与原页，但没有预核对、确认、厂家设置按钮；直接 POST 应 403。私有文档不可访问，卡片不得展示其他私有文档的本院产品。

保存截图、HTTP 冲突结果及测试文档 ID；报告“浏览器复验通过”的依据须为这些实际观察。此步骤不验收第 2 段 L7 精确产品选择或第 3 段版本过滤。

## Git 基线变化

任务期间本地 `origin/main` 前进到 `a929a4708e37e4c5cfef1f884d64accacbabf25d`（#687/#688 等批量用药检查工作）；本分支 HEAD 保持 `551013f3634c9b34285909732d5ab1723ab4ab05`，本任务改动文件与新增主线改动文件无直接交集。未 fetch / rebase / merge，验收针对指定 worktree 的固定基线＋本段改动，不声称已集成后续主线。代码、方案、报告尚未 git commit；本文列明提交白名单。

## 提交范围

仅下列 25 个文件；排除 `.codex-out`、依赖目录、测试库、运行文件。当前任务未 push、merge、release 或部署。

```text
backend/app/api/v1/library.py
backend/app/core/database_pg.py
backend/app/retrieval/linearrag/medical_ner.py
backend/app/schemas/kb.py
backend/app/schemas/document_identity.py
backend/app/services/canonical_ingest_service.py
backend/app/services/library_file_service.py
backend/app/services/document_rag_reset_service.py
backend/app/services/runtime_capability_catalog_policy.json
backend/app/services/document_identity_extractor.py
backend/app/services/document_identity_service.py
backend/tests/integration/test_document_identity_pg.py
backend/tests/unit/test_document_identity_api.py
backend/tests/unit/test_document_identity_extractor.py
backend/tests/unit/test_document_retrieval_boundary.py
frontend/src/components/library/FileDetailPanel.tsx
frontend/src/components/library/FileTable.tsx
frontend/src/components/library/UploadDialog.tsx
frontend/src/components/library/DocumentIdentitySection.tsx
frontend/src/components/library/DocumentIdentitySection.dom.test.tsx
frontend/src/lib/api.ts
scripts/document_identity_candidates.py
scripts/build_runtime_capability_catalog_policy.py
tasks/platform-capability/document-identity-cards-plan.md
tasks/platform-capability/prompts/document-identity-cards-1.report.md
```

READY
