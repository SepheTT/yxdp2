# B1 开发交付

当前补充：用户提供的 Claude 浏览器复验六项均通过；本轮按钮小修与前端全量已完成，后端全量当前挂起且中断受权限阻塞，尚未完成失败归因。当前进度见末尾“合并前收尾”，前文各 verdict 为历史记录。

结论：生产代码与自动化验证已完成；本地提交因沙箱拒绝 Git 索引写入而阻塞，未生成实现提交。代码和证据可交 Claude 独立审查。终点是完整创建草稿，不是运行版本；尚无真实 member 浏览器验收签字。

- 工作区：/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b1-authoring
- 分支：feat/b1-authoring-questionnaire-20261108
- 基线：623e08b9cd1cd3f69a7b2fa9ffdc9bfc324bfb7f，开工时与 origin/main 相同，工作树干净。
- 实现提交：未生成。git add 被系统权限拒绝，当前 HEAD 仍为 623e08b9cd1cd3f69a7b2fa9ffdc9bfc324bfb7f；不能把基线哈希冒充实现提交。
- 仅修改本 worktree。主仓仅提供 Python 解释器及临时前端依赖软链；未修改主仓代码、模型配置或服务。
- 没有 push、PR、应用服务重启、部署或真实技能发布。测试自带的隔离 Redis/PG schema 不属于业务服务。
- 用户已明确批准“完整创建草稿”终点，覆盖规格旧的 NEEDS_DECISION；没有实现 §11.3。

## §11.1 实现前技术核查结论

| 核查项 | 当前事实与实现结论 |
|---|---|
| HEAD / 入口漂移 | 指定 HEAD 为 623e08b9c，规格旧基线为 367eb7bcb；已现场重读 schema、form owner、assembler、compile、session、API 和前端调用点，没有按旧行号覆盖。 |
| generation_json 初始化、兄弟键保留 | _generation 只遍历 generations；_persist 深拷贝兄弟键但直接索引 generations。新 complete 首次写入建立 generations: []，使用独立 authoring_checkpoints，不使用旧 generation / preview / applied 回执。真实 PG 重开与共存断言通过。 |
| 来源稳定身份、正文定位 | 复用 library_file_service.get_file_or_raise 的当前 ACL 和 parsed-content 的实际文本段落。绑定 document / parse / IR、条目 ID、完整原文和上下文摘要；无 IR hash 的文本投影使用完整文本内容摘要。确认前重读并锁文件、文档和文本投影行；版本写入等待确认事务，之后旧确认过期。仅文件名、同一个数字或绑定文件不能闭题。 |
| 新旧 CRUD | create 显式 authoring_flow=questions_v1；持久化后 PUT 不能删标记、改轨或伪造宿主字段。可写 marker / typed edits 与只读状态分开；旧字段缺席不序列化、不迁移。旧文本、decision、checker、workflow 编译与恢复回归通过。 |
| shape-confirm 伪造面 | 现有公开 hash 本身不是新流程确认凭据。新流程普通 PUT 禁止修改 shape / shape_confirmation；仅现有 shape-confirm 的新分支签发宿主凭据。结论词必须先经 G8.labels，③不能借样式引入新业务选项。 |
| 隐藏模型调用面 | 核实 DescribeFirst、ReviewStep、prepare、shape proposal、analysis、旧 assist、session/candidate 入口。新流程不挂载旧自动副作用；未知草稿标记恢复前只显示恢复壳。服务端在模型、目录、路由/资格解析前拒绝旧出口，包括剥掉 source 标记而保留真实 draft ID 的请求。 |
| 容量与明确失败 | 新状态 UTF-8 总量 8 MiB；登记项 2000；问题 20000 且 manifest 8 MiB；派生问答投影 16 MiB；完成快照历史 16 MiB。原正文仍遵守既有单字段 262144 字符及普通文本总量 1 MiB。超限拒绝，不截断分母、答案或历史。隔离 PG 的 156 项和 360 项完整示意稿均保存成功；另有派生回读超限保留原数据的反例。 |
| member / feature gate / 测试来源 | 沿用 member 路由权限和 owner-only 草稿；admin 不能代另一 owner 确认。隔离 PG 创建合法测试 member 与合成参考文本，并复用资料 ACL。未更改真实账号角色、目录 acceptance 或 feature 配置。真实 member、本机构建 URL 和浏览器入口留 Claude 验收，不能拿测试认证覆盖当作真实登录证明。 |
| checkpoint 与旧生成共存 | complete 不创建 skill/version/run、不改变正文 revision；行锁冻结该 revision 的快照。GET 只读计算有效性，不走旧恢复写入。当前正文只从有效确认重建；旧快照保留但过期不能代表当前稿。 |

创建协议与能力索引已读。此任务是已批准规格中的平台创建接线，不创建业务 skill/package，不选择运行轨。复用 form owner、资料 ACL/原文读取、author_shape；新增只有骨架与创建确认合同。AGENTS 引用的 goal-2026-10-16.md 在本基线中不存在，未自行补写或以旧计划替代本轮明确规格。

## 实现与退场范围

①原话只进入创建记录；作者登记方面、字段、情形、条件、来源角色、计算/表示、原始表达及参数。时间字段与概括性说明由作者显式标注，只影响问法展开。参数与条件用稳定 ID 关联，不编译条件树或运行操作。

②69 个固定模板全部保留；未知维度留未展开占位，不能靠删客户端数组缩分母。字段×情形只按作者登记关联展开。不涉及必须有理由和影响范围；空字段清单还需明确说明。显示一个决定及全目录，没有“全部接受”。草稿、待定、过期均不计完成。

确认事务绑定 revision、题目、答案、三行回读、来源/依赖及目标旧值；使用稳定段落锚点，不能“找第一处相同文字”。确认、完成和结构编辑的幂等键按 owner + draft + request_id 收口；同键异内容或跨动作重用拒绝。双连接 CAS 只有一个胜者；失败整体回滚。

正文的七个原字段仍是一份权威。未确认输入、旧助手候选、样例与附件名不能成为另一条正文入口。显式共用决定由接收方单独确认；循环或悬空引用拒绝。自由文字引用无法判定时保守重核同方面，无关方面保留。仅改显示标题不重审业务答案；改材料形态撤销原范围下确认。

③手选空白表格/分节、栏目、展示范围，四个输出问题在此填写和独立确认。格式预览无患者结论，不自动 propose，不附默认业务标签。

④只显示完整创建草稿及“完整创建草稿已保存，尚未生成运行版本”。快照保存正文、样式、处理结果和当前实际采用来源的定位/摘要；不复制未采用候选或样例权限。

旧 ReviewStep、ShapeConfirm 的模型路径保留给旧稿和工作流入口，新流程条件分支不挂载它们，故没有为改文件清单而重写这两个组件。旧稿读取失败时的可见差异是只显示恢复壳，不先挂载未知类型的旧编辑器；原 ID 重试和成功恢复行为不变，DOM 已验。

## 两类合成展开与正文差异证据

- 合成材料说明：synthetic-materials.md。
- 完整展开记录：synthetic-expansions.json。PPI 原句原样保留，作者登记后得到 696 项，仍未解决 696 项；逐测次任务登记后得到 578 项，仍未解决 578 项。
- PPI 记录包含 P01–P11 的具体实例 ID：概括用途、单项因素、条件/参数、单次情形逐方面范围、范围外计划结束/时长、开立/实际执行/有效区间、数量/速率及不同缺口均有具体绑定；没有用泛问冒充这些实例。
- 逐测次记录包含 M03 重复/复测、M04 更正/新事件、M05 单位与范围分别缺失、M06 冲突载体的实例映射。没有把 90 项代理清单改成平台领域词表，也不宣称“90 种专业情形逐例验证通过”。
- 上述丰富展开稿没有医院答案，未冒充完成稿。隔离 PG 另用 156 项、360 项的完整示意答题稿验证真实保存闭环；不能把这两份机械示意稿说成真实 PPI/检验标准已齐。
- confirmation-diff.json 保存原话、候选正文、确认凭据、采用后正文以及改稿后的 stale 正文。候选阶段正文为空，确认后只在唯一目标出现一次，编辑后旧句撤出当前正文；其他未回答决定仍未解决。CRLF、否定、限定和“可能”逐字保留。
- 原话 UTF-8 SHA256：026de60a4b12d80f2d3b6d8e4d3075df4f368f43c0fa64085d94dad3e86f4dac。
- 真实 PG 对应测试：test_draft_isolation_forged_put_and_marker_removal、test_confirmation_idempotency_stale_retry_and_payload_conflicts、test_manual_full_roundtrip_zero_model_and_zero_business_records。完整快照 body 等于有效 sections，body_text 等于当前正文渲染；幂等不重复附句，修改不覆盖历史。

复现纯证据（不连接 PG，不导入启动迁移）：

    PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b1-authoring/build-evidence.py

## 测试命令与结果

先用主仓 venv 断言并打印 app.__file__，已确认是本 worktree 的 backend/app/__init__.py，未测试到主仓代码。所有 PG 测试串行运行在 tests.support.test_env 验证的 loopback *_test 库和独立 schema，不连接业务库写数据；未与全量测试并发。

最终相关后端回归：

    PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_questions backend.tests.unit.test_authoring_questions_pg.AuthoringQuestionsPGTests backend.tests.unit.test_authoring_form_service backend.tests.unit.test_authoring_form_assembler backend.tests.unit.test_authoring_form_pg backend.tests.unit.test_authoring_form_compile_pg backend.tests.unit.test_authoring_assist_service backend.tests.unit.test_authoring_assist_store_pg backend.tests.unit.test_authoring_form_analysis_pg backend.tests.unit.test_decision_authoring backend.tests.unit.test_general_authoring_api backend.tests.unit.test_general_authoring_workflow_v2 backend.tests.unit.test_general_authoring_session backend.tests.unit.test_general_authoring_service -v

