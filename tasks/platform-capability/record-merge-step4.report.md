# 病历合并第 4 步：发布与入口迁移准备

**工程交付状态：READY**。**真实发布状态：BLOCKED**。现有 s1/s4 真实结果不满足 acceptance-reference，不能据此审批发布。第 5 步删旧代码未开始。

## 目标、边界与取证

目标是交付可以交给 Claude 执行的精确版本迁移请求、发布/回退顺序和真实验证步骤。完成条件：当前库存与真实运行可定位；脚本不写业务库、不发布，只生成新草稿请求、检查已冻结运行；平台验收零跳过及 `scripts/test-all.sh` 通过。

worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recmerge4`；分支 `feat/record-merge-step4`；HEAD/base `2d9a867343cc13ac47047ecb5e4639188083897d`，本地 `origin/main` 同 SHA。未 fetch、commit、push。初始用户未跟踪 `.codex-out/` 未读取或修改。

先读 AGENTS.md 的 Decision and Execution Standard、优先架构文档、skill 创建协议与能力索引。已获授权的是 10-08 确认方案中的第 4 步代码/脚本准备，复用原接线，不新建 skill 类型或 runtime；用户本轮明确把真实运行、人工确认、发布留给 Claude。依据文档不在本 worktree，现场从主 checkout 只读取得：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/platform-capability/record-as-bound-document-plan-2026-10-08.md`，§6 第 4 行。
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/platform-capability/record-merge-acceptance-reference-2026-10-08.md`。
- 当前已合并的 `tasks/platform-capability/prompts/record-merge-step3.report.md`。

本机 `pharmacy_review` 用直接 psycopg/psql 查询，libpq 从连接建立即设置 `default_transaction_read_only=on`；库存/运行取证连接及新脚本第一条 SQL 仍为 `SET default_transaction_read_only=on`，SHOW 已确认 on；监控会话数的连接同样由 libpq 开启只读。业务取证只有 SELECT。不调用会锁定/更新的 `trial_proof`、发布 readiness 或业务 Python 服务。脚本无 app imports、HTTP 或模型调用。只记录身份、计数、状态与 hash，患者正文不落入交付文件。

## 真实复跑现状

固定 skill `2b37e769-dfcf-42e3-8e2c-32dddb510e1c`。必须区别完整父运行和逐药内部 child；不能把最新 child 当整份 s4 结果。

| 样本 / 合同 | 精确 skill 版本 | 最新整份 run / UTC created_at | DB 状态 / 耗时 | 对象×检查项；模型提交 / 宿主补缺 / 完成 | 实际检查 / 对照结论 |
|---|---|---|---|---|---|
| s1，第 3 步 `bound_document_items_v1` | `12386343-7409-4987-8f2a-68ae6bec43d2` | `f7765c3a-dbd8-40b3-aa37-976997bbb7de`；10-07 19:18:20 | success；53.185s | 21×4=84；0 / 84 / 0 | not_completed；input_cap；全部未查，明确不合格 |
| s4，同一第 3 步合同 | `12386343-7409-4987-8f2a-68ae6bec43d2` | `c161498e-3cdf-4aa1-b204-829dcfe56d35`；10-07 19:18:20 | success；105.046s | 8×4=32；28 / 4 / 0 | not_completed；cumulative_input_cap；28 manual_required+4 not_checked，不合格 |
| s4，较新的逐药试验合同 `bound_document_items_per_object_v1` | `3fb15a5f-9f71-476d-99f1-bbf9e3b195c2` | `09802cae-863d-4a8a-82fe-b9abaf0a12ac`；10-08 00:54:38 | success；212.235s | 8×4=32；32 / 0 / 1 | partial；31 manual_required+1 not_applicable；不能替代第 3 步合格证明 |

位置：`general_runs.output_object_json` 的 `coverage_snapshot/items/completion`；`agent_trace_json`（或 `trace_json.agent_trace`）的交付、逐项快照和 `result_submission`；`encounter_run_bindings` 的精确 encounter/version/context；`llm_call_audit` 的真实调用。三个父 run 均为 `studio_eval`、未发布版本；报告均仍 `pending_pharmacist_review`。本次未执行模型。

| 对照项 | 当前持久化证据 | 结论 |
|---|---|---|
| s1：无抗菌药范围说明、21 条逐项交代 | 第 3 步 84 条均为宿主 not_checked | 失败，不能以“0 问题”判合格 |
| s4：品种问题和术后第 3 天疗程问题 | 第 3 步头孢两个 object 的 selection 未形成已核对问题；术后 duration 的 proposed issue 因规范依据缺失/引用与字面缺口降为需人工；术前对象四项未查 | 失败；0 resolved，品种和疗程均未形成合格可核查结果 |
| s4：首剂时机与儿童剂量必须保留人工缺口 | 有 manual_required，但同时有引用/对象定位失败 | 人工状态存在不等于业务验收通过；Claude 还须核具体缺口 |
| 导航与枚举 | coverage 对象数 21/8；第 3 步交付快照窗口数 27/33 | 对象分母吻合；窗口数不证明导航 100%，本轮未独立核完导航发送链 |
| 引文/身份/封存 | 有实际交付快照、来源拒绝记录及 result_submission 字段 | 本轮未以在线同一签名 secret 验 HMAC，不能把字段存在写成有效引文全部通过；真实验收待核 |
| 较新逐药 s4 | proposed issue 2 条最终均需人工；对象原文错配、quote_not_actually_sent、literal_claim_unverified、result_conflict 等缺口 | 不能用“提交率100%”判可用；未找到该版本 s1 整份复跑 |

审计计数：第 3 步 s1 5 次，prompt/completion tokens 175127/691；s4 9 次，288180/5820。较新逐药 s4 合计父+直接 child 为 55 次、1090510/25582。模型记录均 `qwen3.8-27b`，task `patient_record_skill_run`。这只证明持久化调用记录和成本，未独立证明线上代码 SHA 或业务正确性；本轮不调整模型或预算。

病历身份与代次：s1 encounter `92c20642-c4de-40d4-ad2b-a904c1d168d3` / record version `6ea3cfa0-8ce0-48b3-a92b-de17d1631d59`，generation `1cdcf1fc0a884809bb52a8bf079a8df5`、structure `b6029df582214767a2a8f60aef67fa10`、parse `6d93a2b6-a3bc-4ef4-8091-4b3be612853c`；s4 encounter `00a594b9-7e1e-45a7-8cc0-e00202f6bbbf` / version `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2`，generation `295918b1dd7c4d90b5cb625d914ef711`、structure `ca32a3eca46845eab672704755321fde`、parse `21a092e6-6d0b-4266-8ccb-52ad28538e81`。两者 coverage 中术语 release `34ca596d-d599-5c80-8bbc-6f67cab8866b`、whole-cell/v1。以上是已运行快照，Claude 新运行前必须重核当前代次。

## 能力、默认入口与精确依赖库存

| 能力 / skill_id | 当前发布版本 | 默认入口实际指向 | 本轮迁移 |
|---|---|---|---|
| 围手术期抗菌预防单份；`2b37e769-dfcf-42e3-8e2c-32dddb510e1c` | `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`，label `package-20261005193454`；deep_agent/tool_runtime_v1；marker 无 | `/skills/{id}/run` 无 version pin 时按 published 版本解析；有 pin 时要求该精确版本可运行。workflow child 也是它 | 合格后发布新逐项版本；当前不能发布 |
| 逐份病历检查 / 批次 wrapper；`a24a56ef-2498-4951-bf1b-404a53a15af1` | `7e815907-b3d7-43c7-ab62-8a41955c5fa0`，label `authoring-draft-v1`；general_workflow_v2 | workflow 默认取发布版本；病历批次入口按指定 child 的 skill+version 寻找匹配已发布 wrapper，不是一个独立批次默认指针 | 建新 wrapper 草稿，真实两对象试跑后发布 |
| wrapper 内 `check_records → check_record`（iteration body） | child 精确 `2b37e769… / fe86e2d3…` | input_mapping：encounter←iteration.item，focus_scope←start.focus | 只改该节点版本；其余图与输入映射保留 |
| 病历质控（样板）；`ef908677-b8ed-4039-b9d4-e885d7c59047` | 两行 is_published=1：`95eb6ed7-7745-4cdc-8823-6a9bb81ce1cc`、`225ac2ac-22ce-4db7-b761-e7bc5ee0a814` | case scope 的旧临床轨；不能据这两行声称唯一默认版本 | 不属本次 encounter 检查迁移；不清理或修复 |

相关 workflow 全库按 `runtime_mode=workflow` 遍历 top-level 和 iteration body 的 skill 节点，引用目标 skill 的版本只有上述 wrapper 一份。其精确 frozen manifest：

```json
{
  "schema_version": 1,
  "skills": {"check_record": {
    "skill_id": "2b37e769-dfcf-42e3-8e2c-32dddb510e1c",
    "skill_version_id": "fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516",
    "version_label": "package-20261005193454",
    "runtime_mode": "deep_agent",
    "external_write_capable": false,
    "content_hash": "089e1eaa282f1de0563cfd0aad08198c423a553ccb370807dadc9f19957f4cbf",
    "published_at_freeze": true
  }},
  "knowledge_scopes": {}, "model_routes": {}, "external_operations": {}
}
```

没有另一个需要同步的 model route 或外部写依赖。单份三份启用 `specific_skill/reference` 绑定仍为 `26725c22-5e95-4d79-b1ec-5b071ecf6d58`、`3c5ba92b-8d35-4fab-a53c-bfec1e42d687`、`aca10e4e-a985-4f80-b899-b015fc591d19`；无需重绑。两能力的 `default_launch_contract_json` 均 null，旧版本 stored launch contract 为 chat；它不是一个额外默认版本字段。发布仍走现有 launch contract 推导，不在此另写入口政策。

目标 skill 其余草稿：`f0f88c90…` skill_loop_v1、`bf5d7eac…` bound_document_v1、`12386343…` bound_document_items_v1、`3fb15a5f…` per_object_v1；均未发布、default-agent-auto-select=false，后两个没有 last_dryrun_run_id/dryrun_approved_at。旧发布版本 default-agent-auto-select 也为 false，保持 false，不自动打开 Chat 自动选取。

另有 15 个带 encounter input 的未发布能力，均没有正式默认入口，不在本轮逐一迁移：

| draft skill_id | 精确草稿版本 |
|---|---|
| 0513e3ff-8fbf-445b-a306-1c56627ee79b | 5e9ef917-1b37-4654-955b-3cea73bd2851 |
| 0acd22d6-ba00-4e30-bbce-19ce03047334 | fdf7f2c5-c7fd-4789-a248-6ff216bdaf26 |
| 2113ee15-cdd2-41a9-bd9e-f134bcc7bcc9 | c47c829a-1375-4932-9723-278bfef66359 |
| 33908119-68a6-4940-a765-27c379653586 | 336f613e-c8fe-4af1-9913-3a1a131c5093 |
| 3e68f242-4acc-48d5-89a0-8473e9b79d8a | 7ae6a737-9215-47bd-9d04-c8e6148189ac |
| 5406b2ab-bbd9-4079-b94e-90cc5d9bf3d3 | d2d823b6-ca42-4601-8139-51de038f8960 |
| 598d2d6c-f8e6-4a6c-a8a9-ef1d1455aa58 | 3e20a04b-640b-463f-8b0b-50da09449f77 |
| 5cb46d20-94a3-4993-aea2-d42ca3d908e7 | bc81e9b5-2bed-42d3-b9f6-bcdb71b37b0a |
| 6d50a2e9-093e-4666-a596-5256eb1a418f | 96ee2b80-202e-4f3a-827c-0603745e25f0 |
| 6e6b7db5-d17a-4aae-a90e-7b3dc72e8305 | d18ae993-f91f-4b18-93ce-6e0478e7f4b7 |
| 6feb58a0-21d5-482d-bbfa-28fbc43f5f6f | 209617f5-2996-438f-a491-c80b20f2ea66 |
| 9e856d5b-3678-4246-af25-966a57334484 | 556268c7-0b01-4274-8d22-210c16672ee2 |
| c97f625d-3569-4ef6-bb6a-cda89f00b5eb | 2d6027fd-10cd-48cc-ad04-733a27b1e240 |
| cb7d3d57-3abf-4105-a823-9e103d528c06 | 13bdac2e-3ed7-4d11-8604-e2c50453909d |
| f7faa9a0-9e0b-46fb-a327-b57f172911ef | cfb65f7e-f715-4462-b151-85cba64c8031 |

取证时两目标 skill 无 queued/running 行。只读 frozen 脚本捕获 wrapper 历史父/子共 72 行的版本/输入快照 hash，存 `/tmp/recordm4-frozen-before.json`，不包含正文。该查询不等于第 5 步全库定时/队列/Chat 退役审计。

事实 owner：`skill_runtime_policy.py:_latest_published_version/_version_by_id`；`batch_check_service.py:available_wrapper/freeze_batch_if_eligible/continue_batch`；`encounter_skill_run_launch.py:load_frozen_child/retry_child`；`general_workflow_v2_service.py:compile_workflow_v2_for_version/prepare_workflow_v2_run/assert_workflow_v2_publish_proof`；`patient_record_publish_service.py:trial_proof/approve_encounter_trial`；`skills.py` 版本/审核/发布 API；`skill_test.py` saved-version preview API；前端 `UnifiedSkillRunPage`、`BatchCheckLauncher` 与 `/skills/[skillId]/run/page.tsx`。

## 第 4 步动作、执行者与回退

`Vnew` 优先指已存在第 3 步精确草稿 `12386343-7409-4987-8f2a-68ae6bec43d2`，**仅当它的真实复跑已合格且内容未变才能发布**。本次证据不满足。若需改 skill 内容，则另建后继版本，并回填真实 UUID、重新验收；不能默认采用较新 per_object 草稿。`Wnew` 是 API 新建 wrapper 返回的 UUID，目前不存在，不能预造一个已发布 ID。

| 顺序 | 动作及精确变化 | 执行者 | 失败/回退 |
|---|---|---|---|
| 1 | 核在线代码 SHA、工具注册/运行 readiness；冻结原版本、资料、代次、历史 run hash；s1/s4 单份 Vnew 真实 preview 各一次 | Claude 真实验证；脚本只读冻结 | 不合格则停在草稿，旧默认不变；需修业务内容/平台错误另按授权处理 |
| 2 | 管理员逐条核 acceptance-reference；`encounter-trial-approval`，再现有 `/skills/{single}/publish`：fe86e2d3…→Vnew | Claude 代用户事实确认+发布，发布门仍强制 | 拒绝不能跳门；失败保持旧版本；成功但后续失败则先回旧 child |
| 3 | 发布后正式单份入口各核一次 s1/s4；针对 Wold=7e815907… 生成新草稿请求，check_record child fe86e2d3…→Vnew；完整图与配置保留，移除旧 frozen manifest，API 重新编译 | 脚本生成；Claude POST 现有 `/skills/{wrapper}/versions` | 旧 pin/manifest/发布指针变化则脚本拒绝；新草稿失败不动旧 wrapper |
| 4 | 同一 Vnew，用管理员 batch trial 跑 s1+s4 两对象；选匹配 Wnew；检查父只采用子封存结果、导出一致及权限 | Claude 真实模型+人工确认 | 两对象未通过，不发布 Wnew；回旧 child 后旧 wrapper 可重新接新批次 |
| 5 | 现有 wrapper publish，7e815907…→Wnew；核正式 batch readiness 指向 Wnew；默认单份/默认 workflow 页面及新发布精确链接指向新版本 | Claude 发布/入口核对 | 回旧 child 后，走现有 `/publish` 恢复旧 wrapper；仍重走 gate，拒绝时报告不能保证自动回退 |
| 6 | 迁移后只读核原 72 行身份及输入/版本快照 hash；新 runs 可以增加，原行不能被迁移修改 | 脚本 + Claude | 任一旧行变化立即停止，核是否有正常执行状态刷新或迁移异常；脚本不修历史数据 |

**顺序不可反转**：`available_wrapper(trial=True)` 也要求 child 已发布；只有 wrapper 可未发布试跑。当前平台没有本任务可用的单份+wrapper 原子联动发布接口。发布 Vnew 会撤旧 child 发布指针，使旧 wrapper 无法接收新的批次，直到 Wnew 试跑并发布完成。Claude 应在人工可控的发布窗口完成这个顺序，失败立即恢复旧 child；不能靠修改 is_published SQL、伪造试跑证明或放宽 gate 消除这个窗口。已冻结的批次保留旧 child/wrapper；本次 PG 回归对此验证。

回退优先用 `/skills/{id}/publish` 精确 `version_id`，依次旧 child `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`、旧 wrapper `7e815907-b3d7-43c7-ab62-8a41955c5fa0`。现有 `/rollback` 的 `target_version` 实际按 **version_label** 查询，不是 UUID；如用它，分别填 `package-20261005193454`、`authoring-draft-v1`，且需证明 label 唯一。旧版本再发布也有当前身份/权限/试跑/依赖 gate，本轮未执行故不能保证仍通过。恢复失败不得直接写表。已有新报告只读保留；不替换/重算任何旧报告，不改已运行批次绑定。

默认入口不另造切换表或服务：发布指针就是无 pin 页面默认。精确旧链接本来就不应静默改跑新版本；新发布 handoff 用 `/skills/{id}/run?skill_version_id=Vnew`。Chat 自动选取继续 false。已有表格包装及其他临床 case skill不自动迁移。

## 脚本与测试

新增 `scripts/record_merge_step4.py`：

- `frozen` 用 SELECT 把 wrapper 全部父/子 run 的版本身份、输入/版本快照 hash 输出到 stdout；`--before` 检查旧集合保持，允许新 runs 增加。hash 包含执行时可能正常刷新的快照，故应在发布操作前后立即比较；若期间正在执行，hash 差异需现场判断，不能把它当自动修复指令。版本 ID 不允许变化。
- `draft` 要求当前唯一发布 wrapper=操作者指定 old UUID、唯一 node、节点 old pin 与 frozen manifest一致、新 child已发布/ready、新逐项合同与 encounter required input mapping匹配。输出现有 create-version API payload；不发送请求、不发布。
- 完整复制 wrapper 业务图、预算/策略/输入输出与配置，只改指定 child UUID；去掉旧 frozen manifest 和 authoring 审核元数据，保留 API 重编译及试跑门。不会继承默认自动选取/旧试跑/发布证明。
- `--dsn` 必须 loopback；连接从启动 read-only，首次 SET/SHOW，随后 repeatable-read read-only 快照。不读取 .env、不调用应用 DB初始化，不保存病历正文。

业务库实际执行 frozen 成功；对未发布 `12386343…` 实际执行 draft 被 `published_ready_child_required` 拒绝，exit 1，符合预期；没有输出可被误当成发布请求的 payload。

`backend/tests/unit/test_record_merge_step4.py` 新增 10 项：嵌套节点更新、旧 pin/manifest漂移、重复/缺节点、未发布 child/wrapper、错误合同/skill/input mapping拒绝，其他节点/配置完整保留、审核不继承、loopback和连接初始只读、旧 frozen 集合保护；隔离 PG 中新发布指针存在后旧批次继续/重试仍取旧 wrapper+child，旧原行在切换时 hash不变。PG 新指针用合成测试数据设置，只用于复现发布后的状态，**不声称真实发布 API或真实临床验收已通过**。现有平台测试继续覆盖发布门、旧报告/批次展示与导出。

manifest 仅在 `scripts/acceptance/offline_manifest.json` 末尾追加“病历合并第4步只读迁移准备与运行版本冻结”。未改 backend生产逻辑、frontend、模型、预算、证据门或旧执行分支。

## 给 Claude 的可执行真实验证/发布步骤

以下步骤是交接指令，本轮没有执行。使用已有管理员登录态；token 放受控环境变量，不记录到报告。设置 `API=http://127.0.0.1:8000`、`S=2b37e769-dfcf-42e3-8e2c-32dddb510e1c`、`W=a24a56ef-2498-4951-bf1b-404a53a15af1`、`Vnew=12386343-7409-4987-8f2a-68ae6bec43d2`；有后继版本则先明确换成该精确 UUID。`PYTHON_BIN` 指向装有 psycopg 的现有 backend venv；在本 worktree 执行脚本。

