# 流程模式 PR4 实施交付

状态：READY。PR4 实施与离线检查完成；1440/390 浏览器截图仍由 Claude 验收。不宣布流程模式完整发布路径已上线。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authwf`。分支：`feat/authoring-v3-workflow-mode-pr4`。基线：`22fb839a8bd2776695d1f800f266c1ce0241e2b7`。用户已有 `.codex-out/` 未读取、未修改。本轮不 stage/commit/push。

## 冻结目标与根因

目标：在第 1 期共用填写页编辑、保存、核对流程卡片，并接通新建能力精确发布返回。完成条件是计划 PR4 测试清单、前端脚本/typecheck、平台验收零跳过、test-all 通过；1440/390 浏览器截图由 Claude 独立验收。

原始断点：填写页的 `use-authoring-form.ts` 会拒绝 `mode=workflow` 的持久原稿；PR1–3 已有 cards compiler、prepare/generate、PG revision、exact call-contract、图投影与 return-context，但没有真实卡片表单和 child 表单往返 UI。因此只扩展现有表单消费层，不增加编排器、生成接口或持久状态域。

已读 AGENTS Decision and Execution Standard、优先开发/架构文档、Skill 创建协议及能力事实源索引。用户本轮明确授权已获审的 PR4；沿用该接线方案，不再请求重复确认。业务/临床硬判 N/A：本次编辑既有能力编排，不创建专业判断标准；平台必改由现有服务端检查生成。

## 实施范围

- `FormPage` / `SectionFields` / `use-authoring-form`：增加能力/流程槽位；仍使用同一 Header、Main、Card、Tabs、Button、Select、Dialog 和 EnhancedFilePicker。能力表单仍使用 `AbilityAuthoringFormInput`；共用栏目仅接收 common input，不把流程冒充能力表单。
- 模式切换先保存当前原稿，使用独立 form draft ID；当前页面保留每种模式的原稿槽位。不会把父流程 PUT 成能力。刷新/换浏览器从 PG 原稿列表恢复，两份稿分别可选，无 localStorage 新持久真相。
- 新增 `authoring-v3/workflow-cards/`：四项步骤卡片（做什么、用哪个能力、怎么处理、交出什么）、增删排序、开始输入、对象列表、输入来源/明确字段路径、交接方式、可选多上游整合、最终主要结果。删除/排序保留其他卡片的原有引用，由后续平台检查定位失效引用，不悄悄改接。
- 能力目录复用 resource catalog；通过现有版本列表只展示已发布版本，业务名称/版本标签/实际 `published_at`（缺失则明确未记录），不显示内部编号。读取所选精确 call-contract；更换版本清除之前的输入映射和交付选择。晚到的旧合同不覆盖当前版本。
- 文件、依据资料、样例与角色归类复用原填写页；不自动给子能力绑定父流程资料。设计概要与平台必改分开；未完成原稿可保存，存在 must-fix 的 prepare 不能 generate，设计概要不冒充可执行版本。
- 流程 generate 复用 PR3 确定性候选/Apply，完成后进入指定已保存版本的现有编辑页。版本链接携带精确 `version_id`，专业编辑返回同路由的当前版本卡片视图。
- `WorkflowSavedCardPage` 是 `/skill-studio/create?mode=workflow&skill_id=…&version_id=…` 的最小编辑视图，无新入口/导航壳/详情产品。Apply 后读取图 owner 的实时投影，使用服务端 `draft_etag_hash` 和 `cards_hash` 保存；不写历史 PG 表单。不可逆图列出所有节点只读；发布版只读；冲突保留本页原文并要求重新读取。专业画布只增加经过现有 return URL 净化的返回链接。
- 新建能力先保存父稿，再调用已存在的 workflow-return-context，由服务器生成 child seed。URL 仅带 opaque IDs。child 刷新重新读取并核对关联；取消不回填；Apply 未发布不能回填；真实 publish callback 与刷新后手动返回都先回读该精确发布版，再请求服务器完成上下文。父稿修改/删卡拒绝覆盖；重复完成复用宿主幂等；返回失败保留已发布能力并允许重试/回父稿查看。
- 通用生成准备错误/过期清除旧准备状态，保留原文并允许重新核对。保存比较按现有 DTO 默认值归一，忽略对象键顺序，原文与数组顺序仍精确比较；不会因后端补入 mode/options/transform 默认值一直误报未保存。没有新增模型调用。

生产后端、DDL、模型/预算/证据/发布 gate 均无改动；后端仅新增离线前端测试包装器，manifest **末尾追加**，原分组未重排。前端新测试加入现有 `test:authoring-forms`（也由 `test:workflow` 消费）。

## 测试映射与证据

新 `WorkflowFormPage.dom.test.tsx` 共 33 项，覆盖：

| PR4 清单 | 验证 |
| --- | --- |
| 草稿过期、恢复与 stale | 精确原稿刷新；旧 revision prepare/apply 不恢复为可生成；晚到 prepare/合同丢弃；410 重新核对后生成 |
| 切模式保留两类原稿 | 独立 ID/原文恢复；保存失败留在原模式；服务端默认值/字段顺序不产生虚假 dirty |
| 选版本变合同 | 已发布固定版本、业务名称/发布时间；新输入要求；清除旧 typed choices；pure model 回归 |
| 增删排序 | 原 identity 保留；不静默改接下游引用；原文不丢 |
| 缺能力/未完成设计 | 可保存 PG 设计稿；must-fix 禁止 executable generate；定位按钮 |
| 必要输入/field picker | 明确 start/upstream/current-item、JSON 文本/读文件文字、字段路径、对象列表与 each/all、交付与最终主要结果、整合来源 |
| 共用文件/资料/样例 | 现有资料选择器、上传/角色 Dialog、独立资料 IDs，流程不出现能力试跑 |
| 冲突/错误/刷新 | revision conflict 保留原文/禁写/重读；目录错误/重试；已保存版本 exact link |
| 新建能力返回 | server seed/context；取消；Apply 未发布拒绝；精确发布回填/其他步骤不升级；重复回调；真实发布函数 callback 的 UI 测试；返回失败重试；删卡拒绝 |
| 专业编辑往返 | 当前图实时 projection/双 hash 保存；复杂图全部节点只读；发布版只读；图冲突重读，不写历史原稿 |
| 旧入口 | 原填写页 38 项继续通过；导航旧入口测试、route ledger；不改专业对话/固定批量路由 |

DOM/API mocks 证明界面状态、参数和调用边界；不把这些冒充真实运行/真实发布证明。PR3 的 PG/compiler/return-context/projection 测试由平台验收和 test-all 再运行；本轮不调用真实模型或写生产库。SSR 路由接线及页面权限沿用现有 `/skill-studio/create` owner，没有新增路由权限口。

最终冻结版本验证结果：

| 检查 | 结果 | 日志 |
| --- | --- | --- |
| 现有 `test:authoring-forms` | API 6 + analysis API 7 + 原 DOM 38 + 新流程 DOM 33 = 84 项，全部通过，0 跳过 | `/tmp/pr4-forms-final.log` |
| TypeScript `tsc --noEmit` | 通过，退出 0 | `/tmp/pr4-tsc-final.log` |
| 旧入口导航 | 15 项通过，0 失败 | `/tmp/pr4-navigation.log` |
| 路由 ledger | 77 physical = 77 tracked = 77 registered，通过 | `/tmp/pr4-route-ledger.log` |
| `scripts/acceptance/run_platform_acceptance.sh` | 2026 项，592.381 秒，失败 0 / 错误 0 / **跳过 0** | `/tmp/pr4-acceptance-verified.log` |
| `scripts/test-all.sh` 后端 | `Ran 14352 tests in 1116.235s`，`OK (skipped=114)`；14238 项通过，失败/错误 0 | `/tmp/pr4-test-all-verified.log` |
| `scripts/test-all.sh` HMAC proxy | 3 项通过，0.09 秒；脚本到达 `All test suites complete` | 同上 |
| 交付一致性 | 20 个代码/测试文件冻结 hash 无漂移；`git diff --check` 通过；HEAD/分支不变 | `/tmp/pr4-frozen-hashes.json` |

test-all 的 114 项跳过来自既有集成 opt-in（如 PG/library/模型切换）、仓库外私有病历/模型证据包、已退役路径、Docker/宿主进程元数据与可选快照/投影依赖；没有新增 PR4 跳过。它们不是本轮已验证的能力。平台验收使用其规定的完整离线集合，零跳过。初步进度更新曾只看到历史回放缺失，最终以完整日志中的上述分类为准。

全量测试顺序执行，没有并行两套；启动前检查 `pg_stat_activity`，最终两轮分别为 55 / 48，低于 60。独立库分别是 `yxdp2_authwf_pr4_verified_20261009_cdx_test` 与 `yxdp2_authwf_pr4_verified_all_20261009_cdx_test`。隔离报告的数据库连接分别有 7994 / 11802 行，唯一库名仅为各自上述 `_test` 库，nonlocal-attempts 均为空，未写 `pharmacy_review`。报告目录为 `/tmp/pr4-acceptance-verified-isolation`、`/tmp/pr4-test-all-verified-isolation`。

结束后核对两库连接均为 0，已删除并查询确认不存在；早期重跑/中止库也已删除。仅删除本轮创建的 `frontend/node_modules` 与 `agent-runtime/node_modules` 主仓依赖软链（删除前核对精确目标）；主仓依赖未动。无服务重启、真实模型调用、SSH、stage/commit/push。

验证过程如实记录：首轮平台验收 2026 项中两项失败，分别是本工作区缺 agent-runtime 的 `ajv` 依赖、运行中增加用例导致已加载包装器断言旧计数。临时软链主仓 agent-runtime 依赖后该 3 项 Node 用例通过；重新冻结后平台验收曾完整通过 2026 项、0 跳过。随后核对 `authoring_form_service._project → parse_form.model_dump` 的真实响应，确认原 JSON 字符串 dirty 比较不能处理 DTO 默认值/键顺序，主动中止自己的 test-all（KeyboardInterrupt，未记作通过）。先新增两项失败用例（33 项中 31 过/2 败），修正比较后 33 项全过；最终完整验证以此后的冻结版本结果为准。前述已完成/已中止测试库均已删除。

## Claude 浏览器验收入口

1. `/skill-studio/create`：同页切“流程 · 串几个步骤”；补齐卡片后核对；有必改时无法生成，未完成可保存。
2. `/skill-studio/create?draft_id=<真实流程原稿>`：原稿恢复；切两种模式；依据/随附文件/样例；390/1440 无横向溢出；排序按钮键盘可达；平台必改定位焦点。
3. 卡片“新建一个能力”：服务器预填子稿；取消、刷新、Apply 未发布、发布后返回固定版本、父稿并发/删卡、返回失败重试。URL 不带原文/资料列表。
4. 生成后现有精确版本编辑页 → 返回步骤填写；或 `/skill-studio/create?mode=workflow&skill_id=<能力>&version_id=<版本>`：真实图可逆编辑/复杂只读、精确版保存冲突；已发布版只读。

截图与真实浏览器走查未在本轮执行，由 Claude 负责。本报告不声明像素验收或真实能力运行成功。

## Now / Later / Not needed

- Now：PR4 填写、设计稿、固定版本与输入选择、平台检查、原稿/版本恢复、精确发布能力返回；按上述原始失败与验收项完成。
- Later：流程 PR5 分步试跑/发布/详情/正式运行；AI 批注 PR5 同页挂载；没有提前增加这些界面。
- Not needed：新 runner/服务/持久域、DDL、模型或预算/证据/发布政策修改、大规模真实模型验证。禁止的 MiniMax/Paseo/SSH/服务重启/commit/push 均未触发。
