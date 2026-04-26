# V1 / V2 当前开发现状与下一步计划

日期：2026-04-26  
工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-v1-dev`  
当前分支：`codex/v2-pr1-skill-md-loader`

---

## 0. 这份文件的用途

这是一份给 Ryan / Claude / Codex 继续协作时看的状态快照，记录：

1. 当前 V1 / V2 到底开发到了哪里。
2. 哪些事情已经有代码提交，不只是设计文档。
3. 哪些事情还没有完成或还没有经过真实端到端验证。
4. 下一步应该怎么走，哪些事情需要 Ryan 拍板，哪些可以由 Codex 自动推进。

重要判断：

- V1 已经不是纯设计阶段，核心后端、API、前端入口都已经推进到可联调状态。
- V1 还不能宣称“生产可用”，因为缺少 Docker-backed 真实端到端 smoke。
- V2 已经有 skill.md / pipeline plan / declarative runner 的基础设施，但尚未完全接管生产执行路径。
- 下一步最合理的是先把 V1 做一次真实 smoke + PR 拆分稳定，再继续把 V2 runner 推到主路径。

---

## 1. 当前 Git / 工作树状态

当前主要开发工作发生在：

```text
/Users/ryan/Documents/dev/vscodeprjs/yxdp2-v1-dev
```

当前分支：

```text
codex/v2-pr1-skill-md-loader
```

该分支是叠在 V1 分支链上的继续开发分支。它既包含 V1 的多 skill / retry / frontend 可用性工作，也包含 V2 的 skill.md declarative pipeline 基础。

最近新增的关键提交：

```text
6bb7166 test: guard catalog capability slicing
146d8c6 feat: execute review skills sequentially
91551e0 feat: retry individual case skills
dcaec1e fix: resume active retry attempts
2150f4b fix: honor frozen skill versions during review runs
46397ee fix: normalize evidence source kinds in review UI
e2d62c3 fix: treat partial failed as terminal
8557af1 fix: persist medical skill pipeline config
```

已跑过并通过的验证：

```text
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_skill_runtime_orchestrator \
  backend.tests.unit.test_review_worker_idempotency \
  backend.tests.unit.test_skill_runs_api \
  backend.tests.unit.test_qc_verifier_catalog_verifier \
  backend.tests.unit.test_skill_import_pipeline \
  backend.tests.unit.test_pipeline_runner \
  backend.tests.unit.test_pipeline_plan \
  backend.tests.unit.test_pipeline_contracts \
  backend.tests.unit.test_runtime_ab_compare \
  backend.tests.unit.test_skillmd_parser \
  backend.tests.unit.test_sample_skill_bootstrap \
  backend.tests.unit.test_skill_runtime_load_findings \
  backend.tests.unit.test_skill_runtime_artifacts \
  backend.tests.unit.test_chart_asset_populator -v
