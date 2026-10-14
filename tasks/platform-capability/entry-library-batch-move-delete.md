# 资料库：批量移动 / 批量删除（入口缺口 e）

状态：**PARTIAL**。入口及配套测试已完成；PG 专项、全部后端引用回归、平台零跳过验收被沙箱测试环境阻塞，不能视为发布就绪。

## 目标与边界

目标：在原有文件多选栏完成同范围移动和单文件语义的批量删除，部分失败可继续，确认与结果可逐文件复核，结束后刷新文件列表和目录计数。

完成条件：入口可操作；确认前有后端删除检查；权限与实际写接口一致；失败项保留选择；所要求的 PG、DOM、tsc、引用回归和平台零跳过验收获得实际通过证据。目前尚未满足最后一项。

工作区 `yxdp2-wt-libbatch`，分支 `feat/entry-libbatch`，起点 `160940d8934c300dae5cb1bae6bcc354d6c770da`。未做 Git 写操作，未改主仓；原有 `.codex-out/` 保留。没有模型调用、服务重启、SSH、提交、推送或合并。

## 现状核查

- `FileTable.tsx` 已有跨页多选、100 个上限、批量改资料类型；原多选资格依赖 `doc_id`，无法管理普通附件。
- 移动已有 `patchLibraryFile` → `PATCH /library/files/{file_id}` → `patch_library_file`。后端检查文件可见性、文件写权限、目标目录存在性、范围一致性及目录写权限；`folder_id=null` 表示根目录。管理员拥有全局文件与目录写权限；成员受所有者限制。
- 删除已有 `deleteLibraryFile` → `DELETE /library/files/{file_id}` → `soft_delete_file`。实际为文件记录软删除，默认列表不再展示；已删除文件不能重复删除。接口要求 member（包含 admin），viewer 不能写。
- 文件写权限并不要求 `visibility_scope=user`：共享文件的普通所有者也可移动/删除；`system` 文件、`default/legacy_default` 所有者文件仅管理员可写。资料类型修改另有更严格的准入，不能拿它作为移动/删除的权限判定。
- 系统知识库写入口沿用现有 feature gate。目录来源仍为 `listLibraryFolders`，采用与原目录树相同的 `user` / `system_kb` 请求范围。
- 删除链路没有“被已发布能力引用/绑定 KB 就拦截”的规则。现有单文件确认文案与 `test_library_lifecycle_document_knowledge_isolation` 明确约定：资料库生命周期不级联停用已有文档知识。对话附件 `chat_upload` 则另有清理临时文档及检索内容的既有路径。

因果链：现有写语义已经齐全 → 多选栏缺少调用入口，且选择资格混用了资料类型编辑权限 → 补入口、拆开选择资格、复用逐文件写 API；删除确认所需的准确可操作数量没有只读接口 → 提取实际删除检查并提供只读 preflight。

## 实现

- 新增 `BatchFileActions.tsx`，在同一选择栏显示“移动到目录”“删除”。复用现有 `Button`、`AlertDialog` 和目录/API；不新增批量写接口。
- 移动只在有目录树的“我的文件 / 系统知识库”分类开放。目标包含根目录及当前范围的可写目录，显示完整父子路径；管理员可选后端允许写入的他人目录。跨分类/范围的所选文件逐个给出“不移动”的结果。
- 删除逐文件调用新增只读 `GET /library/files/{file_id}/delete-check`，确认框显示所选、将删除、不能删除的数量和逐文件原因。检查失败的文件不会提交 DELETE；全部被拦截时确认按钮禁用。取消不产生删除请求。
- `check_file_delete` 复用既有可见性、写权限及已删除检查，`soft_delete_file` 调用同一函数；实际 DELETE 仍会重新检查，防止确认期间权限或状态变化。只读检查同样要求 member、同样受系统知识库 feature gate 控制。
- PATCH/DELETE 顺序逐文件执行；单项失败不终止后续文件。防重复点击；操作期间锁定选择。结果列出每个文件成功或中文失败原因，成功项移出选择，失败项保留供再次操作。
- 完成后调用页面现有 `handleFileChanged`，刷新列表、目录树计数及投影，关闭旧详情；无页面回调时组件自行刷新列表。
- 多选资格与文件写权限对齐，并支持无 `doc_id` 的附件；“修改资料类型”按钮仍按原有资料类型编辑资格展示可用状态，其后端规则没有放宽。

