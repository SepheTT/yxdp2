# PR1 feat: persist authoring form drafts 实施报告

> 前文为最初 PR1 的历史冻结记录；当前整合版本、验证和提交边界以末尾“与 #805 整合”一节为准。

状态：READY（仅 PR1 实施与离线验证完成；未 commit/push/rebase/发布）。

日期：2026-10-09

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authv3`；分支：`feat/authoring-v3-phase1`；基线 HEAD：`8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`。

## 目标与边界

按已批准计划的 PR1，实现生成前的表单持久化。完成条件：部分正文逐字保存并跨连接恢复；仅本人 CRUD；创建重试不重复插入；并发保存只有一个 revision 获胜；文件引用复用资料库 ACL；空库及已有 schema 的新增迁移幂等；指定离线、全量及 TS 检查通过。

当前原因链已回查：`general_authoring_draft_store.py:AUTHORING_SESSION_TTL_SECONDS` 为 24h，`CapabilityAuthoringShell.tsx:writeSessionId/readSessionId` 只保存 sessionStorage 会话 ID。新表单以 PG 为持久事实，不依赖模型资格或 Redis 会话，不通过延长 TTL 解决。

只实施 PR1。prepare/generate、assembler、检查清单整理、正式 candidate/apply 恢复、表单 UI、试跑、发布和默认入口均留后续 PR。本次不创建业务 skill、version 或新 runtime，不修改模型、预算及证据门。

## owner 与改动

| 文件 | 职责 |
| --- | --- |
| `backend/app/core/database_pg.py` | 声明 `authoring_form_drafts`；`ensure_authoring_form_schema` 独立短事务迁移；从原多表 `metadata.create_all` 排除该表 |
| `backend/app/schemas/authoring_form.py` | 原始七栏、名称、六类 file_id 引用、依据 file_ids；严格请求 schema，禁止客户端内部字段 |
| `backend/app/services/authoring_form_service.py` | PG CRUD、owner、创建幂等、原子 revision CAS、保存时文件引用校验；不调用 authoring session 或模型 |
| `backend/app/api/v1/general_authoring.py` | 增量挂载本人 forms 接口；复用现有 member 权限及主应用 Skill Studio feature gate |
| `frontend/src/lib/api.ts` | TS 输入、summary/detail、分页、state 合同与 5 个 client 方法 |
| `frontend/package.json` | 新增 `test:authoring-forms` 测试命令 |

复用 `library_file_service.py:get_file_or_raise` 的科室 ACL 与 private-source 排除；依据分类复用 `knowledge_reference_policy.py:is_reference_document`。未改共享 ACL、上传、索引或存储 resolver。

## 数据与接口

新增一张表：UUID 主键和请求 ID、服务端 owner、schema_version、非负 revision、form_json JSONB、nullable generation_json JSONB、五态约束、timestamptz；`UNIQUE(owner_user_id,create_request_id)`；`INDEX(owner_user_id,state,updated_at)`。默认 schema_version=`authoring_form_v1`、revision=0、state=`editing`、form_json=`{}`；API 写入规范化完整表单结构。

DDL 只新增表/缺失索引，不更新旧数据，不改旧约束。按 current_schema/name 直接查询 pg_class/pg_namespace：已有对象不执行 DDL、不获取 advisory lock。缺对象时以 250ms lock_timeout、单表独立短事务和缺失后复查处理竞争；不把新增表锁叠进原启动多表事务。未吸收另一分支 `fix/startup-ddl-lock-pileup` 的全局启动修复。

所有路径相对 `/api/v1`，沿用 `ok` envelope：

| 方法 | 路径 | 合同 |
| --- | --- | --- |
| POST | `/general-authoring/forms` | `{create_request_id,form?}`；空/部分表单合法；同 owner/request 返回当前已保存对象，重试 body 不覆盖旧输入 |
| GET | `/general-authoring/forms` | `page>=1,page_size=1..100`；只列本人非 published/archived 对象；按更新时间及 ID 降序；summary 无正文、文件名、物理路径和内部 generation |
| GET | `/general-authoring/forms/{id}` | 本人 detail，含规范化 form；不存在及越权均 404，admin 无他人表单豁免 |
| PUT | `/general-authoring/forms/{id}` | `{expected_revision,form}` 整体替换；原子条件 UPDATE；成功 revision+1/state=editing；保留旧 generation 恢复锚点；冲突 409，客户端必须回读后明确重试 |
| DELETE | `/general-authoring/forms/{id}?expected_revision=n` | CAS 软归档；保留正文、generation 和 library 文件；不物理删除；归档后 PUT 返回 409 |

六种 asset role：`input_sample/output_sample/template/reference/script/readme`。asset `reference` 只是随附文件，不自动变成 KB 绑定；`basis_file_ids` 才需正式资料分类。保存校验文件存在、active 和当前账号可读；索引未 ready、二进制或尚不可挂载不阻保存。未知/越权/归档/删除/病历私有来源返回 422。生成前的完整 bytes、路径、README 冲突及 live readiness 复查由 PR2 实施。

名称缺省“未命名能力”，七栏全可空，不 trim、不归一化换行；请求拒绝 null、非字符串和内部字段。保存合同限制名称 200 字符、每栏 262144 字符、原文合计 1MiB UTF-8、32 个 assets、100 个依据 ID；非法 Unicode/U+0000、超限或重复引用返回 422，不截断。这里是保存输入的容量上限；bundle 的每文件 bytes/目录配额留 PR2 校验。

`generation_json` 不接受客户端写入，也不向本 PR 的读接口投影。编辑保留锚点、revision 变化；PR2 必须按 source_revision 区分旧 apply 与新输入。generated/applied/published 仅预留存储态，本 PR 没有生成、发布资格或发布操作。

## 验证

最终 PR1 定向测试：33 项（13 输入/引用单测 + 20 PG/API 用例），0 失败、0 错误、0 跳过，15.508s。最终平台离线验收：1497 项、0 失败、0 错误、0 跳过，684.496s，exit 0；本次是并发迁移修正后的完整重跑。最终 test-all：后端 13833 项、0 失败、0 错误、114 项既有条件跳过，811.605s；HMAC proxy 3 项全过，0.16s；完整脚本 exit 0。

| 检查 | 当前证据 |
| --- | --- |
| `scripts/acceptance/run_platform_acceptance.sh` | 1497 项，0 失败/错误/跳过，exit 0 |
| `scripts/test-all.sh` | 后端 13833 项（13719 通过、114 跳过），0 失败/错误；proxy 3 项全过；exit 0 |
| `npm run test:authoring-forms` | 5 项通过、0 跳过 |
| `npm run test:capability-center` | exit 0；含 route-ledger 和 execution-view/DOM 回归 |
| `npm run test:entry-shell-guard` | exit 0 |
| `node node_modules/typescript/bin/tsc --noEmit --incremental false` | exit 0，无诊断 |
| 实际独立空库 | 新库初始 public 0 表；仅新增草稿表/索引；第二次检查 0 DDL/0 advisory lock |
| 已有完整 schema | 私有 schema 重构缺表状态后补建；users 数量不变；类型/默认值/约束/索引验证通过 |

并发迁移根因与修正：最终定向复测新增竞争验证时，旧 `to_regclass` 复查偶发 NULL，随后 CREATE 报 DuplicateTable。专门双连接探针复现：第一连接提交后，第二连接取得相同 advisory xact lock，`to_regclass` 仍 NULL，而同一连接直接 pg_class 查询得到新表 OID（见 `/tmp/authoring-pr1-regclass-probe.log`）。因此以 schema/name 直接目录查询替代这个新增 helper 内的 regclass 查询，保持缺失才锁、锁后重查。最终 33 项定向用例通过，含并发迁移、缺索引修复及持排他锁的重复检查；不是删除竞争测试换取通过。首轮全量脚本在该修正前启动，出现该旧迁移竞争错误；运行期间源码行号变化还使四个 inspect.getsource 检查定位到新插入的 nested helper，不能作为最终结果。新进程对这四项原断言定向复测均通过（4 项、0 失败/错误/跳过，未改它们的测试文件）。最终冻结文件/新测试库的完整 test-all 已通过，这四项原断言和迁移竞争用例均通过；helper 同时由定向、空库和零跳过的完整离线验收验证。

所有 Python 测试使用测试 harness，模型 mock、测试 storage 与私有测试 Redis；不读取私有文档 fixture。新增两个 Python 模块已加入 `offline_manifest.json` 默认组。

PR1 清单：空/部分表单、七栏 CRLF/空行/代码块保真、六角色、host 字段拒绝、UTF-8/容量/U+0000、重复引用；owner/admin/viewer；跨连接恢复；POST 重试与并发创建唯一性；PUT 冲突、重试与并发单一获胜；失败保存保态；软归档与文件保留；索引未 ready 正式依据、binary asset；active/未知/私有来源/科室 ACL/ACL 漂移；仅本人分页无正文；输入变化保留 host 锚点；无业务 skill/version 写入；空 schema/已有完整 schema/实际空库、列类型默认值约束、缺索引补建、并发迁移、重复迁移零 DDL（含另一连接持表排他锁）。

TS 测试覆盖传输原文与 role、请求类型、分页/无缓存恢复、revision、409/422 保留调用方输入且不自动重试、DELETE CAS 与不删 library。

全量 114 项跳过来自现有套件条件，未改 skip、删测试或开启真实环境门：61 项 PG opt-in/专用测试库条件，37 项仓库外真实资料/历史证据，12 项已退役合同，2 项宿主 ps 元数据不可用，1 项真实沙箱镜像，1 项 Node projector 编译条件。它们不计为已验证成功；新增 PR1 及默认离线验收均 0 跳过。

实际执行命令（工作区根目录；当时临时依赖软链存在，现已清理）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_v3_pr1_20261009_test \
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
TEST_ISOLATION_REPORT_DIR=/tmp/authoring-pr1-acceptance-final-isolation \
bash scripts/acceptance/run_platform_acceptance.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_v3_pr1_all_final_20261009_test \
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
TEST_ISOLATION_REPORT_DIR=/tmp/authoring-pr1-all-final-isolation \
bash scripts/test-all.sh
```

