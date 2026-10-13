PARTIAL

# 资料库、文档知识、内容发布与管理入口修复

日期：2026-10-13。工作区：`yxdp2-wt-libfix`；分支：`fix/entry-audit-libfix`；基线：`1fc08871e`。

本轮亲自对照 `.codex-out/audit-A.md`、`.codex-out/audit-B.md` 和当前代码复核 B02–B10、B14–B19，15 项均属实。14 项完整修复，B17 只修首页；能力治理的另一处文案在用户明确要求避开的文件中，留给另一分支。新增回归及类型检查通过，但平台零跳过离线验收受测试环境阻断，因此整体 **NOT READY**。

目标和完成条件：只关闭这 15 项已确认入口问题；文件导航保持对象身份，分类切换不带旧目录，异步失败有中文反馈与可重试入口，页面名称和运行状态与真实行为一致。验证必须区分组件模拟、源码合同和真实后端运行。

## 逐条复核、改动与测试

| 条目 | 复核结论：现在发生什么 / 根因 | 改了什么 | 测试与结果 |
|---|---|---|---|
| B02 | 属实。`library/page.tsx` 分类 handler 只变更类别与 scope，目录 ID、目录 owner 仍留在父组件；FileTable 和 UploadDialog 继续消费旧目录。 | 切换类别同时清空目录、owner、选中文件及旧入口提示；保留目标类别 scope。用户切换类别/目录时使尚未返回的 ID 定位请求失效，防止旧响应又切回原类别。 | `library-routing.dom.test.tsx`：个人→系统→个人，列表及上传目的目录均为空；外部 owner 的上传禁用不会遗留；慢返回搜索目标不能覆盖手动切换。通过。 |
| B03 | 属实。全局搜索已经获得可读文件，但跳转丢失 ID；个人列表在后端再加当前 owner 条件。他人文件与旧 `kb_upload` 共享来源因此消失。 | 搜索链接携带 `file_id`；资料库通过现有文件详情接口的 ACL 恢复命中文件，按返回文件的真实来源选择分类。保留个人列表的 owner 限制；对他人文件明确提示“已打开可读文件，不在你的个人列表中”。旧共享 KB 文件同样能打开现有详情与管理员可用动作，不迁移来源、不放宽列表权限。 | `library-routing.dom.test.tsx`：本人/他人、library_upload、旧 kb_upload、system_kb_upload、chat_upload、chat_artifact；viewer 目标拒绝不显示详情且无上传按钮。通过。 |
| B04 | 属实。`getFileHref` 仅使用名称与类别，同名文件链接完全相同；资料库 ID 恢复又提前排除了非 my_files。 | 文件 ID 成为链接定位依据，移除类别提前退出；失败显示“文件可能已删除、权限已变化或网络异常”及同 ID 重试；系统知识库未启用时明确解释。搜索和资料库复用小型纯函数 `library-file-navigation.ts`，搜索原导出保留兼容。 | 同名不同 ID 的 href 不同；各来源恢复准确 ID；不可访问目标不打开其他文件；重试仍请求原 ID；关闭系统知识库有说明。通过。 |
| B05 | 属实。references 异常被吞掉，refs=null 时 UI 又走“正在确认整理状态”。 | references 加载结束后显示中文失败及重试；更换文件/关闭面板时丢弃过期返回，避免错误状态或旧 references 串到另一文件。 | `FileDetailPanel.documentKnowledge.dom.test.tsx` 新增 references 403→明确失败、无永久加载→重试恢复；原完整组件回归通过。 |
| B06 | 属实。文档页、版本面板和反馈空态的三个创建会话入口均无 catch。 | 三个入口复用现有 error/notice，失败解释原文状态或权限可能变化，原按钮可重试；创建中禁用按钮。反馈空态也实际渲染 notice。 | `DocumentSourceWorkspace.dom.test.tsx` 新增文档页 403→提示→原文档重试成功；`document-failures.dom.test.tsx` 覆盖版本、反馈空态失败/重试，以及无当前版本不显示测试问答。通过。 |
| B07 | 属实。首次加载、恢复、归档未处理异常；旧列表无法区分“操作未成功”与“成功后刷新未成功”。 | 刷新捕获异常并提供“刷新版本记录”。生命周期动作分别处理请求失败及后续刷新失败。成功后刷新失败明确提示“已完成，但刷新失败，勿重复操作”，暂时禁用旧列表的变更入口，刷新成功再恢复。文档切换先清旧版本。 | `document-failures.dom.test.tsx`：首次拒绝/恢复；rollback、archive 各自请求拒绝和成功后刷新失败；刷新重试只读列表、不重复 lifecycle 请求。通过。 |
| B08 | 属实。ZIP、SHA256、恢复交接、部署回执、增量锚点五类下载直接 void 调用会抛错的 helper。 | 五类按钮都走本页的小型下载 handler，异常进入原页面 error 区；提示重新点击原下载按钮重试。 | `ContentReleasePage.dom.test.tsx`：五类下载逐一拒绝、显示错误、再点原按钮恢复。完整文件 14 项全部通过，零跳过。 |
| B09 | 属实。资产候选失败被吞掉，candidates=null 被当作未选择。 | 区分加载中、加载失败、正常无资产；失败有“刷新资产候选”。候选未成功加载时禁用生成包，刷新不覆盖已填写目标 SHA。 | 内容发布 DOM：候选拒绝显示失败并禁用生成；刷新恢复；正常空列表显示空态而非失败。通过。 |
| B10 | 属实。能力列表失败为空；Cron preview catch 清空结果但不给原因。后端 preview-cron 对无效表达式返回 422。 | 分别显示加载失败/重试、正常无可选能力、Cron 无效/请求失败；422 提示检查表达式，网络或权限错误提示重试。关闭弹窗、改变表达式后丢弃旧返回。列表未成功加载或正常无可选能力时不提交。 | `scheduler-failures.dom.test.tsx` 6 项：新建/编辑能力列表 403 与重试、正常空列表、Cron 422/503/403 与恢复。通过。 |
| B14 | 属实。外部 API、API 调用方、知识库、IM/nanobot、发布中心的“管理”面包屑指向 `/skills`。 | 五页全部指向 `/platform-config`，包括 nanobot 加载/正式页面两处分支。 | `admin-entry.test.ts`：五页所有“管理”面包屑指向管理中心；原 registry 对 member/viewer 的拒绝不变。通过。 |
| B15 | 属实。首页欢迎区与快捷入口判断 chat 开关，最近任务空态未判断。 | 空态入口与欢迎区使用相同角色和 chat 开关条件。 | `home-scheduler.dom.test.tsx`：admin/member/viewer × chat 开/关共 6 项，无任务时所有 chat 入口一致。通过。 |
| B16 | 属实。确认框与旧 KB 设置区将病例默认策略误说成新知识库上传策略。已追踪真实前后端上传路径，见下文。 | 两个默认引擎确认框明确仅影响新建病例分析/沙箱；KB 页标题、默认徽标、策略说明明确资料库 PDF 固定 MinerU 表格优先，历史文件不会因默认设置切换自动重解析。 | `admin-entry.test.ts` 逐一检查两确认框和 KB 文案。通过。这里只验证文案与现行接线，不启动解析或 OCR。 |
| B17 | 属实。首页与能力治理都写“能力资产”，目标页面标题为“内容发布”。 | 首页改为“内容发布”。**能力治理未改**：`CapabilityLibraryPage.tsx` 在用户指定的并行分支边界内。已发出范围澄清，交付时未收到放行答复，因此遵守原禁改要求。 | 首页 DOM 验证名称、`/skill-assets` 目标及非管理员无入口。通过。能力治理另一处仍待另一分支修复。 |
| B18 | 属实。外部调用 history 的 review_run 去 `/reviews/{id}`，兼容页再强制进入病历处理 Tab。 | review_run 与 general_run 均直接去 `/skill-runs/{id}` 默认结果详情。小型导航函数移入现有 `external-facade.ts` 并由原页面调用，不修改 API 文件。 | `admin-entry.test.ts`：两类运行同一 ID 均到统一结果详情、ID 编码、空 ID/未知 kind 不生成链接；原 `external-facade.test.ts` 23 项全部通过。 |
| B19 | 属实。最近执行部分 badge 输出原始状态码；最近一次状态非 success 一律失败。 | 两处运行 badge 的名称和颜色均复用 `getSkillRunStatusMeta`；任务自身启用/暂停 badge 保留原映射。 | `home-scheduler.dom.test.tsx`：queued、running、cancel_requested、cancelled、partial_failed、blocked、failed、success 共 8 项，两处状态显示一致；取消/运行中不显示失败。通过。 |

