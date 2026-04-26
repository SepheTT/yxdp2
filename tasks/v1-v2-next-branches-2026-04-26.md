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
- PR #166 follow-up cleanup 尚未做。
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

1. 集中 education artifact kind 映射。
   - 现状：`pharma_education_card` / `education` 的映射分散在 runtime 与 skill-version load 逻辑里。
   - 目标：抽成单一常量或 helper，两个调用点共享。
   - 验收：新增 unit test，证明新增 education-style artifact kind 时只改一处。

2. 明确并防御 selected-skill orphan active rows。
   - 当前 selected_skills per-review 不可变，因此正常不可触发。
   - 目标：要么补防御 SQL，把不在 selected_skills 中的 active `case_skill_run` 标 inactive；要么在代码和测试里明确 selected_skills immutable contract。
   - 推荐：实现防御 SQL，成本低，未来不怕 selected-skill 编辑接口。

3. 补 `general_runs` 新增 nullable snapshot/output 列的写入策略。
   - 已有列：`skill_version_snapshot_json`、`inputs_json`、`output_object_json`、`output_file_*`。
   - 目标：先决定哪些字段现在应该写，哪些保留 nullable future use。
   - 推荐最小实现：
     - 创建 general run 时写 `skill_version_snapshot_json`。
     - 创建 general run 时写 `inputs_json`。
     - 只有真实产生 structured output / output file 的路径才写 `output_object_json` / `output_file_*`。
   - 验收：fresh DB general sample run detail 不仅不 500，还能看到 snapshot/input fields。

4. 更新短状态文档。
   - 如果完成上述 cleanup，把本文件对应条目改成 done。
   - 不要再维护旧 worktree 路径为主的状态描述。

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