## 暂定口径与偏差

| 暂定口径 | 实际采用 | 原因 / 界面复核点 |
| --- | --- | --- |
| 发布能力、KB 绑定或内容发布受管时按现有规则拦截 | 不添加引用即禁止删除的新规则；沿用当前 DELETE | 该接口不存在这些拦截。确认文案明确普通资料文件不级联停用文档知识，不能把引用数量解释为禁止删除。 |
| 当前分类/范围内可写目录 | “我的文件 / 系统知识库”可移动；对话附件、AI 生成分类的移动按钮禁用并有说明 | 后两种分类没有对应目录树，移动不会改变其分类。仍提供批量删除。 |
| 多选复用“改资料类型”资格 | 移动/删除采用文件写权限；共享所有者及无文档记录附件可选 | 资料类型修改的权限更严，混用会隐藏实际已有能力。 |
| 管理员目录选择 | 可选当前范围内后台允许写入的他人目录 | 后端明确允许管理员写任意目录；没有照搬单文件组件中较窄的所有者过滤。 |
| 将被拦截数量 | 确认前后端只读检查得出；网络/检查失败也按不可删除处理 | 数量是当前检查结果，实际提交再次检查，结果可能因并发变化而不同。 |

## 测试数字与证据

证据目录：`tasks/platform-capability/entry-library-batch-move-delete.evidence/`。

| 检查 | 实际结果 |
| --- | --- |
| 新增实际组件 DOM | **7 个场景通过**：部分移动失败、删除检查/取消、确认后权限变化、全被拦截、目录加载无权限、管理员目录/跨范围/根目录/完成回调、只读无入口。包含附件多选、失败保留及重复点击验证。 |
| 全部直接引用改动模块的前端测试 | **116 个文件已运行，115 通过，1 个独立启动失败**。清单及逐文件退出码均保留。 |
| 上述唯一未通过项 | `AnnotationList.dom.test.tsx` 需要原有 `test_authoring_annotation_user_facing` 提供真实主机投影；单独启动缺少 `ANNOTATION_TEST_PROJECTION`，在 JSON 解析时失败。它没有被修改，没有产品断言失败的证据，也没有把它计为通过。该原有入口已在平台 manifest 中，需补跑平台才能闭合。 |
| `tsc --noEmit --incremental false` | **通过**，最终日志为空。 |
| 修改 Python 模块及新增测试的 `py_compile` | **4 个文件通过**。 |
| `git diff --check` | **通过**。 |
| 新增 PG 权限与移动/删除专项 | 已编写 **7 项**，覆盖 admin / member 本人 / member 他人 / viewer、目录权限/范围/根目录、管理员他人目录、检查后权限变化、已删除/不存在/私有文件、feature gate、失败后继续。**执行 0 项：测试 bootstrap 阻塞**。 |
| 全部直接引用改动模块的后端回归 | 已识别 **27 个模块**，清单保留；由于同一 PG bootstrap 阻塞，**未执行**。 |
| 平台离线验收（零跳过要求） | 已尝试启动，**未进入测试套件，不能给出通过或零跳过结论**。没有删除测试、伪造通过或改 skip 规则。 |
| manifest | 原 **143** 个组的顺序/内容完全保留，仅末尾追加本任务 2 个测试模块，现 **144** 组；程序化核对已通过。 |