## B16 上传路径复核

1. `kb/page.tsx` 的上传使用 `uploadKbLibraryDocuments`；`frontend/src/lib/api.ts:6748` 内部调用 `uploadLibraryFiles`，并传 `upload_origin: "kb"`。
2. `backend/app/api/v1/library.py:627` 创建 pending KB 文档，再排队 canonical ingest；持久资料库上传不在请求内临时解析。
3. `backend/app/services/kb_service.py:889` 对 PDF 先用 `resolve_library_pdf_default_strategy(source_channel)`，只有不属于这些资料库来源时才回退病例/沙箱默认策略。
4. `system_settings_service.py:207` 固定为 `mineru_table_first`；其来源集合明确包含 library_upload、system_kb_upload、kb_upload、kb_submission。

本轮只改文案，未改上述上传、解析、权限或运行策略。

## 已执行验证

### 新增及修改的回归

新增五个入口测试文件位于 `frontend/tests/entry-audit/`，使用仓库现有 tsx + JSDOM + Testing Library 写法，共 **46 项通过、0 失败、0 跳过**：

- `library-routing.dom.test.tsx`：10 项。
- `document-failures.dom.test.tsx`：8 项。
- `scheduler-failures.dom.test.tsx`：6 项。
- `home-scheduler.dom.test.tsx`：15 项。
- `admin-entry.test.ts`：7 项。

