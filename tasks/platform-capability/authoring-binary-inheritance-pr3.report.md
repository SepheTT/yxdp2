# BIN-PR3 实施报告

状态：**BLOCKED（本轮冻结 5d 工作树及指定验证、平台 2226 项零跳过均通过；Git index/merge 元数据写入受沙箱限制，且最新 origin/main 已再次前进至 937，尚未合入/验证）**。实施开始：2026-10-09；本轮合并复验：2026-10-10。以下原实施记录保留为历史，本轮结论见“合并主干”小节。

## 目标、基线与授权

唯一目标：表单六角色 file_id 在 prepare 按宿主规则冻结，generate 通过既有正式 candidate/apply 复制原 bytes；专业会话新增/替换/删除由直接用户 API 授权，不能由模型候选或工具伪造。文件改动使旧确认、prepared 与试跑核对失效，旧版本和 library 原件保持独立。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-binpr3`，分支 `feat/authoring-binary-inheritance-pr3`，初始 HEAD 与本地 origin/main 为 `f3e9b73c6b06083223620bce28fb25f434c2cae0`。初始只有未跟踪 `.codex-out/`，保留未改。已读 AGENTS.md 决策标准、两份优先规范、Skill 创建协议和能力导航、二进制计划全文及 BIN-PR1/PR2 report。实施授权来自用户对已确认计划 §6 BIN-PR3 的明确请求，不再重复申请接线确认。

现场 owner/签名：`prepare_form/generate_form/_apply_generation`、`read_assets`、`assemble_form_candidate/serialize_form_skill_md`、`project_baseline_snapshot/submit_candidate/apply_session`、`_deep_agent_package_uploads(draft)`、`GeneralAuthoringDraftStore._session_update`、`get_file_or_raise/resolve_file_reference_path` 已核。只读 GET products/method-types/capabilities/skills/packages/kb documents/rule collections 可用；这证明运行环境库存接口可用，不证明本工作树已加载。没有新业务 skill/package/template/知识/规则库存创作。

原始缺口：BIN-PR2 已支持精确基线全量复制，但表单 `read_assets` 把 binary 作为 library_only，后续 generation 明确拒绝二进制继承。最短修法是在现有表单 generation 和 Redis session CAS 接入宿主状态，不新增存储、执行轨或上传接口。

## 改动清单

| Owner / 文件 | 改动 |
| --- | --- |
| `schemas/general_authoring.py`、`api/v1/general_authoring.py` | 新增 member 用户操作请求和 `POST /sessions/{id}/bundle-assets/operations`。add 只接受 file_id/role；replace 明确 target_ref、旧 SHA-256、confirmed；delete 明确目标/hash/confirmed。不接收路径、actor、声明 hash 或宿主状态 |
| `authoring_bundle_asset_service.py` | 在 BIN-PR1 helper 上接 ACL/active 原 bytes resolver；扩展脚本/README 文本限定；支持无基线创建、顺序操作和状态恢复，复制前后重核源；上传增量在加载前核完整包配额 |
| `general_authoring_session_service.py`、`general_authoring_draft_store.py` | 操作复用 owner/CAS/lease；active/applying/applied 新操作拒绝。同 ID 同载荷回放原响应，异载荷冲突。清空文本 undo/确认锚点，要求重新核对候选；候选/模型写边界使用最新宿主摘要和删除禁写集合 |
| `general_authoring_service.py` | 唯一 package serializer/compose 入口接 frozen operations；正式 apply 在事务写前和落盘后重新核 ACL/源 hash。基线比较只比较原冻结事实，不把派生操作/来源字段误判为基线漂移；保留原幂等提交和包清理分支 |
| `schemas/authoring_form.py`、`authoring_form_compile_service.py/assembler.py` | 不新增表单上传 API；在 form 输入保存直接用户显式操作，在 generation_json 存冻结资产/digest。宿主附件与模型文本候选分离，prepare 使用完整 bytes 构成真实目录摘要，generate 引用同一冻结 generation，先查 durable apply 再核未提交源 |
| `authoring_form_service.py` | 未 apply 的恢复 GET 重核冻结来源，失效时保留原稿并要求 prepare；已 apply 优先返回精确结果。返回上一代已落版清单供新的 form revision 确认目标，不回写历史版本 |
| `api.ts`、表单 `FormPage/DirectoryPreview/use-authoring-form` | 六角色真实路径/size/hash，binary 禁 text preview；替换选择精确旧目标，删除确认旧 hash；冲突保留原文与操作选择；文件编辑立即撤销 prepared/检查项/旧试跑资格 |
| `AuthoringBundleAssets.tsx`、共享 `AuthoringSessionPanel.tsx` | 专业 authoring shell 薄摘要与直接用户确认组件，共用 create/revise shell，不改详情/resources 主体。上传仍走 library；重试同一操作编号；操作后重新核对候选 |
| 测试及 `offline_manifest.json` | 新隔离 PG/API/DOM 测试，更新原“binary 外部引用/拒绝继承”回归为新契约。manifest 只在末尾追加 BIN-PR3 组 |

没有 DDL、历史回填、真实模型调用、模型/预算/证据门或知识绑定改动，没有主仓 checkout 改动、服务重启、SSH、commit/push。

## 与计划及现场差异

1. 现场表单编译主入口位于 `authoring_form_compile_service.py`，不是仅 service/assembler；扩展既有签名，保留 workflow 分流、原文 serializer、正式 apply 和稳定 generation。
2. 表单显式操作使用原 form PUT 的 `asset_operations` 增量，随 expected_revision CAS 保存；专业会话使用计划中的 operations endpoint。不新增第二组 form 上传/操作路由。prepare 从直接用户输入建立宿主操作记录，模型不获得这些字段。
3. 新 create 没有物理基线，复用同一 helper 的显式空基线；不制造临时假脚本或另一种存储。replace/delete 操作按顺序重放，支持对已新增/已替换文件继续显式操作。
4. 自动保存后当前 revision 不再有旧 generation，因此增加只读 `last_applied_generation`，让替换/删除仍有精确旧目标；它不使旧试跑获得当前版本资格。
5. 宿主操作 CAS 的旧 hash 属于继承/上传源。尚未落版的文本候选 hash 不替代它；新增候选文本仍在候选编辑边界，摘要标注“尚未落版”，不伪装为已落盘操作目标。
6. 旧表单曾作 library_only 的文件在新版本仍保持外部引用，只有用户显式添加才复制到新包；不补写旧包。未知旧冻结事实要求重新 prepare；已有 durable apply 不因源归档/变动而重建版本。
7. 未改第 1 期 PR5 详情/resources，也未接 BIN-PR4 publish/snapshot/runtime mount/content export 完整性门。本 PR 的 READY 不代表后四方端到端完成。

## 验证

定向最终运行 103 项通过、零跳过（65.903 秒；含新增 13 项隔离 PG，表单 73 项和专业组件 5 项 DOM 在对应 wrapper 内执行）；前端 tsc 通过。所有后端运行先 bootstrap 测试隔离，不读本地配置文件；写入仅专用 `bin_pr3_20261009_test`，临时 storage 与私有 Redis，非 loopback 网络被测试 guard 阻断。两套全量脚本串行，每套启动前检查 pg_stat_activity，≥60 每分钟等一次。

定向覆盖四个 binary 角色逐路径原 bytes、size/SHA-256/来源；脚本/README 限定；跨用户/归档/私有源拒绝；prepare 后 bytes/角色/revision 变化；恢复同 generation，提交后源变动/Redis 过期仍返回同一版本；同名必须显式 replace；delete hash/CAS/确认/active lease/重放；删除不改 library/旧 version；候选不能复活已删路径或伪造宿主操作；表单原文/知识绑定/试跑回归。fixture 使用签名小 bytes，仅证明原内容承载，不证明 Office/PDF 解析质量。

DOM 验证确认目标/hash、取消不操作、409 保留上传选择和操作载荷、同编号重试、宿主 binary 目录不走文本预览、自动保存后目标仍可选择、文件操作使试跑失效。

执行中初轮沿用旧“二进制不入目录”断言而失败，按新契约改为 bytes/独立版本断言；准备失败缺摘要的 KeyError、候选文字 hash 与宿主 CAS 目标混用已修。补跑一条测试曾与平台验收共享测试库初始化，遇到 migration lock 后 fixture 的 users 表缺失；该次没有完成用例，不记通过，最终串行重跑。

首次平台运行 2128 项、零跳过，只因原表单默认值精确字典断言缺新增空 `asset_operations` 字段失败；已更新该默认值断言，原文逐字段比较保留。随后冻结版平台运行 2130 项、零跳过、1 个既有词法检索性能断言失败：`test_large_toast_vectors_return_bounded_candidates_within_4_seconds` 为 4.486514 秒（阈值 4 秒），其余通过；该测试和检索实现未修改。运行后段聚合连接数曾为 62；不将负载直接认定为因果。串行独立复核前连接数 57，同一用例原阈值通过（整个 fixture/用例 19.197 秒）。第二次完整重跑 2130 项、零跳过、失败 0、错误 1（575.609 秒）；原性能用例通过，但既有病历 `test_two_submissions_only_one_owner_and_durable_cancel` fixture 的 `document_parse_runs UPDATE` 报 PostgreSQL `out of shared memory`、`max_locks_per_transaction` 提示。未改该用例或数据库参数。结束后只读检查：连接数 54、45 个 granted lock、4 个持锁 PID，本测试库连接/锁均为 0；锁配置仍为 64/100/0（每事务锁/最大连接/prepared）。test-all 随后独立串行启动，见下表。

### 最终结果与阻断

| 验证 | 实际结果 | 证据文件 |
| --- | --- | --- |
| 定向隔离 PG、表单与既有 BIN-PR1/2 回归 | 103 项，失败 0、错误 0、跳过 0，65.903 秒；wrapper 内执行表单 73 项 DOM 和专业组件 5 项 DOM | `/tmp/bin-pr3-focused-final-verified.log` |
| 冻结版平台第 1 次 | 2130 项，失败 1、错误 0、跳过 0，792.977 秒；既有 4 秒性能断言为 4.486514 秒 | `/tmp/bin-pr3-acceptance-final.log` |
| 原阈值独立性能复核 | 1 项通过，19.197 秒（含 fixture）；不修改性能阈值或实现 | `/tmp/bin-pr3-perf-recheck.log` |
| 冻结版平台第 2 次 | 2130 项，失败 0、错误 1、跳过 0，575.609 秒；既有病历 fixture PostgreSQL shared memory/lock 错误，BIN-PR3 用例均通过 | `/tmp/bin-pr3-acceptance-final2.log` |
| `scripts/test-all.sh` | 退出 1；后端 14456 项，失败 1、错误 0、跳过 114，1313.444 秒；既有 300 文档性能断言 2.627380 秒，阈值 2.5 秒 | `/tmp/bin-pr3-test-all-final2.log` |
| 原脚本 HMAC proxy 阶段（因前段失败，随后单独执行） | 3 项通过，0.14 秒，退出 0；不把它记作 test-all 整体通过 | `/tmp/bin-pr3-proxy.log` |
| 前端 `tsc --noEmit` | 退出 0 | `/tmp/bin-pr3-tsc-final.log` |
| `git diff --check`、index、冻结文件 | diff check 通过；index 为空；25 个实现/测试文件 SHA-256 与冻结记录一致，报告另计 | `/tmp/bin-pr3-frozen-files.json` |

114 个 test-all 默认跳过来自既有 opt-in PG、历史私人/真实模型/沙箱材料、退役执行路径、OS 进程元数据与 Node projection 等条件，本轮没有扩大 scope 去启用。平台两次冻结运行均为零跳过，但均未整体通过。没有修改检索代码、上述性能测试或病历 fixture，也没有调大数据库配置。性能耗时差异及一次锁容量错误证明共享环境下全量结果未稳定闭合，不能从时间快照直接断言具体并发任务的因果。连续全量已遇到不同资源/耗时失败，按决策标准停止整套重复执行；全量复验仍是本 PR 的必要验收缺口，不把检索/基础设施修复自行纳入 BIN-PR3。

平台第 1 次启动连接数 45。独立性能复核启动连接数 57。平台第 2 次启动前每分钟检查：60、61、66、72、60，等待五分钟后降为 55 再启动。test-all 在平台进程退出后启动，连接数 54。两套全量未重叠。平台两次和 test-all 的持久隔离日志均只记录专用测试库名，nonlocal-attempts 日志均为 0 bytes；没有打印连接字符串或配置凭据。

测试进程结束后专用库连接数 0，已删除 `bin_pr3_20261009_test`，再查 pg_database 为 0；无 force、无终止其他会话。仅删除本轮创建的 backend/.venv、frontend/node_modules、agent-runtime/node_modules 三条依赖 symlink，主仓实际目录未改。清理证据 `/tmp/bin-pr3-cleanup.log`。最终 HEAD 与本地 origin/main 仍为初始 SHA；没有 stage/commit/push，原 `.codex-out/` 保留。未在线更新 origin/main 引用，不声称并行 PR5 的远端状态已复验；Claude 合并前须按计划 §5 再核冲突文件和入口签名。

## Claude 浏览器走查步骤

1. 先确认浏览器后端/前端已包含本工作树增量及确切 SHA；本轮未重启主服务。按本 PR 范围走查，不改第 1 期 PR5 的详情/resources 主体。
2. `/skill-studio/create` 能力模式填写三项必需原文；上传可用的 xlsx/docx/pdf/png，分别选输入样例/输出样例/模板/参考文件。核对后应看到四个规定落点、真实 size/hash，无“仅文件库”假状态；binary 不出现文本解码预览。
3. 生成未发布版本，核网络 generate 的 revision/prepared_hash 和返回精确 version。下载/查看落盘内容按实际包核 SHA-256；样例继续作为显式试跑输入/对照，不能自动当本次输入，参考文件不能被当 KB 依据绑定。
4. 在允许试跑的走查环境核对旧试跑后修改文件；prepared、检查项确认和试跑发布资格应立即失效。保存/刷新后也不能沿用旧 run 认可新 revision。
5. 添加同名新文件，核对必须拒绝隐式覆盖。选择“替换目标”的完整旧路径，确认展示旧 SHA-256；确认后重新核对生成，路径保持、新 bytes 替换，旧 version/library 原件不变。大小写/NFC 等价名也不得自动重命名。
6. 对已落包文件点移除；取消确认应完整保态；确认应携带精确 target/hash。重新生成仅影响新版本，文件库原件和旧包仍可读。角色改变先显式删除旧落点，再添加新落点；不可静默搬移。
7. 在另一标签页推进 form/session revision，再提交当前标签页操作；409 应保留本页正文、上传文件和确认目标，不自动覆盖或重选目标。
8. 专业 `/skill-studio/ai-create` 的精确版本修订入口查看文件摘要；新增、选定替换目标、删除分别通过直接用户 operations 请求。聊天“删除附件”或 candidate JSON 不能执行该操作。操作后需“重新核对候选与目录”，旧文本 undo 不得撤销用户文件操作。
9. prepare 后使上传源 bytes/权限/active 状态变化，再 generate 或恢复未提交表单，应要求重新核对；已有 apply 后 Redis 会话过期/源变化应仍恢复同一 version，不产生第二包。
10. 旧外部附件表单只改文字：旧附件不能被偷偷补进目录。点“显式添加到新版本”后只进入新版本。真实模型、浏览器、正式发布门、实际沙箱及内容导出本轮均未执行，不能用本报告的离线通过代替这些事实。

Now：BIN-PR3 实现已完成；规定全量通过仍未闭合，当前 PARTIAL。Later：BIN-PR4；Claude 合并前浏览器走查。Not needed：新基础设施/DDL、历史回填、真实模型评测、详情重写、模型/证据策略改变。

## 合并主干（2026-10-10，为 Claude 桌面浏览器走查准备）

### 基线、冲突与改动保存

本轮唯一目标：保留全部未提交 BIN-PR3，接入最新主干，解决冲突并完成指定离线验证；不提交。初始 HEAD 仍为 `f3e9b73c6b06083223620bce28fb25f434c2cae0`，分支仍为 `feat/authoring-binary-inheritance-pr3`。本轮 fetch 首先得到 `a4a89f238dc25ce645fc4f5cc20270d57cd67d45`（#843，含 PR5、批注及额度改动）；验收期间共享 origin/main 前进到 `5dcd5039dec169dad3a261501616f6ff9a40f1b2`（#844）。后者作为本轮最终冻结目标。

先把 21 个 tracked 改动与所有 untracked 文件完整备份到 `/tmp/bin-pr3-main-merge/original/`，原始 patch、文件清单/hash 也保留。执行 `git merge --no-ff --no-commit --autostash origin/main`，停止于未提交 merge。autostash 原对象为 `a993689d7eb3dfe411bb48e68adfd825208c7b03`；沙箱阻止 `git stash apply` 写 index，因此使用原 HEAD、合入主干和备份的 BIN-PR3 文件逐个三方合并。19 个文件与三方输出逐字节一致；其他新实现/测试文件原样保留。`.codex-out/` 保留，运行日志由外部记录器追加，未人工改写。

六个重叠文件的处理：

| 文件 | 处理 |
| --- | --- |
| `general_authoring_draft_store.py` | 自动三方合并，保留主干语义和 BIN-PR3 宿主资产 CAS/重新核对要求 |
| `FormPage.tsx` | 保留 PR5 返回/继续创建及主干批注交互，只加入 BIN-PR3 随附文件替换/删除接线 |
| `FormPage.dom.test.tsx` | 两边用例并存，最终能力填写页 74 项 |
| `api.ts` | 保留主干 API/type，只加入文件操作及宿主摘要字段 |
| `test_authoring_form_frontend.py` | 唯一 wrapper 文本冲突：采用主干动态解析总数、全部通过且 fail/cancelled/skipped/todo 均为 0 的校验；不恢复固定 73 项断言 |
| `offline_manifest.json` | 唯一 manifest 文本冲突：保留全部主干组及顺序，仅在最末尾追加 BIN-PR3 组 |

初次平台验收唯一错误是原词法 fixture 缺失：冻结的 a4 主干树不含 `backend/tests/fixtures/lexical_generic_corpus.json.gz`，`LargeScopeRecallTests.setUpClass` 报 FileNotFoundError；不是表单分析失败，也不是本轮 PG 锁错误。新 #844 主干包含该 fixture。本轮未修改词法检索实现、计时阈值或测试逻辑，直接逐字节引入 #844 的 38 个已提交上游文件增量（包括 fixture、既有检索修复、测试和证据文件），manifest 仍仅末尾追加 BIN-PR3。BIN-PR3 除 manifest 的必要主干追加外，24 个源码/测试文件保持原冻结 hash。

PR5 的 `SkillDetailPage.tsx`、详情/编辑路由、`skill_resources_service.py`、`api/v1/skills.py` 都与最终 5d 主干逐字节一致；没有引入第二套详情/resources 主体。BIN-PR4 发布、snapshot、runtime mount、content export 完整性仍不属于本轮。

### Git 状态与 Claude 交接

**最终实时核对的额外阻断：**在第二轮验收及清理结束时，共享 `origin/main` 再次前进到 `93711c8586cbe001ac2f252b8825132f6aa02cae`（#846，包含新的检索投影/查询步改动，相对 5d 有 57 个文件增量）。这批文件尚未接入本工作树，也没有使用本轮 2226 项结果替它背书。本轮验证仅覆盖已冻结的 5d；“合并当前最新 origin/main”的完整目标尚未完成。沙箱已明确阻止 Git 状态刷新，因此交付可核对的冻结工作树和脚本，不继续在不可写 merge 元数据的条件下追逐并行主干并重复整套验收。Claude 后续仍须接入其启动时核对的最新主干，保留 BIN-PR3，并验证那次新增冲突/增量。

沙箱先后拒绝了 autostash 恢复、`refs/stash`/`MERGE_AUTOSTASH` 写入、`git merge --abort` 和最终白名单 `git add`（均为 Operation not permitted/index.lock/ref lock）。因此**工作树内容已接入最终 5d 主干，但 Git index 与 pending merge 元数据尚未完成更新**：HEAD 仍为 f3，MERGE_HEAD 仍为 a4，原 MERGE_AUTOSTASH 标记尚在；不把这些状态说成已经完成最新主干的 Git 合并。

Claude 在可写本工作树 Git 元数据的执行环境中先运行：

```bash
bash /tmp/bin-pr3-main-merge/stage-resolutions.sh
```

脚本不创建提交。它先核对分支、HEAD、5d 仍为 origin/main 的祖先、允许的 MERGE_HEAD 与 `/tmp/bin-pr3-main-merge/source-hashes.json`，仅暂存 63 个白名单文件（BIN-PR3、精确新主干增量和报告；不含 `.codex-out/` 或依赖链接），将 pending merge parent 从 a4 更新为已验证的 5d，清除已经手工恢复的 MERGE_AUTOSTASH 标记，最后核对 staged/worktree hash、无未合并项及相对 5d 的任务 diff check。脚本只收口已验证的 5d，不会自动引入 937 或以后的主干增量；文件/分支/merge 引用漂移会停止。不要再 stash pop/apply 原对象，以免重复套用已恢复的改动。

`bash -n` 已通过；实际 Git 写入步骤因上述沙箱限制尚未完成。两份原始备份和测试冻结哈希保留，不需要覆盖无关工作或提交代码。本轮相对冻结 5d 的 BIN-PR3 diff check 通过。初始全量 index 的空白告警与传入 a4 主干完全一致（345 行诊断，均来自既有证据日志），未清理这些上游历史材料。

### 本轮实际验证

本轮只运行定向测试和平台验收，**没有运行 test-all**。所有 PG 验证启动前检查 pg_stat_activity，只有 <45 才启动，≥45 每分钟等待；串行、专用 *_test 库、私有 Redis、临时 storage、mock 路由和测试网络隔离；未读取本地配置文件或打印连接串/凭据。未重启 8000/8091/3000，未改主仓 checkout、模型/预算/证据门，未 SSH、commit/push 或进行手机适配。上游证据目录中的历史 test-all 日志只是合入文件，不是本轮执行记录。

| 验证 | 实际结果 | 证据 |
| --- | --- | --- |
| BIN-PR3、BIN-PR1/2、表单及 PR5 定向后端 | 119 项通过，失败/错误/跳过 0；48.483 秒；含表单及文件操作 DOM wrapper | `/tmp/bin-pr3-main-merge/backend-targeted-first.json`（当时结构化结果） |
| 表单页与流程页 | `npm run test:authoring-forms` 退出 0；126 项通过/零跳过（6+7+74+33+6）；能力页 DOM 74、流程页 DOM 33 | `/tmp/bin-pr3-main-merge/forms.log` |
| 批注失败文案与直接用户文件操作 DOM | 分别 3、5 项通过，零跳过 | `/tmp/bin-pr3-main-merge/failure-message.log`、`binary-dom.log` |
| 能力中心 | `npm run test:capability-center` 退出 0，包含其入口、列表、详情/执行视图检查；TAP 汇总 16 项通过、零跳过，其他脚本断言同样完成 | `/tmp/bin-pr3-main-merge/capability.log` |
| tsc | `tsc --noEmit --incremental false` 退出 0；#844 没有前端改动，该结果适用于最终同字节前端 | `/tmp/bin-pr3-main-merge/tsc.log` |
| 首次平台（a4） | 2210 项，失败 0、错误 1、跳过 0；405.836 秒；唯一错误为缺失词法 fixture 的 setUpClass | `/tmp/bin-pr3-main-merge/platform-first.log` |
| #844 / 词法 fixture 定向复核 | 61 项通过，失败/错误/跳过 0；123.694 秒；计时阈值未改 | `/tmp/bin-pr3-main-merge/main-refresh-targeted.log` |
| 最终平台（5d 工作树） | **2226 项，失败 0、错误 0、跳过 0；502.128 秒，脚本退出 0** | `/tmp/bin-pr3-main-merge/platform.log`、`platform.json` |
| 任务 delta、冻结文件、交接脚本 | 相对冻结 5d 的任务 diff check 通过；62 个源码/测试/主干文件测试前后 hash 一致；报告另计，最终 63 个白名单 hash；脚本 `bash -n` 通过 | `/tmp/bin-pr3-main-merge/source-hashes.json`、`stage-resolutions.sh` |

定向日志整理发生了一次记录错误：119 项的原始日志被新增复核日志替换，因此只引用已保存的当时结构化结果，不声称缺失日志可查；随后改名运行中日志又使 61 项复核的结果汇总器读旧路径失败（wrapper 退出 1），但该 unittest 日志已完整输出 `Ran 61 ... OK`、零跳过，测试库清理成功。这不是测试用例失败；最终平台脚本独立退出 0、零失败/错误/跳过。没有因此改测试或重复运行已通过的 61 项。

PG 启动连接数依次为 41（119 项）、35（首次平台）、44（61 项）。第二轮平台按分钟等待 49、52、48、49、45，降到 43 后启动；没有在 ≥45 时启动。四个本轮创建的专用测试库均已删除，cleanup 记录 remaining=0；不使用 force，不终止其他会话。三个保留的测试隔离目录 nonlocal-attempts 日志均为 0 bytes。已移除本轮创建的三条依赖 symlink，仅移除链接，不改主仓实际依赖目录。

### Claude 桌面浏览器走查清单（本轮未执行）

视口固定为 1440×900，可追加 1280×800；仅桌面。先确认浏览器前后端实际加载本工作树的合并后文件与哈希，不能把现有 8000/8091/3000 的健康检查当成已加载本增量；本轮未启动或重启这些服务。使用无隐私测试文件，保存 URL、精确 version_id、关键请求/响应和截图。

- [ ] **PR5 默认入口与详情**：从能力中心默认进入详情，查看指定版本；名称、用途、输入、输出、处理方式与保存原文一致。版本选择、运行权限、目录/文件/关联资源与详细配置入口保持 PR5 行为；没有重复的 BIN-PR3 详情主体。详情/resources 本轮保持主干原实现，BIN-PR4 的二进制发布/挂载/导出完整性仍不在本轮范围。
- [ ] **表单与 AI 批注**：`/skill-studio/create` 三项必需原文、保存/继续填写、刷新恢复可用。分析期间 UI 可取消；引文只能标注对应字段，越栏条目不污染其他字段。带 continue/returnTo 的入口保持原返回目的地；流程创建子能力后可继续填写并返回父流程。
- [ ] **六角色与原内容**：添加无隐私 xlsx/docx/pdf/png 作为输入样例、输出样例、模板、参考文件，再加合法脚本和 README。逐项核对落点、size、SHA-256；binary 不提供文本解码预览。prepare/generate 使用同 revision/prepared_hash，生成新未发布版本；从可用的原内容读取/下载入口核对 bytes/hash，入口缺失记为缺口，不用文本预览替代验证。
- [ ] **继承与隔离**：从精确已保存版本修订，只改文字再生成，全部原文件仍在新版本，旧版本与 library 原件不变；历史 library_only 附件不自动补入目录，只有“显式添加到新版本”后才进入新包。参考文件不自动成为 KB 依据，输入样例不自动作为本次试跑输入。
- [ ] **明确替换/删除**：同名文件不隐式覆盖；选择完整旧路径作为替换目标，确认框展示旧 SHA-256。取消不改变任何选择；确认只影响新版本。删除同样携带精确 target_ref/旧 hash/confirmed；改变角色必须先显式删除再添加。保存并刷新后，仍能选到上一代已落版目标。
- [ ] **检查与试跑失效**：已有准备、检查确认与旧试跑后修改文件，应立即失效并要求重新核对/生成/试跑；保存、刷新不能恢复旧试跑对新 revision 的发布资格。仅在允许的走查环境执行真实试跑，不把离线 DOM 通过记为正式试跑成功。
- [ ] **专业会话直接用户授权**：在精确版本修订的专业 shell 中，新增/替换/删除请求走 `/general-authoring/sessions/{id}/bundle-assets/operations`；复核 expected_revision、operation_id 和目标/hash。操作后重新核对候选与目录；旧文本 undo 不撤销文件操作，模型聊天或候选 JSON 不执行用户文件操作。
- [ ] **冲突与重试**：另一标签页推进 form/session revision，再提交旧页操作；409 保留正文、文件、目标及操作载荷。重试使用原 operation_id，不重复添加/删除；相同编号不同载荷被拒绝。进行中会话/正在 apply 的文件操作被拒绝。
- [ ] **源失效与恢复**：prepare 后在授权测试数据中改变源 bytes/可见性/active 状态，未 apply 的 generate/恢复要求重新核对且保留稿件；已完成 apply 后源变化或会话过期仍返回同一 version_id，不创建第二包。旧版本和 library 原件继续可用。

以上均是待执行步骤；本报告不声称浏览器、真实模型、正式发布、实际沙箱或 BIN-PR4 四方链路已经验证。

Now：5d 冻结工作树的实现、冲突解决和指定验证通过；Git 写入与接入再次前进的 937 主干仍 **BLOCKED**。Claude 可用核对 hash 后的白名单脚本收口 5d，再完成其启动时最新主干的合入及必要增量验证，最后按桌面清单走查。Later：BIN-PR4，以及浏览器/真实试跑所证明的事实。Not needed：test-all、性能阈值放宽、数据库参数修改、详情重写、模型/预算/证据门修改、服务重启、手机适配。