PG 阻塞证据：首次任务专用测试库连接在本机 PG 认证阶段失败，未取得数据库连接；未读取凭据。随后尝试 `/tmp/yxdp2-entry-libbatch-pg-20261014`、端口 `15484` 的临时 PG，`initdb` 在 bootstrap 的 `shmget` 被沙箱拒绝（`Operation not permitted`）。采用 mmap 参数仍遇到同一系统调用限制，停止尝试。没有成功启动 PG，也没有连接/写入业务数据库。平台 runner 对隔离端口的启动尝试因此在测试 bootstrap 中连接失败。

依赖使用工作区原有 `frontend/node_modules` 链接及主仓虚拟环境解释器，仅执行依赖，没有改依赖目录或锁文件。测试框架使用原有独立 Redis/临时存储隔离，不使用应用 Redis/Qdrant 或本机 3000/8000。

操作偏差：首次读取 AGENTS.md 输出了文档里的示例连接串；未读取真实 `.env`、`.env.*`、`secrets/` 或真实凭据。随后文档/源码/测试日志输出采用敏感行过滤，证据日志也过滤了相关行。

## 界面验收要点（Claude 浏览器走查）

仅使用隔离实例和合成文件，不启动或重启本机 3000/8000。

1. 成员进入“我的文件”，选择两个文件（含一个未关联文档的普通附件）；同栏可见“修改资料类型 / 移动到目录 / 删除 / 清空选择”，100 个上限仍保留。
2. 打开移动：根目录及可写父子目录出现；其他范围、成员他人目录不出现。取消后位置不变。确认后逐项结果可读，成功项取消选择，失败项保持选择；目录计数与列表同时更新，旧文件详情关闭。
3. 管理员核对系统知识库只显示系统目录；成员/只读用户不能通过界面管理系统文件。管理员在个人范围可以看到后台允许写入的他人目录。
4. 选择普通资料文件删除：检查期间选择及批量按钮锁定；确认框显示“将删除 / 不能删除”的准确数量及原因。取消不发 DELETE；全部不可删除时不能确认。
5. 用隔离 API 在检查后改变合成文件所有者；确认删除应逐项显示无权限，其他允许的文件仍继续完成。任何失败项都可以再次检查，而非自动重复提交。
6. 软删除后默认列表、目录计数减少；引用普通资料文件的已有文档知识保持现有语义。确认框解释不级联停用。对话附件的清理说明与单文件删除语义一致。
7. 对话附件 / AI 生成分类没有目录树，移动按钮禁用且说明原因，删除可用。只读用户没有选择框或批量入口。
8. 在桌面宽屏检查二次确认、结果滚动区和中文文案；本任务没有手机窄屏适配或真实浏览器视觉验收记录。

## Claude 补验与交接

在允许启动隔离 PG 的环境，准备仅监听本地、端口 `15484`、trust 认证的任务临时 PG。runner 自动创建合成 `entry_libbatch_20261014_test` 数据库；不使用应用库或实际配置凭据。从本工作区运行：

```sh
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/platform-capability/entry-library-batch-move-delete.evidence/run-validation.py targeted tests.unit.test_library_batch_move_delete_pg tests.unit.test_library_batch_move_delete_dom
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/platform-capability/entry-library-batch-move-delete.evidence/run-validation.py referenced
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/platform-capability/entry-library-batch-move-delete.evidence/run-validation.py platform
```

runner 带 `__main__` 保护，复用原有 `tests.support.test_env`，任何失败、错误或跳过均非通过。平台验收会通过原有后端入口执行 `AnnotationList` 的带投影 DOM 测试。补验后更新本报告数字；只有全要求闭合后才能提升为 READY。Git 提交与合并仍由 Claude 完成。

Now：本次入口、检查接口、PG/DOM 测试及 manifest 追加。

Later：在允许的隔离环境补齐 PG、后端引用回归、平台零跳过验收，以及真实桌面浏览器走查。