1. **前置只读核对**：记录实际服务代码 SHA（不能用当前 worktree SHA代替运行服务 SHA）、部署环境和工具可用状态；GET `/api/v1/skills/$S/versions` 核精确 Vnew marker/schema/check_ids/runtime、完整 material_plan与三份 reference 绑定。检查 current record versions/代次和原页可访问，21/8变化先说明。不得切换模型、预算、证据门。当前不足以发布，先核在线环境与已知失败，不无条件重复刷模型。
2. **单份各一次**：使用现有 saved-version preview-stream，inputs key为 `encounter`，附 `focus_scope` 保持原业务说明。不要拿 test-prompt、新写 Python runtime 或伪造 studio_eval替代。

```bash
curl --fail-with-body -sS -N -D /tmp/recordm4-s1.headers \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  "$API/api/v1/skill-editor/$S/versions/$Vnew/preview-stream" \
  --data-binary '{"inputs":{"encounter":{"encounter_id":"92c20642-c4de-40d4-ad2b-a904c1d168d3","version_id":"6ea3cfa0-8ce0-48b3-a92b-de17d1631d59"},"focus_scope":"围手术期抗菌药物预防用药检查"}}' \
  > /tmp/recordm4-s1.stream
curl --fail-with-body -sS -N -D /tmp/recordm4-s4.headers \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  "$API/api/v1/skill-editor/$S/versions/$Vnew/preview-stream" \
  --data-binary '{"inputs":{"encounter":{"encounter_id":"00a594b9-7e1e-45a7-8cc0-e00202f6bbbf","version_id":"3ee31eea-2c07-4795-ab39-1b12b2ecb8c2"},"focus_scope":"围手术期抗菌药物预防用药检查"}}' \
  > /tmp/recordm4-s4.stream
```

