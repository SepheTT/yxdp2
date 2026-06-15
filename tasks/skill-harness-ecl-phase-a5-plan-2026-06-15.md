# ECL Phase A5（真实处方验收）实现计划 — v9（精简版 + 最小安全底线，ready-to-execute）

> **v9 修订（Codex 确认 v8 无新 P0、收敛中，补 2 P1+几 P2 即可开 A5、不再无限 plan review；都是简单correctness 收口，非复杂机器）：**
> - **P1-1 cleanup 不能只信 ledger**：ledger append/artifact append/脚本中断可能没写全 → 只读 ledger 会漏删真实 PHI run。改：**ledger 是主索引，但 cleanup 必带 DB reconciliation 兜底**——按 `skill_code LIKE 'a5-ppi-v2-%'` + `run_purpose='a5_real'` + 隔离 skill_id/version_id 回扫，**按 FK 序删** `general_run_events`→`general_runs`→`skill_versions`→`skills`，再删 `storage/artifacts/<run_id>`/`skill-bundles/<version_id>`/`storage/a5-runs`。
> - **P1-2 per-call verifier 延迟没实现锚点**：`run_evidence_verifier` 对外是 aggregate trace，不暴露每次 `_call_verifier` 的 duration → per_call_p95 会退化成口号。改：**eval_offline.py 临时 wrap/monkeypatch `_call_verifier` 记每次 duration/status/finding_id，finally restore**（eval-only，不改生产）。
> - P2：endpoint 授权落成 manifest 审计字段（确认时间/provider/base URL/来源）；plan 开跑前 commit 进 a5 分支；mock 表述去重（统一一个 hard assert）；临床映射别用处方号当 key（用 xlsx 行号/批内 ordinal/input hash）；脱敏证明加最小内容测试（合成 patient_id/name/处方号跑报告生成器，断言最终报告只有 aggregate 指标/失败分类/阈值，无逐病例文本）。

> **v8 修订（Codex 已确认 v7 两 P0 收住[本人跑 resolver 验过 chocwell qwen]；4 个 P1 都是"让精简版真能跑对"，不是复杂机器）：**
> - **P1-1 别声称 events/trace 无原文**：deep-agent 把 tool args + read_file content 原样写进 event payload/trace（`deep_agent_tool_runtime_service.py:2002/2026`，`emit(payload={"args":tool_args})`、`tool_payload["content"]`）→ **整轮 run 的 events/trace 是 PHI-bearing**，不能断言"无原文"。改口径：events/trace **当 PHI 临时数据**，只 cleanup、不导出/提交；只验①ECL 摘要字段 counts-only、②脱敏报告无 PHI。
> - **P1-2 加最小 run ledger**：`storage/a5-runs/manifest.jsonl`（append-only，非复杂 runner）——发布记 skill_code/version_id/snapshot_path；每 run 跑前 append run_id/env_flags/input_hash，完成补 artifact paths。cleanup 以 ledger 为主（**v9 P1-1 收紧为 ledger + DB 回扫兜底**）。
> - **P1-3 mock/provider 硬断言**：mock 开着会返回固定文本不真调（`general_task_service.py:3099` `if not llm_enabled or llm_mock_mode`）→ runner 每 run 前 `assert llm_enabled is True and llm_mock_mode is False and resolver(model/api_base)==预期`。
> - **P1-4 延迟阈值口径**：`max_total_timeout_s` 是**整轮**预算非单次（单次是 `timeout_s`）→ 分开记 `per_call_p95 ≤ timeout_s`、`run_level_verifier_elapsed ≤ max_total_timeout_s`、+ `verifier_budget_exceeded`/`cap_exceeded` 率。
> - P2：`resolve_chat_completion_target(task_name='general_task')`（keyword-only）；Phase 0 ping 用**无 PHI 合成 prompt**别拿真处方；临床对比要本地-only 映射（内部 record id ↔ xlsx 序号，gitignored）；脱敏证明加 `git diff --cached --name-only` + 禁 staged 落 storage/a5-runs|artifacts。

