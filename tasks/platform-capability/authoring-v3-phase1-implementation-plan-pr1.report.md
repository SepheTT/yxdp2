# PR1 feat: persist authoring form drafts 实施报告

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