从 `X-Run-Id` 取得真实 run，GET `/api/v1/skill-editor/previews/{run_id}` 及持久化记录核结果；stream结束/DB success 不作合格判据。两套不并行。

3. **业务与工程逐条人工核**：
   - s1：21个用药对象（四 checks则84组合），均有原文支持的非抗菌药/不适用说明；不允许全未查；任意抗菌预防问题误报失败。
   - s4：8个对象（32组合）；术后头孢品种与持续至第3天疗程必须形成可审核问题，引用指导原则第9页原文及本次病历原文。引用为 reference_original/object_original，不把病历编号充当指南。首剂缺实际给药/切皮时刻需人工，医嘱14:13不等于给药；儿童剂量资料缺条款/宿主计算证明时说明缺口，不伪称已核。
   - 每个已接受 quote位于实际发送窗口；零跨run/encounter/version、零未发送/越界接受、零角色混用。检查导航总集/实际发送集相等，逐项交代100%，每项未查原因具体；局部坏引用只降本项、身份错误终止；仍 pending_pharmacist_review。
   - 验封存与原输入、实际模型路由审计、prompt/completion token、调用数、耗时/停止原因；指导原则第9页必须实际读取/发送。只看引用数量或结果 seal字段不够。
   - 打开单份详情/原页，下载实际产物；前端、保存结果、XLSX一致。患者正文/实际文件留受控仓库外，不提交。