> **用户要求（2026-06-15）：怎么简单怎么来，别搞复杂的权限校验。** 本版仍砍掉 v2-v5 的过度工程（machine-enforced 授权闸门 / PHI denylist 扫描机 / 审计归因生产改动 + 路由回归 / 复杂 runner 状态机），但 Codex 指出 v6 误砍了**两条不是"复杂权限校验"、而是跑真实病人数据前的最小底线**，本版补回（极简形式）：
> - **① 看一眼数据发去哪（已授权）**：真实处方（诊断+用药+年龄/科室，即便去了患者ID 仍敏感）会发给真实 LLM = **`https://aiapi.chocwell.com/v1`（qwen3.6-27b）= 你的 chocwell 代理**。**用户 2026-06-15 已确认"当前能调用的地址都安全、可发去识别临床数据"——此门已过。** Phase 0 只核 resolver 地址没漂移。
> - **② cleanup 要真删干净**：deep-agent 产物会落 `storage/artifacts/<run_id>/`（不只 DB 行）→ v6 cleanup 漏删，比"不进 git"更要命。本版 cleanup 按 run_id 删该目录。
> 基线：A4 已合并 main（`87d6c841`，ECL 全套，89 ECL 单测绿）。纯文档，未动代码。

**Goal:** 用真实 PPI 处方（用户 xlsx）+ 真实 LLM 验 ECL 试点：①机器行为对（G1-G6 / 复读员 / 写回 / 摘要正确）+ 校准 A4 占位的 caps/超时；②临床合理性（对比 xlsx 药师点评，非阻塞）。

**真实模型（已核实，直接用）:** 你这套 `MODEL_REGISTRY_ENABLED=true` → 主 agent(`general_task`)/复读员(`evidence_verifier`) = **qwen3.6-27b**，`extract_patient_facts` = deepseek-v4-flash。这是你系统默认，A5 不改路由。

## 简单规矩（够用就行）
- **不把 PHI 提交 git**：`.gitignore` 拦 `storage/a5-runs/`；只提交脚本 + 脱敏聚合报告（计数/率，无患者标识/无原文/无处方号）+ 合成 fixture 单测。
- **可清理（ledger 主索引 + DB 兜底，P1-1）**：`storage/a5-runs/manifest.jsonl`（append-only）记 run_id/隔离 version_id/snapshot_path/artifact paths；cleanup 脚本（先写、带 `--dry-run`）以 ledger 为主，**但必须再按 DB 回扫兜底**（`skill_code LIKE 'a5-ppi-v2-%'` + `run_purpose='a5_real'` + 隔离 skill/version id，防 ledger 没写全漏删），**按 FK 序删** `general_run_events`→`general_runs`→`skill_versions`→`skills` + **`storage/artifacts/<run_id>/`（真实 result.json 在这，删 DB 行前先 unlink）** + `skill-bundles/<version_id>` + `storage/a5-runs/`，最后断言都没了。（dev 库 LLM 审计行不专门追。）
- **events/trace 当 PHI（P1-1）**：deep-agent 把 tool 参数/读到的文件内容写进 events/trace → **整轮 run 的 events/trace 是 PHI**，只 cleanup、不导出/提交；脱敏报告里也不放它们。只验"ECL 摘要 counts-only + 报告无 PHI"。
- **mock/provider 硬断言（P1-3）**：runner 每 run 前 `assert llm_enabled is True and llm_mock_mode is False`，且 resolver 出来的 model/api_base == 预期（防偷偷跑成 mock 或换了 provider）。
- **endpoint 已授权**：用户 2026-06-15 确认"当前能调用的地址都安全"→ chocwell（`aiapi.chocwell.com`）可发去识别临床数据，此门已过。Phase 0 只核实 resolver 出来的 api_base 仍 == 已授权地址（防漂移），不再卡人工确认。
- **隔离 skill_code**（`a5-ppi-v2-<uuid>`）发布，**不碰 canonical**。
- **先小批**：`--limit 5` 跑通再放开，成本你掌握；别一上来 125 条。
- mock 不靠"人工确认"——统一走上面那个 runner hard assert（worktree 会 copy .env，光确认拦不住）。