结果：452 项通过，345.409 秒。backend-tests.log 保留经过连接格式/口令关键词过滤的结果。初轮 450 项中的旧 GET 空 body 错误已追到错误包装器并修复，最终该组全通过；没有修改旧期望来迎合新完成门。

最后材料形态变更与旧列表/非法 ID 补验：

    PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_questions_pg.AuthoringQuestionsPGTests.test_checkpoint_retries_title_change_and_immutable_history backend.tests.unit.test_authoring_form_pg.AuthoringFormPGTests.test_list_paginates_owner_summaries_and_filters_finished backend.tests.unit.test_authoring_form_pg.AuthoringFormPGTests.test_unknown_and_malformed_ids -v

结果：3 项通过，10.404 秒；final-scope-tests.log。

前端依赖临时软链到主仓 frontend/node_modules，交付前移除，不提交软链：

    cd frontend
    npm run test:authoring-forms
    ./node_modules/.bin/tsc --noEmit --incremental false

结果：18 个测试文件、334 项通过，含新问卷 DOM 9 项、原 FormPage 160 项、workflow/decision/checker/样式与 API 回归；TypeScript 退出码 0，无诊断。frontend-tests.log 和 typescript-check.log 可复核。没有引入新框架、安装依赖或运行浏览器/生产构建。

新 DOM 证明：根入口无旧助手/目录请求；不预选处理方式；完整目录不随逐题显示缩小；保存候选不自动确认；保存中继续输入不被迟到响应覆盖；CAS 冲突保留输入并给出显式重读；③从空白独立确认；完整保存后同 ID 重开；来源拒读无缓存摘录；离页后的首次保存响应不改新页面 URL；时间角色由作者显式登记。

## 零模型、零运行与污染隔离

新流程 PG 测试在调用入口设置“一调用即失败”的 spy：LLM 结构化调用、作者路由/资格、runtime readiness、organize_checks、旧 assist call、session create/turn/apply、general task、skill stream、host run、encounter child。创建、保存、来源确认、单题确认、样式及 complete 均通过，spy 未被调用。

新 DOM 把 describe/review/prepare/generate/proposal/analysis/catalog/qualification/run 设置成抛错入口，正常手工链路仍通过。服务端还验证直接请求旧出口、剥离 source marker 的 session/candidate 路径在可能解析模型或目录之前被挡。

新路径真实 PG 闭环断言 skills / skill_versions / authoring_drafts / general_runs 没有新增行，generation_json.generations 仍为空。旧流程回归在隔离测试库创建的旧合同产物不属于新路径产物。

没有执行真实模型资格评测或模型调用，没有改模型、路由、温度或 provider 配置。旧合同中关于资格门的单测使用 mock，不是运行模型资格套件。禁止模型及供应商没有被选择或保留为新路径配置。

assistant_suggestion 不能闭题；author_text 保留原话与明确作者身份，source_text 必须重读实际原条款。公共 PUT 伪造正文、备注、输出或 hash 被拒绝；不把引用核验写成临床蕴含已证明。

## Claude 浏览器重点与未决边界

Now 已验：固定骨架、明确展开、逐题确认、原文来源、状态/失效、CAS/幂等/回滚、完成快照、零模型/零运行、旧合同回归。验证摘要和产物 hash 见 verification.json。

Later，仍需 Claude 独立验收：

1. 确认本机 URL 实际运行本 worktree/build，再用真实 member 从空白走 A1–A8；不能拿当前主仓页面或 admin 截图代验。本轮未重启/部署，因此没有该项浏览器证据。
2. 正常 UI 手工登记字段/情形/时间角色、参数条件关联，检查 P01–P11 及独立检验清单。696/578 项是结构展开记录，作者确认负担及专业可理解性尚未验；不得删题提高完成率。
3. 完整捕获请求和控制台，核没有自动助手请求，检查无预选、错误焦点、窄屏目录/按钮、回读与当前/历史正文差异。没有完整网络捕获就不能声称无 4xx/5xx。
4. 用合法合成文本 fixture 检查资料选择、全文分页、前提/脚注、撤权和改版；新来源选择目前针对已有解析文本条款。图表不能冒充文本证据；无法取得所需上下文时留待定，不声称表格/PDF核准通过。
5. 两标签页冲突、迟到保存、修改共用决定/材料形态后过期、旧快照不复活，以及刷新/列表重开。再各打开旧文本、decision、checker、workflow 样本确认未被新组件接管。
6. 长自由文本、很多同方面关联回读或大量历史会达到明确容量门；本轮证明两份完整示意稿可存和超限不截断，不把未填业务答案的丰富展开稿说成完整专业稿已验。

B2 运行声明/source_rows/计算、正式版本、模型辅助、试跑诊断、真实同输入回归、PDF核准、真实专业人员语义走查和 B6 准确性均未做；没有伪造已通过。自由文本临床冲突或适用性仍由作者/专业评阅者判断。

Not needed：新服务、新数据库列、DSL、领域词库、全局模型/发布政策变更、额外模型裁判或大规模模型基准。

## 提交阻塞（实际系统权限）

已经执行精确白名单 git add，没有使用 git add -A。系统返回：

    fatal: Unable to create '/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.git/worktrees/yxdp2-wt-b1-authoring/index.lock': Operation not permitted

该 worktree 的 Git 索引实际位于主仓共享 Git 元数据目录；本会话可写工作区代码，但该索引路径不可写。索引仍为空，没有形成半次暂存或提交。未修改主仓代码，未改权限、未换索引、未移动 Git 元数据、未删除锁文件或尝试提权，也没有绕过限制。

本轮唯一交付卡点是 Git 索引写权限。实现及证据均保留在指定 worktree；恢复正常 Git 写权限前不能完成用户要求的本地提交。前端依赖软链已移除。

## 实际改动白名单

以下 40 个文件均属于本任务；可复制清单见 files.txt。没有 stage 其他用户文件。

    backend/app/api/v1/general_authoring.py
    backend/app/schemas/authoring_form.py
    backend/app/schemas/authoring_questions.py
    backend/app/services/authoring_assist_service.py
    backend/app/services/authoring_assist_store.py
    backend/app/services/authoring_form_analysis_service.py
    backend/app/services/authoring_form_assembler.py
    backend/app/services/authoring_form_compile_service.py
    backend/app/services/authoring_form_service.py
    backend/app/services/authoring_questions.py
    backend/app/services/authoring_trial_diagnose_service.py
    backend/app/services/general_authoring_service.py
    backend/app/services/general_authoring_session_service.py
    backend/tests/unit/test_authoring_questions.py
    backend/tests/unit/test_authoring_questions_pg.py
    frontend/package.json
    frontend/src/components/skill-studio/authoring-v3/AbilitySteps.tsx
    frontend/src/components/skill-studio/authoring-v3/DescribeFirst.tsx
    frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx
    frontend/src/components/skill-studio/authoring-v3/FormPage.tsx
    frontend/src/components/skill-studio/authoring-v3/QuestionChecklist.tsx
    frontend/src/components/skill-studio/authoring-v3/QuestionSource.tsx
    frontend/src/components/skill-studio/authoring-v3/Questionnaire.dom.test.tsx
    frontend/src/components/skill-studio/authoring-v3/QuestionnaireWorkspace.tsx
    frontend/src/components/skill-studio/authoring-v3/ResumeFormsDialog.tsx
    frontend/src/components/skill-studio/authoring-v3/questionnaire-model.ts
    frontend/src/components/skill-studio/authoring-v3/use-authoring-form.ts
    frontend/src/lib/api.ts
    frontend/src/lib/authoring-form-api.test.ts
    tasks/b1-authoring/REPORT.md
    tasks/b1-authoring/backend-tests.log
    tasks/b1-authoring/build-evidence.py
    tasks/b1-authoring/confirmation-diff.json
    tasks/b1-authoring/files.txt
    tasks/b1-authoring/final-scope-tests.log
    tasks/b1-authoring/frontend-tests.log
    tasks/b1-authoring/synthetic-expansions.json
    tasks/b1-authoring/synthetic-materials.md
    tasks/b1-authoring/typescript-check.log
    tasks/b1-authoring/verification.json

verdict：B1_BLOCKED（仅 Git 索引写权限；代码、自动化验证与交付证据已完成，未提交）

## 降负担修改（任务日期 2026-11-08，交付 2026-11-09）

**当前结论：工程修改、两类实测及自动化回归完成；完整验收仍阻塞在浏览器环境。** 终端 Chrome 启动以 SIGABRT 结束，清理报 EPERM；已授权浏览器工具也返回 host unavailable。没有浏览器通过结果、截图或真实 member 签字，不把 DOM/PG 结果冒充正常浏览器验收。Git 提交不是本轮阻塞项：本轮按指示没有尝试 add/commit，交由 Claude 提交。上文原 B1 报告和 verdict 为上一轮历史，本节为当前修订结论。

唯一实施依据为 `b1-burden-fix.md` 的 FIX_READY / §8 Now。保留旧 69 模板及 `generic_judgement_questions/v1` 实例生成方式；新增创建期 v2 合同，受保护轨仍叫 `questions_v1`。没有修改工作区外的 B0/B1 规格、业务技能、运行轨、模型配置、路由、温度或发布策略。创建协议和能力索引已读，沿既有 form owner、来源读取/ACL、CAS、样式和 checkpoint 接线；不创建业务 skill/package，不查询业务库来假设没有旧稿。

### 实现与退场