Not needed：批量写服务、通用文件治理协议、引用即禁止删除规则、数据库迁移、模型调用、向量重建、手机适配、生产服务操作。


## 第二轮：删除时拦截能力引用（2026-10-14）

状态：**PARTIAL**。后端统一判定、单个/批量确认与结果展示已实现；PG 专项、后端全部引用回归、平台零跳过验收尚未执行，不能提升为 READY。本节覆盖第一轮“不添加引用拦截”的旧决定与旧验收第 6 项；第一轮其他改动保留。

### 冻结目标与因果链

目标：任何仍由能力引用的资料或内容发布受管资料都不能经资料库 DELETE 删除；单个与批量使用同一判定，批量逐项继续，权限外能力身份不泄露。完成条件：引用详情、只读删除检查与实际 DELETE 的引用结果一致；前端预先给出数量/原因，实际 409 可逐项展示；用户要求的全部验证获得实际通过证据。

已观察因果链：`get_file_references` 原先仅统计启用的 `skill_kb_bindings` → DELETE 完全不调用引用查询 → 能力版本依据、随附文件、冻结知识范围与受管资产均可能被删除入口绕过。修复把引用投影统一置于 `library_file_service._file_capability_references`，详情 references 和 `check_file_delete` 共用；`soft_delete_file` 再调用同一检查后才写软删除状态。没有新增引用表、缓存、平行计数服务或数据库迁移。

### 引用的来源与规则

| 类型 | 原有权威关系 | 本轮语义 |
| --- | --- | --- |
| 知识库来源/依据资料、示例 | `skill_kb_bindings` → `kb_documents.source_file_id` | 所有启用绑定，包括未发布草稿；禁用且没有其他关系的绑定不拦截，沿用原 references 的 enabled 语义。文件绑定 facade 本身也写这张表，不重复统计。 |
| 数据来源 | `skill_data_tables.source_file_id` | 启用的数据来源绑定拦截。 |
| 能力版本依据资料 | `skill_versions.method_source_doc_id / source_doc_ids_json` → KB 文档来源文件 | 所有保留版本，包括已发布与未发布草稿；不因能力归档或版本不再最新而丢弃已有引用。 |
| 能力版本随附文件 | `skill_versions.skill_md_file_id`，以及 `authoring_meta_json.bundle_assets.result_files[].source_file_id` | 所有保留版本的精确 file ID 来源拦截；不使用文件名、路径或同内容 hash 猜引用，不把已删除随附文件的操作审计误当作仍在引用。 |
| 工作流版本知识范围/绑定快照 | 已发布版本直接复用 `published_workflow_v2_doc_usage`，读取 `compiled_dsl_json.frozen_dependencies.knowledge_scopes[].resolved_doc_ids` | 已发布版本在当前绑定解除后仍拦截；草稿保留的知识检索节点显式 document 选择也拦截。草稿目录选择不新建一套动态文档展开；已形成启用绑定时仍由绑定判定覆盖。 |
| 运行中绑定快照 | `general_runs.bound_files_snapshot_json[].file_id` | queued/running/pending 仍可读取该文件，必须拦截；已结束任务的历史快照本身不拦截。 |
| 内容发布受管资产 | `content_managed_assets.target_refs_json.file_id / kb_doc_id` | 受管记录存在即拦截，包括 retained/retired 等保留状态；不返回发布键、路径或 payload。 |

草稿纳入理由：文件绑定是 Skill 级关系，并不等待发布；当前启用绑定以及草稿版本的明确依据/随附文件就是已有引用。至少已发布版本与当前可运行关系均受保护。未形成能力引用的文档知识、对话附件记录和分析记录继续按已有生命周期语义处理，本轮不扩展为“有任何历史记录即不能删”。

已发布旧版本保留的依据/随附文件也是引用；只换当前绑定不能解除旧版本来源。需通过能力的已有管理路径处理所有仍保留的引用。内容发布资产通过内容发布管理处理，不经资料库绕过受管状态。