frontend 中执行 `npm run test:authoring-forms`、`npm run test:capability-center`（含 route-ledger）、`npm run test:entry-shell-guard`、`node node_modules/typescript/bin/tsc --noEmit --incremental false`。

不涉及新 UI：浏览器走查 N/A。没有真实生成/试跑/发布；那些是后续 PR 的验收，不能把本次 TestClient/PG 成功当成全链成功。

## 计划外改动

仅修复 `frontend/src/lib/product-capabilities.test.ts` 两处基线过时断言：现有 registry 已登记 `/vocabulary`，`showInManagementDirectory=true` 且 managementGroup=`knowledge_admin`，测试原来漏列 route/group。指定 `test:capability-center` 先实际失败于这两处；修正明确期望，不删除测试、不放松验证，不改 registry、路由或权限。必要性：使用户指定前端回归能执行完整套件；推迟则 PR1 新增测试通过但指定回归失败。

DELETE 软归档是计划 PR1 CRUD/archived 状态的接口细化；独立 request schema 模块是既有 `general_authoring.py` API 的增量，不是另一条创作链。U+0000 的 422 属保存编码校验，已用先失败用例确认缺口。

## 禁止项、清理与回退

5 个本轮独立测试库名均已删除并通过 pg_database 回查确认不存在：