## 已核实事实（§V，2026-06-15 探针）
- A4 在 main（`87d6c841`），a5 从 main 拉即有 ECL。
- 真实语料：`/Users/ryan/Downloads/2026第一季度PPI处方点评表-上传.xlsx`，1 sheet `处方点评工作表`，~125 行，序号分组（患者行 + 药品行），含 PHI（患者ID/年龄/诊断），含非 PPI 药要筛。
- v2 输入：`skill.pkg.json` 只 `accepts_file_types:["json"]` 无字段 schema；真实可依赖 bundle 的 `normalize-prescription` 命令（`ppi_review_tools.py:140`）+ `_extract_rows`/`_normalize_drug`（`:109/:124`）→ ingest 对齐它。
- v2 publish 脚本 demote 该 skill 现有版本（`:144`）→ 故用隔离 skill_code 不污染 canonical。
- 闸门/复读员**原地改** result 对象（`run_evidence_gate` 返回的 converged 即传入对象）→ 离线评估要先 `deepcopy`。
- **真实 LLM endpoint = `https://aiapi.chocwell.com/v1`**（general_task + evidence_verifier 都 qwen3.6-27b）——你的 chocwell 代理。
- **真实产物落 `storage/artifacts/<run_id>/`**（deep-agent 把产物移这、stored_path 写进 output_artifacts_json）→ cleanup 必删此目录，光删 DB 行不够。
- **`get_settings()` 是 `@lru_cache`（config.py:410），ECL flag 在 settings 构建时读（:644）** → 同进程切 `EVIDENCE_CONVERGENCE_ENABLED` 不生效，须 `get_settings.cache_clear()` 或 OFF/ON 分进程。
- **整轮 run 的 events/trace 含 PHI**：`emit("tool_call_started", payload={"args":tool_args})`（`deep_agent_tool_runtime_service.py:2002`）、read_file 的 `tool_payload["content"]`（`:2026`）原样进 events/trace → 不能断言"无原文"，当 PHI cleanup。（我 A4d 设计的 ECL 摘要/事件是 counts-only，干净；脏的是通用 runtime 的 tool 事件。）
- **mock 守卫**：`if not llm_enabled or llm_mock_mode: return 固定文本`（`general_task_service.py:3099`）→ runner 须硬断言两者。
- skill-runtime:latest 在位。

## Phase 0｜准备
- [ ] 从 main `87d6c841` 拉 `feat/skill-ecl-a5` worktree，**commit 本计划进去**（以后读同一份）。cp `.env`。全量 ECL 单测 89 绿。
- [ ] `.gitignore` 加 `storage/a5-runs/`。
- [ ] `scripts/a5/publish_isolated.py`：照 `publish_ppi_single_agentic_v2_skill.py`，用 `a5-ppi-v2-<uuid>` 发布 v2 bundle（含 A4c `max_total_timeout_s`）到 durable snapshot；确认 ready+snapshot+has_ecl。**manifest.jsonl 头部记审计：skill_code/skill_id/version_id/snapshot_path + endpoint 授权（确认时间=2026-06-15 / provider / base URL=aiapi.chocwell.com / 来源=用户确认"可调用地址均安全"，P2）。**
- [ ] **endpoint 已授权（最小底线①，用户 2026-06-15 确认）**：用户明确"当前能调用的地址都是安全的"→ **chocwell（`https://aiapi.chocwell.com/v1` / qwen3.6-27b）已确认可发去识别临床数据，此门已过**。Phase 0 仍 `resolve_chat_completion_target(task_name='general_task')`（keyword-only）打印实际 api_base/model **核一下 == 已授权地址**（防 provider 悄悄漂移到没授权的地址）；一致即继续，不一致才停下问。
- [ ] **先写 `scripts/a5/cleanup.py`（带 `--dry-run`）**：真跑前写好测好，**ledger 主 + DB 回扫兜底**（P1-1），dry-run 列出要删的 run_id/`storage/artifacts/<run_id>`/隔离 skill，别等跑完才写。
- [ ] 真实 LLM 通路：用**无 PHI 合成 prompt**（别拿真处方）对 qwen 做一次最小真实调用（`general_task` 带 tools + `evidence_verifier` 各一次）跑通。