- 固定 32 个通用 family 完整分区 69 模板。v2 默认按主题填写；原子目录仍完整保留，旧单题编辑用于独立例外、补题与范围修订。v1 继续按原路径读写，主动升级保留原答案、直接凭据和历史，不补造组确认。
- `shared_decisions / group_drafts / group_confirmations / resolution_bindings` 分开存候选、动作和当前指针。一个决定对应一个模板；组确认一次行锁、一次 CAS、一次事务，绑定完整成员、旧目标、决定版本、来源上下文适用声明、完整压缩名单及正文变化。普通 PUT 不能写凭据；跨 G、跨 family、伪造名单、跨动作 request_id 复用均拒绝。
- 登记矩阵支持多行、明确选中行之间复制关联和稳定 ID 回填。范围有“未明确／当前封闭集合／不涉及并说明理由影响”三态，v2 不把空关联当全部。现有登记行可申请名称、角色或关联修订，批准前保留旧分母；修订历史留存。
- 共用回答只写一份，作者主动选当前名单；其他格、未保存候选和直接例外受到保护。可在一个主题中共用一次 N/A 理由输入，仍逐模板留候选与去向；已有计算不能以空计算清单声明关闭。候选保存不采用，新增成员不自动沿用。
- G6 分三表；impact 具有六类缺口的内容格，也允许作者明确声明这些缺口共用一份影响说明。不同格保留独立片段和来源，不把 impact 当第七种缺口；处理方式切换、部分输入保存和重开保留文字。异步选条款按最新格与整表内容合并，不覆盖等待期间的新输入；切换另一个已保存 draft 时重置主题表、登记、样式与原话缓存，同 draft 和首次保存中的新输入仍保留。
- 回读显示公共答案、来源及对应必要上下文、适用范围、完整采用/未采用/例外名单、当前句与候选句；G1/G2 同时展示实际登记清单。只读关联决定按引用展示，不连带批准。相同配对集合才压缩显示，不制造 A—乙/B—甲。
- 修改决定版本仅撤销实际订阅成员和传递依赖；新完整依赖声明保护独立例外，旧/未知自由文字保留保守重核。v2 新确认中，作者登记的参数关联由宿主强制绑定值、单位和边界，不能以“依赖已完整”或空依赖清单删除；缺定义时可保存候选但不能采用，参数 N/A 不作为可用定义。修改参数只使实际关联成员过期。例外改空、待定或过期不回退父答案；保存例外会将其移出拟沿用名单。改回旧文字不复活旧版本。来源撤权覆盖当前、组回读、历史、影响格、正文变化和快照，也防止前端缓存回显；移除不可读绑定后仍可明确手填作者替代。
- 正文按“决定身份＋版本＋目标 section”生成一次，不按同字去重。实例映射记录当前真正凭据、成员摘要、准确绑定与正文锚点/位置/摘要，N/A、创建记录和输出形状有明确去向。`confirmation_hash` 覆盖逐叶凭据，不只 hash 组 ID。
- 主进度显示主题表与待重核数，同时分别显示本轮确认动作数、有效独立答案数及完整实例分母。旧直接凭据另列，不把旧 shape 的多个内部凭据冒充本轮点击次数。③输出表、来源适用名单和手选样式同一次确认，G8.labels 仍独立批准。
- complete 只核验并冻结当前 revision 的有效正文、决定/组引用、全量实例映射和来源，不顺便批准剩余项。错误可定位到所属主题和具体实例。保持 `generations: []`，零 skill/version/run；模型、资格、旧 session/compile/运行出口继续在调用前拒绝。

v2 退场的是原子实例排队主导航、逐接收者选择 reference、逐实例重复正文/回读，以及对明确独立关系无条件整方面撤销。旧非问卷、workflow、decision、checker 的行为不被新流程接管。

### 两类实际负担与分组

使用原 23/28 要素的合成登记，另写明 69 模板的工程答题包及明确范围差异；不是随机填串、医院默认值或临床标准。参数数值、单位、端点未被伪造，稿件明确不代表业务答案齐备/运行准备。PG 另采用一条实际合成资料及附注，验证来源适用一次确认和撤权，不声称该条款证明专业语义正确。

C 为显式表/例外确认动作，A 为模板下明确范围内的独立回答；不同模板同字不合并。影响格若分别作答，按独立格计 A；此包对六类缺口明确声明共用影响说明。网络幂等重试不计新 C，保存候选/登记不计 C，完整保存另列。

| 组 | PPI 实例 | PPI C | PPI A | 检验实例 | 检验 C | 检验 A |
|---|---:|---:|---:|---:|---:|---:|
| G1 | 41 | 5 | 12 | 18 | 4 | 6 |
| G2 | 30 | 5 | 11 | 22 | 4 | 6 |
| G3 | 127 | 6 | 16 | 146 | 6 | 15 |
| G4 | 89 | 5 | 14 | 114 | 6 | 14 |
| G5 | 21 | 2 | 4 | 11 | 2 | 3 |
| G6 | 294 | 4 | 9 | 182 | 5 | 9 |
| G7 | 42 | 5 | 10 | 65 | 7 | 13 |
| G8（含③） | 52 | 4 | 12 | 20 | 4 | 12 |
| 合计 | **696** | **36** | **88** | **578** | **38** | **78** |

两类各一次完整保存，正常总动作 **37 / 39**。一次共用 unread 修改后只重确认实际受影响成员，内容 C 为 **37 / 39**；连同前后两次完整保存为 **39 / 41**，低于规格的 45/49 预算。missing/unreadable 仍有效，旧完整快照过期、新快照有效，重开同一 draft 验证通过。

32 次基础主题确认外，PPI 额外确认分布为 G1/G2/G3/G6 各 1；检验为 G3/G4 各 1、G6/G7 各 2。每次处理同一 family 的明确子集，未隐藏合并无关主题。A 为本合成包实测，不能当作真实专业任务所需答案数。

**U/T 未取得真人证据。** 没有记录目标作者的资料查找、登记、输入、阅读与恢复耗时；没有声称作者可在一小时完成。浏览器脚本即使后续通过，也只是预置答案的自动化工程走查，不替代两类各一位目标作者的 C/A/U/T 和理解验收。

### 无漏项与可回查证据

- `burden-fixtures.py`：明确的作者合成答案、共用范围、时间角色和迟后差异；无平台业务分支。
- `burden-synthetic-evidence.json`：与旧 `synthetic-expansions.json` 冻结实例 ID 逐项相等，696/578 不变；每模板归属一个固定主入口。
- `burden-pg-evidence.json`：真实隔离 PG / API 的两类保存、重开、修订与再确认。保留全部组凭据、决定目录、有效正文及逐叶映射，不依赖测试库销毁后不可追踪的临时记录。
- 两份证据均含“原实例 ID → 模板/准确方面—字段—情形配对 → family/行 → 决定 ID/版本 → 当前组凭据/成员摘要 → 正文锚点、位置、摘要或创建/输出/N/A 去向”。每叶恰一个当前去向；正常完整包的组成员互斥，并集分别等于全部 696/578 项。
- `verify-burden-evidence.py` 独立重连上述表，校验成员摘要、决定快照、来源上下文适用声明和整体正文摘要。两份证据×两类共四组全部 PASS；`burden-coverage-verification.log`。
- 42 个 missing 实例只用一次组动作可解决；unread/conflict 等不随之关闭。长 CRLF 原话共用正文只出现一个决定，42 个独立成员与同一正文锚点仍在；同字不同模板/来源不按文本合并。

以上是工程覆盖及保存一致性证据。P01–P11、Q01–Q90、M03–M06 的专业入口/业务正确性需审阅者另核，不能把实例守恒当作专业验证。

### §7 测试及反例落实

新增 `test_authoring_question_groups.py` 20 项、`test_authoring_question_groups_pg.py` 10 项、`QuestionGroups.dom.test.tsx` 16 项，另扩 API 测试。原 B1 和旧 authoring/workflow/decision/checker 回归保留。

| 覆盖 | 已通过证据 | 尚未通过部分 |
|---|---|---|
| T01–T03 | 69 模板、32 表、原 ID/分母分区；42 missing 一次动作；候选不入正文/完成门 | — |
| T04–T08、T20、T22 | 版本及传递依赖过期；独立/引用父参数的例外；空/待定不回退；同表另一处理不被撤销；新字段与空计算前提；改回旧字不复活；legacy/unknown 保守边界；登记参数强制边、先确认定义且只撤销关联成员 | — |
| T09–T15 | 精确配对压缩、名单先展开、筛选形成显式子集、跨 family 拒绝、N/A 前提与必需入口、空格不互补、同字不同决定；六类影响各格保留；G1 实际登记回读 | T10 的真实浏览器呈现未验 |
| T16–T19、T21 | 来源重读/上下文/撤权与历史脱敏；前端缓存边界及新作者替代；PG 双连接 CAS；幂等/跨动作冲突；整组失败回滚；来源写入等待锁；共享环和悬空凭据不提供去向 | v2 组件失败保存/迟到响应 DOM 与通用队列 CAS 回归已验，未冒充真实浏览器双标签页操作 |
| T23–T27 | 长共用文本去重与容量明确失败；③拒绝 shape-only/旧名单；逐叶完成门、错误定位；v1 显式升级保留直接历史；整表与登记保存竞态、异步条款选取不覆盖新前提/其他格、不同 draft 缓存隔离、离页迟到及部分输入重开 | — |
| T28–T30 | 两类完整合成包真实 PG 闭环，修改后重确认及快照；新流程模型/资格/运行调用即失败仍完成，零业务运行记录；标题不改变骨架/分组 | T28 正常浏览器全路径、真实 member 登录未验；真人理解和 U/T 留后续 |

### 全部回归命令与结果

解释器路径按用户指定，已先断言 `app.__file__` 为本 worktree 的 `backend/app/__init__.py`。PG 通过 `tests.support.test_env` 校验 loopback `*_test` 库并创建独立 schema；所有 PG 组串行，未与后端全量并发。没有操作业务库。前端只临时软链主仓依赖，未安装或改写主仓依赖。