### 接口、权限与前端

- `GET /files/{id}/references` 新增 `delete_blockers`，`skill_count` 从同一引用集合按能力去重，覆盖上述能力关系。
- `GET /files/{id}/delete-check`：可删返回 `can_delete=true`；引用拦截返回 HTTP 200 + `can_delete=false / code=FILE_REFERENCED / message / delete_blockers`。文件不可见、没有写权限、已删除和系统知识库 feature gate 沿用原错误规则。
- `DELETE /files/{id}`：实际引用拦截返回 HTTP **409**，结构化 detail 含同一 code/message/blockers；写状态与附件检索清理均发生在检查之后。确认框期间新增引用也会重新判定。系统知识库拦截保留原失败审计。
- 名称可见性按能力详情已有语义：所有者/管理员、shared/system、同部门负责人、成员拥有有效安装的确切已发布版本。复用 owner/admin 与 installed-version 查询。其他能力仅按引用类型返回数量，不返回能力名、ID、版本、所属用户或部署详情。文件读写权限仍先检查。
- 单个删除在打开确认框时执行后端检查；加载或失败时禁止确认。批量沿用第一轮逐文件 API，在确认框标出“将被拦截 N 个（被能力引用或内容发布受管）”，列出文件名与引用原因。两处均提示先到能力中换依据/解除绑定，受管资产走内容发布管理。
- DELETE 期间新发生的引用冲突：单个保留弹窗并显示该文件原因；批量结果逐文件显示，其他文件继续处理，拦截项保留选择。批量移动未调用引用删除检查，原移动规则保留。

### 实际验证与证据

本轮证据位于 `entry-library-batch-move-delete.evidence/round2/`，第一轮证据保留。

| 验证 | 实际结果 |
| --- | --- |
| 单个删除实际组件 DOM | **4 场景通过**：已引用且取消、不引用成功、确认后新增引用返回 409、检查失败禁止确认。 |
| 批量实际组件 DOM | **9 场景通过**：第一轮 7 场景保留；增加预先引用拦截且其他文件成功、确认后新增引用 409 且后续文件继续。 |
| 全部引用改动模块的前端回归 | **119 个文件运行，118 通过，1 失败**。唯一失败 `AnnotationList.dom.test.tsx` 独立运行缺 `ANNOTATION_TEST_PROJECTION`，启动 JSON 解析失败；它依赖既有后端 `test_authoring_annotation_user_facing` 入口提供主机投影，未伪造投影或改测试。 |
| tsc | **通过**，最终 `tsc --noEmit --incremental false` 日志为空。首次新 DOM 测试的 ByRoleOptions 类型错误已修正，最终补跑通过。 |
| Python 编译 | **5 文件通过**：API、服务、既有 library API 单测、PG 专项、单个删除 DOM bridge。 |
| PG 专项 | **17 项已编写，执行 0 项**。第一轮 7 项保留，新增 10 项覆盖已发布版本依据、草稿启用/禁用 KB 绑定、受管资产、私有能力脱敏、共享能力名称、随附文件两种来源、冻结工作流解除实时绑定后仍拦截、确认后新增引用且逐文件继续、数据来源、运行中/已结束快照。未引用成功场景在原权限矩阵和新增解除引用测试中覆盖。 |
| 全部后端引用回归 | **28 个模块已识别并尝试启动，执行 0 项**，测试 bootstrap 无隔离 PG 连接，清单与启动失败日志保留。 |
| 平台离线验收（零跳过） | **启动失败，未进入测试执行**。不能宣称零跳过通过；没有删除测试、修改 skip 或绕过 PG bootstrap。 |
| manifest | 在第一轮 **144** 组后仅末尾追加 `library_delete_references` DOM bridge，现 **145** 组。原顺序/内容和字节前缀保留；PG 专项仍由第一轮已有组执行。 |
| diff 空白检查 | **通过**。 |