- `authoring_v3_pr1_20261009_test`
- `authoring_v3_pr1_empty_20261009_test`（早期 test harness 自动初始化过的库，不作为实际空库证明）
- `authoring_v3_pr1_fresh_20261009_test`（实际初始零表验证；并发修正后删除重建再验证）
- `authoring_v3_pr1_all_20261009_test`（首轮全量）
- `authoring_v3_pr1_all_final_20261009_test`（最终冻结全量）

DSN 全为 `postgresql://postgres:postgres@127.0.0.1:5432/<本轮库名>`。最终 isolation/database-connections.log 中，离线验收仅有 `authoring_v3_pr1_20261009_test`，全量仅有 `authoring_v3_pr1_all_final_20261009_test`。maintenance `postgres` 连接仅用于本轮库的创建/删除及目录回查。

本轮创建的 `backend/.venv`、`frontend/node_modules`、`agent-runtime/node_modules` 三个依赖软链已按目标路径校验后 unlink；未删除主仓依赖目录。清理证据：`/tmp/authoring-pr1-cleanup.log`。

最终 HEAD 仍为 `8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`，index 空，无 commit/push。检测到共享 `origin/main` 引用已在本轮期间更新为 `8bb2f9a5ae436d8bf7b52c1adb8f687017cbc979`；未 rebase、未吸收该引用的新改动，本报告测试对象仍是原约定基线加 PR1 工作区改动。后续集成应重新核对最新 main，尤其另一分支启动 DDL 修复；本报告不宣称已完成该集成。原有未跟踪计划和 `.codex-out/` 保留；最终 11 个生产/测试/manifest hash 与冻结值完全一致，`git diff --check` 通过。

