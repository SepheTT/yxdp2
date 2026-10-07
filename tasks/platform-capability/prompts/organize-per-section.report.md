# 整理长文档：批次 A–C 实施报告

状态：READY（批次 A–C 实施与离线验收）。批次 D 未执行，不代表 #14c 全量业务验收通过。

## 范围与基线

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-orgsection`；分支 `feat/organize-per-section`。
- 实施 HEAD：`2dbf56c566d904757d570fc05dab7ae3860f6c9d`，已含 #758/#759。没有从方案的 `c129c162c` 直接照搬共同出口：重核 `common_result_exit_service.submission_input/verify_submission/adopt_child_result`、Python 表格 accumulator、Studio `preview-stream` 以及 V2 的精确依赖解析。
- 一个目标：新建“整理绑定长文档并输出表格/Excel”需求自动产生分段包装入口和单段 skill；用既有 V2 iteration 调度，每段独立 Python 工具循环，宿主合并证据行与逐段完成清单。
- 完成条件：合成 36 页切段与真实宿主接线回归、平台离线验收、根全量零失败/错误、相关前端检查通过；两测试库删除。真实 #14c 交给部署后的批次 D。
- 未调用真实模型、未重启服务、未写业务库、未 commit/push、未改已发布版本、未读取/打印 `.env`。没有选择或配置被禁模型。初始未跟踪 `.codex-out/`、方案文件均保留。

## A：冻结对象和段内循环

主要实现：`backend/app/services/document_section_organize.py`，接入 `read_skill_kb_section_tool.py` 与 `structured_table_result_service.py`。

1. 用原有授权 gateway 打开已绑定 canonical 原文；按真实页内顺序读取投影单元，核对所有原始 block/table 是否进入映射。可靠结构注解来自已校验 artifact；缺失/unresolved 使用约两页的页段回退，不从标题正则猜章节。
2. 冻结文档、parse/IR、projection、annotation 身份/hash，主单元及字符 offsets、段序号、页码、结构缺口、相邻补充范围与稳定 item_key。主范围不重叠、不遗漏已映射投影；未映射原始单元另登记缺口，不把投影覆盖冒充 PDF 无损覆盖。
3. 单元优先完整保留，软目标 3500 字、硬窗口 6000 字；保留能识别的 list/semantic group，超硬预算才拆。最多 50 个对象；超限只在预算内合并相邻对象，否则拒绝新批次。用户不用选这些参数。
4. 每个 child 只拿当前段定位和同一精确 skill 的任务说明；正文通过原有工具按冻结范围实际交付。continuation 不越过主范围。临界上下文可显式补读，跨引用额外补读限 3 个单元、每单元 2000 字；记入 `supplemental_deliveries`，不扩展主提取归属。
5. 实际模型请求 observer 保存已送入上下文的正文窗口；完成检查使用实际送达窗口的并集，不把工具返回/目录/单纯 complete 信号当作已读证据。活动 parse/projection/hash 或权限失效会终止接收，不能自动改用新版本。
6. 段内仍用普通 Python tool loop 和共同结果出口。每行原有 source_ref 与逐字 quote 必须通过平台来源核验；再按实际字符位置登记归属。重复引文无法唯一定位时保守标边界待补。
7. 空段只接受明确 `no_entries_reason`、与主范围一致的 `checked_ranges` 和完整实际交付；缺一即 partial。新路线没有“交空批释放读门”，也不自动补写无条目原因。历史整本 gate 不变。

## B：既有调度、合并与恢复

- 增加两个薄宿主节点 `document_prepare/document_merge`；拓扑为开始 → 准备 → iteration（同一 skill）→ 合并 → output。没有新增执行器、队列、服务或父模型判断循环。
- 使用已有 `workflow_v2_iteration_store`、`user_table_review.execute_items` 和 `workflow_item_dispatch`；文档 profile 与表格 profile 分开，文档最多 50、并发 3、每段 attempt 上限 3、单段 480 秒，父预算 `段数×480+600` 秒。沿用执行锁、heartbeat、取消传播与活跃 child 检查。
- 持久化主范围在调度前完成。child 绑定 parent/item/exact version；共同 seal 核验覆盖完整持久化 inputs，不能用另一个段的密封结果替换。子来源不重铸成父来源；父节点只继承已核验 floor，并保留 partial 的需人工状态。
- 部分段失败不丢其它成功行；继续同一 run 时跳过成功段，并保持原预算和 attempt。额度异常使用既有 ProviderQuotaExhausted 停止新准入、退款本次 attempt，恢复时排除暂停等待时长。`boundary_pending` 的下一次尝试产生关联原 child 的有限修复对象，组合原主范围与已冻结相邻上下文，主提取范围不变。保留 `repair_of/repair_key`，不扩大到整本。
- 汇总按原段/原文位置稳定排序。仅“完整 cells + 精确 canonical span”相同才去重，保留所有 origins；同 span 内容不同保留两行并标需人工。不同用途/用法不会按药名合并；无可靠 span 不做推测去重。子依据缺口不会因父成功而升级。
- 页面与 Excel 使用同一宿主表格。Excel 有整理结果、整理状态、逐段完成；逐段记录页段、原因、行数、child、attempt、修复来源和补读交付。段账本及结果记录各 child 的模型调用/HTTP 尝试/token/耗时审计汇总。
- 恢复接口复用 `POST /api/v1/skill-runs/{run_id}/continue`。当前没有新增专属恢复按钮；通过既有入口或该接口恢复。成功段不重跑；活跃 child、来源变化、权限丢失或次数耗尽会拒绝。

## C：创建与兼容

- 创建助手 `object=document/source=bound/result=file|json/multiple_steps=false` 的新创建路线自动 materialize 单段草稿及 V2 包装草稿，返回包装 editor entry；重复 apply 返回同一入口，不重复造资产。普通账号路径在 PG 回归中验证。
- 草稿 child 只对持久化关联 parent、同一所有者/管理员和 `studio_eval` 可用；单独调用此单段草稿要求包装冻结对象。没有打开任意 workflow 调任意草稿的通道。
- 正式发布检查精确 child 已发布，并按内容指纹冻结；child 改内容或未发布会拒绝正式执行。正式发布仍走已有验证/试跑证明 owner，测试关联不代替发布证明。
- 当前原“绑定资料整理”草稿不改；新路线不 fallback 到整本循环。历史整本执行/导出路径、共用病历 check_items 和旧 read gate 保留兼容。本次退役仅影响新建路由选择，没有删旧版本依赖。
- 能力目录、离线 policy 编译器、节点契约快照、前端 catalog fixture 与渲染类型同步登记两个宿主节点。真实数据能力证明仍标 pending；没有把合成验证登记成 real_data 通过。

## 验证

新增 `backend/tests/unit/test_document_sections.py` 的 8 项测试已登记到 `scripts/acceptance/offline_manifest.json`。覆盖 36 页可靠章节与页段回退、字符边界、结构缺口、独立 child 上下文、部分失败后只重跑该段、实际阅读覆盖、空段说明、不解锁读门、跨段条目及修复归属、精确去重/冲突、错误输入 seal、身份失效、草稿关联、普通账号创建、额度停止准入/attempt退款/恢复时排除等待与 Excel。

- 新路线最终定向：8 项通过（含真实 PG 额度暂停/恢复和 36 页边界修复）；此前新路线 + 历史整本回归 15 项通过。
- 共同出口/check_items/创建/V2/目录定向：232 项通过（含新路线测试，均合成/隔离环境）。
- 平台离线验收：620 项，失败 0、错误 0、跳过 0，用时 81.845 秒。
- 根目录全量：最终冻结代码共 13,374 项，失败 0、错误 0、既有跳过 114；用时 610.294 秒，退出 0。114 项跳过不等于已验证，新增文档 8 项全部实际执行通过。
- 前端：相关 20 个测试文件全部通过；目录夹具与中文错误文案曾失败，均已修正重跑。`tsc --noEmit --incremental false` 退出 0。
- 第一轮全量发现旧创建重放的元数据兼容和新增节点快照/目录登记缺失；修复后重新执行完整验证。最终数字只取最终命令，不把第一轮失败隐藏成通过。

执行命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/orgsec_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/orgsec_full_test \
YXDP2_TEST_MODE=1 PYTHONPATH=backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v

# frontend；使用已有 node_modules，无安装。
node --import tsx src/components/skill-run/DocumentSectionResult.test.tsx
node --import tsx src/components/skill-run/UnifiedSkillRunPage.workflowV2.dom.test.tsx
# v2 目录全部 *.test.ts 与 *.dom.test.tsx，逐文件执行相同命令。
./node_modules/.bin/tsc --noEmit --incremental false
```

