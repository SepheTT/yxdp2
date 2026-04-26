# V1 / V2 Next Branches

日期：2026-04-26
基准工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2`
基准分支：`main`

这份文件是给 Ryan / Claude / Codex 执行用的短清单。以后继续开发时，默认从这个 `main` 开新分支；不要再从旧 worktree（例如 `yxdp2-v1-dev`、`yxdp2-chart-qc-v2-phase-f-final`）继续堆主线代码。

## 0. 当前基线

`main` 已包含 V1 smoke-ready integration。

已完成并合入：

- V1 多 skill smoke path：`chart_qc + pharma_analysis + pharma_education`
- per-skill status / retry / attempt 隔离
- V1 unified `/skill-runs` 详情页
- sample skill Docker-backed local smoke：`4 passed (3.5m)`
- V2 declarative runner 的部分骨架与 `pipeline_plan` 保留

未完成：

- V2 declarative runner 尚未接管生产执行路径。
- ~~PR #166 follow-up cleanup 尚未做。~~ → 已通过分支 `codex/v1-followup-cleanup` 完成（commits `37ab4be`、`91d1d1d`、`aec73bd`）。
- GitHub CI 不是当前开发主判据；本地 Docker smoke 是当前主判据。

## 1. 推荐分支一：`codex/v1-followup-cleanup`

目的：清理 V1 smoke 后留下的小债，不改变生产执行架构，不启用 V2 runner。

开分支：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
git switch main
git pull --ff-only origin main
git switch -c codex/v1-followup-cleanup
```

### 1.1 必做项

1. ✅ **done** — 集中 education artifact kind 映射。
   - 已抽到 `backend/app/skill_runtime/education_artifacts.py`：`EDUCATION_UNIT_TYPE` / `EDUCATION_ARTIFACT_KIND` / `EDUCATION_ARTIFACT_KINDS` 常量 + `is_education_artifact()` / `unit_type_for_artifact_kind()` / `artifact_kind_for_unit_type()` helper。
   - `skill_runtime/artifacts.py` 与 `graph/nodes/load_skill_version.py` 改用 helper。
   - 回归测试 `tests/unit/test_skill_runtime_education_artifacts.py`：扩展 `EDUCATION_ARTIFACT_KINDS` 后两个调用点都自动识别。
   - commit: `37ab4be`

2. ✅ **done** — selected-skill orphan active rows 防御 SQL。
   - 新增 `deactivate_orphan_case_skill_runs()`，在 `ensure_initial_case_skill_runs()` 头部调用。
   - 把 `is_active = TRUE` 但 `skill_id NOT IN selected_skills` 的 case_skill_run 标 inactive。正常无 orphan 时为单 SELECT no-op。
   - 回归测试见 `tests/unit/test_skill_runtime_orchestrator.py` 三个新 case。
   - commit: `91d1d1d`

3. ✅ **done** — `general_runs` nullable 列写入策略。
   - 创建时写 `skill_version_snapshot_json` + `inputs_json`（4 处 INSERT/UPDATE：`create_general_task` / `run_scheduled_task` 两个 INSERT 分支 + UPDATE 分支 / `skill_run_service.create_skill_run_stream`）。
   - `output_object_json` / `output_file_*` 留 nullable，仅在真实产生 structured output / file 的路径写（本次未引入新写入点）。
   - `get_general_task()` 返回新增 `skill_version_snapshot` / `inputs` / `output_object` / `output_file` 字段；snapshot 列为 NULL 时仍正常返回（不 500）。
   - 回归测试 `tests/unit/test_general_run_snapshot.py`。
   - commit: `aec73bd`

4. ✅ **done** — 更新短状态文档。
   - 本次完成上述三项 cleanup；不再维护旧 worktree 路径为主的状态描述。

### 1.2 本地验证

优先跑：

```bash
python3 tools/check_storage_guard.py
npm --prefix frontend run test:entry-shell-guard
cd frontend && ./node_modules/.bin/tsc --noEmit
```

目标后端测试：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_general_engine \
  backend.tests.unit.test_skill_runtime_orchestrator \
  backend.tests.unit.test_skill_runtime_artifacts \
  backend.tests.unit.test_skill_runs_api -v