未写 `pharmacy_review`；未重启服务、调用真实模型、SSH、commit/push；未改模型、预算、证据门；未使用被禁模型或相关服务。

回退只撤应用接口/代码，保留新增 PG 表和用户原文；不 DROP/清空生产表，不删除 library 文件。原入口保持原样。本 PR READY 只表示 PR1 的实施及离线验收就绪，后续 PR 不因此获额外实施授权。

## 文件校验

冻结的生产/测试/manifest SHA-256（不含本报告及原有计划；交付前再次比对）：

| 文件 | SHA-256 |
| --- | --- |
| `backend/app/core/database_pg.py` | `095013079db6e1f93d6c3620ce479d7131b26e506e5882d8427dec61c3701c87` |
| `backend/app/schemas/authoring_form.py` | `76ed602631e3a962eb13678732f511eee22d474862d101a7ec20919f17a3b998` |
| `backend/app/services/authoring_form_service.py` | `4c0bc73edabcce23322953a009fe0df9f8a5769ebda5ca12d352fc75297a025f` |
| `backend/app/api/v1/general_authoring.py` | `77031e995683d00aa13914c5b04166229008c2b464beba1e752046a069b31fdf` |
| `frontend/src/lib/api.ts` | `e9ebbb6f390f3421f1da0a80c6eec68c885d18491c103965262542256eae39a4` |
| `frontend/package.json` | `98066e47f3faf25f2c727ffbf78dd4a836a8c1c592621963dfdc72a9d23ddb71` |
| `backend/tests/unit/test_authoring_form_service.py` | `048cf0649744450c6198ffd204d15f70f406b53c5f41b1015041b43d5b62faaf` |
| `backend/tests/unit/test_authoring_form_pg.py` | `9151adc6531e67c04d0d42b1ab9e7efa64d7a856f584de5a70099f4867cced56` |
| `frontend/src/lib/authoring-form-api.test.ts` | `b5fd4d91deea030155457a5f25ec89ae3b632992cb9cd6f87c0a68e8848b0bf8` |
| `frontend/src/lib/product-capabilities.test.ts` | `1bc170ad3df7072031c05ce4c0b8fdbd251f163359c189afd8c2c671de79324b` |
| `scripts/acceptance/offline_manifest.json` | `9b490008e372adafe555de27e1f96c92299d5c9500f422058ce5cefa16b6031e` |

## 执行证据

本机临时日志（不含私有资料 fixture；未提交 Git）：