```

结果：143 个相关单元测试通过。

前端验证：

```text
npm --prefix frontend run --silent build
```

结果：通过。

尚未完成的验证：

- 没有跑完整 repo 的 `unittest discover`。
- 没有启动 Docker 后做真实数据库 / Redis / Qdrant / worker / frontend 的端到端 smoke。
- 没有用真实或 mock 病历从 UI 发起 `chart_qc + pharma_analysis + pharma_education` 三 skill review 完整跑通。
- 没有 push 分支或创建 PR。

---

## 2. V1 当前完成度

### 2.1 已完成或基本完成

V1 的目标是：在现有系统上支持多 skill 选择、串行执行、统一 finding / artifact 通路、per-skill retry、前端可见可用。

目前已经完成的主要内容：

1. 多 skill 顺序执行骨架已落地。
   - worker 不再只是把所有 `case_skill_run` 标成同一状态。
   - worker 会按 `sequence_no` 逐个执行 skill。
   - 每个 skill 执行时会注入 `current_case_skill_run_id`、`current_skill_id`、`current_capability_type`。
   - `selected_skills` 等 review-level 上下文会保留，避免 detector 在 sub-state 中误判。

2. `partial_failed` 聚合逻辑已落地。
   - 全部成功：`review_runs.status = success`
   - 至少 1 成功 + 至少 1 失败：`partial_failed`
   - 全部 skill 失败：`failed`
   - cancel 优先保持 cancel 语义。

3. per-skill retry 已落地。
   - 新增 retry API：
     `POST /api/v1/skill-runs/{run_id}/case-skill-runs/{case_skill_run_id}/retry`
   - retry 会创建新 attempt。
   - 老 attempt 变为 `is_active=false`，并写 `superseded_by`。
   - 新 attempt 先 inactive，再 supersede old，最后 active，避免 FK / partial unique 的鸡生蛋问题。
   - worker 已修复为能恢复并执行 active retry attempt，而不是只看 `attempt_no=1`。
   - 2026-04-26 复核后补强：active `running` attempt 无论 `attempt_no` 是多少，worker 重入时都会先重置为 `pending`，避免 retry attempt 卡 running 后被当作正在执行的脏状态继续推进。

4. 前端已有 retry 入口。
   - Review detail 的 case skill panel 会显示 failed / cancelled active skill。
   - owner/admin 可以点击“重跑此 skill”。
   - running / queued 详情页已补轻量 polling，医生停留在详情页时不需要手动刷新才能看到状态变化。
   - 前端 API client 已有 `retryCaseSkillRun`。

5. catalog rule 按 capability 切片的回归测试已补。
   - 防止 `chart_qc` 的 ER rule 污染 `pharma_analysis`。
   - 这是之前 P0-7 的核心风险点之一，目前至少测试已覆盖。

6. frozen skill version 已补。
   - `load_skill_version` 会优先使用 `selected_skills` 里冻结的 `skill_version_id`。
   - retry 不会悄悄切到新发布的 skill version。

7. frontend evidence source_kind 兼容已补。
   - 后端可能给 `kb_chunk` / `kb_doc` / `chart` / `chart_document` / `chart_section`。
   - 前端现在归一成 `kb` / `case`，避免证据预览按钮消失。
   - 后端 evidence helper / artifact persistence / markdown export 也已补同一套 scope 归一化，避免 UI 和导出对 `chart_section` / `kb_chunk` 的标签漂移。

8. `partial_failed` 已进入更多 terminal 判定。
   - 避免前端 / cancel / worker progress 把已完成的 partial_failed review 又覆盖成别的状态。
   - 注意：`partial_failed` 是对一次聚合结果的 terminal 展示状态；当用户对其中某个 skill 发起 retry 后，同一个 review_run 会重新聚合，状态可以合法变成 `success` / `partial_failed` / `failed`。

9. medical skill markdown import 会保留 `skill_config.pipeline_plan`。
   - 防止 pharma_analysis / pharma_education 的 declarative pipeline 配置在导入时丢失。
   - 但该字段当前主要用于 admin UI 展示和后续 V2 接线准备；生产 worker 还没有读取它来驱动执行。

### 2.2 仍不能宣称完成的 V1 部分

V1 还差一个真实系统级验证闭环。

必须完成的 smoke：

1. 启动基础设施：

```bash
docker-compose up -d
```

2. 启动 backend：

```bash
cd backend
source .venv/bin/activate
uvicorn app.main:app --reload
```

3. 启动 worker：

```bash
cd backend
source .venv/bin/activate
arq app.worker.WorkerSettings
```

4. 启动 frontend：

```bash
cd frontend
npm run dev
```

5. 用 UI 发起一份包含 3 个 skill 的 review：

```text
chart_qc + pharma_analysis + pharma_education
```

6. 验证：

- `case_skill_run` 有 3 行。
- 每个 skill 有独立状态。
- 至少一个 finding 或 artifact 能在医生详情页看到。
- `partial_failed` 情况前端能展示。
- failed skill 可以单独 retry。
- retry 后新 attempt 被执行，老 attempt 不再默认展示。
- retry attempt 进入 `running` 后手动杀 worker / 触发 job 重投，新 worker 能把 active running attempt 重置并恢复执行，不重复写脏输出。
- 医生停留在 review detail 页时，queued / running / pending 状态会自动刷新。
- export / markdown 至少不会因为 `partial_failed` 或 artifact 结构报错。

如果这个 smoke 没跑过，V1 只能说“代码和单测接近完成”，不能说“用户可用”。

---

## 3. V2 当前完成度

### 3.1 已完成或基本完成

V2 的目标是：把 skill execution 从 hardcoded Python / legacy graph 步骤，推进到 declarative `skill.md` / pipeline plan。

当前已有基础设施：

1. `skill.md` pipeline metadata 解析。
2. declarative pipeline block contract。
3. pipeline plan compile。
4. compiled pipeline plan persistence。
5. sample declarative skill pipeline seed。
6. declarative pipeline runner skeleton。
7. legacy graph step registry 的映射层。
8. runtime A/B comparison harness。
9. 前端 run detail 可以展示 declarative pipeline plan。
10. medical skill import 已能保留 pipeline config。

这些说明 V2 的骨架已经在代码里，不只是文档。需要降温说明的是：当前 `pipeline_plan` 已能被保存和展示，但生产 worker 还没有调用 `run_compiled_pipeline`，也没有 feature flag / A/B mode 把 declarative runner 接到主执行路径。

### 3.2 还没完成的 V2 主路径

V2 还没有完全接管生产执行路径。

当前 worker 仍主要通过 legacy `run_engine_workflow` / existing ReviewWorkflow 跑每个 skill。也就是说：

- V2 pipeline runner 目前更像“可编译、可显示、可测试的基础设施”。
- 它尚未成为 review worker 的默认执行引擎。
- 还需要明确 feature flag / execution mode：
  - legacy mode
  - declarative mode
  - A/B compare mode

V2 真正完成需要至少做完：

1. worker 根据 frozen `skill_version_id` 加载对应 `pipeline_plan`。
2. 当 skill 有 `pipeline_plan` 时，能调用 `run_compiled_pipeline`。
3. pipeline runner 能安全写 finding / artifact，或复用现有 persistence 而不破坏 evidence invariant。
4. A/B runner 能对固定 fixture 比较 legacy vs declarative 输出。
5. 前端能区分并展示 declarative run 的 pipeline step 状态。
6. 至少 chart_qc / pharma_analysis / pharma_education 三个 skill 都能在 declarative mode 下跑通。

---

## 4. 下一步建议路线

### 4.1 推荐顺序

不要继续盲目往 V2 深处冲。推荐顺序：

1. 先做 V1 real smoke。
2. 修 smoke 暴露出的硬 bug。
3. 把 V1 分成可 review 的 PR 或 commit group。
4. 让 Claude review 当前代码分支，而不是继续只 review roadmap 文档。
5. V1 稳住后，再把 V2 declarative runner 接入 production path。

原因：

- V1 是医生能不能用的基础。
- V2 是开发平台化能力，价值更大，但风险也更高。
- 如果 V1 没经过真实 UI / worker / DB 验证，继续做 V2 会把错误叠在错误上。

### 4.2 V1 下一步任务清单

优先级 P0：

1. 跑真实 Docker-backed smoke。
2. 修 smoke 中出现的 backend / worker / DB / frontend 问题。
3. 验证 `partial_failed`、per-skill retry、case_skill_run 状态聚合。
4. 验证医生详情页能看到 finding / artifact。
5. 验证 evidence 引用页码、文档名、source_kind 预览不丢。

优先级 P1：

1. 明确 PR 拆分。
2. 给 Claude 一次 code review 输入：
   - 当前分支名
   - 关键 commits
   - 已跑测试
   - 要重点看 worker retry、case_skill_run 状态、frontend retry UI。
3. 补充端到端测试脚本或手动 smoke runbook。
4. 如发现旧 LangGraph review 主路径已死，标注 PR6 cleanup 范围。

优先级 P2：

1. 优化 SSE / polling 的前端进度体验。
2. 处理 stale-run cleanup。
3. retry 后 audit snapshot 是否刷新，做产品决策。

### 4.3 V2 下一步任务清单

优先级 P0：

1. 选择 declarative execution mode：
   - 默认继续 legacy，只在指定 skill / env 下跑 declarative。
   - 或新建 A/B compare mode。

2. 把 `pipeline_plan` 接入 worker：
   - 从 frozen `skill_version_id` 读取。
   - 有 pipeline_plan 时走 `run_compiled_pipeline`。
   - 无 pipeline_plan 时走 legacy。

3. 明确 persistence：
   - finding 写入必须遵守 evidence invariant。
   - artifact 写入必须绑定 case_skill_run。
   - retry 只能清理当前 case_skill_run 的输出，不能按 review_run 全删。

优先级 P1：

1. 用 A/B harness 固定三份 fixture：
   - chart_qc
   - pharma_analysis
   - pharma_education

2. 比较：
   - finding 集合
   - evidence 集合
   - evidence_status_breakdown
   - artifact block 结构

3. 前端展示 declarative pipeline step 状态。

优先级 P2：

1. 60+ skill 可扩展 smoke。
2. block contract 扩展：
   - error semantics
   - cancellation
   - idempotency
   - version compatibility

---

## 5. Ryan 需要做什么

### 5.1 短期必须做的选择

Ryan 当前只需要拍 2 个板：

1. 下一步先稳 V1，还是继续冲 V2？

推荐答案：

```text
先稳 V1。
```

理由：V1 是医生可用闭环；V2 可以继续，但最好不要在 V1 smoke 前继续堆复杂度。

2. smoke 时用真实 LLM 还是 mock LLM？

推荐答案：

```text
先用 LLM_MOCK_MODE=true 跑系统路径，再用真实 LLM 跑 1 份样例。
```

理由：mock 可以先排除系统 bug；真实 LLM 再验证临床输出质量和耗时。

### 5.2 Ryan 不需要亲自做的事

这些 Codex 可以自动做：

1. 启动 Docker 基础设施。
2. 启动 backend / worker / frontend。
3. 跑 smoke。
4. 读日志。
5. 修 backend / frontend bug。
6. 补单元测试。
7. 补 runbook。
8. 整理 PR commit group。
9. 给 Claude 准备 review prompt。

### 5.3 Ryan 最好亲自看的东西

1. 医生详情页最终是否符合你的直觉。
2. `partial_failed` 在 UI 上是否容易理解。
3. per-skill retry 的交互是否像你想要的。
4. pharma_analysis / pharma_education 的输出是否有实际价值。
5. V2 是否必须马上接管主路径，还是可以先作为 behind-flag 能力。

---

## 6. 给 Claude 的下一轮 review 建议

不要再让 Claude 只 review roadmap。下一轮应该让它 review 当前代码分支。

建议 review prompt：

```text
请 review /Users/ryan/Documents/dev/vscodeprjs/yxdp2-v1-dev 当前分支 codex/v2-pr1-skill-md-loader。

