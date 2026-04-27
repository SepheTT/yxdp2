# NL Authoring v1 → V2-takeover-后-main 合并集成计划

日期：2026-04-28
版本：v5（修订基于 Codex 第五轮评审 — 执行细节收口，可开 Phase 0）

## 0.-3 v5 修订要点（针对 Codex 第五轮评审）

Codex 第五轮判定**已无 P0**，剩下 6 个 P1 都是签名/文案级。全部实测核证：

| Codex 项 | 实测 | v5 修订 |
|---|---|---|
| **P1-1** dispatch reject 时 V2RouteDecision.execution_path 仍是 'v1' | dispatch.py:70/81/89/103/118/133/148 全 `EXECUTION_PATH_V1` | §7.4.1 拍死语义：worker 在 authoring dryrun + reject 时**显式 override execution_path='v2_declarative'**（标记"V2 拒绝过"，便于审计 + §17 测试断言一致）；生产 review reject 仍写 'v1' |
| **P1-2** append_review_run_event 缺 status | 真签名 `(conn, run_id, *, event_type, status, label='', detail='', payload=None, created_at=None)`——status 必填 | §7.3 / §7.4.1 调用补 `status='running'`（v2_dispatch）/ `status='failed'`（v2_dispatch_rejected_in_dryrun）|
| **P1-3** _mark_review_run_failed 调用形态错 | 真签名 `(run_id, error_text, *, error_stage, only_if_status=None)`——**不接 conn**（内部用 fresh conn）| §7.3 改 `_mark_review_run_failed(review_run_id, f"enqueue_failed: {exc}", error_stage="enqueue", only_if_status="queued")` |
| **P1-4** findings_count=None 类型错 | dataclass `findings_count: int`；frontend `number;` 无 nullable | §7.3 enqueue 后立返回 `findings_count=0`（status='queued' 表达未完成）|
| **P1-5** §6 标题"五条签收"误导 | 章节是执行口径，不是历史表 | §6 标题改 "**Gate 0 原四条**"；五条只在 §6.5 / Phase 4.5 出现 |
| **P1-6** Phase 3 status='completed' 与状态机不一致 | §19 状态机定 success/partial_failed | §6.2 完整改 `status in {'success','partial_failed'}`；旧 smoke 注释保留可读但不参与签收 |
| **P2-1** §12 D1-B / D2-A 仍有"D2-A"残留 | — | §12 改 D2-A' |
| **缺失** authoring dryrun reject 分支精确顺序 | — | §7.4.1 加 worker 伪代码顺序：override → mark execution_path → append event → mark failed → continue（跳过 V2 driver 和 V1 fallback）|



## 0.-2 v4 修订要点（针对 Codex 第四轮评审）

| Codex 项 | 实测证据 | 修订位置 |
|---|---|---|
| **P0-1** dispatch reject 时 worker 默认进 V1，违背 fail-fast | worker.py L408-411 `if decision.use_v2: ... else: run_engine_workflow`——任何 reject 都 fall V1 | §7.4 加 worker 分支：`_authoring_dryrun=True` 且 `not decision.use_v2` → mark blocked + 写事件，**不进 V1 else** |
| **P0-2** commit-before-enqueue 缺失 | FastAPI 请求结束才 commit；worker 另一条连接读不到 queued run | §7.3 流程明确：INSERT → `conn.commit()` → `asyncio.run(_enqueue_with_observability())`；enqueue 失败 → `mark_review_run_failed` |
| **P0-3** selected_skills_json 缺必填字段 | orchestrator.py:441-451 强制 `capability_type` + `sequence_no` 非空 + `attempt_no` | §7.3 完整字段示例；推荐复用 `_resolve_selected_skill_snapshots` 再覆盖 version_id |
| **P0-4** sync 函数里 await 跑不起来 | dryrun_skill_normalization (api line 188) + run_dryrun (service line 77) 都是 `def`；`_enqueue_review_workflow_job` 是 `async def` | §7.3 用 `asyncio.run(_enqueue_with_observability())` 同步桥接（review_service 现有模式）|
| **P1-1** 后端 polling 与前端 polling 冲突 | v3 §7.3 既说 frontend polling 又说 backend 90s polling | §7.3 改为 endpoint 立返回 `{run_id, status:'queued'}`，前端用 `/api/v1/skill-runs/{run_id}` 现有 polling |
| **P1-2** v3 文档残留 v2 口径 | grep "skill_event\|nl_authored 旁路\|v2 plan §7.4" 仍命中 | 全文清理：§2.2 / §6.2 / §12 / §15.4 / §3.2 commit message |
| **P1-3** PR-C 拆分操作法不全 | §2.1 只写 checkout from $INTEGRATION，没说 worker 改造是新写代码 | §2.1 PR-C 改成"在 PR-B 基础上新写代码，不是 cherry-pick" |
| **P1-4** manual draft 语义冲突 | §17 测试名 vs 注释矛盾 | §7.3 / §17 拍死：authoring dryrun 入口仅服务 `authoring_source='nl_clinical_method_authoring_v1'`；manual draft 走老 sandbox 路径 |
| **P2-1** §3.2 commit message 仍 15 处 | — | §3.2 commit message 改 22 处 |
| **P2-2** §15.4 错表名 | qc_run.error_text 不是 error_reason | §15.4 修正 |
| **缺失** 状态机合同 / enqueue 失败恢复 / dispatch rejection 不进 V1 worker 伪代码 | — | 新增 §19 状态机；§7.4 worker 伪代码；§7.3 enqueue 失败处理 |

**核心判断**：v3 方向（dryrun 进 worker、settings override、三段安全断言）正确；只是几处执行细节会让"按文档实现仍 V1 cover-up 或跑不起来"。v4 修这些，不动方向。



## 0.-1 v3 修订要点（针对 Codex 第三轮评审）

| Codex 项 | 实测证据 | 修订位置 |
|---|---|---|
| **P0-1** D2-A 自相矛盾：flag off 时 dispatch.py:67 直接 return `flag_off`，走不到 allowlist gate | dispatch.py:67-83 实测确认 | §7 重写为 D2-A'（dryrun 时 settings 局部 override，不动全局 flag）；§8.2 D2 重写 |
| **P0-2** authoring_source 旁路过宽：published NL skill 也带这字段，未来 V2 全局打开会绕过 allowlist 进生产 | `skill_versions.authoring_source` 是版本元数据，published 后仍存在 | §7 取消 dispatch.py 改动；§17 新增安全断言测试 |
| **P0-3** 方案 B 只抽 dispatch 不够：v2_driver.py:254 要求 `case_skill_run_id`，dryrun_service 没创建 case_skill_run/qc_run | v2_driver.py:254-258 实测确认 raise `V2 driver requires current_case_skill_run_id` | §7 改推荐方案 A（dryrun 进 worker 复用 lifecycle）；方案 B 须额外抽 lifecycle |
| **§15 误写** v2_driver 写 qc_run.execution_path | v2_driver.py:341 只设 `final_state["execution_path"]`；qc_run.execution_path 由 worker 在 mark 阶段写 | §15 路径图修正 |
| **P1-1** Phase 顺序反：Gate 0 ⑤ 依赖 Phase 4 | 当前 plan 说 Phase 3 跑五条 | §2.2 / §6 拆为：Phase 3 跑原四条；Phase 4.5 跑完整五条 |
| **P1-2** skill_event 表不存在 | 真实表是 `review_run_events`（database_pg.py:784），写入函数 `append_review_run_event` | §6.3 SQL 改用 review_run_events |
| **P1-3** PR 拆分缺 commit 操作法 | Phase 0 单 commit + Phase 1 整体 rebase 矛盾 | §2.1 加 cherry-pick / branch reset 操作法 |
| **P1-4** Phase 1 cd 路径写法 | §4.2.4 命令写得不严谨 | §4.2.4 改用绝对路径 |
| **P1-5** dispatch_reasons.py frontend 不能 import | Next.js 不能直接 import Python 模块 | §7.6 改用 dispatch_reasons.json + TS 常量同步测试 |
| **P1-6** skill_runs_view 22 处不是 15 处 | grep 实测 main 上 22 处命中（含测试断言）| §4 加 inventory 步骤 |
| **P2-1** Phase 0 git status 干净写错 | add -A 后未 commit 应有 staged changes | §3.2 / §3.3 修改命令文案 |
| **P2-2** Phase 2.5 SQL 占位 | 仍是 `...` | §5.5 加注：进 PR-A 前必须落具体 SQL |
| **缺失** execute_with_dispatch 接口 / 事务边界 / 安全断言测试 | — | 新增 §17 |

**核心判断**：v2 设计的"flag 默认关 + dispatch 加 nl_authored 旁路"是行不通的。dispatch gate 顺序是 flag → allowlist → pipeline_plan → ... 旁路加在 allowlist 这步等于 flag off 时永不生效。改为 **D2-A'：dryrun 时 settings 局部 override + dryrun 走 worker 路径复用 case_skill_run lifecycle**（推荐方案 A）。生产 review 仍走默认关，NL dryrun 通过显式调用上下文获得 V2，不污染默认配置、也不留下"published NL 自动绕过 allowlist"的安全洞。