日志在 `/tmp/orgsec-acceptance-final.log`、`/tmp/orgsec-full-final.log`、`/tmp/orgsec-frontend-final.log`、`/tmp/orgsec-tsc-final.log`。最终生产代码及测试文件 hash 集合（40 个任务文件）：`3b90d7658491189e66e682f96d5bb1cce7c1407b3fff5ee4af98346d42345a82`；最终全量后重核无漂移；HEAD 仍为上述实施基线。测试环境先加载 `tests.support.test_env`，模型 mock、连接隔离，应用配置不继承本地 dotenv。

## 业务库只读复核

连接 `pharmacy_review` 的第一条 SQL 为 `SET default_transaction_read_only=on`，随后 SHOW 为 on；只用独立 psycopg 查询，没有应用初始化。

- 原 skill `3e1eb5ac-6b62-486f-903e-2e3448e148f0`、版本 `2b4f9001-abf2-4b96-b9c8-ccb0380b509f` 仍 draft、is_published=0；最新旧 run 仍 `8158113c-7f56-41a4-941c-a5f82ed282fd`。
- 文档 `9db1470a-3de1-41d9-a100-9040d0f11433`；源 file `f18d328d-2b55-47a8-b479-a43374b28bdc`。
- active parse `prun_1c52774db5e722945a274f0c1f618372`；projection `drp_99cc6672bff5264790aaa572af205266`；312 chunks、36 页（1–36）。IR/projection hash 与方案只读取证一致。这是当前状态核对，不是 #14c 成功结果。
- 两测试库清理：最终命令退出 0 且 hash 核对后，对且仅对 `orgsec_acc_test`、`orgsec_full_test` 执行 `DROP DATABASE ... WITH (FORCE)`；随后查询 `pg_database` 返回空，两库均不存在。业务库未参与清理。