最终完整相关后端回归（`burden-parameter-backend-regression.log`）：**482 项通过，584.713 秒**。此前两次 479 项完整回归也通过（585.547 / 566.512 秒；`burden-backend-regression.log`、`burden-final-backend-regression.log`），随后补了共享环/悬空及登记参数强制依赖反例，最终 482 已包含这些测试。

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_questions backend.tests.unit.test_authoring_question_groups backend.tests.unit.test_authoring_question_groups_pg.AuthoringQuestionGroupsPGTests backend.tests.unit.test_authoring_questions_pg.AuthoringQuestionsPGTests backend.tests.unit.test_authoring_form_service backend.tests.unit.test_authoring_form_assembler backend.tests.unit.test_authoring_form_pg backend.tests.unit.test_authoring_form_compile_pg backend.tests.unit.test_authoring_assist_service backend.tests.unit.test_authoring_assist_store_pg backend.tests.unit.test_authoring_form_analysis_pg backend.tests.unit.test_decision_authoring backend.tests.unit.test_general_authoring_api backend.tests.unit.test_general_authoring_workflow_v2 backend.tests.unit.test_general_authoring_session backend.tests.unit.test_general_authoring_service -v
```

阶段的旧稿计数、例外候选移除、完整映射与来源替代补验（`burden-final-scope-tests.log`）：**60 项通过，521.810 秒**。

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_questions backend.tests.unit.test_authoring_question_groups backend.tests.unit.test_authoring_question_groups_pg.AuthoringQuestionGroupsPGTests backend.tests.unit.test_authoring_questions_pg.AuthoringQuestionsPGTests -v
```

阶段另加共享环/悬空凭据反例（`burden-reference-negative-tests.log`）：**1 项通过，1.423 秒**；此项在 479 和阶段 60 日志之后追加，已纳入最终完整 482，不把它冒充包含在早期计数内。

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_question_groups.AuthoringQuestionGroupsTests.test_shared_cycles_and_dangling_receipts_never_supply_a_resolution -v
```

参数强制依赖补验（`burden-parameter-tests.log`）：**2 项通过，9.541 秒**。这两个反例先证明未确认参数无法采用、完整空依赖不能删边、参数变更仅撤销实际成员，再纳入完整 482 回归。合成包仅调整确认顺序，把既有参数定义放到登记关联的条件之前，C/A 不变。

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_question_groups.AuthoringQuestionGroupsTests.test_registered_parameter_edges_cannot_be_removed_by_complete_empty_dependencies backend.tests.unit.test_authoring_question_groups_pg.AuthoringQuestionGroupsPGTests.test_registered_parameter_dependency_is_host_enforced_and_member_specific -v
```

最终前端在 `frontend` 执行（`burden-source-race-frontend-regression.log`、`burden-typescript-check.log`）：**19 文件、351 项通过；TypeScript 退出码 0，无诊断**。此前 `burden-final-frontend-regression.log` 的 348 项和 `burden-parameter-frontend-regression.log` 的 349 项也通过，后加异步条款选取与切换草稿缓存隔离反例并纳入最终 351。

```bash
npm run test:authoring-forms
./node_modules/.bin/tsc --noEmit --incremental false
```