| 日志 | SHA-256 |
| --- | --- |
| [targeted-final](/tmp/authoring-pr1-targeted-final.log) | `b7d4554bce226a35a6c24a3f290b7925bdd585a7fc56f02772d36dbe62fe53e8` |
| [source-final](/tmp/authoring-pr1-source-final.log) | `7c93ef53e96dc385962c6447d6ce69b445c7395b574017c71abe795940fb9da1` |
| [acceptance-final](/tmp/authoring-pr1-acceptance-final.log) | `0bb2ce0fe0f53b2401d7aafb724e0a01c8b89041405edb96150dfa726fc3e241` |
| [all-final](/tmp/authoring-pr1-all-final.log) | `073a947cc5c35b6fc9d060bb5fe078e9777b599d1967e91213f5994bf755b8dc` |
| [empty-ddl](/tmp/authoring-pr1-empty-ddl.log) | `e9c7a52f245845a7db3934348a8d254fec52b9701e4d89e75fa2e19ea23f1d3a` |
| [regclass-probe](/tmp/authoring-pr1-regclass-probe.log) | `a395c8be3a4fbee0b68973578fc7a018cc46595fbdc11403452c3ff3af38c1f5` |
| [capability](/tmp/authoring-pr1-capability.log) | `7aa7431417722bdbccfb74049dcd6a8f81ec62a4a8c2994150fa5dac6633fcfc` |
| [entry](/tmp/authoring-pr1-entry.log) | `801bfa8c1d681434a5d8526435503becb2620e73a3be5e950e97b361825958b7` |
| [tsc](/tmp/authoring-pr1-tsc.log) | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| [cleanup](/tmp/authoring-pr1-cleanup.log) | `d7ec964407fe5080007f8f1993193c7716189033c3433d162c6ef9986d858dba` |

## 与 #805 整合

状态：READY（本轮 fetch 快照的整合与验证）。日期：2026-10-09。

整合前 HEAD：`1856c9bdfd62d95d9766b33c8f205b1397e23626`；执行 `git fetch origin && git merge origin/main` 时取得并合入的 main：`b4c834ad6c33a75623a113c12c01cc5eeceaa4e6`。冲突仅在 `database_pg.py` 和 `offline_manifest.json`；前端 API/package 自动合并后验证通过。测试期间共享 `origin/main` 又前进到 `5f9bf7ddab4f97f3d28839fd2ad8881d06ee4253`（#809 AI 批注 PR1），没有工作区源码漂移。本节证据只覆盖本轮最初 fetch 的 b4c834ad6，不覆盖后来新增的 #809；已告知用户并提供追加整合/重跑选项，默认以已验证快照收尾。

### 改动与原因

旧 PR1 的 `ensure_authoring_form_schema` 使用独立 advisory xact lock ID `2026100901`，且在统一启动 owner 之前执行；即使它自身是短事务，也不受 #805 同一 owner 串行化。已删除整个 helper、启动前调用和 metadata 排除逻辑。

草稿表声明直接进入 #805 的 `metadata.create_all(raw)`：先在同一会话取得 advisory lock `2026040501`，SQLAlchemy checkfirst 查目录；新表、索引逐语句 autocommit，随后恢复 READ COMMITTED。由于 create_all 不补建已存在表的缺失索引，增加一条 `_execute_additive_migration` 的 CREATE INDEX IF NOT EXISTS，复用既有目录判断、`_StartupMigrationConnection` 的逐语句提交和统一 owner。必要迁移的 `55P03`/`40P01` 使用原 `SCHEMA_MIGRATION_DEFERRED` 契约并停止本轮后续依赖语句，下一次启动重试；不再引入独立 owner、重试或长事务。

与 main 的 AST 比对确认 `_startup_schema_connection`、`_StartupMigrationConnection`、`_defer_schema_lock_conflicts`、`_schema_object_exists`、`_startup_ddl_satisfied`、`_ensure_schema_ddl` 均完全相同。#805 的锁、250ms timeout、目录判断、事务、非锁错误和恢复语义未修改；机制能覆盖全部 PR1 必要点，无需例外 helper。