隔离 PG 根因：使用任务临时目录 `/tmp/yxdp2-libbatch-round2-pg` 的 trust + mmap `initdb`，bootstrap 仍被沙箱拒绝 `shmget`（56 bytes，Operation not permitted），退出 1，没有成功启动 PG。所有后端 runner 仅尝试任务测试端口 **15484**，随后在测试 bootstrap 中 Connection refused。未连接业务库，也未重启本机服务。

补验命令（在允许启动隔离 PG 的环境，先准备该端口的任务专用测试库服务）：

```sh
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/platform-capability/entry-library-batch-move-delete.evidence/round2/run-validation.py targeted tests.unit.test_library_batch_move_delete_pg tests.unit.test_library_batch_move_delete_dom tests.unit.test_library_delete_references_dom
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/platform-capability/entry-library-batch-move-delete.evidence/round2/run-validation.py referenced
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/platform-capability/entry-library-batch-move-delete.evidence/round2/run-validation.py platform
```

runner 的任何失败、错误、跳过均使验证失败。没有用 DOM 或编译结果替代 PG 判定正确性。补验必须检查实际数字，再决定 READY。

操作偏差：初始检索 `test_env.py` 输出了测试 bootstrap 中示例连接串和合成测试凭据的源码行，之后改为敏感行过滤。未打开 `.env`、`.env.*`、`secrets/` 或真实凭据；日志与报告不保存这些行。没有访问患者数据、使用被禁模型、改主仓、重启本机服务、SSH、Git 写操作或 push。

Now：统一后端引用判定、409/脱敏、单个与批量确认/结果、比例适当的测试及 manifest 末尾追加。

Later：在可启动隔离 PG 的环境完成 17 项专项、28 模块回归、平台零跳过验收和真实浏览器走查。

Not needed：平行引用表/缓存、引用计数平台协议、数据库迁移、批量写服务、移动引用限制、模型调用、生产服务操作。

## 第三轮：修正 PG 测试的可见性前提并真实运行（2026-10-14）

状态：**READY（本轮 closure-only 范围）**。原 3 个失败已复现并闭合；下表验证均已执行。第二轮报告中的平台全量离线验收、全站前端回归与真实浏览器验收不在本轮要求内，本轮没有把它们改写成已通过。

### 目标、根因与权限结论

冻结目标：区分“文件不可见 → 404”和“文件可见但无写权限 → 403”，修正 PG 测试前提，保证单个/批量删除的逐文件原因准确，并在本机独立测试库执行要求的回归。完成条件：原 3 项失败闭合；正式可见的非所有者 GET 成功而删除检查/DELETE/移动均为 403；专项、引用模块单测、相关前端 DOM、tsc 通过；测试库删除。

已独立核实 Claude 判断成立：`library_file_service.get_file_or_raise` 先经 `_visibility_where` → `object_access_policy.build_object_read_where` 过滤。普通成员只读自己的文件、系统所有者的全局 shared/system 文件，以及与其数据库部门相同的 shared/system 文件。仅写 `visibility_scope='shared'`、没有部门授权的他人文件不可见，服务报 `FILE_NOT_FOUND`，API 返回 404；可见后 `_check_write_permission` 仍要求所有者或管理员，否则为 `PERMISSION_DENIED` / 403。这是现有权限语义，未改后端生产权限代码。

现有资料库没有逐用户分享接口/授权表，正式共享机制是部门成员关系与文件部门。本轮夹具在独立 PG 中创建真实合成部门和成员记录，并赋予文件同部门 shared 范围；不 mock 可见性查询。新增测试先确认未授权时 GET=404，再持久化部门授权，确认 GET=200 且返回准确 file_id，随后删除检查、移动、DELETE 全部返回 403 / `PERMISSION_DENIED`，文件状态和目录均未变化。

### 修改