纯合成展开/全组证明、UI 压缩 fixture、覆盖证据独立校验（`burden-pure-evidence.log`、`burden-coverage-verification.log`）：**36/88、38/78；四组覆盖验证 PASS**。

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b1-authoring/build-burden-evidence.py
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b1-authoring/verify-burden-evidence.py
```

阶段回归也留档，均为当时测试集合的通过结果，随后由上述当前结果覆盖：`burden-pure-tests.log`（两个纯单测模块，29 项 / 12.414 秒）、`burden-pg-tests.log`（新增 PG 类早期 6 项 / 212.989 秒）、`burden-frontend-regression.log`（前端早期 342 项）。最初纯旧 B1 模块 14 项也通过；单独 DOM 的阶段检查后扩成当前 16 项并纳入最终 351 回归。不把阶段计数相加冒充不同测试总数。

本轮所有正式落盘测试命令均可通过 `run-checked.py <log> <原命令及参数>` 实时过滤含口令 URL / 密钥格式后执行。前端和后端命令分别在上述目录运行。现有上一轮日志、原合成展开与精确字节差异证据没有删除或重写。

### 阻塞、执行边界与交付

- **Now 的剩余阻塞**：T10/T28 真实浏览器验收。命令 `node tasks/b1-authoring/browser-check.cjs` 在页面加载前失败，**0 个浏览器断言、0 张截图**。授权浏览器 inventory 也无法连接 host。详见 `burden-browser-block.json`、`burden-browser-tests.log`。`BROWSER.md` 和隔离 harness 是后续具有正常浏览器授权环境的复现材料，不能当作本轮通过证据。
- **Later**：两类真实目标作者的理解与 C/A/U/T；冗余 manifest 收窄及迁移；模型辅助、运行版本与后续 B2/B3。不把它们混入本轮工程实现，也不以临床默认值填齐答案。
- **Not needed**：新生产创建器、新数据库表/服务、DSL、多层继承解释器、领域词库、跨 G 一键接受、批量 HTTP 单题确认、模型/部署/发布改造。隔离 UI 测试页面已停止，不是新的应用服务。
- 没有模型实际调用、Git add/commit、push/merge、服务重启、部署或发布；没有绕过权限拦截。只改本 worktree，保留全部上一轮未提交工作。`files.txt` 包含完整生产、测试及证据白名单；临时 `frontend/node_modules` 软链在交付前移除。
- **过程偏差如实记录**：我在读取测试辅助文件时曾回显带默认测试口令的示例连接串；随后停止原样读取，测试日志改为落盘前实时脱敏。没有在报告中重复该串，交付文本扫描未发现含口令 URI。不能把这一过程偏差表述为从未发生。

代码和证据可交独立审查，但当前缺少规格要求的浏览器通过结果，因此不签 `READY_FOR_REVIEW`。

verdict：B1_BURDEN_BLOCKED

## 轻量版（2026-11-09）

**结论：创建页已改成“10 件事”，进阶不再是完成门；工程实现可交独立审查，真实浏览器验收由 Claude 接续。** 本节覆盖本轮轻量实现，前文保留为上一轮历史，不沿用其中的 32 表完成门或浏览器阻塞 verdict。

### 目标、接线与边界

完成条件是：名称、原始需求、材料类型具备最小信息，十道核心题均有当前有效的作者确认，最后一次服务端完整保存成功。进阶全空、未登记字段/条件/参数、没有自定义样式，均可完成。核心确认失效、核心实际来源不可用、真实引用失效或结构不完整仍拒绝完成。

根因是旧完成门绑定全实例确认与独立样式确认；仅把旧表藏起来仍会阻塞。因此新增明确的 `authoring_questions/v3` / `b1_light/v1` 分支，沿用现有 form owner、ACL、行锁、revision、幂等和不可变 checkpoint，不新增生产表、服务或执行轨。普通新建进入轻量版；v1/v2 的 GET 不迁移，需主动点击“改为确认 10 件事”。

已读创建协议、能力来源索引与当前 owner。这里不创建或发布业务 skill/package，不接运行；判断型运行的硬判/非硬判/临床验收字段 N/A（本轮只保存作者要求）。用户已批准原型和接线方向，本轮据此实施，不重复索要确认。事实源为 `authoring_form_service.py`、`authoring_questions.py`、`authoring_question_groups.py`、`general_authoring.py` 和文件库 ACL owner；没有查询业务库来猜测资产库存。工作树引用的旧 goal 文件不存在，当前目标以用户指定的三份轻量合同及已认可原型为准。

### 界面、文案与原型对应

依据：`/Users/ryan/.yxdp2/ppi-small-model-exp/ui-proto/b1-ui-spec.md`（含第一轮修改记录）、同目录 `b1-light-proto.html`；完成合同按 `b1-light.md`、`b1-semifill.md`、`b1-burden-fix2.md` 的优先级承接。

| 原型说明 | 正式实现与对应 |
|---|---|
| §3.2、§5.1 首屏 | `LightQuestionnaireWorkspace.tsx`：名称 → 一句话需求 → 无预选材料类型 → 可选依据资料。沿用“先说说，你想检查什么”“不必一次写全，后面会分成 10 件事核对。”等原文；资料对话框查询真实 member 可绑定的文件，取消不改变选择。 |
| §3.3、§5.2 四步及单题工作区 | 写下需求 → 核对与补充 → 确认内容 → 保存完成；十题目录、单题卡、即时整理内容、底部上一题/下一题/保存草稿/确认这一题。结果用词先于信息不足。没有演示切换、一键示例或全部确认。 |
| §5.3、§5.4 题目、写法与字段 | `authoring-light.ts`、`LightCoreEditor.tsx` 逐题使用原型的短名称、题面、解释、句式、字段、选项及提示。正式页对应原型的“从空白开始”：只显示中性句式，不把专业示例写入真实值；没有领域默认答案。 |
| §5.4 判断标准 | 四种方式无预选。主动选择“使用所选资料”后，唯一资料才对应；核对办法默认收起、选填。记录标准、自写、组合需明确主要办法；组合至少两种办法或两份不同资料。共用只复制明确勾选的方面，仍只确认本题。 |
| §5.4、§5.5 四题“不涉及” | 一次性记录、范围外与计划、时间与先后、多条记录均将“不涉及：具体含义”放首项；选择不计进度，确认后才计入。保留旧具体输入，改选可继续用。单次记录照常检查，不被排除。 |
| §5.4 信息不足 | 共同办法＋稀疏差异；差异明确对应方面。继续判断不产生最终结论；条件性结论必须有条件和已定义用词；按范围处理须引用有效范围约定。核对表不变成必填矩阵。 |
| §5.8、§5.9 提示与错误 | 浅琥珀提示“还有 N 件事没确认”，提供去第一件/先保存草稿，明细默认折叠。输入错误在尝试前进或确认时显示；定位错误、保留原话。自身和实际依赖变化显示重新确认。 |
| §3.4、§5.7 摘要 | 当前有效十题、实际资料名称与版本、已采用补充、按通常判断处理的主题/方面、系统只读说明。每题可返回修改；有效共用补充按决定身份显示一次，列出准确适用范围。候选与失效内容不进入有效正文。 |
| §3.5、§5.7 成功页 | 服务端返回当前 checkpoint 后才显示“草稿已完成，尚未试用”，主操作“查看已保存内容”，次操作“继续修改”。没有试用/发布按钮。保存位置改为真实产品位置“我的创建草稿”，不沿用原型的“此浏览器 · 本机演示”。 |
| §4、§7 视觉与交互 | `light-authoring-styles.ts` 使用原型颜色、卡片/输入圆角、24px 内容内边距、桌面双列、固定底栏、180ms 切题与减少动态效果设置。保留原应用外框；不复制装饰侧栏或演示工具条。键盘、标签、焦点、状态文字与只读区域有 DOM 验证；桌面视觉/读屏器仍交 Claude 验收。 |

正式资料版本显示上传时间，存在当前版本时加可辨认的版本标识；内部完整版本身份与文件摘要冻结在后台，不从文件名推断指南版次。选择整份资料表示采用判断方法，不表示逐条原文已经核准。

### 十件事完成门与冻结证明

- 十题候选、宿主确认、实际依赖和来源身份分开；确认绑定当前回答、回读、来源/依赖摘要与旧目标。API 使用稳定 UUID，不把内部题号塞进路由。普通 PUT 不能伪造确认、政策或有效正文。
- 核心只验证必要结构与明确选择。判断标准不能以空白或独立的“随便判断”“同上”“仅供参考”占位；不声称能理解全部自由文字或自动发现所有语义冲突。
- C1 至少一个非空且不重复的方面；C2 范围与对象单位齐；C3 每个方面有有效依据方式；C4 记录与概括说明边界齐；C5–C8 有明确处理及所选分支的必要内容；C10 用词、含义和边界齐；C9 共同办法、差异范围、条件、用词/范围引用齐。一、二、三、九、十题不能用整题“不涉及”跳过；判断所用记录也没有整题跳过入口。
- 完成只看核心与最小元信息，不再看全量实例 `unresolved_count == 0`、32 表全部确认、六种缺口填满或 `shape_valid`。旧展开实例另作台账，纯平台/已定细则/通用判断及核心引用均可追查，不制造几百份作者签字。
- `light-pg-evidence.json` 是隔离 PG/API 的完整冻结证据：**十次核心确认＋一次完整保存**，进阶和样式均未填写；重开 checkpoint 相同；`generations: []`，skill/version/run 数为零，模型入口调用数为零。`light-dom-fixtures.json` 保留真实响应的核心回读与摘要，用于前后端十题回读逐字一致和 UI 流程测试；重复大台账留在独立证据中。
- 核心冻结原始输入、当前有效选择、确认人/时间、引用版本和回读。继续判断等路径的隐藏旧输入仍可编辑恢复，但 `effective_answer` 不携带旧结论词或旧范围引用作为有效决定。有效进阶共用定义按身份冻结一次，并保存当前采用凭据；后续消费者不必回读正在编辑的表单才能拿到规则。
- 候选编辑不改变有效内容时，完整 checkpoint 可继续有效；已采用补充失效后回到通用判断，十题不因此重新变成全表必答。核心明确引用了该补充时才影响相应核心；界面展示引用并可取消、改写为独立要求。旧确认改回原文字不自动复活。

### 进阶、系统统一处理与兼容

八类“进阶（可选）”默认收起，可只写一条、回读后采用。原 32 主题表、共用决定、独立例外、登记与历史保留在“按表格补充细节”中；纯平台格改为统一只读说明，方面清单回核心入口修改。可选输出表与结果样式可分别采用，均不增加核心必答数。编辑缓存跨页面保留，保存失败及迟到响应保留新输入。

系统统一处理七条说明无输入、无勾选、无确认按钮、零进度；后台从固定政策版本绑定 6 P / 22 M / 41 B 责任划分。纯平台答案写入拒绝，混合项只能补业务内容，平台部分保持宿主权威。可确定的范围名单、新结论词、跨主题或伪造凭据等结构冲突拒绝；自由文字冲突不冒称已全部检出。

未定细节按已选标准与通常判断处理，保存固定标注 **“此项按通常的判断方法处理（尚未补充院内要求）”**、主题、当前方面和限制；不补造对象事实，也不把未读、技术失败或“继续判断”改名为正常。**本轮仅冻结这份合同；运行结果逐项标注、生成版本和试用接线仍是 B2，未宣称已经实现。**

旧问卷 v1/v2 保留原完成门与样式联动，主动转换才进入轻量；转换保留原话和历史，混合旧回答不被自动拆成已确认的业务规则。旧非问卷、已保存技能、`?mode=workflow`、workflow child、decision 与 checker 路径未由轻量版接管。对应旧流程回归已执行。

### 测试命令与实际结果

先验证 `app.__file__` 为本 worktree 的 `backend/app/__init__.py`。所有 PG 组串行使用 `tests.support.test_env` 校验的本机 `*_test` 库和独立随机 schema；未读写业务库。测试内部用于 CAS/锁的双连接反例不等于并行运行 PG 测试组。日志均经 `run-checked.py` 在落盘前脱敏。

| 检查 | 实际结果与证据 |
|---|---|
| 完整相关后端回归（旧流程＋当时轻量测试） | **510 项通过，614.997 秒**，`light-backend-regression.log`。包含旧 authoring / workflow / decision 等回归，不把它说成临床或浏览器验收。 |
| 最终轻量定向回归 | **31 项通过**（18 纯函数＋13 隔离 PG/API），`light-final-backend-tests.log`；覆盖空候选、十题门、四种依据、稀疏差异、精确结构冲突、来源改版/撤权及历史脱敏、幂等/CAS/回滚、可选进阶采用和失效、可选样式、主动升级、隐藏输入不进入有效决定、未选资料行可保存，以及零模型/零业务运行出口。最后快照补验已完成，包含有效进阶定义与采用凭据的冻结反例。 |
| 前端完整相关回归 | **20 个测试文件、369 项通过**，`light-frontend-regression.log`。随后详细输出补充的独立采用分支增加一例，当前文件 **17 项通过**，`light-detail-dom-tests.log`，保留旧输出联合确认行为。 |
| 最终轻量 DOM | **18 项通过**，`light-dom-tests.log`；包含真实服务端回读对照、十次确认后保存/重开、失败不报成功、迟到输入保护、即时关联失效、四题不涉及、无技术填写及无示例预填。 |
| TypeScript | 退出码 **0**，`light-typescript-check.log`。 |
| 隔离证据构建 | **通过**，`light-evidence.log` / `light-pg-evidence.json`。 |
| Claude 验收后端自检 | **通过**，`light-browser-harness-selftest.log`：真实密码/JWT member 登录、匿名 401、两份真实可选合成资料、新轻量草稿、零模型/技能/版本/运行；使用 TestClient，**没有启动监听服务**。 |

广回归实际命令（worktree 根目录）：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b1-authoring/run-checked.py tasks/b1-authoring/light-backend-regression.log /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_questions backend.tests.unit.test_authoring_question_groups backend.tests.unit.test_authoring_light backend.tests.unit.test_authoring_light_pg backend.tests.unit.test_authoring_question_groups_pg.AuthoringQuestionGroupsPGTests backend.tests.unit.test_authoring_questions_pg.AuthoringQuestionsPGTests backend.tests.unit.test_authoring_form_service backend.tests.unit.test_authoring_form_assembler backend.tests.unit.test_authoring_form_pg backend.tests.unit.test_authoring_form_compile_pg backend.tests.unit.test_authoring_assist_service backend.tests.unit.test_authoring_assist_store_pg backend.tests.unit.test_authoring_form_analysis_pg backend.tests.unit.test_decision_authoring backend.tests.unit.test_general_authoring_api backend.tests.unit.test_general_authoring_workflow_v2 backend.tests.unit.test_general_authoring_session backend.tests.unit.test_general_authoring_service -v
```

最终轻量定向及证据命令（PG 命令依次执行）：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_light backend.tests.unit.test_authoring_light_pg -v
PYTHONPATH=$PWD:$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b1-authoring/build-light-evidence.py
PYTHONPATH=$PWD:$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b1-authoring/light-browser-backend.py --self-test
```

前端广回归在 `frontend` 目录执行 `npm run test:authoring-forms`；最终定向执行：

```bash
./node_modules/.bin/tsx src/components/skill-studio/authoring-v3/LightQuestionnaire.dom.test.tsx
./node_modules/.bin/tsx src/components/skill-studio/authoring-v3/QuestionGroups.dom.test.tsx
./node_modules/.bin/tsc --noEmit --incremental false
```

实际归档命令使用 `run-checked.py <日志> <以上命令>`；空的 TypeScript 日志表示无诊断，退出码另已核对。最终追加用例不冒充已包含在较早的 510/369 集合中。

### 给 Claude 的真实浏览器验收步骤

**本轮没有操作用户屏幕、桌面或 Chrome，没有浏览器截图或浏览器通过结论。** 后续用正常获授权的隔离浏览器/新会话验收，不把 DOM、TestClient 或旧 HTML 原型当成生产浏览器通过。

1. 在本 worktree 开两个终端；确认 `8111` / `3111` 未被其他任务占用，占用则停下，不杀原进程、不重启主栈。先准备前端依赖；仅在不存在 `frontend/node_modules` 时执行以下临时软链，存在时不要覆盖。

   ```bash
   cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b1-authoring
   ln -s /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules frontend/node_modules
   ```

2. 终端 A 启动本轮专用**测试 API**，不是主业务服务。它使用本机已存在的隔离测试库、独立 schema、真实 auth/member/ACL/form/library 路由；没有 `get_current_user` 替身，不启动 app 的模型、修复或后台任务。若测试库、权限或端口不可用，报告环境阻塞，不连接业务库或绕权限。

   ```bash
   PYTHONPATH=$PWD:$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b1-authoring/light-browser-backend.py
   ```

   根据终端的隐藏输入提示自行设临时密码；账号 **`b1-light-member`（member / standard）**。密码与 JWT 密钥只在进程内使用，不放命令行、报告或文件。脚本提供两份有真实 ACL/版本身份的合成参考资料，不含患者或临床默认标准。`GET http://127.0.0.1:8111/__b1_review__/identity` 应显示本 worktree 的 `app_file`、随机测试 schema 和模型阻断说明。