4. **确认与 child 发布**：两单份全部通过，记录代确认者、逐条意见和 run IDs；GET encounter-trial-readiness（指定 run_id）确认真实 host proof，然后 POST `/api/v1/skills/$S/versions/$Vnew/encounter-trial-approval` payload `{"run_id":"实际通过的run","note":"s1/s4对照逐项核对意见"}`；再 POST `/api/v1/skills/$S/publish` payload `{"version_id":"Vnew真实UUID","release_note":"病历合并第4步：真实对照已核"}`。若 partial 仅由真实资料缺口导致且业务问题已保留，原人工路径决定；不能批准本报告中的 0完成/31人工现状。限制发布 token若 gate要求则用现有流程取得，不绕过。
5. **正式单份入口验证、保存迁移前快照、生成 wrapper草稿**：发布 child 后通过实际 `/skills/$S/run?skill_version_id=$Vnew` 单份入口各执行 s1/s4 一次（同第2项病历与关注范围），请求为现有 `POST /api/v1/skill-runs`，例如：

```json
{"skill_id":"2b37e769-dfcf-42e3-8e2c-32dddb510e1c","skill_version_id":"Vnew真实UUID","general_input":{"encounter":{"encounter_id":"92c20642-c4de-40d4-ad2b-a904c1d168d3","version_id":"6ea3cfa0-8ce0-48b3-a92b-de17d1631d59"},"focus_scope":"围手术期抗菌药物预防用药检查"}}
```