```

最终 smoke：

```bash
PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_smoke \
STORAGE_ROOT=/tmp/yxdp2-smoke-storage \
REDIS_URL=redis://127.0.0.1:6379/15 \
./scripts/run-case-platform-v15-acceptance.sh
```

### 1.3 不做项

- 不启用 V2 declarative runner。
- 不重构 LangGraph / worker 主路径。
- 不改 UI 大布局，只修 V1 smoke 后的小债。

## 2. 推荐分支二：`codex/v2-runner-takeover`

目的：让 V2 declarative `skill.md` / `pipeline_plan` 开始接管生产执行路径，但必须 feature-flagged，不能破坏 V1。

开分支前提：

- `codex/v1-followup-cleanup` 已合并，或明确决定跳过。
- `main` 本地 Docker smoke 仍然通过。

开分支：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
git switch main
git pull --ff-only origin main
git switch -c codex/v2-runner-takeover
```

### 2.1 必做项

1. 增加 V2 runner feature flag。
   - 默认关闭。
   - 关闭时生产路径必须继续走 V1。
   - 打开时只允许指定 skill 或指定 capability 进入 V2 runner。

2. 接线 declarative pipeline runner。
   - 当前 `pipeline_plan` 已可保存/展示，但生产 worker 不消费。
   - 目标：worker 在 flag 打开且 skill 有有效 `pipeline_plan` 时，调用 V2 pipeline runner。
   - 必须保留 fallback：V2 runner 失败时不能自动污染 V1 数据；错误应落到对应 `case_skill_run`。

3. 实现 V2 step registry 的核心 side effects。
   - finding 产出必须写入统一 finding 表。
   - artifact 产出必须写入 `review_artifact`。
   - evidence 仍要满足核心不变量：非 `insufficient_info` finding 不能无证据。

4. 做 V1 / V2 A-B 对照。
   - 同一 fixture 分别跑 V1 hardcoded path 与 V2 declarative path。
   - 比较：
     - finding key：`rule_code + source + evidence_status + capability_type`
     - evidence key：`anchor_owner_kind + source_kind + source_id + page_no`
     - artifact kind / block count
   - 差异必须在 PR 描述中列出并解释。

5. 前端显示 V2 运行来源。
   - 在 run detail / case skill run panel 中显示 execution path：`v1` 或 `v2_declarative`。
   - 医生不需要理解实现细节，但 reviewer 必须能看出本次 run 用的是哪条路径。

### 2.2 本地验证

先证明 V1 不回退：

```bash
PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_smoke \
STORAGE_ROOT=/tmp/yxdp2-smoke-storage \
REDIS_URL=redis://127.0.0.1:6379/15 \
./scripts/run-case-platform-v15-acceptance.sh
```

再证明 V2 flag path：

```text
1. flag off: same fixture uses V1 path, smoke passes.
2. flag on for one test skill: only that skill uses V2 runner.
3. flag on for chart_qc/pharma_analysis/pharma_education sample skill: V2 output diff is expected and documented.
```

### 2.3 不做项

- 不把所有 skill 一次性切到 V2。
- 不删除 V1 runner。
- 不做 NL authoring takeover。
- 不把 V2 runner 作为默认生产路径，除非 Ryan 单独拍板。

## 3. Claude / Codex 评审重点

给 Claude 或 Codex review 时，优先让它们看：

1. 是否仍从 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2` 的 `main` 开发。
2. PR 是否只做它声明的分支范围。
3. V1 cleanup PR 是否没有偷偷启用 V2。
4. V2 takeover PR 是否 feature-flagged 且默认关闭。
5. 本地 Docker smoke 是否通过。
6. 新增 schema 字段是否同时覆盖 fresh DB table definition 与 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`。
7. 前端是否能真实看到功能，而不是后端已经写完但 UI 没入口。

## 4. Ryan 需要拍板的点

Codex 可以默认处理：

- 小型 cleanup 的实现方式。
- 单测与本地 smoke 命令。
- PR 描述与 follow-up 归档。

Ryan 需要拍板：

- V2 什么时候从 feature flag 切成默认路径。
- V2 output 与 V1 output 不完全一致时，哪些差异可以接受。
- 是否要删除旧 worktree / 旧远端分支。
- 是否恢复 GitHub CI 作为合并前硬门禁。

## 5. 当前建议顺序

推荐顺序：

1. 做 `codex/v1-followup-cleanup`。
2. 合并后在 `main` 跑一次本地 Docker smoke。
3. 再做 `codex/v2-runner-takeover`。
4. V2 takeover 合并前，只接受 feature flag 默认关闭。