重点看：
1. worker.py 多 skill 顺序执行是否真的可重入。
2. case_skill_run retry 是否会重复执行、漏执行、或误删旧 attempt 输出。
3. partial_failed 是否全栈 terminal。
4. selected_skills / frozen skill_version_id 是否能保证 retry 不切版本。
5. catalog_evaluate 是否按 capability_type 切片。
6. frontend retry UI 是否能被医生实际使用。
7. V2 pipeline_plan 是否只是展示，还是已经可能影响生产路径。

请按 P0/P1/P2 输出 findings，优先找会导致 smoke 挂掉的问题。
```

---

## 7. 继续开发时的默认执行策略

如果 Ryan 说“继续，一口气做完”，Codex 应采用这个策略：

1. 不再继续扩写设计文档。
2. 先跑 V1 smoke。
3. smoke 挂哪里修哪里。
4. 每个稳定边界单独 commit。
5. 前端 build 每次相关修改后都跑。
6. 后端跑相关 unit tests。
7. V1 smoke 绿后再进入 V2 production runner。
8. V2 用 feature flag / mode 接入，不直接替换 legacy 主路径。

默认不需要 Ryan 中途拍板的事项：

- 明显 bug fix。
- test 修复。
- frontend 字段映射。
- SQL / helper 小修。
- retry / status / evidence invariant 的一致性修复。

需要 Ryan 拍板的事项：

- 是否真实 LLM 跑完整 clinical sample。
- UI 文案是否符合医生预期。
- V2 是否默认开启 declarative runner。
- output quality 是否接受。
- 是否创建 PR / push 到远端。

---

## 8. 当前一句话状态

V1 已经进入“需要真实 smoke 验证并修尾巴”的阶段；V2 已经有 declarative pipeline 基础设施，但还没有完全成为生产执行主路径。

最稳的下一步不是继续写文档，而是跑一次完整 V1 端到端，并让 Claude review 当前代码分支。