s4只替换encounter/version。保存两个正式单份run IDs，按第3项核对；失败先回旧child，不继续wrapper迁移。第2项preview用于取得发布证明，不冒充正式单份入口验证：当前没有合格前置证明，因此完整执行预计2次preview+2次正式单份+1个两对象批次（共6个样本执行），不是大规模评测。若已有同一精确版本合格的前置preview及人工意见，则可复用真实证明，避免重复调用。

然后：

```bash
DSN='postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review'
"$PYTHON_BIN" scripts/record_merge_step4.py --dsn "$DSN" frozen \
  --wrapper-skill "$W" > /tmp/recordm4-release-before.json
"$PYTHON_BIN" scripts/record_merge_step4.py --dsn "$DSN" draft \
  --wrapper-skill "$W" --expected-wrapper 7e815907-b3d7-43c7-ab62-8a41955c5fa0 \
  --from-child fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516 --to-child "$Vnew" \
  --label record-merge-step4 > /tmp/recordm4-wrapper-plan.json
jq '.payload' /tmp/recordm4-wrapper-plan.json > /tmp/recordm4-wrapper-request.json
curl --fail-with-body -sS -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  "$API/api/v1/skills/$W/versions" --data-binary @/tmp/recordm4-wrapper-request.json \
  > /tmp/recordm4-wrapper-created.json
```