修改的既有组件回归全部通过：

- `ContentReleasePage.dom.test.tsx`：14 项，通过；其中新增候选 2 项和五类下载 5 项。
- `FileDetailPanel.documentKnowledge.dom.test.tsx`：完整顺序式 DOM 脚本通过，新增 references 失败/重试场景。
- `DocumentSourceWorkspace.dom.test.tsx`：完整顺序式 DOM 脚本通过，新增文档页创建问答失败/重试场景。

这些是模拟 API 的真实组件测试，不是连接运行服务的浏览器实测，也不证明真实模型/发布/下载已执行。

新增后端 unittest 入口 `test_entry_audit_library_admin_frontend.py` 按上述 8 个测试文件逐一执行，依赖缺失直接失败而不 skip；只在 `scripts/acceptance/offline_manifest.json` **末尾**追加新组。未改后端生产模块，因此没有改动后端业务模块的额外引用测试集。

已执行仓库根命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests/unit -p test_entry_audit_library_admin_frontend.py -v
```

结果：**1 个 unittest（8 个组件 subTest）通过，零跳过**。该测试不导入后端应用、不访问数据库，子进程中的所有 API 都是模拟。

### 类型与关联回归

仓库根执行（临时 npm cache，依赖从 frontend 解析，不安装新包）：

```bash
npm_config_cache=/tmp/entry-npm-cache npx --prefix frontend --no-install tsc --noEmit -p frontend
```

结果：**退出 0**。`git diff --check` 通过。

共执行 17 个前端测试文件：16 个通过，1 个已有静态测试失败。额外通过的相关测试为 LibraryDocumentKnowledgeEntry、LibraryGovernanceActions、FileDetailPanel.sourceRecovery、home-capability-links、external-facade、capability-target-copy、task-first-contract、product-capabilities。

**已有失败：** `frontend/src/lib/document-distillation-lifecycle.test.ts:13` 断言版本面板必须含“启用此版本”；后续还要求“发布到技能 / 混合检索 / 关键词检索 / Chat 验收”。直接检查本分支 **HEAD 原文件**，这五种文字在改动前就全部不存在；现行页面早已改为“设为当前版本 / 发布到问答 / 测试问答”。本次保留这个旧测试，明确记录其基线失败，不用旧文案倒改产品，也不把它算通过。它目前未登记在离线 manifest 中。

### 平台离线验收：未通过，环境阻断

已尝试 `scripts/acceptance/run_platform_acceptance.sh`，依次得到以下实际结果：

- 默认运行在加载测试前退出：必须显式提供本机新的 `*_test` 数据库配置；当前环境未提供。
- 尝试明确命名测试库，使用本机 PostgreSQL 的无密码连接，在认证阶段失败；未成功连接数据库，未写应用数据。
- 改用 `/tmp` 临时数据目录和独立端口创建隔离 PostgreSQL；`initdb` 被沙箱拒绝共享内存：`could not create shared memory segment: Operation not permitted`。试用 mmap 配置仍在 bootstrap 的 `shmget` 阶段被拒绝。没有成功启动 PostgreSQL 实例。

因此平台套件没有实际执行，不能报告执行数量/通过/零跳过。没有申请扩权、读取配置取凭证、绕过沙箱或连接本机应用 Redis。请由 Claude 在具备可用隔离测试库的执行环境运行平台脚本（清单已经追加）；不要把本报告中的前端 unittest 通过误当作全平台验收通过。

## 未修条目与交接

- **B17 能力治理名称：** `frontend/src/components/capabilities/CapabilityLibraryPage.tsx:112` 的 `/skill-assets` 标签仍为“能力资产”。原因是用户明确列为另一分支拥有的文件。本任务没有改该文件；另一分支只需将这一个目标入口标签同步为“内容发布”。
- **平台零跳过验收：** 必须在可用的独立测试数据库/私有 Redis 环境补跑；本沙箱没有可用连接且拒绝临时 PostgreSQL 初始化。
- **既有 lifecycle 静态测试：** 与 HEAD 的既有页面文案冲突，留待对应测试维护任务更新。当前新 DOM 测试已覆盖本轮实际按钮和失败行为。

没有发现需要按“不属实”跳过的本轮审计项。B01、B11–B13 及另一分支的表单继续编辑工作均未纳入本轮。

## 范围与边界记录

**Now：** 本轮明确列出的 ID 定位、目录上下文、失败提示、管理返回地址、名称与状态映射。新增两个小型纯函数放在现有前端业务层，复用 ACL/角色/开关，未增加全局错误框架。

**Later：** B17 跨分支单行名称同步、可用隔离环境下的全平台验收、旧 lifecycle 测试维护。未另启大型评估或架构改造。

**Not needed：** 后端服务改造、数据迁移、模型/部署策略变更、真实模型调用、手机适配。

- 所有变更限于本工作区文件；未执行 Git 写操作、提交、推送、合并或技能发布。未改 `api.ts`，也未修改用户列出的并行分支文件。
- 未打开 `.env`、`.env.*`、secrets 或真实凭证文件，未读取患者信息；未操作本机 3000/8000 服务、SSH、主仓源码或服务配置。
- 输出边界记录：首次完整读取 AGENTS 文档时，工具输出带出了文档中的示例连接串；之后读取均过滤敏感源码行。没有输出实际环境凭证。

交付状态 **PARTIAL**；上线/合并验收结论 **NOT READY**。剩余阻断如上，不能据此报告全项完成。