作者：Claude
适用分支基线：
- 源分支：NL worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring`，HEAD `1f75041`（baseline），工作目录实测 32 modified + 36 untracked = 68 个 dirty 路径
- 目标分支：当前 `main`（V2 takeover 已合并），HEAD `4789923`

## 0.0 v2 修订要点（针对 Codex 第二轮评审）

| Codex 项 | 状态 | 修订位置 |
|---|---|---|
| **P0-1**：NL dryrun 直接调 `run_engine_workflow`，**绕过 worker 的 V2 dispatch，永远跑 V1**——之前 plan 错认为"draft pin 自然走 V2 主路径"是事实错误 | ✅ 全采纳 | §1.1 修订；§7 Phase 4 重写为"V2 dryrun runtime 集成（必修 P0）"；§6 Gate 0 加签收 ⑤；新增 §15 NL→V2 真实路径图 |
| **P0-2**：Phase 0 git add 清单漏 `services/skill_version_resolver.py` / `llm/prompts/skill_normalizer/*.md` 等 | ✅ 全采纳 | §3 Phase 0 改用 `git add -A` 完整快照 |
| **P1-1**：D2-C（默认开 V2 flag）风险大 | ✅ 采纳 | §8.2 D2 改选 **D2-A**（保持默认关 + 显式测试环境开启）|
| **P1-2**：fresh DB 不等于 existing DB migration | ✅ 采纳 | 新增 §5.5 Phase 2.5：existing DB migration runbook |
| **P1-3**：V2 acceptance 命令缺 `--file-id`、临时 DB 要先 `createdb` | ✅ 采纳 | §4.2 / §6.2 命令修正 |
| **P1-4**：Gate 0 缺 V2 路由核证第五项 | ✅ 采纳 | §6.2 新增签收 ⑤ |
| **P1-5**：一次性大合并太重 | ✅ 采纳 | §2 总体策略改为按 4 个验收边界拆分 PR |
| **D1**：差异化文案（ai-create=通用 / nl-author=临床合规）| ✅ 用户拍板 D1-B | §8.2 + 新增 §16 共存验收矩阵 |
| **D2**：V2 flag 默认 | ✅ 用户拍板 D2-A | §8.2 改 D2-A |
| **缺失**：NL dryrun→V2 真实路径图 / existing DB migration / UI 共存验收矩阵 | ✅ 补齐 | 新增 §15 / §5.5 / §16 |

**核心判断更新**：之前 plan §1.1 写"NL worktree 通过 `_resolve_explicit_version_id` pin draft + dispatch 主路径自然走 V2"是**事实错误**。`_resolve_explicit_version_id` 只解决"哪个 version"问题，不解决"V1 还是 V2"——后者由 `worker.py:374-406` 在 case_skill_run 层 dispatch，`run_engine_workflow` 本身就是 V1 入口。NL `dryrun_service.py:219` 直接调 `run_engine_workflow` 等于**绕过 V2 dispatch，永远跑 V1**。这是一个**隐性 V1 fallback** bug：NL authoring "PR1+PR2+PR3 全完成"的自陈基于错觉，pipeline_plan 是否真能被 V2 driver 消费**从未被验证过**。

---

## 0. 这份文档替代什么

**作废**：`tasks/nl-authoring-v2-takeover-realignment-2026-04-28.md`

那份文档实质性缺陷已确认（详见 §1）：
- 把脏 DB 状态当代码事实
- 把 NL 产品契约偷换为 V2 A/B payload 一致性
- V2 dispatch reason 字符串名字写错

建议在合并本计划后把那份文档物理删除或移到 `tasks/archive/`。

---

## 1. 实测事实校准（含 Codex 评审接受度）

### 1.1 Codex P0/P1 评审采纳清单

| Codex 项 | 实测核证 | 采纳度 |
|---|---|---|
| **P0-1** schema drift（DB 有列但代码 schema 没）| ✅ 属实。`backend/app/core/database_pg.py:294-346` 当前 main 的 `skill_versions` 定义里 8 个 NL 字段一个都没有；`run_purpose` 在 main 上 0 行 | 全采纳 |
| **P0-2** Gate 0 四条签收不能用 ab_compare 替代 | ✅ 属实。原 Gate 0 是 NL 产品契约（draft dryrun + publish_readiness + run_purpose 过滤 + draft/production 分类），与 V2 A/B 一致性零重叠 | 全采纳 |
| **P0-3** V2 A/B harness ≠ draft dryrun acceptance | ✅ 属实。`run_v2_fixture_ab_acceptance.py` 当前 `_create_review_run()` 是 production-style，没有 draft_version_id / authoring_dryrun 概念 | 全采纳 |
| **P1-1** "临时 env allowlist 不是产品 dryrun 机制" | ✅ **属实**（v2 修订）。事实链：NL `dryrun_service.py:11,219` 直接 `from app.graph.profile_router import run_engine_workflow` + `final_state = run_engine_workflow(...)`；当前 main `worker.py:48-49,374-406` 表明 **V2 dispatch 是 worker 在 case_skill_run 层做的**——`run_engine_workflow` 本身就是 V1 入口。所以 NL dryrun 绕过 V2 dispatch、永远跑 V1。`_resolve_explicit_version_id` 只决定 version pin，不决定 runtime 路径。**Codex 担心的 dispatch allowlist 不是核心问题——核心是 NL dryrun 根本没进 V2 dispatch** | **全采纳**，§7 Phase 4 重写为 "V2 dryrun runtime 集成（必修 P0）" |
| **P1-2** V2RouteDecision.reason 名字错 | ✅ 属实。实际是 `flag_off / not_in_allowlist / no_pipeline_plan / invalid_pipeline_plan / missing_step_handler / incomplete_pipeline / missing_terminal_steps / v2_eligible`（dispatch.py:71/82/90/104/119/134/149/157） | 全采纳 |
| **P1-5** Normalizer→pipeline_plan 模板合同太薄 | ✅ 属实。但 NL worktree 上 `pipeline.py` 678 行 + `ir_generator.py` 251 行 + `models.py` 399 行已实现完整链路，**改成"抽取实现合同"而非"先写合同"** | 改造采纳 |
| **P1-7** run_purpose 过滤提前到 dryrun PR | ✅ 已在 NL worktree 实现（**超额覆盖**：15 处 `skill_runs_view → production_skill_runs_view` 切换横跨 chat/audit/artifact/scheduled task/router/lifecycle）| 全采纳，无需新增 |
| **建议修订顺序"先 PR0 → Gate 0 → 合同 → normalizer → UI"** | ❌ 不盲从。NL worktree 已完成 PR1+PR2+PR3（17 backend 模块 + 7 endpoints + 9 frontend 文件 + 33 测试通过），从零起步是把已完成资产当废纸 | **不采纳**——改用 merge integration 顺序 |

### 1.2 当前真实资产清单（NL worktree 实测）

| 层 | 文件 / 实现 | 状态 |
|---|---|---|
| **DDL** | `database_pg.py` 已写：`skills.publish_restricted` + `skill_versions` 8 字段 + `review_runs.run_purpose` + `general_runs.run_purpose` + 4 新表（`nl_authoring_events / mapping_gaps / alerts` + `skill_publish_approval_tokens`）+ 4 视图（`visible_skill_versions` / `production_skill_runs_view` / 3 个 `v_nl_authoring_*` 监控视图）| 代码已写 / 未 commit |
| **Backend 核心模块** | `services/skill_normalizer/` 17 个 .py（pipeline / ir_generator / intent_parse / validator / preview_renderer / publish_gate / publish_readiness / dryrun_service / source_binder / restriction / alerting / ops_scan / metrics / hash / fixtures_registry / models / __init__）| 完整实现 / 未 commit |
| **API endpoints** | `api/v1/skill_normalizer.py` 7 endpoints：`POST /preview` `/revise` `/publish` `/dryrun` `/dryrun-approve` + `GET /fixtures` + `POST /alerts/{id}/resolve` | 完整 / 未 commit |
| **Worker 后台** | `worker.py` 加 `_nl_authoring_ops_loop()`（默认 ≥300s 周期）+ 启动一次 `_run_nl_authoring_ops_scan_once()` | 完整 / 未 commit |
| **Frontend 工作流** | `(admin)/skills/nl-author/` 9 文件 1838 行（page.tsx 556 + 7 panels：NLInputPanel / SourceBinder / ReviewTypeSelector / PreviewPanel / WarningsPanel / RevisionPanel / DryRunPanel + types.ts）| 完整 / **untracked** |
| **Frontend API client** | `frontend/src/lib/api/skill_normalizer.ts`（6 个 NL client 函数：preview / revise / dryrun / dryrun-approve / publish / list-fixtures）| 完整 / **untracked** |
| **入口挂载** | `skill-studio/page.tsx` STUDIO_SHORTCUTS 加 `"NL 临床方法" → "/skills/nl-author"` | 完整 / 未 commit |
| **观测视图过滤** | 15 处 `skill_runs_view → production_skill_runs_view`（router / chat / audit / artifact / scheduled / lifecycle / general_task / session）| 完整 / 未 commit |
| **配置项** | `core/config.py` 加 `nl_authoring_alert_scan_interval_seconds` / `nl_authoring_alert_renotify_after_hours` | 完整 / 未 commit |
| **测试包** | NL worktree 自陈 33 个 test PASS（含 `test_skill_normalizer_api / _publish_restriction_api / _alerting / _restriction / _ops_scan / publish_restricted_orthogonal_to_status / publish_gate / lifecycle_service` + integration `test_alert_resolve_to_rollback / test_nl_authored_skill_publish`）| 已通过 / 未 commit |
| **Gate 0 smoke 脚本** | `scripts/gate0_nl_authoring_smoke.py`（已通过 4 条签收）| 已存在 / **modified vs baseline** |

### 1.3 风险点（v2 修订）

1. **零保险**：742 行 modified + 36 untracked + `origin/feat/nl-authoring-v1` 远端分支不存在 → 任何 stash / clean / 误删都会丢
2. **落后 main 141 commit**：V2 takeover + 后续提交，包括 worker.py atomic 改造 / dispatch.py 6-gate / database_pg.py 已落 V2 字段
3. **🔴 隐性 V1 fallback（v2 新增）**：NL dryrun 通过 `dryrun_service.py:219` 直接调 `run_engine_workflow`，绕过 worker.py V2 dispatch，永远跑 V1。**这意味着 NL authoring 自陈"33 测试通过 + dryrun 真跑成功"实际只证明了 V1 链路可用，没有证明 V2 链路可用——pipeline_plan 缺陷会被 V1 成功掩盖**。这是 Phase 4 的核心 P0
4. **existing DB migration 缺位**（v2 新增）：dev / staging / 生产 DB 上线时需要 idempotent ALTER + 锁风险评估 + 回滚口径，仅靠 fresh DB 测试不够

---

## 2. 总体策略（v2 修订）

**这是一份 merge integration plan，不是从零开发计划。** 但合并要按 4 个验收边界拆分 PR，避免 17 backend 模块 + 9 frontend 文件 + worker/schema/router 冲突挤进单 PR。

### 2.1 PR 拆分边界（采纳 Codex P1-5）

| PR | 范围 | 依赖 | 行数估算 |
|---|---|---|---|
| **PR-A：Schema + Views** | DDL（8 字段 + 4 表 + 4 视图）+ idempotent ALTER + DDL guard test + 22 处 `skill_runs_view → production_skill_runs_view` 切换（v3 修正：22 不是 15）| 无 | ~350 行 backend + 测试 |
| **PR-B：Backend Normalizer + dryrun + publish gate** | `services/skill_normalizer/` 17 模块 + 7 endpoints + `skill_service.publish_version` 改造 | PR-A | ~3000 行 backend |
| **PR-C：V2 dryrun runtime 集成（含 P0 修复）** | dryrun_service 改异步 / worker `_authoring_dryrun` 标识 / settings override + 三段安全断言 / Gate 0 ⑤ 验证 / append_review_run_event v2_dispatch 落事件 | PR-B | ~250 行 backend |
| **PR-D：Frontend nl-author + 产品 UI 决策** | 9 frontend 文件 + lib/api 模块 + skill-studio shortcut + D1-B 文案 + DryRunPanel 改异步 polling | PR-C | ~1900 行 frontend |

每个 PR 独立可跑测试 + 验收。

#### PR 拆分操作法（v3 新增，针对 P1-3）

Phase 0 是单 commit 完整快照。Phase 1 rebase 后用以下流程分 PR：

```bash
# Phase 1 rebase 完成后，HEAD 是合并到 V2 takeover 后 main 的整合 commit
# 假设这个 commit 是 abc1234

cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring
INTEGRATION=$(git rev-parse HEAD)

# 创建 4 个 PR 分支，每个从 origin/main 起
for branch in pr-a-schema pr-b-normalizer pr-c-v2-dryrun pr-d-frontend; do
  git branch -f "feat/nl-authoring-$branch" origin/main
done

# PR-A：只挑 schema + view 切换文件
git checkout feat/nl-authoring-pr-a-schema
git checkout $INTEGRATION -- \
  backend/app/core/database_pg.py \
  backend/app/services/audit_service.py \
  backend/app/services/general_task_service.py \
  backend/app/services/run_artifact_service.py \
  backend/app/services/scheduled_task_service.py \
  backend/app/services/session_artifact_service.py \
  backend/app/services/skill_lifecycle_service.py \
  backend/app/services/skill_run_router_service.py \
  backend/app/api/v1/chat.py \
  tasks/nl-authoring-existing-db-migration-runbook-2026-04-28.md
# 注：list_skill_runs / view 切换可能跨 PR-A/PR-B；PR-A 只覆盖 schema + 默认过滤；router 内部业务逻辑入 PR-B
git commit -m "feat(nl-authoring): schema + production_skill_runs_view 切换（PR-A）"

# PR-B：从 PR-A 起，加 normalizer + skill_service + api endpoint
git checkout feat/nl-authoring-pr-b-normalizer
git merge feat/nl-authoring-pr-a-schema --no-ff
git checkout $INTEGRATION -- \
  backend/app/services/skill_normalizer/ \
  backend/app/api/v1/skill_normalizer.py \
  backend/app/services/skill_service.py \
  backend/app/services/skill_version_resolver.py \
  backend/app/llm/prompts/skill_normalizer/ \
  backend/app/api/v1/skills.py \
  backend/app/schemas/skills.py \
  backend/app/main.py \
  backend/app/services/market_service.py \
  backend/app/api/v1/chart_studio.py \
  backend/app/graph/nodes/load_skill_version.py \
  backend/app/graph/nodes/parse_pdf.py \
  backend/app/core/config.py \
  scripts/gate0_nl_authoring_smoke.py \
  backend/tests/
git commit -m "feat(nl-authoring): normalizer + dryrun service + publish gate（PR-B）"

# PR-C：从 PR-B 起，**新写代码**（v4 修正：不是 cherry-pick from $INTEGRATION）
# PR-C 的所有改动都是 v3+v4 plan 设计的、NL worktree 上没有的新代码
git checkout feat/nl-authoring-pr-c-v2-dryrun
git merge feat/nl-authoring-pr-b-normalizer --no-ff
# 然后**手工编辑** 5 个文件（按 §7 / §17 / §19 设计）：
#   1. backend/app/services/skill_normalizer/dryrun_service.py
#      - 改 run_dryrun 为：sync def + commit-before-enqueue + asyncio.run 桥接
#      - 入口 reject manual draft（authoring_source != nl_clinical_method_authoring_v1）
#      - 立返回 {run_id, status:'queued'}
#   2. backend/app/worker.py
#      - run_review_workflow 加 _authoring_dryrun 入参
#      - _execute_review_workflow_sync 调 _resolve_authoring_dryrun_settings_override 三段断言
#      - dispatch reject 在 _authoring_dryrun=True 时 mark failed，不进 V1（P0-1 修复）
#      - append_review_run_event(event_type='v2_dispatch')
#   3. backend/app/services/review_service.py
#      - _enqueue_review_workflow_job 加 job_kwargs 参数透传
#   4. backend/app/skills_runtime/dispatch_reasons.py（新建）
#      - reason → 中文消息 dict
#   5. backend/app/skills_runtime/dispatch_reasons.json（生成产物，给 frontend 镜像用）
# 加 8 个 unit + 2 个 integration 测试（§17）
git add backend/app/services/skill_normalizer/dryrun_service.py \
        backend/app/worker.py \
        backend/app/services/review_service.py \
        backend/app/skills_runtime/dispatch_reasons.py \
        backend/app/skills_runtime/dispatch_reasons.json \
        backend/tests/unit/test_authoring_dryrun_safety.py \
        backend/tests/integration/test_authoring_dryrun_v2_route.py
git commit -m "feat(nl-authoring): V2 dryrun runtime 集成 + dispatch reject fail-fast + 安全断言（PR-C）"

# PR-D：从 PR-C 起，加 frontend
git checkout feat/nl-authoring-pr-d-frontend
git merge feat/nl-authoring-pr-c-v2-dryrun --no-ff
git checkout $INTEGRATION -- \
  frontend/src/app/\(admin\)/skills/nl-author/ \
  frontend/src/app/\(admin\)/skill-studio/page.tsx \
  frontend/src/lib/api/ \
  frontend/src/lib/dispatch_reasons.ts \
  frontend/package-lock.json
# 加 D1-B 文案改动（顶部 Alert 卡片）
git commit -m "feat(nl-authoring): frontend nl-author + D1-B 文案（PR-D）"

# push 4 个分支
for branch in pr-a-schema pr-b-normalizer pr-c-v2-dryrun pr-d-frontend; do
  git push -u origin "feat/nl-authoring-$branch"
done
```

**注意**：每个 PR 必须独立可 build / 可测试。PR-A 合并后 PR-B 才能开 review，依此类推。

### 2.2 Phase 顺序（每个 Phase 跨多个 PR）

按"先保命 → rebase → 修 schema → 修 dryrun → 跑契约 → UI → 验收"的顺序：

```
Phase 0  完整快照保全（commit -A + push）                   不可跳过 / 30 min
Phase 1  Rebase + 冲突解决（含 PR-A schema 单独验证）          1-2 day
Phase 2  Fresh-DB schema 正确性 (P0-1)                       1 day  → PR-A
Phase 2.5 Existing DB migration runbook (P1-2，v2 新增)       0.5 day → PR-A
Phase 3  Gate 0 五条签收（含 V2 路由核证 P1-4，v2 新增）          0.5 day → PR-B/PR-C
Phase 4  V2 dryrun runtime 集成（P0-1 修复，v2 新增 P0）         1-2 day → PR-C
Phase 5  UI 集成 + 产品决策（D1-B / D2-A）                    1-2 day → PR-D
Phase 6  验收 + signoff                                       0.5 day
```

总工作量估算：**7–10 工作日**（v1 估算 5-7 day 偏低，v2 加 Phase 2.5 + Phase 4 后修正；不含真实临床 LLM 评估周期）。

---

## 3. Phase 0：先保命（30 min，可立即开工，无需任何决策）

### 3.1 目标（v2 修订）
让 NL worktree **全部 dirty 路径（32M + 36??）一次性进入 origin 分支**，消除"零保险"状态。**保命阶段完整性优先于 commit 精细度**——任何遗漏都可能让后续 rebase 看到半个功能。

### 3.2 步骤（v2 修订：改用 git add -A）

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring

# 3.2.1 检查工作目录现状
git status --short | tee /tmp/nl-dirty-manifest.txt
wc -l /tmp/nl-dirty-manifest.txt    # 期望 ≥68（32M + 36??）
git diff --stat HEAD

# 3.2.2 完整快照保全（一次 commit；不要分类、不要漏）
git add -A
git diff --cached --stat   # 看 staged changes（add 后未 commit，status 仍会显示 staged 项）
# 期望：≥68 文件 staged，≥742 行新增

git commit -m "feat(nl-authoring): v1 完整实现快照（v2 plan §3 保命 commit）

- backend: services/skill_normalizer/ 17 模块 + api/v1/skill_normalizer.py 7 endpoints
- backend: skill_service.publish_version 改造 + 22 处 view 切换（v3 修正）+ worker ops_scan
- backend: services/skill_version_resolver.py + load_skill_version draft pin
- backend: llm/prompts/skill_normalizer/{intent_parse,ir_generate,preview_render}.md
- backend: database_pg.py +206 行 DDL（8 字段 + 4 表 + 4 视图）
- backend: tests/ 33 个 NL 测试
- frontend: (admin)/skills/nl-author/ 9 文件 + lib/api/skill_normalizer.ts
- scripts: gate0_nl_authoring_smoke.py 已通过（但见 v2 plan §1.1 P1-1：实测走 V1）
- tasks: implementation-status / findings-persistence-note / 已更新的 gate0/backlog/impl-sketch
- docker-compose: review-worker service 增项
- 详细自陈见 tasks/nl-authoring-implementation-status-2026-04-19.md"

# 3.2.3 push 到远端
git push -u origin feat/nl-authoring-v1
```

### 3.3 验收（v3 修订：分两步看 git status）
- 在 `git add -A` 之后、`git commit` 之前：`git diff --cached --stat` 必须显示 ≥68 个 staged 文件
- `git commit` 之后：`git status --short` 必须完全干净（无 M / 无 ??）
- `git log origin/feat/nl-authoring-v1` 显示新 commit
- `git diff --stat HEAD~1` 显示 ≥68 个文件、≥742 行新增
- GitHub UI 能看到分支
- 关键资产清单核对（防 P0-2 漏文件）：
  ```bash
  for f in \
    backend/app/services/skill_normalizer/__init__.py \
    backend/app/services/skill_normalizer/pipeline.py \
    backend/app/services/skill_normalizer/dryrun_service.py \
    backend/app/services/skill_normalizer/publish_readiness.py \
    backend/app/services/skill_normalizer/publish_gate.py \
    backend/app/services/skill_normalizer/restriction.py \
    backend/app/services/skill_normalizer/alerting.py \
    backend/app/services/skill_normalizer/ops_scan.py \
    backend/app/services/skill_normalizer/metrics.py \
    backend/app/services/skill_normalizer/hash.py \
    backend/app/services/skill_normalizer/fixtures_registry.py \
    backend/app/services/skill_normalizer/source_binder.py \
    backend/app/services/skill_normalizer/validator.py \
    backend/app/services/skill_normalizer/preview_renderer.py \
    backend/app/services/skill_normalizer/ir_generator.py \
    backend/app/services/skill_normalizer/intent_parse.py \
    backend/app/services/skill_normalizer/models.py \
    backend/app/services/skill_version_resolver.py \
    backend/app/api/v1/skill_normalizer.py \
    backend/app/llm/prompts/skill_normalizer/intent_parse.md \
    backend/app/llm/prompts/skill_normalizer/ir_generate.md \
    backend/app/llm/prompts/skill_normalizer/preview_render.md \
    frontend/src/app/\(admin\)/skills/nl-author/page.tsx \
    frontend/src/app/\(admin\)/skills/nl-author/types.ts \
    frontend/src/app/\(admin\)/skills/nl-author/components/NLInputPanel.tsx \
    frontend/src/app/\(admin\)/skills/nl-author/components/SourceBinder.tsx \
    frontend/src/app/\(admin\)/skills/nl-author/components/PreviewPanel.tsx \
    frontend/src/app/\(admin\)/skills/nl-author/components/WarningsPanel.tsx \
    frontend/src/app/\(admin\)/skills/nl-author/components/RevisionPanel.tsx \
    frontend/src/app/\(admin\)/skills/nl-author/components/ReviewTypeSelector.tsx \
    frontend/src/app/\(admin\)/skills/nl-author/components/DryRunPanel.tsx \
    frontend/src/lib/api/skill_normalizer.ts \
    scripts/gate0_nl_authoring_smoke.py \
    tasks/nl-authoring-implementation-status-2026-04-19.md \
    tasks/nl-authoring-findings-persistence-note-2026-04-17.md
  do
    git ls-files --error-unmatch "$f" >/dev/null 2>&1 && echo "✓ $f" || echo "✗ MISSING $f"
  done
  ```
- 上面循环 0 个 ✗ MISSING

### 3.4 不做项
- 此 phase **不 rebase**、不解冲突、不 push 到 main
- 不动 `tasks/nl-authoring-v2-takeover-realignment-2026-04-28.md`（v2 plan 修复 P0 后再归档）

---

## 4. Phase 1：Rebase + 冲突解决（1–2 工作日）

### 4.1 冲突预判（基于已观察的 diff）

| 文件 | NL 改动 | main 端 V2 takeover 改动 | 冲突等级 | 合并策略 |
|---|---|---|---|---|
| `backend/app/worker.py` | +47 行（ops_scan loop / startup） | atomic blocked-path commit + V2 dispatch loop（L411-464）| 🔴 高 | NL 侧只加了独立 task，**手工合并**：保留 V2 takeover 的 `_execute_review_workflow_sync` 改造，把 NL 的 ops_scan 启动 / shutdown / loop 整段独立加入 |
| `backend/app/services/skill_service.py` | +112 行（`validate_nl_authored_publish` + `resolve_publish_readiness` 替换 sandbox gate + token 消费 + `FOR UPDATE` 行锁 + `list_skill_versions` 加 owner-aware 过滤）| 中等改动 | 🟡 中 | NL 改在 `publish_version` 内部，逻辑完整可保留；和 V2 takeover 的改动通常不在同一函数 |
| `backend/app/core/database_pg.py` | +206 行（DDL + 4 表 + 4 视图）| V2 takeover 已落 `qc_run.execution_path` / `review_runs.platform_context_json` / `findings.payload_json` / `case_structured_facts.{patient_facts_json,clinical_facts_json}` / `derived_views` 等 | 🟢 低 | 两边都是 expand-only，合并冲突按"两边的 Column 都保留"处理 |
| `backend/app/services/skill_run_router_service.py` | +16 行（`is_published=1` 过滤 + 4 处 view 切换） | V2 dispatch 接入 | 🟡 中 | 仔细 diff，确认 V2 dispatch 逻辑不被 view 切换破坏 |
| `backend/app/graph/nodes/load_skill_version.py` | +72 行（`_resolve_explicit_version_id` / `_find_explicit_version_for_run`） | V2 takeover 也改过 | 🟡 中 | NL 加的是新函数（不动既有逻辑），通常可干净合入 |

### 4.2 操作流程

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring
git fetch origin main

# 4.2.1 看预期冲突文件
git rebase --merge origin/main 2>&1 | tee /tmp/rebase-conflicts.log

# 4.2.2 逐文件解冲突（按 4.1 的合并策略）
# 对每个冲突文件：
#   1. 打开文件看 <<<<<<< / >>>>>>> 标记
#   2. 用 4.1 的策略合并
#   3. 跑相关单测验证：
#      cd backend && PYTHONPATH=. .venv/bin/python -m unittest backend.tests.unit.test_skill_normalizer_publish_gate -v
#   4. git add <file>
# git rebase --continue

# 4.2.3 全量回归测试（rebase 后跑一次）
cd backend
PYTHONPYCACHEPREFIX=/tmp/pycache .venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v 2>&1 | tee /tmp/rebase-test-result.log

# 4.2.4 verify V2 acceptance 不退化（v3 修订：用绝对路径，避免 cd 累加）
# --file-id 是必填参数（参考 backend/scripts/run_v2_fixture_ab_acceptance.py:808）
# 默认 fixture file_id 是 2c8fba38-9500-48d5-a366-0410b0340709（V2 takeover 已锁定）
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring/backend \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring/backend/.venv/bin/python \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring/backend/scripts/run_v2_fixture_ab_acceptance.py \
    --file-id 2c8fba38-9500-48d5-a366-0410b0340709 \
    --repeat 3
# 期望：3/3 ACCEPTANCE PASSED

# 4.2.5 inventory skill_runs_view 真实命中（v3 新增 P1-6 应答）
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring
rg -n 'skill_runs_view\b' backend/ frontend/ | grep -v "production_skill_runs_view" \
  > /tmp/skill_runs_view_inventory.txt
wc -l /tmp/skill_runs_view_inventory.txt
# 期望 ≥22 处（main + NL worktree merge 后）
# 必须每处都核对：是否需要切到 production_skill_runs_view（PR-A 范围）
```

### 4.3 验收
- `git log origin/main..HEAD` 全部是 NL 相关 commit
- backend 全测试通过
- V2 acceptance `--repeat 3` 仍 3/3 PASSED
- frontend build 通过：`cd frontend && npm run build`

### 4.4 失败回滚
- `git rebase --abort` 回到 Phase 0 状态
- 重新评估冲突策略，可能需要把 NL 分支拆分为多 PR 顺次合入而非一次 rebase

---

## 5. Phase 2：Fresh-DB Schema Correctness（1 工作日，对应 Codex P0-1）

### 5.1 目标
确保 `database_pg.py` 的代码定义和 fresh PG 跑 `init_pg_tables()` 后实际产生的 schema **完全一致**，杜绝"本地脏 DB 跑得通、CI/新机器不通"。

### 5.2 步骤

#### 5.2.1 用临时 PG 库做 fresh-schema 验证

```bash
# 起干净库（v2 修订：显式 createdb，POSTGRES_DB 只在容器首次启动 init 时生效；用 createdb 双保险）
docker run --rm -d --name pg-fresh -p 5440:5432 \
  -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=fresh_check postgres:16
sleep 3
docker exec pg-fresh psql -U postgres -c "CREATE DATABASE fresh_check;" 2>/dev/null || true

# 跑 init
PG_DSN=postgresql://postgres:postgres@127.0.0.1:5440/fresh_check \
  PYTHONPATH=backend backend/.venv/bin/python -c \
  "from app.core.database_pg import init_pg_tables; init_pg_tables()"

# 核证
psql postgresql://postgres:postgres@127.0.0.1:5440/fresh_check -c "
  SELECT column_name FROM information_schema.columns
   WHERE table_name='skill_versions'
     AND column_name IN
     ('authoring_source','source_type','method_source_doc_id',
      'source_doc_ids_json','method_version','method_compile_hash',
      'last_dryrun_run_id','dryrun_approved_at')
   ORDER BY column_name;"

psql postgresql://postgres:postgres@127.0.0.1:5440/fresh_check -c "
  SELECT column_name FROM information_schema.columns
   WHERE table_name='review_runs' AND column_name='run_purpose';
  SELECT column_name FROM information_schema.columns
   WHERE table_name='general_runs' AND column_name='run_purpose';
  SELECT column_name FROM information_schema.columns
   WHERE table_name='skills' AND column_name='publish_restricted';"

psql postgresql://postgres:postgres@127.0.0.1:5440/fresh_check -c "
  SELECT viewname FROM pg_views
   WHERE schemaname='public'
     AND viewname IN
     ('production_skill_runs_view','visible_skill_versions',
      'v_nl_authoring_quality','v_nl_authoring_mapping_gaps',
      'v_nl_authoring_evidence_link_monitor');"

psql postgresql://postgres:postgres@127.0.0.1:5440/fresh_check -c "
  SELECT tablename FROM pg_tables
   WHERE schemaname='public'
     AND tablename IN
     ('nl_authoring_events','nl_authoring_mapping_gaps',
      'nl_authoring_alerts','skill_publish_approval_tokens');"

docker rm -f pg-fresh
```

#### 5.2.2 加 fresh-schema guard test
新文件 `backend/tests/unit/test_nl_authoring_ddl_freshness.py`：

```python
def test_fresh_db_has_all_nl_authoring_columns():
    """In a clean DB initialized via init_pg_tables(),
    all NL authoring DDL must be present (no manual ALTER required)."""
    EXPECTED = {
        "skill_versions": {"authoring_source", "source_type", "method_source_doc_id",
                           "source_doc_ids_json", "method_version", "method_compile_hash",
                           "last_dryrun_run_id", "dryrun_approved_at"},
        "review_runs": {"run_purpose"},
        "general_runs": {"run_purpose"},
        "skills": {"publish_restricted"},
    }
    EXPECTED_TABLES = {"nl_authoring_events", "nl_authoring_mapping_gaps",
                       "nl_authoring_alerts", "skill_publish_approval_tokens"}
    EXPECTED_VIEWS = {"production_skill_runs_view", "visible_skill_versions",
                      "v_nl_authoring_quality", "v_nl_authoring_mapping_gaps",
                      "v_nl_authoring_evidence_link_monitor"}
    # ... 通过 information_schema / pg_views / pg_tables 验证
```

### 5.3 验收
- 临时 fresh DB 上所有 NL 列 / 表 / 视图齐全
- `test_nl_authoring_ddl_freshness.py` 通过
- 主线已有的 V2 takeover DDL（qc_run.execution_path 等）也仍然存在（rebase 没破）

### 5.4 不做项
- 此 phase 只验证 fresh DB 初始化路径
- 不动**生产**数据库（生产 DB 见 §5.5 Phase 2.5）

---

## 5.5 Phase 2.5：Existing DB Migration Runbook（0.5 工作日，对应 Codex P1-2，v2 新增）

### 5.5.1 目标
fresh DB 测试只证明"新装环境能跑"，但 dev / staging / 生产 DB 已经在跑、有数据，需要 idempotent migration + 回滚口径。

### 5.5.2 NL authoring 引入的 DDL 变更分级

| 变更类型 | 例子 | 锁等级 | 注意点 |
|---|---|---|---|
| ADD COLUMN nullable | `skill_versions.method_compile_hash` 等 7 字段 | ACCESS EXCLUSIVE 瞬时 | 大表上仍可能短暂阻塞 |
| ADD COLUMN with default | `skill_versions.authoring_source DEFAULT 'manual'` / `skills.publish_restricted DEFAULT false` / `review_runs.run_purpose DEFAULT 'production_review'` / `general_runs.run_purpose DEFAULT 'production_review'` | PostgreSQL 11+ 是 metadata-only（瞬时）| 不会触发 rewrite |
| CREATE TABLE | `nl_authoring_events` / `_mapping_gaps` / `_alerts` / `skill_publish_approval_tokens` | 新建无锁 | — |
| CREATE OR REPLACE VIEW | `production_skill_runs_view` / `visible_skill_versions` / 3 个 `v_nl_authoring_*` | ACCESS EXCLUSIVE 瞬时 | 依赖底层表存在 |
| CREATE INDEX | 各表的 idx_* | 默认 SHARE 锁阻塞写 | **建议用 CONCURRENTLY** |

### 5.5.3 Migration runbook（写入 `tasks/nl-authoring-existing-db-migration-runbook-2026-04-28.md`）

为每个目标环境提供一份 idempotent ALTER 脚本：

```sql
-- nl_authoring_v1_migration.sql（idempotent）
BEGIN;

ALTER TABLE skills
  ADD COLUMN IF NOT EXISTS publish_restricted BOOLEAN NOT NULL DEFAULT false;

ALTER TABLE skill_versions
  ADD COLUMN IF NOT EXISTS authoring_source VARCHAR NOT NULL DEFAULT 'manual',
  ADD COLUMN IF NOT EXISTS source_type VARCHAR,
  ADD COLUMN IF NOT EXISTS method_source_doc_id VARCHAR,
  ADD COLUMN IF NOT EXISTS source_doc_ids_json TEXT,
  ADD COLUMN IF NOT EXISTS method_version VARCHAR,
  ADD COLUMN IF NOT EXISTS method_compile_hash VARCHAR,
  ADD COLUMN IF NOT EXISTS last_dryrun_run_id VARCHAR,
  ADD COLUMN IF NOT EXISTS dryrun_approved_at TIMESTAMP;

ALTER TABLE review_runs
  ADD COLUMN IF NOT EXISTS run_purpose VARCHAR NOT NULL DEFAULT 'production_review';

ALTER TABLE general_runs
  ADD COLUMN IF NOT EXISTS run_purpose VARCHAR NOT NULL DEFAULT 'production_review';

CREATE TABLE IF NOT EXISTS nl_authoring_events (...);
CREATE TABLE IF NOT EXISTS nl_authoring_mapping_gaps (...);
CREATE TABLE IF NOT EXISTS nl_authoring_alerts (...);
CREATE TABLE IF NOT EXISTS skill_publish_approval_tokens (...);

COMMIT;

-- 索引单独事务，CONCURRENTLY 不能在事务内
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_nl_authoring_events_type_created
  ON nl_authoring_events(event_type, created_at);
-- ... 其他索引

-- 视图最后建（依赖 column / table）
CREATE OR REPLACE VIEW production_skill_runs_view AS ...;
CREATE OR REPLACE VIEW visible_skill_versions AS ...;
CREATE OR REPLACE VIEW v_nl_authoring_quality AS ...;
CREATE OR REPLACE VIEW v_nl_authoring_mapping_gaps AS ...;
CREATE OR REPLACE VIEW v_nl_authoring_evidence_link_monitor AS ...;
```

### 5.5.4 部署顺序与回滚

| 步骤 | 动作 | 回滚 |
|---|---|---|
| 1. dev DB | 跑 migration → 跑全测试 → 跑 NL 工作流烟测 | `DROP TABLE / DROP VIEW / ALTER TABLE DROP COLUMN`（dev 可清） |
| 2. staging DB | 同上 + 真实 fixture 跑 dryrun + publish 全链 | 同上 |
| 3. prod DB（合并 PR-A 后 24h 观察）| 跑 migration | **不回滚 column**（NOT NULL DEFAULT 已写入数据）；只 DROP VIEW 是安全的 |

### 5.5.5 锁风险

- 主体 ALTER TABLE 都是 metadata-only（PG 11+），毫秒级
- CREATE INDEX 用 CONCURRENTLY 避免阻塞写
- 视图 CREATE OR REPLACE 在长事务上会等读锁释放——**生产环境部署前清空读 query**

### 5.5.6 验收
- migration runbook 文档落地：`tasks/nl-authoring-existing-db-migration-runbook-2026-04-28.md`
- 文档里的 SQL **不能停留在 `...` 占位**（v3 应答 P2-2）：进 PR-A 前必须包含完整可执行 SQL，含每个 CREATE TABLE 字段定义 / Index / View 子查询完整体
- dev DB 上跑通且 idempotent（重复跑不报错）
- staging DB 上跑通且 NL 工作流烟测全过

---

## 6. Phase 3：Gate 0 **原四条**签收 重跑（0.5 工作日，对应 Codex P0-2；v5 修订 P1-5）

> v5 重要修正：本 phase **只跑原四条**。第五条（V2 路由核证）依赖 Phase 4 的 V2 dryrun runtime 集成，移到 Phase 4.5 跑。

### 6.1 目标（v5 修订）
按 `tasks/nl-authoring-gate0-runtime-contract-smoke-2026-04-18.md` §2 的**原四条**重跑 Gate 0。第五项 V2 路由核证不在本 phase 范围——必须在 Phase 4 完成 V2 dryrun runtime 集成后再跑（见 §6.5 / Phase 4.5）。

### 6.2 重跑步骤（v5 修订：原四条 + 状态机一致）

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring

# 准备临时 DB（v2 修订：显式 createdb，PG 不会因 DSN 自动建库）
docker-compose up -d postgres redis
docker-compose exec -T postgres psql -U postgres -c \
  "CREATE DATABASE pharmacy_review_gate0;" 2>/dev/null || true

PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_gate0 \
  PYTHONPATH=backend backend/.venv/bin/python scripts/gate0_nl_authoring_smoke.py --apply

# 期望输出：[RESULT] all signed-off items passed. G0-T2 ✓
# Phase 3 只跑原 4 条（v5: P1-5 修订）：
#   ① review_runs 表可落 is_published=0 version 对应的 run，run_purpose='authoring_dryrun' + status in {'success','partial_failed'}（v5: P1-6 修——原 'completed' 与 §19 状态机不一致）
#   ② resolve_publish_readiness() 对 NL-authored draft / manual draft 无 sandbox / manual draft + 通过 sandbox 三种情况返回符合期望
#   ③ production 视图过滤：production_review_runs_smoke 不含 authoring_dryrun
#   ④ run_purpose 在 review_runs 上有显式 'authoring_dryrun' / 'production_review' 两种值
# 注：第五项 V2 路由核证在 Phase 4 完成后跑（§6.5 / Phase 4.5）

# Teardown
PG_DSN=... PYTHONPATH=backend backend/.venv/bin/python scripts/gate0_nl_authoring_smoke.py --teardown
```

### 6.3 签收 ⑤ 实现细节（v3 修订：表名 review_run_events，Phase 4.5 才跑）

> ⚠️ Phase 顺序更正：签收 ⑤ 依赖 Phase 4 的 V2 dryrun runtime 集成，**不能在 Phase 3 跑**。Phase 3 只跑原四条；签收 ⑤ 移到 Phase 4 完成后的 Phase 4.5。

`scripts/gate0_nl_authoring_smoke.py` 在 Phase 4 之后追加：

```python
def _signoff_5_v2_route_actually_taken(...):
    """V2 路由必须真生效，不能靠 V1 假装 OK。"""

    # 5a. NL dryrun 后 qc_run.execution_path 是 v2_declarative
    #     注：execution_path 由 worker 在 mark 阶段写（不是 v2_driver 写）
    qc = fetch_one(conn, """
        SELECT execution_path FROM qc_run
         WHERE review_run_id = %s
         ORDER BY created_at DESC LIMIT 1
    """, (run_id,))
    assert qc and qc["execution_path"] == "v2_declarative", \
        f"P0-1 regression: NL dryrun fell back to V1 (execution_path={qc!r})"

    # 5b. dispatch decision 信号
    #     v3 修正：当前 main 没有 skill_event 表，事件落在 review_run_events
    #     需要在 worker.py V2 dispatch 时调 append_review_run_event(...)
    ev = fetch_one(conn, """
        SELECT payload_json FROM review_run_events
         WHERE run_id = %s AND event_type = 'v2_dispatch'
         ORDER BY seq DESC LIMIT 1
    """, (run_id,))
    payload = loads_json(ev["payload_json"], {}) if ev else {}
    assert payload.get("reason") == "v2_eligible", \
        f"V2 dispatch decision unexpected: {payload!r}"

    # 5c. 对照：默认 process-level flag off 时，同 skill 在生产 review 路径必走 V1
    #     不是临时 override，是真实"无 _authoring_dryrun 标识"的对照
    run_id_prod = _trigger_production_review_for(draft_version_id_published, fixture)
    qc_prod = fetch_one(conn, "SELECT execution_path FROM qc_run WHERE review_run_id = %s", (run_id_prod,))
    assert qc_prod["execution_path"] == "v1", \
        "control: production review (no _authoring_dryrun) must walk V1 by default"

    # 5d. 故意残缺的 pipeline_plan 必须 fail-fast 而非 V1 cover-up
    bad_draft = _make_draft_with_missing_terminal_steps()
    run_id_bad = _trigger_dryrun_for(bad_draft.id, fixture)
    qc_bad = fetch_one(conn, """
        SELECT execution_path FROM qc_run WHERE review_run_id = %s
    """, (run_id_bad,))
    # 残缺 plan 应在 dispatch gate 4-6 被拒，dryrun 看到 fall back 到 V1（reason=missing_terminal_steps）
    # 这与 5c 不同：5c 是默认配置走 V1，5d 是 dispatch 真实拒绝
    ev_bad = fetch_one(conn, "SELECT payload_json FROM review_run_events WHERE run_id = %s AND event_type = 'v2_dispatch'", (run_id_bad,))
    bad_payload = loads_json(ev_bad["payload_json"], {})
    assert bad_payload.get("reason") in {"missing_terminal_steps", "invalid_pipeline_plan", "incomplete_pipeline"}, \
        f"残缺 plan 应被 dispatch 显式拒绝，得到 {bad_payload!r}"
```

### 6.4 验收（v2 修订）
- Gate 0 **五条**全 PASS
- 33 个相关 unit/integration 测试全 PASS
- 在 V2_RUNNER_ENABLED=false 默认状态下，签收 ⑤ 通过临时 env override 完成（不影响默认配置）

### 6.5 失败处理
- 若 ① 失败：dryrun 路径在 rebase 后挂掉，回到 Phase 1 检查 `load_skill_version` 与 V2 takeover 的合并
- 若 ② 失败：`publish_readiness` / `validate_nl_authored_publish` 函数被改坏
- 若 ③ 失败：15 处 `production_skill_runs_view` 切换被 rebase 漏合
- 若 ④ 失败：`run_purpose` 默认值 server_default 没生效
- **若 ⑤ 失败（最重要）**：进入 Phase 4 修 P0-1 隐性 V1 fallback——这就是本 plan 的核心修复

---

## 7. Phase 4：V2 dryrun runtime 集成（必修 P0，v3 重写，2–3 工作日）

### 7.1 问题（Codex P0-1 + P0-2 + P0-3 应答）

事实链（v3 实测）：
- `dispatch.py:67-72` flag off 直接 return `flag_off`，根本走不到 allowlist gate（line 78）。所以 v2 plan §7.4 设计的 "在 allowlist gate 加 nl_authored 旁路" 在 flag 默认关时永不触发——D2-A 自相矛盾
- `authoring_source` 是 `skill_versions` 列；published NL skill 仍带这个字段。单凭它做旁路条件，未来某环境打开 V2 全局 flag 会让生产 review 的 NL skill 绕过 allowlist——破坏 V2 takeover 的"默认非生产路径"安全边界
- `v2_driver.py:254-258` 显式 raise `V2 driver requires current_case_skill_run_id`；NL `dryrun_service.py` 当前**只插 review_runs，无 case_skill_run / qc_run 创建**（worker.py 是通过 `ensure_initial_case_skill_runs` 在 case_skill_run 层创建 qc_run 的）。抽 dispatch 不够，必须补 case_skill_run lifecycle

### 7.2 设计方案（v3 三选一）

#### 方案 A：dryrun 进 worker case_skill_run 入口（**v3 推荐**）
- `dryrun_service.run_dryrun()` 改为：
  1. 创建 review_run（`run_purpose='authoring_dryrun'`）+ review_cases
  2. **selected_skills_json pin 到 draft_version_id**
  3. enqueue 到 arq worker 队列（与生产同 worker，但 `run_purpose` 标识）
  4. 在 enqueue 时通过 settings override / job context 携带 `_authoring_dryrun=True` 标识
  5. worker `_execute_review_workflow_sync` 看到标识 → 临时构造 `Settings(v2_runner_enabled=True, ...)` 的 settings 副本调 `should_use_v2_runner`，**不动 process-level cfg**
  6. worker 自然跑 `ensure_initial_case_skill_runs` → 创建 qc_run → V2 dispatch → V2 driver → mark execution_path → mark terminal → aggregate
  7. dryrun_service polling `case_skill_run.status` 直到 terminal，返回 finding 给 frontend

**优点**：完全复用 worker case_skill_run lifecycle + atomic blocked path；不污染 process-level settings；published NL skill 在生产 review（无 `_authoring_dryrun` 标识）必走默认关 V2，安全边界严格
**缺点**：dryrun 变成异步——frontend `DryRunPanel` 要 polling，UX 改异步状态机

#### 方案 B：抽 dispatch + 抽 case_skill_run lifecycle（同步路径）
比 v2 方案 B 大很多——必须把 worker 的 per-skill 生命周期也抽出来：
1. 抽 `app/skills_runtime/skill_lifecycle.py:run_single_skill_with_lifecycle()` 包含：冻结 selected_skills → ensure_initial_case_skill_runs → _state_for_case_skill_run → mark running → settings-override-aware dispatch → mark execution_path → execute → mark terminal → aggregate
2. atomic blocked-path commit 必须复制一份给 dryrun（dryrun 用 simplified 版：blocked → mark blocked + commit；不需要 fresh-conn fallback 因为 dryrun 本来就同步）
3. dryrun_service 调 `run_single_skill_with_lifecycle()` + settings override 进入 V2

**优点**：dryrun 仍同步，UX 不变
**缺点**：抽 lifecycle 复杂度高于抽 dispatch，且要复制 atomic 逻辑——worker 改动面变大

#### 方案 C：弃用——维护两套 V2 入口风险大于收益

### 7.3 推荐方案 A 的实现细节（v4 修订）

#### 7.3.1 dryrun_service 改造（保持 sync def）

```python
# backend/app/services/skill_normalizer/dryrun_service.py（v4 重写）
import asyncio

def run_dryrun(
    *, draft_version_id, fixture_id, current_user_id, conn,
) -> NormalizeDryRunResult:
    """v4：改异步 dispatch；endpoint 立返回 queued + run_id，前端 polling 拿终态。"""

    # 1. 加载 draft & 安全前置（authoring_source 必须是 nl_clinical_method_authoring_v1）
    draft = _load_draft_for_dryrun(conn, draft_version_id)
    if str(draft.get("authoring_source") or "").strip() != "nl_clinical_method_authoring_v1":
        raise NormalizerError(
            "authoring dryrun 仅支持 NL-authored draft；manual draft 走 sandbox。"
        )
    if int(draft.get("is_published") or 0) == 1:
        raise NormalizerError("authoring dryrun 不支持 published 版本；请新建 draft。")

    # 2. 准备 fixture file
    fixture_path = _materialize_fixture_text_file(...)
    file_id = register_copied_file(...)

    # 3. 构造完整 selected_skill snapshot（v4: P0-3 修复）
    #    必填字段：skill_id / capability_type / sequence_no / attempt_no
    #    复用 _resolve_selected_skill_snapshots 再覆盖 version_id 为 draft
    base_snapshots = _resolve_selected_skill_snapshots(conn, [draft["skill_id"]])
    if not base_snapshots:
        raise NormalizerError("draft 对应的 skill_id 找不到；请检查权限或 skills 表。")
    snap = dict(base_snapshots[0])
    snap["skill_version_id"] = draft_version_id   # pin 到 draft
    snap["version_label"] = draft.get("version_label")
    # capability_type / sequence_no / review_type 等保留 base_snapshots 已填的值
    snap["sequence_no"] = 0
    snap["attempt_no"] = 1
    selected_skills = [snap]

    # 4. 创建 review_case + review_run + case_skill_run（注意：还没 commit）
    review_run_id = _create_authoring_dryrun_run(
        conn,
        draft=draft,
        file_id=file_id,
        run_purpose="authoring_dryrun",            # 安全断言 ②
        selected_skills_json=dumps_json(selected_skills),
        owner_user_id=current_user_id,
    )

    # 5. ★ commit 在 enqueue 前（v4: P0-2 修复）
    #    worker 用另一条 conn，必须看得到 review_runs row
    conn.commit()

    # 6. ★ 同步调用桥接到 async enqueue（v4: P0-4 修复）
    #    复用 review_service._enqueue_review_workflow_job 模式
    settings = get_settings()
    try:
        # job context 携带 _authoring_dryrun=True；worker 端 enrich 到 dispatch
        asyncio.run(
            _enqueue_review_workflow_job(
                settings.redis_url,
                review_run_id,
                job_kwargs={"_authoring_dryrun": True},   # ← worker job 入参
            )
        )
    except Exception as exc:
        # ★ enqueue 失败必须把 run mark failed，不能留永远 queued（v4: P0-2 / v5: P1-3 修签名）
        # _mark_review_run_failed 真签名：(run_id, error_text, *, error_stage, only_if_status=None)
        # 不接 conn——内部用 fresh conn 写 status，避免 caller conn 锁表
        _mark_review_run_failed(
            review_run_id,
            f"enqueue_failed: {exc}",
            error_stage="enqueue",
            only_if_status="queued",
        )
        raise NormalizerError(f"failed to enqueue authoring dryrun: {exc}")

    # 7. ★ 立返回 queued；前端用现有 /api/v1/skill-runs/{run_id} polling（v4: P1-1）
    record_dryrun_enqueued(...)
    return NormalizeDryRunResult(
        run_id=review_run_id,
        run_purpose="authoring_dryrun",
        status="queued",                  # frontend 拿到这个就开 polling
        findings_count=0,                 # v5: P1-4 修——dataclass int 不 nullable，未跑完用 0 + status='queued'
    )
```

注意：`_enqueue_review_workflow_job` 当前签名只接受 `(redis_url, run_id)`；要扩 `job_kwargs=...` 让 arq 把 kwargs 透传给 `run_review_workflow` worker function。这是 PR-C 的一个具体改动。

#### 7.3.2 worker 改造

```python
# backend/app/worker.py（v4: 加 _authoring_dryrun 入参 + dispatch 三段安全断言）
async def run_review_workflow(
    ctx, review_run_id, *, _authoring_dryrun: bool = False,
):
    # ... 现有 _execute_review_workflow_sync 调度 ...
    return _execute_review_workflow_sync(
        review_run_id,
        authoring_dryrun=_authoring_dryrun,
    )

def _execute_review_workflow_sync(
    rid: str, *, authoring_dryrun: bool = False
) -> dict[str, Any]:
    # ... 现有逻辑（拉 review_runs、claim、ensure_initial_case_skill_runs 等）...

    # 在 case_skill_run loop 里、调 should_use_v2_runner 之前
    settings_override = _resolve_authoring_dryrun_settings_override(
        conn,
        review_run=review_run_row,
        case_skill_run=row,
        authoring_dryrun_flag=authoring_dryrun,   # caller 自陈
    )
    # _resolve_authoring_dryrun_settings_override 内部三段安全断言：
    #   1. authoring_dryrun_flag 为 True
    #   2. review_run.run_purpose == 'authoring_dryrun'
    #   3. selected_skills_json 中的 skill_version_id 对应 skill_versions.is_published=0
    #   全过 → 返回 dataclasses.replace(get_settings(), v2_runner_enabled=True,
    #                                  v2_runner_skill_allowlist=(skill_id,))
    #   任一失败 → 返回 None（按默认 process-level cfg 跑）

    decision = should_use_v2_runner(
        skill_id=...,
        capability_type=...,
        skill_version=skill_version_row,
        settings=settings_override,    # dispatch.py:65 已支持
    )
    append_review_run_event(
        conn,
        rid,
        event_type='v2_dispatch',
        status='running',                  # v5: P1-2 修—— status 必填
        payload={'reason': decision.reason, 'use_v2': decision.use_v2},
    )
    # v5 注意：dispatch reject 时 decision.execution_path 是 'v1'（dispatch.py:70 等）
    # authoring dryrun 的 reject 处理在 §7.4.1 显式 override 写 'v2_declarative'
    mark_case_skill_run_execution_path(conn, case_skill_run_id, decision.execution_path)
    conn.commit()
```

### 7.4 D2-A' 替代 v2 的 D2-A（取消 dispatch 改动 + worker dispatch reject 不进 V1）

**v2 设计**（dispatch.py 加 `nl_authored` 旁路）：取消——v3 已说明不可行。

**v3 设计 D2-A'**：
- `V2_RUNNER_ENABLED` 仍默认 false
- 不动 dispatch.py（保持 6-gate 不变量）
- 不动 settings 全局
- NL dryrun 通过 worker job context 的 `_authoring_dryrun=True` 标识 + settings override 进 V2
- 安全边界依赖三个上下文断言（worker.py 强制）：
  1. `_authoring_dryrun=True` 必须由 dryrun_service 显式传
  2. `review_runs.run_purpose='authoring_dryrun'`
  3. `selected_skills_json` 中的 skill_version_id 对应 `is_published=0` 的 draft

任一不满足，settings override 不应用。

#### 7.4.1 v4 关键补充：authoring dryrun 模式 dispatch reject 必须 fail-fast，不进 V1（P0-1）

**当前 worker 行为（worker.py L408-411 实测）**：
```python
if decision.use_v2:
    final_state = execute_v2_declarative(conn, skill_state, decision=decision)
else:
    final_state = run_engine_workflow(engine_profile, conn, skill_state, ...)
```

任何 `decision.use_v2=False`（含 `flag_off / not_in_allowlist / no_pipeline_plan / invalid_pipeline_plan / missing_step_handler / incomplete_pipeline / missing_terminal_steps`）都进 V1。

对生产 review 这是正确 fallback；但对 authoring dryrun 这是**致命的 V1 cover-up**——pipeline_plan 缺陷会被 V1 假装通过。

**v5 worker 改造伪代码（精确顺序）**：
```python
# 在 worker.py L408 之前的 dispatch 段后插入分支判断
# 顺序至关重要：先 override execution_path，再 mark，再 append event，再 mark terminal

if authoring_dryrun and not decision.use_v2:
    # ────────── authoring dryrun 模式 + dispatch 拒绝 → fail-fast ──────────
    # 步骤 1：覆盖 decision.execution_path 写入（v5: P1-1 修）
    #         dispatch.py 在 reject 时返回 EXECUTION_PATH_V1='v1'，但 dryrun 场景
    #         需要标记为 'v2_declarative' 让审计 / §17 测试看到"V2 拒绝过"
    mark_case_skill_run_execution_path(conn, case_skill_run_id, "v2_declarative")

    # 步骤 2：append 失败事件（v5: P1-2 修—— status 必填）
    append_review_run_event(
        conn,
        rid,
        event_type='v2_dispatch_rejected_in_dryrun',
        status='failed',
        label=f"V2 dispatch reject: {decision.reason}",
        detail=f"skill_id={skill_id} reason={decision.reason}",
        payload={'reason': decision.reason, 'skill_id': skill_id},
    )

    # 步骤 3：mark case_skill_run terminal failed（不进 V2 driver / 不进 V1 fallback）
    case_error_text = f"v2_dispatch_rejected: {decision.reason}"
    case_status = "failed"
    final_state = {
        "status": "failed",
        "execution_path": "v2_declarative",   # 标记 V2 拒绝
        "blocked_reason": decision.reason,
    }
    # 步骤 4：commit 后继续 case_skill_run 终态聚合（aggregate review_runs.status）

elif decision.use_v2:
    # ────────── 正常 V2 路径（不变）──────────
    final_state = execute_v2_declarative(conn, skill_state, decision=decision)
    workflow_status = str(final_state.get("status") or "failed")
    case_status = "succeeded" if workflow_status == "success" else "failed"
    # ... 现有 atomic blocked path 逻辑保持

else:
    # ────────── 生产 review fallback V1（不变）──────────
    # authoring_dryrun=False 时 dispatch reject 仍 V1，保持 V2 takeover 行为
    final_state = run_engine_workflow(engine_profile, conn, skill_state, ...)
    workflow_status = str(final_state.get("status") or "failed")
    case_status = "succeeded" if workflow_status == "success" else "failed"
```

**关键不变量**：
- `authoring_dryrun=True` + `decision.use_v2=True` → 步骤 1 写 'v2_declarative'，进 V2 driver 跑
- `authoring_dryrun=True` + `decision.use_v2=False` → 步骤 1 显式 override 写 'v2_declarative'，**不进 V2 driver / 不进 V1 fallback**
- `authoring_dryrun=False` + `decision.use_v2=True` → 步骤 1 写 'v2_declarative'，进 V2 driver
- `authoring_dryrun=False` + `decision.use_v2=False` → 步骤 1 写 'v1'，进 V1 fallback（V2 takeover 行为不变）

**关键不变量**：
- `authoring_dryrun=False`（生产 review）+ `decision.use_v2=False` → 仍 V1 fallback（保持 V2 takeover 行为）
- `authoring_dryrun=True` + `decision.use_v2=True` → V2 driver 跑（正常 dryrun）
- `authoring_dryrun=True` + `decision.use_v2=False` → mark failed + reason 记录，**绝不进 V1**

§17 必须有专门 case 覆盖第三种情况（残缺 pipeline_plan + dryrun → mark failed，不是 V1 success）。

### 7.5 验收
- Gate 0 五条全 PASS（含 §17 安全断言）
- 跑 V2 acceptance `--file-id 2c8fba38-9500-48d5-a366-0410b0340709 --repeat 3` 不退化
- worker.py 改动后所有 unit test 通过
- 跑 NL 33 测试包通过（部分测试需要适配异步 polling）
- 残缺 pipeline_plan 草稿 → dryrun fail-fast（dispatch 报 `missing_terminal_steps` 等真实 reason，不是 V1 假装通过）
- §17 三个安全断言测试通过

### 7.6 P1-2 reason taxonomy 修正

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring
grep -rn "compiled_pipeline_invalid\|step_handler_missing\|hydration_gap\|no_terminal_step" backend/ frontend/
```

如有命中：改成 `invalid_pipeline_plan / missing_step_handler / incomplete_pipeline / missing_terminal_steps`。

**P1-5 修正**（v3）：reason → 中文提示映射不能用 Python 文件给 frontend——Next.js 不能 import Python。改用：

- 后端：`backend/app/skills_runtime/dispatch_reasons.py`（Python 端常量 + 中文映射 dict）
- 生成产物：`backend/app/skills_runtime/dispatch_reasons.json`（运行时 / 构建时 dump）
- 前端：`frontend/src/lib/dispatch_reasons.ts`（手写镜像 + 同步测试）
- 同步测试 `tests/unit/test_dispatch_reasons_ts_sync.py` 读 JSON + parse TS 文件，断言 keys 集合相同

### 7.7 P1-5 模板合同

从已实现的 `pipeline.py` / `ir_generator.py` / `models.py` 反向写：
- 每类 v1 支持 review_type 对应的 pipeline template 形态
- `pipeline_plan.steps` 必填字段
- fail-closed 场景（mapping coverage / numeric threshold / iterate required）
- 编译产物如何让 dispatch 6-gate 全部通过

**输出**：新文件 `tasks/nl-authoring-pipeline-template-contract-2026-04-28.md`

---

## 8. Phase 5：UI 集成 + 产品决策（1–2 工作日，**用户最关心的部分**）

### 8.1 当前 UI 现状（合并前）

主线 `main` 上的 skill 创建路径已有：

| 入口 | 路径 | 性质 | 已实现 |
|---|---|---|---|
| AI 对话创建 | `(admin)/skill-studio/ai-create/page.tsx`（1103 行）| 对话式 AI 生成 skill | ✅ |
| 流程编辑器 | `(admin)/skill-studio/flow` | 可视化 pipeline 编辑 | ✅ |
| 病历工作台 | `(admin)/skill-studio/chart` | chart_qc 平台化编辑 | ✅ |
| Skill 列表 | `(admin)/skills/page.tsx` | 浏览 / 编辑现有 skill | ✅ |
| Skill 仓库导入 | `SkillRepoImportPanel.tsx` | 从外部仓库导入 skill | ✅ |

合并后会新增：

| 入口 | 路径 | 性质 |
|---|---|---|
| **NL 临床方法** | `(admin)/skills/nl-author/page.tsx`（556 行 + 7 panels） | NL → IR 编译 + dryrun + 审批发布 |

### 8.2 产品决策点（必须先拍板）

**决策 D1**：`ai-create` 和 `nl-author` 的产品定位差异化

| 选项 | 含义 | 推荐度 |
|---|---|---|
| **D1-A** 两条入口并列，作者自选 | 现状（NL worktree 已加 shortcut）。作者要在 "AI 对话创建" 和 "NL 临床方法" 里挑——容易困惑 | 🟡 凑合 |
| **D1-B** ai-create 留作通用 skill / nl-author 专门给临床方法 | 在两个入口的 hover/help 文案里明确："对话创建——通用 skill" / "NL 临床方法——临床合规审批" | 🟢 **推荐** |
| **D1-C** 把 ai-create 替换为 nl-author 内核 | 大改造，把 1103 行 ai-create 重构成 nl-author 的对话变体 | 🔴 不必，超出本计划 scope |

选 **D1-B** 时需要的改动：
- `skill-studio/page.tsx` shortcut 文案：
  - "AI 对话创建" → "AI 对话创建（通用 skill）"
  - "NL 临床方法" → "NL 临床方法（合规审批 / 临床场景）"
- 在 `nl-author/page.tsx` 顶部加一行说明卡片
- 在 `ai-create/page.tsx` 顶部加一行说明卡片（指向 NL 入口）

**决策 D2（v3 修订：D2-A → D2-A'，因 v2 设计自相矛盾）**

v2 的 D2-A 设计"flag 默认关 + dispatch 加 nl_authored 旁路"在 dispatch gate 顺序下行不通（codex P0-1，§7.1 已述）。同时 authoring_source 单字段做旁路条件**未来 V2 全局开启会让生产 NL skill 绕过 allowlist**（codex P0-2）——**v2 设计取消**。

| 选项 | 含义 | 决策 |
|---|---|---|
| ~~v2 D2-A~~：flag 默认关 + dispatch nl_authored 旁路 | 自相矛盾（flag off 时旁路永不生效）+ 旁路过宽（published 也带字段）| ❌ 取消 |
| ~~D2-B~~：dryrun_service 强制改 process-level flag | 污染全局 | ❌ |
| ~~D2-C~~：默认开 flag | 改变 V2 takeover 安全边界 | ❌ |
| **D2-A'**（v3 推荐）：flag 默认关 + worker 路径 settings override + 上下文断言 | NL dryrun 通过 worker job 的 `_authoring_dryrun=True` 标识 → worker 临时构造 settings 副本调 dispatch（不动全局 cfg）；安全断言由 worker 强制 | 🟢 **采纳** |

**D2-A' 落地要点**：
- `.env.example` 仍 `V2_RUNNER_ENABLED=false`
- **不改 dispatch.py**（保持 6-gate 不变量）
- **不引入** `nl_authored` 旁路 / `V2_RUNNER_AUTO_ALLOWLIST_NL_AUTHORED`
- 改造 `worker.py`：接收 `_authoring_dryrun` job context，在 dispatch 调用时用 `dataclasses.replace(get_settings(), v2_runner_enabled=True, v2_runner_skill_allowlist=(skill_id,))` 构造局部 settings 副本传给 `should_use_v2_runner(settings=...)`（dispatch.py:65 已支持）
- **强制三段安全断言**（worker 在应用 settings override 前必须 verify）：
  1. job 显式传 `_authoring_dryrun=True`
  2. 该 review_run.run_purpose 真是 `'authoring_dryrun'`（不能仅靠 job context 自陈）
  3. `selected_skills_json` 中的 skill_version_id 对应的 `skill_versions.is_published=0`
- 任一断言失败 → 不应用 override，按默认（process-level flag）走 dispatch
- 单测覆盖反例（详见 §17）

### 8.3 UI 集成清单（合并 + 决策落地后）

#### 8.3.1 必做

- [ ] `skills/nl-author/` 9 文件 commit + push（已含在 Phase 0）
- [ ] `lib/api/skill_normalizer.ts` 6 个函数 commit + push（已含在 Phase 0）
- [ ] `skill-studio/page.tsx` shortcut 加入（已含在 Phase 0）
- [ ] D1-B 文案 / 说明卡片落地
- [ ] frontend build PASS：`npm run build`
- [ ] frontend tsc 检查：`./node_modules/.bin/tsc --noEmit`

#### 8.3.2 应做（NL 工作流 UX 完善）

NL worktree 实测的 nl-author 流程是：**NL 输入 → 源文档绑定 → review type 选择 → preview IR → warnings → revise → dryrun → approve → publish**。

UX 风险点（需要在 Phase 5 内修补）：

| 风险点 | 描述 | 修补 |
|---|---|---|
| 错误回显 | dispatch 失败 / Normalizer 拒绝时，frontend 看到的是 `V2RouteDecision.reason` 字符串（如 `incomplete_pipeline`） | `WarningsPanel.tsx` 加 reason 中文映射；映射常量从 §7.1 共享文件读 |
| 状态混乱 | 7 个 panels 的状态机分散在 `page.tsx` 556 行里，状态多 | 不必重构（有 33 测试 + 已通过 frontend build），但加一份 `nl-author/STATE_MACHINE.md` 帮 reviewer 理解 |
| 入口可发现性 | `(admin)/skills/nl-author` 嵌套在 skills/ 下 / shortcut 是单个按钮 | 在 sidebar 或主导航也露 NL authoring 入口 |
| dryrun 反馈延迟 | dryrun 是真跑 worker，可能 30s-数 min；当前 UI 是 polling | 看 `DryRunPanel.tsx` 已有 polling，必要时加进度指示；暂不必改 |
| restriction 状态可见 | `skills.publish_restricted=true` 时作者看到的页面行为 | 测试 `publish_restricted_requires_approval_token` 路径在 UI 是否有清晰阻断态 |

#### 8.3.3 不做项

- ❌ 不重构 `ai-create/page.tsx`（1103 行已稳）
- ❌ 不动 `skill-studio/flow` / `chart` / 其他子模块
- ❌ 不改前端 `lib/api.ts` 单文件 client（NL 用独立 `lib/api/skill_normalizer.ts`）
- ❌ 不做 NL authoring 的离线模式 / mobile 适配（v1 不在 scope）

### 8.4 UI 验收

- [ ] 从 `/skill-studio` shortcut 进入 `/skills/nl-author`
- [ ] 输入 NL 描述 → 选源文档 → 选 review type → 看 preview
- [ ] 看到 mapping warnings（用故意残缺的 NL 输入）
- [ ] 选 fixture → dryrun 跑通 → 看 finding 列表
- [ ] 点 approve → publish → skill 出现在 `/skills` 列表
- [ ] 用未审批 token 试 publish → 看到 `publish_restricted_requires_approval_token` 阻断态
- [ ] D1-B 说明文案在 ai-create / nl-author 顶部正确显示

---

## 9. Phase 6：验收 + signoff（0.5 工作日）

### 9.1 验收清单

- [ ] Phase 0：origin/feat/nl-authoring-v1 push 完成
- [ ] Phase 1：rebase 后所有冲突解决，全测试 PASS（含 V2 acceptance --repeat 3）
- [ ] Phase 2：fresh-DB 跑通，DDL guard test 通过
- [ ] Phase 3：Gate 0 四条签收全 PASS
- [ ] Phase 4：reason taxonomy 一致；模板合同文档完成；dispatch 行为明确
- [ ] Phase 5：UI 集成完成；D1 / D2 决策落地；frontend build + tsc PASS
- [ ] reviewer signoff：Codex 跑一次 review；本计划被 reviewer 显式确认
- [ ] PR 描述列出对 Codex 评审 P0-1/P0-2/P0-3/P1-1/P1-2/P1-5/P1-7 的应答

### 9.2 不在本计划 scope 的事项（推迟）

- specialty fixtures 扩展（implementation-status §5.2 提到 ICU / 围术期 / 儿科）
- review-worker 长期常驻（implementation-status §4.2 提到 docker-compose service 已加但未常驻）
- 真实 LLM 模式跑临床样本评估
- B1 决策 #2 数值阈值 skill 的最终验证（B2 占位项）
- 删除老 worktree（yxdp2-v1-dev / yxdp2-chart-qc-* 等，与 NL 无关）

---

## 10. 风险点与回滚

| 风险 | 严重度 | 触发条件 | 回滚 |
|---|---|---|---|
| Phase 1 rebase 冲突过于复杂解不动 | 🔴 高 | worker.py / skill_service.py 多处文字级冲突 | `git rebase --abort`，改用多 PR 拆分顺次合入 |
| Phase 2 fresh DB 缺列 | 🟡 中 | `init_pg_tables()` 漏调 NL DDL 段 | 看 `database_pg.py:1419-1504` 的 DDL 顺序，补缺失 ALTER 段 |
| Phase 3 Gate 0 ① 失败（dryrun 跑不通） | 🟠 高 | `load_skill_version` 合并出错 / `dryrun_service` 调 graph profile_router 路径变 | 回到 Phase 1 重看 `load_skill_version.py` rebase |
| Phase 3 Gate 0 ② 失败（publish_readiness） | 🟡 中 | `skill_service.publish_version` 合并出错 | 回到 Phase 1 重看 `skill_service.py` rebase |
| **Phase 4 NL dryrun 仍跑 V1（隐性 fallback）** | 🔴 极高 | `dryrun_service` 重构没真正接 worker 路径；worker 没接 `_authoring_dryrun` 标识；安全断言失败默默 fallback 到默认关 | Gate 0 签收 ⑤ + §17 安全断言测试在每次相关 PR 跑一次 |
| **Phase 4 settings override 污染 process state** | 🔴 极高 | worker 误用 `update()` 而不是 `replace()` 改 settings；或不在 dispatch 调用结束后释放 | §17 单测覆盖：dryrun 后 `get_settings().v2_runner_enabled` 必须仍是 False |
| **Phase 4 published NL skill 误进 V2** | 🔴 极高 | 三段安全断言其中一段被 rebase 漏掉 / 写错布尔逻辑 | §17 测试反例：published NL + `_authoring_dryrun=True` 必须 reject |
| 合并后 V2 acceptance 退化 | 🔴 高 | rebase 破坏了 V2 takeover 的 atomic blocked path | rebase 时频繁跑 `run_v2_fixture_ab_acceptance.py --file-id 2c8fba38-9500-48d5-a366-0410b0340709 --repeat 3` |
| 合并后 33 NL 测试失败 | 🟡 中 | 单测引用了被 V2 takeover 重命名的 import 路径 | 逐测修复 import |
| Phase 2.5 existing DB 部署阻塞写 | 🟡 中 | CREATE INDEX 没用 CONCURRENTLY 触发 SHARE 锁 | 严格按 §5.5.3 模板，索引外置事务 + CONCURRENTLY |
| Phase 2.5 视图重建撞长事务 | 🟡 中 | `CREATE OR REPLACE VIEW production_skill_runs_view` 等读锁 | 部署前确认无长 query；维护窗口操作 |
| 一次性大 PR 返工 | 🟡 中 | 17 backend + 9 frontend 进单 PR | 按 §2.1 拆 PR-A/B/C/D，每个独立可 review |

---

## 11. 时间线估算（v3 修订：Phase 顺序更正 + Phase 4 增重）

| Phase | 内容 | 估算 | 依赖 | PR 边界 |
|---|---|---|---|---|
| 0 | 完整保命快照（git add -A + push）| 30 min | 无 | — |
| 1 | rebase + 冲突解决 + 全测试通过 + view inventory | 1–2 day | Phase 0 | — |
| 2 | fresh-DB schema 验证 + guard test | 1 day | Phase 1 | **PR-A** |
| 2.5 | existing DB migration runbook + 完整 SQL | 0.5 day | Phase 2 | **PR-A** |
| **3** | Gate 0 **原四条**签收（dryrun / publish_readiness / run_purpose / draft 分类）| 0.5 day | Phase 2.5 | **PR-B** |
| **4** | **V2 dryrun runtime 集成（v3 重写：方案 A 异步 / 方案 B 抽 lifecycle）** + reason taxonomy + 模板合同 + 安全断言 | 2–3 day | Phase 3 | **PR-C** |
| **4.5** | Gate 0 **第五条**签收（V2 路由核证）+ §17 三个安全断言测试 | 0.5 day | Phase 4 | **PR-C** |
| 5 | UI 集成 + D1-B / D2-A' 落地 + DryRunPanel 改异步 polling | 1–2 day | Phase 4.5 | **PR-D** |
| 6 | 验收 + signoff | 0.5 day | Phase 5 | — |
| **合计** |  | **8–11 day** | 不含 LLM 真实评估 | 4 个 PR |

v3 比 v2 多 1 day 主要在 Phase 4（方案 A 异步路径需要改 frontend polling + worker 改造比 v2 方案 B 大）。

---

## 12. Ryan 已拍板的事（v5 修订）

| 决策 | 选项 | 状态 |
|---|---|---|
| 本 plan v2/v3/v4/v5 累积是否替代 v1 realignment | ✅ 是，v5 收口完成 | 已拍板 |
| D1（ai-create vs nl-author 产品定位）| **D1-B**：差异化文案（ai-create=通用 / nl-author=临床合规审批）| 已拍板 |
| D2（V2 flag 默认值 / NL allowlist 机制）| **D2-A'**（v3+v4 修订）：V2_RUNNER_ENABLED 默认仍关；不动 dispatch.py；NL dryrun 通过 worker `_authoring_dryrun=True` 标识 + 三段安全断言 + settings override 进 V2；dispatch reject 在 dryrun 模式必须 fail-fast 不 fallback V1 | 已拍板 |
| Phase 0 是否立即开工 | ✅ 是，并改用 `git add -A` 完整快照（v2 §3.2） | 已拍板 |

待签收：
- [ ] v2 plan 本身的 reviewer signoff（Codex 第三轮 review）
- [ ] Phase 0 执行人确认完整资产清单（§3.3 验收）
- [ ] PR-A / PR-B / PR-C / PR-D 各阶段 reviewer signoff

---

## 13. 引用

- `tasks/nl-clinical-method-authoring-v1-roadmap-2026-04-17.md` — v1 主轴（保留）
- `tasks/nl-clinical-method-authoring-adr-appendix-2026-04-17.md` — ADR（保留）
- `tasks/nl-clinical-method-authoring-v1-impl-sketch-2026-04-17.md`（NL worktree 上有更新版）— 实现草图
- `tasks/nl-clinical-method-authoring-v1-execution-backlog-2026-04-17.md`（NL worktree 上有更新版）— 执行 backlog
- `tasks/nl-authoring-gate0-runtime-contract-smoke-2026-04-18.md`（NL worktree 上有更新版）— Gate 0 设计
- `tasks/nl-authoring-convergence-note-2026-04-19.md` — 收敛结论
- `tasks/nl-authoring-b1-decision-sheet-2026-04-19.md` — B1 决策
- `tasks/v1-v2-next-branches-2026-04-26.md` — V2 与 NL 隔离声明
- `tasks/nl-authoring-implementation-status-2026-04-19.md`（NL worktree only）— 实施状态备忘
- `tasks/nl-authoring-findings-persistence-note-2026-04-17.md`（NL worktree only）— findings 持久化
- 代码锚点：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-nl-authoring/backend/app/services/skill_normalizer/`、`/api/v1/skill_normalizer.py`、`/frontend/src/app/(admin)/skills/nl-author/`、`/frontend/src/lib/api/skill_normalizer.ts`

---

## 14. 签收

- [x] Ryan：拍板 D1-B / D2-A；确认 Phase 0 立即开工（已完成）
- [ ] Codex 第三轮 review：v2 plan 是否修完 P0/P1
- [ ] Phase 1 reviewer：rebase 解冲突期间逐文件 sign off
- [ ] Phase 4 reviewer：**重点验证 §7 V2 dryrun runtime 集成 + Gate 0 签收 ⑤ 全 PASS**（这是 P0-1 的修复）
- [ ] Phase 5 product reviewer：D1-B 文案与说明卡片符合产品判断
- [ ] Phase 6 final reviewer：PR 描述列出 Codex 评审应答（按 §0.0 表格逐项核对）

---

## 15. NL Dryrun → V2 真实路径图（v3 修正：复用 worker lifecycle）

### 15.1 修复后的端到端调用链（D2-A' / 方案 A）

```
[Frontend nl-author/page.tsx — DryRunPanel]
   │ POST /api/v1/skill-normalize/dryrun {draft_version_id, fixture_id}
   ▼
[backend/app/api/v1/skill_normalizer.py]
   │ 调 dryrun_service.run_dryrun(...)
   ▼
[backend/app/services/skill_normalizer/dryrun_service.py]（v3 改异步）
   │ 1. _load_draft_for_dryrun(conn, draft_version_id)
   │    → draft_meta（含 pipeline_plan / authoring_source / is_published=0）
   │ 2. _materialize_fixture_text_file(fixture_id) → 临时 PDF / TXT
   │ 3. register_copied_file(...) → file_id
   │ 4. _create_authoring_dryrun_run(conn, ...) →
   │      INSERT review_cases
   │      INSERT review_runs (
   │        run_id, run_purpose='authoring_dryrun',
   │        selected_skills_json=[{skill_id, skill_version_id=draft_version_id}],
   │        ...
   │      )
   │ 5. ★ enqueue arq job "run_review_workflow"(review_run_id, _authoring_dryrun=True)
   │ 6. polling case_skill_run.status until terminal (timeout 90s)
   │ 7. 读 finding count + return frontend
   ▼
[backend/app/worker.py — run_review_workflow]
   │ 8. _execute_review_workflow_sync(review_run_id, _authoring_dryrun=True)
   │ 9. 拉 review_runs row → 校验 run_purpose='authoring_dryrun'（v3 安全断言 ②）
   │ 10. ensure_initial_case_skill_runs(conn, review_run_id) →
   │      INSERT case_skill_run（含 selected_skills 中 pin 的 skill_version_id）
   │      INSERT qc_run（execution_path 默认 NULL/空，待 dispatch 决定后回填）
   │ 11. 进 case_skill_run loop：
   │     a. _state_for_case_skill_run(conn, case_skill_run_id) → state
   │     b. 校验 skill_versions.is_published=0（v3 安全断言 ③）
   │     c. 若 _authoring_dryrun=True 且 ②③ 都过：
   │          settings_override = dataclasses.replace(
   │            get_settings(),
   │            v2_runner_enabled=True,
   │            v2_runner_skill_allowlist=(skill_id,),
   │          )
   │        否则：
   │          settings_override = None（走 process-level 默认关）
   │     d. decision = should_use_v2_runner(skill_id, capability_type, version_meta, settings=settings_override)
   │     e. ★ append_review_run_event(run_id, event_type='v2_dispatch',
   │          payload={'reason': decision.reason, 'use_v2': decision.use_v2})
   │     f. UPDATE qc_run SET execution_path=decision.execution_path WHERE case_skill_run_id=?
   │     g. mark case_skill_run running
   │     h. if decision.use_v2:
   │          execute_v2_declarative(conn, state, decision)  ← v2_driver.py
   │        else:
   │          run_engine_workflow(profile, conn, state)  ← V1 入口
   │     i. mark case_skill_run terminal（含 atomic blocked-path）
   ▼
[backend/app/services/skill_normalizer/dryrun_service.py — 后置回执]
   │ 12. UPDATE skill_versions SET last_dryrun_run_id=run_id WHERE skill_version_id=draft_version_id
   │ 13. record_dryrun(decision_reason)
   │      → INSERT nl_authoring_events (event_type='dryrun_completed', payload_json=...)
   ▼
[Frontend DryRunPanel.tsx 收到 response]
   │ {run_id, run_purpose, status, findings_count, decision_reason}
   │ 已是终态，直接展示 finding 列表
```

### 15.2 关键 DB 表读写（v3 修正）

| 步骤 | 读 | 写 |
|---|---|---|
| 1 | `skill_versions WHERE skill_version_id=draft_version_id` | — |
| 2 | `fixtures_registry`（JSON 本地）| 临时文件 |
| 3 | — | `files` |
| 4 | — | `review_cases` + `review_runs (run_purpose='authoring_dryrun', selected_skills_json=…)` |
| 5 | — | arq queue（Redis） |
| 9 | `review_runs.run_purpose` | — |
| 10 | `review_runs.selected_skills_json` | `case_skill_run` + `qc_run`（execution_path 暂空） |
| 11.b | `skill_versions.is_published` | — |
| 11.e | — | `review_run_events (event_type='v2_dispatch', seq, payload_json)` ← **v3 修正：写 review_run_events，不是 skill_event** |
| 11.f | — | `qc_run.execution_path = 'v2_declarative' or 'v1'` ← **v3 修正：worker 写，不是 v2_driver** |
| Driver | `case_structured_facts`、`kb_chunks`、`retrieval_*` | `findings`、`evidence_links`、artifacts |
| 11.i | — | `case_skill_run.status` + atomic blocked-path commit |
| 12 | — | `skill_versions.last_dryrun_run_id` |
| 13 | — | `nl_authoring_events` |
| approve | `review_runs(run_id)` 校验 status | `skill_versions.dryrun_approved_at` |

### 15.3 关键事实修正（v3 vs v2）

| v2 写的（错） | v3 实测正确 |
|---|---|
| v2_driver 写 qc_run.execution_path | v2_driver.py:341 只设 `final_state["execution_path"]`；qc_run.execution_path 由 worker 在 dispatch 后立即写入 |
| 写 skill_event 表 | 当前 main 没有 skill_event 表；事件写 `review_run_events`（database_pg.py:784, append_review_run_event 函数） |
| dryrun_service 直接调 run_engine_workflow | v3 改 enqueue arq + polling，进 worker 主路径 |
| dispatch.py 加 nl_authored 旁路 | v3 取消，dispatch.py 不动；改用 worker 端 settings override |

### 15.3 publish 后续路径

```
[Frontend DryRunPanel "approve" 按钮]
  → POST /api/v1/skill-normalize/dryrun-approve {draft_version_id, run_id}
  → approve_dryrun() 写 skill_versions.dryrun_approved_at = now()

[Frontend "publish" 按钮]
  → POST /api/v1/skill-normalize/publish {draft_id, method_version, release_note, approval_token_id?}
  → publish_draft() 调 skill_service.publish_version(...)
  → publish_version() 内部：
      validate_nl_authored_publish()  ← NL 前置校验
      resolve_publish_readiness()  → kind='dryrun_required', approved=(dryrun_approved_at is not null)
      若 publish_restricted=true：consume_approval_token()
      SELECT skill_id FOR UPDATE   ← 行锁
      UPDATE skill_versions SET is_published=1
      触发 broadcast / cache invalidate
```

### 15.4 错误回放

| 失败点 | UI 看到 | 后端写哪 |
|---|---|---|
| Normalizer 拒绝（mapping_gap）| `WarningsPanel` 显示 reason 中文映射 | `nl_authoring_mapping_gaps` |
| dispatch reason ≠ v2_eligible | 提示作者重新 revise | `review_run_events.payload_json.reason` ← v4 修正表名 |
| V2 dispatch reject 在 dryrun 模式 | dryrun 失败 + 显示 dispatch reason；**worker 不进 V1**（v4 P0-1 修复）| `qc_run.execution_path='v2_declarative'` + `qc_run.error_text`（v4 修正字段名）+ `case_skill_run.status='failed'` + `review_run_events (event_type='v2_dispatch_rejected_in_dryrun')` |
| dryrun 成功但 finding=0 | UI DryRunPanel 提示 "evidence invariant 触发" | `findings (status='blocked')` |
| publish_readiness=dryrun_required + dryrun_approved_at=null | API 返回 `dryrun_not_approved` | — |
| publish_restricted=true 但无 token | API 返回 `publish_restricted_requires_approval_token` | — |

---

## 16. UI 共存验收矩阵（v2 新增，Codex 缺失内容补齐）

### 16.1 入口对比

| 维度 | `skill-studio/ai-create` | `skills/nl-author` |
|---|---|---|
| 路径 | `/skill-studio/ai-create` | `/skills/nl-author` |
| 入口位置 | skill-studio 主页 shortcuts | skill-studio 主页 shortcuts（新增） |
| 文案（D1-B 落地后） | "AI 对话创建（通用 skill）" | "NL 临床方法（合规审批 / 临床场景）" |
| 顶部说明卡片 | "适合：通用任务、自由探索式 skill 创作。无审批门控。" | "适合：临床方法、需要审计追溯、需要 dryrun 验证。发布需 dryrun 审批。" |
| 首屏样式 | 对话气泡 + 输入框 + 附件按钮 | 多步向导（NL 输入 → 源文档 → review type → preview）|

### 16.2 权限矩阵

| 角色 | ai-create 创建 | ai-create 编辑/发布 | nl-author 创建 | nl-author dryrun | nl-author approve | nl-author publish |
|---|---|---|---|---|---|---|
| anonymous | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| reviewer | ✅ | ✅（owner of skill）| ✅ | ✅ | ✅ | ✅（无 restriction）|
| owner（已发布 skill）| ✅ | ✅ | ✅ | ✅ | ✅ | ⚠️（restricted skill 需 token）|
| admin | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |

实测核证点（v2 验收清单）：
- [ ] reviewer 进 nl-author 页面，能看到自己的 draft（`visible_skill_versions` 视图过滤）
- [ ] reviewer A 看不到 reviewer B 的非 manual draft（v2 §1.2 的 list_skill_versions owner-aware 过滤）
- [ ] owner 对 publish_restricted=true 的 skill 必须 token + ops scan 批准

### 16.3 失败态验收

| 场景 | ai-create 行为 | nl-author 行为 |
|---|---|---|
| LLM 跑偏 | 用户对话纠正 | `WarningsPanel` 显示 mapping_gap，作者要 revise |
| 编译失败 | 没这个概念 | `dispatch reason → 中文提示` 显式拒绝 |
| dryrun 跑挂 | 没这个概念 | `DryRunPanel` 显示 V2RouteDecision 信号，可看 finding 状态 |
| publish 时无 sandbox / 无 dryrun | 报错 "latest sandbox run must pass" | NL 报 "dryrun_not_approved"；manual draft 报 "latest sandbox run must pass" |
| publish_restricted | — | 显式 token 输入框 + 阻断态 |

### 16.4 D1-B 文案落地清单

代码改动：

**`frontend/src/app/(admin)/skill-studio/page.tsx`** （shortcut 文案）：
```diff
- { title: "AI 对话创建", href: "/skill-studio/ai-create" },
+ { title: "AI 对话创建（通用 skill）", href: "/skill-studio/ai-create" },
   { title: "流程编辑器", href: "/skill-studio/flow?scope=user" },
   { title: "病历工作台", href: "/skill-studio/chart" },
- { title: "NL 临床方法", href: "/skills/nl-author" },
+ { title: "NL 临床方法（合规审批）", href: "/skills/nl-author" },
```

**`frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`** （顶部加说明）：
```tsx
<Alert className="mb-4">
  <AlertTitle>通用 skill 创作</AlertTitle>
  <AlertDescription>
    本路径适合通用任务、自由探索式 skill。无审批门控。
    临床方法 / 需要 dryrun 审批的场景请用
    <Link href="/skills/nl-author" className="underline ml-1">NL 临床方法</Link>。
  </AlertDescription>
</Alert>
```

**`frontend/src/app/(admin)/skills/nl-author/page.tsx`** （顶部加说明）：
```tsx
<Alert className="mb-4">
  <AlertTitle>NL 临床方法</AlertTitle>
  <AlertDescription>
    本路径产物受 dryrun + 发布审批门控。
    通用 skill 创作请用
    <Link href="/skill-studio/ai-create" className="underline ml-1">AI 对话创建</Link>。
  </AlertDescription>
</Alert>
```

### 16.5 UX 复跑清单（PR-D 验收）

- [ ] 从 skill-studio shortcut 进入 nl-author，文案显示"NL 临床方法（合规审批）"
- [ ] nl-author 顶部说明卡片显示，链接指向 ai-create
- [ ] 输入 NL 描述 → 选源文档 → 选 review type → 看 preview
- [ ] 故意输入残缺 NL（缺 fact）→ `WarningsPanel` 显示 mapping_gap
- [ ] revise → preview 更新；diff 与 previous preview 对比正确
- [ ] 选 fixture → dryrun → DryRunPanel 显示 finding 列表
- [ ] **核证 `qc_run.execution_path='v2_declarative'`**（v2 关键验收）
- [ ] approve → publish → skill 出现在 `/skills` 列表
- [ ] 用未审批 token 试 publish → 看到 `publish_restricted_requires_approval_token` 阻断态
- [ ] 从 ai-create 进入，顶部说明卡片链接到 nl-author，反向跳转可用
- [ ] frontend build PASS：`cd frontend && npm run build`
- [ ] tsc 通过：`cd frontend && ./node_modules/.bin/tsc --noEmit`

---

## 17. 安全断言测试（v3 新增，Codex 缺失内容补齐）

### 17.1 测试目标

D2-A' 的安全边界依赖三段断言（worker.py 强制）。任何一段被 rebase 漏掉或写错都会让 published NL skill 误进 V2 / dryrun 污染 process state。必须在 `backend/tests/unit/test_authoring_dryrun_safety.py` 覆盖。

### 17.2 必跑测试用例

```python
# backend/tests/unit/test_authoring_dryrun_safety.py

class AuthoringDryrunSafetyAssertions(unittest.TestCase):
    """v3 plan §7.4 + §17 — published NL skill 不得绕 allowlist。"""

    def test_default_published_nl_skill_walks_v1(self):
        """published NL skill 在生产 review（无 _authoring_dryrun）必走 V1。
        即使 V2_RUNNER_ENABLED=true 但该 skill_id 不在 allowlist，
        authoring_source='nl_clinical_method_authoring_v1' 不应自动绕过 allowlist。"""
        # 构造：is_published=1, authoring_source='nl_clinical_method_authoring_v1'
        # 跑 worker.py 的 dispatch 入口（不传 _authoring_dryrun）
        # 断言：decision.use_v2 == False, reason in {'flag_off', 'not_in_allowlist'}

    def test_authoring_dryrun_flag_alone_not_enough(self):
        """_authoring_dryrun=True 但 review_run.run_purpose != 'authoring_dryrun'
        必须 reject —— 防止 caller 自陈 dryrun 但 DB 不一致。"""
        # 构造：_authoring_dryrun=True 传入，但 review_runs.run_purpose='production_review'
        # 断言：worker 走默认关路径，settings override 不应用，decision.reason='flag_off'

    def test_authoring_dryrun_blocks_published_version(self):
        """_authoring_dryrun=True 但 selected_skills 中的 skill_version_id 是 published 版本
        必须 reject —— 防止把 published skill 当 draft 跑。"""
        # 构造：_authoring_dryrun=True, run_purpose='authoring_dryrun',
        #      但 skill_version_id 对应 is_published=1
        # 断言：worker raise / 走默认关路径

    def test_settings_override_does_not_pollute_process(self):
        """dryrun 完成后，process-level get_settings() 必须仍是 V2_RUNNER_ENABLED=false。"""
        # 跑一次完整 dryrun（_authoring_dryrun=True 三段断言全过 → settings override 应用 → V2 dispatch）
        # 跑结束后断言 get_settings().v2_runner_enabled == False

    def test_manual_draft_blocked_at_normalizer_endpoint(self):
        """v4 拍死语义：authoring dryrun endpoint 仅服务 NL-authored draft。
        manual draft 进入 /skill-normalize/dryrun 必须在 dryrun_service 入口被 reject，
        永远不会到达 worker 安全断言段。manual draft 走老 sandbox 流程。"""
        # 构造：authoring_source='manual', is_published=0
        # 调用 dryrun_service.run_dryrun(...)
        # 断言：raise NormalizerError("authoring dryrun 仅支持 NL-authored draft；manual draft 走 sandbox。")
        # 不会创建 review_run，不会 enqueue worker

    def test_authoring_dryrun_dispatch_reject_does_not_walk_v1(self):
        """v4 关键 P0-1 修复：authoring_dryrun=True + dispatch reject → mark failed，不进 V1。
        这是消灭 V1 cover-up 的核心保证。"""
        # 构造一个残缺 pipeline_plan 的 NL draft（缺 terminal step）
        # 跑 dryrun
        # 断言：
        #   - case_skill_run.status = 'failed'
        #   - qc_run.execution_path = 'v2_declarative'（标记 V2 拒绝，即使没真跑）
        #   - qc_run.error_text 含 reason
        #   - review_run_events 有 event_type='v2_dispatch_rejected_in_dryrun'
        #   - V1 链路（run_engine_workflow）从未被调用——用 mock 验证 0 次 call

    def test_production_review_with_dispatch_reject_still_walks_v1(self):
        """对照：生产 review（authoring_dryrun=False）+ dispatch reject → 仍 V1 fallback。
        这是 V2 takeover 的设计行为，不能被 dryrun 改造破坏。"""
        # 构造：authoring_dryrun=False, decision.use_v2=False (e.g. flag_off)
        # 跑 worker
        # 断言：run_engine_workflow 被调用一次；execute_v2_declarative 0 次

    def test_dispatch_event_is_persisted(self):
        """每次 dispatch 都必须落 review_run_events 事件（Gate 0 ⑤ 依赖）。"""
        # 跑 dryrun + production review 各一次
        # 各自 SELECT review_run_events WHERE event_type='v2_dispatch'
        # 断言两条都存在，payload_json.reason 字段对应

    def test_dryrun_qc_run_execution_path_set_by_worker(self):
        """qc_run.execution_path 必须由 worker 在 dispatch 后立即写入。
        v2_driver 不写这个字段（plan §15.3 修正点）。"""
        # 跑 dryrun
        # 断言 qc_run.execution_path 在 worker mark 阶段已写入
        # 不依赖 v2_driver 写
```

### 17.3 集成测试

```python
# backend/tests/integration/test_authoring_dryrun_v2_route.py

class AuthoringDryrunV2RouteIntegration(unittest.TestCase):
    """端到端验证：NL authoring v1 dryrun 真走 V2，published NL review 真走 V1。"""

    def test_e2e_nl_dryrun_walks_v2_declarative(self):
        # 1. 通过 normalizer 创建 NL draft（含 pipeline_plan）
        # 2. 加 source doc
        # 3. POST /api/v1/skill-normalize/dryrun
        # 4. polling until terminal
        # 5. 断言 qc_run.execution_path = 'v2_declarative'
        # 6. 断言 review_run_events 有 event_type='v2_dispatch' + reason='v2_eligible'

    def test_e2e_published_nl_skill_in_production_review_walks_v1(self):
        # 1. 用 dryrun 流程发布一个 NL skill 到 published
        # 2. 创建一个 production review（普通流程，非 dryrun）选这个 skill
        # 3. polling until terminal
        # 4. 断言 qc_run.execution_path = 'v1'（因 V2_RUNNER_ENABLED 默认关）
        # 5. 断言 V2_RUNNER_ENABLED 仍是 False（process state 没被污染）
```

### 17.4 验收（v4 修订）
- 8 个 unit tests 全 PASS（v4 拆分了 manual draft 测试 + 新增 dispatch reject 不进 V1 + 生产 review 仍 V1 fallback）
- 2 个 integration tests 全 PASS
- 这 10 个测试加进 PR-C 的必跑测试包，PR review 时显式核对每条测试方法名

---

## 19. Authoring Dryrun 状态机合同（v4 新增，Codex 缺失内容补齐）

### 19.1 review_runs.status 状态机

```
                ┌──────────────┐
                │  (created)   │  dryrun_service INSERT review_runs
                └──────┬───────┘
                       │ run_purpose='authoring_dryrun', status='queued'
                       ▼
                ┌──────────────┐
       ┌────────│  queued      │ enqueue 失败 → mark failed (error_text='enqueue_failed: ...')
       │        └──────┬───────┘
       │               │ worker pick up + claim_review_run_for_execution()
       │               ▼
       │        ┌──────────────┐
       │  ┌─────│  running     │── ensure_initial_case_skill_runs → case_skill_run 存在
       │  │     └──────┬───────┘
       │  │            │ dispatch decision 写入 qc_run.execution_path
       │  │            │ append_review_run_event(event_type='v2_dispatch')
       │  │            ▼
       │  │     ┌──────────────────────────┐
       │  │ ┌───│ V2 driver 跑 / V2 拒绝       │
       │  │ │   └──────┬───────────────────┘
       │  │ │          │
       │  │ │ ┌────────┼────────┬──────────┐
       │  │ │ ▼        ▼        ▼          ▼
       │  │ │success  blocked  failed   v2_dispatch_rejected_in_dryrun（v4 新增）
       │  │ │ │        │        │            │
       │  │ │ └──→ aggregate review_runs.status：
       │  │ │       全部 case_skill_run succeeded → status='success'
       │  │ │       至少一个 failed/blocked → status='partial_failed' 或 'failed'
       │  │ │       全部 cancelled → status='cancelled'
       │  │ └────────────┐
       │  └──────────────│ worker 异常 / arq 失败
       │                 │
       │                 ▼
       │          ┌──────────────┐
       └─────────▶│  failed      │ end state；frontend 不允许 approve
                  │  blocked     │ end state；frontend 不允许 approve
                  │  cancelled   │ end state；frontend 不允许 approve
                  │  success     │ end state；frontend 允许 approve
                  │  partial_failed │ end state；frontend 允许 approve（部分通过仍可发布）
                  └──────────────┘
```

### 19.2 状态写者

| 状态 | 写者 | 说明 |
|---|---|---|
| `queued` | dryrun_service.run_dryrun | INSERT 时设；commit 后 enqueue |
| `running` | worker._execute_review_workflow_sync | claim_review_run_for_execution 内部 |
| `success / failed / partial_failed / blocked` | worker | aggregate 阶段 |
| `cancelled` | api/v1/skill_normalizer cancel 端点（如果做）| 用户主动 |
| `failed`（enqueue 失败）| dryrun_service | enqueue 异常 catch + _mark_review_run_failed |

### 19.3 frontend 状态显示

| review_runs.status | DryRunPanel 显示 | approve 按钮 |
|---|---|---|
| queued | "排队中..." + 灰色 spinner | disabled |
| running | "试跑中..." + 蓝色 spinner + 实时 stream（如有）| disabled |
| success / partial_failed | "试跑通过" + 绿色 + finding 列表 | **enabled** |
| failed | "试跑失败：{error_text}" + 红色 | disabled |
| blocked | "试跑 blocked：{reason}" + 黄色 | disabled |
| cancelled | "已取消" + 灰色 | disabled |

frontend polling 频率：queued/running 时 2s/次；终态后停止。

### 19.4 异常 / 恢复

| 场景 | 行为 |
|---|---|
| arq enqueue 失败（Redis down 等）| dryrun_service catch + `_mark_review_run_failed` + commit + raise NormalizerError 给 endpoint |
| worker 不在线（job 永远 queued）| frontend polling 看到 status 长时间 queued；超过 5 min 显示 "worker 可能离线，请联系运维"；不自动 fail |
| polling timeout | frontend 显示 "试跑超时"，但底层 review_run 仍在跑；用户可后续刷新看终态 |
| worker mid-run 崩溃 | 由 review-worker reaper（worker.py:_review_reaper_loop）扫描超过 N 分钟仍 running 的 run，mark failed |
| dispatch reject in dryrun（v4 P0-1）| worker 不进 V1；mark case_skill_run failed + qc_run.error_text + review_run_events 事件 |

### 19.5 approve 允许的终态

只有 `success` / `partial_failed` 可以 approve（写 `skill_versions.dryrun_approved_at`）。

`approve_dryrun()` 必须检查：
```python
run = fetch_one(conn, "SELECT status FROM review_runs WHERE run_id = %s", (run_id,))
if run["status"] not in {"success", "partial_failed"}:
    raise NormalizerError(f"cannot approve run in status={run['status']}")
```

---

## 18. v5 修订总结（含 v2→v3→v4→v5 全量轨迹）

### v5 与 v4 的差异（执行细节收口）

| 维度 | v4 | v5 |
|---|---|---|
| dispatch reject 时 execution_path | 文字含糊（既说 'v2_declarative' 又依赖 decision.execution_path）| **拍死**：authoring dryrun + reject → worker **显式 override 写 'v2_declarative'**；生产 review reject 仍写 'v1' |
| append_review_run_event 调用 | 缺 status 参数 | 补 `status='running'`（v2_dispatch）/ `status='failed'`（rejected）|
| _mark_review_run_failed 调用 | 错写 `(conn, ..., error_text=...)` | 真签名 `(run_id, error_text, *, error_stage, only_if_status)` |
| findings_count 类型 | 写 None | dataclass int 不 nullable，改 0 + status='queued' 表达未完成 |
| Phase 3 标题 | "五条签收" | "**原四条**"——五条只在 §6.5 / Phase 4.5 |
| Phase 3 status 期望 | 'completed' | `{'success','partial_failed'}` 与 §19 状态机一致 |
| §12 D2 名称 | "D2-A" | "D2-A'" |
| worker dispatch reject 分支 | 一段伪代码 | 4 步精确顺序：override → mark execution_path → append event → mark failed → continue |



### v2 → v3 → v4 关键差异

| 维度 | v2 | v3 | v4 |
|---|---|---|---|
| dispatch.py 改造 | 加 nl_authored 旁路 | 取消 | 取消（不变）|
| dryrun runtime | 方案 B 抽 dispatch | 方案 A 异步进 worker | 方案 A 异步进 worker（不变）|
| 旁路条件 | authoring_source 单字段 | _authoring_dryrun + run_purpose + is_published 三段 | 三段 + dryrun_service 入口 reject manual draft（v4 拍死语义）|
| dispatch reject 行为 | 没说 | 没说（默认 V1 fallback）| **dryrun 模式必 fail-fast；生产 review 仍 V1 fallback**（v4 P0-1 修复）|
| dryrun_service async 模型 | sync def + 90s polling | sync def + 90s polling | **sync def + commit-before-enqueue + asyncio.run 桥接 + 立返回 queued**（v4 P0-2/P0-4 修复）|
| 前端 polling | dryrun_service polling | 后端 90s polling | **前端用现有 /skill-runs/{run_id} polling**（v4 P1-1 修复）|
| selected_skills_json 字段 | 没列 | 写"完整字段" | 列出 capability_type / sequence_no / attempt_no / version_label 必填（v4 P0-3）|
| Phase 顺序 | Phase 3 跑五条 | Phase 3 原四条 / Phase 4.5 第五条 | 同 v3（不变）|
| Gate 0 ⑤ 表名 | skill_event | review_run_events | review_run_events（不变）|
| frontend reason 映射 | Python 文件共享 | TS 镜像 + JSON 同步 | TS 镜像 + JSON 同步（不变）|
| 安全断言测试 | 缺 | §17 9 个 | §17 10 个（拆 manual draft + 加 dispatch reject 不进 V1 / 生产 V1 fallback）|
| 状态机合同 | 缺 | 缺 | §19 新增（queued/running/success/failed/blocked + approve 允许态 + 异常恢复）|
| skill_runs_view 处数 | 15 | 22（main 实测）| 22（不变）|
| 时间估算 | 7-10 day | 8-11 day | 8-11 day（不变；v4 改的都是细节）|

### v4 的核心成果
- **彻底消灭"V1 cover-up"风险**：dispatch reject 在 dryrun 模式下 fail-fast，worker 不进 V1 else 分支
- **跑得起来**：sync/async 桥接清晰、commit-before-enqueue 显式、selected_skills_json 字段齐全
- **状态机闭环**：从 endpoint 到 frontend polling 到 approve gate 一致
- **manual draft 边界拍死**：authoring dryrun endpoint 入口 reject，不污染安全断言判定