必须先人工审 diff；POST前重新跑 draft并比较 `source_definition_hash`及payload，源wrapper发布指针、图或child内容变化则重新准备；不是服务端CAS，生成请求不锁定后续发布。取返回 `data.version_id`为 Wnew；GET版本核新 child和原input mapping。runtime/发布重算完整manifest，不复制旧 content_hash。

6. **真实两对象 batch trial**：GET `/api/v1/skill-runs/batch-check/readiness?skill_id=$S&skill_version_id=$Vnew&trial=true`，必须 ready且wrapper_version_id=Wnew；有另一匹配wrapper则停下来核精确版本，不能静默跑它。POST如下（将两个字符串替换为真实UUID）：

```json
{
  "skill_id": "2b37e769-dfcf-42e3-8e2c-32dddb510e1c",
  "skill_version_id": "Vnew真实UUID",
  "encounters": [
    {"encounter_id":"92c20642-c4de-40d4-ad2b-a904c1d168d3","version_id":"6ea3cfa0-8ce0-48b3-a92b-de17d1631d59"},
    {"encounter_id":"00a594b9-7e1e-45a7-8cc0-e00202f6bbbf","version_id":"3ee31eea-2c07-4795-ab39-1b12b2ecb8c2"}
  ],
  "focus": "围手术期抗菌药物预防用药检查",
  "trial": true
}
```