## Phase 1｜处方入库（xlsx → skill 输入，基本脱敏）
- [ ] `scripts/a5/ingest.py`：读 `处方点评工作表`（header 第 2-3 行），按"序号非空=新处方"分组（患者字段下挂到该组药品）；映射成 v2 输入（对齐 normalize-prescription：药品 通用名/规格/剂量/频次/途径 + 患者 年龄/性别/科室/诊断）；**丢掉 患者ID/医生工号/处方号**（不需要、是 PHI）；筛含 PPI 的处方（奥美拉唑/雷贝拉唑/泮托拉唑/兰索拉唑/艾司奥美拉唑/艾普拉唑…）。产出 `storage/a5-runs/corpus.jsonl`（gitignored）+ 打印计数。
- [ ] 抽 2-3 条喂 bundle 的 `normalize-prescription` 命令，确认能解析成 `normalized_ppi_prescription_v1`。
- [ ] 单测用合成 2-3 行（非真 PHI）：分组对、筛 PPI 对、输出无患者ID。

## Phase 2｜真实跑（flag-OFF 基线 + flag-ON）
- [ ] **每 run 前**：append run_id/env_flags/input_hash 进 manifest.jsonl；硬断言 `llm_enabled is True and llm_mock_mode is False` + resolver model/api_base==预期（P1-3）。`run_purpose` 用中性名 `a5_real`（**别含 ecl/convergence**，否则"无 ECL 污染"扫描会扫到自己元数据）。OFF/ON 切 env 后 `get_settings.cache_clear()` 或分进程，每 run `assert evidence_convergence_enabled==预期`（P1-4 cache）。
- [ ] 先 `--limit 5`，真实 LLM，跑隔离 `a5-ppi-v2`：
  - **flag-OFF**（`=false`）：正常出 result.json、过包内 `validate_result.py`、**无 ECL 污染**（output_object_json NULL / trace 无 `evidence_convergence` 键 / 无 `convergence_*` 事件）。**收集真实 agent 输出存 `storage/a5-runs/raw/`**（Phase 3 输入）。artifact 从 DB `output_artifacts_json`+`_artifact_file_path` 读（返回值被剥 stored_path）。
  - **flag-ON**（=true）：hook 真触发、writeback（output_object_json + trace.evidence_convergence）、summary 双出口同源。**隐私口径（P1-1 改）**：**只验 ECL 摘要/收敛事件是 counts-only**（我 A4d 设计的那部分干净）；**整轮 run 的 events/trace 含 tool 参数/文件内容=PHI，不断言"无原文"，当 PHI 走 cleanup、不导出**。
- [ ] run 完 append artifact paths 进 manifest。通了再放开 `--limit`（成本自控）。

## Phase 3｜离线看 ECL 效果 + 校准
- [ ] `scripts/a5/eval_offline.py`：对 Phase 2 收集的 raw result.json，**先 `copy.deepcopy`**（闸门/复读员原地改），离线跑 `run_evidence_gate`（确定性，真实 KB）+ `run_evidence_verifier`（真实 qwen）→ 看 ECL 把什么 blocked/degraded、gate_reason 是什么。先 `--limit` 几条。**per-call 延迟实现锚点（P1-2）**：`run_evidence_verifier` 只暴露 aggregate trace、不出每次 duration → eval **临时 wrap/monkeypatch `evidence_convergence_service._call_verifier`** 记每次 duration/status/finding_id，`finally` 还原（eval-only，不改生产）。
- [ ] 量化（脱敏聚合）：blocked/degraded 率、各 gate_reason 占比、**误杀**（本该有合法证据却被拦，抽样人工看）、verifier strip/downgrade 率、**延迟分两层（P1-4）：`per_call_p95`（eval 给每次 verifier 调用计时，对 `timeout_s`）+ `run_level_verifier_elapsed`（整轮对 `max_total_timeout_s`）**、`verifier_budget_exceeded`/`cap_exceeded` 率、`verifier_unavailable` 率（注：`_call_verifier` 异常吞成 None，分不清超时/解析/空响应；只报 unavailable 率，不强行分类）。
- [ ] 校准：**据 eval 计时的延迟分布**调 `max_total_timeout_s`（A4 占位 180）、据 finding 分布调 `max_findings=20`/`max_evidence_snippets=8`，改了重发隔离 snapshot。