## 部署后如何为 #14c 新建并启动（Claude 执行，批次 D）

这里提供具体操作，不在本次发起模型/发布/部署。

1. 部署本改动，按既有部署流程应用 schema，确认 workflow_v2 和 Studio 已可用。不要改全局模型策略；使用平台当前允许且就绪的运行模型。不要重用/修改原整本草稿。
2. 在创建助手新建，选“整理文档 / 已绑定资料 / 文件”，选择上述源文件作为参考资料。业务需求使用：

   > 从《临床重症与药学超说明书用药专家共识·2025版.pdf》整理全部章节的全部超说明书用药条目，按原文顺序列出：药名、超说明书类型、具体内容、推荐用法、证据等级/推荐强度、原文页码。每个独立推荐用途/用法分别成行，不只提儿科；未说明字段写“原文未说明”；保留逐字原文依据，输出 Excel。

   确认业务 Brief 后应用候选；无需选择执行框架、切段、并发、恢复或导出协议。返回的入口是新包装版本，原草稿保持原样。
3. 接口等价流程（用现有登录身份，读取每步返回的 revision/hash，不猜值）：

```json
POST /api/v1/general-authoring/sessions
{
  "request_id": "orgsec14c_20261008_create",
  "object_type": "skill",
  "operation": "create",
  "description": "填写上面的全部章节整理需求",
  "brief_choices": {"object":"document","source":"bound","result":"file","multiple_steps":false},
  "resources": [{"file_id":"f18d328d-2b55-47a8-b479-a43374b28bdc","role":"reference"}]
}
```

   然后 `POST /api/v1/general-authoring/sessions/{session_id}/brief/confirm`：`expected_revision`、`expected_brief_revision`、`content_hash` 从当前 session/brief 返回，另传唯一 `turn_id`。再 `POST .../apply`：当前 `expected_revision`、`coverage.candidate_hash` 作为 `brief_review_hash`、唯一 `apply_request_id`。应用返回 `apply_result.skill_id/skill_version_id` 指向包装；包装图 iteration body 中保存单段的精确 skill/version。