PR1 迁移回归改走真实 `init_pg_tables`。已有结构现在也获取统一会话级 owner，所以原“零 advisory lock”断言改为两次启动各使用一个统一 owner、无 xact owner；重复启动的零 DDL 统计明确限定草稿表及其索引。没有要求或宣称整个历史启动器所有 SQL 均为零 DDL：main 中带 schema 的 retrieval_chunks CREATE TABLE IF NOT EXISTS 仍保留原行为，未扩展修复范围。旧测试用 `fixture` 充当时间值，在完整启动回填的 timestamptz cast 中实际失败，已将这几个 fixture 时间改成合法 ISO 时间，未改业务代码或删除断言。

### 最终验证

所有检查均对冻结生产源码重新执行，未沿用原 PR1 的结果。

| 检查 | 结果 |
| --- | --- |
| PR1 全部定向 + #805 锁链 | 53 项 = PR1 35 + #805 18；0 失败、0 错误、0 跳过；10.761s；exit 0 |
| 实际全新空库 | public 初始 0 表；完整启动后 177 表，含草稿表/索引；重复启动草稿 DDL=0；另一连接持草稿排他锁也通过；同一 owner 持有期间，新表锁已提交释放 |
| 空 schema、已有 schema、并发迁移、缺索引 | 真实统一启动入口通过；已有 users 数量不变，表字段/默认值/约束验证通过；并发 owner 忙按 #805 延后 |
| 草稿缺索引 + 另一连接排他锁 | 日志含 SCHEMA_MIGRATION_DEFERRED、250ms 和索引名；后续 `_ensure_terminology_storage` 未执行；释放锁后下一次启动补齐，随后重复草稿 DDL=0 |
| 统一 owner 忙 + 草稿缺表 | 延后并返回，草稿表未提前创建；释放 owner 后启动建表成功 |
| `scripts/acceptance/run_platform_acceptance.sh` | 1571 项；0 失败、0 错误、0 跳过；369.299s；exit 0 |
| `scripts/test-all.sh` | 后端 13894 项，13780 通过、114 条件跳过；0 失败、0 错误；1045.966s；proxy 3 项全过，0.13s；脚本 exit 0 |
| `npm run test:authoring-forms` | 5 项通过、0 跳过；exit 0 |
| `npm run test:capability-center` | exit 0，含 route-ledger 与 execution-view/DOM 回归 |
| `npm run test:entry-shell-guard` | exit 0 |
| `WorkflowV2CallContract.dom.test.tsx` | 5 checks passed；exit 0 |
| `tsc --noEmit --incremental false` | exit 0，无诊断 |
| `git diff --check`、代码/JSON 冲突标记扫描 | 通过，未发现标记 |
| offline_manifest JSON 与两侧条目 | JSON 解析通过；逐组验证 HEAD 与 fetch main 的所有模块均保留，包含草稿与 #805 两组 |

全量 114 条件跳过未改动 skip，且不计作通过；PR1、#805 定向及平台离线验收均零跳过。