3. 终端 B 在同一 worktree 的前端目录启动隔离 Next 实例，明确把浏览器与服务端 API 都指向 `8111`；不使用会启动主栈或清理主目录的脚本。

   ```bash
   cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b1-authoring/frontend
   NEXT_PUBLIC_API_BASE_URL=/api/v1 API_PROXY_TARGET=http://127.0.0.1:8111 API_INTERNAL_URL=http://127.0.0.1:8111/api/v1 NEXT_DIST_DIR=.next-b1-light-review ./node_modules/.bin/next dev -H 127.0.0.1 -p 3111
   ```

4. 浏览器打开 `http://127.0.0.1:3111/login`，使用上述 member 账号登录；再到 `/skill-studio/create`。普通新建应直接看到批准的轻量首屏。若外层壳、登录或路由被环境拦截，先记录 URL/HTTP/原始错误，不以绕过鉴权的 harness 页面代替真实 member 验收。

5. **正常路径**：从空白填写名称/一句话需求/材料类型；先不选资料。用 `light-fixtures.py` 的作者合成原话手工填写两方面、范围、对象、记录支持和结论词；标准选择自己写，四道条件题可主动选首项“不涉及”，不足题用已有用词约定共同办法。每题确认一次，核对 0→10；前后切题不丢字，修改后相关题即时重核。最后一题后到总结，或用左侧 10/10 入口保存。观察真实 `complete` 响应与 checkpoint；成功页显示“草稿已完成，尚未试用”。刷新、查看已保存内容、继续修改、列表重开均核对。

6. **依据和不足路径**：选择合成资料后，标准来源仍无预选；主动选用唯一资料才对应，方法选填。再用两份资料测组合、自写及记录标准；仅看提示不产生答案，共用只改勾选方面。试保存未选完的另一份资料行，再重开补齐。C9 测共同办法＋一条继续判断差异、一条条件性结论差异，核对其方面名单、已有用词和“不代表正常”；空条件、空方面或失效范围引用应被拦，不强填完整矩阵。

7. **可选与失败路径**：先确认十题、进阶全空、无样式保存；随后只采用一条补充或详细表的明确子集，再改动而不采用，摘要应说明回到通常判断、候选保留、核心门不增加。打开系统统一处理，确认无输入/同意框/按钮；可选输出表与样式分别采用。缺题点确认内容应是温和提示，能保存和定位。断开隔离 API 后尝试保存，应保留输入、不显示成功；恢复后显式重试。双标签页同稿触发 revision 冲突，核对本地文字保留和明确重载入口。

8. **兼容与视觉**：在隔离环境通过原 API 创建一份 v1/v2 合成旧稿（沿现有测试 DTO），以其 `draft_id` 打开，确认仍是原界面，只有主动转换才变轻量；旧原话/历史存在而十题不是自动全确认。另走 `/skill-studio/create?mode=workflow`，确认原流程入口。查看常用桌面宽度、底栏与最后一段滚动终点、选择资料弹窗、键盘切题/新增/删除焦点、错误定位、四种状态和成功页；保存截图及实际网络/控制台证据。不要点击试用/发布或运行旧技能，也不要拿浏览器动作耗时冒充真人填写时间。

9. 验收后分别 Ctrl-C 停止这两个隔离进程；终端 A 输出模型入口调用数及 skill/version/run 计数，应均为零，并清理它自己的随机 schema。只移除本次创建的依赖软链与隔离 Next 输出，不动主仓依赖或用户原服务。强制终止导致清理未完成时，只记录该随机 schema 交人工核对，不清理其他库。

### Now / Later / Not needed 与交付状态

- **Now**：十题、进阶可选、平台只读、有效正文与快照、来源/并发保护和针对性回归已实现；已完成最后快照补验，交 Claude 独立审查及真实浏览器验收。
- **Later**：B2 运行技能生成、实际取用记录/依据、结果逐项标注及真实医务人员理解/耗时。没有把本轮保存测试当作这些能力已接通或专业准确性已达标。
- **Not needed**：补齐 69 模板的全部业务答案、新服务/表/DSL、模型/路由/温度改动、大样本模型评估、部署、发布或重启。
- 保留上一轮未提交工作，只改此 worktree；不执行 git add/commit/push/merge。`files.txt` 维护完整白名单。临时依赖软链已移除。没有调用模型、绕权限、操作用户屏幕或启动服务。

verdict：B1_LIGHT_READY_FOR_REVIEW

## 浏览器验收第一轮修复

六项已修复，可交 Claude 继续浏览器复验。此次只修改轻量版前端的回答快照、完成条件、焦点、底栏与指定文案，并增加后端合同回归；没有改变后端生产合同或旧流程。完成仍须服务端确认成功，不把页面上的 10/10 当成保存成功。

### 根因、改动与证据

| 缺陷 | 根因与修复 | 实际测试证据 |
|---|---|---|
| 1. 10/10 后无法完成 | `completeReady` 把 `metadataDirty` 也纳入禁用条件；名称内容完整但尚未保存，仍会禁用本就会先保存的完成动作。已移除这项重复门槛：十题有效、名称/需求/材料完整时可直接完成，先 `flush` 再请求服务端完整保存。真实阻止项（缺题、元信息不完整、保存中、版本冲突/读取失败、进阶中仍有未保存的填写）在按钮旁说明；可处理的状态提供“去处理”，定位题目、首屏、进阶或读取错误。没有把旧全表确认、独立样式确认或未采用的可选候选带回完成门。 | DOM `ten confirmed requirements can finish with a complete unsaved name` 验证直接完成、保存新名称并清除离开拦截；`sidebar complete is enabled at ten` 和原有十次确认→完整保存→重开路径继续通过。未完成进阶行的原因与定位入口有独立 DOM 测试。隔离 PG 验证改名后完成、重开同一 checkpoint，进阶仍有未答内容。 |
| 2. 判断标准刚确认就失效 | 不是输入框等失焦才提交：`LightText` 的 `onChange` 即时更新。实际问题是 C3 更新用“过滤该方面再追加”，使最后编辑的方面移动到数组末尾；工作区提交前又按方面清单排序，清理缓存却拿排序后的快照与本地原数组比较，已保存输入因此残留，继续被判为新修改。现在标准行原位更新，不再为渲染改写提交顺序；确认从当前输入 ref 冻结所有题，等待保存返回后，用该次回执里的题目进行确认。缓存按提交时的原始本地快照清理；在途新输入保留，并取消旧确认意图。 | DOM 精确覆盖“第一方面采用资料并填写补充、第二方面自写标准、再编辑第一方面后直接确认”，一次确认有效、同值保存不变、进度不回退；十道题逐题验证末次输入进入提交、确认有效、同值保存后无离开拦截。另有在途保存期间确认数为零、返回后只确认一次，以及在途继续输入不确认旧内容的反例。纯函数与隔离 PG 均验证十题同值保存保留原确认 ID，PG 还验证完整 checkpoint 不失效。 |
| 3. 保存后仍提示未保存/拦离开 | 与第 2 项共用根因：缓存没有被清理，`directlyChanged` 因此持续为真；不是“未确认”就应该算未保存。改为按保存所捕获的原始输入确认回执，保留真正的迟到输入，不清空所有缓存，也不直接强制设为已保存。原离开保护继续依据实际内容差异。 | 十题确认后、混合依据保存后、完整保存后 `beforeunload` 均不拦；未确认但已保存的文字也不拦；保存后继续改字才出现“有更改未保存”并拦离开。原有保存失败/迟到响应保护测试继续通过。 |
| 4. 新增行焦点停在上一行 | 原实现把聚焦排进下一帧，目标行提交与焦点之间存在空窗，旧帧还可能晚到。改为提交后的 `useLayoutEffect` 聚焦，最后一个焦点请求生效；需要时展开目标所在的折叠区。方面、结论词、范围差异、信息缺口差异均使用同一路径，组合依据新增资料槽也补了唯一目标。 | DOM 连续快速新增三方面、三个结论词，每次点击返回时焦点已在新行首输入，立即输入不会写入上一行；范围差异、信息差异首输入也有断言。 |
| 5. 底栏按钮跳动 | 原底栏在内容流中吸附，按钮和保存提示按内容自动分配宽度；题目高度、状态文字和动作变化都可能移动位置。改为距窗口底部 16px 的固定栏，按当前内容区实测对齐，宽度变化时更新；固定栏高、保存按钮/主按钮槽宽，主按钮固定最右，正文底部留足滚动空间。 | DOM 验证内容区边界映射、`position: fixed`、`bottom: 16px`、固定高度、固定三列宽度和主按钮最右；切题、展开差异后槽位不变。真实桌面像素/滚动观感仍由 Claude 复验，未把 DOM 当成浏览器视觉验收。 |
| 6. 判断标准文案 | 单用资料的折叠入口原文把补充规则/例外说成核对步骤。按本轮要求改为“补充说明或例外（选填）”，提示“例如：哪些情况算、哪些不算”；题内其他原型文案保持。 | 混合依据 DOM 测试验证新入口、提示与填写后保留原话；原有资料复制/四种来源/只读平台说明测试继续通过。 |

### 本轮验证结果