端点 `/api/v1/skill-runs/batch-check`；GET `/api/v1/skill-runs/{parent_run_id}/batch-check` 到终态，核parent版本=Wnew、两个child版本=Vnew、独立绑定/来源/封存结果。对两个子结果重复第3项对照；父只采用保存结果，不作另一轮医学资格判断；两对象不能串证据。下载 `/api/v1/skill-runs/{parent_run_id}/batch-check/export` 并实际打开核逐项、两种依据与人工状态。试跑新wrapper会产生新的历史行，不更新旧行。
7. **wrapper 发布与正式入口核对**：真实批次及人工对照通过后，GET `/api/v1/workflow-v2/skills/$W/versions/$Wnew/publish-readiness`；现有 `/skills/$W/publish` 发布 Wnew。GET batch readiness `trial=false` 必须返回 Wnew。打开无pin单份与默认workflow页面核当前published；核新发布精确链接；旧报告原页和导出各至少抽查一个。正式批次入口已由上述真实两对象 trial覆盖同一创建/冻结/执行路径，不自动追加第二批模型复跑；如正式入口资格与试跑不同而失败，先定位再决定受影响复跑。
8. **冻结不变及回退准备**：发布操作前后立即运行 `frozen --before /tmp/recordm4-release-before.json`，零变更；执行期间正常快照刷新单独解释，版本ID不得变。原72行历史报告不重算。若任何验收失败，按上文顺序通过既有publish恢复旧child/旧wrapper，保留新草稿与失败run；不得改库修报告。记录最终新UUID、前置preview与两个正式单份run、两个批次child及批次parent、发布/审批证明和回退实测结果。