实际执行的完整门禁（独立库；两个进程分别使用独立 pycache、storage 与私有 Redis）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authv3_merge_acceptance_20261009_test \
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
TEST_ISOLATION_REPORT_DIR=/tmp/authv3-merge-acceptance-isolation \
PYTHONPYCACHEPREFIX=/tmp/authv3-merge-acceptance-pycache \
bash scripts/acceptance/run_platform_acceptance.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authv3_merge_all_20261009_test \
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
TEST_ISOLATION_REPORT_DIR=/tmp/authv3-merge-all-isolation \
PYTHONPYCACHEPREFIX=/tmp/authv3-merge-all-pycache \
bash scripts/test-all.sh
```

定向命令：`python -m unittest tests.unit.test_authoring_form_service tests.unit.test_authoring_form_pg tests.unit.test_startup_ddl_lock_pileup tests.integration.test_startup_ddl_lock -v`，显式使用 `authv3_merge_target_20261009_test`，YXDP2_TEST_MODE=1/LLM_MOCK_MODE=true。实际空库探针：[脚本](/tmp/authv3-merge-empty-probe.py)、[日志](/tmp/authv3-merge-empty.log)。

### 清理、提交与边界

四个本轮独立库均已删除，并从 pg_database 确认不存在：`authv3_merge_target_20261009_test`、`authv3_merge_empty_20261009_test`、`authv3_merge_acceptance_20261009_test`、`authv3_merge_all_20261009_test`。DSN 均带 `postgres:postgres`。postgres maintenance 连接只用于本轮库的创建/删除和目录回查。

隔离连接日志：定向只连接 target 库；空库探针只连接 target/empty 两库；平台验收只连接 acceptance 库；全量只连接 all 库。四组 nonlocal-attempts.log 均为空。未连接/写入 pharmacy_review；未重启应用服务、调用真实模型、SSH 或 push；未改模型、预算、证据门。

临时 backend/.venv、frontend/node_modules、agent-runtime/node_modules 均先核对软链目标再 unlink，主仓三个依赖目录仍在；原有 `.codex-out/` 保留。清理证据：[cleanup](/tmp/authv3-merge-cleanup.log)。只暂存本次合并文件与本节报告；本地合并提交使用指定消息 `merge origin/main; integrate form drafts DDL into unified startup migration`，最终提交 hash 与双 parent 以 Git 和交付消息为准，不 push。

当前生产/测试/manifest 冻结 hash（门禁开始和收尾一致；前文的 PR1 原始 hash 仅作历史记录）：

| 文件 | SHA-256 |
| --- | --- |
| `backend/app/core/database_pg.py` | `33753fc5c964d5932803fb707ec409b0ba65971a2e69abf7e70398f29376ab9e` |
| `backend/tests/unit/test_authoring_form_pg.py` | `33e9222a734b4934b490ee88f51ec8fe74134ae87a9f0005b7077c6d60140301` |
| `scripts/acceptance/offline_manifest.json` | `bf1be4021f4dd0af062651d833b1b854290394c4d64efadfc00c481d20436257` |
| `frontend/src/lib/api.ts` | `94aa2c9247a602346fc5c522840e70f22ccca8a13aa7fdea839dd7b538400272` |
| `frontend/package.json` | `cd7c551b93211a7e2a9d7ef1a967bc583b53f5c568c693142eb2f2a8d9b71c50` |

本机最终证据（不提交原始日志）：

| 日志 | SHA-256 |
| --- | --- |
| [target-final](/tmp/authv3-merge-target-final.log) | `53ca00c6a9841669b3dff8002a4a759d6a8ae883f71056b1b870272da23aeaab` |
| [empty](/tmp/authv3-merge-empty.log) | `8f117516e068b3795bf34962b19715b8bbcfa20de357df1dbd799c86e4b4e3f1` |
| [acceptance](/tmp/authv3-merge-acceptance.log) | `885987ff21b9658d7215040427f7976d744f6176aa6ac2d6fed105e9aa2de8f0` |
| [all](/tmp/authv3-merge-all.log) | `7c1e7edc7b08018c2f823e9f5b91d29cb7657e3afc2702ab85479481a46c4d10` |
| [frontend-forms](/tmp/authv3-merge-frontend-forms.log) | `3ebdcd37a07f3de8a7ab97d64e0d5ea1f4447065b12785c06c05b46bfb9be2be` |
| [frontend-capability](/tmp/authv3-merge-frontend-capability.log) | `7aa7431417722bdbccfb74049dcd6a8f81ec62a4a8c2994150fa5dac6633fcfc` |
| [frontend-entry](/tmp/authv3-merge-frontend-entry.log) | `801bfa8c1d681434a5d8526435503becb2620e73a3be5e950e97b361825958b7` |
| [frontend-workflow](/tmp/authv3-merge-frontend-workflow.log) | `bbb25ebeec78add32761006f0ab5a973755e02cacdbc4148e872d3ee5802b6e9` |
| [tsc](/tmp/authv3-merge-tsc.log) | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| [cleanup](/tmp/authv3-merge-cleanup.log) | `71f9f64f9dffeb9aee4bdd7745235d0945dbad91b7676c67381a5280c4cddae5` |