- 后端 **33 项通过**（19 纯函数＋14 隔离 PG/API），29.901 秒，日志 `light-fix1-backend-tests.log`。已现场确认 `app.__file__` 指向本 worktree。PG 组单进程串行运行，沿用测试辅助的本机测试库校验和随机独立 schema；没有读写业务库或 Claude 验收 schema。新 PG 回归保留模型入口调用数为零的断言，既有权限/来源变更、CAS、回滚、旧确认不能复活与零业务运行测试均通过。
- 前端完整相关回归 **20 个测试文件、378 项通过，零失败/跳过**，日志 `light-fix1-frontend-regression.log`。其中轻量版 **26 项通过**（原 18＋本轮 8），`light-fix1-dom-tests.log` 是该次成功回归的轻量段摘录，不是重复执行的另一组结果。旧问卷、组确认、workflow、decision 和表单回归均包含在本次结果中。
- TypeScript `tsc --noEmit --incremental false` **退出码 0**，日志 `light-fix1-typescript-check.log`；空日志代表无诊断。`git diff --check` 通过。
- 修复前的完成门禁用与新增行焦点断言已失败复现，原始日志 `light-fix1-baseline-dom.log` 保留。该日志另外两处失败是新增测试对含帮助文字的 label 使用了过严的选择器，后来已纠正；这两处不计作产品复现证据。最终混合依据与十题测试均实际通过。
- 广回归仍输出既有 `DecisionTrialReview` 的 React `act` 提示及 Node localStorage 提示；没有测试失败，本轮未扩展处理旧测试提示。

后端命令（worktree 根目录）：

```bash
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b1-authoring/run-checked.py tasks/b1-authoring/light-fix1-backend-tests.log /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_authoring_light backend.tests.unit.test_authoring_light_pg -v
```

前端命令（`frontend` 目录）：

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python ../tasks/b1-authoring/run-checked.py ../tasks/b1-authoring/light-fix1-frontend-regression.log npm run test:authoring-forms
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python ../tasks/b1-authoring/run-checked.py ../tasks/b1-authoring/light-fix1-typescript-check.log ./node_modules/.bin/tsc --noEmit --incremental false
```

### 边界与交接

本轮没有操作屏幕/桌面/Chrome、调用模型、启动/停止/重启服务、占用端口、部署、发布或 git add/commit。只读监听检查确认 Claude 服务仍为 **8111 / PID 54696** 与 **3111 / PID 54911**，两次检查一致。原已存在的 `frontend/node_modules` 软链及 `.next-b1-light-review/` 输出保留，避免影响其运行。`frontend/tsconfig.json` 仅撤销自动追加的 `.next-b1-light-review/types/**/*.ts`，与 HEAD 无差异，未列入白名单。

本轮实际改动文件为 `LightQuestionnaireWorkspace.tsx`、`LightCoreEditor.tsx`、`light-authoring-styles.ts`、`LightQuestionnaire.dom.test.tsx`、`test_authoring_light.py`、`test_authoring_light_pg.py`，以及本报告、白名单和五份验证日志；其他既有未提交工作保留。

Now：六项修复及比例适当的回归完成。Later：Claude 在现有 member 隔离浏览器复验原路径，重点核对一次确认、10/10 完成、保存后正常离开、连续新增和底栏滚动位置。Not needed：新服务/协议、后端运行轨、模型/路由、领域规则或额外大样本评测。

verdict：B1_LIGHT_FIX1_READY

## 合并前收尾

本节为 2026-11-09 本轮当前状态，覆盖前文历史交付状态。用户提供的 Claude 浏览器复验结论为：首轮六项均通过，PPI 草稿可在 10/10 后完成保存、刷新保持、正常离开，新增行焦点与一次确认稳定，检验技能从零完成约 8 分钟，旧工作流入口正常。本轮未自行操作浏览器，不把该复验记为本轮独立验收。

### 当前目标与小修

目标只包含确认内容页按钮宽度、DOM 回归、后端全量、前端全部单测脚本和交付清单；不扩展到业务规则、运行版本或发布。

根因是确认内容页底栏的第一列为 `minmax(0,1fr)`，网格项默认拉伸；直接放在第一列的“返回核对”因此占满左侧槽位。已给该按钮单独添加 `.bl-footer-back`，设置 `justify-self:start;width:auto`。底栏固定位置和现有网格列宽保持，保存草稿与主按钮仍在右侧固定槽位，主按钮最右。

新增 DOM 用例验证确认内容页标题、返回按钮是左侧网格项、计算样式为自然宽度与左对齐、底栏固定、右侧列宽和按钮顺序不变，以及返回核对可用。修复前断言失败、修复后通过，见 `merge-button-before.log` / `merge-button-after.log`。这是 DOM/CSS 证明，不冒充浏览器像素验收。

### 前端全量与本分支修复

已按 package.json 执行全部 **32 个单测/检查脚本**。本分支新增的原文来源 DOM 测试最初只等一轮事件循环，未等待多次异步 SHA-256 摘要后的回调；全量时读到 `chosen[0]` 未定义。已将该用例改为等待实际选择回调完成，不改变产品逻辑。创建表单组最终 **379/379 通过**，包括轻量页 **27/27**；日志 `merge-authoring-forms-final.log`。

最终 **29/32 脚本通过**；剩余 3 个脚本对应 2 项 origin/main 既有失败，均已在独立主线快照复现，下表单列。原始执行结果见 `merge-frontend-results.json`，最终归因见 `merge-frontend-final-results.json`。能力中心被失败截断的后续六段命令均已补跑通过，见 `merge-capability-remainder-results.json`；run-ui-batch2 失败后的 skill-launch 在其他完整脚本和补跑中已通过。

- `tsc --noEmit --incremental false`：退出码 0，无诊断，14.556 秒，见 `merge-typescript-result.json` / `merge-typescript-check.log`。
- package.json 没有 lint 脚本，未安装或增设 lint 工具。
- 4 个 `test:e2e*` 是浏览器端到端脚本，不属于本轮全部单测范围；按不操作屏幕/Chrome及不运行模型的约束未执行。具体名称在结果 JSON 中，未把它们记为通过。

| 既有失败 | 本分支与 origin/main 的相同结果 | 基线证据 |
|---|---|---|
| `test:capability-center`，以及调用它的 `test:phase2-agent-catalog` | `LibraryGovernanceActions.dom.test.tsx:134` 菜单预期缺少实际已有的“正文补录待确认”。两脚本共享同一失败，不计作两种缺陷。 | `merge-main-frontend-capability-center.log`，`merge-main-frontend-result.json` |
| `test:run-ui-batch2` | `ChatView.first-send.dom.test.tsx:80` 请求计数预期 1、实际 0。未扩展诊断或修改无关聊天代码。 | `merge-main-frontend-run-ui-batch2.log`，`merge-main-frontend-run-ui-result.json` |

主线基线为 `623e08b9cd1cd3f69a7b2fa9ffdc9bfc324bfb7f`（当前 origin/main 与本分支 HEAD 相同）。使用 `git archive origin/main` 在本 worktree 的临时 storage 目录展开独立快照，共用已有前端依赖，在快照内分别执行上述原始 npm 脚本。涉及的两个失败测试及 ChatView.tsx 与主线内容 hash 相同。未修改主仓、切换分支或修改无关代码。

### 后端全量（挂起，尚未完成）

已先断言 `app.__file__` 指向本 worktree 的 `backend/app/__init__.py`，再从 worktree 根目录使用指定主仓解释器执行：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
```

命令经现有 `run-checked.py` 实时过滤敏感诊断后保存至 `merge-backend-full.log`。设置 `TEST_ISOLATION_REPORT_DIR` 保留测试隔离记录。全量尚未结束，失败归因和后端结论待实际结果补齐；没有把运行中当成通过。基线 PG 复现尚未启动，不与本轮 PG 全量并发。

截至 02:18，本次 unittest 进程 **PID 78216** 自 02:12:06 后没有新输出；最后请求是病历聊天 session 绑定 patient-record 成功，随后未返回消息请求。日志已有多项失败/错误标记，但 unittest 尚未打印带名称的最终失败清单，不能按这些进度标记归因或宣称全量通过。

只读检查测试库未发现锁等待，现有连接处于 idle。`sample 78216 1 1` 被系统拒绝，见 `merge-backend-sample.log`；向该测试进程发送 SIGINT 同样得到 `PermissionError: Operation not permitted`，因此进程未被本轮停止。未提权、未绕过权限、未停止其他进程。已异步请求用户仅结束该测试 PID；在确认它结束前，不启动新的 PG 测试。这里是实际执行阻塞，不是自动审批拒绝。

按末次请求与执行顺序，候选挂起路径是 `test_patient_record_p2m2_pg.py` 的病历问答流；该测试、`patient_record_qa_store.py` 与 `chat.py` 均与 origin/main 内容 hash 相同。但**没有取得栈，也尚未在主线上执行复现**，故该归属仅为推断，不能把后端挂起或其余失败标为已证实的主线既有问题。

### 交付约束与剩余工作

本轮只修改当前 worktree；没有 git add/commit、启动/停止/重启业务服务、模型调用、模型配置变更、部署或发布。测试前确认 Claude 原监听为 8111 / PID 54696、3111 / PID 54911，未操作这些进程。已有 node_modules 软链与 .next 输出保留给其服务，但不进入白名单；tsconfig.json 与 HEAD 一致，不进入白名单。

收口校验：`files.txt` 为完整 **163 个普通文件**，不含依赖软链、`.next-*` 输出或 tsconfig.json；`git diff --check` 通过，Git 索引为空，测试期间源码 hash 无漂移。主线临时代码快照已清理，主线复现日志与提交身份保留。02:20 再次核对 Claude 两个监听 PID 不变。后端测试进程尚未正常退出，其测试资源清理状态未验证；`merge-backend-result.json` 的 `exit_code: null` 明确表示未完成，不是成功回执。

Now：先确认挂起测试结束，再完成后端全量及逐项主线复现归因；当前不能签署合并就绪。Later：本轮之外的真实运行效果与前端两项主线既有失败。Not needed：新基础设施、技能接线、模型评测、无关代码修复。

verdict：B1_NOT_READY（后端全量挂起，中断受系统权限阻塞，失败归因及基线复现未完成）

## 代码评审修复

