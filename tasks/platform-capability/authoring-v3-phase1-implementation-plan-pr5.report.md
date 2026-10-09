# 第 1 期 PR5 实施报告

**READY：PR5 实施与指定离线检查完成。默认入口合并仍以 Claude 完整浏览器验收为准；本报告没有宣称真实运行或像素验收通过。**

## 交付范围与基线

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authv3`。
- 分支：`feat/authoring-v3-phase1-pr5`；实施基线及本轮 HEAD：`22fb839a8bd2776695d1f800f266c1ce0241e2b7`。
- 最终复核时本地 `origin/main` 已由其他任务推进到 `fb4e82128c9c68eb5ee3d51b0178597fd32cb861`；本轮没有 fetch/rebase 或改变授权基线。
- 依据：已批准的实施计划 §4.4、§4.6、§5 PR5；没有修改计划或扩展其他期工作。
- 完成条件：能力详情精确展示所选版本、保留既有内容与运行权限；默认创建入口统一到表单，专业模式和深链保留；指定离线检查通过。入口合并还须 Claude 完整浏览器验收。
- 已观察的问题链：详情路由仅占位；编辑跳转未透传版本；resources 原接口选最佳版本，运行列表没有能力/版本过滤；默认创建分散在能力库、首页、创作中心和路由登记。分别修复这些直接原因。

## 实施结果

### 能力详情

替换 `/skills/{id}` 占位，使用现有 Header、Main、Card、Tabs、Table、Dialog、EmptyState、Button 和运行结果组件。主标签为“能力文件 / 版本 / 运行记录”；目录与随附资料、正式运行与发布前试跑分别采用子标签，避免多来源上下堆叠。

- 版本选择贯穿文件、运行记录和专业编辑；版本切换重置分页、预览和比较，丢弃旧请求响应。错误 version_id 明确提示，不静默选别的版本。
- “专业编辑”直达现有 `/skills/{id}/edit?version_id=...`，补齐版本及合法 tab 透传；最终临床、通用提示词、流程编辑器仍按原路由分流。按钮遵守目标编辑器的角色、访问配置和开关，不因详情可读就开放编辑。
- 版本表支持切换和现有快照比较。当前发布指针与历史快照分别显示“已发布 / 历史发布”；未保存快照的版本显示“未发布”。
- “下载目录包”复用 #818 的按版本导出 API，遵守既有 owner/admin 和能力类型限制；有历史快照的版本可下载，未发布且无快照的版本禁用。
- `GET /skills/{id}/resources?version_id=...` 仅为现有 service 小扩展；不传参数保留原语义。精确版本必须属于能力，否则 404。已发布/历史版只读该版本快照；缺快照不回退可变 package。草稿使用该版本目录并保留 package ACL。
- 正文权限与现有快照一致：创建者/管理员可读，其他账号仅文件摘要。已知文本扩展名以严格 UTF-8 读取并保留 CRLF；含 NUL、解码失败、二进制及超过预览上限的文件只列文件信息。路径必须在目录内。
- 外部资料只显示该版本实际保存的 form metadata 引用，进入文件库仍走资料自身 ACL；没有把当前 KB 绑定冒充历史资料。旧能力没有保存目录时展示真实空态与专业编辑入口。
- 正式运行列表增可选 skill_id、skill_version_id，SQL 在共享计数及分页前过滤，保留 case/general/病历及上级运行的既有权限条件。发布前试跑不进入此列表；详情从本人 form 关联指针读取，再重新 GET 持久化结果并核对 skill/version/purpose，复用现有结果、来源及产物组件。
- “运行已发布能力”遵循当前已发布能力与原 entry shell/launch contract，不把正在查看的历史版本或草稿误标为可运行版本。

没有新增详情表、下载平台、运行轨、证据门、发布资格或模型策略。13 个生产文件的增量包含既有入口、客户端类型与路由登记；后端只涉及 resources 精确读取和运行列表过滤。

### 默认入口与专业模式

| 位置 | 默认动作 | 其他入口 |
| --- | --- | --- |
| 能力库主按钮及空态 | 创建能力 → `/skill-studio/create` | 创作中心保留；详情带当前列表 returnTo |
| 首页能力创建 | `/skill-studio/create` | 沿用原 member/admin 权限 |
| 创作中心能力卡 | 创建能力 → `/skill-studio/create` | 专业模式 → 原 `ai-create?kind=skill` |
| 创作中心流程卡 | 原 `ai-create?kind=workflow` | 不改流程创建能力 |
| 路由登记与全局搜索 | 创建能力为表单路由 | 旧对话路由登记名为专业模式 |
| 表单继续填写 | 原本人持久草稿恢复 | 保留返回来源，未新建能力库对象类型 |

表单、详情和编辑兼容 `return_to` / `returnTo`，复用现有站内路径清洗；编辑和运行结果返回到精确版本详情，再保留原能力列表上下文。专业模式聊天、临床 product 深链与 revision 操作没有改动。详情开放到原资源可读角色；member 工作流编辑兼容入口可达，最终提示词/临床编辑器仍保留原 admin 限制。

## 验证证据

`scripts/test-all.sh` 最终重跑 exit 0：14363 项后端测试，0 failure / 0 error / 114 skip，耗时 911.854s；随后 HMAC proxy 3 项通过（0.10s），完整脚本结束。114 项为既有全量跳过，不满足零跳过证明；零跳过要求另由平台验收验证。日志：`/tmp/pr5-test-all.log`。`scripts/acceptance/run_platform_acceptance.sh` 最终重跑 exit 0：2041 项，0 failure / 0 error / **0 skip**，耗时 380.463s。日志：`/tmp/pr5-acceptance.log`。所有 Python 测试启用测试模式和 mock 模型；PG 用独立 `authoring_v3_pr5_1009_test`，测试数据为 synthetic fixture，临时 storage 不写生产目录。

| 检查 | 已执行结果 | 证据 |
| --- | --- | --- |
| `scripts/test-all.sh` | exit 0；后端 14363 项 / 114 既有 skip，HMAC 3 项通过 | `/tmp/pr5-test-all.log` |
| 平台验收脚本 | exit 0；2041 项 / 0 failure / 0 error / 0 skip | `/tmp/pr5-acceptance.log` |
| 新详情单测/API/前端 harness | 10 项通过，其中 harness 执行 14 项 DOM | `/tmp/pr5-policy.log` |
| 既有路由权限目录映射 | 4 项通过 | `/tmp/pr5-policy.log` |
| 新详情 PostgreSQL | 2 项通过：3 版本目录隔离/summary/404，规则发布权限、真实计数分页与权限/试跑排除 | `/tmp/pr5-pg-final.log`（补齐规则权限后 2 项 / 0.891s）；最终全量再次执行 |
| `npm run test:capability-center` | 通过；新详情 DOM 14 项；route ledger 77 physical = tracked = registered；25 个开关审计通过 | `/tmp/pr5-capability.log` |
| `npm run test:authoring-forms` | 6 项 API、7 项分析 API、39 项 FormPage DOM 通过 | `/tmp/pr5-forms.log` |
| entry-shell guard | 通过 | `/tmp/pr5-entry.log` |
| 专业创建可见性 / 导航 | 7 项 / 15 项通过 | `/tmp/pr5-visibility.log`、`/tmp/pr5-navigation.log` |
| TypeScript `tsc --noEmit --incremental false` | exit 0 | `/tmp/pr5-tsc.log` |

新详情 DOM 覆盖三标签、文本/二进制、版本切换竞态、分页重置、历史导出/未发布禁用、目标编辑器角色和开关、非 owner 限制、历史比较、运行精确过滤及返回链、试跑失败/错误版本/权限、缺文件/无记录/非法版本、通用/临床/流程编辑深链、默认/专业入口和实际客户端 query 序列化。表单新增测试核对继续填写及合法返回来源；原试跑与发布 DOM 继续执行。

前端测试进入现有 `test:capability-center` 脚本；后端模块追加到 offline manifest **末尾**，未重排旧清单，并追加现有 policy mapping 模块到 PR5 组。

第一次平台验收：2037 项，1 failure、0 error、0 skip；失败是 worktree 缺少 agent-runtime 的 `ajv` 依赖。用主仓现有依赖的临时软链解决，未改 dependency 或业务代码，受影响 Node 用例定向复核 3 项通过。

第一次全量：14363 项，1 failure、1 error、114 skip；两处均由本轮详情路由填入未登记的 policy ref 引起。已改为现有 `viewer_resource_acl`，不改权限目录及后端权限；4 项既有映射测试通过，并纳入末尾验收组。上述失败轮次不是最终通过证据。对照计划补齐了 PG 中已发布/草稿规则读权限的断言；2 项定向通过后，最终全量重新执行并通过。两次主动中止的平台验收仅用于冻结最终测试文件，不算完成记录；本轮未发生 too many clients。

## 浏览器与真实运行边界

本轮没有启动/重启服务、执行真实模型或真实发布，也没有浏览器像素验收；DOM 与 synthetic PG 成功不证明真实生成/试跑/发布闭环。不存在可作为真实 smoke 证据的 skill/version/run ID。

合并前仍由 Claude 在本分支匹配的前端/API 上从能力页完整走查：默认创建→继续草稿→原试跑/发布→详情，以及专业模式、临床/流程深链；打开一个既有通用能力和一个新能力，切两个版本、核对正文/目录包、成功及失败运行、非 owner 权限。两种宽度 1440/390 检查实际页面滚动、焦点和无横向溢出。源码使用 min-w-0、折行、固定表布局和可换行操作区，但不以此冒充像素验收通过。

已知数据边界：legacy clinical view 没有精确 skill_version_id 的记录不会被猜测归属到所选版本；本轮没有扩展其审计存储。历史外部资料缺少版本 metadata 时不补造引用；发布前试跑只展示本人 form 当前关联且匹配当前版本的持久结果，不承诺枚举全部历史试跑。

## 范围与清理

Now：PR5 详情、入口与离线验收。Later：Claude 浏览器合并门。Not needed：新基础设施、文件导出平台、运行/发布协议、全局策略或真实模型评测。

独立 `authoring_v3_pr5_1009_test` 测试库结束时活动连接为 0；非强制 DROP 成功，`pg_database` 复核匹配数为 0。`frontend/node_modules`、`agent-runtime/node_modules` 两个本轮临时软链已按原目标逐一验证并解除，主仓依赖目录仍存在。没有 staging、commit、push、SSH、生产库写入或模型/预算/证据配置变更；用户原有 `.codex-out/` 未动。本轮没有 rebase 或调整分支基线。

## 最终文件指纹

源码冻结清单：`/tmp/pr5-final-files.json`。以下 25 项不含本报告自身；清理后再次核对无变化。

| 文件 | SHA-256 |
| --- | --- |
| `backend/app/api/v1/skill_runs.py` | `7fc27d52502b71a8bb4e1cf8fac07fd1d5a11cdf8baf8da887c61f9780f85a50` |
| `backend/app/api/v1/skills.py` | `cbb17dbbe35397da9aea3e26f046dc8d221b6333a9b8f391fdfe55adfc0b2d86` |
| `backend/app/services/skill_resources_service.py` | `30d930f904367f59b4dfe1f4c77bdc67e574a316c4a58ad6dbfe9fe3af5815e8` |
| `backend/app/services/skill_run_router_service.py` | `5b46e60b77433ae4905e1d80c72d57cea4a852c148a42b6e3e1089f55e28bcc6` |
| `backend/tests/unit/test_authoring_form_frontend.py` | `c0fb48395769e4b8298e1e162b2df65a1c39fab19ff385110971e1de792a034d` |
| `frontend/package.json` | `3d7f78a765b2b968c935cfdf8b7b2102f65c071faafda8ae08c11c2d52602417` |
| `frontend/src/app/(admin)/skill-studio/SkillStudioAdminActions.dom.test.tsx` | `2320b047f22ad038bc82e6e4f4d0e4134b63acefc4a4019932d7d50a711fa893` |
| `frontend/src/app/(admin)/skill-studio/page.tsx` | `435303887226dae42c698ae75e5333dc5ad2f3328bb2053392add642e3590bcd` |
| `frontend/src/app/skills/[skillId]/edit/page.tsx` | `4b675b9af6af89c61df668f22e2471ee8cd7c0b13185de4ab06582b9b4ce7516` |
| `frontend/src/app/skills/[skillId]/page.tsx` | `98e9b571a765c850504dce227af6bdd4c2cd12008f231f593d6065d9ba6e81ee` |
| `frontend/src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx` | `3343d864395b201708f50eb7a7f9075ccec55571fb59f3ac554ebef6802167e0` |
| `frontend/src/components/capabilities/CapabilityLibraryPage.tsx` | `68772539719e1d48125bc5687222d338b263cf9039ce55588b6b99954e7a6fb8` |
| `frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx` | `5d6c36ec0bb3dde59d2c9dd172d15ccb914662cebfef25aa6bac69bc9c296464` |
| `frontend/src/components/skill-studio/authoring-v3/FormPage.tsx` | `dd0e8fbb0dd5a030e0a41411f269de800b953419621b7096013f10e54c67a1d8` |
| `frontend/src/lib/api.ts` | `2b88417a61ce9a282f7bbc1c112893438b34c1b05e072e96bb11b2dcc3c1ee67` |
| `frontend/src/lib/home-capability-links.test.ts` | `37ba3fa6689e5eb8e2cac6b5b16150ecad52acfb415aed89a19879cb7ab96b1f` |
| `frontend/src/lib/home-capability-links.ts` | `c51c7f0aa23eaac65ec38caf49a4d066c204a5497b3813e92bd39aed742ec74f` |
| `frontend/src/lib/product-capabilities.test.ts` | `74c7d6eb7cdbbcf0778c66a97810a21432c8b275285c7acec25ab1742bfae307` |
| `frontend/src/lib/product-capability-registry.json` | `a3eeeb427c0a2239011d7130c56c6102874aee934b5ad2e5d0bf7023714449f6` |
| `frontend/src/lib/skill-studio-ai-create-visibility.test.ts` | `2060c00abb3aab436664390357a2a4f8bf4841762d6e8c58f64131637de2c8cd` |
| `scripts/acceptance/offline_manifest.json` | `53b961b1ac6a8cfeb263bf21ecf03f20bb14fd45df490a1e11276d3d13ac242a` |
| `backend/tests/unit/test_ability_details.py` | `5eca6dc406622a1e8d4d30419b72d8fcc1a1860919b08214f0a7ca6a81c02cb6` |
| `backend/tests/unit/test_ability_details_pg.py` | `26bfd7d43a56438c09f8ef21aea2958fb8fe35718ba4eb990dda760e494d8b80` |
| `frontend/src/components/skills/SkillDetailPage.tsx` | `08a87de6dd8048719606f5c02d4bc5eea80986f4c85a1fad1e95f184d296723b` |
| `frontend/src/components/skills/SkillDetailPage.dom.test.tsx` | `2c2902431cb2f4dcf99510f7775370a3c4831c38cb91fbdf885343e536a88018` |

## 浏览器走查修复（2026-10-10，针对 10-09 晚走查）

**READY：本次下拉修复、DOM 回归和指定验收完成，平台验收零跳过，测试库已删除。**

本次仅关闭 Claude 浏览器走查反馈的同名版本辨识问题。用户提供的走查结果：创建能力与 returnTo、详情、能力文件/版本/运行记录、专业编辑的 version_id/returnTo、返回能力库均通过；PPI 单对象能力暂无正式运行属真实数据。上述为 Claude 的走查结果，本轮没有重新进行浏览器走查。

问题链：多个版本可以同名，顶部下拉原来只给名称与粗略状态，对比下拉仅给名称，缺少可用于辨识版本的保存时间及明确的当前发布标记。完成条件：两个下拉的版本选项可区分，并显示名称、与版本列表一致的时间及当前发布/历史发布/草稿状态；指定验证通过。

- 两个下拉共用“版本名 · 保存时间 · 状态”，时间统一为 `2026/10/9 18:20` 格式，版本列表同步使用该格式和状态用词。时间来自已返回的 `created_at`（保存时间），没有将其冒充独立发布时间。
- `is_published` 明确标记“当前发布”；其余有 `snapshot_digest` 为“历史发布”，无快照为“草稿”。用明确标记满足当前发布版的辨识要求，保留既有顺序。
- 若同名、同分钟、同状态仍重合，仅这些选项附加已有 `skill_version_id`，避免同一分钟保存的版本再次无法区分。选择值、已发布快照比较范围、版本切换及权限逻辑保持原有语义。
- 新增 2 项 DOM 回归：8 个 `authoring-revise` 同名版本的选项互异且含正确时间/三类状态，两下拉标签一致；同分钟同状态版本仍互异。另核对版本列表时间一致、当前发布标记及对比 API 原版本 ID。

前端验收包装器原来写死 DOM 的 `tests 14 / pass 14`，新增回归后会把 16 项全通过误判为失败。本次改为核对实际执行数等于通过数、执行数大于零、失败与跳过均为零，不再因新增用例误判。仅改测试包装器，不改后端生产代码。

Now：两个下拉及相应 DOM 回归、指定验收与报告。Not needed：手机/窄屏适配、接口或数据修改、其他重构、后端 test-all（无后端生产代码变更，仅更新前端验收包装器）。用户本轮明确不考虑手机/窄屏，覆盖报告前文旧的双宽度检查要求。

验证结果：

| 检查 | 本轮实际结果 | 证据 |
| --- | --- | --- |
| 修复前定向 DOM | 16 项：14 通过、2 新增回归失败、0 跳过，重现两类选项重名 | `/tmp/pr5-dropdown-dom-before.log` |
| 修复后 `npm run test:ability-details` | exit 0；16 项通过、0 失败、0 跳过 | `/tmp/pr5-dropdown-dom.log` |
| `npm run test:capability-center` | exit 0；详情 DOM 16 项通过，路由登记 77 项、25 个开关审计及既有能力中心/运行展示检查通过 | `/tmp/pr5-dropdown-capability.log` |
| `tsc --noEmit --incremental false` | exit 0，无诊断 | `/tmp/pr5-dropdown-tsc.log` |
| 修正计数后的 Python 前端包装器 | 1 项通过，内部 16 项 DOM 通过，0 跳过；1.782s | `/tmp/pr5-dropdown-harness-acceptance.log` |
| 最终平台验收 | exit 0；2041 项，0 failure / 0 error / **0 skip**；452.258s | `/tmp/pr5-dropdown-acceptance.log` |
| 测试库清理 | 独立 `authoring_v3_pr5_dropdown_1009_test` 删除前连接数 0，非强制 DROP 后 `pg_database` 匹配数 0 | `/tmp/pr5-dropdown-acceptance-summary.log` |

启动阈值按用户要求执行：首次启动前连接数依次为 70 / 69 / 60 / 58，在 ≥60 时每分钟复查；最终重跑前为 60，等待一分钟后降到 45 才启动。没有终止已有数据库连接或服务。

失败轮次单独保留：第一次启动使用了 SQLAlchemy 不接受的连接串格式，在初始化阶段退出、未执行测试，随后删除测试库并更正测试启动参数；日志 `/tmp/pr5-dropdown-bootstrap-acceptance.log`。第一次完整验收执行 2041 项，1 failure / 0 error / 0 skip，唯一失败为包装器写死 14 项而实际 DOM 16 项全通过；日志 `/tmp/pr5-dropdown-count-failure-acceptance.log`。这两轮不作为通过证据。修正包装器后定向检查与完整平台验收均重新执行并通过。

本小节对应文件的最新 SHA-256（覆盖前文对应文件的旧哈希）：

| 文件 | SHA-256 |
| --- | --- |
| `frontend/src/components/skills/SkillDetailPage.tsx` | `756887a6d73efe30de601a417f5e3c8cfc522f30afd433ca78aa3eb5b25671c0` |
| `frontend/src/components/skills/SkillDetailPage.dom.test.tsx` | `dbd0c9032c1cf550be3f504957096cabcd95e7a96eaf48e6de981ac20b2639cf` |
| `backend/tests/unit/test_ability_details.py` | `265f5594cc81324bb12155f8452fdd2e7b165adb859e9e03718d713ed3b6d45a` |


范围与清理：修改 `SkillDetailPage.tsx`、`SkillDetailPage.dom.test.tsx`、前端验收包装器 `backend/tests/unit/test_ability_details.py` 和本报告；原有 PR5 后端生产代码未再变更。未读取工作区 `.env` / `.env.*` / `secrets/`，未修改主仓或重启 3001/8012 实例，没有 SSH、staging、commit、push。验收使用既有隔离测试模式与 mock 模型。仅临时创建并在结束后移除本轮 `agent-runtime/node_modules` 软链；保留本轮开始前已有的 `frontend/node_modules` 软链及其他改动。