4. 在返回包装的 Studio 测试页选完整流程试跑。接口为：

```json
POST /api/v1/skill-editor/{wrapper_skill_id}/versions/{wrapper_version_id}/preview-stream
{
  "inputs": {"notes":""},
  "input_files": [],
  "runtime_options": {"workflow_v2_test_scope":"full_workflow"}
}
```

   记录响应 `X-Run-Id`；绑定原文已在新包装与 child 中，不需要再上传 PDF。不用测试单独 prepare/iteration/merge 或直接运行无冻结对象的 child。
5. 先在看到模型输出前冻结原文对照清单，再逐章节核对条目和字段。每个空段须人工核对；所有失败、边界、结构缺口须交代。第 35 页 untrusted 表格如果影响等级/字段，保留明确人工缺口，不宣称全通过，不在本批次修解析器。Excel 与原结果逐行一致。每段实际阅读完整与有依据，只证明交付/来源，不证明零漏项。
6. 未完成且有剩余 attempt 时，调用 `POST /api/v1/skill-runs/{run_id}/continue` 继续该原批次；不重新描述需求、不重复成功段。身份变化需新建运行。来源与旧 child 保留，不接受把别的 run 封存结果贴入本段。
7. 核对通过且另获发布授权后：先按现有发布流程验证/发布精确单段版本，再刷新包装依赖并完整测试、验证/发布包装。发布 API 为 `POST /api/v1/skills/{skill_id}/publish`，body `{"version_id":"精确版本","release_note":"#14c分段整理已核对"}`；未满足既有验证/证明 gate 时处理明确缺口，不能绕过。
8. 正式启动只用新包装：`POST /api/v1/skill-runs`，body `{"skill_id":"包装ID","skill_version_id":"已发布包装版本","general_input":{"notes":""}}`。直接运行、聊天选择该入口和 Studio 共用同一 V2 拓扑。不要选择旧单段整本版本作为 fallback。

## Now / Later / Not needed

- Now：批次 A–C 与离线验证、测试库清理，已完成。
- Later：Claude 部署后真实 #14c 全量对照（D）、真实模型上下文/token/墙钟/费用实测；替换验收后才考虑删除旧循环代码。
- Not needed：新执行器/服务、第二个 judge、全局模型或发布政策改造、病历业务重构、表格解析器修复。本次未扩张到这些范围。

最终验证日志 SHA256：

- `orgsec-acceptance-final.log`：`99382ef18dccc6e27dda3344842263fcb303c97840790dbfcdbf043ae6ca068b`
- `orgsec-full-final.log`：`6686a5ae58c72c53e5e3b0e581b720457d61658a1c28f36c4b15614b5345918f`
- `orgsec-frontend-final.log`：`3fb518d71011aaaf9a4c50dd1d8c3404f639ec3c9124d091a5b5dd9465e04718`
- `orgsec-tsc-final.log`：`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`