## 离线验收与收尾

定向最终10项通过，0失败/错误/跳过（2.007s）。初轮PG测试发现比较整个快照会把运行时正常父快照刷新当成迁移变更：切换时仍比较完整freeze hash；执行后以实际调用和原行精确版本断言运行不换版本。没有因此改生产运行时或放宽迁移检查。

平台最终验收：2057项，失败0、错误0、跳过0，633.612s，exit 0；日志 `/tmp/recordm4-platform-final.log`。首轮2057项为1失败+2错误，均由缺少前端tsx/Node依赖引起；补齐环境后重跑，没有删测试或降验收标准。复用主checkout已安装依赖的忽略链接 `frontend/node_modules`、`agent-runtime/node_modules`；当前源码执行tsc编译，使用Node22；没有安装依赖或重启服务。

`scripts/test-all.sh` 最终 exit 0：后端 unittest 14,383项，失败0、错误0、跳过114，1537.446s；HMAC pytest 3项通过、零跳过，0.19s。日志 `/tmp/recordm4-full.log`。114项是现有测试条件跳过，包含显式 PG opt-in、仓库外真实病历/历史证据、已退役工具合同、宿主进程元数据与可选 Node/Docker 条件；不作为已验证证据，不影响平台验收零跳过。逐原因计数 `/tmp/recordm4-full-skip-summary.json`。平台首次启动前pg_stat_activity=52，重跑前=59；test-all在平台进程exit0后启动，启动前=43。两套顺序运行，启动前≥60则每分钟等一次；本次各启动点均小于60，运行中曾观察到74但没有因此并行启动下一套。too many clients归环境争用，未通过时不能宣称测试通过。隔离测试库仅 `recordm4_acc_test`、`recordm4_full_test`；结束后逐库确认连接数0，普通 DROP DATABASE 删除（不用 FORCE），再查 pg_database 两库均不存在。没有删除其他数据库或停止服务。

复跑命令（两套必须顺序；启动前先查 pg_stat_activity，≥60每分钟等一次）：

```bash
PATH=/opt/homebrew/opt/node@22/bin:$PATH \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordm4_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
PYTHONPYCACHEPREFIX=/tmp/recordm4-pycache \
bash scripts/acceptance/run_platform_acceptance.sh

PATH=/opt/homebrew/opt/node@22/bin:$PATH \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordm4_full_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
PYTHONPYCACHEPREFIX=/tmp/recordm4-pycache MODEL_REGISTRY_ENABLED=false \
bash scripts/test-all.sh
```

最终只读复核：原72行 frozen 输入/版本快照 hash零变化、新行0；目标 single/wrapper 发布 UUID仍分别为 `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516` / `7e815907-b3d7-43c7-ab62-8a41955c5fa0`。本轮没有业务库写入、真实模型调用、发布、服务重启、SSH、commit/push。脚本、测试、manifest的验收前后 SHA256完全一致；git diff --check通过，index为空，branch/HEAD未变；初始 `.codex-out/`保留。

Now：第4步代码/脚本与交接准备；Claude先补足真实验收，再确认发布、迁移默认入口与workflow依赖。Later：第5步全库旧依赖审计、关闭及删除旧分支。Not needed：新服务/执行器、全局模型或预算改动、自动药师批准、批量重写报告、自动迁移所有草稿、扩大临床benchmark。