结论：7 项均已修复；每项均保留修复前失败证据，最终专项、相关回归和前端类型检查通过。

本节对应 `b1-code-review.md` 的 7 项发现；前文为历史交付记录。本轮仅在本 worktree 修复这些缺陷，未暂存、提交、调用模型、操作用户屏幕或 Chrome，也未启动、停止或占用 8111/3111 服务。未运行后端全量 discover。

完成条件：7 项原始复现均先有失败测试，再修改生产逻辑；最终相关定向回归通过，原回答、历史、owner/CAS、来源校验及零模型出口约束保留。

### 逐项根因、修改与失败到通过的证据

下表日志均位于 `tasks/b1-authoring/review-fixes/`；`before` 是有意保留的修复前失败结果，不能当作最终回归失败。

| 项目 | 根因与修改 | 失败 → 通过证据 |
|---|---|---|
| 1 / P1 同 ID 重读覆盖远端元信息 | workspace 只在草稿 ID 改变时同步名称、需求、材料和资料；重读却已更新 revision。`useAuthoringForm.load()` 现在返回成功读取的稿件，显式重读成功后统一替换本地元信息和未保存输入；失败不清空输入。普通保存回包不触发此替换。 | `F1-before.log`：重读后仍为“本页未保存名称”，断言失败。DOM 的 `review F1` 覆盖同 ID 冲突重读后只改名称再次保存、资料和需求不回滚、重读失败后保留输入，以及普通保存期间继续输入。最终见 `frontend-authoring.log`。 |
| 2 / P1 单题确认漏绑登记声明 | 组凭据核对 `member_scope_hash`，单题此前只核对影响矩阵。新单题凭据绑定完整登记适用性摘要，回读的来源摘要亦包含该声明；投影复验 scope readiness 与摘要，普通 PUT 经既有 `_question_write()` 追加失效记录，正文移除原规则，原回答和凭据不改。 | `F2-before.log`：v2/v3 × 待明确、理由改变、影响改变，共 6 个子场景均错误保留 `confirmed_author`。纯函数修复回归见 `pure-final-after.log`；真实 PUT、持久化失效及恢复原声明也不复活旧确认见 `pg-review-final.log` 的 `test_F2_put_invalidates_direct_scope_and_keeps_history`。 |
| 3 / P1 删除方面后隐藏标准阻塞 | C3 回读和有效答案已过滤退役方面，但校验、资料依赖与前端脏状态仍读全部原始标准。现在当前标准的校验、有效资料依赖、冻结资料清单及前端变更判断统一只使用当前方面；原始标准与旧确认保留历史。 | `F3-before.log`：两方面减为一方面后，修改唯一可见标准仍抛 `questionnaire_light_answer_invalid`。`F3-reference-before.log`：退役方面的旧资料让页面误显示 C3 过期。最终纯函数、DOM 和 PG 都覆盖“两方面→一方面→重确认剩余标准”；PG 还走到 complete。另有退役资料不可读不拖累当前 C3 的反例。 |
| 4 / P2 进阶来源失效后旧正文缓存阻塞完成 | GET 返回当前有效正文，complete 却把持久化的旧正文缓存当额外完成门。轻量完成事务现在锁定并核验来源、核心和作者回读摘要，校验正文容量后原子冻结当前有效投影、同步正文缓存，不增加正文 revision。旧非轻量合同保持原校验。 | `F4-before.log`：真实 PG 中十题完整、进阶条款撤权、仅 GET 后直接 complete，返回 `409 questionnaire_body_changed`。最终 `test_F4_advanced_source_withdrawal_freezes_current_projection_without_put` 证明无需补 PUT 即可完成、撤权原文不进入响应/新快照、精确重试不重复冻结；核心改变仍拒绝完成。 |
| 5 / P2 升级撤销全部旧确认 | 原升级循环无差别失效全部凭据，且用 C1 编辑函数初始化候选会清空登记声明的理由和影响。现在按 P/M/B 区分：兼容 B 保留原凭据及有效正文；P 退出业务正文，未拆分 M 和核心范围冲突内容转待核对并显示原因。升级只播种 C1 候选，不改原登记声明、不签十题。v1 显式升级的范围关联另记为宿主 `migrated_scope_bindings`，不改写旧作者凭据。 | `F5-before.log`：纯业务 G5.counterevidence 升级后错误变 stale。`F5-scope-before.log`：升级还清空原声明理由/影响。最终覆盖直接 B、共用 B 的原始组来历、M/P 退役、v1→v2/v3 显式迁移、迁移后声明改变失效、历史逐字不改和零核心确认。见 `pure-final-after.log`、`pg-review-final.log`、前端升级提示 DOM 用例。 |
| 6 / P2 需求编辑和升级重试不幂等 | marker 校验在精确回执识别之前；成功请求已改变 marker，原样重放被误拒。owner 查询与基本请求校验后先识别精确回执，再核 marker 和 CAS；完整摘要计入非空 preview 参数，保持原无 preview 请求的摘要格式。 | `F6-before.log`：requirement、upgrade_light 两个原样重放均返回 `422 questionnaire_host_fields_readonly`。最终 `test_F6_marker_changing_edits_replay_exactly_and_reject_key_reuse` 证明原 body/revision/request_id 重放成功且无新增写入；同键异内容、跨动作、跨 owner 拒绝；后续另存后重放返回当前态。 |
| 7 / P2 普通 PUT 复活归档稿 | 问卷提前分流绕过通用归档检查，更新 SQL 无状态条件。归档检查移到分流前，问卷服务直接入口也拒绝归档，SQL 追加 `state<>'archived'`，归档状态优先于旧回执重放。 | `F7-before.log`：v1/v2/v3 归档后普通 PUT 全部错误返回 200/editing。最终 `test_F7_archived_questionnaire_put_cannot_reactivate_or_replay` 证明当前 revision 的 PUT、旧精确请求重放均返回 409/form_archived；实库状态、revision 和 GET 内容不变。 |

### 兼容与证据边界

- 单题旧 v2 凭据若缺少可验证的登记摘要，不猜测其历史适用性，显示待重新确认；`test_F2_unbound_v2_history_cannot_claim_current_registration_approval` 专门验证这一点。显式 v1 升级只对原合同下仍有效且关联明确的凭据记录宿主迁移关联；不是补造作者签字，也不会绕过后续声明变化的失效。
- “兼容”使用可验证的结构、登记、来源和实际依赖，不声称自动理解所有自由文字中的业务冲突。P/M/B 分类沿用既有目录；没有新增领域规则或业务默认答案。
- DOM 用真实 React workspace/hook、替换 API 传输；PG 用隔离测试库和每类独立 schema，套件串行，既有 CAS 测试内部双连接只用于证明并发约束。没有把 DOM 替身当作实库权限验收，也没有把自动化结果写成用户浏览器验收。
- 本轮沿用开工前已有的 frontend/node_modules 依赖软链，未创建或修改该软链。既有未提交文件、用户服务及其他 worktree 保留。

### 验证命令与结果

所有后端命令从 worktree 根目录运行，使用以下解释器和环境前缀；执行前已确认 `app.__file__` 指向本 worktree：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest ... -v
```

| 验证 | 实际执行范围和结果 | 日志 |
|---|---|---|
| 后端相关回归 | 显式列出 `test_authoring_review_fixes`、`test_authoring_questions`、`test_authoring_question_groups`、`test_authoring_light`、`test_authoring_form_service`、`test_authoring_form_assembler`、`test_authoring_review_fixes_pg`、`test_authoring_questions_pg`、`test_authoring_question_groups_pg`、`test_authoring_light_pg` 这 10 个模块；133 项通过，704.527 秒。无 discover。 | `review-fixes/backend-targeted.log` |
| 最终纯函数/服务复验 | 收尾修订后，`backend.tests.unit.test_authoring_review_fixes backend.tests.unit.test_authoring_light`；24 项通过，6.952 秒。含 v2 无范围凭据时安全失效、保留升级前理由/影响、退役方面资料不再作为当前依赖。 | `review-fixes/pure-final-after.log` |
| 最终 PG/API 复验 | 上一 PG 套件退出后串行执行下列命令；12 项通过，19.319 秒。覆盖全部后端修复专项、v1 历史升级、原轻量升级及旧表单 owner/归档/CAS。 | `review-fixes/pg-review-final.log` |
| 前端相关回归 | `cd frontend && npm run test:authoring-forms`；20 个测试文件、385 项通过，全部失败汇总为 0；包含问卷、分组、轻量 DOM、原表单、workflow、decision 及 API 兼容。 | `review-fixes/frontend-authoring.log` |
| 类型与空白检查 | `cd frontend && ./node_modules/.bin/tsc --noEmit --incremental false --pretty false` 返回 0；`git diff --check` 通过。 | `review-fixes/typescript.log`（成功无输出） |

最终 PG/API 复验命令：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_authoring_review_fixes_pg \
  backend.tests.unit.test_authoring_question_groups_pg.AuthoringQuestionGroupsPGTests.test_t24_t26_old_direct_receipt_upgrades_without_fake_group_and_output_requires_readback \
  backend.tests.unit.test_authoring_light_pg.AuthoringLightPGTests.test_explicit_upgrade_preserves_legacy_answers_and_does_not_make_core_receipts \
  backend.tests.unit.test_authoring_form_pg.AuthoringFormPGTests.test_archive_cas_preserves_data_files_and_blocks_edits \
  backend.tests.unit.test_authoring_form_pg.AuthoringFormPGTests.test_owner_only_read_write_archive_including_admin -v
```

上述回归之间有重复用例，不累计成不同测试数量。`files.txt` 保留原有白名单，追加本轮两份测试及复现/验证日志；没有暂存或提交。

Now：7 项评审修复与定向验证完成。Later：按用户已有安排由 Claude 执行后端全量，以及真实浏览器验收。Not needed：新基础设施、运行轨接线、领域规则或模型评测扩张。

verdict: B1_REVIEW_FIXED