## Phase 4｜两层结论
- [ ] **产品层（阻塞 land）**：机器行为对 + 量化过线。**跑前先定临时阈值（别空着，否则跑完没法判过没过）**——建议默认：跑通率 ≥ 90%、**`per_call_p95 ≤ timeout_s` 且 `run_level_verifier_elapsed ≤ max_total_timeout_s`（别拿单次比总预算，P1-4）**、`verifier_budget_exceeded`/`cap_exceeded` 率低、抽样误杀率 ≤ 10%（**临床相关误杀线待你/临床最终定，先给临时数当门**）。达不到=不过、查因。
- [ ] **临床层（非阻塞）**：核 xlsx 有无药师点评结论列；有 → 对比 ECL 结论一致性（**口径分清**：ECL `blocked`="证据不足"≠"临床不合理"），列分歧；没有 → 留临床标注。**此层留空不阻塞 land**。**对比需本地-only 映射**：ingest 时存一份 `内部 record_id ↔ xlsx 序号`（gitignored），否则丢了处方号就对不回原行（P2）。

## Phase 5｜清理 + 收尾
- [ ] `cleanup.py`（Phase 0 已写、此处真跑）：**ledger 主 + DB 兜底回扫**（`skill_code LIKE 'a5-ppi-v2-%'`/`run_purpose='a5_real'`/隔离 id），**按 FK 序删** `general_run_events`→`general_runs`→`skill_versions`→`skills`；artifact **删 DB 行前先从 output_artifacts_json 取 stored_path unlink、再 rmtree `storage/artifacts/<run_id>/`** + `skill-bundles/<version_id>` + `storage/a5-runs/`；**断言 artifact 文件/目录都没了** + DB 无 `a5-ppi-v2-%`/`run_purpose='a5_real'` 残留。
- [ ] 脱敏验收报告（无 PHI/完整输出/原文/events-trace）。**脱敏证明（两道）**：①路径——`git diff --cached --name-only`，禁任何 staged 文件落 `storage/a5-runs/` 或 `storage/artifacts/`（命中即停）；②内容（P2，路径查不出内容）——**最小内容测试**：拿合成 patient_id/name/处方号 跑报告生成器，断言最终报告只含 aggregate 指标/失败分类/阈值，**无逐病例文本字段**。
- [ ] 上线决策（ECL flag 是否对试点 skill 打开）等你拍板（碰现网开关用户定）。

## 砍了什么 / 留了什么（按你"怎么简单怎么来" + Codex 补回的 2 条底线）
**仍砍掉（过度工程）**：
- ❌ machine-enforced 授权闸门（`A5_LLM_APPROVED` flag + fail-closed + 操作者日志）→ 改成 Phase 0 打印 endpoint + 你一句确认。
- ❌ PHI denylist + `scan_phi.py` + 扫描范围表 → `.gitignore` + 不提交真实数据 + cleanup。
- ❌ 审计归因生产改动（改 source_context + 路由不漂移断言）→ **不改生产代码**。注意：**主 agent 的 LLM 审计行因此无 run_id 归因，报告就不声称能按 run_id 追主 agent token/失败**（要追再说）。
- ❌ 复杂 runner（manifest/resume/限流/续跑）→ 一个 `--limit` 控成本。
**补回（最小底线，非复杂权限）**：
- ✅ **看一眼 endpoint**（Phase 0 打印 + 你确认）——真实病人诊断/用药要外发，至少知道发去哪（= chocwell 代理）。
- ✅ **cleanup 真删 `storage/artifacts/<run_id>/`**——真实 result.json 在这，光删 DB 行不够。
- ✅ OFF/ON 切换 `cache_clear()`、产品层临时阈值（别空着）、verifier 延迟 eval 自测。
**核心保留**：真实处方 + 真实 LLM（chocwell qwen3.6-27b）、v2-OFF vs v2-ON 离线评估（deepcopy）、隔离发布、不提交 PHI、cleanup、caps 校准、两层验收。