- 权限矩阵中未经授权的 member/other 改期望 404；viewer、owner、admin 的既有期望保留。
- 确认后状态变化与失败后继续的两个测试分别覆盖不可见的 404 和部门授权后可见但非所有者的 403；后续合法文件仍成功删除。
- 批量逐文件 404 文案为“文件不存在或你无权查看”；删除检查/实际删除的 403 为“没有删除权限”，移动的 403 为“没有移动权限”。补上只有 HTTP status、没有业务错误码时的 404 文案。
- 单个删除共用的 `libraryFileDeleteFailure` 同样区分 404/403，保留 409 的能力引用原因。没有统一给 403 加“他人文件”，因为 viewer、系统资料等也会被拒绝，仅凭状态码不能判断归属。
- DOM 新增混合 404/403 的删除检查、确认后 404 且后续项继续、移动 404/403，以及单个删除检查/确认后分别 404/403 的场景，验证文件名和原因对应。

### 实际验证

证据：`entry-library-batch-move-delete.evidence/round3/`。测试基线来自当前 HEAD `42022ef518e97d427a163d7af67e952bd4bdcd2d` 中原 PG 测试，未回写工作区或进行 Git 写操作。

| 验证 | 实际结果 |
| --- | --- |
| 原 PG 专项复现 | **17 项执行，3 failures，0 errors，0 skipped**；正是本轮指定的 3 个 404 != 403 失败。 |
| 修正后 `test_library_batch_move_delete_pg` 全部 | **18 项通过，0 failures/errors/skipped**；含正式部门共享非所有者的真实 PG 场景。 |
| 引用改动模块的后端回归 | **33 模块、622 项通过，0 failures/errors/skipped**。基于第二轮 28 模块清单与当前源码的 `library_file_service`、`app.api.v1.library`、`upload_service` 引用重新取并集；完整列表和结果已保存。包含 PG 专项与三个前端 DOM bridge，不能与前一行简单相加作为独立测试总数。 |
| 资料库相关前端回归 | **16 个测试文件全部通过**，其中 **14 个 DOM 文件、2 个纯逻辑文件**。单个删除 **8 场景**、批量移动/删除 **12 场景**通过；相关资料库其余组件回归也通过。 |
| TypeScript | **`tsc --noEmit --incremental false` 退出 0**，日志为空。 |
| diff 空白检查 | **通过**。 |
| PG 清理与连接隔离 | **全部测试库已删除**；最终查询本轮数据库名前缀，剩余 **0**。baseline、targeted、referenced 的 bootstrap 连接日志各仅包含各自任务专属 `*_test` 库。 |

PG 使用已运行的 **127.0.0.1:5432**，从仓库 bootstrap 默认测试凭据创建唯一命名 `yxdp2_libbatch_round3_<uuid>_test` 库，经 `TEST_PG_DSN` 指向它，`finally` 中删除并查询确认。未尝试 initdb。首次 runner 以 libpq 参数格式传入测试连接，SQLAlchemy 启动拒绝解析，执行 0 项；该库也已清理。runner 改成 SQLAlchemy 可识别的 URL 后，才得到表中实际运行结果。证据不保存连接串或凭据。

本轮仅修改 PG 夹具/断言、逐文件错误文案与对应 DOM 测试，追加报告和测试证据。复用主仓已有 Python/Node 依赖进行只读加载，前端临时依赖链接已在测试结束后移除；不改主仓。未打开 `.env`、`.env.*` 或 `secrets/`；测试 bootstrap 的 test mode 跳过本地环境文件。仅使用合成测试数据，未访问患者资料、重启本机服务、SSH、Git 写操作或 push。

Now：本轮 3 项闭合、正式部门共享的 403 验证、准确文案及要求的真实测试。

Later：前两轮范围中尚无本轮通过证据的平台全量/全站回归及真实浏览器验收；不作为本轮闭合前提。

Not needed：新增分享服务/授权表、放宽文件可见性、修改后端生产权限、主仓或本机服务变更。
